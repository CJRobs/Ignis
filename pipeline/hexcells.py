"""Hexagon-by-month table for the fire-likelihood model.

Usage:
    python -m pipeline.hexcells

Unit of analysis: one Uber H3 resolution-7 hexagon (about 5.2 km²) in one calendar month,
January 2017 to the last month with weather. Resolution 7 keeps about 0.4% of hexagon-months
positive; at resolution 8 (0.74 km²) it would be about 0.05%, too rare to learn from.

Target: did an EFFIS-mapped wildfire start in the hexagon that month? "Start" means the fire's
interior point (EFFIS does not record ignition points) and its first mapped date. EFFIS maps
mainly fires over about 30 ha, so this is the chance of a MAPPED wildfire, not of any ignition.
Records with zero area are excluded. 2016 is not a target year: it is the first year of the
archive and holds only 21 fires.

Inputs (leakage rule: nothing measured on or after the target month's outcome):
- Static landscape per hexagon, from the 100 m national grid: terrain (elevation mean, spread and
  range, slope, aspect), land-cover shares (WorldCover 2021), population, distance to roads,
  built-up land, farmland (WorldCover cropland) and the sea, and the share of the hexagon on land.
- Climate normal for the calendar month (CHELSA 1981-2010, ~1 km, averaged over the hexagon).
- Weather of the month (ERA5 at the nearest 0.5° point): temperature and its anomaly, humidity,
  wind speed and direction (and how far it blew up the hexagon's slopes), rain and its anomaly, rain
  over the three months before, Fire Weather Index statistics.
  A downscaled temperature adds the ERA5 anomaly to the CHELSA normal. This describes conditions
  during the month, as a seasonal outlook or a reanalysis would; it is not a forecast.
- Fire history before the month starts: NASA FIRMS satellite detections (MODIS since 2001, VIIRS
  since 2012, whole calendar years before the target year) and EFFIS fires in the twelve months
  before. "Within 10 km" means hexagons whose centres lie within 10 km of this one's centre.
- Season: calendar month (and its sine and cosine).

Outputs in data/processed/hex/: hex_static.csv (one row per hexagon), hex_month.csv.gz (the table).
"""
import gzip

import geopandas as gpd
import h3
import numpy as np
import pandas as pd
import rasterio
from pyproj import Transformer
from scipy import ndimage
from scipy.spatial import cKDTree

from pipeline.config import CRS_METRIC, GRID_DIR, PROCESSED, RAW
from pipeline.features import BURNABLE, LC_GROUPS

RES = 7
OUT = PROCESSED / "hex"
FIRST_MONTH = "2017-01"
NEAR_M = 10_000
MIN_LAND_FRAC = 0.1


def _layers() -> tuple[dict, object]:
    L = {}
    for name in ("mask", "landcover", "elevation", "slope", "aspect", "population", "dist_road", "dist_major_road", "dist_built"):
        with rasterio.open(GRID_DIR / f"{name}.tif") as src:
            L[name] = src.read(1)
            transform = src.transform
    return L, transform


def build_static() -> pd.DataFrame:
    L, transform = _layers()
    H, W = L["mask"].shape
    rows, cols = np.nonzero(L["mask"] > 0)
    xs, ys = transform * (cols + 0.5, rows + 0.5)
    lon, lat = Transformer.from_crs(CRS_METRIC, "EPSG:4326", always_xy=True).transform(xs, ys)
    cells = np.array([h3.latlng_to_cell(a, b, RES) for a, b in zip(lat, lon)])
    codes, cell_ids = pd.factorize(cells)

    def agg(values, how="mean"):
        s = pd.Series(np.asarray(values, dtype="float64")).groupby(codes)
        return getattr(s, how)().to_numpy()

    lc = L["landcover"][rows, cols]
    elev = L["elevation"][rows, cols]
    asp = np.radians(L["aspect"][rows, cols])
    flat = L["slope"][rows, cols] < 0.5  # aspect is undefined on flat ground: count it as neither north nor east
    sea = (L["landcover"] == 80) & (L["mask"] == 0)
    dist_sea = ndimage.distance_transform_edt(~sea) * transform.a / 1000
    # Distance to farmland: nearest WorldCover cropland pixel (class 40), across the whole grid incl. the border buffer.
    dist_crop = ndimage.distance_transform_edt(L["landcover"] != 40) * transform.a

    st = pd.DataFrame({"h3": cell_ids})
    st["land_frac"] = np.minimum(1.0, agg(np.ones_like(elev), "sum") * (transform.a ** 2) / 1e6
                                 / np.array([h3.cell_area(c, "km^2") for c in cell_ids]))
    st["elev_mean_m"] = agg(elev)
    st["elev_std_m"] = agg(elev, "std")
    st["elev_range_m"] = agg(elev, "max") - agg(elev, "min")
    st["slope_mean_deg"] = agg(L["slope"][rows, cols])
    st["slope_p90_deg"] = pd.Series(L["slope"][rows, cols]).groupby(codes).quantile(0.9).to_numpy()
    st["northness"] = agg(np.where(flat, 0, np.cos(asp)))
    st["eastness"] = agg(np.where(flat, 0, np.sin(asp)))
    for g, classes in LC_GROUPS.items():
        st[f"lc_{g}"] = agg(np.isin(lc, classes))
    st["burnable"] = agg(np.isin(lc, BURNABLE))
    st["pop"] = agg(L["population"][rows, cols], "sum")
    st["dist_road_m"] = agg(L["dist_road"][rows, cols])
    st["dist_major_road_m"] = agg(L["dist_major_road"][rows, cols])
    st["dist_built_m"] = agg(L["dist_built"][rows, cols])
    st["dist_sea_km"] = agg(dist_sea[rows, cols], "min")
    st["dist_crop_m"] = agg(dist_crop[rows, cols])

    # CHELSA monthly normals, averaged over the hexagon (sampled every 500 m).
    sub = (rows % 5 == 0) & (cols % 5 == 0)
    for var, name in (("tasmax", "clim_tmax_c"), ("pr", "clim_precip_mm")):
        for m in range(1, 13):
            with rasterio.open(RAW / "chelsa" / f"CHELSA_{var}_{m:02d}_1981-2010.tif") as src:
                a = src.read(1)
                r, c = rasterio.transform.rowcol(src.transform, lon[sub], lat[sub])
                r, c = np.asarray(r), np.asarray(c)
                v = a[np.clip(r, 0, a.shape[0] - 1), np.clip(c, 0, a.shape[1] - 1)]
            st[f"{name}_{m:02d}"] = pd.Series(v).groupby(codes[sub]).mean().reindex(range(len(cell_ids))).to_numpy()

    centres = np.array([h3.cell_to_latlng(c) for c in st.h3])
    st["lat"], st["lon"] = centres[:, 0], centres[:, 1]
    cx, cy = Transformer.from_crs("EPSG:4326", CRS_METRIC, always_xy=True).transform(st.lon.to_numpy(), st.lat.to_numpy())
    st["x"], st["y"] = cx, cy
    st = st[st.land_frac >= MIN_LAND_FRAC].reset_index(drop=True)
    return st


def _neighbour_matrix(st: pd.DataFrame):
    """Sparse 0/1 matrix: row i has a 1 for every hexagon whose centre is within 10 km of hexagon i."""
    from scipy.sparse import csr_matrix

    tree = cKDTree(st[["x", "y"]].to_numpy())
    pairs = tree.query_pairs(NEAR_M, output_type="ndarray")
    n = len(st)
    i = np.concatenate([pairs[:, 0], pairs[:, 1], np.arange(n)])
    j = np.concatenate([pairs[:, 1], pairs[:, 0], np.arange(n)])
    return csr_matrix((np.ones(len(i), dtype="float32"), (i, j)), shape=(n, n))


def _count_cube(cells: pd.Series, months: pd.Series, index: dict, month_list: list[str]) -> np.ndarray:
    """Counts per hexagon (rows) and month (columns)."""
    cube = np.zeros((len(index), len(month_list)), dtype="float32")
    mpos = {m: k for k, m in enumerate(month_list)}
    for c, m in zip(cells, months):
        i, k = index.get(c), mpos.get(m)
        if i is not None and k is not None:
            cube[i, k] += 1
    return cube


def build_table(st: pd.DataFrame) -> pd.DataFrame:
    weather = pd.read_csv(PROCESSED / "monthly_weather.csv")
    last = weather.month.max()
    months = [str(p) for p in pd.period_range(FIRST_MONTH, last, freq="M")]
    index = {c: i for i, c in enumerate(st.h3)}
    nb = _neighbour_matrix(st)

    # FIRMS detections by hexagon and month, 2001 onwards.
    firms = pd.read_csv(PROCESSED / "firms.csv")
    firms["h3"] = [h3.latlng_to_cell(a, b, RES) for a, b in zip(firms.lat, firms.lon)]
    firms["month"] = firms.acq_date.str[:7]
    hist_months = [str(p) for p in pd.period_range("2001-01", last, freq="M")]
    hm_year = np.array([int(m[:4]) for m in hist_months])
    hm_cal = np.array([int(m[5:7]) for m in hist_months])
    cubes = {s: _count_cube(f.h3, f.month, index, hist_months) for s, f in firms.groupby("sensor")}

    # EFFIS fires: interior point and first mapped month.
    fires = gpd.read_file(PROCESSED / "fires.geojson")
    fires = fires[~fires.flag_zero_area]
    fires["h3"] = [h3.latlng_to_cell(a, b, RES) for a, b in zip(fires.lat, fires.lon)]
    fires["month"] = pd.to_datetime(fires.fire_date).dt.strftime("%Y-%m")
    effis = _count_cube(fires.h3, fires.month, index, hist_months)

    n = len(st)
    blocks = []
    for k, m in enumerate(months):
        y, cal = int(m[:4]), int(m[5:7])
        t = hist_months.index(m)
        prev_years = (hm_year >= y - 5) & (hm_year <= y - 1)
        prev3 = (hm_year >= y - 3) & (hm_year <= y - 1)
        same_month = prev_years & (hm_cal == cal)
        prev12 = slice(max(0, t - 12), t)
        modis5 = cubes["MODIS"][:, prev_years].sum(1)
        modis5_m = cubes["MODIS"][:, same_month].sum(1)
        viirs3 = cubes["VIIRS"][:, prev3].sum(1)
        effis12 = effis[:, prev12].sum(1)
        b = pd.DataFrame({
            "h3": st.h3, "month": m, "year": y, "cal_month": cal,
            "y_fire": (effis[:, t] > 0).astype("int8"),
            "modis_hex_prev5y": modis5, "modis_10km_prev5y": nb @ modis5,
            "modis_10km_samemonth_prev5y": nb @ modis5_m,
            "viirs_hex_prev3y": viirs3, "viirs_10km_prev3y": nb @ viirs3,
            "effis_hex_prev12m": effis12, "effis_10km_prev12m": nb @ effis12,
        })
        b["clim_tmax_c"] = st[f"clim_tmax_c_{cal:02d}"].to_numpy()
        b["clim_precip_mm"] = st[f"clim_precip_mm_{cal:02d}"].to_numpy()
        blocks.append(b)
    table = pd.concat(blocks, ignore_index=True)

    # Weather from the nearest 0.5° point (lat/lon distance; the points are on a regular grid).
    pts = weather[["lat", "lon"]].drop_duplicates().reset_index(drop=True)
    _, nearest = cKDTree(pts.to_numpy()).query(st[["lat", "lon"]].to_numpy())
    st_pt = pd.DataFrame({"h3": st.h3, "w_lat": pts.lat.to_numpy()[nearest], "w_lon": pts.lon.to_numpy()[nearest]})
    table = table.merge(st_pt, on="h3")
    wcols = ["tmax_mean_c", "tmax_anom_c", "rhmin_mean_pct", "wind_max_mean_kmh", "precip_mm", "precip_ratio",
             "precip_prev3m_mm", "fwi_mean", "fwi_p90", "fwi_ge30_days", "dc_mean", "wind_from_sin", "wind_from_cos",
             "wind_steadiness"]
    w = weather.rename(columns={"lat": "w_lat", "lon": "w_lon"})[["w_lat", "w_lon", "month", *wcols]]
    table = table.merge(w, on=["w_lat", "w_lon", "month"], how="left")
    table["tmax_est_c"] = table.clim_tmax_c + table.tmax_anom_c
    table["precip_est_mm"] = table.clim_precip_mm * table.precip_ratio
    static_cols = [c for c in st.columns if not c.startswith(("clim_", "x", "y"))]
    table = table.merge(st[static_cols].drop(columns=["lat", "lon"]), on="h3")
    # Wind against the terrain: dot product of where the wind comes from with the direction the hexagon's
    # slopes face. Positive: the month's wind mostly blew UP the slopes (wind from the north onto
    # north-facing slopes), which speeds fire spread; negative: down them.
    table["wind_upslope"] = table.wind_from_sin * table.eastness + table.wind_from_cos * table.northness
    table["month_sin"] = np.sin(2 * np.pi * table.cal_month / 12)
    table["month_cos"] = np.cos(2 * np.pi * table.cal_month / 12)
    return table


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    st = build_static()
    st.round(4).to_csv(OUT / "hex_static.csv", index=False)
    print(f"{len(st)} hexagons at H3 resolution {RES}")
    table = build_table(st)
    with gzip.open(OUT / "hex_month.csv.gz", "wt") as fh:
        table.round(4).to_csv(fh, index=False)
    print(f"{len(table):,} hexagon-months, {table.y_fire.sum():,} with a mapped fire "
          f"({table.y_fire.mean():.3%}); {table.month.min()} to {table.month.max()}")
    print(table.groupby("cal_month").y_fire.mean().mul(100).round(3).rename("% positive by month").to_string())


if __name__ == "__main__":
    main()
