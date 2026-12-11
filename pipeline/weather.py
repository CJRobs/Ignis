"""Fire-day weather from ERA5 reanalysis via the Open-Meteo historical archive (no key).

Usage:
    python -m pipeline.weather

ERA5 is a reanalysis: a weather model constrained by observations, on a ~0.25° (~25 km) grid.
Values are therefore labelled ESTIMATED, not observed: they describe the regional weather
around a fire, not conditions measured at the fire.

To stay well inside Open-Meteo's free limits, fires are grouped by ERA5 cell and year, and each
group is fetched once as one continuous daily series starting before the fire season. That
series also spins up the Fire Weather Index codes, which need weeks of history.

Output: data/processed/fire_weather.csv, one row per fire.
"""
import json
import time
from datetime import date, datetime, timedelta, timezone

import numpy as np
import pandas as pd
import requests

from pipeline.config import PROCESSED, RAW
from pipeline.fwi import fwi_series

API = "https://archive-api.open-meteo.com/v1/archive"
DAILY = [
    "temperature_2m_max", "relative_humidity_2m_min", "wind_speed_10m_max", "wind_speed_10m_mean",
    "wind_gusts_10m_max", "wind_direction_10m_dominant", "precipitation_sum", "et0_fao_evapotranspiration",
]
CACHE = RAW / "weather"
ERA5_STEP = 0.25


def era5_cell(v: float) -> float:
    return round(round(v / ERA5_STEP) * ERA5_STEP, 2)


def fetch(lat: float, lon: float, start: date, end: date) -> dict:
    path = CACHE / f"era5_daily_{lat:.2f}_{lon:.2f}_{start}_{end}.json"
    if path.exists():
        return json.loads(path.read_text())
    params = {"latitude": lat, "longitude": lon, "start_date": str(start), "end_date": str(end),
              "daily": ",".join(DAILY), "models": "era5", "timezone": "Europe/Tirane"}
    for attempt in range(6):
        try:
            r = requests.get(API, params=params, timeout=60)
        except (requests.ConnectionError, requests.Timeout) as e:  # flaky network: retry
            print(f"    network error ({type(e).__name__}), retrying")
            time.sleep(10 * (attempt + 1))
            continue
        if r.status_code == 429:  # rate limited: back off and retry
            wait = 30 * (attempt + 1)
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
        time.sleep(1.0)  # be polite
        return data
    raise RuntimeError("Open-Meteo rate limit not clearing")


def features_for_group(daily: pd.DataFrame, fire_rows: pd.DataFrame) -> list[dict]:
    """Weather features on each fire's date from one continuous daily series."""
    d = daily
    fwi = fwi_series(d.temperature_2m_max.to_numpy(), d.relative_humidity_2m_min.to_numpy(),
                     d.wind_speed_10m_max.to_numpy(), d.precipitation_sum.fillna(0).to_numpy(),
                     d.index.month.to_numpy())
    for k, v in fwi.items():
        d[k] = v
    rain = d.precipitation_sum.fillna(0)
    out = []
    for _, f in fire_rows.iterrows():
        day = pd.Timestamp(f.fire_date)
        if day not in d.index:
            continue
        row = d.loc[day]
        past = rain.loc[:day]
        wet_days = past[past >= 1.0]
        out.append({
            "fire_id": f.fire_id,
            "era5_lat": f.era5_lat, "era5_lon": f.era5_lon,
            "tmax_c": row.temperature_2m_max,
            "rh_min_pct": row.relative_humidity_2m_min,
            "wind_max_kmh": row.wind_speed_10m_max,
            "wind_mean_kmh": row.wind_speed_10m_mean,
            "gust_max_kmh": row.wind_gusts_10m_max,
            "wind_dir_deg": row.wind_direction_10m_dominant,
            "precip_mm": row.precipitation_sum,
            "precip_7d_mm": past.iloc[-7:].sum(),
            "precip_30d_mm": past.iloc[-30:].sum(),
            "precip_60d_mm": past.iloc[-60:].sum(),
            "days_since_rain": (day - wet_days.index[-1]).days if len(wet_days) else np.nan,
            "et0_30d_mm": d.et0_fao_evapotranspiration.loc[:day].iloc[-30:].sum(),
            "ffmc": row.ffmc, "dmc": row.dmc, "dc": row.dc, "isi": row.isi, "bui": row.bui, "fwi": row.fwi,
            "fwi_spinup_days": int((day - d.index[0]).days),
        })
    return out


def main() -> None:
    import geopandas as gpd

    fires = gpd.read_file(PROCESSED / "fires.geojson", columns=["fire_id", "fire_date", "lat", "lon"])
    fires = pd.DataFrame(fires.drop(columns="geometry"))
    fires["fire_date"] = pd.to_datetime(fires.fire_date)
    fires["era5_lat"] = fires.lat.map(era5_cell)
    fires["era5_lon"] = fires.lon.map(era5_cell)
    fires["year"] = fires.fire_date.dt.year

    groups = list(fires.groupby(["era5_lat", "era5_lon", "year"]))
    print(f"{len(fires)} fires in {fires.groupby(['era5_lat','era5_lon']).ngroups} ERA5 cells, "
          f"{len(groups)} cell-year requests")
    today = date.today() - timedelta(days=6)  # ERA5 lags about five days behind real time
    rows = []
    for i, ((lat, lon, year), g) in enumerate(groups, 1):
        first, last = g.fire_date.min().date(), g.fire_date.max().date()
        # Start the series on 1 March (FWI spring start-up) or 90 days before the first fire.
        start = min(date(year, 3, 1), first - timedelta(days=90))
        end = min(last, today)
        if end < first:
            print(f"  {lat},{lon} {year}: fire too recent for ERA5, skipped")
            continue
        data = fetch(lat, lon, start, end)
        daily = pd.DataFrame(data["daily"])
        daily.index = pd.to_datetime(daily.pop("time"))
        rows += features_for_group(daily, g)
        if i % 25 == 0:
            print(f"  {i}/{len(groups)}")
    out = pd.DataFrame(rows)
    out.to_csv(PROCESSED / "fire_weather.csv", index=False)
    print(f"weather for {len(out)} of {len(fires)} fires -> fire_weather.csv")
    print(out.describe().T[["mean", "min", "max"]].round(1).to_string())


if __name__ == "__main__":
    main()
