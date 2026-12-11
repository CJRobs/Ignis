"""Fire-likelihood endpoints: chance of a mapped wildfire per H3 hexagon and month (estimated).

They serve the precomputed outputs of ml/occurrence.py.
"""
import json
from functools import lru_cache

import numpy as np
from fastapi import APIRouter, HTTPException, Query

from pipeline.config import PROCESSED

router = APIRouter(prefix="/api/occurrence")
DIR = PROCESSED / "occurrence"


@lru_cache
def _results() -> dict:
    path = DIR / "results.json"
    if not path.exists():
        raise HTTPException(404, "Fire-likelihood model not trained yet (python -m ml.occurrence)")
    return json.loads(path.read_text())


@lru_cache
def _pred() -> dict:
    with np.load(DIR / "predictions.npz") as z:
        d = {k: z[k] for k in z.files}
    d["cell_index"] = {c: i for i, c in enumerate(d["cells"].tolist())}
    d["month_index"] = {m: i for i, m in enumerate(d["months"].tolist())}
    return d


@lru_cache
def _explain() -> dict:
    with np.load(DIR / "explain.npz") as z:
        return {k: z[k] for k in z.files}


def _r(a: np.ndarray, nd: int = 5) -> list:
    return [None if not np.isfinite(v) else round(float(v), nd) for v in a]


@router.get("/summary")
def summary() -> dict:
    r = _results()
    p = _pred()
    return {k: v for k, v in r.items() if k != "dependence"} | {
        "months": p["months"].tolist(), "dependence_features": list(r["dependence"])}


@router.get("/map")
def occurrence_map(month: int = Query(..., ge=1, le=12), year: str = "typical") -> dict:
    """Probability per hexagon for a calendar month: 'typical' (2017-2025 average) or a given year."""
    d = _pred()
    if year == "typical":
        return {"cells": d["cells"].tolist(), "p": _r(d["typical"][:, month - 1]), "observed": None, "year": "typical", "month": month}
    key = f"{year}-{month:02d}"
    if key not in d["month_index"]:
        raise HTTPException(404, f"No data for {key}. Months run {d['months'][0]} to {d['months'][-1]}.")
    k = d["month_index"][key]
    fired = np.flatnonzero(d["observed"][:, k] > 0)
    return {"cells": d["cells"].tolist(), "p": _r(d["p"][:, k]), "p_spatial_oof": _r(d["p_spatial_oof"][:, k]),
            "observed": d["cells"][fired].tolist(), "year": year, "month": month}


@router.get("/cell/{h3}")
def cell(h3: str, month: int = Query(8, ge=1, le=12)) -> dict:
    d, e = _pred(), _explain()
    i = d["cell_index"].get(h3)
    if i is None:
        raise HTTPException(404, "Hexagon is outside the modelled area")
    labels = {f["feature"]: (f["label"], g) for g, fs in _results()["features"].items() for f in fs}
    shap, vals = e["shap"][i, month - 1], e["values"][i, month - 1]
    order = np.argsort(-np.abs(shap))
    return {
        "h3": h3, "month": month,
        "typical": _r(d["typical"][i]),
        "series": {"months": d["months"].tolist(), "p": _r(d["p"][i]), "observed": d["observed"][i].astype(int).tolist()},
        "expected_log_odds": float(e["expected_value"]),
        "contributions": [{"feature": str(e["features"][j]), "label": labels[str(e["features"][j])][0],
                           "group": labels[str(e["features"][j])][1],
                           "value": None if not np.isfinite(vals[j]) else round(float(vals[j]), 3),
                           "shap": round(float(shap[j]), 4)} for j in order[:12]],
    }


@router.get("/dependence/{feature}")
def dependence(feature: str) -> dict:
    dep = _results()["dependence"]
    if feature not in dep:
        raise HTTPException(404, f"No dependence data for {feature}. Available: {sorted(dep)}")
    return dep[feature]
