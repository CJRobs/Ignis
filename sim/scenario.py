"""Scenarios: landscape window + weather + interventions -> simulation -> summary (Phases 4-6).

A scenario is a plain dict (JSON from the API, or Python in batch runs):

    {
      "ignitions": [{"lon": 19.9, "lat": 40.3}],
      "start": "2024-08-01T13:00",          # date sets fuel age; hour sets the diurnal cycle
      "hours": 12,
      "weather": {"mode": "manual", "temp_c": 34, "rh_pct": 22, "wind_kmh": 25, "wind_from_deg": 315,
                  "live_moisture_pct": 90, "diurnal": true},
         or      {"mode": "hourly", "hourly": {...arrays...}, "live_moisture_pct": 90}
      "interventions": [
          {"type": "firebreak", "line": [[lon, lat], ...], "width_m": 20},
          {"type": "prescribed_burn", "polygon": [[lon, lat], ...], "years_since": 1},
          {"type": "backburn", "line": [[lon, lat], ...], "start_min": 60, "control_width_m": 8},
      ],
      "suppression": {"enabled": true, "hand_crews": 2, "crew_arrival_min": 45, "dozers": 1,
                      "dozer_arrival_min": 90, "aircraft": false, "aircraft_arrival_min": 180},
      "spotting": true, "seed": 1, "domain_km": 40, "fuel_mapping": "default", "ros_adj": 1.0,
      "acceleration": true,                 # point-source build-up (McAlpine & Wakimoto 1991)
    }
"""
from __future__ import annotations

import functools
import json
import math
from dataclasses import dataclass
from datetime import datetime

import geopandas as gpd
import numpy as np
import pandas as pd
import rasterio
from pyproj import Transformer
from rasterio import features
from rasterio.transform import Affine
from shapely.geometry import LineString, Point, Polygon, mapping
from shapely.ops import transform as shp_transform

from pipeline.config import CRS_METRIC, GRID_DIR, PROCESSED
from sim.engine import ACCEL_POINT, KIND_BACKBURN, KIND_MAIN, spread
from sim.fuels import LANDCOVER_TO_FUEL, LANDCOVER_TO_FUEL_ALT, fuel_from_landcover, fuel_table
from sim.rothermel import dead_fuel_moisture

TO_METRIC = Transformer.from_crs("EPSG:4326", CRS_METRIC, always_xy=True)
TO_WGS84 = Transformer.from_crs(CRS_METRIC, "EPSG:4326", always_xy=True)

# Fuel recovery after burning: fraction of pre-fire fuel f(t) = 1 - (1 - f0) * exp(-t / tau),
# applied to both load and bed depth. tau in years, by fuel model. Grass recovers within a season.
# Shrub values follow the Mediterranean evidence that prescribed burning in shrubland stays
# effective for 2-4 years (Fernandes and Botelho 2003) and barely beyond 5 (Portuguese shrubland
# study, Fire Ecology 2023): with tau = 2.2 the fuel is back to 71% at 2 years, 89% at 4 and 93% at 5.
# Rothermel's spread rate scales roughly with load when load and depth fall together.
REGROWTH_TAU_YEARS = {1: 0.4, 2: 1.5, 3: 0.4, 4: 2.5, 5: 2.2, 6: 2.2, 7: 2.2, 8: 2.0, 9: 2.0, 10: 2.5}
RESIDUAL_WILDFIRE = 0.10
# A prescribed burn is lit in mild weather and leaves more behind than a wildfire: about 30% of
# the fuel (an assumption, not a measured Albanian value).
RESIDUAL_PRESCRIBED = 0.30


def regrowth(fuel: np.ndarray, years: np.ndarray, residual: float) -> np.ndarray:
    tau = np.zeros(int(fuel.max()) + 1 if fuel.size else 1)
    for fm, t in REGROWTH_TAU_YEARS.items():
        if fm < tau.size:
            tau[fm] = t
    tau_c = np.maximum(tau[fuel], 1e-3)
    return (1 - (1 - residual) * np.exp(-np.maximum(years, 0) / tau_c)).astype(np.float32)


@functools.lru_cache(maxsize=1)
def landscape():
    """National grid layers, loaded once."""
    meta = json.loads((GRID_DIR / "grid.json").read_text())
    layers = {}
    for name in ("landcover", "slope", "aspect", "population", "elevation", "mask"):
        with rasterio.open(GRID_DIR / f"{name}.tif") as src:
            layers[name] = src.read(1)
            transform = src.transform
    return meta, transform, layers


@functools.lru_cache(maxsize=1)
def burn_history() -> gpd.GeoDataFrame:
    f = gpd.read_file(PROCESSED / "fires.geojson", columns=["fire_id", "fire_date", "area_ha_reported"]).to_crs(CRS_METRIC)
    f["fire_date"] = pd.to_datetime(f.fire_date)
    return f[f.area_ha_reported > 0]


@functools.lru_cache(maxsize=1)
def places() -> gpd.GeoDataFrame:
    return gpd.read_file(PROCESSED / "places.geojson").to_crs(CRS_METRIC)


@dataclass
class Window:
    row0: int
    col0: int
    height: int
    width: int
    transform: Affine  # metric transform of the window

    def rowcol(self, x, y):
        col, row = ~self.transform * (x, y)
        return int(math.floor(row)), int(math.floor(col))

    def lonlat_bounds(self):
        xmin, ymax = self.transform * (0, 0)
        xmax, ymin = self.transform * (self.width, self.height)
        return xmin, ymin, xmax, ymax


def make_window(center_xy, domain_km: float) -> Window:
    meta, transform, layers = landscape()
    H, W = layers["landcover"].shape
    res = transform.a
    half = int(domain_km * 1000 / res / 2)
    col, row = ~transform * center_xy
    r0 = max(0, int(row) - half)
    c0 = max(0, int(col) - half)
    r1 = min(H, int(row) + half)
    c1 = min(W, int(col) + half)
    return Window(r0, c0, r1 - r0, c1 - c0, transform * Affine.translation(c0, r0))


MANUAL_DEFAULTS = {"temp_c": 33.0, "rh_pct": 25.0, "wind_kmh": 25.0, "wind_from_deg": 315.0}


def hourly_weather(spec: dict, start: datetime, hours: int) -> dict:
    """Hourly wind and dead fuel moisture for the run. Manual mode can add a diurnal cycle."""
    n = hours + 1
    spec = {**MANUAL_DEFAULTS, **spec}
    live = spec.get("live_moisture_pct", 90) / 100
    if spec.get("mode", "manual") == "hourly":
        hw = spec["hourly"]
        temp = np.asarray(hw["temp_c"][:n], dtype=float)
        rh = np.asarray(hw["rh_pct"][:n], dtype=float)
        wind = np.asarray(hw["wind_kmh"][:n], dtype=float)
        wdir = np.asarray(hw["wind_from_deg"][:n], dtype=float)
        rain = np.asarray(hw.get("precip_mm", [0] * n)[:n], dtype=float)
    else:
        hod = (start.hour + np.arange(n)) % 24
        if spec.get("diurnal", True):
            # User values describe mid-afternoon. Overnight: cooler, more humid, lighter wind.
            day = 0.5 * (1 + np.cos((hod - 15) / 24 * 2 * np.pi))  # 1 at 15:00, 0 at 03:00
        else:
            day = np.ones(n)
        temp = spec["temp_c"] - 10 * (1 - day)
        rh = np.minimum(spec["rh_pct"] + (min(spec["rh_pct"] * 2.5, 90) - spec["rh_pct"]) * (1 - day), 100)
        wind = spec["wind_kmh"] * (0.6 + 0.4 * day)
        wdir = np.full(n, float(spec["wind_from_deg"]))
        rain = np.zeros(n)
    m = np.array([dead_fuel_moisture(t, h) for t, h in zip(temp, rh)])
    # Rain wets fine fuels for some hours (simple rule, estimated).
    wet = np.convolve((rain >= 1.0).astype(float), np.ones(6), mode="full")[:n] > 0
    m[wet] = np.maximum(m[wet], 0.30)
    return {"wind_kmh": wind, "wind_from_deg": wdir, "m1": m[:, 0], "m10": m[:, 1], "m100": m[:, 2], "mlive": live,
            "temp_c": temp, "rh_pct": rh}


def _to_metric(coords):
    return [TO_METRIC.transform(lon, lat) for lon, lat in coords]


def _rasterize(geoms, win: Window, value=1, all_touched=True, dtype="float32"):
    return features.rasterize([(g, value) for g in geoms], out_shape=(win.height, win.width), transform=win.transform,
                              all_touched=all_touched, dtype=dtype)


def backburn_zone(line: LineString, fire_xy, cell_m: float):
    """The area a backburn is meant to burn: from its line towards the fire, between the line's ends.

    A single-sided buffer of the line on the fire's side, as deep as the gap to the fire (less one
    cell), plus the line itself. Fire crossing the zone's other edges is a backburn escape.
    """
    fire = Point(*fire_xy)
    depth = max(line.distance(fire) - cell_m, cell_m)
    left, right = line.buffer(depth, single_sided=True), line.buffer(-depth, single_sided=True)
    side = left if left.distance(fire) <= right.distance(fire) else right
    return side.union(line.buffer(cell_m * 0.75))


def _nearest_burnable(fuel, r, c, radius):
    H, W = fuel.shape
    best, best_d = None, None
    for dr in range(-radius, radius + 1):
        for dc in range(-radius, radius + 1):
            rr, cc = r + dr, c + dc
            if 0 <= rr < H and 0 <= cc < W and fuel[rr, cc] > 0:
                d = dr * dr + dc * dc
                if best_d is None or d < best_d:
                    best, best_d = (rr, cc), d
    return best


def build_inputs(scn: dict):
    """Everything the engine needs, in the window's grid."""
    meta, transform, layers = landscape()
    ign = [TO_METRIC.transform(p["lon"], p["lat"]) for p in scn["ignitions"]]
    cx, cy = np.mean([p[0] for p in ign]), np.mean([p[1] for p in ign])
    centre = TO_METRIC.transform(*scn["centre_lonlat"]) if scn.get("centre_lonlat") else (cx, cy)
    win = make_window(centre, scn.get("domain_km", 40))
    sl = (slice(win.row0, win.row0 + win.height), slice(win.col0, win.col0 + win.width))
    lc = layers["landcover"][sl]
    mapping = LANDCOVER_TO_FUEL_ALT if scn.get("fuel_mapping") == "alt" else LANDCOVER_TO_FUEL
    fuel = fuel_from_landcover(lc, mapping)
    tan_slope = np.tan(np.radians(layers["slope"][sl]))
    upslope = np.radians((layers["aspect"][sl] + 180) % 360)
    start = datetime.fromisoformat(scn.get("start", "2024-08-01T13:00"))

    # Fuel age: earlier EFFIS fires in the window reduce fuel, recovering over time.
    hist = burn_history()
    x0, y0, x1, y1 = win.lonlat_bounds()
    prior = hist.cx[x0:x1, y0:y1]
    prior = prior[prior.fire_date < pd.Timestamp(start.date())]
    exclude = set(scn.get("exclude_fire_ids", []))
    prior = prior[~prior.fire_id.isin(exclude)].sort_values("fire_date")
    years = np.full(fuel.shape, np.inf, dtype=np.float32)
    if len(prior):
        age = ((pd.Timestamp(start) - prior.fire_date).dt.days / 365.25).to_numpy()
        years = features.rasterize(zip(prior.geometry, age), out_shape=fuel.shape, transform=win.transform,
                                   fill=np.inf, dtype="float32")  # later (younger) fires overwrite
    load = np.where(np.isfinite(years), regrowth(fuel, years, RESIDUAL_WILDFIRE), 1).astype(np.float32)
    burned_before = np.isfinite(years)

    barrier = np.zeros(fuel.shape, dtype=np.float32)
    zone = np.zeros(fuel.shape, dtype=np.float32)  # held backburn zones: control-line width, 0 outside
    treated = np.zeros(fuel.shape, dtype=bool)
    ignitions = []
    notes = []
    for x, y in ign:
        r, c = win.rowcol(x, y)
        snapped = _nearest_burnable(fuel, r, c, radius=5)
        if snapped is None:
            notes.append("An ignition point is not on burnable fuel (no burnable cell within 500 m); it was ignored.")
            continue
        if snapped != (r, c):
            notes.append("An ignition point was on non-burnable land and was moved to the nearest burnable cell.")
        ignitions.append((snapped[0], snapped[1], 0.0, KIND_MAIN))

    for iv in scn.get("interventions", []):
        t = iv["type"]
        if t == "firebreak":
            line = LineString(_to_metric(iv["line"]))
            cells = _rasterize([line], win) > 0
            barrier[cells] = np.maximum(barrier[cells], float(iv.get("width_m", 20)))
        elif t == "prescribed_burn":
            poly = Polygon(_to_metric(iv["polygon"]))
            cells = _rasterize([poly], win, all_touched=False) > 0
            f = regrowth(fuel, np.full(fuel.shape, float(iv.get("years_since", 1)), dtype=np.float32), RESIDUAL_PRESCRIBED)
            load[cells] = np.minimum(load[cells], f[cells])
            treated |= cells
        elif t == "backburn":
            line = LineString(_to_metric(iv["line"]))
            cells = np.argwhere(_rasterize([line], win) > 0)
            for r, c in cells:
                ignitions.append((int(r), int(c), float(iv.get("start_min", 60)), KIND_BACKBURN))
            cw = float(iv.get("control_width_m", 8))
            if cw > 0:  # 0 = an unheld burn, free to spread anywhere
                z = (_rasterize([backburn_zone(line, (cx, cy), transform.a)], win, all_touched=False) > 0)
                z |= _rasterize([line], win) > 0
                zone[z] = np.maximum(zone[z], cw)
    weather = hourly_weather(scn.get("weather", {}), start, int(scn.get("hours", 12)))
    return dict(notes=notes, win=win, fuel=fuel, lc=lc, tan_slope=tan_slope, upslope=upslope, load=load, barrier=barrier,
                zone=zone, treated=treated, burned_before=burned_before, ignitions=ignitions, weather=weather, start=start,
                population=layers["population"][sl], sl=sl)


def summarise_core(res: dict, pop, built, cell_ha, hours: int, win: Window, reached_at, notes, step_min: int = 10,
                   zone=None, suppression=None) -> dict:
    """Time series and totals for any cell layout. cell_ha may be one number or one per cell;
    reached_at(x, y) gives the time fire comes within ~150-200 m of a point (inf if never).
    zone: held backburn zones (backburn outside them counts as escaped); suppression: the spec used."""
    arr = np.ravel(res["arrival"])
    pop, built = np.ravel(pop), np.ravel(built)
    ha = np.broadcast_to(np.asarray(cell_ha, dtype=float), arr.shape).ravel()
    kind, inten_all, flame_all = np.ravel(res["kind"]), np.ravel(res["intensity"]), np.ravel(res["flame"])
    times = np.arange(0, hours * 60 + step_min, step_min)
    burned = np.isfinite(arr)
    order = np.argsort(np.where(burned, arr, np.inf))
    sorted_t = np.where(burned, arr, np.inf)[order]
    n_by_t = np.searchsorted(sorted_t, times, side="right")
    cum = lambda v: np.concatenate([[0], np.cumsum(v[order])])  # noqa: E731
    ha_cum, pop_cum = cum(ha), cum(pop)
    built_cum, bb_cum = cum(built * ha), cum((kind == KIND_BACKBURN) * ha)
    inten = inten_all[order]
    new_int, prev = [], 0
    for n in n_by_t:
        seg = inten[prev:n]
        new_int.append(float(np.percentile(seg, 90)) if seg.size else 0.0)
        prev = n
    active_start = np.searchsorted(sorted_t, times - 30, side="right")  # ignited within 30 minutes
    series = {
        "t_min": times.tolist(),
        "burned_ha": ha_cum[n_by_t].round(1).tolist(),
        "active_ha": (ha_cum[n_by_t] - ha_cum[active_start]).round(1).tolist(),
        "population": pop_cum[n_by_t].round(0).tolist(),
        "built_ha": built_cum[n_by_t].round(1).tolist(),
        "backburn_ha": bb_cum[n_by_t].round(1).tolist(),
        "intensity_p90": np.round(new_int, 0).tolist(),
    }
    x0, y0, x1, y1 = win.lonlat_bounds()
    reached = []
    for _, p in places().cx[x0:x1, y0:y1].iterrows():
        t = reached_at(p.geometry.x, p.geometry.y)
        if np.isfinite(t):
            reached.append({"name": p["name"], "place": p["place"], "t_min": round(float(t), 1)})
    reached.sort(key=lambda d: d["t_min"])
    intens, flames = inten_all[burned], flame_all[burned]
    zone_v = np.ravel(zone) if zone is not None else np.zeros(arr.shape)
    escaped = (kind == KIND_BACKBURN) & (zone_v <= 0) & burned & bool((zone_v > 0).any())
    last = float(arr[burned].max()) if burned.any() else 0.0
    sup_on = bool(suppression and suppression.get("enabled"))
    firefighting = None
    if sup_on:
        line = np.ravel(res["sup_line"]) > 0
        firefighting = {
            "hand_line_km": round(res["line_m"][0] / 1000, 2),
            "dozer_line_km": round(res["line_m"][1] / 1000, 2),
            "line_cells": int(line.sum()),
            "line_crossed": int(res["line_breach_cells"]),
            "line_held_attempts": int(res["line_held"]),
            "breaks_held_by_crews": int(res["break_patrol_held"]),
        }
    return {
        "notes": notes,
        "series": series,
        "settlements_reached": reached,
        "totals": {
            "burned_ha": round(float(ha[burned].sum()), 1),
            "backburn_ha": round(float(ha[kind == KIND_BACKBURN].sum()), 1),
            "population_in_burned_cells": round(float(pop[burned].sum())),
            "built_up_ha_burned": round(float(ha[built.astype(bool) & burned].sum()), 1),
            "max_ros_m_min": round(float(np.max(res["ros"])), 1) if np.size(res["ros"]) else 0,
            "p90_intensity_kw_m": round(float(np.percentile(intens, 90)), 0) if intens.size else 0,
            "max_flame_m": round(float(flames.max()), 1) if flames.size else 0,
            "spot_fires": res["n_spots"],
            "reached_domain_edge": res["edge_hit"],
            "firebreak_breaches": int(res["breach_cells"]),
            "backburn_escape_ha": round(float(ha[escaped].sum()), 1),
            "last_spread_min": round(last, 1),
            "stopped_spreading": bool(burned.any() and last < hours * 60 - 30),
        },
        "firefighting": firefighting,
    }


def summarise(res: dict, inp: dict, hours: int, step_min: int = 10) -> dict:
    win = inp["win"]
    a = np.where(np.isfinite(res["arrival"]), res["arrival"], np.inf)

    def reached_at(x, y):  # within 200 m of a burned cell
        r, c = win.rowcol(x, y)
        if not (0 <= r < win.height and 0 <= c < win.width):
            return np.inf
        return float(np.min(a[max(r - 2, 0): r + 3, max(c - 2, 0): c + 3]))

    return summarise_core(res, inp["population"], inp["lc"] == 50, (win.transform.a ** 2) / 1e4, hours, win,
                          reached_at, inp["notes"], step_min, zone=inp["zone"], suppression=inp.get("suppression"))


def run(scn: dict) -> tuple[dict, dict, dict]:
    """Run one scenario on its grid ("square" 100 m, or "hex" H3). Returns (result, inputs, summary)."""
    if scn.get("grid") == "hex":
        from sim import hexgrid

        return hexgrid.run(scn)
    inp = build_inputs(scn)
    inp["suppression"] = scn.get("suppression")
    hours = int(scn.get("hours", 12))
    res = spread(inp["fuel"], inp["tan_slope"], inp["upslope"], fuel_table(), inp["ignitions"], inp["weather"],
                 load_mult=inp["load"], depth_mult=inp["load"], barrier_w=inp["barrier"], zone_w=inp["zone"],
                 t_max=hours * 60, ros_adj=float(scn.get("ros_adj", 1.0)), cell=inp["win"].transform.a,
                 spotting=bool(scn.get("spotting", True)), spot_rate=float(scn.get("spot_rate", 0.02)),
                 seed=int(scn.get("seed", 1)), accel=accel_constant(scn), suppression=scn.get("suppression"))
    return res, inp, summarise(res, inp, hours)


def accel_constant(scn: dict) -> float:
    """Acceleration constant for a scenario: ST-X-3 point-source value, or 0 (equilibrium from the start)."""
    return ACCEL_POINT if scn.get("acceleration", True) else 0.0


def geojson_lonlat(geom_metric):
    return mapping(shp_transform(lambda x, y, z=None: TO_WGS84.transform(x, y), geom_metric))
