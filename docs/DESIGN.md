# Store Intelligence — Architecture

## Purpose

Turn anonymised CCTV footage into structured behavioural events, then expose real-time store analytics for Purplle's offline channel. The north-star metric is **offline conversion rate**: purchasers ÷ unique visitors, correlated with POS by time window (no customer ID in POS data).

---

## System Overview

```
CCTV clips                  mock_generator.py (when clips absent)
     |                               |
     v                               v
pipeline/detect.py  ──────────────► pipeline/emit.py ──► JSONL
  YOLOv8n + ByteTrack                                      |
  line-cross (entry cam)                                    |
  zone polygon hit-test                                     |
  staff HSV heuristic                                       |
  30 s dwell timer                                          |
                                                            |
                                  pipeline/feed_api.py ◄───┘
                                         |
                                         ▼
                              POST /events/ingest  (idempotent)
                                         |
                                         ▼
                                   SQLite (events + POS)
                                         |
               ┌──────────┬─────────────┼──────────────┬──────────────┐
               ▼          ▼             ▼              ▼              ▼
          metrics.py  funnel.py   anomalies.py   heatmap.py    health.py
               |          |             |              |              |
               ▼          ▼             ▼              ▼              ▼
         GET /metrics GET /funnel GET /anomalies GET /heatmap  GET /health
                                                                       |
                                                         pipeline/dashboard.py
                                                         (live terminal UI)
```

---

## Components

### Detection Pipeline (`pipeline/`)

| Module | Role |
|--------|------|
| `detect.py` | YOLOv8n + ByteTrack (ultralytics `.track()`). Entry cam: line-cross at y=0.5 for ENTRY/EXIT. Floor/billing cams: polygon hit-test (falls back to vertical-position heuristic). Staff flag via long-track + HSV uniform colour heuristic. 30 s dwell timer. Disappeared-track cleanup with degraded confidence. |
| `tracker.py` | Explicit ENTRY → EXIT → REENTRY state machine. Maps ByteTrack integer track IDs to `VIS_` tokens. Re-entry correctly produces `REENTRY` event for same track, not a second `ENTRY`. |
| `emit.py` | Single `make_event()` factory — builds and validates `StoreEvent` before serialisation. Shared between pipeline and API so schema cannot drift. |
| `mock_generator.py` | Demo journeys for reviewers: staff (excluded), re-entry, group entry (3 simultaneous), billing abandon, conversion. Produces schema-valid JSONL without real footage. |
| `feed_api.py` | Batches JSONL lines into ≤500-event POST calls to `/events/ingest`. |
| `dashboard.py` | `rich` live terminal dashboard. Polls `/metrics`, `/funnel`, `/anomalies`, `/health` every N seconds and renders a 4-panel display. Proof that pipeline and API are genuinely connected. |

#### Detection design choices

**Entry/exit counting (entry camera)**  
A virtual horizontal line at the vertical midpoint separates "outside" (top) from "inside" (bottom). A track crossing top→bottom emits `ENTRY`; bottom→top emits `EXIT`. This is robust to group entry because ByteTrack assigns independent IDs to each person — 3 people crossing simultaneously produce 3 separate `ENTRY` events.

**Zone assignment (floor / billing cameras)**  
`store_layout.json` can carry `"polygons"` per camera. When present, `cv2.pointPolygonTest` is used for precise hit-testing. Without polygons, the frame is divided into equal horizontal bands — one per zone in the camera's `zones` list. This fallback degrades gracefully without silently failing.

**Staff detection**  
Two-stage heuristic:  
1. Track must be present for ≥ 450 frames (~30 s at 15 fps) before the check runs — short-duration tracks are almost always customers.  
2. Upper-body crop is converted to HSV. If ≥ 45% of pixels have saturation > 80 and the hue IQR is < 25 (tight single colour band), the track is flagged as staff. This approximates the retail uniform pattern.

**Confidence degradation**  
Low-confidence detections are kept but their `confidence` field reflects the detector score. When a track disappears without a clean exit (occlusion, leaving frame edge), a `ZONE_EXIT` is emitted with `confidence=0.5` rather than dropping it silently.

**Cross-camera deduplication**  
Not attempted in this prototype — entry cam is the single authority for `ENTRY`/`EXIT` counts. Floor and billing cams only emit zone/billing events. A visitor appearing on both floor and entry cams simultaneously is tracked with their `VIS_` token from the entry cam's `SessionTracker`; the floor cam uses `on_entry()` as a fallback for tracks that weren't seen at entry.

**Known limitations from real footage**  
Running the pipeline against the Brigade Road clips revealed several honest limitations worth documenting:

- *Entry cam noise*: The entry camera (CAM 1) produced rapid ENTRY/EXIT/REENTRY cycles within milliseconds for the same track ID — a symptom of ByteTrack losing and re-acquiring the same person at the door threshold. The `min_hits=1` config (needed to get any IDs at all with `frame_step=3`) makes this worse. In production, a higher `min_hits` with a smaller `frame_step` would reduce this noise at the cost of processing time.
- *Staff detection*: The HSV heuristic produced 0 staff-flagged events on the real clips. The Brigade Road footage either has staff in non-uniform clothing, or the 450-frame threshold was never reached within the processed frame window. The heuristic works in principle but needs calibration per store.
- *ZONE_DWELL sparsity*: Only 5 dwell events were emitted across all cameras. The 30-second dwell timer requires a track to stay in the same zone continuously — frequent zone transitions (or the vertical-band fallback assigning different zones as a person moves) prevent the timer from firing. Polygon-based zone assignment would improve this significantly.
- *CAM_SKINCARE_01 (CAM 4)*: Produced 0 events in the processed run. The clip likely has low-confidence detections below the 0.35 threshold, or the camera angle makes the entry-line heuristic ineffective. The 4 cameras that did produce events were: CAM_ENTRY_01, CAM_FLOOR_01, CAM_BILLING_01, CAM_FRAGRANCE_01.

### Intelligence API (`app/`)

- **FastAPI** with lifespan hook: initialises SQLite schema, loads `pos_transactions.csv`.
- **Ingestion** (`ingestion.py`): Pydantic validation per event; `sqlite3.IntegrityError` catch for `event_id` deduplication; partial success — batch returns `accepted`, `duplicates`, `rejected`, `errors`.
- **Sessions** (`sessions.py`): Reconstructs visitor journeys from the event stream. `REENTRY` continues the same session rather than creating a new one. `billing_entered_at` is tracked for precise POS correlation.
- **Conversion** (`metrics.py`, `sessions.py`): A visitor is "converted" if a POS transaction falls within `[billing_entered_at, billing_entered_at + 5 min]`. Correlation is by store + time window — no customer ID in POS data.
- **Metrics time window**: Uses the UTC calendar day of the latest ingested event (not wall-clock today). This ensures historical demo clips (dated 2026-03-03) show meaningful metrics when run in any future month.
- **Dead zone**: Compares the last zone event time to the latest event in the store, not wall clock — prevents false anomalies on historical data.
- **Logging** (`middleware.py`): Every request emits `trace_id`, `store_id`, `endpoint`, `method`, `latency_ms`, `event_count` (for ingest), `status_code`.
- **503 guard**: All routes check `is_db_available()` before processing; returns structured JSON with no stack traces on failure.

### Data

| File | Purpose |
|------|---------|
| `data/store_layout.json` | Zone and camera definitions; optional polygon coordinates for `detect.py` |
| `data/pos_transactions.csv` | Loaded at startup; used for conversion rate computation |
| `data/generated_events.jsonl` | Produced by `mock_generator.py`; ingested by `feed_api.py` |
| `data/store_intel.db` | SQLite; created at startup; mounted as Docker volume |

---

## AI-Assisted Decisions

### 1. Metrics time window — overridden

An LLM suggested filtering metrics strictly on "today UTC." I **overrode** this for the submission: the API uses the calendar day of the latest ingested event per store. Reason: challenge clips are dated 2026-03-03; reviewers running `docker compose up` in May would see zero metrics with a strict "today" filter. Production would use store-local business day with a configurable offset; that tradeoff is documented rather than hidden.

### 2. Staff detection approach — partial agreement

AI proposed using a VLM (GPT-4V or Claude Vision) on each frame's person crop for uniform detection — accurate but expensive at 15 fps × 3 cameras × 5 stores. I agreed with the goal but chose the two-stage heuristic (track longevity + HSV colour) instead. The VLM option remains in `CHOICES.md` as the documented escalation path if the colour heuristic fails on real footage.

### 3. Session model — agreed, then refined

AI recommended grouping all events by `visitor_id` only. I kept the explicit ENTRY/EXIT/REENTRY state machine in `tracker.py` because the follow-up interview questions specifically probe re-entry handling. Hiding that logic inside a generic tracker library would make it impossible to reason about at interview. I then refined the AI's suggestion by adding `billing_entered_at` tracking in `sessions.py` — the original suggestion only flagged `billing_visited` as a boolean, which made the POS correlation window too coarse.

---

## Deployment

`docker compose up` builds the API image from `Dockerfile` (Python 3.12-slim), mounts `./data` as a volume for SQLite and CSV, exposes port 8000. `STORE_INTEL_AUTO_INGEST=true` is set in `docker-compose.yml` so the API auto-ingests `data/generated_events.jsonl` at startup — metrics are non-zero immediately after `docker compose up` without any manual pipeline step.

The detection pipeline (`pipeline/detect.py`) runs **outside** the container against local clip files, then pushes events to the API via `feed_api.py`. This is by design: video inference does not belong in the same container as the web API.

---

## Next Improvement Steps

The pipeline has been run against the real Brigade Road clips and produces 858 events. The following improvements would increase accuracy on a second pass:

1. Add pixel polygon coordinates to `store_layout.json` cameras under `"polygons"`: `{"SKINCARE": [[x,y],...]}` — this would replace the vertical-band fallback and improve zone assignment accuracy, which in turn would increase ZONE_DWELL event count.
2. Reduce `frame_step` to 1 or 2 and increase `min_hits` in `bytetrack_custom.yaml` to reduce entry-cam noise (rapid ENTRY/EXIT cycles at the door threshold).
3. Calibrate the staff HSV heuristic per store — the current thresholds (saturation > 80, hue IQR < 25) did not flag any staff in the Brigade Road footage. Either lower the saturation threshold or collect uniform colour samples from the actual footage.
4. Investigate CAM_SKINCARE_01 (CAM 4) — produced 0 events; likely needs a lower `--conf` threshold or the camera angle requires a different zone assignment strategy.
