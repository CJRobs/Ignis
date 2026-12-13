"""Trends over time and burn-probability ensembles."""
import numpy as np
import pytest

from pipeline.config import GRID_DIR, PROCESSED

needs_grid = pytest.mark.skipif(not (GRID_DIR / "grid.json").exists(), reason="national grid not built")
needs_firms = pytest.mark.skipif(not (PROCESSED / "firms.csv").exists(), reason="FIRMS detections not built")


def test_trend_recovers_a_known_slope_and_rejects_noise():
    from backend.app.trends_api import _trend

    years = np.arange(2001, 2026)
    rng = np.random.default_rng(0)
    up = 100 + 5 * (years - 2001) + rng.normal(0, 3, years.size)
    t = _trend(years, up)
    assert abs(t["per_decade"] - 50) < 8 and t["p"] < 0.001 and t["lo"] < 50 < t["hi"]
    flat = _trend(years, rng.normal(100, 10, years.size))
    assert flat["p"] > 0.05 or abs(flat["per_decade"]) < 10
    assert _trend(years[:4], up[:4]) is None  # too short to say anything


@needs_firms
def test_trends_are_consistent_with_their_sources():
    from backend.app.trends_api import trends

    d = trends(None)
    a = d["annual"]
    assert len(a["years"]) == len(a["modis"]) == len(a["modis_events"])
    assert sum(a["modis"]) == d["counts"]["modis"]  # every Albanian MODIS detection is counted once
    assert all(e <= m for e, m in zip(a["modis_events"], a["modis"]))  # fire days never exceed detections
    assert np.sum(d["calendar"]["modis"]) == d["counts"]["modis"]
    for s in d["season"]:
        assert s["start"] <= s["peak"] <= s["end"]
    one = trends("Vlorë")
    assert one["counts"]["modis"] < d["counts"]["modis"]


@needs_grid
def test_ensemble_counts_and_quantiles_are_coherent():
    from sim import ensemble

    scn = {"ignitions": [{"lon": 19.75, "lat": 40.35}], "hours": 6, "grid": "square", "ros_adj": 0.5, "seed": 3,
           "weather": {"mode": "manual", "temp_c": 33, "rh_pct": 25, "wind_kmh": 25, "wind_from_deg": 315}}
    e = ensemble.run(scn, n=12, seed=0)
    assert e["count"].max() <= 12 and e["count"].min() >= 0
    a = e["area_ha"]
    assert a["min"] <= a["p10"] <= a["p50"] <= a["p90"] <= a["max"]
    s = e["series"]
    assert all(lo <= mid <= hi for lo, mid, hi in zip(s["p10"], s["p50"], s["p90"]))
    # Every member uses the same cells, so the cells burned by any member cover each member's fire.
    cell_ha = e["inp"]["win"].transform.a ** 2 / 1e4
    assert (e["count"] > 0).sum() * cell_ha >= a["max"] - 1e-6
    assert {m["burned_ha"] for m in e["members"]}.__len__() > 1  # the perturbations actually vary the outcome
    again = ensemble.run(scn, n=12, seed=0)
    assert np.array_equal(again["count"], e["count"])  # reproducible for a given seed


def test_ensemble_spread_factor_comes_from_validation():
    from sim import ensemble

    s = ensemble.ros_sigma()
    assert 0.05 < s < 0.8
    assert ensemble.ros_sigma(2 * ensemble.ROS_SIGMA_SCALE) == pytest.approx(2 * s)


@needs_grid
def test_ensemble_endpoint_returns_probabilities_on_both_grids():
    from fastapi.testclient import TestClient

    from backend.app.main import app

    c = TestClient(app)
    body = {"ignitions": [{"lon": 19.9, "lat": 40.5}], "hours": 3}
    h = c.post("/api/sim/ensemble?n=10", json=body).json()
    assert len(h["hex"]["cells"]) == len(h["hex"]["p"]) > 0 and all(0 < p <= 1 for p in h["hex"]["p"])
    s = c.post("/api/sim/ensemble?n=10", json={**body, "grid": "square"}).json()
    assert s["grid"]["width"] > 100 and len(s["series"]["t_min"]) == len(s["series"]["p50"])
    assert c.post("/api/sim/ensemble?n=5", json=body).status_code == 400
