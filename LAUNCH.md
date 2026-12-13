# Launching Ignis

How to get Ignis running on your own machine, from a fresh clone to a fire spreading on the map.

## 1. What you need

| Tool | Version | Check | Install |
|---|---|---|---|
| uv (Python manager) | any recent | `uv --version` | `curl -LsSf https://astral.sh/uv/install.sh \| sh` |
| Node.js | 20 or later | `node --version` | https://nodejs.org or `nvm install 22` |
| Disk space | several GB | | for downloaded and processed data |
| Internet | | | needed for the first build only |

You do not need any accounts or API keys. uv downloads Python 3.12 for you.

## 2. Start everything with one command

From the project folder:

```bash
./scripts/dev.sh
```

Then open **http://localhost:5173**.

The script does the following, and skips any step whose output already exists:

1. Creates the Python environment in `.venv/`.
2. Downloads and builds every dataset into `data/` (see section 3).
3. Installs the frontend packages into `frontend/node_modules/`.
4. Builds the web app and starts the API on port 8000 and the web app on port 5173.

Press `Ctrl+C` to stop both servers.

The script serves an optimised build of the web app, rebuilt on each start (a few seconds). If you
are changing the frontend code, use `./scripts/dev.sh --dev` instead: changes appear as you save, but
playback is less smooth, because React's development checks run on every frame. Measured with the
CPU slowed 4×: about 21 frames per second in development mode, 55 to 58 in the optimised build.

## 3. The first run takes an hour or more

On a fresh clone, `data/` does not exist. The script builds it in this order:

| Step | Output | Time (from scripts/dev.sh) |
|---|---|---|
| EFFIS fire history, boundaries | `data/processed/fires.geojson` | not stated |
| 100 m national grid: terrain, land cover, population, roads | `data/processed/grid/` | not stated |
| ERA5 weather and FWI per fire | `fire_weather.csv` | the slowest step, because the free weather API is rate-limited |
| Sentinel-2 burn severity | `fire_severity.csv` | about 15 min |
| Modelling table, large-fire model, risk layer | `model_table.csv`, `ml/` | not stated |
| NASA FIRMS detections, CHELSA climate, monthly weather | `firms.csv`, `monthly_weather.csv` | about 1 h for monthly weather |
| Hexagon table and fire-likelihood model | `hex/`, `occurrence/` | about 15 min |
| Historical fire replays and calibration | `validation/` | about 10 min |

If a step fails (for example, a download times out), run `./scripts/dev.sh` again. Finished steps
are skipped, and downloads are cached in `data/raw/`.

Every later start takes a few seconds: the data stays in `data/` and nothing is downloaded again.
Weather fetched in the Simulator and satellite imagery for a fire are also saved the first time.

### Packaged data: skip the build on a new machine

`data/` is not in git, so a fresh copy of the repo starts with no data. Instead of rebuilding, it can
download a package made from a finished build (about 210 MB for the December 2026 build: a few minutes on a typical connection).

**Make and publish a package** (on a machine with a complete build):

```bash
./scripts/data.sh pack
```

This writes `dist/ignis-data-<date>.tar.gz` and a `.sha256` file next to it. The package holds
`data/processed/` (everything the app reads), `data/raw/chelsa/` (checked by `dev.sh`), the cached
hourly weather, and `data/MANIFEST.json` (build time, git commit, and every file's size and SHA-256).
Upload it somewhere with a direct download link, for example a GitHub release:

```bash
gh release create data-20261212 dist/ignis-data-20261212.tar.gz --title "Ignis data 2026-12-12"
```

Then add the download URL and the SHA-256 (printed by `pack`) as two lines at the end of
`scripts/data-source.txt`, and commit that file.

**On a fresh copy**, `./scripts/dev.sh` sees there is no data, downloads the package, checks its
SHA-256, unpacks it, and skips the build. To do it by hand:

```bash
./scripts/data.sh fetch                          # the package named in scripts/data-source.txt
./scripts/data.sh fetch <URL or file> <SHA-256>  # any package
./scripts/data.sh fetch ... --force              # replace data that already exists
```

`fetch` refuses a package whose checksum does not match, or that contains anything outside `data/`.
Make a new package whenever you rebuild the data (for example after changing the pipeline or the
calibration), and update `scripts/data-source.txt`.

## 4. Run the pieces by hand

These are useful when you are developing, or when one step needs re-running.

```bash
# Python environment (once)
uv venv --python 3.12 .venv
uv pip install --python .venv -r pyproject.toml
uv pip install --python .venv pytest httpx      # only needed to run the tests

# One pipeline step (the full order is in scripts/dev.sh)
.venv/bin/python -m pipeline.grid

# API with auto-reload, on http://localhost:8000 (interactive docs at /docs)
.venv/bin/uvicorn backend.app.main:app --reload --port 8000

# Web app, in a second terminal: development server with hot reload
cd frontend && npm install && npx vite --port 5173
# or the optimised build, as dev.sh serves it
cd frontend && npx vite build && npx vite preview --port 5173
```

To rebuild a dataset, delete its output file (the second column in section 3) and run the script again.

## 5. Watch a simulated fire spread

1. Open the **Simulator** tab.
2. Click the map to place an ignition.
3. Optionally, click **Real weather (ERA5)** to load the hourly weather for that place and date.
4. Click **Run simulation**. The run takes a second or two, and the map zooms to fit the fire.
5. The run rewinds to ignition and plays at **10×** real time (ten simulated minutes every real
   minute). The controls are in the timeline at the bottom, for both hexagon and square grids:

   | Button | Key | What it does |
   |---|---|---|
   | ⏮ | | Back to ignition |
   | ⏪ | `,` or `<` | Slower: 1200×, 600×, 300×, 120×, 60×, 30×, 20×, 10×, 5×, 2×, 1× |
   | ▶ / ❚❚ | Space | Play or pause |
   | ⏩ | `.` or `>` | Faster, up to 1200× (a 12-hour run in 36 seconds) |
   | | ← → | Step 10 simulated minutes back or forward |

   The speed is shown next to the buttons. The readout on the right shows how much simulated time
   one real second covers and how long playback has left at the current speed. You can also drag
   along the timeline.

**Build-up from ignition** (under Model settings, on by default) makes a point ignition start slowly
and reach 90% of its full spread rate after about 20 minutes. It follows McAlpine and Wakimoto (1991)
and the Canadian FBP System (ST-X-3, equations 70 to 72). See
[docs/methodology/05-spread-simulator.md](docs/methodology/05-spread-simulator.md), section 6.

**Burn probability** (under the Run button) runs the same scenario 20, 30 or 50 times with wind,
humidity, the spread rate and the ignition point drawn from their uncertainty, and maps how often
each cell burned. The right-hand panel gives the likely range of burned area over time, the chance
that each village is reached and when, and which input drives the range. Thirty runs take one to two
seconds. Switch between **Single run** and **Burn probability** at the top of the map legend. On
past fires the real burned area fell inside the 10th–90th percentile range 84% of the time
(docs/VALIDATION.md).

**Test an intervention or firefighting.** Draw a firebreak, prescribed burn or backburn with the tools
above the map, or tick **Model firefighting** in section 4 and set crews, dozers and their arrival
times. Run again: the right-hand panel says whether each held ("Did it hold?") and compares the run
with the same fire with nothing done. Firebreak crossing, backburn escapes and line holding are
chances, so press **Burn probability** to see how often each works across many runs; the map legend
then switches between **With actions**, **Without** and **Change**. Firefighting results are
optimistic (docs/VALIDATION.md, firefighting check).

From the **History** tab, **Replay in simulator with this fire's real weather** loads a mapped fire
with its own hourly weather and duration and draws the mapped perimeter for comparison.

Every simulation is a hypothetical scenario, not a forecast.

## 6. Run the tests

```bash
.venv/bin/pytest -q
```

Tests that need built data skip when it is missing, except those in `tests/test_phase1.py`, which
fail until the first data build has finished.

## 7. Troubleshooting

| Problem | Fix |
|---|---|
| `uv: command not found` | Install uv (section 1), then open a new terminal. |
| Port 8000 or 5173 already in use | Stop the other process (`lsof -i :8000`), or change the port. If you move the API off 8000, also change the proxy in `frontend/vite.config.ts`. |
| The map loads but the panels say "Failed to fetch" | The API is not running or is still starting. Check the terminal for a Python error. |
| A weather step stops with HTTP 429 | The weather API rate limit. Wait a few minutes and run the script again. |
| Basemap is blank | Run `npx vite` from `frontend/` (not another folder), so the MapLibre worker is copied to `public/vendor/`. |
| First simulation is slow | numba compiles the engine on the first run and caches it. Later runs are fast. |

## 8. Another country

Set these environment variables before the first build (see `pipeline/config.py`), and use a fresh
`data/` folder:

```bash
COUNTRY_ISO3=GRC COUNTRY_ISO2=EL GEOFABRIK_REGION=europe/greece CRS_METRIC=EPSG:32634 ./scripts/dev.sh
```

The fuel mapping and calibration were made for Albania and should be checked for any other country.
