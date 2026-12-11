"""Turn raw downloads into clean, analysis-ready layers in data/processed/.

Usage:
    python -m pipeline.process

Every output column is one of:
    observed  - copied from the source dataset
    derived   - computed by us from observed values (documented below)
Nothing is estimated or filled in. Missing values stay missing.
"""
import json

import geopandas as gpd
import numpy as np
import pandas as pd

from pipeline.config import CRS_METRIC, CRS_WGS84, PREFIX, PROCESSED, RAW

# EFFIS land-cover columns: % of the burnt area in each class (observed).
LANDCOVER = {
    "BROADLEA": "broadleaf_forest",
    "CONIFER": "coniferous_forest",
    "MIXED": "mixed_forest",
    "SCLEROPH": "sclerophyllous_shrub",  # Mediterranean maquis / garrigue
    "TRANSIT": "transitional_woodland_shrub",
    "OTHERNATLC": "other_natural",
    "AGRIAREAS": "agricultural",
    "ARTIFSURF": "artificial",
    "OTHERLC": "other",
}

SIZE_CLASSES = [0, 30, 100, 500, 1000, np.inf]
SIZE_LABELS = ["<30 ha", "30-100 ha", "100-500 ha", "500-1,000 ha", ">1,000 ha"]

SEASONS = {12: "winter", 1: "winter", 2: "winter", 3: "spring", 4: "spring", 5: "spring",
           6: "summer", 7: "summer", 8: "summer", 9: "autumn", 10: "autumn", 11: "autumn"}


def load_boundaries() -> dict[str, gpd.GeoDataFrame]:
    out = {}
    for level in ("adm0", "adm1", "adm2"):
        g = gpd.read_file(RAW / "boundaries" / f"{PREFIX}_{level}.geojson")[["shapeName", "geometry"]]
        # geoBoundaries ADM2 lists some districts as more than one part: merge them by name.
        g = g.dissolve(by="shapeName", as_index=False).rename(columns={"shapeName": "name"})
        out[level] = g.to_crs(CRS_WGS84)
    return out


def process_fires(bounds: dict[str, gpd.GeoDataFrame]) -> gpd.GeoDataFrame:
    raw = gpd.read_file(RAW / "effis" / "effis_burnt_areas_archive.geojson").to_crs(CRS_WGS84)

    fires = gpd.GeoDataFrame(
        {
            "fire_id": "EFFIS-" + raw["id"].astype(str),
            # observed
            "fire_date": pd.to_datetime(raw["FIREDATE"], errors="coerce").dt.normalize(),
            "final_date": pd.to_datetime(raw["FINALDATE"], errors="coerce").dt.normalize(),
            "area_ha_reported": pd.to_numeric(raw["AREA_HA"], errors="coerce"),
            "natura2000_pct": pd.to_numeric(raw["PERCNA2K"], errors="coerce"),
            "effis_province": raw["PROVINCE"],
            "effis_commune": raw["COMMUNE"],
        },
        geometry=raw.geometry.make_valid(),
        crs=CRS_WGS84,
    )
    for src, dst in LANDCOVER.items():
        fires[f"lc_{dst}_pct"] = pd.to_numeric(raw[src], errors="coerce")

    # derived: calendar fields
    fires["year"] = fires.fire_date.dt.year
    fires["month"] = fires.fire_date.dt.month
    fires["season"] = fires.month.map(SEASONS)
    fires["doy"] = fires.fire_date.dt.dayofyear
    # derived: days between first and last detection, inclusive. EFFIS dates are mapping
    # dates, so this is an approximate lower bound on how long the fire was active.
    fires["duration_days"] = (fires.final_date - fires.fire_date).dt.days + 1

    # derived: geometric area in metres, as a cross-check on the reported area
    metric = fires.to_crs(CRS_METRIC)
    fires["area_ha_geom"] = (metric.area / 1e4).round(1)
    fires["perimeter_km"] = (metric.length / 1e3).round(2)
    centroids = metric.representative_point().to_crs(CRS_WGS84)  # always inside the polygon
    fires["lon"] = centroids.x.round(5)
    fires["lat"] = centroids.y.round(5)

    fires["size_class"] = pd.cut(fires.area_ha_reported, SIZE_CLASSES, labels=SIZE_LABELS, right=False).astype(str)
    lc_cols = [f"lc_{v}_pct" for v in LANDCOVER.values()]
    has_lc = fires[lc_cols].fillna(0).sum(axis=1) > 0  # some fires have no breakdown at all
    fires["dominant_landcover"] = pd.Series(None, index=fires.index, dtype="object")  # None -> JSON null
    fires.loc[has_lc, "dominant_landcover"] = (
        fires.loc[has_lc, lc_cols].fillna(0).idxmax(axis=1).str.removeprefix("lc_").str.removesuffix("_pct")
    )

    # derived: region from our own spatial join (EFFIS's PROVINCE labels are out of date)
    points = gpd.GeoDataFrame(fires[["fire_id"]], geometry=centroids, crs=CRS_WGS84)
    for level, column in (("adm1", "county"), ("adm2", "district")):
        joined = gpd.sjoin(points, bounds[level], how="left", predicate="within")
        fires[column] = joined.groupby(level=0)["name"].first()

    # quality flags: kept in the data, never silently dropped
    fires["flag_outside_albania"] = fires.county.isna()
    fires["flag_zero_area"] = fires.area_ha_reported.fillna(0) <= 0
    # EFFIS rounds area to whole hectares, so only flag differences that are both >25% and >5 ha
    area_diff = (fires.area_ha_geom - fires.area_ha_reported).abs()
    fires["flag_area_mismatch"] = (area_diff > 0.25 * fires.area_ha_reported) & (area_diff > 5)
    return fires.sort_values("fire_date").reset_index(drop=True)


def main() -> None:
    PROCESSED.mkdir(parents=True, exist_ok=True)
    bounds = load_boundaries()
    for level, g in bounds.items():
        g.to_file(PROCESSED / f"{level}.geojson", driver="GeoJSON")

    fires = process_fires(bounds)
    out = fires.copy()
    for col in ("fire_date", "final_date"):
        out[col] = out[col].dt.strftime("%Y-%m-%d")
    # ~10 m tolerance: keeps perimeters faithful while making the file far smaller for the browser
    out["geometry"] = out.geometry.simplify(0.0001, preserve_topology=True)
    out.to_file(PROCESSED / "fires.geojson", driver="GeoJSON", COORDINATE_PRECISION=5)

    summary = {
        "fires": len(fires),
        "first_fire": str(fires.fire_date.min().date()),
        "last_fire": str(fires.fire_date.max().date()),
        "total_area_ha_reported": float(fires.area_ha_reported.sum()),
        "flags": {c: int(fires[c].sum()) for c in fires.columns if c.startswith("flag_")},
        "fires_without_county": fires.loc[fires.flag_outside_albania, ["fire_id", "effis_province", "area_ha_reported"]].to_dict("records"),
    }
    (PROCESSED / "fires_summary.json").write_text(json.dumps(summary, indent=2, default=str))
    print(json.dumps({k: v for k, v in summary.items() if k != "fires_without_county"}, indent=2))
    print("fires per county:", fires.county.value_counts(dropna=False).to_dict())


if __name__ == "__main__":
    main()
