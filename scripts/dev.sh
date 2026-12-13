#!/usr/bin/env bash
# Start the whole platform locally: API on :8000, web app on :5173.
# First run also creates the Python env, downloads the data and installs frontend packages.
#
#   ./scripts/dev.sh         optimised build of the web app (smooth playback; rebuilds on each start)
#   ./scripts/dev.sh --dev   development server with hot reload (slower: React's dev checks run every frame)
set -euo pipefail
MODE=${1:-}
cd "$(dirname "$0")/.."

if [ ! -d .venv ]; then
  echo "Creating Python environment…"
  uv venv --python 3.12 .venv
  uv pip install --python .venv -r pyproject.toml
fi

# A fresh copy: use the packaged data named in scripts/data-source.txt, if any, instead of an hours-long
# build (./scripts/data.sh pack makes a package). Steps below then find their outputs and are skipped.
if [ ! -e data/processed/fires.geojson ] && grep -v '^[[:space:]]*#' scripts/data-source.txt 2>/dev/null | grep -q .; then
  echo "Fetching packaged data (scripts/data-source.txt)…"
  ./scripts/data.sh fetch || echo "Could not fetch the package; building the data instead."
fi

# Each step runs only if its output is missing. Downloads are cached in data/raw/.
step() { local out=$1; shift; if [ ! -e "$out" ]; then echo "→ $*"; .venv/bin/python -m "$@"; fi; }
step data/processed/fires.geojson         pipeline.acquire
step data/processed/fires.geojson         pipeline.process
step data/processed/grid/grid.json        pipeline.grid
step data/processed/fire_weather.csv      pipeline.weather      # ERA5 via Open-Meteo (free, rate-limited)
step data/processed/fire_severity.csv     pipeline.severity     # Sentinel-2 dNBR, ~15 min
step data/processed/model_table.csv       pipeline.features
step data/processed/ml/results.json       ml.train
step data/processed/ml/risk_1km.tif       ml.risk
step data/processed/firms.csv             pipeline.firms        # NASA FIRMS satellite fire detections, 2001 onwards
step data/raw/chelsa/CHELSA_pr_12_1981-2010.tif pipeline.climate # CHELSA 1 km monthly climate normals
step data/processed/monthly_weather.csv   pipeline.monthly_weather  # ERA5 monthly weather, 0.5° grid, ~1 h first run
step data/processed/hex/hex_month.csv.gz  pipeline.hexcells     # H3 hexagon x month table
step data/processed/occurrence/results.json ml.occurrence       # fire likelihood per hexagon and month, ~15 min
step data/processed/validation/replays.json validation.replay   # replays large fires, ~10 min
step data/processed/validation/ensemble.json validation.ensemble  # burn-probability ensembles on the same fires, ~2 min

if [ ! -d frontend/node_modules ]; then
  echo "Installing frontend packages…"
  (cd frontend && npm install)
fi

.venv/bin/uvicorn backend.app.main:app --port 8000 &
API_PID=$!
trap 'kill "$API_PID" 2>/dev/null' EXIT

cd frontend
if [ "$MODE" = "--dev" ]; then
  echo "Open http://localhost:5173 (development server, hot reload)"
  npx vite --port 5173
else
  echo "Building the web app…"
  npx vite build --logLevel warn
  echo "Open http://localhost:5173"
  npx vite preview --port 5173 --strictPort  # serves frontend/dist; /api is proxied to :8000 (vite.config.ts)
fi
