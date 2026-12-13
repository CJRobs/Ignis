"""Trends over time: what is changing in when, where and how Albania burns.

Everything here is derived from three observed or estimated sources that are already built:
NASA FIRMS active-fire detections (MODIS 2001+, VIIRS 2012+), EFFIS mapped fires (2016+) and
ERA5-based monthly fire weather (2017+). The MODIS record is the only one that is long and
consistent, so every multi-decade trend uses MODIS alone; VIIRS sees many more small fires and
would fake an upward trend if mixed in.

Trends are Theil-Sen slopes with a Mann-Kendall test (Kendall's tau against the year), the
standard pair for short, noisy, skewed environmental series (Sen 1968; Hamed & Rao 1998).
"""
from functools import lru_cache

import geopandas as gpd
import h3
import numpy as np
import pandas as pd
from fastapi import APIRouter, HTTPException
from scipy import stats as st

from backend.app import data
from pipeline.config import PROCESSED

router = APIRouter(prefix="/api/trends")

SEASON_MONTHS = range(5, 12)  # May-November: the summer fire season, leaving out winter/spring field burning
SUMMER = [6, 7, 8, 9]
HEX_RES = 7  # the resolution of hex_static (about 5 km²)
WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


def _trend(years, values) -> dict | None:
    """Theil-Sen slope per decade with its 95% interval and the Mann-Kendall p-value."""
    x = np.asarray(years, float)
    y = np.asarray(values, float)
    ok = np.isfinite(y)
    x, y = x[ok], y[ok]
    if len(x) < 6 or np.ptp(y) == 0:
        return None
    slope, intercept, lo, hi = st.theilslopes(y, x)
    tau, p = st.kendalltau(x, y)
    return {"per_decade": slope * 10, "lo": lo * 10, "hi": hi * 10, "intercept": intercept, "tau": tau, "p": p,
            "n": int(len(x)), "first": int(x.min()), "last": int(x.max())}


@lru_cache
def _firms() -> pd.DataFrame:
    path = PROCESSED / "firms.csv"
    if not path.exists():
        raise HTTPException(404, "FIRMS detections not built yet (scripts/build_data.sh)")
    f = pd.read_csv(path)
    g = gpd.GeoDataFrame(f, geometry=gpd.points_from_xy(f.lon, f.lat), crs="EPSG:4326")
    adm1 = gpd.GeoDataFrame.from_features(data.layer("adm1")["features"], crs="EPSG:4326")[["name", "geometry"]]
    g = gpd.sjoin(g, adm1, how="inner", predicate="within").rename(columns={"name": "county"})  # Albania only
    d = pd.DataFrame(g.drop(columns=["geometry", "index_right"]))
    dt = pd.to_datetime(d.acq_date)
    d["year"], d["month"], d["doy"], d["weekday"] = dt.dt.year, dt.dt.month, dt.dt.day_of_year, dt.dt.day_of_week
    d["h3"] = [h3.latlng_to_cell(a, b, HEX_RES) for a, b in zip(d.lat, d.lon)]
    hs = PROCESSED / "hex" / "hex_static.csv"
    if hs.exists():
        s = pd.read_csv(hs, usecols=["h3", "elev_mean_m", "lc_tree", "lc_shrub", "lc_grass", "lc_crop", "pop"])
        d = d.merge(s, on="h3", how="left")
    return d


def _cover(row) -> str:
    """Dominant cover of a detection's hexagon, in four classes."""
    if not np.isfinite(row.lc_tree):
        return "unknown"
    v = {"forest": row.lc_tree, "shrub and grass": row.lc_shrub + row.lc_grass, "cropland": row.lc_crop}
    return max(v, key=v.get)


def _season_quantiles(d: pd.DataFrame) -> list[dict]:
    """Day of year by which 10%, 50% and 90% of each year's season detections had happened."""
    out = []
    s = d[d.month.isin(SEASON_MONTHS)]
    for y, g in s.groupby("year"):
        if len(g) < 30:
            continue
        q = np.percentile(g.doy, [10, 50, 90])
        out.append({"year": int(y), "start": float(q[0]), "peak": float(q[1]), "end": float(q[2]), "n": int(len(g))})
    return out


@lru_cache
def build(county: str | None) -> dict:
    d = _firms()
    if county:
        d = d[d.county == county]
        if len(d) < 50:
            raise HTTPException(404, f"Too few satellite detections in {county!r} for trends")
    m = d[d.sensor == "MODIS"]
    v = d[d.sensor == "VIIRS"]
    years = list(range(int(d.year.min()), int(d.year.max()) + 1))

    fires = data.fires()
    fires = fires[~fires.flag_outside_albania]
    if county:
        fires = fires[fires.county == county]
    e_years = list(range(int(fires.year.min()), int(fires.year.max()) + 1))

    # 1. Annual activity: detections by sensor, day and night, intensity (FRP), mapped area.
    def per_year(frame: pd.DataFrame, fn) -> list:
        g = frame.groupby("year")
        return [fn(g.get_group(y)) if y in g.groups else None for y in years]

    modis_n = [int(x or 0) for x in per_year(m, len)]
    annual = {
        "years": years,
        "modis": modis_n,
        # Hexagon-days with a detection: one big fire counts once a day rather than once per pixel.
        "modis_events": [int(x or 0) for x in per_year(m, lambda g: g.drop_duplicates(["h3", "acq_date"]).shape[0])],
        "modis_night_share": per_year(m, lambda g: float((g.daynight == "N").mean()) if len(g) >= 20 else None),
        "modis_frp_median": per_year(m, lambda g: float(g.frp.median()) if len(g) >= 20 else None),
        "modis_frp_p90": per_year(m, lambda g: float(g.frp.quantile(0.9)) if len(g) >= 20 else None),
        "viirs": [int(x) if x is not None else None for x in per_year(v, len)],
        "effis_years": e_years,
        "effis_fires": [int((fires.year == y).sum()) for y in e_years],
        "effis_area": [float(fires.area_ha_reported[fires.year == y].sum()) for y in e_years],
        "effis_large": [int(((fires.year == y) & (fires.area_ha_reported >= 500)).sum()) for y in e_years],
    }

    # 2. Calendar: year by month. The same season every year, or is it stretching?
    cal_m = m.groupby(["year", "month"]).size().unstack(fill_value=0).reindex(index=years, columns=range(1, 13), fill_value=0)
    cal_e = fires.groupby(["year", "month"]).area_ha_reported.sum().unstack(fill_value=0).reindex(index=e_years, columns=range(1, 13), fill_value=0)

    # 3. Season timing.
    season = _season_quantiles(m)

    # 4. Where it burns: elevation, land cover and repeat burning of MODIS detections, by year.
    elev = per_year(m, lambda g: float(g.elev_mean_m.median()) if len(g) >= 20 and "elev_mean_m" in g else None)
    m = m.assign(cover=m.apply(_cover, axis=1)) if "lc_tree" in m else m.assign(cover="unknown")
    covers = ["forest", "shrub and grass", "cropland"]
    cover_share = {c: per_year(m, lambda g, c=c: float((g.cover == c).mean()) if len(g) >= 20 else None) for c in covers}
    # Share of each year's detections in a hexagon that already had one in the previous five years.
    seen: dict[str, list[int]] = {}
    for y, h in zip(m.year, m.h3):
        seen.setdefault(h, []).append(y)
    reburn = []
    for y in years:
        g = m[m.year == y]
        if y < years[0] + 5 or len(g) < 20:
            reburn.append(None)
            continue
        reburn.append(float(np.mean([any(y - 5 <= z < y for z in seen[h]) for h in g.h3])))

    # 5. Day of week: satellites pass every day, so a weekly rhythm is a human signature.
    wk_m = m.groupby("weekday").size().reindex(range(7), fill_value=0)
    wk_e = pd.to_datetime(fires.fire_date).dt.day_of_week.value_counts().reindex(range(7), fill_value=0)
    # Chi-square against an even spread over the week. Detections cluster within a fire, so the
    # MODIS test counts each hexagon-day once rather than every pixel.
    wk_md = m.drop_duplicates(["h3", "acq_date"]).groupby("weekday").size().reindex(range(7), fill_value=0)
    p_e = float(st.chisquare(wk_e).pvalue) if wk_e.sum() >= 70 else None
    p_m = float(st.chisquare(wk_md).pvalue) if wk_md.sum() >= 70 else None

    # 6. Summer fire weather against the season's outcome.
    weather = None
    mw = PROCESSED / "monthly_weather.csv"
    if mw.exists():
        w = pd.read_csv(mw)
        w["year"], w["mon"] = w.month.str[:4].astype(int), w.month.str[5:7].astype(int)
        s = w[w.mon.isin(SUMMER)].groupby("year").agg(
            fwi=("fwi_mean", "mean"), fwi_p90=("fwi_p90", "mean"), fwi30=("fwi_ge30_days", "mean"),
            tmax_anom=("tmax_anom_c", "mean"), precip_ratio=("precip_ratio", "mean"),
            n_months=("mon", "nunique"))
        s = s[s.n_months == len(SUMMER)]
        wy = [int(y) for y in s.index]
        area = dict(zip(e_years, annual["effis_area"]))
        det = dict(zip(years, modis_n))
        a = np.array([area.get(y, np.nan) for y in wy])
        x = s.fwi.to_numpy()
        ok = np.isfinite(a) & (a > 0)
        rho, p = st.spearmanr(x[ok], np.log10(a[ok])) if ok.sum() >= 5 else (np.nan, np.nan)
        weather = {
            "years": wy, "fwi": s.fwi.round(2).tolist(), "fwi_p90": s.fwi_p90.round(2).tolist(),
            "fwi30_days": s.fwi30.round(2).tolist(), "tmax_anom": s.tmax_anom.round(2).tolist(),
            "precip_ratio": s.precip_ratio.round(3).tolist(),
            "effis_area": [area.get(y) for y in wy], "modis": [det.get(y) for y in wy],
            "rho_area": None if not np.isfinite(rho) else float(rho), "p_area": None if not np.isfinite(p) else float(p),
        }

    # 7. Where it is changing: MODIS detections per res-6 hexagon, early half against late half.
    mid = years[0] + (len(years) // 2)
    hx = m.assign(h6=[h3.cell_to_parent(h, 6) for h in m.h3])
    early = hx[hx.year < mid].groupby("h6").size()
    late = hx[hx.year >= mid].groupby("h6").size()
    ne, nl = mid - years[0], years[-1] - mid + 1
    both = pd.concat([early.rename("early"), late.rename("late")], axis=1).fillna(0)
    both = both[(both.early + both.late) >= 3]
    change = [{"h": h, "early": round(r.early / ne, 3), "late": round(r.late / nl, 3)} for h, r in both.iterrows()]

    t = {
        "modis": _trend(years, modis_n),
        "modis_events": _trend(years, annual["modis_events"]),
        "night_share": _trend(years, annual["modis_night_share"]),
        "frp_median": _trend(years, annual["modis_frp_median"]),
        "season_start": _trend([s_["year"] for s_ in season], [s_["start"] for s_ in season]),
        "season_peak": _trend([s_["year"] for s_ in season], [s_["peak"] for s_ in season]),
        "season_end": _trend([s_["year"] for s_ in season], [s_["end"] for s_ in season]),
        "season_length": _trend([s_["year"] for s_ in season], [s_["end"] - s_["start"] for s_ in season]),
        "elevation": _trend(years, elev),
        "reburn": _trend(years, reburn),
        "effis_area": _trend(e_years, [np.log10(a + 1) for a in annual["effis_area"]]),
        **{f"cover_{c.split()[0]}": _trend(years, cover_share[c]) for c in covers},
    }

    return {
        "county": county,
        "periods": {"early": [years[0], mid - 1], "late": [mid, years[-1]]},
        "annual": annual,
        "calendar": {"modis": cal_m.to_numpy().tolist(), "effis_area": cal_e.round(1).to_numpy().tolist(),
                     "years": years, "effis_years": e_years},
        "season": season,
        "where": {"elevation_median_m": elev, "cover_share": cover_share, "reburn_share": reburn},
        "weekday": {"labels": WEEKDAYS, "modis": wk_m.tolist(), "modis_events": wk_md.tolist(), "effis": wk_e.tolist(),
                    "p_effis": p_e, "p_modis_events": p_m},
        "weather": weather,
        "change": change,
        "trends": t,
        "counts": {"modis": int(len(m)), "viirs": int(len(v)), "effis": int(len(fires))},
    }


def _clean(o):
    """JSON-safe: numpy scalars to Python, NaN to None."""
    if isinstance(o, dict):
        return {k: _clean(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_clean(v) for v in o]
    if isinstance(o, (np.floating, float)):
        return None if not np.isfinite(o) else round(float(o), 4)
    if isinstance(o, np.integer):
        return int(o)
    return o


@router.get("")
def trends(county: str | None = None) -> dict:
    return _clean(build(county or None))
