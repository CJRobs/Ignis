"""Loads processed layers once and answers filtered queries over them."""
import json
from dataclasses import dataclass
from functools import lru_cache

import geopandas as gpd
import pandas as pd

from pipeline.config import PROCESSED

SIZE_ORDER = ["<30 ha", "30-100 ha", "100-500 ha", "500-1,000 ha", ">1,000 ha"]


@dataclass
class FireFilter:
    year_min: int | None = None
    year_max: int | None = None
    months: list[int] | None = None
    counties: list[str] | None = None
    area_min: float | None = None
    area_max: float | None = None
    include_flagged: bool = True

    def apply(self, fires: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
        mask = pd.Series(True, index=fires.index)
        if self.year_min is not None:
            mask &= fires.year >= self.year_min
        if self.year_max is not None:
            mask &= fires.year <= self.year_max
        if self.months:
            mask &= fires.month.isin(self.months)
        if self.counties:
            mask &= fires.county.isin(self.counties)
        if self.area_min is not None:
            mask &= fires.area_ha_reported >= self.area_min
        if self.area_max is not None:
            mask &= fires.area_ha_reported <= self.area_max
        if not self.include_flagged:
            mask &= ~(fires.flag_outside_albania | fires.flag_zero_area)
        return fires[mask]


# Columns joined onto each fire from Phase 2-3 outputs, if they have been built.
WEATHER_COLS = ["tmax_c", "rh_min_pct", "wind_max_kmh", "wind_dir_deg", "precip_30d_mm", "days_since_rain", "fwi", "isi", "bui"]
SEVERITY_COLS = ["dnbr_mean", "pct_high", "pct_moderate", "pct_low", "pct_unburned", "pre_date", "post_date", "image_bounds"]


@lru_cache
def fires() -> gpd.GeoDataFrame:
    f = gpd.read_file(PROCESSED / "fires.geojson")
    for col in ("fire_date", "final_date"):  # keep dates as plain ISO strings for JSON output
        f[col] = pd.to_datetime(f[col]).dt.strftime("%Y-%m-%d")
    w = PROCESSED / "fire_weather.csv"
    if w.exists():
        f = f.merge(pd.read_csv(w)[["fire_id", *WEATHER_COLS]], on="fire_id", how="left")
    sv = PROCESSED / "fire_severity.csv"
    if sv.exists():
        s = pd.read_csv(sv)
        s = s[s.status == "ok"][["fire_id", *SEVERITY_COLS]].rename(columns={c: f"sev_{c}" for c in SEVERITY_COLS})
        f = f.merge(s, on="fire_id", how="left")
    ml = PROCESSED / "ml" / "results.json"
    if ml.exists():
        pf = pd.DataFrame(json.loads(ml.read_text())["per_fire"])[["fire_id", "p_large_spatial_oof", "pred_area_ha_spatial_oof"]]
        f = f.merge(pf, on="fire_id", how="left")
    return gpd.GeoDataFrame(f, geometry="geometry", crs="EPSG:4326")


@lru_cache
def layer(name: str) -> dict:
    return json.loads((PROCESSED / f"{name}.geojson").read_text())


def stats(f: gpd.GeoDataFrame) -> dict:
    """Aggregates for the analytics panel. All values come straight from the filtered fires."""
    if f.empty:
        return {"fires": 0}
    area = f.area_ha_reported
    largest = f.loc[area.idxmax()]

    def grouped(key: str, order: list | None = None) -> list[dict]:
        g = f.groupby(key, dropna=True).agg(fires=("fire_id", "size"), area_ha=("area_ha_reported", "sum"))
        if order is not None:
            g = g.reindex(order, fill_value=0)
        return [{"key": k, "fires": int(r.fires), "area_ha": float(r.area_ha)} for k, r in g.iterrows()]

    years = list(range(int(f.year.min()), int(f.year.max()) + 1))
    top = f.nlargest(10, "area_ha_reported")
    return {
        "fires": int(len(f)),
        "area_ha": float(area.sum()),
        "median_area_ha": float(area.median()),
        "large_fires_500ha": int((area >= 500).sum()),
        # Share of all burned area caused by the largest 10% of fires: a measure of how
        # concentrated the damage is.
        "top10pct_area_share": float(area.nlargest(max(1, len(f) // 10)).sum() / area.sum()) if area.sum() else None,
        "largest": {
            "fire_id": largest.fire_id, "area_ha": float(largest.area_ha_reported),
            "date": largest.fire_date, "county": largest.county,
        },
        "by_year": grouped("year", years),
        "by_month": grouped("month", list(range(1, 13))),
        "by_county": sorted(grouped("county"), key=lambda r: -r["area_ha"]),
        "by_size_class": grouped("size_class", SIZE_ORDER),
        "by_landcover": sorted(grouped("dominant_landcover"), key=lambda r: -r["area_ha"]),
        "top_fires": [
            {"fire_id": r.fire_id, "area_ha": float(r.area_ha_reported), "date": r.fire_date,
             "county": r.county, "district": r.district, "lon": r.lon, "lat": r.lat}
            for r in top.itertuples()
        ],
    }
