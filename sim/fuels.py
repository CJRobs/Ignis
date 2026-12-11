"""Fuel models and the land-cover to fuel mapping.

There is no national fuel map for Albania. Fuel models are therefore ASSIGNED from ESA WorldCover
2021 land cover using the mapping below. This is an assumption, not an observation: it is
documented here, shown in the interface as "estimated", and tested against real fires in Phase 7.

Fuel parameters are the 13 standard fuel models of Anderson (1982), with values as tabulated by
Albini (1976). Units are the imperial units Rothermel's equations use: loads in tons/acre,
surface-area-to-volume ratio (SAV) in 1/ft, depth in ft, moisture of extinction in percent.
"""
import numpy as np

# fmt: off
#                  name                          1h     10h    100h   live   SAV1h  SAVlive depth  Mx
FUEL_MODELS = {
    1:  ("Short grass",                          0.74,  0.00,  0.00,  0.00, 3500, 1500, 1.0, 12),
    2:  ("Timber (grass and understory)",        2.00,  1.00,  0.50,  0.50, 3000, 1500, 1.0, 15),
    3:  ("Tall grass",                           3.01,  0.00,  0.00,  0.00, 1500, 1500, 2.5, 25),
    4:  ("Chaparral",                            5.01,  4.01,  2.00,  5.01, 2000, 1500, 6.0, 20),
    5:  ("Brush",                                1.00,  0.50,  0.00,  2.00, 2000, 1500, 2.0, 20),
    6:  ("Dormant brush, hardwood slash",        1.50,  2.50,  2.00,  0.00, 1750, 1500, 2.5, 25),
    7:  ("Southern rough",                       1.13,  1.87,  1.50,  0.37, 1750, 1550, 2.5, 40),
    8:  ("Closed timber litter",                 1.50,  1.00,  2.50,  0.00, 2000, 1500, 0.2, 30),
    9:  ("Hardwood litter",                      2.92,  0.41,  0.15,  0.00, 2500, 1500, 0.2, 25),
    10: ("Timber (litter and understory)",       3.01,  2.00,  5.01,  2.00, 2000, 1500, 1.0, 25),
}
# fmt: on
NON_BURNABLE = 0

# Wind adjustment factor: 20-ft wind to midflame wind. Open fuels see more of the wind than
# litter under a forest canopy (Albini and Baughman 1979, typical values).
WAF = {1: 0.4, 2: 0.3, 3: 0.4, 4: 0.5, 5: 0.4, 6: 0.4, 7: 0.4, 8: 0.2, 9: 0.2, 10: 0.2}

WORLDCOVER = {
    10: "Tree cover", 20: "Shrubland", 30: "Grassland", 40: "Cropland", 50: "Built-up",
    60: "Bare / sparse vegetation", 70: "Snow and ice", 80: "Permanent water", 90: "Herbaceous wetland",
    95: "Mangroves", 100: "Moss and lichen",
}

# The assumption. Reasons:
# - Tree cover -> 9: Albania's forests are mostly broadleaf (oak, beech) and Mediterranean pine;
#   surface fire in them is carried by leaf and needle litter.
# - Shrubland -> 6: Mediterranean maquis and garrigue. Model 4 (chaparral, 6 ft deep) is the usual
#   upper bound and overstates spread in Mediterranean tests; 6 is a moderate brush model.
#   Phase 7 compares both against real fires.
# - Grassland and cropland -> 1: cured summer pasture and cereal stubble. Irrigated fields do not
#   burn like this, so cropland spread is likely overstated in irrigated lowlands.
# - Herbaceous wetland -> 3: reed beds in coastal lagoons.
# - Built-up, bare/sparse, snow, water, mangroves, moss -> non-burnable.
LANDCOVER_TO_FUEL = {10: 9, 20: 6, 30: 1, 40: 1, 50: 0, 60: 0, 70: 0, 80: 0, 90: 3, 95: 0, 100: 0}

# Alternative mapping tested in Phase 7 (maquis as chaparral).
LANDCOVER_TO_FUEL_ALT = {**LANDCOVER_TO_FUEL, 20: 4}


def fuel_from_landcover(landcover: np.ndarray, mapping: dict[int, int] | None = None) -> np.ndarray:
    """Fuel model number per cell (0 = non-burnable)."""
    mapping = mapping or LANDCOVER_TO_FUEL
    lut = np.zeros(256, dtype=np.int8)
    for lc, fm in mapping.items():
        lut[lc] = fm
    return lut[landcover.astype(np.uint8)]


def fuel_table() -> np.ndarray:
    """Fuel parameters as a float64 array indexed by fuel model number (row 0 unused).

    Columns: w1, w10, w100, wlive (tons/acre), sav1, savlive (1/ft), depth (ft), mx_dead (%), waf.
    """
    t = np.zeros((max(FUEL_MODELS) + 1, 9))
    for fm, (_, w1, w10, w100, wl, s1, sl, d, mx) in FUEL_MODELS.items():
        t[fm] = (w1, w10, w100, wl, s1, sl, d, mx, WAF[fm])
    return t
