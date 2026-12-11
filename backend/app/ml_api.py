"""Machine-learning (Phase 3) and validation (Phase 7) endpoints. They serve precomputed results."""
import json
from functools import lru_cache

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse

from pipeline.config import PROCESSED

router = APIRouter(prefix="/api")
ML = PROCESSED / "ml" / "results.json"
VALIDATION = PROCESSED / "validation"


@lru_cache
def _ml() -> dict:
    if not ML.exists():
        raise HTTPException(404, "Model not trained yet (python -m ml.train)")
    return json.loads(ML.read_text())


@router.get("/ml/summary")
def ml_summary() -> dict:
    r = _ml()
    return {k: r[k] for k in ("task", "features", "baseline_features", "metrics", "importance", "group_importance",
                              "caveats", "expected_log_odds")}


@router.get("/ml/dependence/{feature}")
def ml_dependence(feature: str) -> dict:
    dep = _ml()["dependence"]
    if feature not in dep:
        raise HTTPException(404, f"No dependence data for {feature}. Available: {sorted(dep)}")
    return dep[feature]


@router.get("/ml/fire/{fire_id}")
def ml_fire(fire_id: str) -> dict:
    for f in _ml()["per_fire"]:
        if f["fire_id"] == fire_id:
            return f
    raise HTTPException(404, "Fire was not part of the modelling set (flagged, zero area or outside the grid)")


@router.get("/severity/{fire_id}.png")
def severity_png(fire_id: str) -> FileResponse:
    path = PROCESSED / "severity" / f"{fire_id}.png"
    if not path.exists() or "/" in fire_id:
        raise HTTPException(404, "No severity image for this fire")
    return FileResponse(path, media_type="image/png")


@lru_cache
def _validation() -> dict:
    path = VALIDATION / "replays.json"
    if not path.exists():
        raise HTTPException(404, "Validation not run yet (python -m validation.replay)")
    return json.loads(path.read_text())


@router.get("/validation/summary")
def validation_summary() -> dict:
    v = _validation()
    return {k: v[k] for k in v if k != "fires"} | {"fires": [{k: f[k] for k in f if k != "grid"} for f in v["fires"]]}


@router.get("/validation/fire/{fire_id}")
def validation_fire(fire_id: str) -> dict:
    for f in _validation()["fires"]:
        if f["fire_id"] == fire_id:
            return f
    raise HTTPException(404, "Fire not in the validation set")


# ---------- Sentinel-2 before/after imagery (observed) ----------

@router.get("/imagery/{fire_id}")
def imagery(fire_id: str) -> dict:
    """Image series for a fire. Built on first request (about a minute) and cached."""
    from pipeline.imagery import build

    if "/" in fire_id or ".." in fire_id:
        raise HTTPException(400, "bad id")
    try:
        return build(fire_id)
    except KeyError:
        raise HTTPException(404, "Fire not found")
    except Exception as e:  # network or archive problems: report, never invent imagery
        raise HTTPException(502, f"Could not build imagery: {type(e).__name__}: {e}")


@router.get("/imagery/{fire_id}/{name}")
def imagery_file(fire_id: str, name: str) -> FileResponse:
    path = PROCESSED / "imagery" / fire_id / name
    if "/" in fire_id or ".." in fire_id or "/" in name or not name.endswith(".jpg") or not path.exists():
        raise HTTPException(404, "No such image")
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "max-age=86400"})
