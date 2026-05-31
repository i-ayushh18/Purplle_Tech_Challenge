"""
Detection layer — YOLOv8n + ByteTrack, zone polygon hit-test, entry/exit line-cross.

AI Usage Note (CHOICES.md §1):
  Model: YOLOv8n via ultralytics. Tracking: built-in ByteTrack (ultralytics .track()).
  Staff heuristic: long-duration tracks + dominant HSV colour filter on upper-body crop.
  VLM option (GPT-4V / Claude Vision for zone classification) evaluated but not used in
  production path — latency and cost prohibitive at 15 fps; rule-based polygon test
  used instead.

Run against a single clip:
  python -m pipeline.detect \\
    --clip  data/clips/STORE_BLR_002/CAM_ENTRY_01.mp4 \\
    --store STORE_BLR_002 \\
    --camera CAM_ENTRY_01 \\
    --start 2026-03-03T14:00:00Z \\
    --out   data/events.jsonl

Run all cameras for a store (calls this script once per camera):
  See pipeline/run.sh or pipeline/run.ps1

Requirements: pip install -r requirements-pipeline.txt
  (ultralytics, opencv-python-headless, numpy)
"""

from __future__ import annotations

import argparse
import json
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterator

logger = logging.getLogger(__name__)

# ── Layout helpers ─────────────────────────────────────────────────────────────


def _load_layout(layout_path: Path) -> dict:
    if layout_path.exists():
        return json.loads(layout_path.read_text(encoding="utf-8"))
    return {}


def _camera_role(layout: dict, store_id: str, camera_id: str) -> str:
    """Return 'entry_exit', 'floor', or 'billing' for a given camera."""
    for store in layout.get("stores", []):
        if store["store_id"] == store_id:
            for cam in store.get("cameras", []):
                if cam["camera_id"] == camera_id:
                    return cam.get("role", "floor")
    return "floor"


def _camera_zones(layout: dict, store_id: str, camera_id: str) -> list[str]:
    """Return ordered zone names visible from a camera."""
    for store in layout.get("stores", []):
        if store["store_id"] == store_id:
            for cam in store.get("cameras", []):
                if cam["camera_id"] == camera_id:
                    return cam.get("zones", [])
    return []


# ── Staff detection ────────────────────────────────────────────────────────────

_STAFF_FRAME_THRESHOLD = 450  # 30 s at 15 fps before considering staff check


def _is_uniform_colour(crop_bgr) -> bool:
    """
    Heuristic: retail staff wear high-saturation single-hue uniforms.
    Returns True if the upper half of the crop has tight HSV hue spread.
    Degrades gracefully — any exception returns False.
    """
    try:
        import cv2
        import numpy as np

        if crop_bgr.size == 0:
            return False
        upper = crop_bgr[: crop_bgr.shape[0] // 2, :]
        hsv = cv2.cvtColor(upper, cv2.COLOR_BGR2HSV)
        saturation = hsv[:, :, 1]
        hue = hsv[:, :, 0]
        high_sat_mask = saturation > 80
        ratio = np.sum(high_sat_mask) / max(high_sat_mask.size, 1)
        if ratio < 0.45:
            return False  # not enough saturated pixels — civilian clothing
        hues = hue[high_sat_mask]
        if hues.size == 0:
            return False
        # Staff uniform: narrow hue band (IQR < 25)
        spread = float(np.percentile(hues, 75) - np.percentile(hues, 25))
        return spread < 25.0
    except Exception:
        return False


def _classify_staff(
    track_id: int,
    crop_bgr,
    frame_counts: dict[int, int],
    staff_cache: dict[int, bool],
) -> bool:
    """
    Check staff flag only once per track (after enough frames).
    Caches result so we don't re-run on every frame.
    """
    if track_id in staff_cache:
        return staff_cache[track_id]
    if frame_counts.get(track_id, 0) < _STAFF_FRAME_THRESHOLD:
        return False
    result = _is_uniform_colour(crop_bgr)
    staff_cache[track_id] = result
    return result


# ── Zone assignment ────────────────────────────────────────────────────────────


def _point_in_zone(
    cx: float,
    cy: float,
    zone_polys: dict[str, list],
) -> str | None:
    """
    Return zone_id of first polygon (pixel coords) containing (cx, cy).
    polygon format: list of [x, y] pixel coords.
    """
    try:
        import cv2
        import numpy as np

        for zone_id, poly in zone_polys.items():
            if len(poly) < 3:
                continue
            pts = np.array(poly, dtype=np.float32).reshape((-1, 1, 2))
            if cv2.pointPolygonTest(pts, (float(cx), float(cy)), False) >= 0:
                return zone_id
    except Exception:
        pass
    return None


def _zone_by_vertical_position(cy_norm: float, zones: list[str]) -> str | None:
    """
    Fallback when no polygon definitions exist.
    Divides frame height equally among the camera's zones.
    """
    if not zones:
        return None
    idx = min(int(cy_norm * len(zones)), len(zones) - 1)
    return zones[idx]


# ── Entry / exit line crossing ─────────────────────────────────────────────────

_ENTRY_LINE_Y_NORM = 0.5  # normalised vertical midpoint of entry camera


def _line_crossing(
    prev_cy_norm: float,
    curr_cy_norm: float,
    line_y: float = _ENTRY_LINE_Y_NORM,
) -> str | None:
    """
    Returns 'ENTRY' (downward cross), 'EXIT' (upward cross), or None.
    Convention: top of frame = outside, bottom = inside store.
    """
    if prev_cy_norm < line_y <= curr_cy_norm:
        return "ENTRY"
    if prev_cy_norm >= line_y > curr_cy_norm:
        return "EXIT"
    return None


# ── Public: single-frame detection (for testing) ───────────────────────────────


def detect_persons_frame(frame) -> list[dict]:
    """
    Run person detection on a single BGR frame.
    Returns list of {'bbox': [x1,y1,x2,y2], 'confidence': float}.
    Used by unit tests and optional callers; full pipeline uses process_video_clip.
    """
    try:
        from ultralytics import YOLO

        model = YOLO("yolov8n.pt")
        results = model(frame, classes=[0], verbose=False)
        detections = []
        for box in results[0].boxes:
            detections.append(
                {
                    "bbox": box.xyxy[0].tolist(),
                    "confidence": float(box.conf[0]),
                }
            )
        return detections

    except ImportError:
        logger.warning("ultralytics not installed — detect_persons_frame returns []")
        return []


# ── Public: full clip processing ───────────────────────────────────────────────


def process_video_clip(
    video_path: Path,
    store_id: str,
    camera_id: str,
    clip_start_utc: str,
    layout_path: Path | None = None,
    confidence_threshold: float = 0.35,
    max_frames: int | None = None,
    frame_step: int = 1,
) -> Iterator[dict]:
    """
    Process one CCTV clip → yield StoreEvent dicts.

    Pipeline:
      1. YOLOv8n per frame, class 0 (person).
      2. ByteTrack (ultralytics .track()) for persistent track IDs.
      3. Entry cam  → line-cross for ENTRY / EXIT events.
         Floor/billing cam → zone polygon hit-test for ZONE_ENTER / ZONE_EXIT /
                             ZONE_DWELL / BILLING_QUEUE_JOIN.
      4. Staff flag set after _STAFF_FRAME_THRESHOLD frames via colour heuristic.
      5. Dwell timer: ZONE_DWELL emitted every 30 s of continuous zone presence.
      6. Disappeared tracks: ZONE_EXIT emitted with degraded confidence (0.5).

    Yields:
      dict — each dict passes StoreEvent.model_validate() (app/models.py).
    """
    try:
        import cv2
        from ultralytics import YOLO
    except ImportError as exc:
        logger.error(
            "Missing detection deps (%s). "
            "Run: pip install -r requirements-pipeline.txt",
            exc,
        )
        return

    if not video_path.exists():
        raise FileNotFoundError(
            f"Clip not found: {video_path}. "
            "Place dataset under data/clips/ or run pipeline/mock_generator.py."
        )

    from pipeline.emit import make_event
    from pipeline.tracker import SessionTracker

    _layout = _load_layout(layout_path or Path("data/store_layout.json"))
    cam_role = _camera_role(_layout, store_id, camera_id)
    cam_zones = _camera_zones(_layout, store_id, camera_id)

    # Zone polygons: populated from layout when pixel coords are provided.
    # store_layout.json can optionally carry "polygons": {"SKINCARE": [[x,y],...]}
    zone_polys: dict[str, list] = {}
    for store in _layout.get("stores", []):
        if store["store_id"] == store_id:
            for cam in store.get("cameras", []):
                if cam["camera_id"] == camera_id:
                    zone_polys = cam.get("polygons", {})

    clip_start = datetime.fromisoformat(clip_start_utc.replace("Z", "+00:00"))
    model = YOLO("yolov8n.pt")

    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        raise OSError(f"Cannot open video: {video_path}")

    fps = cap.get(cv2.CAP_PROP_FPS) or 15.0
    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    logger.info(
        "Video opened: %s frames at %.2f fps (frame_step=%d, max_frames=%s)",
        total_frames,
        fps,
        frame_step,
        max_frames,
    )
    frame_idx = 0
    emitted_count = 0

    session_tracker = SessionTracker()
    prev_centers: dict[int, tuple[float, float]] = {}  # track_id → (cx_n, cy_n)
    track_frame_counts: dict[int, int] = {}  # track_id → frame count
    track_zones: dict[int, str | None] = {}  # track_id → current zone_id
    zone_entry_times: dict[int, datetime] = {}  # track_id → when entered zone
    last_dwell_emit: dict[int, datetime] = {}  # track_id → last ZONE_DWELL ts
    staff_cache: dict[int, bool] = {}  # track_id → is_staff
    billing_occupants: set[int] = set()  # active track_ids in BILLING

    _dwell_interval_s = 30  # emit ZONE_DWELL every 30 s

    try:
        while cap.isOpened():
            ret, frame = cap.read()
            if not ret:
                break

            source_frame_idx = frame_idx
            frame_idx += 1

            if max_frames is not None and source_frame_idx >= max_frames:
                logger.info("Reached max_frames=%d; stopping early", max_frames)
                break

            if frame_step > 1 and source_frame_idx % frame_step != 0:
                continue

            if source_frame_idx and source_frame_idx % 300 == 0:
                logger.info(
                    "Processed %d/%d frames; emitted %d events so far",
                    source_frame_idx,
                    total_frames,
                    emitted_count,
                )

            h, w = frame.shape[:2]
            frame_ts = clip_start + timedelta(seconds=source_frame_idx / fps)

            # ── YOLOv8n + ByteTrack ────────────────────────────────────────
            results = model.track(
                frame,
                persist=True,
                tracker=str(Path(__file__).parent / "bytetrack_custom.yaml"),
                classes=[0],  # person
                conf=confidence_threshold,
                iou=0.5,
                verbose=False,
            )

            if results[0].boxes is None or results[0].boxes.id is None:
                n_det = len(results[0].boxes) if results[0].boxes is not None else 0
                if n_det > 0:
                    logger.debug(
                        "Frame %d: %d detection(s) found but ByteTrack has not yet "
                        "assigned IDs — lower min_hits in bytetrack_custom.yaml if "
                        "this persists",
                        source_frame_idx,
                        n_det,
                    )
                continue

            boxes = results[0].boxes
            track_ids: list[int] = boxes.id.int().cpu().tolist()
            confs: list[float] = boxes.conf.cpu().tolist()
            xywhn: list[list[float]] = (
                boxes.xywhn.cpu().tolist()
            )  # cx,cy,w,h normalised

            active_ids: set[int] = set()

            for track_id, conf, (cx_n, cy_n, bw_n, bh_n) in zip(
                track_ids, confs, xywhn
            ):
                active_ids.add(track_id)
                track_frame_counts[track_id] = track_frame_counts.get(track_id, 0) + 1

                # ── Staff detection ───────────────────────────────────────
                x1 = max(0, int((cx_n - bw_n / 2) * w))
                y1 = max(0, int((cy_n - bh_n / 2) * h))
                x2 = min(w, int((cx_n + bw_n / 2) * w))
                y2 = min(h, int((cy_n + bh_n / 2) * h))
                crop = frame[y1:y2, x1:x2]
                is_staff = _classify_staff(
                    track_id, crop, track_frame_counts, staff_cache
                )

                if cam_role == "entry_exit":
                    # ── Line-crossing entry/exit ──────────────────────────
                    is_new_track = track_id not in prev_centers
                    if is_new_track:
                        # First frame this track ID is seen.
                        # Only emit ENTRY on first-appearance if the person is
                        # already past the midline AND has been tracked for at
                        # least 3 frames — eliminates single-frame noise from
                        # people passing the door without entering.
                        age = track_frame_counts.get(track_id, 0)
                        crossing = (
                            "ENTRY" if cy_n > _ENTRY_LINE_Y_NORM and age >= 3 else None
                        )
                    else:
                        prev_cy = prev_centers[track_id][1]
                        crossing = _line_crossing(prev_cy, cy_n)

                    if crossing == "ENTRY":
                        visitor_id, event_type = session_tracker.on_entry(track_id)
                        emitted_count += 1
                        yield make_event(
                            store_id=store_id,
                            camera_id=camera_id,
                            visitor_id=visitor_id,
                            event_type=event_type,
                            timestamp=frame_ts,
                            is_staff=is_staff,
                            confidence=round(conf, 3),
                            session_seq=session_tracker.next_seq(visitor_id),
                        )

                    elif crossing == "EXIT":
                        visitor_id = session_tracker.on_exit(track_id)
                        if visitor_id:
                            emitted_count += 1
                            yield make_event(
                                store_id=store_id,
                                camera_id=camera_id,
                                visitor_id=visitor_id,
                                event_type="EXIT",
                                timestamp=frame_ts,
                                is_staff=is_staff,
                                confidence=round(conf, 3),
                            )
                            track_zones.pop(track_id, None)
                            billing_occupants.discard(track_id)

                else:
                    # ── Zone assignment (floor / billing) ─────────────────
                    if zone_polys:
                        new_zone = _point_in_zone(cx_n * w, cy_n * h, zone_polys)
                    else:
                        new_zone = _zone_by_vertical_position(cy_n, cam_zones)

                    prev_zone = track_zones.get(track_id)

                    # Ensure visitor_id exists for floor-cam tracks
                    visitor_id = session_tracker._track_to_visitor.get(track_id)
                    if visitor_id is None:
                        visitor_id, _ = session_tracker.on_entry(track_id)

                    if new_zone != prev_zone:
                        # Zone exit
                        if prev_zone:
                            emitted_count += 1
                            yield make_event(
                                store_id=store_id,
                                camera_id=camera_id,
                                visitor_id=visitor_id,
                                event_type="ZONE_EXIT",
                                timestamp=frame_ts,
                                zone_id=prev_zone,
                                is_staff=is_staff,
                                confidence=round(conf, 3),
                            )
                            if prev_zone.upper() == "BILLING":
                                billing_occupants.discard(track_id)

                        # Zone enter
                        if new_zone:
                            is_billing = new_zone.upper() == "BILLING"
                            if is_billing and billing_occupants:
                                emitted_count += 1
                                yield make_event(
                                    store_id=store_id,
                                    camera_id=camera_id,
                                    visitor_id=visitor_id,
                                    event_type="BILLING_QUEUE_JOIN",
                                    timestamp=frame_ts,
                                    zone_id=new_zone,
                                    is_staff=is_staff,
                                    confidence=round(conf, 3),
                                    queue_depth=len(billing_occupants),
                                )
                            else:
                                emitted_count += 1
                                yield make_event(
                                    store_id=store_id,
                                    camera_id=camera_id,
                                    visitor_id=visitor_id,
                                    event_type="ZONE_ENTER",
                                    timestamp=frame_ts,
                                    zone_id=new_zone,
                                    is_staff=is_staff,
                                    confidence=round(conf, 3),
                                )
                            if is_billing:
                                billing_occupants.add(track_id)
                            zone_entry_times[track_id] = frame_ts
                            last_dwell_emit[track_id] = frame_ts

                        track_zones[track_id] = new_zone

                    # ── Dwell timer (30 s intervals) ─────────────────────
                    if new_zone and track_id in last_dwell_emit:
                        elapsed = (frame_ts - last_dwell_emit[track_id]).total_seconds()
                        if elapsed >= _dwell_interval_s:
                            total_dwell_ms = int(
                                (frame_ts - zone_entry_times[track_id]).total_seconds()
                                * 1000
                            )
                            emitted_count += 1
                            yield make_event(
                                store_id=store_id,
                                camera_id=camera_id,
                                visitor_id=visitor_id,
                                event_type="ZONE_DWELL",
                                timestamp=frame_ts,
                                zone_id=new_zone,
                                dwell_ms=total_dwell_ms,
                                is_staff=is_staff,
                                confidence=round(conf, 3),
                            )
                            last_dwell_emit[track_id] = frame_ts

                prev_centers[track_id] = (cx_n, cy_n)

            # ── Disappeared tracks ─────────────────────────────────────────
            disappeared = set(prev_centers.keys()) - active_ids
            for tid in disappeared:
                last_pos = prev_centers.pop(tid, None)
                zone = track_zones.pop(tid, None)
                zone_entry_times.pop(tid, None)
                last_dwell_emit.pop(tid, None)
                billing_occupants.discard(tid)
                visitor_id = session_tracker._track_to_visitor.get(tid)
                if visitor_id is None:
                    continue
                if cam_role == "entry_exit":
                    # Treat a track that disappears from inside the store as EXIT,
                    # but only if it was tracked for at least 5 processed frames.
                    # Shorter blips are noise (someone walking past the door,
                    # momentary mis-detection) and should not emit EXIT.
                    track_age = track_frame_counts.get(tid, 0)
                    if (
                        last_pos is not None
                        and last_pos[1] > _ENTRY_LINE_Y_NORM
                        and track_age >= 5
                    ):
                        visitor_id_exit = session_tracker.on_exit(tid)
                        if visitor_id_exit:
                            emitted_count += 1
                            yield make_event(
                                store_id=store_id,
                                camera_id=camera_id,
                                visitor_id=visitor_id_exit,
                                event_type="EXIT",
                                timestamp=frame_ts,
                                is_staff=staff_cache.get(tid, False),
                                confidence=0.5,  # degraded — lost track, not clean exit
                            )
                elif zone:
                    emitted_count += 1
                    yield make_event(
                        store_id=store_id,
                        camera_id=camera_id,
                        visitor_id=visitor_id,
                        event_type="ZONE_EXIT",
                        timestamp=frame_ts,
                        zone_id=zone,
                        is_staff=staff_cache.get(tid, False),
                        confidence=0.5,  # degraded — lost track, not clean exit
                    )

    finally:
        cap.release()


# ── CLI entrypoint ─────────────────────────────────────────────────────────────


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Process a CCTV clip with YOLOv8n + ByteTrack → JSONL events"
    )
    parser.add_argument("--clip", required=True, type=Path, help="Path to video file")
    parser.add_argument("--store", required=True, help="Store ID e.g. STORE_BLR_002")
    parser.add_argument("--camera", required=True, help="Camera ID e.g. CAM_ENTRY_01")
    parser.add_argument("--start", required=True, help="Clip start UTC ISO-8601")
    parser.add_argument("--out", default="data/events.jsonl", help="Output JSONL path")
    parser.add_argument(
        "--conf", type=float, default=0.35, help="Detection confidence threshold"
    )
    parser.add_argument(
        "--layout",
        type=Path,
        default=Path("data/store_layout.json"),
        help="Path to store_layout.json",
    )
    parser.add_argument(
        "--max-frames",
        type=int,
        default=None,
        help="Optional cap on frames to process for faster validation",
    )
    parser.add_argument(
        "--frame-step",
        type=int,
        default=1,
        help="Process every Nth frame to speed up CPU runs",
    )
    parser.add_argument(
        "--append",
        action="store_true",
        help="Append to --out instead of overwriting (use when processing multiple cameras)",
    )
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s"
    )

    from pipeline.emit import write_jsonl

    logger.info("Processing %s → %s", args.clip, args.out)
    events = list(
        process_video_clip(
            video_path=args.clip,
            store_id=args.store,
            camera_id=args.camera,
            clip_start_utc=args.start,
            layout_path=args.layout,
            confidence_threshold=args.conf,
            max_frames=args.max_frames,
            frame_step=args.frame_step,
        )
    )
    write_jsonl(events, args.out, append=args.append)
    logger.info("Done — wrote %d events to %s", len(events), args.out)


if __name__ == "__main__":
    main()
