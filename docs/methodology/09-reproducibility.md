# 09 Reproducibility

Everything in the platform can be rebuilt from open data with one script, `scripts/dev.sh`, which
runs the pipeline steps in a fixed order and skips any step whose output already exists. This file
lists the steps, the commands to run them by hand, where each output lands, how to build another
country, and what the 29 automated tests check.

Code: `scripts/dev.sh`, `pyproject.toml`, `pipeline/config.py`, `tests/test_phase1.py`,
`tests/test_phases_2_7.py`.

## Requirements

- [uv](https://docs.astral.sh/uv/) and Python 3.12 (`dev.sh` creates `.venv` with `uv venv --python
  3.12`), Node 20 or later for the frontend.
- No accounts or API keys.
- Python dependencies are in `pyproject.toml` (among them geopandas, rasterio, catboost, shap,
  scikit-learn, numba, h3, fastapi). `uv.lock` pins the resolved versions.
- docs/ROADMAP.md notes the development machine was an Apple M1 with 8 GB RAM; the 100 m national
  grid (about 2.9 million cells in Albania) fits comfortably.

## Build order

`scripts/dev.sh` runs each step only if its output is missing:

| # | Command | Skipped if this exists | What it does | Main outputs |
|---|---|---|---|---|
| 1 | `python -m pipeline.acquire` | `data/processed/fires.geojson` | Downloads boundaries, EFFIS, DEM, WorldCover, WorldPop, OSM, each with a provenance file | `data/raw/...` |
| 2 | `python -m pipeline.process` | `data/processed/fires.geojson` | Cleans the fire record, joins regions, sets flags | `fires.geojson`, `fires_summary.json`, `adm0/1/2.geojson` |
| 3 | `python -m pipeline.grid` | `data/processed/grid/grid.json` | Builds the 100 m national grid layers and settlements | `grid/*.tif`, `grid/grid.json`, `places.geojson` |
| 4 | `python -m pipeline.weather` | `data/processed/fire_weather.csv` | ERA5 daily weather and FWI per fire (rate-limited free API) | `fire_weather.csv`, cache in `data/raw/weather/` |
| 5 | `python -m pipeline.severity` | `data/processed/fire_severity.csv` | Sentinel-2 dNBR for fires ≥ 100 ha since 2017 (option `--min-ha`) | `fire_severity.csv`, `severity/<fire_id>.png` |
| 6 | `python -m pipeline.features` | `data/processed/model_table.csv` | Builds the modelling table | `model_table.csv` |
| 7 | `python -m ml.train` | `data/processed/ml/results.json` | Cross-validation, final models, SHAP | `ml/results.json`, `ml/catboost_large.cbm`, `ml/catboost_area.cbm` |
| 8 | `python -m ml.risk` | `data/processed/ml/risk_1km.tif` | National risk layer | `ml/risk_1km.tif`, `ml/risk_reference.json` |
| 9 | `python -m pipeline.firms` | `data/processed/firms.csv` | NASA FIRMS satellite fire detections 2001 onwards | `firms.csv`, cache in `data/raw/firms/` |
| 10 | `python -m pipeline.climate` | `data/raw/chelsa/CHELSA_pr_12_1981-2010.tif` | CHELSA monthly normals, Albania window | `data/raw/chelsa/*.tif` |
| 11 | `python -m pipeline.monthly_weather` | `data/processed/monthly_weather.csv` | ERA5 daily series on a 0.5° grid summarised by month (about an hour the first time) | `monthly_weather.csv`, cache in `data/raw/weather_monthly/` |
| 12 | `python -m pipeline.hexcells` | `data/processed/hex/hex_month.csv.gz` | H3 resolution-7 hexagon by month table | `hex/hex_static.csv`, `hex/hex_month.csv.gz` |
| 13 | `python -m ml.occurrence` | `data/processed/occurrence/results.json` | Fire-likelihood model: validation, final model, SHAP, per-hexagon predictions | `occurrence/results.json`, `occurrence/occurrence.cbm`, `occurrence/predictions.npz`, `occurrence/explain.npz` |
| 14 | `python -m validation.replay` | `data/processed/validation/replays.json` | Replays fires ≥ 300 ha and fits the calibration (options `--min-ha`, `--limit`) | `validation/replays.json`, `validation/calibration.json`, hourly cache in `data/raw/weather/hourly/` |

All paths under `data/processed/` unless shown. On a fresh copy, if `scripts/data-source.txt` names a
package, `dev.sh` first downloads it with `scripts/data.sh fetch`, checks its SHA-256 and unpacks it,
so every step above finds its output and is skipped. `scripts/data.sh pack` makes such a package from
a finished build, with `data/MANIFEST.json` recording the build time, git commit and each file's
SHA-256. Then `dev.sh` installs the frontend packages if
needed and starts the API (`uvicorn backend.app.main:app --port 8000`). It then builds the web app
and serves the optimised build (`npx vite build`, then `npx vite preview --port 5173`), or with
`./scripts/dev.sh --dev` runs the development server with hot reload (`npx vite --port 5173`).

By hand, use the virtual environment's interpreter from the project root, for example
`.venv/bin/python -m pipeline.grid`, in the order above. Steps 1 and 2 share the same skip test, so
if `fires.geojson` exists neither runs. To rebuild a step, delete its output (or run it by hand).
`pipeline.acquire` also accepts step names (`boundaries`, `effis`, `dem`, `worldcover`, `worldpop`,
`osm`), and skips large files already downloaded.

On demand, outside `dev.sh`: `python -m pipeline.imagery <fire_id> ...` or `--largest N` pre-builds
before and after imagery; the API otherwise builds it on first request.

Timing (from README.md and the comments in `dev.sh`, not re-measured): a full first build takes about
an hour, mostly the rate-limited weather API; severity about 15 minutes; validation about 10 minutes.

## Determinism

- CatBoost and the random cross-validation use seed 42; spatial folds (`GroupKFold`) and the
  temporal split are deterministic.
- Validation replays run with spotting off, so they are deterministic.
- Simulator runs with spotting on are reproducible for a given `seed` (default 1).
- Downloads are not frozen: re-running `pipeline.acquire` on a later date fetches the current EFFIS
  archive and OSM snapshot, so counts can change. The provenance files record when each file was
  fetched. Weather and Sentinel-2 responses are cached on disk, so rebuilding from the cache repeats
  them exactly.
- `ml.risk` takes burn history relative to the last fire in the record, and `validation.replay`
  skips fires mapped in the last 10 days, so both depend on when the record was downloaded.

## Other countries

Set four environment variables before building (`pipeline/config.py`):

| Variable | Albania default | Meaning |
|---|---|---|
| `COUNTRY_ISO3` | `ALB` | geoBoundaries and WorldPop country code; also the file prefix |
| `COUNTRY_ISO2` | `AL` | EFFIS country code (EFFIS uses `EL` for Greece and `UK` for the United Kingdom) |
| `GEOFABRIK_REGION` | `europe/albania` | OpenStreetMap extract path on Geofabrik |
| `CRS_METRIC` | `EPSG:32634` | Projected CRS for metres; use the country's UTM zone |

Example from the config docstring:
`COUNTRY_ISO3=GRC COUNTRY_ISO2=EL GEOFABRIK_REGION=europe/greece CRS_METRIC=EPSG:32634`.

EFFIS covers Europe, the Middle East and North Africa; the other sources are global. Outside EFFIS
coverage another fire history (for example MODIS MCD64A1 burned area) would be needed. Some settings
remain Albania-specific in code and should be revisited: the fuel mapping and calibration (README.md),
the `Europe/Tirane` time zone used for ERA5 requests (`pipeline/weather.py`, `sim/era5.py`), and the
FWI day-length tables for about 46°N.

## Tests

Run with `.venv/bin/pytest -q`. pytest and httpx are in the `dev` dependency group of
`pyproject.toml`; `dev.sh` installs only the main dependencies, so on a fresh environment they may
need installing separately (for example `uv pip install --python .venv pytest httpx`). On the current build all 29 tests pass. Tests that need built data are skipped if
it is missing.

`tests/test_phase1.py` (needs the processed fire data):

| Test | Checks |
|---|---|
| `test_no_records_lost_in_processing` | Every raw EFFIS feature is in `fires.geojson`, and fire ids are unique |
| `test_missing_values_are_null_not_placeholder_text` | No `"<NA>"` or `"nan"` strings in the output |
| `test_stats_match_the_fires_on_the_map` (5 filter cases) | `/api/stats` and `/api/fires` describe the same set: counts, area, per-year and per-size totals |
| `test_filters_are_respected` | Year, county, area and month filters hold for every returned fire |
| `test_flagged_records_can_be_excluded` | Excluding flagged records removes zero-area and outside-Albania fires |
| `test_empty_selection_and_unknown_ids` | Empty selections return zero; unknown ids and layers return 404 |

`tests/test_phases_2_7.py`:

| Test | Checks |
|---|---|
| `test_rothermel_matches_behaveplus` (4 cases) | Head-fire spread for models 1, 4, 9, 10 against BehavePlus values (within 15-20%) |
| `test_rothermel_physics_directions` | Drier and windier is faster; no spread above the moisture of extinction |
| `test_flame_length_chaparral` | Model 4 flame length 5 to 7.5 m |
| `test_fwi_reference_day` | First day of the Van Wagner and Pickett (1985) example, within 0.2 |
| `test_engine_head_extent_matches_rothermel` | Engine head-fire extent equals Rothermel ROS × time within one cell |
| `test_engine_symmetry_and_slope` | Symmetric spread with no wind or slope; faster uphill |
| `test_firebreak_blocks_wide_and_is_breached_narrow` | A 30 m break stops grass fire; a 0.5 m break is crossed (Wilson 1988) |
| `test_prescribed_burn_and_regrowth` | Regrowth curve shape, and that treatment reduces burned area |
| `test_backburn_consumes_fuel_ahead_of_the_fire` | A backburn burns ahead and stops the main fire |
| `test_spotting_is_seeded` | Same seed, same result |
| `test_grid_layers_aligned` | Every grid layer has the same size and CRS as `grid.json` |
| `test_scenario_api_and_notes` | `/api/sim/run` defaults to hexagons; square runs return grids; burned area never decreases over time; an ignition at sea burns nothing and says why; no ignitions returns 400 |
| `test_model_table_has_no_outcome_leakage` | No EFFIS burned-area land cover, area or year among model inputs; the earliest fire has no burn history |
| `test_model_beats_baselines_out_of_sample` | CatBoost beats no-skill AP and AUC 0.5 under spatial and temporal validation; one per-fire record per modelled fire |
| `test_web_reprojection_keeps_zero_values` | Regression test: reprojection for the browser does not turn zeros into ones |
| `test_hex_engine_matches_square_scale_and_firebreak_holds` | Hex mesh has 30 neighbour columns (24 spread directions); hex and square areas within a factor of two; a ring of breaks holds |

`tests/test_interventions.py` (chapter 06):

| Test | Checks |
|---|---|
| `test_wilson_breach_model_matches_published_values` | 5,000 kW/m against a 1 m grass break gives 0.897, as in Wilson's nomogram; wider holds better, woody fuel and hotter fire cross more |
| `test_calibration_factor_slows_spread_but_not_flames` | Halving the spread factor shrinks the area, leaves intensity unchanged and halves the stored ROS |
| `test_narrow_breaks_are_breached_more_often_than_wide` | Over 12 seeds a 3 m break in shrub is crossed more often than a 12 m one; breach counts match the `how` grid |
| `test_same_seed_same_breaches` | Breaching is repeatable with a fixed seed |
| `test_held_backburn_stays_in_its_zone_and_stops_the_fire` | A low-intensity backburn never leaves its zone and stops the main fire |
| `test_burned_strip_is_a_gap_for_multi_cell_moves` | The main fire cannot hop over a one-cell backburn strip |
| `test_production_rates_follow_nwcg_tables` | Hand and dozer rates equal the NWCG table values; no dozer work above 55% slope |
| `test_firefighting_builds_line_and_reduces_area` | Crews build line and reduce area; zero resources, or resources arriving after the run, change nothing |
| `test_crews_cannot_hold_intense_fire` | A wind-driven chaparral head above 2,000 kW/m runs on despite ten crews and six dozers |
| `test_paired_ensemble_reports_the_effect_of_actions` | Paired ensembles return a baseline map, per-member baseline areas, outcome rates, and crews only remove burning |

What the tests do **not** check: the published metric values themselves (only that CatBoost beats
the baselines), the validation results, the risk layer values, or the correctness of downloaded data
beyond record counts.

## Where outputs land

```
data/raw/                     downloads, each with .provenance.json; weather caches
data/processed/
  fires.geojson               cleaned fire record (2,488 fires)
  fires_summary.json          counts, date range, flags
  adm0/1/2.geojson            boundaries
  places.geojson              named settlements
  grid/*.tif, grid.json       100 m national layers
  fire_weather.csv            ERA5 weather and FWI per fire
  fire_severity.csv           dNBR per large fire; severity/*.png images
  imagery/<fire_id>/          before and after Sentinel-2 frames (on demand)
  model_table.csv             one row per fire, 52 columns
  ml/                         results.json, catboost_*.cbm, risk_1km.tif, risk_reference.json
  validation/                 replays.json, calibration.json
```

The API documentation is served at http://localhost:8000/docs while the backend is running.
