#!/usr/bin/env bash
# ============================================================
# Brigade Road, Bangalore — full pipeline (Bash)
# ============================================================
# Usage:
#   bash pipeline/run.sh          # CCTV pipeline + mock events
#   bash pipeline/run.sh --mock   # mock events only (no CCTV needed)
# ============================================================

set -euo pipefail

MOCK_ONLY=0
for arg in "$@"; do
  [[ "$arg" == "--mock" ]] && MOCK_ONLY=1
done

API_URL="${API_URL:-http://localhost:8000}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

STORE="STORE_BLR_002"
START="2026-04-10T04:30:00Z"
OUT="data/events_real.jsonl"
CONF="0.35"
STEP="3"
CLIP_DIR="cctv_dataset/CCTV Footage"

# Camera → clip mapping
declare -A CAMS=(
  [CAM_ENTRY_01]="CAM 1.mp4"
  [CAM_FLOOR_01]="CAM 2.mp4"
  [CAM_BILLING_01]="CAM 3.mp4"
  [CAM_SKINCARE_01]="CAM 4.mp4"
  [CAM_FRAGRANCE_01]="CAM 5.mp4"
)

# ── Step 1: Mock events (always runs) ──────────────────────────────────────────
echo ""
echo "==> [1/3] Generating demo events (mock pipeline)"
python -m pipeline.mock_generator
python -m pipeline.feed_api data/generated_events.jsonl "$API_URL/events/ingest"

if [[ "$MOCK_ONLY" -eq 1 ]]; then
  echo ""
  echo "==> Mock-only mode. Metrics:"
  curl -s "$API_URL/stores/$STORE/metrics" | python -m json.tool
  exit 0
fi

# ── Step 2: CCTV pipeline ──────────────────────────────────────────────────────
echo ""
echo "==> [2/3] Running CCTV detection pipeline"
rm -f "$OUT"
FIRST=1

for CAM_ID in CAM_ENTRY_01 CAM_FLOOR_01 CAM_BILLING_01 CAM_SKINCARE_01 CAM_FRAGRANCE_01; do
  CLIP="$CLIP_DIR/${CAMS[$CAM_ID]}"
  if [[ ! -f "$CLIP" ]]; then
    echo "  [SKIP] $CAM_ID — clip not found: $CLIP"
    continue
  fi
  echo "  --> $CAM_ID  (${CAMS[$CAM_ID]})"
  APPEND_FLAG=""
  [[ "$FIRST" -eq 0 ]] && APPEND_FLAG="--append"
  python -m pipeline.detect \
    --clip      "$CLIP" \
    --store     "$STORE" \
    --camera    "$CAM_ID" \
    --start     "$START" \
    --out       "$OUT" \
    --conf      "$CONF" \
    --frame-step "$STEP" \
    $APPEND_FLAG
  FIRST=0
done

# ── Step 3: Ingest + metrics ───────────────────────────────────────────────────
echo ""
echo "==> [3/3] Ingesting real events & showing metrics"

if [[ -f "$OUT" ]]; then
  python -m pipeline.feed_api "$OUT" "$API_URL/events/ingest"
else
  echo "  No real events produced — showing mock data metrics."
fi

echo ""
echo "==> /metrics"
curl -s "$API_URL/stores/$STORE/metrics" | python -m json.tool

echo ""
echo "==> /funnel"
curl -s "$API_URL/stores/$STORE/funnel" | python -m json.tool

echo ""
echo "==> /anomalies"
curl -s "$API_URL/stores/$STORE/anomalies" | python -m json.tool
