"""Intervention search (Phase 7): where to cut a firebreak, and when to light a backburn.

Both searches run the simulator many times on the SAME scenario (same weather, fuel and random
seed) and rank the options. The answers are only as good as the simulator: they show which
options work best inside the model, not what would work on a real fire.
"""
import math

import numpy as np

from sim import scenario as sc


def _axis(res, inp):
    """Main direction of spread: from the ignition to the centre of the last quarter of burned cells."""
    arr = res["arrival"]
    burned = np.isfinite(arr)
    r0, c0 = inp["ignitions"][0][:2]
    late = burned & (arr >= np.percentile(arr[burned], 75))
    rows, cols = np.nonzero(late)
    dy, dx = -(rows.mean() - r0), cols.mean() - c0
    norm = math.hypot(dx, dy) or 1.0
    ux, uy = dx / norm, dy / norm
    rows, cols = np.nonzero(burned)
    along = (cols - c0) * ux + -(rows - r0) * uy
    return (r0, c0), (ux, uy), float(along.max())


def suggest_firebreaks(scn: dict, length_km: float = 2.0, width_m: float = 20.0, build_rate_km_h: float = 0.5,
                       objective: str = "burned_ha", n_dist: int = 7) -> dict:
    """Try straight firebreaks across the main spread direction at several distances and offsets.

    The search always runs on the 100 m square grid (its geometry is grid-based); the chosen break
    can then be applied to a hexagon run.
    """
    scn = {**scn, "grid": "square"}
    base_res, inp, base_sum = sc.run(scn)
    if not np.isfinite(base_res["arrival"]).any() or base_sum["totals"]["burned_ha"] < 5:
        return {"baseline": base_sum["totals"], "candidates": [], "note": "The fire does not spread far enough to plan a firebreak."}
    (r0, c0), (ux, uy), reach = _axis(base_res, inp)
    cell = inp["win"].transform.a
    half = length_km * 1000 / cell / 2
    build_min = length_km / build_rate_km_h * 60
    win = inp["win"]
    cands = []
    for frac in np.linspace(0.15, 0.85, n_dist):
        d = frac * reach
        for off in (-0.5, 0.0, 0.5):
            pr = r0 - (d * uy) + off * half * ux * -1
            pc = c0 + (d * ux) - off * half * uy
            # perpendicular: (-uy, ux) in (east, north)
            ends = [(pc - half * uy, pr - half * ux), (pc + half * uy, pr + half * ux)]
            line = [list(sc.TO_WGS84.transform(*(win.transform * (c + 0.5, r + 0.5)))) for c, r in ends]
            cells = sc._rasterize([sc.LineString(sc._to_metric(line))], win) > 0
            t = base_res["arrival"][cells]
            t = t[np.isfinite(t)]
            deadline = float(t.min()) if t.size else None
            cands.append({"line": line, "distance_km": round(d * cell / 1000, 2), "offset": off,
                          "fire_arrives_min": None if deadline is None else round(deadline, 1),
                          "feasible": deadline is None or deadline > build_min})
    base_obj = base_sum["totals"]["burned_ha" if objective == "burned_ha" else "population_in_burned_cells"]
    for c in cands:
        if not c["feasible"]:
            continue
        trial = {**scn, "interventions": [*scn.get("interventions", []),
                                          {"type": "firebreak", "line": c["line"], "width_m": width_m}]}
        _, _, s = sc.run(trial)
        c["burned_ha"] = s["totals"]["burned_ha"]
        c["population"] = s["totals"]["population_in_burned_cells"]
        val = c["burned_ha"] if objective == "burned_ha" else c["population"]
        c["reduction_pct"] = round(100 * (base_obj - val) / base_obj, 1) if base_obj else 0.0
    ranked = sorted((c for c in cands if c["feasible"]), key=lambda c: -c["reduction_pct"])
    return {
        "baseline": base_sum["totals"],
        "objective": objective,
        "assumptions": {"length_km": length_km, "width_m": width_m, "build_rate_km_h": build_rate_km_h,
                        "build_time_min": round(build_min), "note": "Crews start at ignition time; a break is feasible only if finished before the fire arrives."},
        "candidates": ranked + [c for c in cands if not c["feasible"]],
    }


def backburn_timing(scn: dict, index: int, times: list[float] | None = None) -> dict:
    """Burned area for a range of ignition times of one backburn line."""
    times = times or list(range(0, int(scn.get("hours", 12)) * 60 + 1, 30))
    out = []
    for t in times:
        ivs = [dict(iv) for iv in scn["interventions"]]
        ivs[index]["start_min"] = t
        _, _, s = sc.run({**scn, "interventions": ivs})
        out.append({"start_min": t, "burned_ha": s["totals"]["burned_ha"], "backburn_ha": s["totals"]["backburn_ha"],
                    "population": s["totals"]["population_in_burned_cells"]})
    base = sc.run({**scn, "interventions": [iv for i, iv in enumerate(scn["interventions"]) if i != index]})[2]
    best = min(out, key=lambda o: o["burned_ha"])
    return {"without_backburn": base["totals"], "timings": out, "best": best}
