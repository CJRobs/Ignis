"""Reproject metric grids to Web Mercator so the browser can draw them as exact image overlays."""
import base64

import numpy as np
from rasterio.transform import array_bounds
from rasterio.warp import Resampling, calculate_default_transform, reproject, transform_bounds

from pipeline.config import CRS_METRIC


def to_mercator(arrays: dict[str, np.ndarray], transform, nodata: dict | None = None):
    """Nearest-neighbour reprojection of same-shaped arrays. Returns (arrays, lon/lat bounds, shape)."""
    nodata = nodata or {}
    first = next(iter(arrays.values()))
    h, w = first.shape
    bounds = array_bounds(h, w, transform)
    dst_t, dw, dh = calculate_default_transform(CRS_METRIC, "EPSG:3857", w, h, *bounds)
    out = {}
    for name, arr in arrays.items():
        fill = nodata.get(name, 0)
        dst = np.full((dh, dw), fill, dtype=arr.dtype)
        # No nodata value at all: otherwise GDAL nudges real values equal to it (0 -> 1). Cells
        # outside the source keep the pre-filled value because the destination is not re-initialised.
        reproject(arr, dst, src_transform=transform, src_crs=CRS_METRIC, dst_transform=dst_t, dst_crs="EPSG:3857",
                  resampling=Resampling.nearest, src_nodata=None, dst_nodata=None, init_dest_nodata=False)
        out[name] = dst
    b = array_bounds(dh, dw, dst_t)
    lonlat = transform_bounds("EPSG:3857", "EPSG:4326", *b)
    return out, [round(v, 6) for v in lonlat], (dh, dw)


def b64(arr: np.ndarray) -> str:
    return base64.b64encode(np.ascontiguousarray(arr).tobytes()).decode()
