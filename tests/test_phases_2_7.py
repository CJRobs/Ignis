"""Checks for Phases 2-7: physics against published values, engine geometry, interventions,
leakage rules and the API. Tests needing built data are skipped if it is missing."""
import json
import math

import numpy as np
import pytest

from pipeline.config import GRID_DIR, PROCESSED
from pipeline.fwi import fwi_series
from sim.engine import ACCEL_POINT, KIND_BACKBURN, accel_arrival, accel_frac, spread
from sim.fuels import fuel_table
from sim.rothermel import byram_kw_m, flame_length_m, head_fire, rothermel
from sim.scenario import RESIDUAL_PRESCRIBED, regrowth

FT = fuel_table()
needs_grid = pytest.mark.skipif(not (GRID_DIR / "grid.json").exists(), reason="national grid not built")


def head_ros_ch_h(fm, mph=5.0, m1=0.06, mlive=1.0):
    r0, ir, s, b, ra = rothermel(FT[fm], 1.0, 1.0, m1, m1 + 0.01, m1 + 0.02, mlive)
    r, _, _ = head_fire(r0, ir, s, b, ra, mph * 88, 0.0, 0.0, 0.0)
    return r / 1.1, ir, s, r


@pytest.mark.parametrize("fm,expected,tol", [(1, 80, 0.20), (4, 76, 0.15), (9, 8.5, 0.15), (10, 8.5, 0.15)])
def test_rothermel_matches_behaveplus(fm, expected, tol):
    """Head-fire spread (chains/hour) at 5 mph midflame wind, 6% dead moisture, no slope."""
    ros, *_ = head_ros_ch_h(fm)
    assert abs(ros - expected) / expected < tol


def test_rothermel_physics_directions():
    wet, *_ = head_ros_ch_h(1, m1=0.11)
    dry, *_ = head_ros_ch_h(1, m1=0.04)
    assert dry > wet > 0
    calm, *_ = head_ros_ch_h(1, mph=0.0)
    assert head_ros_ch_h(1, mph=10)[0] > head_ros_ch_h(1, mph=5)[0] > calm
    extinct = rothermel(FT[1], 1, 1, 0.13, 0.14, 0.15, 1.0)[0]  # above moisture of extinction (12%)
    assert extinct == 0


def test_flame_length_chaparral():
    _, ir, s, r = head_ros_ch_h(4)
    fl = flame_length_m(byram_kw_m(ir, s, r))
    assert 5.0 < fl < 7.5  # BehavePlus ~19 ft


def test_fwi_reference_day():
    """Van Wagner and Pickett (1985) worked example, first day."""
    out = fwi_series([17.0], [42.0], [25.0], [0.0], [4])
    assert out["ffmc"][0] == pytest.approx(87.7, abs=0.2)
    assert out["dmc"][0] == pytest.approx(8.5, abs=0.2)
    assert out["dc"][0] == pytest.approx(19.0, abs=0.2)
    assert out["isi"][0] == pytest.approx(10.9, abs=0.2)
    assert out["fwi"][0] == pytest.approx(10.1, abs=0.2)


def _flat(H=201, fm=1):
    return np.full((H, H), fm, np.int8), np.zeros((H, H)), np.zeros((H, H))


def _weather(wind=20, frm=270, m1=0.05, hours=24):
    return dict(wind_kmh=[wind] * hours, wind_from_deg=[frm] * hours, m1=[m1] * hours, m10=[m1 + .01] * hours,
                m100=[m1 + .02] * hours, mlive=0.9)


def test_engine_head_extent_matches_rothermel():
    fuel, z, _ = _flat(401)
    res = spread(fuel, z, z, FT, [(200, 200, 0, 1)], _weather(), t_max=60, spotting=False)
    east = np.where(np.isfinite(res["arrival"][200, 200:]))[0].max() * 100
    expected = res["ros"][200, 200] * 60
    assert abs(east - expected) <= 100  # within one cell


def test_engine_symmetry_and_slope():
    fuel, z, _ = _flat()
    res = spread(fuel, z, z, FT, [(100, 100, 0, 1)], _weather(wind=0), t_max=60, spotting=False)
    a = res["arrival"]
    assert a[100, 110] == pytest.approx(a[100, 90]) == pytest.approx(a[90, 100]) == pytest.approx(a[110, 100])
    slope = np.full(fuel.shape, 0.4)  # upslope towards north (azimuth 0)
    res = spread(fuel, slope, z, FT, [(100, 100, 0, 1)], _weather(wind=0), t_max=600, spotting=False)
    up, down = res["arrival"][95, 100], res["arrival"][105, 100]
    assert np.isfinite(up) and up < down


def test_firebreak_blocks_wide_and_is_breached_narrow():
    fuel, z, _ = _flat()
    barrier = np.zeros(fuel.shape)
    barrier[:, 120] = 30.0  # 30 m cleared strip north-south, east of the ignition
    res = spread(fuel, z, z, FT, [(100, 100, 0, 1)], _weather(), barrier_w=barrier, t_max=600, spotting=False)
    assert not np.isfinite(res["arrival"][:, 121:]).any()  # Wilson (1988): ~0 chance for 30 m in grass
    barrier[:, 120] = 0.5  # a scraped path: crossed most of the time
    res = spread(fuel, z, z, FT, [(100, 100, 0, 1)], _weather(), barrier_w=barrier, t_max=600, spotting=False)
    assert np.isfinite(res["arrival"][:, 121:]).any()


def test_prescribed_burn_and_regrowth():
    fuel = np.array([1, 6, 9])
    f0 = regrowth(fuel, np.zeros(3), RESIDUAL_PRESCRIBED)
    f1 = regrowth(fuel, np.ones(3), RESIDUAL_PRESCRIBED)
    f10 = regrowth(fuel, np.full(3, 10.0), RESIDUAL_PRESCRIBED)
    assert np.allclose(f0, RESIDUAL_PRESCRIBED) and (f1 > f0).all() and (f10 > 0.95).all()
    assert f1[0] > f1[1]  # grass recovers faster than shrub
    grid, z, _ = _flat(201, fm=6)
    load = np.ones(grid.shape, np.float32)
    load[:, 110:140] = regrowth(np.full((201, 30), 6), np.full((201, 30), 0.5), RESIDUAL_PRESCRIBED)
    base = spread(grid, z, z, FT, [(100, 100, 0, 1)], _weather(), t_max=240, spotting=False)
    treated = spread(grid, z, z, FT, [(100, 100, 0, 1)], _weather(), load_mult=load, depth_mult=load, t_max=240, spotting=False)
    assert np.isfinite(treated["arrival"]).sum() < np.isfinite(base["arrival"]).sum()


def test_backburn_consumes_fuel_ahead_of_the_fire():
    fuel, z, _ = _flat()
    line = [(r, 130, 0.0, KIND_BACKBURN) for r in range(40, 161)]
    res = spread(fuel, z, z, FT, [(100, 100, 0, 1), *line], _weather(wind=5), t_max=600, spotting=False)
    assert (res["kind"] == KIND_BACKBURN).sum() > 100
    main_east = np.where(res["kind"][100] == 1)[0].max()
    assert main_east < 130  # main fire stopped by the burned-out strip


def test_acceleration_follows_fbp_equations():
    # ST-X-3 eq 70: 90% of equilibrium rate after ln(10)/0.115 = 20.0 min
    assert accel_frac(math.log(10) / ACCEL_POINT, ACCEL_POINT) == pytest.approx(0.9)
    assert accel_frac(0.0, ACCEL_POINT) == 0.0 and accel_frac(5.0, 0.0) == 1.0
    # eq 71: head distance after t min is R_eq * (t + (exp(-a t) - 1) / a); invert it for one move from ignition
    a, t = ACCEL_POINT, 30.0
    d_over_r = t + (math.exp(-a * t) - 1) / a
    assert accel_arrival(0.0, 0.0, d_over_r, a) == pytest.approx(t, abs=1e-5)
    # chained moves give the same arrival as one long move (consistent time integration)
    mid = accel_arrival(0.0, 0.0, d_over_r / 2, a)
    assert accel_arrival(mid, 0.0, d_over_r / 2, a) == pytest.approx(t, abs=1e-5)
    # long after ignition there is no delay; with acceleration off there never is
    assert accel_arrival(500.0, 0.0, 3.0, a) == pytest.approx(503.0)
    assert accel_arrival(2.0, 0.0, 3.0, 0.0) == pytest.approx(5.0)


def test_engine_acceleration_delays_the_head_by_one_over_a():
    fuel, z, _ = _flat(401)
    eq = spread(fuel, z, z, FT, [(200, 200, 0, 1)], _weather(), t_max=180, spotting=False)
    ac = spread(fuel, z, z, FT, [(200, 200, 0, 1)], _weather(), t_max=180, spotting=False, accel=ACCEL_POINT)
    reach = np.where(np.isfinite(ac["arrival"][200, 200:]))[0].max()
    cell = (200, 200 + int(reach * 0.8))  # far downwind, long after the build-up
    assert ac["arrival"][cell] > 60
    lag = ac["arrival"][cell] - eq["arrival"][cell]
    assert lag == pytest.approx(1 / ACCEL_POINT, abs=0.5)  # eq 71 tends to R_eq * (t - 1/a)
    assert ac["intensity"][200, 201] < eq["intensity"][200, 201]  # weaker front in the first minutes
    assert np.isfinite(ac["arrival"]).sum() < np.isfinite(eq["arrival"]).sum()


def test_spotting_is_seeded():
    fuel, z, _ = _flat(201, fm=4)
    a = spread(fuel, z, z, FT, [(100, 50, 0, 1)], _weather(wind=40, m1=0.03), t_max=240, spotting=True, seed=3)
    b = spread(fuel, z, z, FT, [(100, 50, 0, 1)], _weather(wind=40, m1=0.03), t_max=240, spotting=True, seed=3)
    assert np.array_equal(np.isfinite(a["arrival"]), np.isfinite(b["arrival"]))


@needs_grid
def test_grid_layers_aligned():
    import rasterio

    meta = json.loads((GRID_DIR / "grid.json").read_text())
    for name in meta["layers"]:
        with rasterio.open(GRID_DIR / f"{name}.tif") as src:
            assert (src.width, src.height) == (meta["width"], meta["height"])
            assert src.crs.to_string() == meta["crs"]


@needs_grid
def test_scenario_api_and_notes():
    from fastapi.testclient import TestClient

    from backend.app.main import app

    c = TestClient(app)
    hexrun = c.post("/api/sim/run", json={"ignitions": [{"lon": 19.9, "lat": 40.5}], "hours": 3}).json()
    assert hexrun["grid"] == "hex" and len(hexrun["scenario"]["hex"]["cells"]) > 0  # hexagons by default
    r = c.post("/api/sim/run", json={"ignitions": [{"lon": 19.9, "lat": 40.5}], "hours": 3, "grid": "square"})
    assert r.status_code == 200
    j = r.json()
    g = j["scenario"]["grid"]
    assert len(g["arrival"]) > 0 and g["width"] > 100
    assert j["scenario"]["summary"]["series"]["burned_ha"] == sorted(j["scenario"]["summary"]["series"]["burned_ha"])
    sea = c.post("/api/sim/run", json={"ignitions": [{"lon": 19.2, "lat": 40.6}], "hours": 2}).json()  # open sea
    assert sea["scenario"]["summary"]["totals"]["burned_ha"] == 0
    assert any("ignored" in n for n in sea["scenario"]["summary"]["notes"])
    assert c.post("/api/sim/run", json={"ignitions": []}).status_code == 400


@pytest.mark.skipif(not (PROCESSED / "model_table.csv").exists(), reason="model table not built")
def test_model_table_has_no_outcome_leakage():
    import pandas as pd

    from ml.train import ALL

    assert not any(f.endswith("_pct") and f.startswith("lc_") for f in ALL)  # EFFIS burned-area land cover
    assert "area_ha" not in ALL and "year" not in ALL
    t = pd.read_csv(PROCESSED / "model_table.csv").sort_values("fire_date")
    assert t.iloc[0].burned_3km_prev5y == 0 and t.iloc[0].fires_10km_prev5y == 0


@pytest.mark.skipif(not (PROCESSED / "ml" / "results.json").exists(), reason="model not trained")
def test_model_beats_baselines_out_of_sample():
    r = json.loads((PROCESSED / "ml" / "results.json").read_text())
    for scheme in ("spatial", "temporal"):
        m = r["metrics"][scheme]
        assert m["cat"]["avg_precision"] > m["prev"]["avg_precision"]
        assert m["cat"]["roc_auc"] > 0.5
    assert math.isclose(sum(1 for _ in r["per_fire"]), r["task"]["n_fires"])


def test_web_reprojection_keeps_zero_values():
    """Regression: GDAL used to turn real zeros into ones when 0 was also the nodata value."""
    from rasterio.transform import from_origin

    from sim.webgrid import to_mercator

    arr = np.zeros((200, 200), np.uint8)
    arr[50:60, 50:60] = 1
    out, bounds, _ = to_mercator({"a": arr}, from_origin(400000, 4500000, 100, 100))
    assert out["a"].sum() == pytest.approx(100, rel=0.1)
    assert bounds[0] < bounds[2] and bounds[1] < bounds[3]


@needs_grid
def test_hex_engine_matches_square_scale_and_firebreak_holds():
    from sim import hexgrid
    from sim import scenario as sc

    scn = {"ignitions": [{"lon": 20.15, "lat": 39.9}], "hours": 6, "spotting": False, "ros_adj": 0.5,
           "weather": {"temp_c": 35, "rh_pct": 20, "wind_kmh": 30, "wind_from_deg": 0}}
    _, _, sq = sc.run(scn)
    _, hx, h = hexgrid.run(scn)
    assert hx["m"]["nbr"].shape[1] == 30  # 24 spread directions + 6 firebreak-jump moves
    a, b = sq["totals"]["burned_ha"], h["totals"]["burned_ha"]
    assert a > 0 and 0.5 < b / a < 2.0  # same physics, different mesh: same order of magnitude
    # A closed square of wide firebreaks around the ignition keeps a low-intensity fire inside.
    d = 0.01
    ring = [[20.15 - d, 39.9 - d], [20.15 + d, 39.9 - d], [20.15 + d, 39.9 + d], [20.15 - d, 39.9 + d], [20.15 - d, 39.9 - d]]
    _, _, boxed = hexgrid.run({**scn, "interventions": [{"type": "firebreak", "line": ring, "width_m": 60}]})
    assert boxed["totals"]["burned_ha"] < b and boxed["totals"]["burned_ha"] < 2 * 2 * 1.2 * 100  # inside ~2x2 km


@needs_grid
def test_hex_directions_are_even_and_match_h3():
    import h3

    from sim import hexgrid
    from sim import scenario as sc

    win = sc.make_window(sc.TO_METRIC.transform(20.15, 39.9), 20)
    m = hexgrid.mesh(win.row0, win.col0, win.height, win.width)
    i = int(np.nonzero(~m["is_edge"] & (m["nbr"] >= 0).all(axis=1))[0][len(m["cells"]) // 4])
    bearings = np.sort(np.degrees(m["az"][i, :hexgrid.K_JUMP]) % 360)
    gaps = np.diff(np.append(bearings, bearings[0] + 360))
    assert len(set(np.round(bearings))) == 24 and gaps.max() < 21  # no repeated directions, no wide gaps
    c = m["cells"][i]
    assert {m["cells"][j] for j in m["nbr"][i, :6]} == set(h3.grid_ring(c, 1))
    assert {m["cells"][j] for j in m["nbr"][i, 6:12]} | {m["cells"][j] for j in m["nbr"][i, 24:]} == set(h3.grid_ring(c, 2))
    assert {m["cells"][j] for j in m["nbr"][i, 12:24]} <= set(h3.grid_ring(c, 3))
    for k in range(12, 24):  # a ring-3 move passes through two cells that link it to the centre
        a, b = m["via"][i, k]
        path = [c, m["cells"][a], m["cells"][b], m["cells"][m["nbr"][i, k]]]
        assert all(h3.grid_distance(p, q) == 1 for p, q in zip(path, path[1:]))


@pytest.mark.skipif(not (PROCESSED / "model_table.csv").exists(), reason="model table not built")
def test_fires_10km_is_a_true_disk_of_earlier_fires():
    """fires_10km_prev5y counts earlier fires whose interior point is within 10 km (not a bounding box)."""
    import geopandas as gpd
    import pandas as pd

    from pipeline.config import CRS_METRIC

    fires = gpd.read_file(PROCESSED / "fires.geojson")
    fires["fire_date"] = pd.to_datetime(fires.fire_date)
    fires["final_date"] = pd.to_datetime(fires.final_date)
    pts = gpd.points_from_xy(fires.lon, fires.lat, crs="EPSG:4326").to_crs(CRS_METRIC)
    x, y = np.array([p.x for p in pts]), np.array([p.y for p in pts])
    table = pd.read_csv(PROCESSED / "model_table.csv").set_index("fire_id")
    for i in np.random.default_rng(0).choice(len(fires), 40, replace=False):
        f = fires.iloc[i]
        prior = (fires.final_date < f.fire_date) & (fires.fire_date >= f.fire_date - pd.Timedelta(days=5 * 365))
        near = np.hypot(x - x[i], y - y[i]) <= 10_000
        assert table.loc[f.fire_id, "fires_10km_prev5y"] == int((prior.to_numpy() & near).sum())


HEX_TABLE = PROCESSED / "hex" / "hex_month.csv.gz"


@pytest.mark.skipif(not HEX_TABLE.exists(), reason="hexagon table not built")
def test_hex_history_uses_only_the_past():
    """History inputs of a hexagon-month never count fires from that month or later."""
    import geopandas as gpd
    import h3
    import pandas as pd

    t = pd.read_csv(HEX_TABLE, usecols=["h3", "month", "year", "y_fire", "effis_hex_prev12m", "modis_hex_prev5y"])
    fires = gpd.read_file(PROCESSED / "fires.geojson")
    fires = fires[~fires.flag_zero_area]
    fires["h3"] = [h3.latlng_to_cell(a, b, 7) for a, b in zip(fires.lat, fires.lon)]
    fires["month"] = pd.to_datetime(fires.fire_date).dt.strftime("%Y-%m")
    firms = pd.read_csv(PROCESSED / "firms.csv")
    firms = firms[firms.sensor == "MODIS"]
    firms["h3"] = [h3.latlng_to_cell(a, b, 7) for a, b in zip(firms.lat, firms.lon)]
    firms["year"] = firms.acq_date.str[:4].astype(int)
    sample = pd.concat([t[t.y_fire == 1].sample(60, random_state=0), t[t.y_fire == 0].sample(60, random_state=0)])
    for r in sample.itertuples():
        start = (pd.Period(r.month, "M") - 12).strftime("%Y-%m")
        f = fires[fires.h3 == r.h3]
        assert r.effis_hex_prev12m == ((f.month >= start) & (f.month < r.month)).sum()
        assert r.y_fire == int((f.month == r.month).any())
        m = firms[firms.h3 == r.h3]
        assert r.modis_hex_prev5y == ((m.year >= r.year - 5) & (m.year <= r.year - 1)).sum()


@pytest.mark.skipif(not (PROCESSED / "occurrence" / "results.json").exists(), reason="likelihood model not trained")
def test_likelihood_model_beats_the_seasonal_baseline_out_of_sample():
    from ml.occurrence import ALL

    assert "year" not in ALL and "y_fire" not in ALL and "month" not in ALL
    r = json.loads((PROCESSED / "occurrence" / "results.json").read_text())
    for scheme in ("spatial", "temporal"):
        m = r["metrics"][scheme]
        assert m["cat"]["avg_precision"] > m["season"]["avg_precision"]
        assert m["cat"]["roc_auc"] > m["season"]["roc_auc"]


@pytest.mark.skipif(not (PROCESSED / "occurrence" / "predictions.npz").exists(), reason="likelihood model not trained")
def test_likelihood_api():
    from fastapi.testclient import TestClient

    from backend.app.main import app

    c = TestClient(app)
    m = c.get("/api/occurrence/map", params={"month": 8}).json()
    p = np.array([v for v in m["p"] if v is not None])
    assert len(m["cells"]) == len(m["p"]) and ((p >= 0) & (p <= 1)).all()
    feb = np.array([v for v in c.get("/api/occurrence/map", params={"month": 2}).json()["p"] if v is not None])
    assert p.mean() > feb.mean()  # August is the fire season
    cell = c.get(f"/api/occurrence/cell/{m['cells'][int(np.argmax(m['p']))]}", params={"month": 8}).json()
    assert len(cell["typical"]) == 12 and cell["contributions"]
    assert c.get("/api/occurrence/map", params={"month": 8, "year": "1999"}).status_code == 404
    assert c.get("/api/occurrence/cell/notacell").status_code == 404
