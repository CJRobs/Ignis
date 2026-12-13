"""FastAPI backend for Ignis, the Albania wildfire platform.

Run from the project root:
    .venv/bin/uvicorn backend.app.main:app --reload --port 8000
"""
import json
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import Response

from backend.app import data
from backend.app.ml_api import router as ml_router
from backend.app.occurrence_api import router as occurrence_router
from backend.app.sim_api import router as sim_router
from backend.app.trends_api import router as trends_router
from pipeline.config import PROCESSED

app = FastAPI(title="Ignis API", version="0.7.0")
app.add_middleware(
    CORSMiddleware, allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"], allow_methods=["GET", "POST"],
    allow_headers=["*"],
)
app.add_middleware(GZipMiddleware, minimum_size=2048)
app.include_router(sim_router)
app.include_router(ml_router)
app.include_router(occurrence_router)
app.include_router(trends_router)

LAYERS = {"adm0", "adm1", "adm2"}


def fire_filter(
    year_min: int | None = None,
    year_max: int | None = None,
    months: Annotated[list[int] | None, Query()] = None,
    counties: Annotated[list[str] | None, Query()] = None,
    area_min: float | None = None,
    area_max: float | None = None,
    include_flagged: bool = True,
) -> data.FireFilter:
    return data.FireFilter(year_min, year_max, months, counties, area_min, area_max, include_flagged)


@app.get("/api/health")
def health() -> dict:
    return {"status": "ok", "fires_loaded": len(data.fires())}


@app.get("/api/meta")
def meta() -> dict:
    f = data.fires()
    return {
        "years": [int(f.year.min()), int(f.year.max())],
        "counties": sorted(f.county.dropna().unique().tolist()),
        "area_range_ha": [float(f.area_ha_reported.min()), float(f.area_ha_reported.max())],
        "summary": json.loads((PROCESSED / "fires_summary.json").read_text()),
        "sources": [
            {"name": "EFFIS burnt areas", "provider": "European Commission, Copernicus EMS",
             "coverage": "Albania, 2016 to present", "type": "observed"},
            {"name": "geoBoundaries gbOpen", "provider": "William & Mary geoLab",
             "coverage": "ADM0, ADM1 (12 counties), ADM2 (36 pre-2015 districts)", "type": "observed"},
            {"name": "Copernicus DEM GLO-90", "provider": "ESA / Airbus, via AWS open data",
             "coverage": "Elevation; slope and aspect derived at 100 m", "type": "observed"},
            {"name": "ESA WorldCover 2021 v200", "provider": "ESA, via AWS open data",
             "coverage": "Land cover, 10 m aggregated to 100 m", "type": "observed"},
            {"name": "Fuel models", "provider": "This platform (from WorldCover; Anderson 1982 models)",
             "coverage": "Assigned, not mapped: no fuel map exists for Albania", "type": "estimated"},
            {"name": "ERA5 reanalysis", "provider": "ECMWF / Copernicus C3S, via Open-Meteo",
             "coverage": "Daily fire-day weather and Fire Weather Index per fire, ~25 km grid", "type": "estimated"},
            {"name": "Sentinel-2 L2A (dNBR burn severity)", "provider": "ESA Copernicus, via Element 84 Earth Search",
             "coverage": "Fires >= 100 ha since 2017", "type": "derived"},
            {"name": "OpenStreetMap", "provider": "OSM contributors, Geofabrik extract",
             "coverage": "Roads, tracks and named settlements", "type": "observed"},
            {"name": "WorldPop 2020", "provider": "University of Southampton",
             "coverage": "Population per 100 m cell (modelled)", "type": "estimated"},
        ],
        "caveats": [
            "EFFIS maps burnt areas from satellite imagery. Small fires (below roughly 30 ha in early years) are under-recorded.",
            "Year-to-year counts partly reflect changes in EFFIS mapping, especially 2016 and 2018.",
            "Fire dates are satellite mapping dates. Duration is a lower bound, not observed burning time.",
            "Points mark a location inside each burnt area, not the ignition point (ignition is not recorded).",
            "Burn severity (dNBR) is available for fires of 100 ha or more since 2017 that had clear Sentinel-2 images before and after.",
            "Fire-day weather is ERA5 reanalysis on a ~25 km grid: regional conditions, not measurements at the fire.",
            "Counties are assigned from current boundaries; EFFIS's own province labels are outdated.",
        ],
    }


@app.get("/api/layers/{name}")
def get_layer(name: str) -> dict:
    if name not in LAYERS:
        raise HTTPException(404, f"Unknown layer. Available: {sorted(LAYERS)}")
    return data.layer(name)


@app.get("/api/fires")
def get_fires(flt: Annotated[data.FireFilter, Depends(fire_filter)]) -> Response:
    f = flt.apply(data.fires())
    return Response(f.to_json(drop_id=True), media_type="application/geo+json")


@app.get("/api/stats")
def get_stats(flt: Annotated[data.FireFilter, Depends(fire_filter)]) -> dict:
    f = flt.apply(data.fires())
    return data.stats(f)


@app.get("/api/fires/{fire_id}")
def get_fire(fire_id: str) -> dict:
    f = data.fires()
    match = f[f.fire_id == fire_id]
    if match.empty:
        raise HTTPException(404, "Fire not found")
    return json.loads(match.to_json(drop_id=True))["features"][0]
