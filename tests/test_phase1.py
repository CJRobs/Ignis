"""Phase 1 checks: no records lost in processing, filters behave, and map and charts agree.

Run: .venv/bin/pytest -q
Requires the pipeline to have been run (data/processed/ present).
"""
import json

import geopandas as gpd
import pytest
from fastapi.testclient import TestClient

from backend.app.main import app
from pipeline.config import PROCESSED, RAW

client = TestClient(app)


def fires(**params) -> list[dict]:
    r = client.get("/api/fires", params=params)
    assert r.status_code == 200
    return r.json()["features"]


def stats(**params) -> dict:
    r = client.get("/api/stats", params=params)
    assert r.status_code == 200
    return r.json()


def test_no_records_lost_in_processing():
    raw = json.loads((RAW / "effis" / "effis_burnt_areas_archive.geojson").read_text())
    processed = gpd.read_file(PROCESSED / "fires.geojson")
    assert len(processed) == len(raw["features"])
    assert processed.fire_id.is_unique


def test_missing_values_are_null_not_placeholder_text():
    text = (PROCESSED / "fires.geojson").read_text()
    assert '"<NA>"' not in text and '"nan"' not in text


@pytest.mark.parametrize("params", [
    {},
    {"year_min": 2024, "year_max": 2024},
    {"counties": ["Vlorë", "Shkodër"], "months": [7, 8]},
    {"area_min": 500},
    {"include_flagged": False},
])
def test_stats_match_the_fires_on_the_map(params):
    """The map draws /api/fires and the charts draw /api/stats: they must describe the same set."""
    f = fires(**params)
    s = stats(**params)
    assert s["fires"] == len(f)
    assert s["area_ha"] == pytest.approx(sum(x["properties"]["area_ha_reported"] for x in f))
    assert sum(b["fires"] for b in s["by_year"]) == len(f)
    assert sum(b["fires"] for b in s["by_size_class"]) == len(f)


def test_filters_are_respected():
    for x in fires(year_min=2021, year_max=2022, counties=["Vlorë"], area_min=100, months=[8]):
        p = x["properties"]
        assert 2021 <= p["year"] <= 2022 and p["county"] == "Vlorë"
        assert p["area_ha_reported"] >= 100 and p["month"] == 8


def test_flagged_records_can_be_excluded():
    assert len(fires(include_flagged=False)) < len(fires())
    for x in fires(include_flagged=False):
        assert not x["properties"]["flag_zero_area"] and not x["properties"]["flag_outside_albania"]


def test_empty_selection_and_unknown_ids():
    assert stats(year_min=2030)["fires"] == 0
    assert client.get("/api/fires/EFFIS-does-not-exist").status_code == 404
    assert client.get("/api/layers/not-a-layer").status_code == 404
