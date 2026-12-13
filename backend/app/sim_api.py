"""Simulation and grid-layer endpoints (Phases 4-6)."""
from __future__ import annotations

import functools
import io
import json
import time
from datetime import datetime, timedelta

import numpy as np
import rasterio
from fastapi import APIRouter, HTTPException
from fastapi.responses import Response
from PIL import Image
from pydantic import BaseModel, Field

from pipeline.config import GRID_DIR, PROCESSED, RAW
from sim import scenario as sc
from sim.era5 import era5_hourly
from sim.engine import KIND_BACKBURN
from sim.fuels import FUEL_MODELS, LANDCOVER_TO_FUEL, WORLDCOVER, fuel_from_landcover
from sim.webgrid import b64, to_mercator

router = APIRouter(prefix="/api")

CALIBRATION = PROCESSED / "validation" / "calibration.json"

FUEL_COLORS = {0: (0, 0, 0, 0), 1: (214, 190, 92, 170), 3: (126, 182, 104, 190), 4: (150, 70, 30, 200),
               6: (176, 106, 48, 190), 9: (46, 125, 50, 170)}


def calibrated_ros_adj() -> float:
    """The spread factor fitted to mapped fires (validation/replay.py). The same factor is used with
    firefighting on: the replayed fires all escaped initial attack, so it mostly reflects fuel and
    model error rather than suppression, and no separate factor can be fitted (docs/methodology/06)."""
    if CALIBRATION.exists():
        return float(json.loads(CALIBRATION.read_text()).get("ros_adj", 1.0))
    return 1.0


def _sup_on(d: dict) -> bool:
    return bool(d.get("suppression") and d["suppression"].get("enabled"))


class Weather(BaseModel):
    mode: str = "manual"
    temp_c: float = 33
    rh_pct: float = 25
    wind_kmh: float = 25
    wind_from_deg: float = 315
    live_moisture_pct: float = 90
    diurnal: bool = True
    hourly: dict | None = None


class Suppression(BaseModel):
    """Firefighting resources (sim/suppression.py). Defaults are an assumed typical initial response."""
    enabled: bool = False
    hand_crews: int = Field(2, ge=0, le=50)
    crew_arrival_min: float = Field(45, ge=0, le=1440)
    dozers: int = Field(1, ge=0, le=20)
    dozer_arrival_min: float = Field(90, ge=0, le=1440)
    aircraft: bool = False
    aircraft_arrival_min: float = Field(180, ge=0, le=1440)


class Scenario(BaseModel):
    ignitions: list[dict]
    start: str = "2024-08-01T13:00"
    hours: int = Field(12, ge=1, le=72)
    weather: Weather = Weather()
    interventions: list[dict] = []
    spotting: bool = True
    seed: int = 1
    domain_km: float = Field(40, ge=10, le=80)
    fuel_mapping: str = "default"
    ros_adj: float | None = None
    grid: str = "hex"  # "hex" (Uber H3, resolution 10) or "square" (100 m)
    acceleration: bool = True  # point-source build-up to equilibrium spread (McAlpine & Wakimoto 1991; FBP ST-X-3)
    suppression: Suppression = Suppression()


def _payload(res: dict, inp: dict, summary: dict, *, with_grids: bool = True) -> dict:
    out = {"summary": summary}
    if "m" in inp:  # hexagon run
        from sim import hexgrid

        if with_grids:
            out["hex"] = hexgrid.payload(res, inp)
        return out
    if with_grids:
        arrival = np.where(np.isfinite(res["arrival"]), res["arrival"], -1).astype(np.float32)
        kind = res["kind"].astype(np.uint8)
        kind[res["spot"]] = kind[res["spot"]] | 4  # bit 2: started as a spot fire
        layers = {
            "arrival": arrival,
            "intensity": res["intensity"].astype(np.float32),
            "kind": kind,
            # bit 0 firebreak, bit 1 prescribed burn, bit 2 crew-built line
            "barrier": ((inp["barrier"] > 0).astype(np.uint8) | (inp["treated"].astype(np.uint8) << 1)
                        | ((res["sup_line"] > 0).astype(np.uint8) << 2)),
        }
        merc, bounds, (h, w) = to_mercator(layers, inp["win"].transform, nodata={"arrival": -1})
        out["grid"] = {"bounds": bounds, "width": w, "height": h,
                       **{k: b64(v) for k, v in merc.items()}}
    return out


@router.get("/sim/defaults")
def sim_defaults() -> dict:
    return {
        "scenario": Scenario(ignitions=[]).model_dump(),
        "ros_adj": calibrated_ros_adj(),
        "calibration": json.loads(CALIBRATION.read_text()) if CALIBRATION.exists() else None,
        "fuel_models": {str(k): v[0] for k, v in FUEL_MODELS.items()},
        "fuel_mapping": [{"landcover": WORLDCOVER[lc], "fuel_model": fm,
                          "fuel_name": FUEL_MODELS[fm][0] if fm else "Non-burnable"} for lc, fm in LANDCOVER_TO_FUEL.items()],
        "assumptions": [
            "SIMULATED. A hypothetical scenario for planning and learning, not a forecast of a real fire.",
            "Surface fire only (Rothermel 1972). Crown fire, fire-atmosphere coupling and terrain effects on wind are not modelled.",
            "Firefighting is off unless switched on. When on, crews and dozers build line where the fire is within their reach (Alexander 2001: hand tools below 500 kW/m, machines below 2000 kW/m, below 4000 kW/m with aircraft) at published production rates (NWCG 2021). Crews are not moved, rested or prioritised by value at risk.",
            "Firebreaks and crew lines are crossed with the probability Wilson (1988) measured on experimental grass fires, from fireline intensity, cleared width and woody fuel nearby. Wider breaks than his 15 m are extrapolated.",
            "The calibration factor slows the fire's travel only. Intensity, flames, spotting and breaching use the uncalibrated Rothermel rate.",
            "Fuel is assigned from 2021 satellite land cover (no fuel map exists for Albania). WorldCover labels much maquis as grass or trees.",
            "Wind is uniform over the domain. Dead fuel moisture is estimated from temperature and humidity.",
            "A fire lit from a point builds up to its full spread rate over about 20 minutes (McAlpine and Wakimoto 1991; Canadian FBP System ST-X-3, eq. 70-72, a = 0.115/min). Backburns, as line ignitions, start at full rate. The calibration replays use the same build-up.",
            "Spotting is a stochastic heuristic (seeded); different seeds give different outcomes.",
            "Firebreaks are drawn at grid resolution (100 m squares or ~66 m-edge H3 hexagons); whether fire crosses uses the true cleared width.",
            "A held backburn burns only between its line and the fire. Crossing out of that zone is an escape: the edge holds below 2000 kW/m and above that is crossed with Wilson's probability for the control line's width.",
            "Hexagon runs use Uber H3 resolution 10 (~1.5 ha cells); each takes the landscape value under its centre. Calibration and validation were done on the square grid.",
        ],
    }


@router.post("/sim/run")
def sim_run(scn: Scenario, compare: bool = True) -> dict:
    d = scn.model_dump()
    if not d["ignitions"]:
        raise HTTPException(400, "Place at least one ignition point.")
    user_ros = d["ros_adj"]
    if d["ros_adj"] is None:
        d["ros_adj"] = calibrated_ros_adj()
    d["weather"] = {k: v for k, v in d["weather"].items() if v is not None}
    t0 = time.perf_counter()
    res, inp, summary = sc.run(d)
    out = {"scenario": _payload(res, inp, summary)}
    if compare and (d["interventions"] or _sup_on(d)):
        # Baseline: nothing done at all (no interventions, no firefighting).
        base = {**d, "interventions": [], "suppression": {"enabled": False},
                "ros_adj": user_ros if user_ros is not None else calibrated_ros_adj()}
        bres, binp, bsum = sc.run(base)
        out["baseline"] = _payload(bres, binp, bsum)
        # When does the unchecked fire reach each intervention? (deadline for backburns and breaks)
        deadlines = []
        for iv in d["interventions"]:
            geom = sc.LineString(sc._to_metric(iv.get("line") or iv.get("polygon")))
            if "m" in binp:
                from sim import hexgrid

                t = bres["arrival"][sorted(hexgrid._cells_along(geom, binp["m"]["index"]))]
            else:
                t = bres["arrival"][sc._rasterize([geom], binp["win"]) > 0]
            t = t[np.isfinite(t)]
            deadlines.append({"type": iv["type"], "baseline_arrival_min": round(float(t.min()), 1) if t.size else None})
        out["deadlines"] = deadlines
    weather = inp["sq"]["weather"] if "m" in inp else inp["weather"]
    out["weather_used"] = {k: np.round(np.asarray(v), 3).tolist() for k, v in weather.items() if k != "mlive"}
    out["grid"] = d["grid"]
    out["ros_adj"] = d["ros_adj"]
    out["elapsed_s"] = round(time.perf_counter() - t0, 3)
    return out


@router.post("/sim/ensemble")
def sim_ensemble(scn: Scenario, n: int = 30) -> dict:
    """Burn probability: the scenario run n times with its inputs drawn from their uncertainty (sim/ensemble.py)."""
    from sim import ensemble

    if not 10 <= n <= 100:
        raise HTTPException(400, "Use between 10 and 100 members.")
    d = scn.model_dump()
    if not d["ignitions"]:
        raise HTTPException(400, "Place at least one ignition point.")
    user_ros = d["ros_adj"]
    if d["ros_adj"] is None:
        d["ros_adj"] = calibrated_ros_adj()
    d["weather"] = {k: v for k, v in d["weather"].items() if v is not None}
    t0 = time.perf_counter()
    e = ensemble.run(d, n=n, baseline_ros_adj=user_ros if user_ros is not None else calibrated_ros_adj())
    count, t50, inp = e.pop("count"), e.pop("t50"), e.pop("inp")
    count0 = e.pop("count_baseline", None)
    if "m" in inp:
        from sim import hexgrid

        keep = np.nonzero((count > 0) | ((count0 > 0) if count0 is not None else False))[0]
        e["hex"] = {"h3_res": hexgrid.RES, "cells": [inp["m"]["cells"][i] for i in keep],
                    "p": (count[keep] / n).round(3).tolist(),
                    "t50": np.where(np.isfinite(t50[keep]), t50[keep], -1).round(1).tolist()}
        if count0 is not None:
            e["hex"]["p0"] = (count0[keep] / n).round(3).tolist()
    else:
        win = inp["win"]
        shape = (win.height, win.width)
        layers = {"prob": (count.reshape(shape) / n).astype(np.float32),
                  "t50": np.where(np.isfinite(t50), t50, -1).reshape(shape).astype(np.float32)}
        if count0 is not None:
            layers["prob0"] = (count0.reshape(shape) / n).astype(np.float32)
        merc, bounds, (h, w) = to_mercator(layers, win.transform, nodata={"t50": -1})
        e["grid"] = {"bounds": bounds, "width": w, "height": h, **{k: b64(v) for k, v in merc.items()}}
    e["series"]["t_min"] = list(range(0, d["hours"] * 60 + 10, 10))
    vpath = PROCESSED / "validation" / "ensemble.json"
    if vpath.exists():
        v = json.loads(vpath.read_text())
        e["validation"] = {k: v[k] for k in ("n_members", "test", "all") if k in v}
        for part in ("test", "all"):
            e["validation"].get(part, {}).pop("rank_hist", None)
    e["ros_adj"] = d["ros_adj"]
    e["grid_type"] = d["grid"]
    e["elapsed_s"] = round(time.perf_counter() - t0, 2)
    return e


@router.get("/sim/weather")
def historical_weather(lat: float, lon: float, start: str, hours: int = 24) -> dict:
    """Hourly ERA5 (via Open-Meteo) for a past date and place, to drive a run with real weather (estimated)."""
    t0 = datetime.fromisoformat(start)
    end = t0 + timedelta(hours=hours)
    try:
        data = era5_hourly(round(lat, 2), round(lon, 2), t0.date().isoformat(), end.date().isoformat())
    except Exception as e:
        raise HTTPException(502, f"Could not fetch ERA5 weather: {e}")
    times = [datetime.fromisoformat(t) for t in data["time"]]
    i0 = next((i for i, t in enumerate(times) if t >= t0.replace(minute=0)), 0)
    sl = slice(i0, i0 + hours + 1)
    return {
        "provenance": "ERA5 reanalysis via Open-Meteo (estimated, ~25 km grid)",
        "time": data["time"][sl],
        "temp_c": data["temperature_2m"][sl], "rh_pct": data["relative_humidity_2m"][sl],
        "wind_kmh": data["wind_speed_10m"][sl], "wind_from_deg": data["wind_direction_10m"][sl],
        "precip_mm": data["precipitation"][sl],
    }


# ---------- national display layers ----------

def _read(name: str):
    with rasterio.open(GRID_DIR / f"{name}.tif") as src:
        return src.read(1), src.transform


def _png(rgba: np.ndarray) -> bytes:
    buf = io.BytesIO()
    Image.fromarray(rgba, "RGBA").save(buf, "PNG", optimize=True)
    return buf.getvalue()


def _ramp(values: np.ndarray, stops: list[tuple[float, tuple[int, int, int]]], alpha: int, valid: np.ndarray):
    """Piecewise-linear colour ramp over normalised values (0..1)."""
    rgba = np.zeros(values.shape + (4,), dtype=np.uint8)
    xs = [s[0] for s in stops]
    for ch in range(3):
        rgba[..., ch] = np.interp(values, xs, [s[1][ch] for s in stops]).astype(np.uint8)
    rgba[..., 3] = np.where(valid, alpha, 0)
    return rgba


# one-hue orange ramp, light to dark on the dark basemap (matches the fire-size palette)
ORANGE = [(0.0, (255, 214, 170)), (0.5, (244, 114, 48)), (1.0, (138, 53, 16))]


@functools.lru_cache(maxsize=8)
def layer_image(name: str) -> tuple[bytes, list[float], dict]:
    mask, transform = _read("mask")
    if name == "fuel":
        lc, _ = _read("landcover")
        fuel = fuel_from_landcover(lc)
        rgba = np.zeros(fuel.shape + (4,), dtype=np.uint8)
        for fm, col in FUEL_COLORS.items():
            rgba[fuel == fm] = col
        legend = {"type": "categorical", "provenance": "estimated",
                  "items": [{"label": f"{FUEL_MODELS[fm][0]} (FM {fm})", "color": FUEL_COLORS[fm]} for fm in (1, 3, 6, 9)]}
    elif name == "hillshade":
        elev, _ = _read("elevation")
        slope, _ = _read("slope")
        aspect, _ = _read("aspect")
        az, alt = np.radians(315), np.radians(45)
        s, a = np.radians(slope), np.radians(aspect)
        shade = np.clip(np.sin(alt) * np.cos(s) + np.cos(alt) * np.sin(s) * np.cos(az - a), 0, 1)
        g = (np.round(shade * 24) * (255 / 24)).astype(np.uint8)  # 25 grey levels keep the PNG small
        rgba = np.dstack([g, g, g, np.where(mask > 0, 110, 0).astype(np.uint8)])
        legend = {"type": "none", "provenance": "derived", "note": "Hillshade from Copernicus DEM (sun from the north-west)"}
    elif name == "population":
        pop, _ = _read("population")
        v = np.clip(np.log10(np.maximum(pop, 0.01) + 1) / np.log10(200), 0, 1)
        rgba = _ramp(v, [(0.0, (198, 219, 239)), (0.5, (66, 146, 198)), (1.0, (8, 48, 107))], 200, pop >= 1)
        legend = {"type": "sequential", "provenance": "estimated", "min": "1", "max": "200+ people per hectare",
                  "colors": ["#c6dbef", "#4292c6", "#08306b"]}
    elif name == "burn_count":
        bc, _ = _read("burn_count")
        v = np.clip((bc - 1) / 3, 0, 1)
        rgba = _ramp(v, ORANGE, 210, bc > 0)
        legend = {"type": "sequential", "provenance": "derived", "min": "burned once", "max": "4+ times (2016-2026)",
                  "colors": ["#ffd6aa", "#f47230", "#8a3510"]}
    elif name == "risk":
        path = PROCESSED / "ml" / "risk_1km.tif"
        if not path.exists():
            raise HTTPException(404, "Risk layer not built yet (python -m ml.risk)")
        with rasterio.open(path) as src:
            risk = src.read(1)
            transform = src.transform
        valid = np.isfinite(risk)
        rgba = _ramp(np.nan_to_num(np.clip(risk, 0, 1)), ORANGE, 190, valid)
        legend = {"type": "sequential", "provenance": "estimated", "min": "0%", "max": "100%",
                  "colors": ["#ffd6aa", "#f47230", "#8a3510"],
                  "note": "Modelled chance that a fire starting here reaches 100 ha, under high fire-danger weather"}
        merc, bounds, _ = to_mercator({k: rgba[..., k] for k in range(4)}, transform)
        return _png(np.dstack([merc[k] for k in range(4)])), bounds, legend
    else:
        raise HTTPException(404, f"Unknown layer {name}")
    merc, bounds, _ = to_mercator({k: rgba[..., k] for k in range(4)}, transform)
    return _png(np.dstack([merc[k] for k in range(4)])), bounds, legend


@router.get("/grid/{name}.png")
def grid_png(name: str) -> Response:
    png, _, _ = layer_image(name)
    return Response(png, media_type="image/png", headers={"Cache-Control": "max-age=3600"})


@router.get("/grid/{name}/meta")
def grid_meta(name: str) -> dict:
    _, bounds, legend = layer_image(name)
    return {"bounds": bounds, "legend": legend}


# ---------- intervention search (Phase 7) ----------

class FirebreakSearch(BaseModel):
    scenario: Scenario
    length_km: float = Field(2.0, gt=0, le=20)
    width_m: float = Field(20, gt=0, le=200)
    build_rate_km_h: float = Field(0.5, gt=0, le=10)
    objective: str = "burned_ha"


class BackburnTiming(BaseModel):
    scenario: Scenario
    index: int


def _prepared(scn: Scenario) -> dict:
    d = scn.model_dump()
    if not d["ignitions"]:
        raise HTTPException(400, "Place at least one ignition point.")
    if d["ros_adj"] is None:
        d["ros_adj"] = calibrated_ros_adj()
    d["weather"] = {k: v for k, v in d["weather"].items() if v is not None}
    return d


@router.post("/sim/optimise/firebreak")
def optimise_firebreak(req: FirebreakSearch) -> dict:
    from sim.optimise import suggest_firebreaks

    return suggest_firebreaks(_prepared(req.scenario), req.length_km, req.width_m, req.build_rate_km_h, req.objective)


@router.post("/sim/optimise/backburn")
def optimise_backburn(req: BackburnTiming) -> dict:
    from sim.optimise import backburn_timing

    d = _prepared(req.scenario)
    if not (0 <= req.index < len(d["interventions"])) or d["interventions"][req.index]["type"] != "backburn":
        raise HTTPException(400, "index must point at a backburn intervention")
    return backburn_timing(d, req.index)
