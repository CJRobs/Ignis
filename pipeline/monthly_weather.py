"""Monthly fire weather on a 0.5° grid over the country, from ERA5 via Open-Meteo (no key).

Usage:
    python -m pipeline.monthly_weather

Input to the fire-likelihood model (ml/occurrence.py). For every 0.5° point whose 0.5° box touches
the country, one continuous daily ERA5 series from September 2016 to the last complete month is
fetched, the Fire Weather Index system is run over it day by day, and the days are summarised by
calendar month.

Why 0.5° and not ERA5's native 0.25°: a ten-year daily series costs Open-Meteo's free tier about
270 calls per point, so 22 points fit inside one day's allowance and the 0.25° land points (~50)
do not. Monthly weather ANOMALIES (how a month differed from normal) are smooth over tens of
kilometres; the fine spatial pattern of climate comes from CHELSA (pipeline/climate.py) instead.
Requests are spaced about three minutes apart to stay under the hourly limit, so a first run takes
about an hour. Each point is cached in data/raw/weather_monthly/.

Wind direction is summarised as the speed-weighted mean of where the wind came from each day
(east and north components, and how steady it was).

The FWI system runs continuously through winter (no overwintering adjustment, the standard
spring start-up values on the first day only). Labelled ESTIMATED.

Output: data/processed/monthly_weather.csv, one row per point and month.
"""
import json
import time
from datetime import date, datetime, timedelta, timezone

import geopandas as gpd
import numpy as np
import pandas as pd
import requests
from shapely.geometry import box

from pipeline.config import PROCESSED, RAW
from pipeline.fwi import fwi_series

API = "https://archive-api.open-meteo.com/v1/archive"
DAILY = ["temperature_2m_max", "relative_humidity_2m_min", "wind_speed_10m_max", "precipitation_sum",
         "wind_direction_10m_dominant"]
CACHE = RAW / "weather_monthly"
STEP = 0.5
START = date(2016, 9, 1)  # three months before the first modelled month (Jan 2017)
SPACING_S = 170


def points() -> list[tuple[float, float]]:
    country = gpd.read_file(PROCESSED / "adm0.geojson").union_all()
    minx, miny, maxx, maxy = country.bounds
    lats = np.arange(np.floor(miny / STEP) * STEP, maxy + STEP, STEP)
    lons = np.arange(np.floor(minx / STEP) * STEP, maxx + STEP, STEP)
    h = STEP / 2
    return [(round(float(la), 2), round(float(lo), 2)) for la in lats for lo in lons
            if box(lo - h, la - h, lo + h, la + h).intersects(country)]


def last_complete_month_end() -> date:
    today = date.today() - timedelta(days=6)  # ERA5 lags about five days
    return today.replace(day=1) - timedelta(days=1)


def fetch(lat: float, lon: float, end: date) -> tuple[dict, bool]:
    path = CACHE / f"era5_daily_v2_{lat:.2f}_{lon:.2f}_{START}_{end}.json"  # v2: with wind direction
    if path.exists():
        return json.loads(path.read_text()), False
    params = {"latitude": lat, "longitude": lon, "start_date": str(START), "end_date": str(end),
              "daily": ",".join(DAILY), "models": "era5", "timezone": "Europe/Tirane"}
    for attempt in range(8):
        try:
            r = requests.get(API, params=params, timeout=180)
        except (requests.ConnectionError, requests.Timeout) as e:
            print(f"    network error ({type(e).__name__}), retrying")
            time.sleep(30 * (attempt + 1))
            continue
        if r.status_code == 429:
            wait = 300 * (attempt + 1)
            print(f"    rate limited, waiting {wait}s")
            time.sleep(wait)
            continue
        r.raise_for_status()
        data = r.json()
        data["_provenance"] = {"source_url": r.url, "downloaded_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                               "dataset": "ERA5 reanalysis via Open-Meteo historical weather API",
                               "licence": "CC BY 4.0 (Open-Meteo; ERA5 © ECMWF / Copernicus Climate Change Service)"}
        CACHE.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data))
        return data, True
    raise RuntimeError("Open-Meteo rate limit not clearing; run again later (finished points are cached)")


def monthly(daily: pd.DataFrame) -> pd.DataFrame:
    d = daily
    rain = d.precipitation_sum.fillna(0)
    fwi = fwi_series(d.temperature_2m_max.to_numpy(), d.relative_humidity_2m_min.to_numpy(),
                     d.wind_speed_10m_max.to_numpy(), rain.to_numpy(), d.index.month.to_numpy())
    for k, v in fwi.items():
        d[k] = v
    d["fwi_ge30"] = (d.fwi >= 30).astype(float)
    # Wind direction (where the wind comes FROM): mean unit vector of the daily dominant direction,
    # weighted by the day's maximum wind speed, so strong-wind days dominate.
    rad = np.radians(d.wind_direction_10m_dominant)
    w = d.wind_speed_10m_max.fillna(0)
    d["_ws"], d["_wc"], d["_w"] = w * np.sin(rad), w * np.cos(rad), w.where(rad.notna(), 0)
    g = d.groupby(d.index.to_period("M"))
    m = pd.DataFrame({
        "tmax_mean_c": g.temperature_2m_max.mean(),
        "rhmin_mean_pct": g.relative_humidity_2m_min.mean(),
        "wind_max_mean_kmh": g.wind_speed_10m_max.mean(),
        "precip_mm": g.precipitation_sum.sum(),
        "fwi_mean": g.fwi.mean(),
        "fwi_p90": g.fwi.quantile(0.9),
        "fwi_ge30_days": g.fwi_ge30.sum(),
        "dc_mean": g.dc.mean(),
        "days": g.size(),
    })
    sw, cw, ww = g._ws.sum(), g._wc.sum(), g._w.sum().replace(0, np.nan)
    m["wind_from_sin"], m["wind_from_cos"] = sw / ww, cw / ww  # east and north components of where wind comes from
    m["wind_steadiness"] = np.hypot(m.wind_from_sin, m.wind_from_cos)  # 1 = always the same direction
    m["precip_prev3m_mm"] = m.precip_mm.shift(1).rolling(3).sum()
    return m


def main() -> None:
    end = last_complete_month_end()
    pts = points()
    print(f"{len(pts)} points at {STEP}°, {START} to {end}")
    out = []
    for i, (lat, lon) in enumerate(pts, 1):
        data, fresh = fetch(lat, lon, end)
        daily = pd.DataFrame(data["daily"])
        daily.index = pd.to_datetime(daily.pop("time"))
        m = monthly(daily)
        m["lat"], m["lon"], m["point_elev_m"] = lat, lon, data.get("elevation")
        out.append(m)
        print(f"  {i}/{len(pts)} {lat},{lon} {'fetched' if fresh else 'cached'}")
        if fresh and i < len(pts):
            time.sleep(SPACING_S)
    df = pd.concat(out)
    df.index.name = "month"
    df = df.reset_index()
    df["month"] = df.month.astype(str)
    df = df[df.month >= "2017-01"]
    # Anomalies against each point's own mean for that calendar month (all complete years).
    cal = df.month.str[5:7]
    full = df[df.month < f"{end.year}-01"]
    norm = full.groupby([full.lat, full.lon, full.month.str[5:7]])[["tmax_mean_c", "precip_mm"]].mean()
    key = pd.MultiIndex.from_arrays([df.lat, df.lon, cal])
    df["tmax_anom_c"] = df.tmax_mean_c.to_numpy() - norm.tmax_mean_c.reindex(key).to_numpy()
    df["precip_ratio"] = (df.precip_mm.to_numpy() + 5) / (norm.precip_mm.reindex(key).to_numpy() + 5)
    df.round(3).to_csv(PROCESSED / "monthly_weather.csv", index=False)
    print(f"{len(df)} point-months -> monthly_weather.csv")


if __name__ == "__main__":
    main()
