# 02 Features

The large-fire model uses 35 inputs in six groups: weather on the fire's first mapped day, fuel
(land cover around the fire), terrain, human access, earlier fires nearby, and day of year. Each
fire is located by an interior point of its mapped perimeter, and landscape inputs are measured in
fixed 1 km and 3 km circles around that point. This file lists every input exactly as named in the
code, and the rules that keep the fire's own outcome out of the inputs.

Code: `pipeline/features.py` (builds `data/processed/model_table.csv`), `pipeline/weather.py`
(weather columns), `ml/train.py` (the `FEATURES` dictionary that decides what the model sees).

## How a fire is located

Every landscape input is measured around the fire's **interior point** (`lon`, `lat`), the
`representative_point()` of its EFFIS polygon. It is always inside the burned area but it is not the
ignition point, which is unknown. The point is converted to UTM 34N and to a row and column of the
100 m grid.

- "Within 1 km" means a disk of radius 10 cells (1,000 m) on the 100 m grid.
- "Within 3 km" means a disk of radius 30 cells (3,000 m).
- "At the point" means the value of the single 100 m cell containing the point.

If the point were within 30 cells of the grid edge, its landscape inputs would be left empty. In the
current data no fire is affected (no missing elevation in `model_table.csv`).

## The 35 model inputs

Group names are the keys of `FEATURES` in `ml/train.py`. Labels are those defined in
[README.md](README.md): observed, derived, estimated.

### Weather (15), from `pipeline/weather.py`

All values are for the fire's first mapped date (`fire_date`) at the fire's ERA5 cell (the interior
point rounded to the nearest 0.25°). Days are local calendar days (Europe/Tirane).

| Column | Meaning | Units | How computed | Label |
|---|---|---|---|---|
| `tmax_c` | Maximum air temperature on the day | °C | ERA5 daily `temperature_2m_max` | estimated |
| `rh_min_pct` | Minimum relative humidity on the day | % | ERA5 daily `relative_humidity_2m_min` | estimated |
| `wind_max_kmh` | Maximum 10 m wind speed on the day | km/h | ERA5 daily `wind_speed_10m_max` | estimated |
| `gust_max_kmh` | Maximum 10 m gust on the day | km/h | ERA5 daily `wind_gusts_10m_max` | estimated |
| `precip_7d_mm` | Rain in the 7 days ending on the fire day (inclusive) | mm | Sum of daily `precipitation_sum`, last 7 rows up to and including `fire_date` | estimated |
| `precip_30d_mm` | Rain in the 30 days ending on the fire day | mm | As above, 30 rows | estimated |
| `precip_60d_mm` | Rain in the 60 days ending on the fire day | mm | As above, 60 rows | estimated |
| `days_since_rain` | Days since the last day with at least 1 mm of rain | days | `fire_date` minus the last date on or before it with ≥ 1 mm (0 if it rained on the day); empty if none in the series | estimated |
| `et0_30d_mm` | Reference evapotranspiration in the 30 days ending on the fire day | mm | Sum of daily `et0_fao_evapotranspiration` | estimated |
| `ffmc` | Fine Fuel Moisture Code | index | FWI System, see 04-fire-weather-index.md | estimated |
| `dmc` | Duff Moisture Code | index | FWI System | estimated |
| `dc` | Drought Code | index | FWI System | estimated |
| `isi` | Initial Spread Index | index | FWI System | estimated |
| `bui` | Buildup Index | index | FWI System | estimated |
| `fwi` | Fire Weather Index | index | FWI System | estimated |

Missing rain days in the ERA5 series are treated as zero in the rain sums (`fillna(0)`).

### Fuel (7), from WorldCover 2021 on the 100 m grid

| Column | Meaning | Units | How computed | Label |
|---|---|---|---|---|
| `lc_tree_3km` | Share of tree cover within 3 km | fraction 0-1 | Share of 100 m cells in the 3 km disk with WorldCover class 10 | derived |
| `lc_shrub_3km` | Share of shrubland within 3 km | fraction | Class 20 | derived |
| `lc_grass_3km` | Share of grassland within 3 km | fraction | Class 30 | derived |
| `lc_crop_3km` | Share of cropland within 3 km | fraction | Class 40 | derived |
| `lc_built_3km` | Share of built-up land within 3 km | fraction | Class 50 | derived |
| `burnable_1km` | Share of burnable land within 1 km | fraction | Classes 10, 20, 30, 40, 90 (tree, shrub, grass, crop, herbaceous wetland) in the 1 km disk | derived |
| `burnable_3km` | Share of burnable land within 3 km | fraction | Same classes, 3 km disk | derived |

docs/MODEL.md labels this group "observed (WorldCover)". The class of each 100 m cell is observed (it
is WorldCover's classification, aggregated by mode); the shares are computed by this project, so this
pack calls them derived.

### Terrain (6), from the Copernicus DEM and WorldCover

| Column | Meaning | Units | How computed | Label |
|---|---|---|---|---|
| `elevation_m` | Elevation at the point | m | DEM value of the 100 m cell | observed |
| `elev_range_1km` | Relief within 1 km | m | Maximum minus minimum elevation in the 1 km disk | derived |
| `slope_mean_1km` | Mean slope within 1 km | degrees | Mean of the Horn slope layer over the 1 km disk | derived |
| `northness` | How north-facing the slope at the point is | −1 to 1 | cos(aspect) at the point's cell | derived |
| `eastness` | How east-facing the slope at the point is | −1 to 1 | sin(aspect) at the point's cell | derived |
| `dist_sea_km` | Distance to the sea | km | Euclidean distance to the nearest grid cell that is WorldCover water (class 80) **and** outside the Albania mask | derived |

Two details worth knowing:
- Where slope is below 0.5° the aspect layer is set to 0, so flat cells get `northness` = 1 and
  `eastness` = 0, the same as a north-facing slope.
- "Sea" is defined as water outside the country mask. Within the 5 km grid buffer this also includes
  the non-Albanian parts of the border lakes (Shkodër/Skadar, Ohrid, Prespa) and any other permanent
  water in neighbouring countries, so for fires near those lakes the value is a distance to that
  water, not to the sea.

### Human access (4)

| Column | Meaning | Units | How computed | Label |
|---|---|---|---|---|
| `pop_3km` | People living within 3 km | people | Sum of WorldPop 2020 cells in the 3 km disk | estimated (WorldPop is a model) |
| `dist_road_m` | Distance to the nearest road or track | m | `dist_road` layer at the point (OSM vehicle roads and tracks) | derived |
| `dist_major_road_m` | Distance to the nearest main road | m | `dist_major_road` layer at the point (motorway to tertiary) | derived |
| `dist_built_m` | Distance to built-up land | m | `dist_built` layer at the point (WorldCover class 50) | derived |

### Burn history (2), from earlier EFFIS fires only

| Column | Meaning | Units | How computed | Label |
|---|---|---|---|---|
| `burned_3km_prev5y` | Share of the 3 km circle burned in the previous 5 years | fraction | Union of earlier perimeters intersected with a 3 km buffer of the point, divided by the buffer area | derived |
| `fires_10km_prev5y` | Number of earlier fires nearby in the previous 5 years | count | Count of earlier fires whose interior point lies within 10 km of this fire's interior point (see note) | derived |

"Earlier" means `final_date` before this fire's `fire_date`, and `fire_date` no more than 5 × 365
days before it. All EFFIS records count, including flagged and zero-area ones.

**Note on `fires_10km_prev5y`.** Until December 2026 the code counted the candidates of a spatial-index
query without an exact distance test, which matched fires whose bounding box touched the 20 km × 20 km
square around the point. It now counts earlier fires whose interior point is within a true 10 km disk,
the same definition the risk layer (`ml/risk.py`) uses, and a test checks it. The mean count fell from
34.2 to 26.4, close to the π/4 expected from square to disk. Retraining changed the scores by under
0.01 AUC and the feature stayed the strongest. In the modelling set the count ranges from 0 to 173
(median 14).

### Season (1)

| Column | Meaning | Units | How computed | Label |
|---|---|---|---|---|
| `doy` | Day of year of the first mapped date | 1-366 | From `fire_date` | derived |

## Columns in the table that the model does not use

`model_table.csv` has 52 columns. These are present but deliberately not model inputs:

| Column(s) | Why excluded |
|---|---|
| `area_ha` | The target |
| `year` | Excluded so the model cannot learn trends or the uneven yearly mapping coverage |
| `lon`, `lat`, `x`, `y`, `county` | Excluded so the model cannot memorise places. `x` and `y` are used only to form the spatial cross-validation blocks |
| `month` | Redundant with `doy` |
| `fire_date`, `fire_id`, `flagged` | Identifiers and the exclusion flag |
| `lc_bare_3km`, `lc_water_3km`, `lc_wetland_3km` | Computed but not in `FEATURES` (no reason given in code; bare and water are largely the complement of `burnable_3km`) |
| `wind_mean_kmh`, `wind_dir_deg`, `precip_mm` | Weather columns kept for display; not in `FEATURES` |

Also excluded at source (never merged into the table): the EFFIS land-cover breakdown `lc_*_pct`,
`natura2000_pct`, `duration_days`, `final_date`, perimeter and measured area, burn severity. All of
these are measured on the fire itself, after or during the outcome.

## Leakage rules

A feature must describe conditions **before or around** the fire, never its outcome
(docstring of `pipeline/features.py`):

1. **Fixed circles, not the perimeter.** Landscape inputs are measured in fixed 1 km and 3 km
   circles (or at a single cell) around the interior point, never over the burned polygon, so the
   size and shape of the fire do not set the area over which inputs are measured.
2. **Burn history uses only earlier fires**: fires that ended before this one started.
3. **Weather is for the first mapped date**, not averaged over the fire's duration.
4. **EFFIS land-cover shares are excluded**, because they are measured on the burned area.
5. **Year and location are excluded.**

`tests/test_phases_2_7.py::test_model_table_has_no_outcome_leakage` checks that no `lc_*_pct`
column, `area_ha` or `year` is among the model inputs, and that the earliest fire in the table has
zero burn history.

### Residual leakage and noise that the rules do not remove

Stated plainly, so nobody over-reads the rules:

- **The circles are centred inside the burn.** For a large fire much of the 1 km disk lies inside
  the burned area, and single-cell inputs (elevation, aspect, distances) are measured at a point
  that burned. The inputs are not measured *over* the perimeter, but they are not independent of
  where the fire went either. docs/MODEL.md's phrase "never inside its perimeter" should be read as
  "not over the perimeter".
- **WorldCover is from 2021.** For fires before 2021, land cover can show the landscape after
  burning (for example forest that became grass). The temporal validation (train 2016-2022, test
  2023-2026) is free of this for its test set, as the `ml/train.py` docstring says.
- **The interior point is not the ignition point.** This adds noise to every landscape input.
- **The fire-day weather is the first mapped date**, which is a satellite mapping date, not
  necessarily the ignition day.
