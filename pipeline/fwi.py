"""Canadian Forest Fire Weather Index (FWI) System, daily (Van Wagner 1987).

Inputs per day: noon temperature (°C), relative humidity (%), 10 m wind (km/h), 24 h rain (mm),
and the month. Standard spring start-up values are FFMC 85, DMC 6, DC 15.
Day-length factors are the standard tables for roughly 46°N, the usual choice in Europe.
"""
import math

import numpy as np

DMC_DAYLENGTH = [6.5, 7.5, 9.0, 12.8, 13.9, 13.9, 12.4, 10.9, 9.4, 8.0, 7.0, 6.0]
DC_DAYLENGTH = [-1.6, -1.6, -1.6, 0.9, 3.8, 5.8, 6.4, 5.0, 2.4, 0.4, -1.6, -1.6]


def ffmc_step(prev, t, h, w, ro):
    mo = 147.2 * (101 - prev) / (59.5 + prev)
    if ro > 0.5:
        rf = ro - 0.5
        inc = 42.5 * rf * math.exp(-100 / (251 - mo)) * (1 - math.exp(-6.93 / rf))
        if mo > 150:
            inc += 0.0015 * (mo - 150) ** 2 * rf ** 0.5
        mo = min(mo + inc, 250)
    ed = 0.942 * h ** 0.679 + 11 * math.exp((h - 100) / 10) + 0.18 * (21.1 - t) * (1 - math.exp(-0.115 * h))
    if mo > ed:
        ko = 0.424 * (1 - (h / 100) ** 1.7) + 0.0694 * w ** 0.5 * (1 - (h / 100) ** 8)
        kd = ko * 0.581 * math.exp(0.0365 * t)
        m = ed + (mo - ed) * 10 ** (-kd)
    else:
        ew = 0.618 * h ** 0.753 + 10 * math.exp((h - 100) / 10) + 0.18 * (21.1 - t) * (1 - math.exp(-0.115 * h))
        if mo < ew:
            k1 = 0.424 * (1 - ((100 - h) / 100) ** 1.7) + 0.0694 * w ** 0.5 * (1 - ((100 - h) / 100) ** 8)
            kw = k1 * 0.581 * math.exp(0.0365 * t)
            m = ew - (ew - mo) * 10 ** (-kw)
        else:
            m = mo
    return min(max(59.5 * (250 - m) / (147.2 + m), 0), 101)


def dmc_step(prev, t, h, ro, month):
    t = max(t, -1.1)
    rk = 1.894 * (t + 1.1) * (100 - h) * DMC_DAYLENGTH[month - 1] * 1e-4
    if ro > 1.5:
        re = 0.92 * ro - 1.27
        mo = 20 + math.exp(5.6348 - prev / 43.43)
        if prev <= 33:
            b = 100 / (0.5 + 0.3 * prev)
        elif prev <= 65:
            b = 14 - 1.3 * math.log(prev)
        else:
            b = 6.2 * math.log(prev) - 17.2
        mr = mo + 1000 * re / (48.77 + b * re)
        pr = max(244.72 - 43.43 * math.log(mr - 20), 0)
    else:
        pr = prev
    return max(pr + max(rk, 0), 0)


def dc_step(prev, t, ro, month):
    t = max(t, -2.8)
    pe = max((0.36 * (t + 2.8) + DC_DAYLENGTH[month - 1]) / 2, 0)
    if ro > 2.8:
        rd = 0.83 * ro - 1.27
        qr = 800 * math.exp(-prev / 400) + 3.937 * rd
        dr = max(400 * math.log(800 / qr), 0)
    else:
        dr = prev
    return dr + pe


def isi_calc(ffmc, w):
    m = 147.2 * (101 - ffmc) / (59.5 + ffmc)
    ff = 91.9 * math.exp(-0.1386 * m) * (1 + m ** 5.31 / 4.93e7)
    return 0.208 * math.exp(0.05039 * w) * ff


def bui_calc(dmc, dc):
    if dmc <= 0.4 * dc:
        b = 0.8 * dmc * dc / (dmc + 0.4 * dc) if dmc + dc > 0 else 0
    else:
        b = dmc - (1 - 0.8 * dc / (dmc + 0.4 * dc)) * (0.92 + (0.0114 * dmc) ** 1.7)
    return max(b, 0)


def fwi_calc(isi, bui):
    fd = 0.626 * bui ** 0.809 + 2 if bui <= 80 else 1000 / (25 + 108.64 * math.exp(-0.023 * bui))
    b = 0.1 * isi * fd
    return math.exp(2.72 * (0.434 * math.log(b)) ** 0.647) if b > 1 else b


def fwi_series(temp, rh, wind, rain, months, start=(85.0, 6.0, 15.0)) -> dict[str, np.ndarray]:
    """Run the FWI system over consecutive days. Missing inputs carry the previous codes forward."""
    n = len(temp)
    out = {k: np.full(n, np.nan) for k in ("ffmc", "dmc", "dc", "isi", "bui", "fwi")}
    ffmc, dmc, dc = start
    for i in range(n):
        t, h, w, ro = temp[i], rh[i], wind[i], rain[i]
        if any(v is None or (isinstance(v, float) and math.isnan(v)) for v in (t, h, w, ro)):
            continue
        h = min(max(h, 0), 100)
        ffmc = ffmc_step(ffmc, t, h, w, ro)
        dmc = dmc_step(dmc, t, h, ro, months[i])
        dc = dc_step(dc, t, ro, months[i])
        isi = isi_calc(ffmc, w)
        bui = bui_calc(dmc, dc)
        out["ffmc"][i], out["dmc"][i], out["dc"][i] = ffmc, dmc, dc
        out["isi"][i], out["bui"][i], out["fwi"][i] = isi, bui, fwi_calc(isi, bui)
    return out
