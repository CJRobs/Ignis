"""Modelling table: one row per fire, with features describing where and when it started (Phase 3).

Usage:
    python -m pipeline.features

Leakage rules. A feature must describe conditions BEFORE or AROUND the fire, never the fire's
own outcome:
- Landscape features are measured in fixed circles (1 km and 3 km) around the fire's interior
  point, not inside its perimeter, so the size we predict does not shape the inputs. The interior
  point is not the ignition point (unknown), which adds noise.
- Burn history uses only fires that ended before this fire started.
- Weather is for the fire's first mapped date (ERA5, estimated).
- EFFIS land-cover shares (inside the burned area) are NOT used as features: they are measured
  on the outcome.
Known residual issue: WorldCover is from 2021, so for fires before 2021 it can show post-fire
land cover. The temporal validation (train to 2022, test 2023+) is free of this.

Output: data/processed/model_table.csv
"""
import geopandas as gpd
import numpy as np
import pandas as pd
import rasterio

from pipeline.config import CRS_METRIC, GRID_DIR, PROCESSED

LC_GROUPS = {"tree": [10], "shrub": [20], "grass": [30], "crop": [40], "built": [50], "bare": [60],
             "water": [80], "wetland": [90]}
BURNABLE = [10, 20, 30, 40, 90]


def _disk(radius_cells: int) -> np.ndarray:
    y, x = np.ogrid[-radius_cells:radius_cells + 1, -radius_cells:radius_cells + 1]
    return x * x + y * y <= radius_cells * radius_cells


def main() -> None:
    layers, transform = {}, None
    for name in ("landcover", "elevation", "slope", "aspect", "population", "dist_road", "dist_major_road",
                 "dist_built", "mask"):
        with rasterio.open(GRID_DIR / f"{name}.tif") as src:
            layers[name] = src.read(1)
            transform = src.transform
    H, W = layers["landcover"].shape

    fires = gpd.read_file(PROCESSED / "fires.geojson")
    fires["fire_date"] = pd.to_datetime(fires.fire_date)
    fires["final_date"] = pd.to_datetime(fires.final_date)
    metric = fires.to_crs(CRS_METRIC)
    pts = gpd.points_from_xy(fires.lon, fires.lat, crs="EPSG:4326").to_crs(CRS_METRIC)

    d1, d3 = _disk(10), _disk(30)
    rows = []
    for i, f in fires.iterrows():
        x, y = pts[i].x, pts[i].y
        col, row = ~transform * (x, y)
        r, c = int(row), int(col)
        out = {"fire_id": f.fire_id}
        if not (30 <= r < H - 30 and 30 <= c < W - 30):
            rows.append(out)
            continue
        w1 = (slice(r - 10, r + 11), slice(c - 10, c + 11))
        w3 = (slice(r - 30, r + 31), slice(c - 30, c + 31))
        lc3 = layers["landcover"][w3][d3]
        lc1 = layers["landcover"][w1][d1]
        for g, classes in LC_GROUPS.items():
            out[f"lc_{g}_3km"] = float(np.isin(lc3, classes).mean())
        out["burnable_1km"] = float(np.isin(lc1, BURNABLE).mean())
        out["burnable_3km"] = float(np.isin(lc3, BURNABLE).mean())
        elev1 = layers["elevation"][w1][d1]
        out["elevation_m"] = float(layers["elevation"][r, c])
        out["elev_range_1km"] = float(elev1.max() - elev1.min())
        out["slope_mean_1km"] = float(layers["slope"][w1][d1].mean())
        asp = np.radians(layers["aspect"][r, c])
        out["northness"] = float(np.cos(asp))
        out["eastness"] = float(np.sin(asp))
        out["pop_3km"] = float(layers["population"][w3][d3].sum())
        out["dist_road_m"] = float(layers["dist_road"][r, c])
        out["dist_major_road_m"] = float(layers["dist_major_road"][r, c])
        out["dist_built_m"] = float(layers["dist_built"][r, c])
        out["dist_sea_km"] = np.nan  # filled below
        rows.append(out)
    feats = pd.DataFrame(rows)

    # Distance to the sea: nearest water cell outside the country mask.
    from scipy import ndimage

    sea = (layers["landcover"] == 80) & (layers["mask"] == 0)
    dist_sea = ndimage.distance_transform_edt(~sea) * transform.a / 1000
    cols, rws = ~transform * (np.array([p.x for p in pts]), np.array([p.y for p in pts]))
    rws, cols = np.clip(rws.astype(int), 0, H - 1), np.clip(cols.astype(int), 0, W - 1)
    feats["dist_sea_km"] = dist_sea[rws, cols]

    # Burn history from earlier fires only (ended before this fire started, within the 5 years before).
    # fires_10km_prev5y counts earlier fires whose interior point lies within 10 km of this fire's
    # interior point: a true 10 km disk, the same definition ml/risk.py uses for the national layer.
    # (Before Dec 2026 this was a bounding-box query, effectively a 20 x 20 km square.)
    sindex = metric.sindex
    px, py = np.array([p.x for p in pts]), np.array([p.y for p in pts])
    hist_frac, hist_n = [], []
    for i, f in metric.iterrows():
        prior = ((metric.final_date < f.fire_date) & (metric.fire_date >= f.fire_date - pd.Timedelta(days=5 * 365))).to_numpy()
        within10 = np.hypot(px - px[i], py - py[i]) <= 10_000
        hist_n.append(int((prior & within10).sum()))
        buf3 = pts[i].buffer(3000)
        cand = sindex.query(buf3, predicate="intersects")
        near = metric.iloc[cand[prior[cand]]]
        hist_frac.append(float(near.geometry.union_all().intersection(buf3).area / buf3.area) if len(near) else 0.0)
    feats["burned_3km_prev5y"] = hist_frac
    feats["fires_10km_prev5y"] = hist_n

    base = pd.DataFrame({
        "fire_id": fires.fire_id, "fire_date": fires.fire_date.dt.strftime("%Y-%m-%d"), "year": fires.year,
        "month": fires.month, "doy": fires.doy, "county": fires.county, "lon": fires.lon, "lat": fires.lat,
        "x": [p.x for p in pts], "y": [p.y for p in pts],
        "area_ha": fires.area_ha_reported,
        "flagged": fires.flag_outside_albania | fires.flag_zero_area | fires.flag_area_mismatch,
    })
    table = base.merge(feats, on="fire_id", how="left")
    weather = pd.read_csv(PROCESSED / "fire_weather.csv")
    table = table.merge(weather.drop(columns=["era5_lat", "era5_lon", "fwi_spinup_days"]), on="fire_id", how="left")
    table.to_csv(PROCESSED / "model_table.csv", index=False)
    print(f"{len(table)} rows, {table.shape[1]} columns; missing weather for {table.fwi.isna().sum()} fires")
    print(table.describe().T[["mean", "min", "max"]].round(2).to_string())


if __name__ == "__main__":
    main()
