"""Is the ensemble honest? Replay past fires as burn-probability ensembles and score them.

Usage:
    python -m validation.ensemble [--n 30] [--workers 8] [--limit N]

Uses the scenarios saved by validation/replay.py (hourly ERA5, estimated upwind ignition, EFFIS
duration), the calibrated spread factor and the same square grid. For each fire:

  coverage   Is the mapped area inside the ensemble's 10th-90th percentile range? A well-spread
             ensemble covers about 80% of fires; much less means it is overconfident.
  rank       Where the mapped area falls among the members (0 = below all, 1 = above all).
             A flat histogram means the spread is right; a U shape means too narrow.
  Brier      Mean squared error of the burn probability against the mapped perimeter, over the
             cells that any member or the perimeter touched. Compared with the single central run
             (probability 0 or 1), the same as the Simulator's default.
  IoU        Overlap of the cells burned in at least half the members with the perimeter, against
             the overlap of the single run.
  Reliability  Across all fires, how often cells given probability p actually burned.

The spread-factor uncertainty is derived from the same replays (in-sample), so results are also
reported for the held-out years (2023 on) on their own.

Output: data/processed/validation/ensemble.json
"""
import argparse
import json
import zlib
from concurrent.futures import ProcessPoolExecutor, as_completed

import geopandas as gpd
import numpy as np
from rasterio import features

from pipeline.config import CRS_METRIC, PROCESSED
from sim import ensemble
from sim import scenario as sc
from validation.replay import TRAIN_MAX_YEAR, iou

OUT = PROCESSED / "validation"
BINS = np.linspace(0, 1, 11)


def score(fire: dict, poly_wkb: bytes, n: int, ros_adj: float, scale: float | None = None) -> dict | None:
    from shapely import wkb

    poly = wkb.loads(poly_wkb)
    scn = {**fire["scenario"], "ros_adj": ros_adj, "acceleration": True, "grid": "square"}
    det, inp, _ = sc.run(scn)
    win = inp["win"]
    obs = features.rasterize([poly], out_shape=(win.height, win.width), transform=win.transform, dtype="uint8") > 0
    if obs.sum() < 5:
        return None
    # A seed per fire: one shared seed would give every fire the same draws, so any quirk of that one
    # sample (say a low median spread factor) would bias every fire the same way.
    e = ensemble.run(scn, n=n, seed=zlib.crc32(fire["fire_id"].encode()), sigma_scale=scale)
    p = e["count"].reshape(obs.shape) / n
    d = np.isfinite(det["arrival"])
    area = np.array([m["burned_ha"] for m in e["members"]])
    cell_ha = win.transform.a ** 2 / 1e4
    obs_ha = float(obs.sum() * cell_ha)
    region = (p > 0) | obs | d
    o = obs[region].astype(float)
    hist = np.histogram(p[region], bins=BINS)[0]
    hits = np.histogram(p[region], bins=BINS, weights=o)[0]
    return {
        "fire_id": fire["fire_id"], "year": fire["year"], "obs_ha": round(obs_ha, 1),
        "p10": e["area_ha"]["p10"], "p50": e["area_ha"]["p50"], "p90": e["area_ha"]["p90"],
        "det_ha": round(float(d.sum() * cell_ha), 1),
        "covered": bool(e["area_ha"]["p10"] <= obs_ha <= e["area_ha"]["p90"]),
        "rank": round(float((area < obs_ha).mean() + 0.5 * (area == obs_ha).mean()), 3),
        "brier_ens": round(float(np.mean((p[region] - o) ** 2)), 4),
        "brier_det": round(float(np.mean((d[region].astype(float) - o) ** 2)), 4),
        "iou_p50": round(iou(p >= 0.5, obs), 3), "iou_det": round(iou(d, obs), 3),
        "obs_in_any": round(float((p[obs] > 0).mean()), 3),
        "rel_n": hist.tolist(), "rel_hits": hits.tolist(),
        "sensitivity": e["sensitivity"],
    }


def summary(rows: list[dict]) -> dict:
    if not rows:
        return {"n": 0}
    rel_n = np.sum([r["rel_n"] for r in rows], axis=0)
    rel_h = np.sum([r["rel_hits"] for r in rows], axis=0)
    ranks = np.array([r["rank"] for r in rows])
    return {
        "n": len(rows),
        "coverage_p10_p90": round(float(np.mean([r["covered"] for r in rows])), 3),
        "below_p10": round(float(np.mean([r["obs_ha"] < r["p10"] for r in rows])), 3),
        "above_p90": round(float(np.mean([r["obs_ha"] > r["p90"] for r in rows])), 3),
        "rank_hist": np.histogram(ranks, bins=np.linspace(0, 1, 6))[0].tolist(),
        "brier_ens_median": round(float(np.median([r["brier_ens"] for r in rows])), 4),
        "brier_det_median": round(float(np.median([r["brier_det"] for r in rows])), 4),
        "brier_better_share": round(float(np.mean([r["brier_ens"] < r["brier_det"] for r in rows])), 3),
        "iou_p50_median": round(float(np.median([r["iou_p50"] for r in rows])), 3),
        "iou_det_median": round(float(np.median([r["iou_det"] for r in rows])), 3),
        "obs_in_any_median": round(float(np.median([r["obs_in_any"] for r in rows])), 3),
        "reliability": [{"p_lo": round(float(BINS[i]), 1), "p_hi": round(float(BINS[i + 1]), 1), "cells": int(rel_n[i]),
                         "burned_share": round(float(rel_h[i] / rel_n[i]), 3) if rel_n[i] else None} for i in range(len(rel_n))],
        "sensitivity_median": {f: round(float(np.nanmedian([next(s["rho"] for s in r["sensitivity"] if s["factor"] == f) or np.nan
                                                             for r in rows])), 3) for f in ensemble.FACTORS},
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=30)
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--scale", type=float, default=None, help="share of the replay spread given to the spread factor")
    ap.add_argument("--fit", action="store_true", help="try several scales and report coverage on train and test years")
    args = ap.parse_args()
    replays = json.loads((OUT / "replays.json").read_text())["fires"]
    ros_adj = json.loads((OUT / "calibration.json").read_text())["ros_adj"]
    fires = gpd.read_file(PROCESSED / "fires.geojson").to_crs(CRS_METRIC).set_index("fire_id")
    todo = [f for f in replays if f.get("scenario") and f["fire_id"] in fires.index][: args.limit]
    if args.fit:
        for scale in (0.5, 0.75, 1.0, 1.25, 1.5):
            rows = run_all(todo, fires, args.n, ros_adj, scale, args.workers)
            tr = summary([r for r in rows if r["year"] <= TRAIN_MAX_YEAR])
            te = summary([r for r in rows if r["year"] > TRAIN_MAX_YEAR])
            print(f"scale {scale}: sigma {ensemble.ros_sigma(scale):.3f}  train coverage {tr['coverage_p10_p90']} "
                  f"(below {tr['below_p10']}, above {tr['above_p90']}), brier {tr['brier_ens_median']}  |  "
                  f"test coverage {te['coverage_p10_p90']}, brier {te['brier_ens_median']}", flush=True)
        return
    scale = args.scale
    print(f"ensembles of {args.n} for {len(todo)} fires, spread factor sigma {ensemble.ros_sigma(scale):.3f} (log10)", flush=True)
    rows = run_all(todo, fires, args.n, ros_adj, scale, args.workers, verbose=True)
    out = {
        "n_members": args.n, "ros_adj": ros_adj, "perturbations": {
            "wind_speed_sigma_log": ensemble.WIND_SIGMA, "wind_dir_sd_deg": ensemble.DIR_SD_DEG, "rh_sigma_log": ensemble.RH_SIGMA,
            "spread_factor_sigma_log10": round(ensemble.ros_sigma(scale), 3), "ignition_radius_m": ensemble.IGNITION_RADIUS_M},
        "all": summary(rows),
        "test": summary([r for r in rows if r["year"] > TRAIN_MAX_YEAR]),
        "train": summary([r for r in rows if r["year"] <= TRAIN_MAX_YEAR]),
        "fires": sorted(rows, key=lambda r: r["fire_id"]),
    }
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "ensemble.json").write_text(json.dumps(out))
    print(json.dumps({k: {x: v for x, v in out[k].items() if x != "reliability"} for k in ("all", "test")}, indent=1))


def run_all(todo, fires, n, ros_adj, scale, workers, verbose=False) -> list[dict]:
    rows = []
    with ProcessPoolExecutor(workers) as ex:
        futs = {ex.submit(score, f, fires.loc[f["fire_id"]].geometry.wkb, n, ros_adj, scale): f["fire_id"] for f in todo}
        for i, fut in enumerate(as_completed(futs), 1):
            try:
                r = fut.result()
                if r:
                    rows.append(r)
            except Exception as e:  # report, never silently drop
                print(f"  {futs[fut]}: failed ({type(e).__name__}: {e})", flush=True)
            if verbose and i % 20 == 0:
                print(f"  {i}/{len(todo)}", flush=True)
    return rows


if __name__ == "__main__":
    main()
