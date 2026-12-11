# Architecture and roadmap

## Architecture

```
            ┌──────────────── pipeline/ (Python, offline) ────────────────┐
 open data →│ acquire.py → data/raw/ (+ provenance) → process.py → data/processed/ │
            └──────────────────────────────────────────────────────────────┘
                                         │
                       backend/ FastAPI  │  filtering, statistics, (later) models and simulation runs
                                         ▼
                       frontend/ React + MapLibre + deck.gl + Plotly
```

- **pipeline** is the only code that touches the internet. Everything downstream reads processed files.
- **backend** owns all calculations. The frontend draws what the API returns and computes no statistics
  of its own, apart from the timeline's monthly totals over the same records.
- **sim/** is the simulation package, with no web dependencies: fuels, Rothermel physics, the
  spread engine, scenarios (landscape window + weather + interventions) and the intervention search.
  The backend wraps it; `validation/` runs it in batch.
- **ml/** trains and explains the large-fire model and builds the national risk layer.
- **validation/** replays historical fires through `sim/` and fits the spread calibration.
- **Coordinate systems:** EPSG:4326 for storage and display; UTM 34N (EPSG:32634) for anything measured
  in metres, including the simulation grid.

## Phases

| Phase | Deliverable | Status |
|---|---|---|
| 1. Foundation | Repo, pipeline, EFFIS + boundaries, historical map, analytics, timeline | **Done** |
| 2. Geospatial intelligence | Terrain, land cover/fuel, weather per fire (ERA5 + FWI), OSM roads/settlements, population, burn severity (dNBR) | **Done**: `pipeline/grid.py`, `weather.py`, `severity.py` |
| 3. Machine learning | Modelling table, baselines, CatBoost, SHAP, spatial and temporal cross-validation, risk layer | **Done**: `pipeline/features.py`, `ml/` |
| 4. Simulation engine | 100 m grid, Rothermel spread, wind, slope, moisture, hourly weather, spotting | **Done**: `sim/` |
| 5. Interactive simulation | Ignition, weather controls (manual or ERA5), live animation, timeline playback, live charts | **Done**: Simulator tab |
| 6. Interventions | Firebreaks, prescribed burning with regrowth, tactical backburning, comparison with the same fire untreated | **Done** |
| 7. Validation and optimisation | Replay historical fires (IoU, area error), calibration, firebreak placement and backburn timing search | **Done**: `validation/`, `sim/optimise.py` |

## What would most improve it next

1. **Ignition points from NASA FIRMS** (free key): earliest hotspot per fire, replacing the upwind-end estimate.
2. **A better fuel map**: CORINE Land Cover (needs an EU login) or field-plot calibration of the
   maquis models; WorldCover under-labels shrubland.
3. **Terrain-adjusted wind** (WindNinja-style) instead of one wind for the whole domain.
4. **Crown fire** (Van Wagner / Scott and Reinhardt) for pine forests.
5. **Suppression**: even a simple containment rate would make fixed-duration replays fairer.
6. **More ensembles**: spotting is random; intervention rankings should be averaged over seeds.

## Phase 2 plan and data availability

| Need | Source | Access | Notes |
|---|---|---|---|
| Elevation, slope, aspect, ruggedness | Copernicus DEM GLO-30 | AWS open data, no account | 30 m, resample to 100 m for the grid |
| Land cover | ESA WorldCover 2021 | AWS open data, no account | 10 m, 11 classes |
| Fuel model | Derived from WorldCover + EFFIS land-cover classes | n/a | **No national fuel map exists for Albania.** Mapping land cover to Scott & Burgan fuel models is an assumption, documented and testable in Phase 7 |
| Weather per fire | ERA5 / ERA5-Land | Copernicus CDS (free account) or Open-Meteo historical API (ERA5-based, no key) | Hourly: temperature, humidity, wind, precipitation; antecedent rainfall |
| Vegetation dryness | Sentinel-2 (NDMI), MODIS | Copernicus Data Space (free account) or Earth Search STAC (no account) | |
| Burn severity | Sentinel-2 dNBR | as above | Sentinel-2 imagery exists from 2015, so it matches the EFFIS record |
| Active fire detections | NASA FIRMS (MODIS 2000+, VIIRS 2012+) | Free MAP_KEY | Extends history before 2016; approximates ignition time and place |
| Roads, settlements, municipalities | OpenStreetMap (Geofabrik Albania extract) | No account | |
| Population | WorldPop 100 m | No account | |

**Accounts used:** none. Everything was downloaded anonymously. FIRMS (free MAP_KEY) is the main
dataset not yet used.

## Hardware note

Development machine: Apple M1, 8 GB RAM. Albania at 100 m is about 2.9 million cells, which fits
comfortably. The 30 m DEM and 10 m land cover will be processed in tiles and aggregated, not loaded whole.
