"""Monthly climate normals at ~1 km from CHELSA V2.1 (1981-2010), cropped to the country (no key).

Usage:
    python -m pipeline.climate

CHELSA downscales ERA-Interim reanalysis with terrain, so it resolves what a 25-50 km reanalysis
cannot: valleys are warmer than ridges, the coast milder than the mountains, and windward slopes
wetter. Two variables, twelve months each:
- tasmax: mean daily maximum near-surface air temperature (°C)
- pr: total precipitation (mm per month)

Only the country's window is read from each global file (HTTP range requests), about 1 MB each.
Values are labelled ESTIMATED (a model of the climate, not station measurements).

Reference: Karger et al. (2017) Climatologies at high resolution for the earth's land surface areas.
Scientific Data 4, 170122. Licence CC BY 4.0.

Output: data/raw/chelsa/CHELSA_{var}_{mm}_1981-2010.tif (EPSG:4326)
"""
import json
from datetime import datetime, timezone

import geopandas as gpd
import numpy as np
import rasterio
from rasterio.windows import from_bounds

from pipeline.config import PROCESSED, RAW

BASE = "https://os.zhdk.cloud.switch.ch/chelsav2/GLOBAL/climatologies/1981-2010"
VARS = ["tasmax", "pr"]
OUT = RAW / "chelsa"


def main() -> None:
    minx, miny, maxx, maxy = gpd.read_file(PROCESSED / "adm0.geojson").total_bounds
    pad = 0.2
    bounds = (minx - pad, miny - pad, maxx + pad, maxy + pad)
    OUT.mkdir(parents=True, exist_ok=True)
    with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR", GDAL_HTTP_MAX_RETRY="4", GDAL_HTTP_RETRY_DELAY="5"):
        for var in VARS:
            for m in range(1, 13):
                path = OUT / f"CHELSA_{var}_{m:02d}_1981-2010.tif"
                if path.exists():
                    continue
                url = f"{BASE}/{var}/CHELSA_{var}_{m:02d}_1981-2010_V.2.1.tif"
                with rasterio.open(f"/vsicurl/{url}") as src:
                    win = from_bounds(*bounds, src.transform).round_offsets().round_lengths()
                    raw = src.read(1, window=win).astype("float32")
                    vals = raw * src.scales[0] + src.offsets[0]
                    if src.nodata is not None:
                        vals[raw == src.nodata] = np.nan
                    profile = {"driver": "GTiff", "height": vals.shape[0], "width": vals.shape[1], "count": 1,
                               "dtype": "float32", "crs": src.crs, "transform": src.window_transform(win),
                               "nodata": np.nan, "compress": "deflate"}
                with rasterio.open(path, "w", **profile) as dst:
                    dst.write(vals, 1)
                path.with_suffix(".provenance.json").write_text(json.dumps({
                    "source_url": url, "downloaded_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                    "dataset": f"CHELSA V2.1 climatology 1981-2010, {var}, month {m}",
                    "licence": "CC BY 4.0, Karger et al. 2017",
                }))
                print(f"  {var} {m:02d}: {np.nanmin(vals):.1f} to {np.nanmax(vals):.1f}")
    print(f"CHELSA normals in {OUT}")


if __name__ == "__main__":
    main()
