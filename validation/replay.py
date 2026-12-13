"""Replay historical fires through the simulator and compare with the mapped perimeters (Phase 7).

Usage:
    python -m validation.replay [--min-ha 300] [--limit N]

For each EFFIS fire of at least --min-ha hectares:
1. Weather: hourly ERA5 at the fire (estimated), from 12:00 local time on the first mapped date.
2. Ignition: UNKNOWN in the record, so it is ESTIMATED as the upwind end of the mapped perimeter
   under the first afternoon's wind. Start time is assumed to be 12:00.
3. Fuel: as in the simulator, with recovery from earlier fires; the fire itself is excluded.
4. Two tests:
   - Fixed duration: run for the EFFIS duration (1-3 days, a lower bound) and compare burned
     area and overlap (IoU = intersection / union). This mixes up spread rate and suppression,
     which the simulator does not model.
   - Matched area: take the simulated fire at the moment it reaches the observed area, and compare
     its shape (IoU). This isolates direction and shape from speed. Two reference models get the
     same test from the same ignition: a circle, and an ellipse stretched along the wind.
     If the simulator cannot beat the ellipse, fuel and terrain add nothing.
5. Calibration: a single spread-rate multiplier (ros_adj) is chosen on fires up to 2022 so that the
   median fixed-duration area ratio is closest to 1, then tested on 2023 onwards. This absorbs
   suppression, fuel-map error and everything else; it is a correction factor, not physics.
6. Firefighting check (a diagnostic, not a calibration): the same replays with the firefighting
   model switched on (sim/suppression.py DEFAULT_RESPONSE: two hand crews at 45 minutes, one dozer
   at 90, no aircraft; assumed, as the record holds no resources). Every fire here is >= 300 ha,
   so every one escaped initial attack; fires that crews contained are missing from the sample.
   A factor fitted on them would be biased, so none is fitted. The check shows how far the modelled
   response would have shrunk fires that in reality were not stopped.

Spotting is off here so that runs are deterministic.

Outputs: data/processed/validation/replays.json and calibration.json.
"""
import argparse
import json
import math
import os
from concurrent.futures import ProcessPoolExecutor, as_completed
from datetime import datetime, timedelta

import geopandas as gpd
import numpy as np
import pandas as pd
from rasterio import features
from shapely.geometry import Point

from pipeline.config import CRS_METRIC, PROCESSED
from sim import scenario as sc
from sim.engine import ACCEL_POINT, spread
from sim.era5 import era5_hourly
from sim.fuels import fuel_table
from sim.suppression import DEFAULT_RESPONSE

OUT = PROCESSED / "validation"
ROS_GRID = [0.15, 0.25, 0.35, 0.5, 0.7, 1.0]
SUP_GRID = [0.35, 0.5, 0.7, 1.0, 1.4]
SUPPRESSION = {"enabled": True, **DEFAULT_RESPONSE}
TRAIN_MAX_YEAR = 2022


def iou(a: np.ndarray, b: np.ndarray) -> float:
    union = (a | b).sum()
    return float((a & b).sum() / union) if union else 0.0


def estimated_ignition(poly, wind_from_deg: float, win: sc.Window, inside: np.ndarray):
    """Cell inside the perimeter at its upwind end, near the central axis along the wind."""
    rows, cols = np.nonzero(inside)
    xs, ys = win.transform * (cols + 0.5, rows + 0.5)
    to = math.radians(wind_from_deg + 180)
    along = xs * math.sin(to) + ys * math.cos(to)
    across = xs * math.cos(to) - ys * math.sin(to)
    upwind = along <= np.percentile(along, 5)
    i = np.argmin(np.abs(across[upwind] - np.median(across)))
    return int(rows[upwind][i]), int(cols[upwind][i])


def reference_shapes(r0, c0, area_cells, wind_from_deg, shape):
    """Circle and wind-aligned ellipse (length:breadth 2.5, ignition at the rear focus) of equal area."""
    H, W = shape
    rr, cc = np.mgrid[0:H, 0:W]
    dy, dx = -(rr - r0), cc - c0  # north and east, in cells
    circle = dx * dx + dy * dy <= area_cells / math.pi
    lb = 2.5
    a = math.sqrt(area_cells * lb / math.pi)
    b = a / lb
    f = math.sqrt(a * a - b * b)  # focus offset: ignition sits at the rear focus
    to = math.radians(wind_from_deg + 180)
    along = dx * math.sin(to) + dy * math.cos(to) - f
    across = dx * math.cos(to) - dy * math.sin(to)
    ellipse = (along / a) ** 2 + (across / b) ** 2 <= 1
    return circle, ellipse


def replay(fire, hours_cap: int = 72) -> dict | None:
    poly = fire.geometry
    start = datetime.fromisoformat(f"{fire.fire_date:%Y-%m-%d}T12:00")
    days = int(np.clip(fire.duration_days if np.isfinite(fire.duration_days) else 1, 1, 3))
    hours = min(days * 24, hours_cap)
    lon, lat = sc.TO_WGS84.transform(poly.centroid.x, poly.centroid.y)
    end = start + timedelta(hours=hours + 1)
    hw = era5_hourly(round(lat, 2), round(lon, 2), start.date().isoformat(), end.date().isoformat())
    times = [datetime.fromisoformat(t) for t in hw["time"]]
    i0 = times.index(start)
    sl = slice(i0, i0 + hours + 1)
    hourly = {"temp_c": hw["temperature_2m"][sl], "rh_pct": hw["relative_humidity_2m"][sl],
              "wind_kmh": hw["wind_speed_10m"][sl], "wind_from_deg": hw["wind_direction_10m"][sl],
              "precip_mm": hw["precipitation"][sl]}
    if any(v is None for v in hourly["wind_kmh"]):
        return None
    # Afternoon wind (12:00-18:00) as a vector mean, for the ignition estimate.
    w = np.radians(hourly["wind_from_deg"][:7])
    s = np.asarray(hourly["wind_kmh"][:7])
    wind_from = (math.degrees(math.atan2((s * np.sin(w)).sum(), (s * np.cos(w)).sum())) + 360) % 360

    side_km = float(np.clip(math.sqrt(poly.area) / 1000 * 4, 20, 60))
    win = sc.make_window((poly.centroid.x, poly.centroid.y), side_km)
    inside = features.rasterize([poly], out_shape=(win.height, win.width), transform=win.transform, dtype="uint8") > 0
    if inside.sum() < 5:
        return None
    r0, c0 = estimated_ignition(poly, wind_from, win, inside)
    ign_lon, ign_lat = sc.TO_WGS84.transform(*(win.transform * (c0 + 0.5, r0 + 0.5)))

    scn = {"ignitions": [{"lon": ign_lon, "lat": ign_lat}], "start": start.isoformat(timespec="minutes"), "hours": hours,
           "weather": {"mode": "hourly", "hourly": hourly, "live_moisture_pct": 90}, "spotting": False,
           "domain_km": side_km, "centre_lonlat": [lon, lat], "exclude_fire_ids": [fire.fire_id]}
    inp = sc.build_inputs(scn)
    if (inp["win"].row0, inp["win"].col0, inp["win"].height) != (win.row0, win.col0, win.height):
        raise RuntimeError("simulation window does not match the observation window")
    obs = inside
    out = {"fire_id": fire.fire_id, "fire_date": f"{fire.fire_date:%Y-%m-%d}", "year": int(fire.year),
           "county": fire.county, "area_ha_obs": float(fire.area_ha_reported), "hours": hours,
           "ignition_est": [round(ign_lon, 5), round(ign_lat, 5)], "wind_from_deg": round(wind_from),
           "wind_kmh_mean": round(float(np.mean(hourly["wind_kmh"])), 1),
           "rh_min": round(float(np.min(hourly["rh_pct"])), 0), "tmax": round(float(np.max(hourly["temp_c"])), 1),
           "obs_burnable_share": round(float((inp["fuel"][obs] > 0).mean()), 3), "runs": {}}
    out["scenario"] = {k: v for k, v in scn.items() if k != "exclude_fire_ids"} | {"exclude_fire_ids": [fire.fire_id]}
    for mapping in ("default", "alt"):
        fuel = inp["fuel"] if mapping == "default" else sc.fuel_from_landcover(inp["lc"], sc.LANDCOVER_TO_FUEL_ALT)
        for k in ROS_GRID:
            res = spread(fuel, inp["tan_slope"], inp["upslope"], fuel_table(), inp["ignitions"], inp["weather"],
                         load_mult=inp["load"], depth_mult=inp["load"], barrier_w=inp["barrier"], t_max=hours * 60,
                         ros_adj=k, spotting=False, accel=ACCEL_POINT)  # as the Simulator runs by default
            sim = np.isfinite(res["arrival"])
            out["runs"][f"{mapping}:{k}"] = {
                "area_ratio": round(float(sim.sum() / max(obs.sum(), 1)), 3),
                "iou": round(iou(sim, obs), 3),
                "edge": res["edge_hit"],
            }
    for k in SUP_GRID:
        res = spread(inp["fuel"], inp["tan_slope"], inp["upslope"], fuel_table(), inp["ignitions"], inp["weather"],
                     load_mult=inp["load"], depth_mult=inp["load"], barrier_w=inp["barrier"], t_max=hours * 60,
                     ros_adj=k, spotting=False, accel=ACCEL_POINT, suppression=SUPPRESSION, seed=1)
        sim = np.isfinite(res["arrival"])
        out["runs"][f"sup:{k}"] = {"area_ratio": round(float(sim.sum() / max(obs.sum(), 1)), 3),
                                   "iou": round(iou(sim, obs), 3), "edge": res["edge_hit"]}
    # Matched-area shape test, from a long unconstrained run (speed does not matter here).
    res = spread(inp["fuel"], inp["tan_slope"], inp["upslope"], fuel_table(), inp["ignitions"], inp["weather"],
                 load_mult=inp["load"], depth_mult=inp["load"], barrier_w=inp["barrier"], t_max=hours * 60 * 50,
                 ros_adj=1.0, spotting=False)
    arr = res["arrival"]
    n = int(obs.sum())
    finite = np.sort(arr[np.isfinite(arr)])
    if finite.size >= n:
        t_star = finite[n - 1]
        sim_m = arr <= t_star
        circle, ellipse = reference_shapes(r0, c0, n, wind_from, obs.shape)
        out["matched"] = {"sim": round(iou(sim_m, obs), 3), "ellipse": round(iou(ellipse, obs), 3),
                          "circle": round(iou(circle, obs), 3), "t_star_h": round(float(t_star) / 60, 1)}
    else:
        out["matched"] = {"sim": None, "ellipse": None, "circle": None, "note": "simulated fire could not reach the observed area"}
    return out


def summarise(fires: list[dict]) -> dict:
    df = pd.DataFrame(fires)
    train = df[df.year <= TRAIN_MAX_YEAR]
    test = df[df.year > TRAIN_MAX_YEAR]

    def stats(sub, key):
        ratio = sub.runs.map(lambda r: r[key]["area_ratio"])
        io = sub.runs.map(lambda r: r[key]["iou"])
        return {"n": int(len(sub)), "median_area_ratio": round(float(ratio.median()), 3),
                "median_abs_log10_ratio": round(float(np.abs(np.log10(np.maximum(ratio, 1e-3))).median()), 3),
                "median_iou": round(float(io.median()), 3), "share_iou_over_0_3": round(float((io > 0.3).mean()), 3)}

    curve = [{"ros_adj": k, **stats(train, f"default:{k}")} for k in ROS_GRID]
    best = min(curve, key=lambda c: abs(math.log10(max(c["median_area_ratio"], 1e-3))))
    k = best["ros_adj"]
    sup_curve = [{"ros_adj": v, **stats(df, f"sup:{v}")} for v in SUP_GRID]
    m = df.matched.apply(pd.Series)
    ok = m.sim.notna()
    matched = {
        "n": int(ok.sum()),
        "median_iou": {s: round(float(m.loc[ok, s].median()), 3) for s in ("sim", "ellipse", "circle")},
        "sim_beats_ellipse": round(float((m.loc[ok, "sim"] > m.loc[ok, "ellipse"]).mean()), 3),
        "sim_beats_circle": round(float((m.loc[ok, "sim"] > m.loc[ok, "circle"]).mean()), 3),
        "could_not_reach_area": int((~ok).sum()),
    }
    return {
        "calibration": {"ros_adj": k, "chosen_on": f"fires {int(train.year.min())}-{TRAIN_MAX_YEAR} (n={len(train)})",
                        "rule": "median simulated/observed area ratio closest to 1 at the EFFIS duration", "curve": curve},
        "suppression_check": {"response": SUPPRESSION, "fires": "all replayed fires (each >= 300 ha, so each escaped initial attack)",
                              "curve": sup_curve, "at_calibrated": stats(df, f"sup:{k}") if k in SUP_GRID else None},
        "test": {"period": f"{TRAIN_MAX_YEAR + 1}-{int(df.year.max())}", **stats(test, f"default:{k}")},
        "train": stats(train, f"default:{k}"),
        "fuel_mapping_alt": {"description": "Shrubland as chaparral (fuel model 4) instead of model 6, at the calibrated ros_adj, all fires",
                             "alt": stats(df, f"alt:{k}"), "default": stats(df, f"default:{k}")},
        "matched_area": matched,
    }


def _replay_safe(fire):
    try:
        return fire.fire_id, replay(fire), None
    except Exception as e:
        return fire.fire_id, None, f"{type(e).__name__}: {e}"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--min-ha", type=float, default=300)
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--workers", type=int, default=max(1, (os.cpu_count() or 2) - 1))
    args = ap.parse_args()
    fires = gpd.read_file(PROCESSED / "fires.geojson").to_crs(CRS_METRIC)
    fires["fire_date"] = pd.to_datetime(fires.fire_date)
    sel = fires[(fires.area_ha_reported >= args.min_ha) & ~fires.flag_outside_albania & ~fires.flag_zero_area]
    sel = sel[sel.fire_date < pd.Timestamp.today() - pd.Timedelta(days=10)].sort_values("fire_date")
    if args.limit:
        sel = sel.iloc[: args.limit]
    print(f"replaying {len(sel)} fires >= {args.min_ha:.0f} ha")
    rows = [f for _, f in sel.iterrows()]
    results: dict[str, dict] = {}
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        futs = {pool.submit(_replay_safe, f): f.fire_id for f in rows}
        for i, fut in enumerate(as_completed(futs), 1):
            fid, r, err = fut.result()
            if err:  # report, never silently drop
                print(f"  {fid}: failed ({err})")
            elif r:
                results[fid] = r
            if i % 20 == 0:
                print(f"  {i}/{len(sel)}", flush=True)
    out = [results[f.fire_id] for f in rows if f.fire_id in results]  # date order, as before
    summary = summarise(out)
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "replays.json").write_text(json.dumps({**summary, "fires": out}))
    (OUT / "calibration.json").write_text(json.dumps({"ros_adj": summary["calibration"]["ros_adj"],
                                                      "source": "validation/replay.py", "acceleration": ACCEL_POINT,
                                                      **summary["calibration"]}, indent=2))
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
