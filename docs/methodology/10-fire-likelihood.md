# 10. Fire likelihood per hexagon and month

The fire-likelihood model estimates, for every H3 resolution-7 hexagon in Albania (about 5.2 km²)
and every month, the chance that an EFFIS-mapped wildfire starts there. It learns from the season,
the month's weather, the long-term climate, terrain, land cover, human access and past fire activity.
Code: `pipeline/firms.py`, `pipeline/climate.py`, `pipeline/monthly_weather.py`, `pipeline/hexcells.py`,
`ml/occurrence.py`; API `backend/app/occurrence_api.py`; view `frontend/src/components/LikelihoodView.tsx`.

## The question and the unit

- **Unit:** one hexagon in one calendar month, January 2017 to November 2026: 5,172 hexagons,
  615,468 hexagon-months.
- **Target:** an EFFIS fire whose interior point falls in the hexagon and whose first mapped date
  falls in the month. EFFIS does not record ignition points. Zero-area records are excluded.
  2016 is left out as the archive's first, sparse year (21 fires).
- **Positives:** 2,114 hexagon-months (0.343%).
- **Why resolution 7:** at resolution 8 (0.74 km²) only about 0.05% of rows would be positive, too
  rare to learn from.

Read the output as "the model's estimate of the chance a **mapped** fire (mostly over about 30 ha)
starts here this month, given the month's actual weather". It is not the chance of any ignition, and
maps of past months are hindcasts, not forecasts.

## Inputs (52)

| Group | Inputs | Source | Label |
|---|---|---|---|
| Season | calendar month, its sine and cosine | | derived |
| Weather of the month | max temperature (mean, anomaly, downscaled), min humidity, max wind, rain (total, ratio to normal, downscaled, previous 3 months), FWI mean and 90th percentile, days with FWI ≥ 30, Drought Code mean, wind direction (east and north components), wind steadiness, wind blowing up the slopes | ERA5 at the nearest of 22 points on a 0.5° grid (`monthly_weather.py`) | estimated |
| Climate normal | max temperature and rain for the calendar month, 1981-2010 | CHELSA V2.1, ~1 km, averaged over the hexagon | estimated |
| Terrain | altitude (mean, spread, range), slope (mean, steepest 10%), north- and east-facing, distance to sea | Copernicus DEM GLO-90 | derived |
| Land cover | shares of tree, shrub, grass, crop, built-up, bare, water, wetland; burnable share; share of the hexagon on land | ESA WorldCover 2021 | derived |
| Human access | population, distance to any road, main road, built-up land, farmland | WorldPop 2020, OpenStreetMap, WorldCover | derived |
| Fire history | MODIS detections in the hexagon and within 10 km (previous 5 calendar years), within 10 km in the same calendar month (previous 5 years), VIIRS in the hexagon and within 10 km (previous 3 years), EFFIS fires in the hexagon and within 10 km (previous 12 months) | NASA FIRMS, EFFIS | observed / derived |

How the less obvious inputs are built:

- **Downscaled temperature.** The CHELSA normal for the hexagon and month, plus the ERA5 point's
  anomaly that month (its value minus its own 2017-2025 mean for the calendar month). Downscaled rain
  is the CHELSA normal times the ERA5 ratio to normal. Monthly anomalies vary smoothly over tens of
  kilometres; the fine pattern (valleys warmer than ridges) comes from CHELSA.
- **Wind direction.** Each day's dominant direction (where the wind comes from), weighted by the
  day's maximum speed, averaged as a vector over the month. The east and north components and the
  vector length (steadiness: 1 = always the same direction) are inputs.
- **Wind blowing up the slopes.** The dot product of the wind-from vector with the direction the
  hexagon's slopes face (mean eastness and northness). Positive means wind from the north onto
  north-facing slopes, so blowing uphill.
- **Distance to farmland.** Mean, over the hexagon's 100 m cells, of the distance to the nearest
  WorldCover cropland cell (class 40). WorldCover does not separate pasture from natural grassland.
- **Within 10 km.** Hexagons whose centres lie within 10 km of this hexagon's centre.

**Leakage rules** (tested in `tests/test_phases_2_7.py::test_hex_history_uses_only_the_past`): fire
history only counts fires before the month starts (EFFIS: the 12 previous months; FIRMS: whole
calendar years before the target year). The year itself is not an input, so the model cannot learn
year-to-year mapping effort directly. The month's own weather is an input on purpose: it describes
conditions during the month, as a seasonal outlook or a reanalysis would.

## Models and validation

- **Seasonal rate only:** the training rate of each calendar month, the same everywhere.
- **Season + past satellite fires:** logistic regression on calendar month, log counts of MODIS
  detections within 10 km (all months and the same month), and the land share.
- **CatBoost, all inputs:** 700 trees, depth 6, learning rate 0.06, L2 5, seed 42, no class weights,
  so outputs stay readable as probabilities.

Two honest tests:

- **New years:** train 2017-2022, test 2023-2026 (243,084 hexagon-months, base rate 0.40%).
- **New places:** 5 folds grouped by 20 km blocks (all 615,468 rows, base rate 0.34%).

"Top 10%" is the share of test fires that fall in the tenth of hexagon-months the model ranks riskiest.

| Test | Model | AUC | Average precision | Top 10% | Expected / observed fires |
|---|---|---|---|---|---|
| New years | Seasonal rate | 0.784 | 0.0124 | 54% | 754 / 983 |
| | Season + satellite history | 0.798 | 0.0168 | 47% | 741 / 983 |
| | **CatBoost** | **0.848** | **0.0392** | **57%** | 794 / 983 |
| New places | Seasonal rate | 0.787 | 0.0100 | 38% | 2,114 / 2,114 |
| | Season + satellite history | 0.822 | 0.0162 | 51% | 2,091 / 2,114 |
| | **CatBoost** | **0.890** | **0.0502** | **68%** | 1,901 / 2,114 |

CatBoost roughly triples the average precision of the seasonal baseline on new years and multiplies
it by five on new places.

**Where it falls short.**

- **Whole seasons.** In the new-years test it expected 113 fires in 2023 (75 happened) and 148 in
  2024 (343 happened); 2025 and 2026 were close (268 vs 298, 266 vs 267). It ranks where and when
  well, but does not predict how severe a whole season will be.
- **Calibration.** In the new-years test, deciles 2 to 9 of predicted probability saw about 1.5 to 3
  times more fires than predicted; the top decile matched (2.32% predicted, 2.32% observed). The test
  years had more mapped fires than the training years. Its Brier score (0.00405) is no better than the
  seasonal baseline's (0.00401), so read the probabilities as a ranking first and as levels second.
- **By month** (new-years test), October (12 expected, 63 observed) and early spring were
  under-predicted, May over-predicted (17 vs 3).

**Season.** Over 2017-2025, the model's typical monthly probability per hexagon follows the record:
March 0.40% (observed 0.43%, the spring burning peak), July 0.73% (0.78%), August 1.39% (1.48%),
September 0.70% (0.73%), and under 0.1% in winter.

## What the model relies on (SHAP)

Mean |SHAP| on all 2,114 fires plus 30,000 random other rows, from the model fitted on all data.

By group (sum of mean |SHAP|): weather 1.50, history 0.78, land cover 0.47, terrain 0.40, season 0.33,
human access 0.30, climate 0.22. Weather leads partly because it has the most inputs (17).

Strongest single inputs: EFFIS fires within 10 km in the previous 12 months (0.257), season (month
cosine, 0.213), FWI month mean (0.210), FWI 90th percentile (0.157), max temperature anomaly (0.149),
MODIS detections within 10 km in the same month of the previous 5 years (0.134), Drought Code (0.127),
CHELSA normal max temperature (0.124), MODIS detections in the hexagon (0.123), rain vs normal (0.122).

- **Altitude** ranks low (mean altitude 48th of 52) because the CHELSA temperature normal, which is
  largely altitude, carries the same information.
- **Wind direction and distance to farmland** rank in the middle (north-south wind component 23rd,
  distance to farmland 30th, wind up the slopes 38th). Refitting the new-years test without the five
  new inputs, over three seeds, gave AUC 0.849-0.857 with them and 0.855-0.859 without, and average
  precision 0.036-0.040 either way: no measurable gain. Past satellite fire activity and land cover
  probably already mark where farmland and pasture burning happens. They are kept because they cost
  nothing and are physically meaningful.

## Outputs and the app

`data/processed/occurrence/`:

- `results.json`: metrics, calibration, importance, dependence samples and the seasonal profile.
- `occurrence.cbm`: the model fitted on all data.
- `predictions.npz`: the fitted probability and the spatial out-of-fold probability per hexagon and
  month, observed fires, and the typical month (2017-2025 average).
- `explain.npz`: SHAP contributions and input values per hexagon and calendar month, averaged over
  2017-2025.

In the app, Drivers → "Will a fire start?" maps the probability on fixed classes (< 0.1% to ≥ 30%)
so months can be compared, for a typical year or a given year's actual weather (with the hexagons
where a mapped fire started outlined). Clicking a hexagon shows its typical month-by-month chance,
its SHAP contributions for the chosen month, and a hand-off to ignite it in the simulator.

## Limitations

- Associations, not causes. Fire history and land cover stand in for where people burn pasture and
  stubble, which is not measured.
- The target is a mapped fire; small fires and agricultural burns mostly are not counted. Locations
  are interior points, not ignitions.
- Weather comes from 22 points about 50 km apart, downscaled with 1981-2010 normals.
- EFFIS mapping completeness may vary between years. FIRMS counts by year track EFFIS (both low in
  2018 and 2023), which suggests most of the swing is real.
- WorldCover is from 2021 and labels much maquis as tree or grass.
- The typical-year map averages fitted values over the training years; it is a description of the
  past decade, not a forecast.
