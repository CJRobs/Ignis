"""Satellite active-fire detections from NASA FIRMS (no key needed for the yearly country files).

Usage:
    python -m pipeline.firms

FIRMS publishes one CSV per sensor, year and country:
- MODIS (Terra and Aqua, 1 km pixels), November 2000 onwards
- VIIRS on Suomi NPP (375 m pixels), 2012 onwards

A detection is a satellite pixel that was hotter than its surroundings during an overpass: a fire
burning at that moment, of any size, including agricultural and pasture burning. It is not a
mapped burned area. Values are labelled OBSERVED. The current year is not published as a yearly
file (it needs a FIRMS key), so it is absent here.

Kept: MODIS confidence >= 30, VIIRS confidence nominal or high, and type 0 ("presumed vegetation
fire"; types 1-3 are volcanoes, static land sources such as industry, and offshore).

Output: data/processed/firms.csv (one row per detection) and the raw yearly files in data/raw/firms/.
"""
import json
from datetime import date, datetime, timezone

import pandas as pd
import requests

from pipeline.config import PROCESSED, RAW

BASE = "https://firms.modaps.eosdis.nasa.gov/data/country"
SENSORS = {"modis": 2001, "viirs-snpp": 2012}
CACHE = RAW / "firms"
COUNTRY_NAME = {"ALB": "Albania"}


def fetch(sensor: str, year: int, country: str) -> pd.DataFrame | None:
    path = CACHE / f"{sensor}_{year}_{country}.csv"
    if not path.exists():
        url = f"{BASE}/{sensor}/{year}/{sensor}_{year}_{country}.csv"
        r = requests.get(url, timeout=120)
        if r.status_code == 404:
            return None
        r.raise_for_status()
        CACHE.mkdir(parents=True, exist_ok=True)
        path.write_bytes(r.content)
        path.with_suffix(".provenance.json").write_text(json.dumps({
            "source_url": url, "downloaded_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "dataset": f"NASA FIRMS {sensor} active fire detections, yearly country file",
            "licence": "NASA open data; cite NASA FIRMS (LANCE / FIRMS, NASA EOSDIS)",
        }))
    return pd.read_csv(path)


def main() -> None:
    from pipeline.config import COUNTRY_ISO3

    country = COUNTRY_NAME.get(COUNTRY_ISO3, COUNTRY_ISO3)
    frames = []
    for sensor, first in SENSORS.items():
        for year in range(first, date.today().year + 1):
            df = fetch(sensor, year, country)
            if df is None:
                print(f"  {sensor} {year}: not published as a yearly file")
                continue
            df["sensor"] = "MODIS" if sensor == "modis" else "VIIRS"
            frames.append(df)
    d = pd.concat(frames, ignore_index=True)
    conf = d.confidence.astype(str)
    modis_ok = (d.sensor == "MODIS") & (pd.to_numeric(conf, errors="coerce") >= 30)
    viirs_ok = (d.sensor == "VIIRS") & conf.str.lower().isin(["n", "h", "nominal", "high"])
    d = d[(modis_ok | viirs_ok) & (d.type == 0)]
    out = d[["latitude", "longitude", "acq_date", "acq_time", "sensor", "frp", "daynight"]].rename(
        columns={"latitude": "lat", "longitude": "lon"})
    out.to_csv(PROCESSED / "firms.csv", index=False)
    yr = pd.to_datetime(out.acq_date).dt.year
    print(f"{len(out)} vegetation-fire detections -> firms.csv")
    print(out.groupby([yr, "sensor"]).size().unstack().fillna(0).astype(int).to_string())


if __name__ == "__main__":
    main()
