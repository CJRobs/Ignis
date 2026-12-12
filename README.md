# Ignis

Wildfire intelligence and simulation for Albania.

An interactive platform that combines historical wildfire evidence, machine learning and
physically based fire-spread simulation for Albania. Simulated results are hypothetical
scenarios for planning and learning, not operational forecasts.

**Status: Phases 1–7 complete.** See [docs/ROADMAP.md](docs/ROADMAP.md).

## Run it

```bash
./scripts/dev.sh
```

Then open http://localhost:5173. On a fresh checkout the script creates the Python environment,
downloads and builds every dataset (each step is skipped if its output exists), installs the
frontend and starts both servers. A full first build takes about an hour, mostly because the
free weather API is rate-limited.

Requirements: [uv](https://docs.astral.sh/uv/) and Node 20 or later. No accounts or API keys.
Step-by-step instructions, playback controls and troubleshooting: [LAUNCH.md](LAUNCH.md). To skip
the build on a new machine, `./scripts/data.sh pack` packages a finished build and `dev.sh` fetches
it on a fresh copy (LAUNCH.md, "Packaged data").

## The four modes

| Tab | What it shows | Values are |
|---|---|---|
| **History** | 2,488 EFFIS fires 2016–2026: filters, perimeters, analytics, monthly timeline. Landscape layers (fuel, terrain, population, burn history, risk). Click a fire for its weather, burn severity and model prediction. | observed / derived |
| **Drivers (ML)** | Which conditions are associated with fires reaching 100 ha. CatBoost against baselines under spatial, temporal and random validation; SHAP importance and dependence; national risk layer. | estimated |
| **Simulator** | Click to ignite, set weather by hand or load real ERA5 weather, draw firebreaks, prescribed burns and backburns, and watch the fire spread from ignition with play, pause, rewind and fast forward (1× to 1200× real time, starting at 10×). Every run is compared with the same fire without interventions. Includes firebreak placement and backburn timing searches. | simulated |
| **Validation** | Large historical fires replayed with their own weather and compared with the mapped perimeter (IoU, area ratio), against circle and wind-ellipse reference models; the calibration curve. | simulated vs observed |

## Layout

```
pipeline/    data acquisition and processing: EFFIS, boundaries, DEM, WorldCover, WorldPop, OSM,
             100 m grid, ERA5 weather + FWI, Sentinel-2 dNBR, modelling table
ml/          large-fire model (CatBoost, SHAP, cross-validation) and national risk layer
sim/         fuels, Rothermel physics, spread engine, scenarios, intervention search
validation/  historical replays and calibration
backend/     FastAPI: filtering, statistics, simulation and results endpoints
frontend/    React + TypeScript + MapLibre + deck.gl + Plotly
tests/       data integrity, physics against reference values, engine, interventions, API
docs/        DATA.md (sources, limits), MODEL.md, SIMULATION.md, VALIDATION.md, ROADMAP.md
```

Run the pieces by hand with `.venv/bin/python -m pipeline.grid` (and so on, in the order in
`scripts/dev.sh`); tests with `.venv/bin/pytest -q`; API docs at http://localhost:8000/docs.

## Other countries

Set `COUNTRY_ISO3`, `COUNTRY_ISO2`, `GEOFABRIK_REGION` and `CRS_METRIC` (see `pipeline/config.py`)
to build any country EFFIS covers (Europe, the Middle East, North Africa). Every other source is
global. Elsewhere, the fire history would need another source such as MODIS MCD64A1 burned area.
The fuel mapping and the calibration were made for Albania and should be revisited.

## Principles

- Real, open data only. Missing values stay missing; nothing is fabricated.
- Every value is labelled **observed**, **derived**, **estimated** (reanalysis, model output or an
  assumption) or **simulated**.
- Models are judged on data they did not see (spatial and temporal splits, held-out years).
- Associations are not causes, and simulations are not forecasts. The interface says so where it matters.
