# 01 Data sources

The platform uses only open data that can be downloaded without an account: EFFIS fire perimeters,
geoBoundaries, the Copernicus DEM, ESA WorldCover, WorldPop, OpenStreetMap, ERA5 weather through
Open-Meteo, and Sentinel-2 imagery through Element 84 Earth Search. This file lists each dataset,
how it is fetched and processed, and what it cannot tell us.

Code: `pipeline/config.py`, `pipeline/acquire.py`, `pipeline/process.py`, `pipeline/grid.py`,
`pipeline/weather.py`, `pipeline/severity.py`, `pipeline/imagery.py`, `sim/era5.py`.

## Principles of acquisition

- `pipeline/acquire.py` is, with the weather, severity and imagery steps, the only code that
  touches the internet. Everything downstream reads files in `data/raw/` and `data/processed/`.
- Every download through `acquire.py` writes a `<file>.provenance.json` next to it with the exact
  URL, download time (UTC), size in bytes, licence string and, where relevant, feature count, CRS and
  resolution. ERA5 daily responses store the same kind of record inside the cached JSON
  (`_provenance`).
- Large files are streamed to a `.part` file and renamed only when complete; a file already present
  is not downloaded again.
- No account or API key is used anywhere (docs/ROADMAP.md, "Accounts used: none").

## Dataset register

| Dataset | Provider | Used for | Resolution | Coverage | Licence (as recorded in code or docs) | Fetched by |
|---|---|---|---|---|---|---|
| EFFIS burnt areas, WFS layer `modis.ba.poly` | European Commission, Copernicus EMS | Fire perimeters, first and last mapped dates, reported area, EFFIS land-cover breakdown, Natura 2000 share | Perimeter polygons (mapped from MODIS 250 m and Sentinel-2 imagery, per docs/DATA.md) | Albania 2016-04-17 to 2026-11-05: 2,488 fires at download (`fires_summary.json`) | "European Commission / Copernicus EMS, free reuse with attribution" | `acquire.effis` |
| geoBoundaries gbOpen ALB ADM0, ADM1, ADM2 | William & Mary geoLab | Country outline, 12 counties (qarqe), 36 pre-2015 districts (rrethe) | Vector | ADM0 2003; ADM1 and ADM2 2021 (docs/DATA.md) | CC BY 4.0 (read from the geoBoundaries API metadata) | `acquire.boundaries` |
| Copernicus DEM GLO-90 (DSM) | ESA / Airbus, Copernicus, AWS open data | Elevation; slope and aspect derived | 90 m, 1° tiles | Global land | Copernicus DEM licence, free with attribution | `acquire.dem` |
| ESA WorldCover 2021 v200 | ESA, AWS open data | Land cover (11 classes): fuel map, land-cover shares, built-up distance, sea | 10 m, 3° tiles | 2021 | CC BY 4.0 | `acquire.worldcover` |
| WorldPop Global 2000-2020, unconstrained, 2020 | University of Southampton | People per 100 m cell | 3 arc-seconds (~100 m) | 2020 | CC BY 4.0 | `acquire.worldpop` |
| OpenStreetMap, Geofabrik extract `europe/albania` | OSM contributors | Roads and tracks, named settlements | Vector | Snapshot at download | ODbL 1.0 | `acquire.osm` |
| ERA5 reanalysis via the Open-Meteo archive API | ECMWF / Copernicus C3S, served by Open-Meteo | Daily fire-day weather and FWI per fire; hourly weather for the simulator and replays | ~0.25° (~25 km) | 1940 to about five days before today | CC BY 4.0 | `pipeline/weather.py` (daily), `sim/era5.py` (hourly) |
| NASA FIRMS active fire detections, yearly country files (MODIS Collection 6.1; VIIRS S-NPP 375 m) | NASA LANCE / FIRMS | Past fire activity around each hexagon (fire-likelihood model) | MODIS 1 km, VIIRS 375 m pixels | MODIS 2001-2025, VIIRS 2012-2025 (2026 not yet published as a yearly file): 62,516 vegetation-fire detections kept | NASA open data, cite FIRMS | `pipeline/firms.py` |
| CHELSA V2.1 monthly climatologies 1981-2010 (tasmax, pr) | WSL, Karger et al. 2017 | Fine-scale monthly normal of maximum temperature and rain (fire-likelihood model) | 30 arc-seconds (~1 km) | Global land; only the Albania window is read | CC BY 4.0 | `pipeline/climate.py` |
| ERA5 daily series on a 0.5° grid via Open-Meteo | ECMWF / Copernicus C3S, served by Open-Meteo | Monthly weather, wind direction and FWI statistics (fire-likelihood model) | 22 points at 0.5° | September 2016 to the last complete month | CC BY 4.0 | `pipeline/monthly_weather.py` |
| Sentinel-2 L2A via Element 84 Earth Search (STAC on AWS) | ESA Copernicus | Burn severity (dNBR); before and after images | 20 m (B08, B12, SCL) for dNBR; 10 m rendering grid for images | 2017 onwards used for dNBR | Copernicus open licence | `pipeline/severity.py`, `pipeline/imagery.py` |

Basemaps in the web app (CARTO Dark Matter, Esri World Imagery, OpenTopoMap) are for display only
and are not analysed (docs/DATA.md).

## EFFIS fire record

**Fetch.** `acquire.effis` sends one WFS `GetFeature` request (version 1.1.0, GeoJSON output) to
`https://maps.effis.emergency.copernicus.eu/effis` for layer `ms:modis.ba.poly`, filtered by
`COUNTRY = AL`. The near-real-time layer `effis.nrt.ba.poly` is not used: it is global, has no
attributes and cannot be filtered by country, and the archive layer already includes the current
season.

**Process** (`pipeline/process.py`). One row per EFFIS feature; no rows are dropped (a test checks
this, see 09-reproducibility.md).

| Field | Label | How |
|---|---|---|
| `fire_id` | observed | `"EFFIS-" + id` |
| `fire_date`, `final_date` | observed | EFFIS `FIREDATE`, `FINALDATE`, truncated to the day |
| `area_ha_reported` | observed | EFFIS `AREA_HA` |
| `natura2000_pct` | observed | EFFIS `PERCNA2K` |
| `lc_*_pct` (9 columns) | observed | EFFIS land-cover breakdown of the burned area (broadleaf, coniferous, mixed forest, sclerophyllous shrub, transitional woodland-shrub, other natural, agricultural, artificial, other) |
| `effis_province`, `effis_commune` | observed | EFFIS labels, kept for reference only |
| `year`, `month`, `season`, `doy` | derived | From `fire_date`. Seasons: Dec-Feb winter, Mar-May spring, Jun-Aug summer, Sep-Nov autumn |
| `duration_days` | derived | `final_date − fire_date + 1`. These are mapping dates, so this is a lower bound on burning time |
| `area_ha_geom`, `perimeter_km` | derived | Measured on the polygon in UTM 34N (EPSG:32634) |
| `lon`, `lat` | derived | `representative_point()` of the polygon: always inside it, **not the ignition point** |
| `county`, `district` | derived | Spatial join of that point to geoBoundaries ADM1 and ADM2 |
| `size_class` | derived | Bins: <30, 30-100, 100-500, 500-1,000, >1,000 ha |
| `dominant_landcover` | derived | EFFIS class with the largest share; null if EFFIS gives no breakdown |
| `flag_outside_albania` | derived | Interior point falls outside every county (6 fires) |
| `flag_zero_area` | derived | Reported area 0 ha (33 fires) |
| `flag_area_mismatch` | derived | Measured and reported area differ by more than 25% and more than 5 ha (0 fires) |

Flagged records stay in the data. Geometries are repaired with `make_valid`. For the browser file
the perimeters are simplified with a tolerance of 0.0001° (about 10 m).

Summary (`data/processed/fires_summary.json`): 2,488 fires, first 2016-04-17, last 2026-11-05,
summed reported area 278,868 ha (this counts land that burned more than once each time).

Fires per year (counted from `fires.geojson`): 2016: 21, 2017: 224, 2018: 14, 2019: 111, 2020: 264,
2021: 329, 2022: 307, 2023: 80, 2024: 453, 2025: 351, 2026: 334.

Size classes: <30 ha 1,327; 30-100 ha 664; 100-500 ha 393; 500-1,000 ha 58; >1,000 ha 46.

## Administrative boundaries

`acquire.boundaries` calls the geoBoundaries API for each level and downloads the GeoJSON it points
to. `process.load_boundaries` merges multi-part districts by name. Region fields on each fire come
from our own spatial join, because EFFIS province labels are out of date: 496 fires are labelled
"Korcë" by EFFIS but only 88 fires fall in today's Korçë county (checked against `fires.geojson`).

## The 100 m national grid

`pipeline/grid.py` puts every raster on one grid: UTM 34N (EPSG:32634), 100 m cells, the country
outline plus a 5 km buffer, 1,599 columns × 3,454 rows, 2,876,583 cells inside Albania
(`data/processed/grid/grid.json`).

| Layer | Label | How it is made |
|---|---|---|
| `mask` | derived | 1 inside the ADM0 outline |
| `elevation` | observed | Copernicus DEM GLO-90 tiles mosaicked and reprojected bilinearly to 100 m |
| `slope` | derived | Horn (1981) slope in degrees on the 100 m DEM |
| `aspect` | derived | Compass bearing of the downhill direction; set to 0 where slope < 0.5° |
| `landcover` | observed | WorldCover 10 m, most common class in each 100 m cell (mode resampling). Cells outside every tile are set to 80 (water), since in practice that is open sea |
| `fuel` | estimated | Fuel model assigned from land cover (`sim/fuels.py`, see 05-spread-simulator.md) |
| `population` | estimated | WorldPop people per pixel summed into each 100 m cell (sum resampling). Grid total 2,804,909 |
| `dist_road` | derived | Euclidean distance (m) to the nearest OSM road or track usable by vehicles |
| `dist_major_road` | derived | Distance to the nearest motorway, trunk, primary, secondary or tertiary road (and their links) |
| `dist_built` | derived | Distance to the nearest WorldCover built-up cell (class 50) |
| `burn_count` | derived | Number of EFFIS perimeters (area > 0) covering the cell |
| `last_burn_year` | derived | Year of the most recent EFFIS fire covering the cell (0 = never) |

Why GLO-90 and not GLO-30: the analysis grid is 100 m, so 90 m data is the right scale and a tenth
of the download (docstring of `acquire.dem`). docs/ROADMAP.md's Phase 2 plan table still mentions
GLO-30; the code uses GLO-90.

Roads: OSM `highway` values counted as vehicle roads are motorway, trunk, primary, secondary,
tertiary, unclassified, residential, the five `_link` types, living_street, service, track and road.
Lines are rasterised with `all_touched=True` before the distance transform. Settlements are OSM
points tagged `place` = city, town or village with a name: 3,036 (11 cities, 53 towns, 2,972
villages) in `data/processed/places.geojson`.

## ERA5 daily weather per fire

`pipeline/weather.py`. For each fire, the interior point is rounded to the nearest 0.25° ERA5 cell.
Fires are grouped by cell and year (67 distinct cells were used), and each group is fetched once as a
continuous daily series from Open-Meteo with `models=era5` and `timezone=Europe/Tirane`. The series
starts on 1 March of that year or 90 days before the group's first fire, whichever is earlier, and
ends at the group's last fire (or six days before today, since ERA5 lags real time). The long series
also spins up the FWI codes (see 04-fire-weather-index.md).

Daily variables requested: maximum 2 m temperature, minimum relative humidity, maximum and mean
10 m wind, maximum gust, dominant wind direction, precipitation sum, FAO reference
evapotranspiration.

The tool is polite to the free API: it caches every response in `data/raw/weather/`, waits one
second between requests, backs off 30, 60, 90 s ... on HTTP 429, and retries network errors.

Output `data/processed/fire_weather.csv`: one row per fire (2,488 rows, all fires have weather).
Columns are listed in 02-features.md. FWI spin-up length per fire ranges from 90 to 401 days
(median 183).

All weather values are **estimated**: ERA5 describes the weather of a ~25 km cell, not the fire
site.

## ERA5 hourly weather

`sim/era5.py` fetches hourly 2 m temperature, relative humidity, 10 m wind speed and direction, and
precipitation for one point and date range, local time (Europe/Tirane), cached in
`data/raw/weather/hourly/`. It is used by the Simulator's "real weather" mode (API
`GET /api/sim/weather`) and by every validation replay.

## Burn severity (dNBR)

`pipeline/severity.py`, for every fire of at least 100 ha from 2017 onwards (487 fires):

1. Search Earth Search STAC (`sentinel-2-l2a`) over the fire's bounding box (plus 0.005°) for scenes
   with less than 40% cloud in the 60 days before `fire_date` and the 60 days after `final_date`.
2. Read B08 (NIR), B12 (SWIR2) and the scene classification layer (SCL) at 20 m. Mask SCL classes
   0, 1, 3, 6, 8, 9, 10, 11 (no data, saturated, cloud shadow, water, medium and high cloud
   probability, cirrus, snow) and very dark pixels (NIR + SWIR2 < 0.02).
3. Try up to eight candidates from the nearest date outwards and keep the first with at least 70%
   valid pixels inside the perimeter.
4. NBR = (NIR − SWIR2) / (NIR + SWIR2); dNBR = NBR before − NBR after. If the two scenes are on
   different tiles or UTM zones, the after scene is resampled onto the before scene's grid.
5. Classes follow Key and Benson (2006): unburned < 0.10, low 0.10-0.27, moderate 0.27-0.66
   (moderate-low and moderate-high combined), high ≥ 0.66.

Output `data/processed/fire_severity.csv`: 442 of 487 fires measured; 30 had no clear scene before
and 15 none after. Across the measured fires the median share of high-severity pixels is 18.8% and
the median of per-fire mean dNBR is 0.40. dNBR is **derived** from observed imagery. It is shown in
the History tab for each fire; it is not a model input.

## Before and after imagery

`pipeline/imagery.py`, built on request through the API (`GET /api/imagery/{fire_id}`) and cached in
`data/processed/imagery/<fire_id>/`. Scenes are searched from 40 days before the first mapped date to
70 days after the last, from Sentinel-2 L2A Collection 1 first and the older L2A collection where
Collection 1 has gaps (STAC cloud filter < 70%). One scene per date is kept if, over the fire's
surroundings, at most 20% is cloud or shadow (SCL 3, 8, 9, 10) and at most 2% is missing. At most 14
frames are kept; if there are more, the last clear date before the fire and the first after it are
always kept and the rest are sampled evenly. Each frame is rendered in true colour (bands 4-3-2) and
SWIR false colour (12-8A-4) on one shared UTM grid at 10 m (or coarser so the image is at most 900
pixels wide). Imagery is **observed**; it is for looking at, not for analysis.

## Data for the fire-likelihood model

**NASA FIRMS** (`pipeline/firms.py`). One CSV per sensor, year and country, downloaded without a key
from `firms.modaps.eosdis.nasa.gov/data/country/`. A detection is a satellite pixel hotter than its
surroundings during an overpass: a fire burning at that moment, of any size, including agricultural
and pasture burning. Kept: MODIS confidence ≥ 30, VIIRS confidence nominal or high, and type 0
("presumed vegetation fire"). Counts by year track the EFFIS record (low in 2018 and 2023, high in
2017, 2021 and 2024), which supports reading EFFIS's year-to-year swings as real rather than as
changes in mapping effort. The current year needs a FIRMS key and is left out; the model's history
inputs only use whole calendar years before the target year, so this does not matter.

**CHELSA** (`pipeline/climate.py`). Mean daily maximum temperature and total rain for each calendar
month, 1981-2010, at about 1 km. CHELSA downscales reanalysis with terrain, so it shows that valleys
are warmer than ridges and windward slopes wetter. Each global file is read only over Albania
through HTTP range requests.

**Monthly ERA5** (`pipeline/monthly_weather.py`). For each of 22 points on a 0.5° grid whose box
touches Albania, one continuous daily series from 1 September 2016 (maximum temperature, minimum
humidity, maximum wind, dominant wind direction, rain). The Fire Weather Index system is run through
it day by day (no overwintering), and each month is summarised: means, rain total and its ratio to
the point's normal for that month, rain in the three months before, FWI mean, 90th percentile and
days ≥ 30, Drought Code mean, and the speed-weighted mean wind direction (east and north components
and steadiness). Why 0.5°: a ten-year daily series costs about 270 calls of Open-Meteo's free daily
allowance per point, so the ~50 land points at ERA5's native 0.25° would not fit. Month-to-month
weather anomalies vary smoothly over tens of kilometres, and the fine pattern comes from CHELSA.

## Known limits of the data

These are taken from docs/DATA.md and checked where possible against the outputs.

1. **Coverage starts in 2016.** The public EFFIS WFS holds Albanian fires only from 2016. Mapping
   for 2000-2015 is not served there.
2. **Small fires are under-recorded.** EFFIS targets fires of roughly 30 ha or more. 1,327 of 2,488
   records (53%) are below 30 ha, but that set is not complete.
3. **Year-to-year counts are not a clean trend.** 2016 (21 fires) and 2018 (14) are very low, which
   may reflect mapping coverage rather than fire activity.
4. **EFFIS province labels are out of date**, so regions come from our own spatial join.
5. **ADM2 is the old district layer.** The 61 current municipalities (bashki) are not in
   geoBoundaries.
6. **Reburns overlap.** Summed area counts reburned land each time.
7. **No ignition data.** The record has no ignition points or times. Fires are located by an
   interior point; validation estimates ignition separately.
8. **WorldCover under-labels shrubland.** Inside EFFIS burn scars, WorldCover cells are 56%
   grassland, 35% tree cover and 7% shrubland, while EFFIS's own (CORINE-based) breakdown puts
   sclerophyllous plus transitional woodland-shrub at about a third of burned area. Recomputed from
   the grid and `fires.geojson`: 56.0% / 35.0% / 7.3% against 15.7% + 17.8% area-weighted.
9. **WorldCover is from 2021.** For earlier fires it can show the landscape after the fire.
10. **ERA5 is regional.** ~25 km cells miss valley winds, sea breezes and mountain temperature
    contrasts.
11. **WorldPop is a model**, not a census count per cell.
12. **dNBR measures change between two dates.** Regrowth, harvest or masking errors between the
    scenes also show up, and fires under persistent cloud get no value.
13. **OpenStreetMap completeness varies.** Tracks and minor roads in remote areas may be missing,
    which would inflate distance-to-road values there. (Not quantified in this project.)
