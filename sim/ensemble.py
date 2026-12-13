"""Burn-probability ensembles: one scenario run many times under its own uncertainty.

A single run answers "where would this fire go if every input were exactly right". The inputs are
not: ERA5 wind is a 30 km average that misses terrain channelling, fuel comes from a land-cover map,
the ignition point is often a guess and the calibrated spread factor has a known error. Running the
scenario N times with those inputs drawn from their uncertainty, and counting how often each cell
burns, gives a burn probability (Finney et al. 2011, the FSim approach; Benali et al. 2016 showed that
for large Iberian fires an ensemble covers the observed perimeter far more often than one run).

What is varied, member by member (each held for the whole run, drawn by Latin hypercube so every
ensemble's inputs are balanced around their central values):
  wind speed      x exp(N(0, 0.25))   ERA5 10 m wind against stations in complex terrain is typically
                                     20-30% out (Molina et al. 2021; Fernández-Alvarez et al. 2023).
  wind direction  + N(0, 20°)         Valley channelling turns the wind; ERA5 cannot resolve it.
  humidity        x exp(N(0, 0.15))   Drives dead fuel moisture; ERA5 2 m humidity error in summer.
  spread factor   x 10^N(0, s)        s from this platform's own replay validation: the spread of the
                                     simulated/observed area ratio, converted to a rate factor (0.31).
  ignition point  within 250 m        Mapped fires rarely have a known origin.
  spotting seed   member number       Spot fires are stochastic.

References
  McKay, M.D., Beckman, R.J., Conover, W.J. (1979). A comparison of three methods for selecting values
    of input variables in the analysis of output from a computer code. Technometrics 21, 239-245.
  Finney, M.A., McHugh, C.W., Grenfell, I.C., Riley, K.L., Short, K.C. (2011). A simulation of
    probabilistic wildfire risk components for the continental United States. Stochastic
    Environmental Research and Risk Assessment 25, 973-1000.
  Benali, A., Ervilha, A.R., Sá, A.C.L., Fernandes, P.M., Pinto, R.M.S., Trigo, R.M., Pereira, J.M.C.
    (2016). Deciphering the impact of uncertainty on the accuracy of large wildfire spread
    simulations. Science of the Total Environment 569-570, 73-85.
"""
from __future__ import annotations

import json
import math
from functools import lru_cache

import numpy as np
from scipy import stats as st

from pipeline.config import PROCESSED
from sim import scenario as sc

WIND_SIGMA = 0.25
DIR_SD_DEG = 20.0
RH_SIGMA = 0.15
IGNITION_RADIUS_M = 250.0
ROS_SIGMA_FALLBACK = 0.15
# Multiplier on the replay-derived spread-factor spread. Chosen on the 2016-2022 replays as the value
# that puts closest to 80% of mapped areas inside the ensemble's 10th-90th percentile range
# (validation/ensemble.py --fit: 0.75 gave 70%, 1.0 82%, 1.25 90%), then checked on 2023 onwards (85%).
# 1.0 means the factor carries exactly the error spread the replays measured.
ROS_SIGMA_SCALE = 1.0
FACTORS = ["wind speed", "wind direction", "humidity", "spread factor", "ignition point"]


def ros_sigma(scale: float | None = None) -> float:
    return (ROS_SIGMA_SCALE if scale is None else scale) * _replay_spread()


@lru_cache
def _replay_spread() -> float:
    """Log10 spread of the rate factor implied by the replay validation.

    Burned area grows roughly as factor^k; k is read off the calibration curve. The robust spread
    of log10(simulated/observed area) at the calibrated factor, divided by k, is the factor spread
    that alone would reproduce the observed area errors. ROS_SIGMA_SCALE scales it; the fit found
    no reason to shrink it for the spread the wind and humidity terms add.
    """
    path = PROCESSED / "validation" / "replays.json"
    cal = PROCESSED / "validation" / "calibration.json"
    if not (path.exists() and cal.exists()):
        return ROS_SIGMA_FALLBACK / ROS_SIGMA_SCALE
    c = json.loads(cal.read_text())
    curve = sorted((p["ros_adj"], p["median_area_ratio"]) for p in c.get("curve", []) if p.get("median_area_ratio"))
    if len(curve) < 3:
        return ROS_SIGMA_FALLBACK / ROS_SIGMA_SCALE
    x, y = np.log10([p[0] for p in curve]), np.log10([p[1] for p in curve])
    k = float(np.polyfit(x, y, 1)[0])
    key = f"default:{c['ros_adj']}"
    r = [f["runs"][key]["area_ratio"] for f in json.loads(path.read_text())["fires"] if key in f.get("runs", {})]
    r = np.log10([v for v in r if v and v > 0])
    if r.size < 20 or k <= 0:
        return ROS_SIGMA_FALLBACK / ROS_SIGMA_SCALE
    mad = 1.4826 * float(np.median(np.abs(r - np.median(r))))
    return mad / k


def latin_hypercube(n: int, dims: int, rng: np.random.Generator) -> np.ndarray:
    """n x dims standard-normal draws, one per stratum of each input, strata shuffled independently
    (McKay, Beckman & Conover 1979). Every ensemble then has balanced inputs: its median wind, spread
    factor and so on sit at the centre of their distributions. With plain random draws a 30-member
    ensemble can easily have a median spread factor 30% off, which moves every result with it."""
    u = (np.argsort(rng.uniform(size=(dims, n)), axis=1) + 0.5) / n
    return st.norm.ppf(u).T


def _perturb(scn: dict, rng: np.random.Generator, k: int, sigma_ros: float, z: np.ndarray) -> tuple[dict, dict]:
    """Member k from its row of standard-normal draws z (wind, direction, humidity, spread factor)."""
    f_wind = float(np.exp(z[0] * WIND_SIGMA))
    d_dir = float(z[1] * DIR_SD_DEG)
    f_rh = float(np.exp(z[2] * RH_SIGMA))
    f_ros = float(10 ** (z[3] * sigma_ros))
    w = dict(scn.get("weather", {}))
    if w.get("mode") == "hourly" and w.get("hourly"):
        h = dict(w["hourly"])
        h["wind_kmh"] = (np.asarray(h["wind_kmh"], float) * f_wind).tolist()
        h["wind_from_deg"] = ((np.asarray(h["wind_from_deg"], float) + d_dir) % 360).tolist()
        h["rh_pct"] = np.clip(np.asarray(h["rh_pct"], float) * f_rh, 3, 100).tolist()
        w["hourly"] = h
    else:
        w["wind_kmh"] = float(w.get("wind_kmh", sc.MANUAL_DEFAULTS.get("wind_kmh", 25))) * f_wind
        w["wind_from_deg"] = (float(w.get("wind_from_deg", sc.MANUAL_DEFAULTS.get("wind_from_deg", 315))) + d_dir) % 360
        w["rh_pct"] = min(100.0, max(3.0, float(w.get("rh_pct", sc.MANUAL_DEFAULTS.get("rh_pct", 25))) * f_rh))
    ign, moved = [], 0.0
    for p in scn["ignitions"]:
        r = IGNITION_RADIUS_M * math.sqrt(z[4])
        a = rng.uniform(0, 2 * math.pi)
        x, y = sc.TO_METRIC.transform(p["lon"], p["lat"])
        lon, lat = sc.TO_WGS84.transform(x + r * math.cos(a), y + r * math.sin(a))
        ign.append({"lon": lon, "lat": lat})
        moved = max(moved, r)
    member = {**scn, "weather": w, "ignitions": ign, "ros_adj": float(scn.get("ros_adj", 1.0)) * f_ros,
              "seed": int(scn.get("seed", 1)) + 1000 * (k + 1)}
    return member, {"wind speed": f_wind, "wind direction": d_dir, "humidity": f_rh, "spread factor": f_ros,
                    "ignition point": moved}


def run(scn: dict, n: int = 30, seed: int = 0, sigma_scale: float | None = None) -> dict:
    """Run n perturbed members. Returns counts, the median arrival and per-member summaries."""
    rng = np.random.default_rng(seed)
    sigma = ros_sigma(sigma_scale)
    # Pin the domain to the original ignitions so every member uses the same cells.
    centre = scn.get("centre_lonlat")
    if not centre:
        xs = [sc.TO_METRIC.transform(p["lon"], p["lat"]) for p in scn["ignitions"]]
        centre = list(sc.TO_WGS84.transform(float(np.mean([p[0] for p in xs])), float(np.mean([p[1] for p in xs]))))
    base = {**scn, "centre_lonlat": list(centre)}
    count = None
    arrivals = []
    members = []
    series = []
    reached: dict[str, list[float]] = {}
    places: dict[str, str] = {}
    inp = None
    z = latin_hypercube(n, 5, rng)
    z[:, 4] = st.norm.cdf(z[:, 4])  # the ignition radius uses a stratified uniform draw
    for k in range(n):
        member, params = _perturb(base, rng, k, sigma, z[k])
        res, inp, summary = sc.run(member)
        a = np.ravel(res["arrival"]).astype(np.float32)
        burned = np.isfinite(a)
        count = burned.astype(np.int32) if count is None else count + burned
        arrivals.append(np.where(burned, a, np.inf).astype(np.float32))
        tot = summary["totals"]
        members.append({**{f: round(v, 3) for f, v in params.items()}, "burned_ha": tot["burned_ha"],
                        "edge": tot["reached_domain_edge"], "spots": tot["spot_fires"]})
        series.append(summary["series"]["burned_ha"])
        for s in summary["settlements_reached"]:
            reached.setdefault(s["name"], []).append(s["t_min"])
            places[s["name"]] = s["place"]
    stack = np.stack(arrivals)
    half = math.ceil(n / 2) - 1
    t50 = np.partition(stack, half, axis=0)[half]  # time by which half the members had burned the cell
    area = np.array([m["burned_ha"] for m in members])
    ser = np.array(series)
    sens = []
    for f in FACTORS:
        v = np.array([m[f] for m in members])
        if f == "wind direction":
            v = np.abs(v)
        rho = st.spearmanr(v, area).statistic if np.ptp(v) > 0 and np.ptp(area) > 0 else np.nan
        sens.append({"factor": f, "rho": None if not np.isfinite(rho) else round(float(rho), 3)})
    return {
        "n": n,
        "count": count, "t50": t50, "inp": inp,
        "members": members,
        "area_ha": {q: round(float(np.percentile(area, p)), 1) for q, p in (("p10", 10), ("p50", 50), ("p90", 90))}
        | {"mean": round(float(area.mean()), 1), "min": round(float(area.min()), 1), "max": round(float(area.max()), 1)},
        "series": {"t_min": [], "p10": np.percentile(ser, 10, axis=0).round(1).tolist(),
                   "p50": np.percentile(ser, 50, axis=0).round(1).tolist(), "p90": np.percentile(ser, 90, axis=0).round(1).tolist()},
        "settlements": sorted(({"name": k, "place": places[k], "p": round(len(v) / n, 3), "t50_min": round(float(np.median(v)), 1)}
                               for k, v in reached.items()), key=lambda s: (-s["p"], s["t50_min"])),
        "sensitivity": sens,
        "perturbations": {"wind_speed_sigma_log": WIND_SIGMA, "wind_dir_sd_deg": DIR_SD_DEG, "rh_sigma_log": RH_SIGMA,
                          "spread_factor_sigma_log10": round(sigma, 3), "ignition_radius_m": IGNITION_RADIUS_M},
    }
