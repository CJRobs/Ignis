# Methodology pack

This folder explains every method used in Ignis, the Albania wildfire platform, from the raw downloads to
the validation of the fire-spread simulator. It is written to be read from start to finish, and
every figure in it comes from the code, from the existing docs in `docs/`, or from the output files
under `data/processed/`.

The other files in `docs/` (DATA.md, MODEL.md, SIMULATION.md, VALIDATION.md, ROADMAP.md) are short
summaries. This pack is the long form: it says how each step works, which choices were made, and
what each step can and cannot show.

## Reading order

| File | What it covers | Main code |
|---|---|---|
| [01-data-sources.md](01-data-sources.md) | Every dataset, where it comes from, how it is fetched and processed, known limits | `pipeline/acquire.py`, `pipeline/process.py`, `pipeline/grid.py`, `pipeline/weather.py`, `pipeline/severity.py`, `pipeline/imagery.py` |
| [02-features.md](02-features.md) | The 35 model inputs, how each is measured, and the leakage rules | `pipeline/features.py`, `ml/train.py` |
| [03-ml-model.md](03-ml-model.md) | The large-fire model: targets, baselines, CatBoost, validation, SHAP, the national risk layer | `ml/train.py`, `ml/risk.py` |
| [04-fire-weather-index.md](04-fire-weather-index.md) | How the Canadian Fire Weather Index codes are computed from ERA5 | `pipeline/fwi.py`, `pipeline/weather.py` |
| [05-spread-simulator.md](05-spread-simulator.md) | Fuel models, Rothermel physics, the spread engine on squares and hexagons, weather, spotting, burn-probability ensembles | `sim/fuels.py`, `sim/rothermel.py`, `sim/engine.py`, `sim/hexgrid.py`, `sim/scenario.py`, `sim/era5.py`, `sim/ensemble.py` |
| [06-interventions-and-optimisation.md](06-interventions-and-optimisation.md) | Firebreaks (Wilson's breach model), prescribed burns, held backburns, firefighting (Alexander's limits, NWCG production rates), the baseline comparison, paired ensembles and the two searches | `sim/suppression.py`, `sim/scenario.py`, `sim/engine.py`, `sim/ensemble.py`, `sim/optimise.py`, `backend/app/sim_api.py` |
| [07-validation.md](07-validation.md) | Replaying historical fires, ignition estimation, IoU and area ratio, reference shapes, calibration, and the burn-probability ensemble check | `validation/replay.py`, `validation/ensemble.py` |
| [08-limitations-and-ethics.md](08-limitations-and-ethics.md) | All caveats in one place, and which claims the platform can and cannot support | all |
| [09-reproducibility.md](09-reproducibility.md) | How to rebuild everything, the tests, where outputs land, other countries | `scripts/dev.sh`, `tests/` |
| [10-fire-likelihood.md](10-fire-likelihood.md) | The fire-likelihood model: chance of a mapped wildfire starting in each hexagon each month, its inputs and validation | `pipeline/firms.py`, `pipeline/climate.py`, `pipeline/monthly_weather.py`, `pipeline/hexcells.py`, `ml/occurrence.py` |
| [11-trends-over-time.md](11-trends-over-time.md) | What is changing: 25 years of satellite detections, ten seasons of mapped fires and their fire weather as time series, with Theil-Sen trends and Mann-Kendall tests | `backend/app/trends_api.py` |

## The chain on one page

The platform is a chain of six steps. Each step reads the files the previous step wrote; only the
pipeline touches the internet.

```
 open data --> pipeline --> modelling table --> ML model --> national risk layer
                  |                                (associations, "estimated")
                  |
                  +--> 100 m landscape grid --> spread simulator --> interventions and searches
                                                       |                 ("simulated")
                                                       +--> validation replays --> calibration factor
                                                                 (simulated vs observed)
```

1. **Data** (`pipeline/`). EFFIS burnt-area perimeters for Albania (2,488 fires, 2016-04-17 to
   2026-11-05) are cleaned and joined to today's administrative boundaries. Terrain (Copernicus DEM),
   land cover (ESA WorldCover 2021), population (WorldPop 2020) and roads (OpenStreetMap) are put on
   one 100 m grid in UTM zone 34N. ERA5 reanalysis weather is fetched for each fire's first mapped
   day, and burn severity (dNBR) is measured from Sentinel-2 for large fires.
2. **Features** (`pipeline/features.py`). One row per fire with 35 inputs describing the weather on
   the day, the land within 1 km and 3 km, terrain, human access, earlier fires nearby and the day of
   year. Nothing measured on the fire's own outcome is allowed in.
3. **Model** (`ml/train.py`). CatBoost predicts whether a mapped fire reached 100 ha, and its area
   in log₁₀ hectares. It is compared with a no-skill baseline and a fire-weather-only baseline under
   spatial, temporal and random cross-validation. SHAP values describe what the model relies on.
4. **Risk layer** (`ml/risk.py`). The trained classifier is applied to every 1 km cell of Albania
   under one fixed "typical July-August fire day". The result is the modelled chance that a fire
   starting there would reach 100 ha. It is not the chance that a fire starts.
5. **Simulator** (`sim/`). Rothermel's surface fire model, with wind and slope, drives a
   minimum-travel-time spread engine on H3 hexagons (default) or 100 m squares. Fuel is assigned
   from land cover. Weather can be typed in (with a daily cycle) or loaded from hourly ERA5.
   Firebreaks, prescribed burns, backburns and firefighting act on the spread, each by a published
   rule; every run with them is compared with the same fire with nothing done, and an ensemble
   repeats the comparison under uncertain weather. Two searches rank firebreak positions and
   backburn lighting times.
6. **Validation** (`validation/replay.py`). 173 EFFIS fires of 300 ha or more are replayed with
   their own hourly weather from an estimated ignition point, and compared with the mapped
   perimeter. A single spread-rate factor (0.5) is fitted on 2016-2022 and tested on 2023-2026. The
   simulator's shapes are compared with a circle and a wind-stretched ellipse.

## Provenance labels

Every value in the platform carries one of four labels (README.md, "Principles"). The pack uses the
same four words.

| Label | Meaning | Examples |
|---|---|---|
| **observed** | Copied from a source dataset without change | EFFIS perimeters, dates and reported area; Copernicus DEM elevation; WorldCover class per cell |
| **derived** | Computed by this project from observed values by a stated rule | Slope and aspect, distance to roads, polygon area, land-cover shares within 3 km, burn history counts, dNBR |
| **estimated** | A model output, reanalysis or assumption: a best guess, not a measurement | ERA5 weather and the FWI codes computed from it, WorldPop population, the fuel model map, ignition points in validation, the ML probabilities and the risk layer |
| **simulated** | Output of the fire-spread simulator: a hypothetical scenario | Arrival times, burned area, intensity, flame length, intervention effects, search rankings |

Two rules follow from these labels and run through the whole platform: missing values stay missing
(nothing is filled in), and associations are not causes, simulations are not forecasts.

## Glossary

| Term | Meaning |
|---|---|
| **FWI System** | The Canadian Forest Fire Weather Index System (Van Wagner 1987). Six numbers computed day by day from temperature, humidity, wind and rain. See 04-fire-weather-index.md. |
| **FFMC** | Fine Fuel Moisture Code. Dryness of litter and fine dead fuels on the surface; reacts within a day. Higher is drier (maximum 101). |
| **DMC** | Duff Moisture Code. Dryness of loosely compacted organic layers a few centimetres deep; reacts over about two weeks. |
| **DC** | Drought Code. Dryness of deep compact organic layers and heavy fuels; reacts over weeks to months. A seasonal drought indicator. |
| **ISI** | Initial Spread Index. Combines FFMC and wind into an expected rate of spread, without fuel type. |
| **BUI** | Buildup Index. Combines DMC and DC into the total fuel available to burn. |
| **FWI** | Fire Weather Index. Combines ISI and BUI into one number for fire intensity. |
| **ROS** | Rate of spread, here in metres per minute. The head-fire ROS is the fastest, in the direction of the combined wind and slope push. |
| **Rothermel model** | Rothermel (1972) semi-empirical model of surface fire spread from fuel bed properties, moisture, wind and slope, with Albini (1976) corrections. The physics core of the simulator. |
| **Fuel model** | A standard set of fuel bed parameters (load, particle size, depth, moisture of extinction). The simulator uses Anderson (1982) models 1 to 10. |
| **Byram intensity, flame length** | Fireline intensity (kW per metre of fire front) and the flame length computed from it (Byram 1959). |
| **dNBR** | Differenced Normalised Burn Ratio. NBR = (NIR − SWIR2) / (NIR + SWIR2) from Sentinel-2 bands B08 and B12; dNBR = NBR before − NBR after. Higher means more severe burn. |
| **IoU** | Intersection over union: the area burned in both the simulated and mapped fire, divided by the area burned in either. 1 is a perfect match, 0 no overlap. |
| **Area ratio** | Simulated burned area divided by mapped burned area. 1 is right; 2 is double. |
| **AUC** | Area under the ROC curve. The chance that the model ranks a randomly chosen large fire above a randomly chosen small one. 0.5 is no skill, 1 is perfect. |
| **AP** | Average precision: area under the precision-recall curve. Compare it with the share of large fires (the base rate), which is what a no-skill model scores. |
| **Brier score** | Mean squared error of predicted probabilities. Lower is better. |
| **MAE (log₁₀)** | Mean absolute error of predicted log₁₀ area. 0.5 means a typical error of a factor of 10^0.5, about 3.2. |
| **SHAP** | SHapley Additive exPlanations. Splits each prediction into additive contributions from each input. Here computed with TreeExplainer, in log-odds. Describes the model, not the world. |
| **CatBoost** | A gradient-boosted decision tree library. |
| **H3** | Uber's global hexagonal grid. Resolution 10 cells average about 1.5 ha with edges of about 66 m. |
| **ERA5** | ECMWF's fifth-generation global reanalysis: a weather model constrained by observations, on a ~0.25° (~25 km) grid, hourly from 1940. Fetched here through the Open-Meteo archive API. |
| **EFFIS** | European Forest Fire Information System (European Commission, Copernicus Emergency Management Service). Maps burnt areas from satellite imagery. The source of the fire record. |
| **WorldCover** | ESA's 10 m global land cover map for 2021 (v200), 11 classes. |
| **Reanalysis** | A reconstruction of past weather by a numerical model that assimilates observations. Regional, not site-specific. |
| **Interior point** | A point guaranteed to lie inside a fire polygon (shapely `representative_point`). Used to locate each fire. Not the ignition point. |
| **ros_adj** | The single spread-rate multiplier fitted in validation (0.5). A correction factor, not physics. |
