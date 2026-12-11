# Data register

Each download writes a `.provenance.json` file next to it in `data/raw/` with the exact URL,
download time and feature count.

## Datasets in use

| Dataset | Provider | What we use | Spatial | Temporal | CRS | Licence |
|---|---|---|---|---|---|---|
| EFFIS burnt areas (`modis.ba.poly`, WFS) | European Commission, Copernicus EMS | Fire perimeters, dates, area, land-cover mix, Natura 2000 share | Perimeter polygons, mapped from MODIS 250 m and Sentinel-2 imagery | 2016-04-17 to 2026-11-05 (2,488 Albanian fires at download) | EPSG:4326 | Free reuse with attribution |
| geoBoundaries gbOpen ALB ADM0/1/2 | William & Mary geoLab | Country outline, 12 counties (qarqe), 36 pre-2015 districts (rrethe) | Vector | ADM0 2003; ADM1/ADM2 2021 | EPSG:4326 | CC BY 4.0 |

| Copernicus DEM GLO-90 | ESA / Airbus (Copernicus), AWS open data | Elevation; slope and aspect derived | 90 m, bilinear to 100 m | 2011-2015 acquisition | EPSG:4326 | Copernicus DEM licence, attribution |
| ESA WorldCover 2021 v200 | ESA, AWS open data | Land cover (11 classes), basis of the fuel map | 10 m, most common class per 100 m cell | 2021 | EPSG:4326 | CC BY 4.0 |
| ERA5 reanalysis via Open-Meteo archive API | ECMWF / Copernicus C3S, served by Open-Meteo | Daily fire-day weather per fire (FWI computed here); hourly weather for replays and simulator | ~0.25° (~25 km) | 1940 to ~5 days ago | point series | CC BY 4.0 |
| Sentinel-2 L2A via Element 84 Earth Search | ESA Copernicus | NIR (B08) and SWIR (B12) before and after each large fire, for dNBR | 20 m | 2017 onwards used | UTM 33N/34N | Copernicus open licence |
| OpenStreetMap (Geofabrik Albania extract) | OSM contributors | Roads and tracks (154,572 segments), 3,036 named settlements | Vector | Snapshot at download | EPSG:4326 | ODbL 1.0 |
| WorldPop 2020, unconstrained | University of Southampton | People per 100 m cell (2,804,909 total) | 3 arc-seconds (~100 m) | 2020 | EPSG:4326 | CC BY 4.0 |

All rasters are put on one national grid: UTM 34N (EPSG:32634), 100 m cells, 1,599 × 3,454
cells, 2,876,583 of them inside Albania (`pipeline/grid.py`, `data/processed/grid/`).

Basemaps (display only, not analysed): CARTO Dark Matter (© OpenStreetMap contributors, © CARTO),
Esri World Imagery, OpenTopoMap.

## Processed fire fields

| Field | Type | How it is produced |
|---|---|---|
| `fire_id`, `fire_date`, `final_date`, `area_ha_reported`, `natura2000_pct`, `lc_*_pct`, `effis_province`, `effis_commune` | observed | Copied from EFFIS |
| `year`, `month`, `season`, `doy` | derived | From `fire_date` |
| `duration_days` | derived | `final_date - fire_date + 1`. These are satellite mapping dates, so this is a lower bound on burning time, not an observation of it |
| `area_ha_geom`, `perimeter_km` | derived | Measured on the polygon in UTM 34N (EPSG:32634) |
| `lon`, `lat` | derived | A point guaranteed inside the polygon. **Not the ignition point** |
| `county`, `district` | derived | Spatial join of that point to geoBoundaries |
| `size_class`, `dominant_landcover` | derived | Binned area; land-cover class with the largest share |
| `flag_*` | derived | Quality flags (below) |

## Satellite before/after imagery (pipeline/imagery.py)

For any fire, on request: Sentinel-2 L2A Collection 1 scenes from 40 days before to 70 days after,
kept if at most 20% of the view is cloud or shadow (scene classification layer). Up to 14 frames,
rendered in true colour (bands 4-3-2) and SWIR false colour (12-8A-4) on one shared UTM grid so
frames line up. Observed imagery, cached in `data/processed/imagery/<fire_id>/`.

## Grid layers (data/processed/grid)

| Layer | Kind | How it is produced |
|---|---|---|
| `elevation` | observed | Copernicus DEM, bilinear to 100 m |
| `slope`, `aspect` | derived | Horn's method on the 100 m DEM |
| `landcover` | observed | WorldCover, most common 10 m class in each 100 m cell |
| `fuel` | **estimated** | Fuel model assigned from land cover; an assumption (docs/SIMULATION.md) |
| `population` | **estimated** | WorldPop is itself a model, not a census count per cell |
| `dist_road`, `dist_major_road`, `dist_built` | derived | Euclidean distance to OSM roads and tracks, main roads, WorldCover built-up |
| `burn_count`, `last_burn_year` | derived | EFFIS perimeters rasterised |

## Per-fire tables

| File | Kind | Content |
|---|---|---|
| `fire_weather.csv` | **estimated** | ERA5 on the first mapped date: max temperature, min humidity, wind, gusts, rain over 7/30/60 days, days since rain, evapotranspiration, and the Canadian FWI System (FFMC, DMC, DC, ISI, BUI, FWI). FWI uses daily maximum temperature, minimum humidity and maximum wind as a noon proxy, spun up from 1 March. |
| `fire_severity.csv` | derived | dNBR for fires ≥ 100 ha since 2017: 442 of 487 measured; 45 had no clear scene within 60 days before or after. Median fire: 19% high severity, mean dNBR 0.40. |
| `model_table.csv` | derived + estimated | One row per fire with the model inputs (ml/train.py lists them and docs/MODEL.md explains the leakage rules). |

## Known limitations

1. **Coverage starts in 2016.** The public EFFIS WFS holds Albanian fires from 2016 only. EFFIS
   mapping from 2000 to 2015 is not served there. NASA FIRMS (MODIS from 2000) can extend the record
   as detections rather than perimeters.
2. **Small fires are under-recorded.** EFFIS targets fires of roughly 30 ha or more. 53% of
   records are below 30 ha, but that set is not complete.
3. **Year-to-year counts are not a clean trend.** 2016 (21 fires) and 2018 (14 fires) are very low,
   which may reflect mapping coverage rather than fire activity.
4. **EFFIS province labels are out of date.** For example 496 fires are labelled "Korcë" but only
   88 fall in today's Korçë county. We assign regions by spatial join and keep the EFFIS label for reference.
5. **ADM2 is the old district layer.** The 61 current municipalities (bashki) are not in geoBoundaries;
   OpenStreetMap is the planned source.
6. **Reburns overlap.** Summed burned area (278,868 ha) counts land that burned more than once each time.
7. **No ignition data.** Ignition points are not recorded. The validation estimates them as the
   upwind end of each perimeter; NASA FIRMS (needs a free key) could improve this.
8. **WorldCover under-labels shrubland.** Inside burn scars it reports 7% shrubland, against about a
   third in EFFIS's CORINE-based breakdown. Maquis is mostly labelled grass or trees, so the fuel
   map under-represents shrub fire behaviour.
9. **WorldCover is from 2021.** For fires before 2021 it can show the landscape after the fire.
10. **ERA5 is regional.** ~25 km cells miss local winds (valley channelling, sea breezes) and
    mountain temperature contrasts.
11. **dNBR measures change between two dates.** Regrowth, harvest or cloud-masking errors between
    the scenes also show up, and fires under persistent cloud have no value.

## Quality flags (at download)

| Flag | Records | Meaning |
|---|---|---|
| `flag_outside_albania` | 6 | Interior point falls outside the Albanian boundary (border or coastal fires) |
| `flag_zero_area` | 33 | Reported area is 0 ha |
| `flag_area_mismatch` | 0 | Reported area and measured polygon area differ by more than 25% and 5 ha |

Flagged records stay in the data and can be excluded in the app.

## Not used

- `effis.nrt.ba.poly` (EFFIS near-real-time): global, no attributes, cannot be filtered by country.
  The archive layer already includes the current season.
