# Purplle Store Intelligence — Brigade Road, Bangalore

Python + FastAPI pipeline for the Purplle Tech Challenge Round 2.  
Processes raw CCTV footage → structured behavioural events → real-time store analytics API.

---

## Quick Start (5 commands)

All commands run from inside the repo root directory.

```bash
git clone https://github.com/i-ayushh18/Purplle_Tech_Challenge.git && cd Purplle_Tech_Challenge
docker compose up -d --build
pip install -r requirements.txt
python -m pipeline.mock_generator && python -m pipeline.feed_api
curl http://localhost:8000/stores/STORE_BLR_002/metrics
```

`docker compose up` auto-ingests demo events at startup (`STORE_INTEL_AUTO_INGEST=true`), so `/metrics` returns real values immediately. Steps 3–4 above add the full mock journey (re-entry, billing queue, group entry) on top.

**One-liner alternative (does steps 3–4 automatically):**

Windows PowerShell:
```powershell
.\pipeline\run.ps1 -MockOnly
```

Linux / macOS:
```bash
bash pipeline/run.sh --mock
```

API docs: http://localhost:8000/docs

---

## Running the Detection Pipeline (Real CCTV Clips)

Place the CCTV clips under `cctv_dataset/CCTV Footage/` as:
- `CAM 1.mp4` → Entry/Exit camera
- `CAM 2.mp4` → Main floor
- `CAM 3.mp4` → Billing counter
- `CAM 4.mp4` → Skincare back wall
- `CAM 5.mp4` → Fragrance / Nail bay

Install detection dependencies:
```bash
pip install -r requirements-pipeline.txt
```

**Process all 5 cameras in one command:**
```powershell
# Windows
.\pipeline\run.ps1

# Linux / macOS
bash pipeline/run.sh
```

**Or process cameras individually:**
```bash
# Camera 1 — Entry/Exit
python -m pipeline.detect \
  --clip "cctv_dataset/CCTV Footage/CAM 1.mp4" \
  --store STORE_BLR_002 --camera CAM_ENTRY_01 \
  --start 2026-04-10T04:30:00Z \
  --out data/events_real.jsonl \
  --conf 0.35 --frame-step 3

# Camera 2 — Main floor (append to same file)
python -m pipeline.detect \
  --clip "cctv_dataset/CCTV Footage/CAM 2.mp4" \
  --store STORE_BLR_002 --camera CAM_FLOOR_01 \
  --start 2026-04-10T04:30:00Z \
  --out data/events_real.jsonl --append \
  --conf 0.35 --frame-step 3

# Camera 3 — Billing counter
python -m pipeline.detect \
  --clip "cctv_dataset/CCTV Footage/CAM 3.mp4" \
  --store STORE_BLR_002 --camera CAM_BILLING_01 \
  --start 2026-04-10T04:30:00Z \
  --out data/events_real.jsonl --append \
  --conf 0.35 --frame-step 3

# Cameras 4 & 5 — Skincare wall, Fragrance bay
python -m pipeline.detect \
  --clip "cctv_dataset/CCTV Footage/CAM 4.mp4" \
  --store STORE_BLR_002 --camera CAM_SKINCARE_01 \
  --start 2026-04-10T04:30:00Z \
  --out data/events_real.jsonl --append \
  --conf 0.35 --frame-step 3

python -m pipeline.detect \
  --clip "cctv_dataset/CCTV Footage/CAM 5.mp4" \
  --store STORE_BLR_002 --camera CAM_FRAGRANCE_01 \
  --start 2026-04-10T04:30:00Z \
  --out data/events_real.jsonl --append \
  --conf 0.35 --frame-step 3

# Ingest all real events into the API
python -m pipeline.feed_api data/events_real.jsonl
```

Detection uses **YOLOv8n + ByteTrack** (`yolov8n.pt` included).  
Custom ByteTrack config at `pipeline/bytetrack_custom.yaml` — tuned for `frame_step > 1` and real retail CCTV conditions.

**Results from Brigade Road clips:**
- 858 real events across 4 active cameras (CAM_ENTRY_01, CAM_FLOOR_01, CAM_BILLING_01, CAM_FRAGRANCE_01)
- CAM_SKINCARE_01 (CAM 4) produced 0 events — detections fell below the 0.35 confidence threshold
- 71 BILLING_QUEUE_JOIN events from billing camera
- 461 zone events from main floor camera
- Confidence range: 0.354 – 0.814
- Staff detection: 0 staff-flagged events — HSV heuristic needs per-store calibration
- Entry cam noise: rapid ENTRY/EXIT/REENTRY cycles visible at door threshold due to `min_hits=1` with `frame_step=3`

---

## Part E — Live Dashboard

**Start the dashboard** (Terminal 1):
```bash
python -m pipeline.dashboard --store STORE_BLR_002 --url http://localhost:8000 --refresh 3
```

**Simulate live ingestion** (Terminal 2 — watch the dashboard update):
```bash
python -m pipeline.mock_generator
python -m pipeline.feed_api data/generated_events.jsonl --live --delay 1
```

The dashboard polls all API endpoints every `--refresh` seconds and re-renders 4 panels:
- **Store Metrics** — visitors, conversion rate, dwell by zone, queue depth
- **Conversion Funnel** — Entry → Zone → Billing → Purchase with drop-off %
- **Anomalies** — queue spike, conversion drop, dead zone with severity
- **Health** — per-store feed status

> The dashboard is a terminal UI — run it in a separate terminal window. The API itself is at `http://localhost:8000`.

---

## API Endpoints

| Method | Path | Description |
|--------|------|-------------|
| POST | `/events/ingest` | Batch ingest (≤500 events), idempotent by `event_id` |
| GET | `/stores/{id}/metrics` | Visitors, conversion rate, dwell, queue depth, abandonment |
| GET | `/stores/{id}/funnel` | Entry → Zone → Billing Queue → Purchase with drop-off % |
| GET | `/stores/{id}/heatmap` | Zone visit frequency + avg dwell, normalised 0–100 |
| GET | `/stores/{id}/anomalies` | Queue spike, conversion drop, dead zone — with severity |
| GET | `/health` | Per-store feed status; `STALE_FEED` if >10 min lag on live feed |

---

## Tests

```bash
pip install -r requirements.txt
pytest --cov=app --cov-report=term-missing
```

Current coverage: **~93% on `app/`** (above the 70% gate). 49 tests across ingestion, funnel, metrics, anomalies, and pipeline schema.

---

## Configuration

Environment variables (prefix `STORE_INTEL_`):

| Variable | Default | Description |
|----------|---------|-------------|
| `STORE_INTEL_DATABASE_URL` | `sqlite:///data/store_intel.db` | SQLite path |
| `STORE_INTEL_POS_CSV` | `data/pos_transactions.csv` | POS transactions |
| `STORE_INTEL_LAYOUT_JSON` | `data/store_layout.json` | Zone definitions |
| `STORE_INTEL_STALE_FEED_MINUTES` | `10` | Health STALE_FEED threshold |
| `STORE_INTEL_CONVERSION_WINDOW_MINUTES` | `5` | POS correlation window |

---

## Store Layout — Brigade Road, Bangalore

Real floor plan integrated from provided layout file:

| Zone | Camera | Brands |
|------|--------|--------|
| SKINCARE | CAM 4 | Good Vibes, DermDoc, Minimalist, Aqualogica, EB Korean, The Face Shop |
| MAKEUP | CAM 2 | Faces Canada, NY Bae, Maybelline, Lakme, Swiss Beauty, Renee |
| FRAGRANCE | CAM 5 | Carmesi, Fragrance bay, Nail Unit |
| BILLING | CAM 3 | Cash Counter |
| ACCESSORIES | CAM 4 | Accessories section, PMU |

---

## Project Layout

```
<repo-root>/
├── app/
│   ├── main.py          # FastAPI entrypoint, lifespan, routes
│   ├── models.py        # Pydantic event schema (single source of truth)
│   ├── ingestion.py     # Validate, deduplicate, persist
│   ├── metrics.py       # Real-time metric computation
│   ├── funnel.py        # Conversion funnel — session as unit
│   ├── heatmap.py       # Zone frequency + dwell, normalised 0–100
│   ├── anomalies.py     # Queue spike, conversion drop, dead zone
│   ├── health.py        # Per-store feed status
│   ├── sessions.py      # Session reconstruction from event stream
│   ├── database.py      # SQLite persistence + POS loader
│   ├── middleware.py    # Structured logging (trace_id, latency, etc.)
│   └── config.py        # Pydantic-settings configuration
├── pipeline/
│   ├── detect.py        # YOLOv8n + ByteTrack — full CCTV processing
│   ├── bytetrack_custom.yaml  # Tuned tracker config (fuse_score, match_thresh)
│   ├── tracker.py       # ENTRY/EXIT/REENTRY session state machine
│   ├── emit.py          # StoreEvent builder (shared with app/)
│   ├── mock_generator.py# Demo events: staff, re-entry, group, billing
│   ├── feed_api.py      # POST events to ingest endpoint (batch + --live mode)
│   ├── dashboard.py     # Live rich terminal dashboard
│   ├── run.ps1          # Windows one-liner (mock + real pipeline)
│   └── run.sh           # Bash one-liner
├── tests/
│   ├── test_ingest.py
│   ├── test_funnel.py
│   ├── test_metrics.py
│   ├── test_anomalies.py
│   └── test_pipeline.py
├── data/
│   ├── store_layout.json      # Real Brigade Road zone + camera map
│   ├── pos_transactions.csv   # Real Brigade Road POS (24 orders, Apr 10 2026)
│   ├── generated_events.jsonl # Mock events (always available)
│   └── brigade_store_layout.png  # Extracted floor plan image
├── docs/
│   ├── DESIGN.md
│   └── CHOICES.md
├── docker-compose.yml
├── Dockerfile
└── requirements.txt
```

---

## Docs

- [docs/DESIGN.md](docs/DESIGN.md) — architecture + AI-assisted decisions
- [docs/CHOICES.md](docs/CHOICES.md) — model selection, schema design, API architecture, POS integration, store layout
