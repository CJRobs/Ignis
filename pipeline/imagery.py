"""Before/after Sentinel-2 image series for a fire (observed imagery).

Usage:
    python -m pipeline.imagery EFFIS-277838 [more ids]      # build one or more fires
    python -m pipeline.imagery --largest 30                  # pre-build the largest fires

The API builds a fire on first request and caches it, so pre-building is optional.

For each fire: Sentinel-2 L2A Collection 1 scenes (Element 84 Earth Search on AWS, no account)
from 40 days before the first mapped date to 70 days after the last. A scene is kept only if, over
the fire's surroundings, at most 20% is cloud or cloud shadow and nearly none is missing. Up to 14
scenes are kept, always including the clearest scenes closest before and after the fire.

Each scene is rendered twice on one shared grid (UTM 34N, 10 m), so frames line up exactly:
- true colour: the 8-bit visual product (bands 4, 3, 2)
- SWIR false colour: bands 12, 8A, 4. Burn scars show dark red-brown, healthy vegetation green,
  active fire bright orange, and smoke is mostly see-through.

Output: data/processed/imagery/<fire_id>/manifest.json plus one JPEG per scene and composite.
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
from rasterio.transform import from_origin
from rasterio.vrt import WarpedVRT
from rasterio.warp import Resampling

from pipeline.config import CRS_METRIC, PROCESSED

STAC = "https://earth-search.aws.element84.com/v1/search"
OUT = PROCESSED / "imagery"
CLOUDY_SCL = {3, 8, 9, 10}  # cloud shadow, cloud medium/high probability, thin cirrus
MAX_FRAMES = 14
MAX_PX = 900
ENV = rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR", AWS_NO_SIGN_REQUEST="YES",
                   GDAL_HTTP_MAX_RETRY="4", GDAL_HTTP_RETRY_DELAY="2", VSI_CACHE="TRUE")
ATTRIBUTION = ("Contains modified Copernicus Sentinel data, processed by ESA; Sentinel-2 L2A (Collection 1, "
               "older L2A where Collection 1 has gaps) via Element 84 Earth Search on AWS. Perimeter: EFFIS / Copernicus EMS.")


def _grid(geom_metric):
    """Shared output grid: the fire's bounding box plus margin, at 10 m, at most MAX_PX wide."""
    minx, miny, maxx, maxy = geom_metric.bounds
    pad = max(0.15 * max(maxx - minx, maxy - miny), 1500)
    minx, miny, maxx, maxy = minx - pad, miny - pad, maxx + pad, maxy + pad
    res = max(10.0, max(maxx - minx, maxy - miny) / MAX_PX)
    w, h = int(np.ceil((maxx - minx) / res)), int(np.ceil((maxy - miny) / res))
    return from_origin(minx, maxy, res, res), w, h, (minx, miny, maxx, maxy)


def _read(href, transform, w, h, resampling=Resampling.bilinear, bands=None):
    with ENV, rasterio.open(href) as src:
        with WarpedVRT(src, crs=CRS_METRIC, transform=transform, width=w, height=h, resampling=resampling) as vrt:
            return vrt.read(bands) if bands else vrt.read(1)


def _search_one(collection, bbox_wgs84, start, end):
    body = {"collections": [collection], "bbox": list(bbox_wgs84), "limit": 100,
            "datetime": f"{start:%Y-%m-%d}T00:00:00Z/{end:%Y-%m-%d}T23:59:59Z",
            "query": {"eo:cloud_cover": {"lt": 70}}}
    r = requests.post(STAC, json=body, timeout=60)
    r.raise_for_status()
    return r.json()["features"]


def _search(bbox_wgs84, start, end):
    """Collection 1 (reprocessed, consistent) first; the older L2A collection fills dates that
    Collection 1 does not yet cover (e.g. 2017 over Albania)."""
    items = _search_one("sentinel-2-c1-l2a", bbox_wgs84, start, end)
    have = {i["properties"]["datetime"][:10] for i in items}
    for it in _search_one("sentinel-2-l2a", bbox_wgs84, start, end):
        if it["properties"]["datetime"][:10] not in have:
            items.append(it)
    return sorted(items, key=lambda i: i["properties"]["datetime"])


def _check(item, transform, w, h, coarse):
    """Cloud and missing-data fractions over the area, from the scene classification at coarse resolution."""
    t = transform * rasterio.Affine.scale(coarse)
    scl = _read(item["assets"]["scl"]["href"], t, max(1, w // coarse), max(1, h // coarse), Resampling.nearest)
    return float(np.isin(scl, list(CLOUDY_SCL)).mean()), float((scl == 0).mean())


def _stretch(refl, lo=0.0, hi=0.4):
    return (np.clip((refl - lo) / (hi - lo), 0, 1) ** 0.8 * 255).astype("uint8")


def _render(item, transform, w, h, folder, date):
    rgb = _read(item["assets"]["visual"]["href"], transform, w, h, bands=[1, 2, 3])
    Image.fromarray(np.moveaxis(rgb, 0, -1)).save(folder / f"{date}_true.jpg", quality=85)
    chans = []
    # Per-band ranges (surface reflectance) keep vegetation from saturating green.
    for band, hi in (("swir22", 0.35), ("nir08", 0.55), ("red", 0.25)):
        a = item["assets"][band]
        meta = (a.get("raster:bands") or [{}])[0]
        raw = _read(a["href"], transform, w, h).astype("float32")
        chans.append(_stretch(raw * meta.get("scale", 1e-4) + meta.get("offset", 0.0), hi=hi))
    Image.fromarray(np.dstack(chans)).save(folder / f"{date}_swir.jpg", quality=85)


def build(fire_id: str, force: bool = False) -> dict:
    folder = OUT / fire_id
    manifest_path = folder / "manifest.json"
    if manifest_path.exists() and not force:
        return json.loads(manifest_path.read_text())
    fires = gpd.read_file(PROCESSED / "fires.geojson")
    match = fires[fires.fire_id == fire_id]
    if match.empty:
        raise KeyError(fire_id)
    f = match.iloc[0]
    first, last = pd.Timestamp(f.fire_date), pd.Timestamp(f.final_date)
    geom = gpd.GeoSeries([f.geometry], crs="EPSG:4326").to_crs(CRS_METRIC).iloc[0]
    transform, w, h, box = _grid(geom)
    bbox = gpd.GeoSeries.from_xy([box[0], box[2]], [box[1], box[3]], crs=CRS_METRIC).to_crs("EPSG:4326")
    bbox_wgs84 = (bbox.x.min(), bbox.y.min(), bbox.x.max(), bbox.y.max())
    items = _search(bbox_wgs84, first - timedelta(days=40), last + timedelta(days=70))

    # One scene per date (the tile with the least missing data), then cloud screening.
    coarse = max(1, int(np.ceil(40 / transform.a)))
    with ThreadPoolExecutor(6) as pool:
        checks = list(pool.map(lambda it: _check(it, transform, w, h, coarse), items))
    by_date = {}
    for it, (cloud, missing) in zip(items, checks):
        d = it["properties"]["datetime"][:10]
        if missing <= 0.02 and cloud <= 0.20 and (d not in by_date or cloud < by_date[d][1]):
            by_date[d] = (it, cloud)
    dates = sorted(by_date)
    before = [d for d in dates if d < f"{first:%Y-%m-%d}"]
    after = [d for d in dates if d > f"{last:%Y-%m-%d}"]
    keep = set(dates)
    if len(keep) > MAX_FRAMES:
        must = set(before[-1:] + after[:1])
        rest = [d for d in dates if d not in must]
        idx = np.linspace(0, len(rest) - 1, MAX_FRAMES - len(must)).round().astype(int)
        keep = must | {rest[i] for i in idx}
    dates = sorted(keep)

    folder.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(4) as pool:
        list(pool.map(lambda d: _render(by_date[d][0], transform, w, h, folder, d), dates))

    # Perimeter as an SVG path in image pixels.
    inv = ~transform
    polys = list(geom.geoms) if geom.geom_type == "MultiPolygon" else [geom]
    parts = []
    for p in polys:
        for ring in [p.exterior, *p.interiors]:
            pts = [inv * xy for xy in ring.coords]
            parts.append("M" + "L".join(f"{x:.1f},{y:.1f}" for x, y in pts) + "Z")
    manifest = {
        "fire_id": fire_id, "fire_date": f"{first:%Y-%m-%d}", "final_date": f"{last:%Y-%m-%d}",
        "area_ha": float(f.area_ha_reported), "width": w, "height": h, "resolution_m": round(transform.a, 1),
        "outline": " ".join(parts),
        "frames": [{"date": d, "cloud_pct": round(by_date[d][1] * 100, 1), "scene": by_date[d][0]["id"],
                    "phase": "before" if d < f"{first:%Y-%m-%d}" else "after" if d > f"{last:%Y-%m-%d}" else "during"}
                   for d in dates],
        "default_pair": [before[-1] if before else (dates[0] if dates else None), after[0] if after else (dates[-1] if dates else None)],
        "scenes_considered": len(items),
        "attribution": ATTRIBUTION,
        "provenance": "observed",
    }
    manifest_path.write_text(json.dumps(manifest))
    return manifest


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("ids", nargs="*")
    ap.add_argument("--largest", type=int, default=0)
    args = ap.parse_args()
    ids = list(args.ids)
    if args.largest:
        f = gpd.read_file(PROCESSED / "fires.geojson", columns=["fire_id", "area_ha_reported"])
        ids += f.sort_values("area_ha_reported", ascending=False).fire_id.head(args.largest).tolist()
    for fid in ids:
        m = build(fid)
        print(f"{fid}: {len(m['frames'])} clear scenes of {m['scenes_considered']} ({m['width']}x{m['height']} px at {m['resolution_m']} m)")


if __name__ == "__main__":
    main()
