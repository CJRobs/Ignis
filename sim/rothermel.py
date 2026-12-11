"""Rothermel (1972) surface fire spread model, with Albini (1976) corrections.

Formulas follow Andrews (2018), "The Rothermel surface fire spread model and associated
developments" (USDA Forest Service RMRS-GTR-371). Internally the model works in the original
imperial units (lb, ft, BTU, minutes); the public helpers convert to metric.

All functions are compiled with numba so the spread engine can call them per cell.
"""
import math

import numba as nb
import numpy as np

TONS_PER_ACRE_TO_LB_PER_FT2 = 2000.0 / 43560.0
RHO_P = 32.0  # oven-dry particle density, lb/ft3
HEAT = 8000.0  # low heat content, BTU/lb
S_T = 0.0555  # total mineral content
S_E = 0.010  # effective mineral content
SAV_10H = 109.0
SAV_100H = 30.0
FT_PER_MIN_TO_M_PER_MIN = 0.3048
BTU_FT_S_TO_KW_M = 3.4613


@nb.njit(cache=True)
def _damping(m, mx):
    if mx <= 0:
        return 0.0
    r = m / mx
    if r >= 1.0:
        return 0.0
    return 1.0 - 2.59 * r + 5.11 * r * r - 3.52 * r * r * r


@nb.njit(cache=True)
def rothermel(fuel_row, load_mult, depth_mult, m1, m10, m100, mlive):
    """No-wind, no-slope spread for one fuel bed.

    fuel_row: (w1, w10, w100, wlive [tons/acre], sav1, savlive [1/ft], depth [ft], mx_dead [%], waf)
    load_mult, depth_mult: multipliers on fuel load and bed depth (treatments, regrowth)
    m1, m10, m100, mlive: fuel moisture as fractions (0.06 = 6%)

    Returns (R0 [ft/min], IR [BTU/ft2/min], sigma [1/ft], beta, beta_ratio).
    R0 = 0 means the bed does not carry fire (too wet, or no fuel).
    """
    k = TONS_PER_ACRE_TO_LB_PER_FT2 * load_mult
    wd0, wd1, wd2, wl = fuel_row[0] * k, fuel_row[1] * k, fuel_row[2] * k, fuel_row[3] * k
    sd0, sd1, sd2, sl = fuel_row[4], SAV_10H, SAV_100H, fuel_row[5]
    depth = fuel_row[6] * depth_mult
    mxd = fuel_row[7] / 100.0
    if depth <= 0.0:
        return 0.0, 0.0, 0.0, 0.0, 0.0

    a0, a1, a2 = sd0 * wd0 / RHO_P, sd1 * wd1 / RHO_P, sd2 * wd2 / RHO_P
    a_dead = a0 + a1 + a2
    a_live = sl * wl / RHO_P
    a_tot = a_dead + a_live
    if a_dead <= 0.0:
        return 0.0, 0.0, 0.0, 0.0, 0.0
    f0, f1, f2 = a0 / a_dead, a1 / a_dead, a2 / a_dead
    f_dead, f_live = a_dead / a_tot, a_live / a_tot

    sigma_dead = f0 * sd0 + f1 * sd1 + f2 * sd2
    sigma = f_dead * sigma_dead + f_live * sl

    wn_dead = (f0 * wd0 + f1 * wd1 + f2 * wd2) * (1.0 - S_T)
    wn_live = wl * (1.0 - S_T)
    m_dead = f0 * m1 + f1 * m10 + f2 * m100

    rho_b = (wd0 + wd1 + wd2 + wl) / depth
    beta = rho_b / RHO_P
    beta_op = 3.348 * sigma ** -0.8189
    ratio = beta / beta_op

    a_exp = 133.0 * sigma ** -0.7913
    gamma_max = sigma ** 1.5 / (495.0 + 0.0594 * sigma ** 1.5)
    gamma = gamma_max * ratio ** a_exp * math.exp(a_exp * (1.0 - ratio))
    eta_s = min(0.174 * S_E ** -0.19, 1.0)

    eta_dead = _damping(m_dead, mxd)
    eta_live = 0.0
    if wl > 0.0:
        e0, e1, e2 = math.exp(-138.0 / sd0), math.exp(-138.0 / sd1), math.exp(-138.0 / sd2)
        fine_dead = wd0 * e0 + wd1 * e1 + wd2 * e2
        fine_live = wl * math.exp(-500.0 / sl)
        mf_dead = (wd0 * e0 * m1 + wd1 * e1 * m10 + wd2 * e2 * m100) / fine_dead
        mx_live = max(2.9 * (fine_dead / fine_live) * (1.0 - mf_dead / mxd) - 0.226, mxd)
        eta_live = _damping(mlive, mx_live)

    ir = gamma * HEAT * eta_s * (wn_dead * eta_dead + wn_live * eta_live)
    xi = math.exp((0.792 + 0.681 * sigma ** 0.5) * (beta + 0.1)) / (192.0 + 0.2595 * sigma)
    qig = (
        f_dead * (f0 * math.exp(-138.0 / sd0) * (250.0 + 1116.0 * m1)
                  + f1 * math.exp(-138.0 / sd1) * (250.0 + 1116.0 * m10)
                  + f2 * math.exp(-138.0 / sd2) * (250.0 + 1116.0 * m100))
        + f_live * math.exp(-138.0 / sl) * (250.0 + 1116.0 * mlive)
    )
    heat_sink = rho_b * qig
    if ir <= 0.0 or heat_sink <= 0.0:
        return 0.0, ir, sigma, beta, ratio
    return ir * xi / heat_sink, ir, sigma, beta, ratio


@nb.njit(cache=True)
def head_fire(r0, ir, sigma, beta, ratio, u_mid, wind_to, tan_slope, upslope):
    """Combine wind and slope (vector sum of phi_w and phi_s) into the head fire.

    u_mid: midflame wind, ft/min. wind_to, upslope: azimuths in radians, clockwise from north.
    Returns (R_head [ft/min], head azimuth [rad], eccentricity of the spread ellipse).
    """
    if r0 <= 0.0:
        return 0.0, 0.0, 0.0
    c = 7.47 * math.exp(-0.133 * sigma ** 0.55)
    b = 0.02526 * sigma ** 0.54
    e = 0.715 * math.exp(-3.59e-4 * sigma)
    u = min(u_mid, 0.9 * ir)  # Rothermel's wind limit
    phi_w = c * u ** b * ratio ** -e if u > 0 else 0.0
    phi_s = 5.275 * beta ** -0.3 * tan_slope * tan_slope
    x = phi_w * math.sin(wind_to) + phi_s * math.sin(upslope)
    y = phi_w * math.cos(wind_to) + phi_s * math.cos(upslope)
    phi_e = math.hypot(x, y)
    head_az = math.atan2(x, y)
    r_head = r0 * (1.0 + phi_e)
    if phi_e <= 0.0:
        return r_head, head_az, 0.0
    u_eff = (phi_e * ratio ** e / c) ** (1.0 / b)  # effective midflame wind, ft/min
    u_mph = u_eff / 88.0
    lb = 0.936 * math.exp(0.2566 * u_mph) + 0.461 * math.exp(-0.1548 * u_mph) - 0.397
    lb = min(max(lb, 1.0), 8.0)
    ecc = math.sqrt(lb * lb - 1.0) / lb
    return r_head, head_az, ecc


@nb.njit(cache=True)
def ros_direction(r_head, head_az, ecc, az):
    """Spread rate in direction az on the elliptical fire shape (Anderson 1983)."""
    return r_head * (1.0 - ecc) / (1.0 - ecc * math.cos(az - head_az))


@nb.njit(cache=True)
def byram_kw_m(ir, sigma, ros_ft_min):
    """Byram fireline intensity in kW/m from reaction intensity, residence time and spread rate."""
    if sigma <= 0:
        return 0.0
    t_r = 384.0 / sigma  # residence time, min
    return ir * t_r * ros_ft_min / 60.0 * BTU_FT_S_TO_KW_M


@nb.njit(cache=True)
def flame_length_m(intensity_kw_m):
    """Byram (1959) flame length, metres."""
    return 0.0775 * intensity_kw_m ** 0.46 if intensity_kw_m > 0 else 0.0


def dead_fuel_moisture(temp_c: float, rh_pct: float) -> tuple[float, float, float]:
    """Estimated dead fuel moisture (fractions) from air temperature and humidity.

    1-h moisture is the Simard (1968) equilibrium moisture content; 10-h and 100-h follow the
    common +1% and +2% rule. An ESTIMATE: shading, recent rain and time lags are ignored.
    """
    t = temp_c * 9 / 5 + 32
    h = rh_pct
    if h < 10:
        emc = 0.03229 + 0.281073 * h - 0.000578 * h * t
    elif h < 50:
        emc = 2.22749 + 0.160107 * h - 0.014784 * t
    else:
        emc = 21.0606 + 0.005565 * h * h - 0.00035 * h * t - 0.483199 * h
    m1 = max(emc, 2.0) / 100
    return m1, m1 + 0.01, m1 + 0.02


def describe(fuel_row: np.ndarray, temp_c: float, rh_pct: float, wind10_kmh: float, slope_deg: float = 0,
             live_pct: float = 100, load_mult: float = 1.0, depth_mult: float = 1.0) -> dict:
    """Head-fire behaviour for one fuel bed in metric units, wind and slope aligned. For checks and docs."""
    m1, m10, m100 = dead_fuel_moisture(temp_c, rh_pct)
    r0, ir, sigma, beta, ratio = rothermel(fuel_row, load_mult, depth_mult, m1, m10, m100, live_pct / 100)
    u_mid = wind10_kmh / 1.15 * fuel_row[8] * 1000 / 0.3048 / 60  # 10 m -> 20 ft -> midflame, ft/min
    r_head, _, ecc = head_fire(r0, ir, sigma, beta, ratio, u_mid, 0.0, math.tan(math.radians(slope_deg)), 0.0)
    inten = byram_kw_m(ir, sigma, r_head)
    return {"ros_m_min": r_head * FT_PER_MIN_TO_M_PER_MIN, "intensity_kw_m": inten,
            "flame_m": flame_length_m(inten), "m1_pct": m1 * 100, "eccentricity": ecc}
