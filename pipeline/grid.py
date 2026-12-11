"""Build the 100 m national analysis grid (Phase 2).

Usage:
    python -m pipeline.grid

Every layer is written to data/processed/grid/<layer>.tif on one shared grid (UTM, 100 m),
plus grid.json describing the grid and what kind of value each layer holds.

Layers and their provenance:
    mask             derived    1 inside the country outline
    elevation        observed   Copernicus DEM GLO-90, bilinear to 100 m (metres)
    slope            derived    degrees, Horn's method on the 100 m DEM
    aspect           derived    compass bearing the slope faces (downhill), degrees
    landcover        observed   ESA WorldCover 2021, most common 10 m class in each 100 m cell
    fuel             estimated  fuel model assigned from land cover (sim/fuels.py, an assumption)
    population       estimated  WorldPop 2020 people per cell (a model output, not a census)
    dist_road        derived    metres to nearest OSM road or track usable by vehicles
    dist_major_road  derived    metres to nearest OSM primary/secondary/tertiary/trunk road
    dist_built       derived    metres to nearest WorldCover built-up cell
    burn_count       derived    number of EFFIS perimeters 2016-2026 covering the cell
    last_burn_year   derived    most recent EFFIS burn year (0 = never in the record)
"""
import json

import geopandas as gpd
import numpy as np
import pandas as pd
import pyogrio
import rasterio
from rasterio import features
from rasterio.merge import merge
from rasterio.transform import from_origin
from rasterio.warp import Resampling, reproject
from scipy import ndimage

from pipeline.config import CRS_METRIC, GRID_BUFFER, GRID_DIR, GRID_RES, PREFIX, PROCESSED, RAW
from sim.fuels import LANDCOVER_TO_FUEL, fuel_from_landcover

VEHICLE_ROADS = {
    "motorway", "trunk", "primary", "secondary", "tertiary", "unclassified", "residential",
    "motorway_link", "trunk_link", "primary_link", "secondary_link", "tertiary_link",
    "living_street", "service", "track", "road",
}
MAJOR_ROADS = {"motorway", "trunk", "primary", "secondary", "tertiary",
               "motorway_link", "trunk_link", "primary_link", "secondary_link", "tertiary_link"}

PROVENANCE = {
    "mask": "derived", "elevation": "observed", "slope": "derived", "aspect": "derived",
    "landcover": "observed", "fuel": "estimated", "population": "estimated", "dist_road": "derived",
    "dist_major_road": "derived", "dist_built": "derived", "burn_count": "derived",
    "last_burn_year": "derived",
}


class Grid:
    def __init__(self, adm0_metric: gpd.GeoDataFrame):
        xmin, ymin, xmax, ymax = adm0_metric.total_bounds
        xmin = np.floor((xmin - GRID_BUFFER) / GRID_RES) * GRID_RES
        ymin = np.floor((ymin - GRID_BUFFER) / GRID_RES) * GRID_RES
        xmax = np.ceil((xmax + GRID_BUFFER) / GRID_RES) * GRID_RES
        ymax = np.ceil((ymax + GRID_BUFFER) / GRID_RES) * GRID_RES
        self.width = int((xmax - xmin) / GRID_RES)
        self.height = int((ymax - ymin) / GRID_RES)
        self.transform = from_origin(xmin, ymax, GRID_RES, GRID_RES)
        self.bounds = (xmin, ymin, xmax, ymax)
        self.shape = (self.height, self.width)

    def empty(self, dtype, fill=0):
        return np.full(self.shape, fill, dtype=dtype)

    def warp(self, src_paths, resampling, dtype="float32", nodata=None):
        """Reproject one or more source rasters onto the grid. Later tiles fill gaps only."""
        out = self.empty(dtype, 0)
        filled = self.empty(bool, False)
        for path in src_paths:
            with rasterio.open(path) as src:
                part = self.empty(dtype, 0)
                src_nodata = src.nodata if nodata is None else nodata
                reproject(
                    source=rasterio.band(src, 1), destination=part,
                    src_nodata=src_nodata, dst_nodata=0,
                    dst_transform=self.transform, dst_crs=CRS_METRIC,
                    resampling=resampling, warp_mem_limit=512, num_threads=4,
                )
            new = (part != 0) & ~filled
            out[new] = part[new]
            filled |= new
        return out

    def write(self, name: str, arr: np.ndarray, nodata=None) -> None:
        GRID_DIR.mkdir(parents=True, exist_ok=True)
        with rasterio.open(
            GRID_DIR / f"{name}.tif", "w", driver="GTiff", height=self.height, width=self.width,
            count=1, dtype=arr.dtype, crs=CRS_METRIC, transform=self.transform, nodata=nodata,
            compress="deflate", predictor=2 if arr.dtype.kind in "iu" else 3, tiled=True,
        ) as dst:
            dst.write(arr, 1)
        print(f"  {name:16s} {arr.dtype}  min {np.nanmin(arr):.3g}  max {np.nanmax(arr):.3g}")


def slope_aspect(elev: np.ndarray, res: float) -> tuple[np.ndarray, np.ndarray]:
    """Horn (1981) slope in degrees and aspect as the compass bearing of the downhill direction."""
    z = np.pad(elev.astype("float64"), 1, mode="edge")
    a, b, c = z[:-2, :-2], z[:-2, 1:-1], z[:-2, 2:]
    d, f = z[1:-1, :-2], z[1:-1, 2:]
    g, h, i = z[2:, :-2], z[2:, 1:-1], z[2:, 2:]
    dzdx = ((c + 2 * f + i) - (a + 2 * d + g)) / (8 * res)  # +x = east
    dzdy = ((a + 2 * b + c) - (g + 2 * h + i)) / (8 * res)  # +y = north (row 0 is north)
    slope = np.degrees(np.arctan(np.hypot(dzdx, dzdy)))
    # downhill direction is -gradient; bearing measured clockwise from north
    aspect = (np.degrees(np.arctan2(-dzdx, -dzdy)) + 360) % 360
    aspect[slope < 0.5] = 0  # flat: aspect undefined
    return slope.astype("float32"), aspect.astype("float32")


def distance_to(mask: np.ndarray, res: float) -> np.ndarray:
    """Euclidean distance in metres from each cell to the nearest True cell."""
    if not mask.any():
        return np.full(mask.shape, np.inf, dtype="float32")
    return (ndimage.distance_transform_edt(~mask) * res).astype("float32")


def main() -> None:
    adm0 = gpd.read_file(PROCESSED / "adm0.geojson").to_crs(CRS_METRIC)
    grid = Grid(adm0)
    print(f"grid {grid.width} x {grid.height} cells at {GRID_RES:.0f} m, {CRS_METRIC}")

    mask = features.rasterize(adm0.geometry, out_shape=grid.shape, transform=grid.transform, fill=0,
                              default_value=1, dtype="uint8")
    grid.write("mask", mask)

    print("terrain")
    dem_tiles = sorted((RAW / "dem").glob("*.tif"))
    mosaic, mosaic_transform = merge(dem_tiles)
    with rasterio.open(dem_tiles[0]) as ref:
        profile = ref.profile
    elev = grid.empty("float32", 0)
    reproject(mosaic[0], elev, src_transform=mosaic_transform, src_crs=profile["crs"], src_nodata=None,
              dst_transform=grid.transform, dst_crs=CRS_METRIC, resampling=Resampling.bilinear)
    grid.write("elevation", elev)
    slope, aspect = slope_aspect(elev, GRID_RES)
    grid.write("slope", slope)
    grid.write("aspect", aspect)

    print("land cover and fuel")
    lc = grid.warp(sorted((RAW / "worldcover").glob("*.tif")), Resampling.mode, dtype="uint8", nodata=0)
    lc[lc == 0] = 80  # outside every tile is open sea in practice; WorldCover marks sea as 80
    grid.write("landcover", lc)
    fuel = fuel_from_landcover(lc, LANDCOVER_TO_FUEL)
    grid.write("fuel", fuel)

    print("population")
    pop = grid.warp([RAW / "worldpop" / f"{PREFIX}_ppp_2020.tif"], Resampling.sum, dtype="float32")
    pop[pop < 0] = 0
    with rasterio.open(RAW / "worldpop" / f"{PREFIX}_ppp_2020.tif") as src:
        source_total = float(np.nansum(np.where(src.read(1) == src.nodata, 0, src.read(1))))
    print(f"  population total: source {source_total:,.0f}, grid {pop.sum():,.0f}")
    grid.write("population", pop)

    print("roads (OpenStreetMap)")
    pbf = RAW / "osm" / f"{PREFIX}-latest.osm.pbf"
    roads = pyogrio.read_dataframe(pbf, layer="lines", columns=["highway"], where="highway IS NOT NULL")
    roads = roads[roads.highway.isin(VEHICLE_ROADS)].to_crs(CRS_METRIC)
    print(f"  {len(roads):,} road and track segments")
    road_mask = features.rasterize(roads.geometry, out_shape=grid.shape, transform=grid.transform,
                                   all_touched=True, dtype="uint8").astype(bool)
    major = roads[roads.highway.isin(MAJOR_ROADS)]
    major_mask = features.rasterize(major.geometry, out_shape=grid.shape, transform=grid.transform,
                                    all_touched=True, dtype="uint8").astype(bool)
    grid.write("dist_road", distance_to(road_mask, GRID_RES))
    grid.write("dist_major_road", distance_to(major_mask, GRID_RES))
    grid.write("dist_built", distance_to(lc == 50, GRID_RES))

    # Named settlements for the map and for exposure reporting in simulations.
    places = pyogrio.read_dataframe(pbf, layer="points", columns=["name", "place"],
                                    where="place IN ('city','town','village')")
    places = places[places.name.notna()][["name", "place", "geometry"]]
    places.to_file(PROCESSED / "places.geojson", driver="GeoJSON")
    print(f"  {len(places):,} named settlements (city/town/village)")

    print("burn history (EFFIS)")
    fires = gpd.read_file(PROCESSED / "fires.geojson").to_crs(CRS_METRIC)
    fires = fires[fires.area_ha_reported > 0].sort_values("fire_date")
    burn_count = features.rasterize(((g, 1) for g in fires.geometry), out_shape=grid.shape,
                                    transform=grid.transform, merge_alg=features.MergeAlg.add, dtype="uint16")
    years = pd.to_datetime(fires.fire_date).dt.year
    last_year = features.rasterize(zip(fires.geometry, years), out_shape=grid.shape,
                                   transform=grid.transform, dtype="uint16")  # later fires overwrite
    grid.write("burn_count", burn_count)
    grid.write("last_burn_year", last_year)

    meta = {
        "crs": CRS_METRIC, "resolution_m": GRID_RES, "width": grid.width, "height": grid.height,
        "transform": list(grid.transform)[:6], "bounds": grid.bounds,
        "layers": PROVENANCE,
        "fuel_mapping": {str(k): v for k, v in LANDCOVER_TO_FUEL.items()},
        "cells_in_country": int(mask.sum()),
    }
    (GRID_DIR / "grid.json").write_text(json.dumps(meta, indent=2))
    print(json.dumps({k: meta[k] for k in ("width", "height", "cells_in_country")}))


if __name__ == "__main__":
    main()
