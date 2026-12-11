"""Burn severity (dNBR) from Sentinel-2 L2A for each large fire (Phase 2).

Usage:
    python -m pipeline.severity [--min-ha 100]

For each fire of at least --min-ha hectares since 2017, find the clearest Sentinel-2 L2A scene
in the 60 days before the fire and in the 60 days after its last mapped date (Element 84 Earth
Search STAC on AWS, no account), and compute the differenced Normalised Burn Ratio:

    NBR  = (NIR - SWIR2) / (NIR + SWIR2)        bands B08 and B12, 20 m
    dNBR = NBR_before - NBR_after

Clouds, cloud shadow, water and snow are masked with the scene classification layer (SCL).
Severity classes follow Key and Benson (2006): unburned < 0.10, low 0.10-0.27,
moderate 0.27-0.66 (moderate-low and moderate-high combined), high >= 0.66.

dNBR is DERIVED from observed imagery. It measures change between two dates, so regrowth or
other disturbance between the scenes also shows up, and a fire under persistent cloud gets no value.

Output: data/processed/fire_severity.csv and a dNBR image per fire in data/processed/severity/.
"""
import argparse
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import geopandas as gpd
import numpy as np
import pandas as pd
import rasterio
import requests
from PIL import Image
from rasterio import features
from rasterio.warp import Resampling, calculate_default_transform, reproject, transform_bounds
from rasterio.windows import from_bounds

from pipeline.config import PROCESSED

STAC = "https://earth-search.aws.element84.com/v1/search"
OUT = PROCESSED / "severity"
BAD_SCL = {0, 1, 3, 6, 8, 9, 10, 11}  # nodata, saturated, shadow, water, cloud med/high, cirrus, snow
CLASSES = [(-np.inf, 0.10, "unburned"), (0.10, 0.27, "low"), (0.27, 0.66, "moderate"), (0.66, np.inf, "high")]

rasterio_env = rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR", AWS_NO_SIGN_REQUEST="YES",
                            GDAL_HTTP_MAX_RETRY="4", GDAL_HTTP_RETRY_DELAY="2")


def search(bbox, start, end) -> list[dict]:
    body = {"collections": ["sentinel-2-l2a"], "bbox": list(bbox), "limit": 50,
            "datetime": f"{start:%Y-%m-%d}T00:00:00Z/{end:%Y-%m-%d}T23:59:59Z",
            "query": {"eo:cloud_cover": {"lt": 40}}}
    r = requests.post(STAC, json=body, timeout=60)
    r.raise_for_status()
    return r.json()["features"]


def read_nbr(item: dict, geom_wgs84, bbox_wgs84):
    """NBR on the item's 20 m grid over the fire's bounding box, with bad pixels set to NaN."""
    epsg = item["properties"].get("proj:epsg") or int(item["properties"]["proj:code"].split(":")[1])
    crs = f"EPSG:{epsg}"
    bounds = transform_bounds("EPSG:4326", crs, *bbox_wgs84)
    out = {}
    with rasterio_env:
        with rasterio.open(item["assets"]["scl"]["href"]) as src:
            win = from_bounds(*bounds, src.transform).round_offsets().round_lengths()
            scl = src.read(1, window=win, boundless=True, fill_value=0)
            transform = src.window_transform(win)
        for band in ("nir", "swir22"):
            asset = item["assets"][band]
            meta = (asset.get("raster:bands") or [{}])[0]
            with rasterio.open(asset["href"]) as src:
                w = from_bounds(*bounds, src.transform)
                raw = src.read(1, window=w, out_shape=scl.shape, boundless=True, fill_value=0,
                               resampling=Resampling.average).astype("float32")
            refl = raw * meta.get("scale", 1e-4) + meta.get("offset", 0.0)
            refl[raw == 0] = np.nan
            out[band] = refl
    denom = out["nir"] + out["swir22"]
    with np.errstate(invalid="ignore", divide="ignore"):
        nbr = (out["nir"] - out["swir22"]) / denom
    # very dark pixels (deep shadow, near-zero reflectance) make the ratio meaningless
    nbr[(denom < 0.02) | (out["nir"] <= 0) | (out["swir22"] <= 0)] = np.nan
    nbr[np.isin(scl, list(BAD_SCL))] = np.nan
    inside = features.rasterize([gpd.GeoSeries([geom_wgs84], crs="EPSG:4326").to_crs(crs).iloc[0]],
                                out_shape=scl.shape, transform=transform, dtype="uint8").astype(bool)
    return nbr, inside, transform, crs


def best_scene(items, geom, bbox, prefer_late: bool):
    """Try candidates from the nearest date outwards; keep the first with >=70% valid pixels in the fire."""
    items = sorted(items, key=lambda i: i["properties"]["datetime"], reverse=prefer_late)
    for item in items[:8]:
        try:
            nbr, inside, transform, crs = read_nbr(item, geom, bbox)
        except Exception:
            continue
        valid = np.isfinite(nbr[inside]).mean() if inside.any() else 0
        if valid >= 0.7:
            return item, nbr, inside, transform, crs
    return None


def save_png(fire_id: str, dnbr: np.ndarray, inside: np.ndarray, transform, crs) -> list[float]:
    """dNBR inside the perimeter as an RGBA image in Web Mercator; returns lon/lat bounds."""
    h, w = dnbr.shape
    dst_t, dw, dh = calculate_default_transform(crs, "EPSG:3857", w, h, *rasterio.transform.array_bounds(h, w, transform))
    data = np.where(inside, dnbr, np.nan).astype("float32")
    merc = np.full((dh, dw), np.nan, dtype="float32")
    reproject(data, merc, src_transform=transform, src_crs=crs, dst_transform=dst_t, dst_crs="EPSG:3857",
              resampling=Resampling.nearest, src_nodata=np.nan, dst_nodata=np.nan)
    # Severity ramp (one hue, light to dark): low -> high. Unburned inside the perimeter shown grey.
    rgba = np.zeros((dh, dw, 4), dtype="uint8")
    ramp = [(0.10, (120, 120, 120, 120)), (0.27, (255, 224, 178, 210)), (0.44, (255, 167, 38, 220)),
            (0.66, (230, 81, 0, 230)), (np.inf, (127, 0, 0, 240))]
    lo = -np.inf
    for hi, color in ramp:
        sel = np.isfinite(merc) & (merc >= lo) & (merc < hi)
        rgba[sel] = color
        lo = hi
    Image.fromarray(rgba, "RGBA").save(OUT / f"{fire_id}.png", optimize=True)
    b = rasterio.transform.array_bounds(dh, dw, dst_t)
    return list(transform_bounds("EPSG:3857", "EPSG:4326", *b))  # west, south, east, north


def process(fire) -> dict:
    geom = fire.geometry
    minx, miny, maxx, maxy = geom.bounds
    pad = 0.005
    bbox = (minx - pad, miny - pad, maxx + pad, maxy + pad)
    row = {"fire_id": fire.fire_id}
    try:
        pre = best_scene(search(bbox, fire.fire_date - timedelta(days=60), fire.fire_date - timedelta(days=1)),
                         geom, bbox, prefer_late=True)
        post = best_scene(search(bbox, fire.final_date + timedelta(days=1), fire.final_date + timedelta(days=60)),
                          geom, bbox, prefer_late=False)
    except Exception as e:
        return {**row, "status": f"error: {type(e).__name__}"}
    if pre is None or post is None:
        return {**row, "status": "no clear scene " + ("before" if pre is None else "after")}
    (pre_item, nbr_pre, inside, transform, crs), (post_item, nbr_post, inside2, t2, crs2) = pre, post
    if nbr_pre.shape != nbr_post.shape or crs != crs2:
        # different Sentinel-2 tile/zone: resample the post scene onto the pre scene grid
        aligned = np.full(nbr_pre.shape, np.nan, dtype="float32")
        reproject(nbr_post.astype("float32"), aligned, src_transform=t2, src_crs=crs2, dst_transform=transform,
                  dst_crs=crs, resampling=Resampling.nearest, src_nodata=np.nan, dst_nodata=np.nan)
        nbr_post = aligned
    dnbr = nbr_pre - nbr_post
    vals = dnbr[inside & np.isfinite(dnbr)]
    if vals.size < 10:
        return {**row, "status": "too few valid pixels"}
    row.update({
        "status": "ok",
        "pre_date": pre_item["properties"]["datetime"][:10], "post_date": post_item["properties"]["datetime"][:10],
        "pre_scene": pre_item["id"], "post_scene": post_item["id"],
        "valid_frac": round(float(np.isfinite(dnbr[inside]).mean()), 3),
        "dnbr_mean": round(float(vals.mean()), 3), "dnbr_p90": round(float(np.percentile(vals, 90)), 3),
    })
    for lo, hi, name in CLASSES:
        row[f"pct_{name}"] = round(float(((vals >= lo) & (vals < hi)).mean() * 100), 1)
    row["image_bounds"] = json.dumps([round(v, 6) for v in save_png(fire.fire_id, dnbr, inside, transform, crs)])
    return row


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--min-ha", type=float, default=100)
    args = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    fires = gpd.read_file(PROCESSED / "fires.geojson")
    fires["fire_date"] = pd.to_datetime(fires.fire_date)
    fires["final_date"] = pd.to_datetime(fires.final_date)
    todo = fires[(fires.area_ha_reported >= args.min_ha) & (fires.year >= 2017)]
    print(f"{len(todo)} fires >= {args.min_ha:.0f} ha since 2017")
    rows = []
    with ThreadPoolExecutor(max_workers=6) as pool:
        for i, row in enumerate(pool.map(process, (r for _, r in todo.iterrows())), 1):
            rows.append(row)
            if i % 25 == 0:
                print(f"  {i}/{len(todo)}  ok so far: {sum(r['status'] == 'ok' for r in rows)}", flush=True)
    out = pd.DataFrame(rows)
    out.to_csv(PROCESSED / "fire_severity.csv", index=False)
    print(out.status.value_counts().to_string())
    ok = out[out.status == "ok"]
    print(ok[["dnbr_mean", "pct_high", "pct_moderate", "pct_low", "pct_unburned"]].describe().round(2).to_string())


if __name__ == "__main__":
    main()
