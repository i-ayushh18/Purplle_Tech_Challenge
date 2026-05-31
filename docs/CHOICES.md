# Engineering Choices

Five decisions documented for reviewers and follow-up interviews.  
Each entry: options considered → AI input → final choice → rationale.

---

## 1. Detection model

**Options considered**

| Option | Pros | Cons |
|--------|------|------|
| YOLOv8n + ByteTrack | Fast, strong person class, easy Ultralytics API | Needs GPU for production scale; needs tuning for blur/occlusion |
| RT-DETR | Better accuracy on small objects | Heavier; more setup time |
| MediaPipe | Lightweight CPU | Weaker in crowded billing scenes |
| VLM per frame | Flexible for staff/zone labels | Cost, latency, not explainable at scale |

**What AI suggested**  
Use YOLOv8n as default; add VLM only for staff uniform checks on cropped detections.

**What we chose**  
**YOLOv8n + ByteTrack via `ultralytics`, running on CPU against the 5 real CCTV clips.**

**Why**  
Model weights ship with the repo (`yolov8n.pt`). The pipeline runs end-to-end on CPU within `requirements-pipeline.txt`. Key tuning decisions made from the actual footage:

- *ByteTrack config*: Default `min_hits=3` caused `boxes.id=None` for all frames with `--frame-step > 1` — IDs never assigned, 0 events emitted. Created `pipeline/bytetrack_custom.yaml` with `min_hits=1`, `match_thresh=0.7` (more lenient for larger inter-frame motion), `track_buffer=120`. Verified events now flow.
- *First-appearance entry*: When a person is first detected already past the midline (entered during ByteTrack warm-up), a line-crossing event is never produced by the standard logic. Added explicit first-appearance ENTRY detection.
- *Disappearance EXIT*: Added fallback EXIT for entry-cam tracks that disappear from below the midline without a clean crossing event (e.g., person walks off frame bottom).
- *Entry cam noise*: `min_hits=1` with `frame_step=3` causes rapid ENTRY/EXIT/REENTRY cycles for the same track at the door threshold — ByteTrack loses and re-acquires the same person across skipped frames. This is a known trade-off: lower `min_hits` gets more events but noisier entry counts. A production deployment would use `frame_step=1` with `min_hits=3`.
- *VLM note*: Not used — latency prohibitive at 15 fps × 5 cameras. Staff detection is a two-stage heuristic (track longevity ≥ 450 frames + HSV colour IQR < 25 on upper-body crop). The heuristic produced 0 staff-flagged events on the real Brigade Road clips — the uniform colour thresholds need per-store calibration.

---

## 2. Event schema design

**Options considered**

- Flat CSV per event type — simple files, poor for nested metadata.
- Avro/Protobuf — strict, heavier tooling.
- **JSON + Pydantic** — matches challenge PDF sample, FastAPI native.

**What AI suggested**  
One shared `StoreEvent` model in `app/models.py`; pipeline imports it via `emit.py` so schema cannot drift.

**What we chose**  
PDF schema exactly: `event_id` UUID, `metadata.queue_depth`, `session_seq`, all event types in `EventType` enum. Ingest validates every row; duplicates idempotent on `event_id`.

Added `--append` flag to `pipeline/detect.py` so multi-camera runs accumulate into one JSONL file rather than overwriting (without this, only the last camera's events would survive).

**Why**  
Scoring checks schema compliance and id uniqueness. Sharing Pydantic between pipeline and API is the cleanest guard against "pipeline emits X, API expects Y." Low-confidence events are **not** filtered at ingest — only flagged via `confidence` field.

---

## 3. API architecture — storage and metrics

**Options considered**

| Storage | Fit |
|---------|-----|
| SQLite | Zero ops, fine for proto + docker compose |
| PostgreSQL | Better for 40 stores concurrent ingest |
| In-memory only | Fails persistence/idempotency tests |

**What AI suggested**  
SQLite with WAL; separate modules `metrics.py`, `funnel.py`, `anomalies.py` instead of one god service class.

**What we chose**  
**SQLite under `data/store_intel.db`**, modular compute functions, session reconstruction in `sessions.py`.

**Why**  
Meets "docker compose up only" gate with no extra services. Session layer isolates funnel logic from SQL — when scale breaks (interview question), move sessions to materialized table or stream processor without changing HTTP routes.

**Metrics time window — AI overridden**  
AI said "filter metrics on today UTC only." We use **day of latest ingested event** instead. Reason: challenge clips are dated 2026-04-10 and 2026-03-03; reviewers running `docker compose up` in May would see zero metrics with a strict today filter. Documented rather than hidden.

---

## 4. POS data integration — real Brigade Road transactions

**Context**  
The Brigade_Bangalore CSV (April 10, 2026) contains 24 real orders from the actual store, basket values ₹149–₹8,243, across departments: makeup, skin, hair, fragrance, bath-and-body, personal-care.

**Options considered**

| Approach | Risk |
|----------|------|
| Keep 3 fake mock transactions | Conversion rate is 0% (timestamps didn't align with billing events) |
| Replace entirely with brigade data | Mock pipeline (2026-03-03 events) would show 0 conversions |
| Keep both date ranges | Both mock and real pipeline show meaningful conversions |

**What we chose**  
Both date ranges in `pos_transactions.csv`:
- 3 mock transactions (2026-03-03) with timestamps adjusted into the mock billing windows so conversion_rate ≠ 0% from demo.
- 24 real Brigade transactions (2026-04-10, IST → UTC) that auto-correlate when the real CCTV pipeline runs with `--start 2026-04-10T04:30:00Z`.

The store_id is normalised to `STORE_BLR_002` in both rows (the source CSV uses `ST1008`).

---

## 5. Store layout — from floor plan to zone config

**Context**  
The Brigade Road floor plan (extracted from the layout XLSX) shows:
- Back wall (SKINCARE): EB Korean, The Face Shop, Good Vibes, DermDoc, Minimalist, Aqualogica, Lakme Skin
- Front wall (MAKEUP): Faces Canada, Maybelline, Lakme, Colorbar, Sugar, Swiss Beauty, Renee, NY Bae, Alps Goodness
- Left-centre (FRAGRANCE): Fragrance bay + Nail Unit
- Right wall (BILLING): Cash Counter
- Far-right back (ACCESSORIES): Accessories, PMU

**What we chose**  
`data/store_layout.json` updated with real zone names, brand lists, `pos_departments` mapping (so heatmap can link zone visits to POS categories), and all 5 cameras named and role-assigned:

| Camera | Clip | Role | Covers |
|--------|------|------|--------|
| CAM_ENTRY_01 | CAM 1.mp4 | entry_exit | Glass door, left wall |
| CAM_FLOOR_01 | CAM 2.mp4 | floor | F.O.H, Makeup unit |
| CAM_BILLING_01 | CAM 3.mp4 | billing | Cash counter |
| CAM_SKINCARE_01 | CAM 4.mp4 | floor | Back wall — Skincare/K-Beauty |
| CAM_FRAGRANCE_01 | CAM 5.mp4 | floor | Fragrance bay, Nail Unit |

**Why not add pixel polygons?**  
Pixel coordinates require ground-truth calibration per camera. Without a calibration frame, any hardcoded polygon would introduce silent mis-classification errors that are harder to debug than the vertical-band fallback. Documented as the next improvement step.
