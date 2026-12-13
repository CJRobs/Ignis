"""Interventions and firefighting: published breach model, decoupled calibration, held backburns,
crew line building and paired ensembles (sim/suppression.py, sim/engine.py, sim/ensemble.py)."""
import numpy as np
import pytest

from sim.engine import HOW_BREACH, KIND_BACKBURN, KIND_MAIN, breach_p, spread
from sim.fuels import fuel_table
from sim.suppression import breach_probability, dozer_rate, hand_rate
from tests.test_phases_2_7 import _flat, _weather, needs_grid

FT = fuel_table()


def test_wilson_breach_model_matches_published_values():
    # Wilson (1988) nomogram: a 5000 kW/m grass fire crosses a 1 m break about 90% of the time.
    assert breach_p(5000.0, 1.0, 1) == pytest.approx(0.897, abs=0.002)
    assert float(breach_probability(5000.0, 1.0, False)) == pytest.approx(breach_p(5000.0, 1.0, 1))
    # wider breaks hold better; trees and shrubs nearby make breaching likelier; hotter fire crosses more
    assert breach_p(1000.0, 10.0, 1) < breach_p(1000.0, 5.0, 1) < breach_p(1000.0, 1.0, 1)
    assert breach_p(1000.0, 10.0, 6) > breach_p(1000.0, 10.0, 1)
    assert breach_p(4000.0, 6.0, 9) > breach_p(1000.0, 6.0, 9)


def test_calibration_factor_slows_spread_but_not_flames():
    fuel, z, _ = _flat(301)
    a = spread(fuel, z, z, FT, [(150, 150, 0, 1)], _weather(), t_max=120, spotting=False, ros_adj=1.0)
    b = spread(fuel, z, z, FT, [(150, 150, 0, 1)], _weather(), t_max=120, spotting=False, ros_adj=0.5)
    assert np.isfinite(b["arrival"]).sum() < np.isfinite(a["arrival"]).sum()
    assert b["intensity"][150, 150] == pytest.approx(a["intensity"][150, 150])
    assert b["ros"][150, 150] == pytest.approx(0.5 * a["ros"][150, 150])


def test_narrow_breaks_are_breached_more_often_than_wide():
    fuel, z, _ = _flat(161, fm=6)  # shrub: woody fuel at the break
    crossed = {}
    for w in (3.0, 12.0):
        barrier = np.zeros(fuel.shape)
        barrier[:, 95] = w
        crossed[w] = sum(np.isfinite(spread(fuel, z, z, FT, [(80, 80, 0, 1)], _weather(wind=25), barrier_w=barrier,
                                            t_max=480, spotting=False, seed=s)["arrival"][:, 96:]).any() for s in range(12))
    assert crossed[3.0] > crossed[12.0]
    res = spread(fuel, z, z, FT, [(80, 80, 0, 1)], _weather(wind=25), barrier_w=barrier, t_max=480, spotting=False, seed=1)
    assert res["breach_cells"] == int((res["how"] == HOW_BREACH).sum())


def test_same_seed_same_breaches():
    fuel, z, _ = _flat(161, fm=6)
    barrier = np.zeros(fuel.shape)
    barrier[:, 95] = 4.0
    kw = dict(barrier_w=barrier, t_max=480, spotting=False, seed=7)
    a = spread(fuel, z, z, FT, [(80, 80, 0, 1)], _weather(wind=25), **kw)
    b = spread(fuel, z, z, FT, [(80, 80, 0, 1)], _weather(wind=25), **kw)
    assert np.array_equal(np.isfinite(a["arrival"]), np.isfinite(b["arrival"]))


def test_held_backburn_stays_in_its_zone_and_stops_the_fire():
    fuel, z, _ = _flat()
    line = [(r, 130, 0.0, KIND_BACKBURN) for r in range(40, 161)]
    zone = np.zeros(fuel.shape)
    zone[40:161, 105:131] = 8.0  # from the line back towards the fire, between the line's ends
    res = spread(fuel, z, z, FT, [(100, 100, 0, 1), *line], _weather(wind=5), zone_w=zone, t_max=600, spotting=False)
    bb = res["kind"] == KIND_BACKBURN
    assert bb.sum() > 100
    assert not (bb & (zone <= 0)).any()  # low intensity at the edges: held everywhere
    assert np.where(res["kind"][100] == KIND_MAIN)[0].max() < 130


def test_burned_strip_is_a_gap_for_multi_cell_moves():
    # A one-cell backburn strip must stop the main fire: knight moves may not hop over it.
    fuel, z, _ = _flat()
    line = [(r, 130, 0.0, KIND_BACKBURN) for r in range(0, 201)]
    zone = np.zeros(fuel.shape)
    zone[:, 130] = 8.0  # held to the line itself
    res = spread(fuel, z, z, FT, [(100, 100, 0, 1), *line], _weather(wind=25), zone_w=zone, t_max=900, spotting=False)
    assert not (res["kind"][:, 131:] == KIND_MAIN).any()


def test_production_rates_follow_nwcg_tables():
    fuel = np.array([1, 6, 9, 4])
    assert hand_rate(fuel)[0] == pytest.approx(10 * 20.1168 / 60)  # Type II crew, grass, 10 ch/h
    flat, steep = dozer_rate(fuel, np.zeros(4)), dozer_rate(fuel, np.full(4, 0.6))
    assert flat[0] == pytest.approx(55 * 20.1168 / 60) and flat[3] < flat[1] < flat[0]
    assert (steep == 0).all()  # no dozer work above 55%


def test_firefighting_builds_line_and_reduces_area():
    fuel, z, _ = _flat(201)
    w = _weather(wind=10, m1=0.08)
    free = spread(fuel, z, z, FT, [(100, 100, 0, 1)], w, t_max=600, spotting=False, ros_adj=0.5)
    fought = spread(fuel, z, z, FT, [(100, 100, 0, 1)], w, t_max=600, spotting=False, ros_adj=0.5,
                    suppression={"enabled": True, "hand_crews": 4, "crew_arrival_min": 30, "dozers": 2, "dozer_arrival_min": 60})
    assert np.isfinite(fought["arrival"]).sum() < np.isfinite(free["arrival"]).sum()
    assert sum(fought["line_m"]) > 0 and (fought["sup_line"] > 0).any()
    none = spread(fuel, z, z, FT, [(100, 100, 0, 1)], w, t_max=600, spotting=False, ros_adj=0.5,
                  suppression={"enabled": True, "hand_crews": 0, "dozers": 0})
    assert np.array_equal(np.isfinite(none["arrival"]), np.isfinite(free["arrival"]))
    late = spread(fuel, z, z, FT, [(100, 100, 0, 1)], w, t_max=600, spotting=False, ros_adj=0.5,
                  suppression={"enabled": True, "hand_crews": 4, "crew_arrival_min": 900, "dozers": 2, "dozer_arrival_min": 900})
    assert np.array_equal(np.isfinite(late["arrival"]), np.isfinite(free["arrival"]))  # arrived after the run


def test_crews_cannot_hold_intense_fire():
    # Above 2,000 kW/m (no aircraft) nobody holds the head; a strong wind in chaparral gives that.
    fuel, z, _ = _flat(201, fm=4)
    w = _weather(wind=40, m1=0.04)
    res = spread(fuel, z, z, FT, [(100, 60, 0, 1)], w, t_max=120, spotting=False, ros_adj=0.5,
                 suppression={"enabled": True, "hand_crews": 10, "crew_arrival_min": 0, "dozers": 6, "dozer_arrival_min": 0})
    assert np.nanmax(res["intensity"]) > 2000
    assert np.isfinite(res["arrival"][100, 100:]).sum() > 5  # the head ran on downwind


@needs_grid
def test_paired_ensemble_reports_the_effect_of_actions():
    from sim import ensemble

    scn = {"ignitions": [{"lon": 19.75, "lat": 40.35}], "hours": 4, "grid": "square", "ros_adj": 0.5, "seed": 3,
           "spotting": False, "domain_km": 20, "suppression": {"enabled": True},
           "weather": {"mode": "manual", "temp_c": 34, "rh_pct": 20, "wind_kmh": 25, "wind_from_deg": 315}}
    e = ensemble.run(scn, n=6)
    assert e["count_baseline"].shape == e["count"].shape
    assert all("baseline_ha" in m for m in e["members"])
    assert e["comparison"]["share_better"] + e["comparison"]["share_worse"] <= 1
    assert "line_km_p50" in e["outcomes"]
    assert (e["count"] <= e["count_baseline"]).mean() > 0.95  # crews only take burning away here
