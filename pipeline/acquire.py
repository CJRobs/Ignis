"""Download raw datasets. Each download writes the data plus a provenance record.

Usage:
    python -m pipeline.acquire            # everything available without credentials
    python -m pipeline.acquire boundaries
    python -m pipeline.acquire effis dem worldcover worldpop osm

Weather (pipeline.weather) and burn severity (pipeline.severity) are separate steps because
they are fetched per fire and need the processed fire table first.
"""
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode

import requests

from pipeline.config import COUNTRY_EFFIS, COUNTRY_ISO3, GEOFABRIK_REGION, PREFIX, RAW

TIMEOUT = 300


def _save(path: Path, content: bytes, source_url: str, notes: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    provenance = {
        "file": path.name,
        "source_url": source_url,
        "downloaded_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "bytes": len(content),
        **notes,
    }
    path.with_suffix(path.suffix + ".provenance.json").write_text(json.dumps(provenance, indent=2))
    print(f"  saved {path.relative_to(RAW.parent.parent)} ({len(content) / 1e6:.1f} MB)")


def boundaries() -> None:
    """Administrative boundaries from geoBoundaries (gbOpen, CC BY 4.0)."""
    print(f"geoBoundaries: {COUNTRY_ISO3} ADM0, ADM1, ADM2")
    for level in ("ADM0", "ADM1", "ADM2"):
        meta_url = f"https://www.geoboundaries.org/api/current/gbOpen/{COUNTRY_ISO3}/{level}/"
        meta = requests.get(meta_url, timeout=TIMEOUT).json()
        data = requests.get(meta["gjDownloadURL"], timeout=TIMEOUT)
        data.raise_for_status()
        _save(
            RAW / "boundaries" / f"{PREFIX}_{level.lower()}.geojson",
            data.content,
            meta["gjDownloadURL"],
            {
                "dataset": f"geoBoundaries gbOpen {COUNTRY_ISO3} {level}",
                "licence": meta.get("boundaryLicense"),
                "year_represented": meta.get("boundaryYearRepresented"),
                "upstream_source": meta.get("boundarySource"),
                "crs": "EPSG:4326",
            },
        )


EFFIS_WFS = "https://maps.effis.emergency.copernicus.eu/effis"
EFFIS_LAYERS = {
    # Burnt-area archive. Via this WFS it holds Albanian fires from 2016 onwards only;
    # 2000-2015 is not served here.
    "modis.ba.poly": "effis_burnt_areas_archive.geojson",
    # Not used: "effis.nrt.ba.poly" is global, has no attributes and cannot be filtered by
    # country. The archive layer above already includes the current season.
}


def effis() -> None:
    """EFFIS burnt-area perimeters for the configured country via the public WFS."""
    country_filter = (
        "<Filter><PropertyIsEqualTo><PropertyName>COUNTRY</PropertyName>"
        f"<Literal>{COUNTRY_EFFIS}</Literal></PropertyIsEqualTo></Filter>"
    )
    for layer, filename in EFFIS_LAYERS.items():
        print(f"EFFIS WFS layer {layer} (COUNTRY={COUNTRY_EFFIS})")
        params = {
            "service": "WFS",
            "request": "GetFeature",
            "version": "1.1.0",
            "typename": f"ms:{layer}",
            "outputformat": "geojson",
            "filter": country_filter,
        }
        url = f"{EFFIS_WFS}?{urlencode(params)}"
        response = requests.get(url, timeout=TIMEOUT)
        response.raise_for_status()
        n_features = len(response.json().get("features", []))
        print(f"  {n_features} features")
        _save(
            RAW / "effis" / filename,
            response.content,
            url,
            {
                "dataset": f"EFFIS burnt areas ({layer})",
                "licence": "European Commission / Copernicus EMS, free reuse with attribution",
                "features": n_features,
                "crs": "EPSG:4326",
            },
        )


def _download(url: str, path: Path, notes: dict) -> None:
    """Stream a large file to disk, then write its provenance record. Skips files already present."""
    if path.exists():
        print(f"  have {path.name}")
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".part")
    with requests.get(url, stream=True, timeout=TIMEOUT) as r:
        r.raise_for_status()
        with open(tmp, "wb") as f:
            for chunk in r.iter_content(1 << 20):
                f.write(chunk)
    tmp.rename(path)
    provenance = {
        "file": path.name,
        "source_url": url,
        "downloaded_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "bytes": path.stat().st_size,
        **notes,
    }
    path.with_suffix(path.suffix + ".provenance.json").write_text(json.dumps(provenance, indent=2))
    print(f"  saved {path.name} ({path.stat().st_size / 1e6:.1f} MB)")


def _country_bounds() -> tuple[float, float, float, float]:
    """Country bounding box in degrees, from the downloaded ADM0 outline (plus ~5 km)."""
    import geopandas as gpd

    path = RAW / "boundaries" / f"{PREFIX}_adm0.geojson"
    if not path.exists():
        boundaries()
    w, s, e, n = gpd.read_file(path).total_bounds
    pad = 0.05
    return w - pad, s - pad, e + pad, n + pad


def dem() -> None:
    """Copernicus DEM GLO-90 (90 m), one 1-degree tile at a time. Open data on AWS, no account.

    GLO-90 rather than GLO-30: the analysis grid is 100 m, so 90 m source data is the right scale
    and a tenth of the download. Sea-only tiles do not exist and are skipped.
    """
    import math

    w, s, e, n = _country_bounds()
    print("Copernicus DEM GLO-90")
    for lat in range(math.floor(s), math.floor(n) + 1):
        for lon in range(math.floor(w), math.floor(e) + 1):
            ns, ew = ("N" if lat >= 0 else "S"), ("E" if lon >= 0 else "W")
            name = f"Copernicus_DSM_COG_30_{ns}{abs(lat):02d}_00_{ew}{abs(lon):03d}_00_DEM"
            url = f"https://copernicus-dem-90m.s3.amazonaws.com/{name}/{name}.tif"
            if requests.head(url, timeout=60).status_code != 200:
                print(f"  no tile {name} (sea)")
                continue
            _download(url, RAW / "dem" / f"{name}.tif", {
                "dataset": "Copernicus DEM GLO-90 (DSM)",
                "licence": "Copernicus DEM licence, free with attribution (© DLR e.V. 2010-2014 and © Airbus 2014-2018, provided under COPERNICUS by the European Union and ESA)",
                "resolution_m": 90, "crs": "EPSG:4326", "vertical": "EGM2008",
            })


def worldcover() -> None:
    """ESA WorldCover 2021 v200, 10 m land cover in 3x3-degree tiles. Open data on AWS, no account."""
    import math

    w, s, e, n = _country_bounds()
    print("ESA WorldCover 2021 v200")
    for lat in range(math.floor(s / 3) * 3, math.floor(n / 3) * 3 + 1, 3):
        for lon in range(math.floor(w / 3) * 3, math.floor(e / 3) * 3 + 1, 3):
            ns, ew = ("N" if lat >= 0 else "S"), ("E" if lon >= 0 else "W")
            tile = f"{ns}{abs(lat):02d}{ew}{abs(lon):03d}"
            url = f"https://esa-worldcover.s3.eu-central-1.amazonaws.com/v200/2021/map/ESA_WorldCover_10m_2021_v200_{tile}_Map.tif"
            if requests.head(url, timeout=60).status_code != 200:
                print(f"  no tile {tile}")
                continue
            _download(url, RAW / "worldcover" / f"worldcover_2021_{tile}.tif", {
                "dataset": "ESA WorldCover 10 m 2021 v200",
                "licence": "CC BY 4.0 (© ESA WorldCover project 2021 / Contains modified Copernicus Sentinel data (2021) processed by ESA WorldCover consortium)",
                "resolution_m": 10, "crs": "EPSG:4326",
            })


def worldpop() -> None:
    """WorldPop 2020 unconstrained population counts, 100 m (3 arc-second). No account."""
    print("WorldPop 2020")
    url = f"https://data.worldpop.org/GIS/Population/Global_2000_2020/2020/{COUNTRY_ISO3}/{PREFIX}_ppp_2020.tif"
    _download(url, RAW / "worldpop" / f"{PREFIX}_ppp_2020.tif", {
        "dataset": "WorldPop Global 2000-2020, unconstrained, people per pixel, 2020",
        "licence": "CC BY 4.0 (WorldPop, University of Southampton)",
        "resolution_m": 100, "crs": "EPSG:4326",
        "note": "Modelled (estimated) population distribution, not a census count per cell.",
    })


def osm() -> None:
    """OpenStreetMap extract from Geofabrik (ODbL). Used for roads and settlements."""
    print(f"OpenStreetMap (Geofabrik {GEOFABRIK_REGION})")
    url = f"https://download.geofabrik.de/{GEOFABRIK_REGION}-latest.osm.pbf"
    _download(url, RAW / "osm" / f"{PREFIX}-latest.osm.pbf", {
        "dataset": f"OpenStreetMap extract, Geofabrik {GEOFABRIK_REGION}",
        "licence": "ODbL 1.0 (© OpenStreetMap contributors)",
        "crs": "EPSG:4326",
    })


STEPS = {"boundaries": boundaries, "effis": effis, "dem": dem, "worldcover": worldcover,
         "worldpop": worldpop, "osm": osm}

if __name__ == "__main__":
    for name in sys.argv[1:] or STEPS:
        STEPS[name]()
