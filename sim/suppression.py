"""Firefighting (suppression) and firebreak breaching: the published numbers the engine uses.

Everything in this module is taken from a cited source or is a labelled assumption. The engine
(sim/engine.py) applies it inside the spread search; see docs/methodology/06 for the reasoning.

1. Whether a firebreak stops a fire: Wilson (1988), logistic regression on 113 experimental grass
   fires in the Northern Territory, Australia (breaks 1.5-15 m, intensities 70-17,000 kW/m):

       P(breach) = 1 / (1 + exp(-(1.36 + 0.00036 I - b W)))

   I = fireline intensity reaching the break (kW/m), W = break width (m), b = 0.99 with no trees or
   shrubs within 20 m of the break and 0.38 with them. Coefficients as reproduced in Fire 5(3):78
   (2022), eq. 1. Woody fuel at the burning cell stands in for "trees within 20 m".

2. What firefighters can hold: Alexander (2001), NZ Fire Service Commission Research Report 21,
   Table 1 (after Alexander and De Groot 1988; Alexander and Lanoville 1989):
       < 500 kW/m       ground crews with hand tools can attack the head and flanks directly
       500-2000 kW/m    water under pressure and heavy machinery (dozers) are needed
       2000-4000 kW/m   only with helicopter and airtanker support (retardant)
       > 4000 kW/m      control is very difficult if not impossible; direct attack fails

3. How fast line is built: NWCG Fireline Production Rate Tables (NWCG Fuels Management Committee,
   July 2021; formerly in the Wildland Fire Incident Management Field Guide, PMS 210), in chains per
   hour (1 chain = 20.1168 m). Hand crews: sustained rate of a Type II 20-person crew, direct attack
   (San Dimas Technology and Development Center 2011). Dozers: Type III, single pass, uphill, taking
   the lower end of each published range as a conservative choice.
"""
from __future__ import annotations

import math

import numpy as np

CHAIN_M = 20.1168

# Wilson (1988) breach model.
WILSON_B0 = 1.36
WILSON_BI = 0.00036
WILSON_BW_OPEN = 0.99
WILSON_BW_WOODY = 0.38

# Alexander (2001) Table 1 thresholds, kW/m.
HAND_MAX_KW = 500.0
MACHINE_MAX_KW = 2000.0
AIR_MAX_KW = 4000.0

# A backburn is lit with holding forces on its edges (that is what makes it a backburn), so its
# outer edge holds while the fire there stays within machine and engine reach.
BACKBURN_HOLD_KW = MACHINE_MAX_KW

# Constructed line widths, metres (assumed typical: a hand line scraped to mineral soil, one blade pass).
HAND_LINE_W = 1.0
DOZER_LINE_W = 4.0

# Unused crew time carried forward, minutes. Crews cannot bank a whole shift of idle time and then
# build kilometres of line in an instant; up to half an hour of work ahead is allowed.
BANK_MIN = 30.0

# NWCG Type II crew, direct attack, chains/h per 20-person crew, by fuel model.
HAND_CH_H = {1: 10.0, 2: 10.0, 3: 10.0, 4: 7.0, 5: 7.0, 6: 7.0, 7: 7.0, 8: 7.0, 9: 7.0, 10: 7.0}

# NWCG Type III dozer, chains/h, single pass uphill, by slope class (0-25%, 26-40%, 41-55%, 56-74%; steeper = 0).
_DOZER_GROUPS = {
    (1, 2): (55, 30, 8, 0),
    (3, 5, 8): (45, 25, 2, 0),
    (4,): (20, 10, 0, 0),
    (6, 7, 9): (35, 15, 0, 0),
    (10,): (8, 3, 0, 0),
}
DOZER_CH_H = {fm: rates for group, rates in _DOZER_GROUPS.items() for fm in group}
SLOPE_CLASS_PCT = (25.0, 40.0, 55.0, 74.0)

# Typical initial response assumed when nothing else is given, and in the calibration replays
# that model firefighting. An assumption, not an Albanian statistic.
DEFAULT_RESPONSE = {"hand_crews": 2, "crew_arrival_min": 45, "dozers": 1, "dozer_arrival_min": 90,
                    "aircraft": False, "aircraft_arrival_min": 180}


def breach_probability(intensity_kw_m, width_m, woody):
    """Wilson (1988) probability that a fire of this intensity crosses a break of this width."""
    b = np.where(woody, WILSON_BW_WOODY, WILSON_BW_OPEN)
    z = WILSON_B0 + WILSON_BI * np.asarray(intensity_kw_m, float) - b * np.asarray(width_m, float)
    return 1.0 / (1.0 + np.exp(-z))


def hand_rate(fuel: np.ndarray) -> np.ndarray:
    """Hand line per crew, m/min."""
    lut = np.zeros(max(HAND_CH_H) + 1)
    for fm, ch in HAND_CH_H.items():
        lut[fm] = ch * CHAIN_M / 60.0
    return lut[np.clip(fuel, 0, lut.size - 1)] * (fuel > 0)


def dozer_rate(fuel: np.ndarray, tan_slope: np.ndarray) -> np.ndarray:
    """Dozer line per machine, m/min; zero on slopes a dozer cannot work."""
    pct = np.abs(tan_slope) * 100.0
    cls = np.searchsorted(np.array(SLOPE_CLASS_PCT), pct, side="left")  # 0..4; 4 = too steep
    lut = np.zeros((max(DOZER_CH_H) + 1, 5))
    for fm, rates in DOZER_CH_H.items():
        lut[fm, :4] = np.array(rates) * CHAIN_M / 60.0
    return lut[np.clip(fuel, 0, lut.shape[0] - 1), cls] * (fuel > 0)


def engine_arrays(spec: dict | None, fuel: np.ndarray, tan_slope: np.ndarray, line_len_m) -> dict:
    """Flat per-cell arrays and per-class settings for the engine. Class 0 = hand crews, 1 = dozers.

    spec None or {"enabled": false} gives arrays that switch firefighting off.
    """
    n = fuel.size
    flat_fuel = fuel.ravel().astype(np.int64)
    flat_slope = np.asarray(tan_slope, float).ravel()
    out = {"on": False, "arr": np.full(2, np.inf), "units": np.zeros(2), "ceil": np.zeros(2), "ceil_air": np.zeros(2),
           "air_t": math.inf, "width": np.array([HAND_LINE_W, DOZER_LINE_W]), "rate": np.zeros((2, n)),
           "line_len": np.broadcast_to(np.asarray(line_len_m, float), (n,)).astype(np.float64).copy()}
    if not spec or not spec.get("enabled", False):
        return out
    s = {**DEFAULT_RESPONSE, **spec}
    out["on"] = True
    out["arr"] = np.array([float(s["crew_arrival_min"]), float(s["dozer_arrival_min"])])
    out["units"] = np.array([max(float(s["hand_crews"]), 0.0), max(float(s["dozers"]), 0.0)])
    out["ceil"] = np.array([HAND_MAX_KW, MACHINE_MAX_KW])
    out["ceil_air"] = np.array([HAND_MAX_KW, AIR_MAX_KW])
    out["air_t"] = float(s["aircraft_arrival_min"]) if s.get("aircraft") else math.inf
    out["rate"] = np.stack([hand_rate(flat_fuel), dozer_rate(flat_fuel, flat_slope)]).astype(np.float64)
    return out
