"""Hourly ERA5 reanalysis via the Open-Meteo archive (no key), cached on disk. Values are estimates."""
import functools
import json
import time

import requests

from pipeline.config import RAW

CACHE = RAW / "weather" / "hourly"


@functools.lru_cache(maxsize=512)
def era5_hourly(lat: float, lon: float, start: str, end: str) -> dict:
    """Hourly temperature, humidity, 10 m wind and precipitation, local time (Europe/Tirane)."""
    path = CACHE / f"era5_hourly_{lat:.2f}_{lon:.2f}_{start}_{end}.json"
    if path.exists():
        return json.loads(path.read_text())
    params = {"latitude": lat, "longitude": lon, "start_date": start, "end_date": end, "models": "era5",
              "hourly": "temperature_2m,relative_humidity_2m,wind_speed_10m,wind_direction_10m,precipitation",
              "timezone": "Europe/Tirane"}
    for attempt in range(6):
        r = requests.get("https://archive-api.open-meteo.com/v1/archive", params=params, timeout=60)
        if r.status_code == 429:
            time.sleep(30 * (attempt + 1))
            continue
        r.raise_for_status()
        hourly = r.json()["hourly"]
        CACHE.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(hourly))
        return hourly
    raise RuntimeError("Open-Meteo rate limit not clearing")
