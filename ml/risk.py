"""National map of modelled large-fire propensity (Phase 3, estimated).

Usage:
    python -m ml.risk

For every 1 km cell: IF a fire started here on a typical July-August fire day (the median weather
of mapped July-August fires), how likely is the trained CatBoost model to call it >= 100 ha?

This is NOT the chance that a fire happens here (ignitions are not modelled), and it inherits
every caveat of the model in ml/train.py. Labelled "estimated" everywhere it is shown.
"""
import json

import geopandas as gpd
import numpy as np
import pandas as pd
import rasterio
from catboost import CatBoostClassifier
from rasterio import features
from scipy import ndimage
from scipy.signal import fftconvolve

from ml.train import ALL, FEATURES
from pipeline.config import CRS_METRIC, GRID_DIR, PROCESSED
from pipeline.features import BURNABLE, LC_GROUPS, _disk

STEP = 10  # every 10th 100 m cell -> 1 km


def disk_mean(binary: np.ndarray, radius: int) -> np.ndarray:
    k = _disk(radius).astype("float32")
    return fftconvolve(binary.astype("float32"), k / k.sum(), mode="same")


def main() -> None:
    L = {}
    for name in ("landcover", "elevation", "slope", "aspect", "population", "dist_road", "dist_major_road", "dist_built", "mask"):
        with rasterio.open(GRID_DIR / f"{name}.tif") as src:
            L[name] = src.read(1)
            transform = src.transform
    lc = L["landcover"]
    feats = {}
    for g, classes in LC_GROUPS.items():
        feats[f"lc_{g}_3km"] = disk_mean(np.isin(lc, classes), 30)
    feats["burnable_1km"] = disk_mean(np.isin(lc, BURNABLE), 10)
    feats["burnable_3km"] = disk_mean(np.isin(lc, BURNABLE), 30)
    feats["elevation_m"] = L["elevation"]
    feats["elev_range_1km"] = ndimage.maximum_filter(L["elevation"], footprint=_disk(10)) - ndimage.minimum_filter(L["elevation"], footprint=_disk(10))
    feats["slope_mean_1km"] = disk_mean(L["slope"], 10)
    asp = np.radians(L["aspect"])
    feats["northness"], feats["eastness"] = np.cos(asp), np.sin(asp)
    k3 = _disk(30).astype("float32")
    feats["pop_3km"] = fftconvolve(L["population"], k3, mode="same")
    feats["dist_road_m"] = L["dist_road"]
    feats["dist_major_road_m"] = L["dist_major_road"]
    feats["dist_built_m"] = L["dist_built"]
    sea = (lc == 80) & (L["mask"] == 0)
    feats["dist_sea_km"] = ndimage.distance_transform_edt(~sea) * transform.a / 1000

    # Burn history: fires in the five years before the reference date.
    fires = gpd.read_file(PROCESSED / "fires.geojson").to_crs(CRS_METRIC)
    fires["fire_date"] = pd.to_datetime(fires.fire_date)
    ref = fires.fire_date.max()
    recent = fires[fires.fire_date >= ref - pd.Timedelta(days=5 * 365)]
    burned = features.rasterize(recent.geometry, out_shape=lc.shape, transform=transform, dtype="uint8") > 0
    feats["burned_3km_prev5y"] = disk_mean(burned, 30)
    pts = features.rasterize(((p, 1) for p in recent.representative_point()), out_shape=lc.shape, transform=transform,
                             merge_alg=features.MergeAlg.add, dtype="float32")
    feats["fires_10km_prev5y"] = fftconvolve(pts, _disk(100).astype("float32"), mode="same")

    # Reference weather: median of mapped July-August fire days.
    table = pd.read_csv(PROCESSED / "model_table.csv")
    summer = table[table.month.isin([7, 8])]
    ref_weather = {f: float(summer[f].median()) for f in FEATURES["weather"]}
    ref_weather["doy"] = 213.0

    sl = (slice(STEP // 2, None, STEP), slice(STEP // 2, None, STEP))
    inside = L["mask"][sl] > 0
    cols = {}
    for f in ALL:
        if f in ref_weather:
            cols[f] = np.full(inside.sum(), ref_weather[f])
        else:
            cols[f] = feats[f][sl][inside]
    X = pd.DataFrame(cols)[ALL]
    model = CatBoostClassifier()
    model.load_model(str(PROCESSED / "ml" / "catboost_large.cbm"))
    p = model.predict_proba(X)[:, 1]
    risk = np.full(inside.shape, np.nan, dtype="float32")
    risk[inside] = p
    # Non-burnable cells (water, built-up, bare) carry no propensity.
    risk[(feats["burnable_1km"][sl] < 0.2) & inside] = np.nan
    out_t = rasterio.Affine(transform.a * STEP, 0, transform.c, 0, transform.e * STEP, transform.f)
    with rasterio.open(PROCESSED / "ml" / "risk_1km.tif", "w", driver="GTiff", height=risk.shape[0], width=risk.shape[1],
                       count=1, dtype="float32", crs=CRS_METRIC, transform=out_t, nodata=np.nan, compress="deflate") as dst:
        dst.write(risk, 1)
    (PROCESSED / "ml" / "risk_reference.json").write_text(json.dumps({"weather": ref_weather, "history_reference_date": str(ref.date())}, indent=2))
    v = risk[np.isfinite(risk)]
    print(f"risk cells {v.size}, mean {v.mean():.2f}, p10 {np.percentile(v, 10):.2f}, p90 {np.percentile(v, 90):.2f}")
    print("reference weather:", {k: round(v, 1) for k, v in ref_weather.items()})


if __name__ == "__main__":
    main()
