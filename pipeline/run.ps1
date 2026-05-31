# ============================================================
# Brigade Road, Bangalore — full pipeline (Windows PowerShell)
# ============================================================
# Usage:
#   .\pipeline\run.ps1               # runs CCTV pipeline (real clips)
#   .\pipeline\run.ps1 -MockOnly     # mock events only (no CCTV needed)
# ============================================================

param([switch]$MockOnly)

$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

$Store   = "STORE_BLR_002"
$Start   = "2026-04-10T04:30:00Z"   # 10:00 IST store open
$Out     = "data/events_real.jsonl"
$Conf    = "0.35"
$Step    = "3"                       # process every 3rd frame (~10 fps effective)

$ClipDir = "cctv_dataset/CCTV Footage"

# Camera → clip mapping (based on Brigade Road floor plan)
$Cameras = @(
    @{ Id="CAM_ENTRY_01";     Clip="CAM 1.mp4"; MaxFrames=3000 }
    @{ Id="CAM_FLOOR_01";     Clip="CAM 2.mp4"; MaxFrames=3000 }
    @{ Id="CAM_BILLING_01";   Clip="CAM 3.mp4"; MaxFrames=3000 }
    @{ Id="CAM_SKINCARE_01";  Clip="CAM 4.mp4"; MaxFrames=3000 }
    @{ Id="CAM_FRAGRANCE_01"; Clip="CAM 5.mp4"; MaxFrames=3000 }
)

# ── Step 1: Generate mock / demo events (always runs — keeps API warm) ────────
Write-Host "`n==> [1/3] Generating demo events (mock pipeline)" -ForegroundColor Cyan
python -m pipeline.mock_generator

Write-Host "==> Ingesting mock events"
python -m pipeline.feed_api data/generated_events.jsonl

if ($MockOnly) {
    Write-Host "`n==> Mock-only mode. Skipping CCTV pipeline." -ForegroundColor Yellow
    Write-Host "`n==> Metrics (mock data)"
    curl.exe -s "http://localhost:8000/stores/$Store/metrics" | python -m json.tool
    exit 0
}

# ── Step 2: Run CCTV pipeline for each camera ─────────────────────────────────
Write-Host "`n==> [2/3] Running CCTV detection pipeline" -ForegroundColor Cyan

# Clear previous real events
if (Test-Path $Out) { Remove-Item $Out }

$firstCam = $true
foreach ($cam in $Cameras) {
    $clip = Join-Path $ClipDir $cam.Clip
    if (-not (Test-Path $clip)) {
        Write-Host "  [SKIP] $($cam.Id) — clip not found: $clip" -ForegroundColor Yellow
        continue
    }
    Write-Host "  --> $($cam.Id)  ($($cam.Clip))"
    # First camera creates the file; subsequent cameras append so all events accumulate
    $appendFlag = if ($firstCam) { @() } else { @("--append") }
    python -m pipeline.detect `
        --clip       $clip `
        --store      $Store `
        --camera     $cam.Id `
        --start      $Start `
        --out        $Out `
        --conf       $Conf `
        --frame-step $Step `
        --max-frames $cam.MaxFrames `
        @appendFlag
    $firstCam = $false
}

# ── Step 3: Ingest real events + print metrics ────────────────────────────────
Write-Host "`n==> [3/3] Ingesting real events & showing metrics" -ForegroundColor Cyan

if (Test-Path $Out) {
    python -m pipeline.feed_api $Out
} else {
    Write-Host "  No real events file produced — metrics show mock data only." -ForegroundColor Yellow
}

Write-Host "`n==> /metrics"
curl.exe -s "http://localhost:8000/stores/$Store/metrics" | python -m json.tool

Write-Host "`n==> /funnel"
curl.exe -s "http://localhost:8000/stores/$Store/funnel" | python -m json.tool

Write-Host "`n==> /anomalies"
curl.exe -s "http://localhost:8000/stores/$Store/anomalies" | python -m json.tool
