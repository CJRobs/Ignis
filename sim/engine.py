"""Grid fire-spread engine: minimum travel time on a 100 m grid (Phase 4).

Fire arrival time is found with a Dijkstra-style search over a 16-neighbour stencil
(8 neighbours plus 8 "knight" moves, which keeps fire shapes from looking octagonal).
The rate of spread along each move comes from Rothermel's model with wind and slope combined into
an elliptical fire shape, evaluated with the weather of the hour in which the source cell ignites.
This is the same idea as FlamMap's minimum-travel-time method, simplified.

Calibration factor (ros_adj) and physics: ros_adj scales how fast the fire travels, nothing else.
Fireline intensity, flame length, spotting, firebreak breaching and what firefighters can hold all
use the uncalibrated Rothermel rate. The factor corrects burned AREA against mapped fires (it absorbs
fuel-map error, unmodelled suppression and so on); it is not evidence that flames were half as long.

Interventions act through the inputs:
- firebreaks: barrier cells with a cleared width in metres. Fire cannot enter them. Each burning
  cell next to a break crosses it with Wilson's (1988) probability for the fireline intensity
  reaching the break, its width and whether woody fuel is near (sim/suppression.py), or by spotting.
- prescribed burns and fuel regrowth: per-cell fuel load and depth multipliers.
- backburns: extra ignitions placed at a chosen time, which then spread by the same physics, inside
  a held zone (zone_w > 0) between the burn line and the fire. A backburn crossing the zone's edge
  is an escape: the edge holds while intensity there is within machine reach (Alexander 2001), and
  above that it is crossed with Wilson's probability for a break of the control line's width.
- firefighting (optional): crews and dozers arrive at set times and build line against the fire
  where its intensity is within their reach (Alexander 2001: hand tools < 500 kW/m, machines
  < 2000 kW/m, < 4000 kW/m with aircraft), at published production rates (NWCG 2021). A cell where
  line is built cannot be entered while crews can hold it; if the fire there later burns beyond
  their reach, it crosses the line with Wilson's probability for a break of the line's width.
  Crews also patrol firebreaks: a breach that crews on scene could hold is held.

Acceleration (optional, on in scenario runs): a fire lit from a point does not spread at its
equilibrium Rothermel rate straight away. Following McAlpine and Wakimoto (1991) as adopted in the
Canadian FBP System (Forestry Canada Fire Danger Group 1992, ST-X-3 eqs 70-72), the rate at time x
since ignition is R(x) = R_eq * (1 - exp(-a x)) with a = 0.115 per minute for point-source fires in
open fuels, so a fire reaches 90% of its equilibrium rate after about 20 minutes. Travel times use the
integrated distance D(x) = R_eq * (x + (exp(-a x) - 1) / a) (eq 71), solved exactly per move. Each
burning cell carries the ignition time of the fire that reached it; spot fires start a new
acceleration phase. Backburns are line ignitions and are treated as already at equilibrium.

Spotting is optional and stochastic (seeded): cells burning above 1,500 kW/m, where significant
spotting begins (Alexander 2001, after Taylor and Wendel 1964 and Hough and Albini 1978), loft
embers that land downwind and may start new fires depending on fine fuel moisture. Ember counts
and distances are a heuristic, not a validated ember transport model.

All random draws (spotting, breaching) come from one seeded generator, so a run is repeatable.
Everything here is SIMULATED.
"""
import heapq
import math

import numba as nb
import numpy as np

from sim.rothermel import FT_PER_MIN_TO_M_PER_MIN, byram_kw_m, flame_length_m, head_fire, ros_direction, rothermel
from sim.suppression import (BACKBURN_HOLD_KW, BANK_MIN, WILSON_B0, WILSON_BI, WILSON_BW_OPEN, WILSON_BW_WOODY,
                             engine_arrays)

# 16-neighbour stencil (row, col); row increases southwards.
OFFSETS = np.array([
    (-1, 0), (-1, 1), (0, 1), (1, 1), (1, 0), (1, -1), (0, -1), (-1, -1),
    (-2, 1), (-1, 2), (1, 2), (2, 1), (2, -1), (1, -2), (-1, -2), (-2, -1),
], dtype=np.int64)
# Cells a move passes through on the way (up to 2), for barrier checks. -99 = unused.
_VIA = np.full((16, 2, 2), -99, dtype=np.int64)
for _k, (_dr, _dc) in enumerate(OFFSETS):
    if abs(_dr) == 1 and abs(_dc) == 1:
        _VIA[_k] = ((_dr, 0), (0, _dc))
    elif abs(_dr) == 2:
        _VIA[_k] = ((_dr // 2, 0), (_dr // 2, _dc))
    elif abs(_dc) == 2:
        _VIA[_k] = ((0, _dc // 2), (_dr, _dc // 2))
VIA = _VIA

KIND_MAIN, KIND_BACKBURN = 1, 2
# How a cell was reached (the "how" output): normally, across a firebreak, across a crew-built
# line, or by a backburn escaping its held zone.
HOW_SPREAD, HOW_BREACH, HOW_LINE_BREACH, HOW_ESCAPE = 0, 1, 2, 3
SPOT_MIN_KW = 1500.0

# Point-source acceleration constant for open fuel types, per minute (ST-X-3 eq 72).
ACCEL_POINT = 0.115
NO_ORIGIN = -1.0e12  # ignition time for fronts treated as already at equilibrium (backburns)


@nb.njit(cache=True)
def accel_frac(x, a):
    """Fraction of the equilibrium spread rate reached x minutes after ignition (ST-X-3 eq 70)."""
    if a <= 0.0 or x * a > 50.0:
        return 1.0
    if x <= 0.0:
        return 0.0
    return 1.0 - math.exp(-a * x)


@nb.njit(cache=True)
def _accel_dist(x, a):
    """Distance covered by x minutes after ignition, in units of the equilibrium rate (eq 71)."""
    if x <= 0.0:
        return 0.0
    return x + (math.exp(-a * x) - 1.0) / a


@nb.njit(cache=True)
def accel_arrival(t, t0, d_over_r, a):
    """Arrival time after a move of d_over_r equilibrium-minutes that leaves at t, for a fire lit at t0."""
    x1 = t - t0
    if a <= 0.0 or x1 * a > 50.0:
        return t + d_over_r
    x1 = max(x1, 0.0)
    target = _accel_dist(x1, a) + d_over_r
    # D(x) >= x - 1/a, so the root lies left of target + 1/a; D is convex and increasing, so Newton
    # from the right converges monotonically.
    x = target + 1.0 / a
    for _ in range(60):
        g = _accel_dist(x, a) - target
        dg = 1.0 - math.exp(-a * x)
        if dg <= 1e-12:
            break
        step = g / dg
        x -= step
        if abs(step) < 1e-7:
            break
    return t0 + max(x, x1)


@nb.njit(cache=True)
def breach_p(i_kw, width_m, fuel_model):
    """Wilson (1988) breach probability; woody fuel (not grass models 1 and 3) counts as trees near the break."""
    b = WILSON_BW_OPEN if (fuel_model == 1 or fuel_model == 3) else WILSON_BW_WOODY
    z = WILSON_B0 + WILSON_BI * i_kw - b * width_m
    if z > 30.0:
        return 1.0
    if z < -30.0:
        return 0.0
    return 1.0 / (1.0 + math.exp(-z))


@nb.njit(cache=True)
def _crews_hold(t, i_dir, sup_arr, sup_units, sup_ceil, sup_ceil_air, air_t):
    """True if firefighters on scene at time t can hold fire of this intensity at a line or break."""
    for c in range(2):
        ceil = sup_ceil_air[c] if t >= air_t else sup_ceil[c]
        if sup_units[c] > 0.0 and t >= sup_arr[c] and i_dir < ceil:
            return True
    return False


@nb.njit(cache=True)
def _build_line(t, i_dir, ci, sup_arr, sup_units, sup_ceil, sup_ceil_air, air_t, sup_rate, line_len, ready, built):
    """Try to build line across cell ci by time t. Hand crews first, then dozers. Returns class or -1.

    ready[c] is when class c finishes the work already given to it; up to BANK_MIN minutes of idle
    time can be used, so line built by t must have been started no earlier than t - BANK_MIN.
    """
    for c in range(2):
        u = sup_units[c]
        ceil = sup_ceil_air[c] if t >= air_t else sup_ceil[c]
        if u <= 0.0 or t < sup_arr[c] or i_dir >= ceil:
            continue
        rate = sup_rate[c, ci]
        if rate <= 0.0:
            continue
        start = max(ready[c], t - BANK_MIN, sup_arr[c])
        fin = start + line_len[ci] / (rate * u)
        if fin <= t:
            ready[c] = fin
            built[c] += line_len[ci]
            return c
    return -1


@nb.njit(cache=True)
def _spread(fuel, tan_slope, upslope, load_mult, depth_mult, barrier_w, zone_w, fuel_tab,
            ign_r, ign_c, ign_t, ign_kind,
            wind_kmh, wind_from_deg, m1, m10, m100, mlive,
            t_max, ros_adj, cell, spotting, spot_rate, seed, offsets, via, accel,
            sup_on, sup_arr, sup_units, sup_ceil, sup_ceil_air, air_t, sup_width, sup_rate, line_len):
    H, W = fuel.shape
    arrival = np.full((H, W), np.inf, dtype=np.float64)  # float64: float32 rounding breaks the stale-entry test
    intensity = np.zeros((H, W), dtype=np.float32)
    flame = np.zeros((H, W), dtype=np.float32)
    ros = np.zeros((H, W), dtype=np.float32)
    kind = np.zeros((H, W), dtype=np.int8)
    spot = np.zeros((H, W), dtype=np.bool_)
    how = np.zeros((H, W), dtype=np.int8)
    sup_line = np.zeros((H, W), dtype=np.float32)  # width of crew-built line in the cell, m
    done = np.zeros((H, W), dtype=np.bool_)
    origin = np.full((H, W), NO_ORIGIN)  # ignition time of the fire that reached each cell
    ready = sup_arr.copy()
    built = np.zeros(2)
    held = np.zeros(2, dtype=np.int64)  # crossings stopped: [firebreak patrolled, crew line held]
    np.random.seed(seed)
    nh = wind_kmh.shape[0]
    n_spots = 0
    edge_hit = False

    heap = [(0.0, 0, 0)]
    heap.pop()
    for i in range(ign_r.shape[0]):
        r, c = ign_r[i], ign_c[i]
        if 0 <= r < H and 0 <= c < W and fuel[r, c] > 0 and barrier_w[r, c] <= 0 and ign_t[i] < arrival[r, c]:
            arrival[r, c] = ign_t[i]
            kind[r, c] = ign_kind[i]
            origin[r, c] = ign_t[i] if ign_kind[i] != KIND_BACKBURN else NO_ORIGIN
            heapq.heappush(heap, (float(ign_t[i]), r * W + c, int(ign_kind[i])))

    dist = np.empty(16)
    az = np.empty(16)
    for k in range(16):
        dist[k] = cell * math.hypot(offsets[k, 0], offsets[k, 1])
        az[k] = math.atan2(offsets[k, 1], -offsets[k, 0])

    while len(heap) > 0:
        t, idx, src_kind = heapq.heappop(heap)
        r, c = idx // W, idx % W
        if done[r, c] or t > arrival[r, c] + 1e-6:
            continue
        done[r, c] = True
        if t > t_max:
            continue
        if r == 0 or c == 0 or r == H - 1 or c == W - 1:
            edge_hit = True
        u_cell = np.random.random()  # one draw per burning cell for every crossing it attempts
        h = min(int(t // 60.0), nh - 1)
        fm = fuel[r, c]
        row = fuel_tab[fm]
        r0, ir, sigma, beta, ratio = rothermel(row, load_mult[r, c], depth_mult[r, c], m1[h], m10[h], m100[h], mlive)
        if r0 <= 0.0:
            continue
        u_mid = wind_kmh[h] / 1.15 * row[8] * 1000.0 / 0.3048 / 60.0
        wind_to = math.radians(wind_from_deg[h] + 180.0)
        r_head, head_az, ecc = head_fire(r0, ir, sigma, beta, ratio, u_mid, wind_to, tan_slope[r, c], upslope[r, c])
        t0 = origin[r, c]
        fac = accel_frac(t - t0, accel)  # share of the equilibrium rate reached by now
        i_head = byram_kw_m(ir, sigma, r_head * fac)  # physical (uncalibrated) intensity
        if intensity[r, c] == 0.0:
            intensity[r, c] = i_head  # head-fire intensity at the cell (worst case)
            flame[r, c] = flame_length_m(i_head)
            ros[r, c] = r_head * ros_adj * fac * FT_PER_MIN_TO_M_PER_MIN
        in_zone = src_kind == KIND_BACKBURN and zone_w[r, c] > 0
        attack = sup_on and src_kind == KIND_MAIN

        for k in range(16):
            rk_ft = ros_direction(r_head, head_az, ecc, az[k])  # physical rate along the move, ft/min
            if rk_ft * FT_PER_MIN_TO_M_PER_MIN <= 1e-6:
                continue
            nr, nc = r + offsets[k, 0], c + offsets[k, 1]
            if nr < 0 or nc < 0 or nr >= H or nc >= W:
                continue
            # obstacles on the way: firebreaks (any) and natural fuel gaps (both side cells)
            blocked_w = 0.0
            gap = 0
            lined = 0
            for v in range(2):
                vr, vc = via[k, v, 0], via[k, v, 1]
                if vr == -99:
                    continue
                pr, pc = r + vr, c + vc
                if barrier_w[pr, pc] > 0:
                    blocked_w = max(blocked_w, barrier_w[pr, pc])
                if fuel[pr, pc] == 0 or (done[pr, pc] and kind[pr, pc] != src_kind):
                    gap += 1  # no fuel, or already burned out by the other fire (backburn strip)
                if sup_line[pr, pc] > 0:
                    lined += 1
            if attack and lined > 0 and (k >= 8 or lined == 2):
                continue  # a move may not skip over a crew-built line
            if barrier_w[nr, nc] > 0:
                blocked_w = max(blocked_w, barrier_w[nr, nc])
            d = dist[k]
            i_dir = byram_kw_m(ir, sigma, fac * rk_ft)  # intensity of the fire moving this way
            mode = HOW_SPREAD
            if blocked_w > 0:
                if k >= 8:
                    continue
                if u_cell >= breach_p(i_dir, blocked_w, fm):
                    continue
                if attack and _crews_hold(t, i_dir, sup_arr, sup_units, sup_ceil, sup_ceil_air, air_t):
                    held[0] += 1
                    continue
                jumped = False
                for step in range(1, 6):
                    nr2, nc2 = r + offsets[k, 0] * step, c + offsets[k, 1] * step
                    if nr2 < 0 or nc2 < 0 or nr2 >= H or nc2 >= W:
                        break
                    if barrier_w[nr2, nc2] <= 0:
                        nr, nc, d, jumped = nr2, nc2, dist[k] * step, True
                        break
                if not jumped:
                    continue
                mode = HOW_BREACH
            elif gap == 2:
                continue
            if fuel[nr, nc] == 0 or done[nr, nc]:
                continue
            if in_zone and zone_w[nr, nc] <= 0:
                # backburn reaching the edge of its held zone
                if i_dir < BACKBURN_HOLD_KW or u_cell >= breach_p(i_dir, zone_w[r, c], fm):
                    continue
                mode = HOW_ESCAPE
            if attack:
                ci = nr * W + nc
                if sup_line[nr, nc] > 0:
                    if _crews_hold(t, i_dir, sup_arr, sup_units, sup_ceil, sup_ceil_air, air_t):
                        held[1] += 1
                        continue
                    if u_cell >= breach_p(i_dir, sup_line[nr, nc], fm):
                        continue
                    mode = HOW_LINE_BREACH
                elif arrival[nr, nc] == np.inf:
                    cls = _build_line(t, i_dir, ci, sup_arr, sup_units, sup_ceil, sup_ceil_air, air_t,
                                      sup_rate, line_len, ready, built)
                    if cls >= 0:
                        sup_line[nr, nc] = sup_width[cls]
                        continue
            ta = accel_arrival(t, t0, d / (rk_ft * FT_PER_MIN_TO_M_PER_MIN * ros_adj), accel)
            if ta < arrival[nr, nc]:
                arrival[nr, nc] = ta
                kind[nr, nc] = src_kind
                origin[nr, nc] = t0
                how[nr, nc] = mode
                heapq.heappush(heap, (ta, nr * W + nc, src_kind))

        if spotting and i_head > SPOT_MIN_KW and wind_kmh[h] > 5.0:
            lam = spot_rate * min(i_head / 1000.0, 30.0)
            n = np.random.poisson(lam)
            for _ in range(n):
                d_med = 50.0 + 10.0 * wind_kmh[h]
                dd = math.exp(math.log(d_med) + 0.6 * np.random.standard_normal())
                a = wind_to + 0.35 * np.random.standard_normal()
                sr = r - int(round(dd * math.cos(a) / cell))
                sc = c + int(round(dd * math.sin(a) / cell))
                if sr < 0 or sc < 0 or sr >= H or sc >= W:
                    continue
                if fuel[sr, sc] == 0 or barrier_w[sr, sc] > 0 or done[sr, sc]:
                    continue
                p_ign = 1.0 / (1.0 + math.exp(0.5 * (m1[h] * 100.0 - 8.0)))
                if np.random.random() < p_ign:
                    ta = t + 5.0
                    if ta < arrival[sr, sc]:
                        arrival[sr, sc] = ta
                        kind[sr, sc] = src_kind
                        origin[sr, sc] = ta  # a spot fire starts its own acceleration
                        spot[sr, sc] = True
                        how[sr, sc] = HOW_SPREAD
                        n_spots += 1
                        heapq.heappush(heap, (ta, sr * W + sc, src_kind))

    for r in range(H):
        for c in range(W):
            if arrival[r, c] > t_max:
                arrival[r, c] = np.inf
                kind[r, c] = 0
                spot[r, c] = False
                how[r, c] = 0
    return arrival, intensity, flame, ros, kind, spot, how, sup_line, n_spots, edge_hit, held, built


def _sup_args(sup):
    return (bool(sup["on"]), sup["arr"].astype(np.float64), sup["units"].astype(np.float64),
            sup["ceil"].astype(np.float64), sup["ceil_air"].astype(np.float64), float(sup["air_t"]),
            sup["width"].astype(np.float64), np.ascontiguousarray(sup["rate"], dtype=np.float64),
            np.ascontiguousarray(sup["line_len"], dtype=np.float64))


def _result(arrival, intensity, flame, ros, kind, spot, how, sup_line, n_spots, edge_hit, held, built):
    burned = np.isfinite(arrival)
    return {"arrival": arrival.astype(np.float32), "intensity": intensity, "flame": flame, "ros": ros, "kind": kind,
            "spot": spot, "how": how, "sup_line": sup_line, "n_spots": int(n_spots), "edge_hit": bool(edge_hit),
            "breach_cells": int(((how == HOW_BREACH) & burned).sum()),
            "line_breach_cells": int(((how == HOW_LINE_BREACH) & burned).sum()),
            "escape_cells": int(((how == HOW_ESCAPE) & burned).sum()),
            "break_patrol_held": int(held[0]), "line_held": int(held[1]),
            "line_m": [round(float(built[0])), round(float(built[1]))]}


def spread(fuel, tan_slope, upslope, fuel_tab, ignitions, weather, *, load_mult=None, depth_mult=None,
           barrier_w=None, zone_w=None, t_max=24 * 60, ros_adj=1.0, cell=100.0, spotting=True, spot_rate=0.02, seed=1,
           accel=0.0, suppression=None):
    """Run one simulation.

    ignitions: list of (row, col, time_min, kind)
    weather: dict of hourly arrays: wind_kmh (10 m), wind_from_deg, m1, m10, m100 (fractions), plus mlive
    accel: point-source acceleration constant per minute (ACCEL_POINT = 0.115); 0 = spread at the
        equilibrium rate from the first minute.
    zone_w: per cell, the control-line width holding a backburn inside its zone (0 outside any zone).
    suppression: firefighting spec (sim/suppression.py DEFAULT_RESPONSE keys plus "enabled"), or None.
    Returns dict of arrays (arrival minutes, intensity kW/m, flame m, ros m/min, kind, spot, how,
    sup_line) and counters.
    """
    shape = fuel.shape
    ones = np.ones(shape, dtype=np.float32)
    ig = np.array(ignitions, dtype=np.float64).reshape(-1, 4)
    sup = engine_arrays(suppression, np.asarray(fuel), np.asarray(tan_slope), float(cell))
    out = _spread(
        fuel.astype(np.int64), tan_slope.astype(np.float64), upslope.astype(np.float64),
        (load_mult if load_mult is not None else ones).astype(np.float64),
        (depth_mult if depth_mult is not None else ones).astype(np.float64),
        (barrier_w if barrier_w is not None else np.zeros(shape)).astype(np.float64),
        (zone_w if zone_w is not None else np.zeros(shape)).astype(np.float64),
        fuel_tab,
        ig[:, 0].astype(np.int64), ig[:, 1].astype(np.int64), ig[:, 2].astype(np.float64), ig[:, 3].astype(np.int64),
        np.asarray(weather["wind_kmh"], dtype=np.float64), np.asarray(weather["wind_from_deg"], dtype=np.float64),
        np.asarray(weather["m1"], dtype=np.float64), np.asarray(weather["m10"], dtype=np.float64),
        np.asarray(weather["m100"], dtype=np.float64), float(weather["mlive"]),
        float(t_max), float(ros_adj), float(cell), bool(spotting), float(spot_rate), int(seed), OFFSETS, VIA,
        float(accel), *_sup_args(sup),
    )
    return _result(*out)


# ---------------------------------------------------------------------------
# Graph version: the same physics on any cell layout given as neighbour lists.
# Used for H3 hexagons (sim/hexgrid.py): each cell lists its neighbours with the distance and compass
# bearing to each, and up to two cells each move passes between. Columns k >= k_long are long moves
# (never cross a firebreak, blocked by any non-burnable cell between); columns k >= k_jump are used
# only to jump a firebreak.
# ---------------------------------------------------------------------------

@nb.njit(cache=True)
def _spread_graph(fuel, tan_slope, upslope, load_mult, barrier_w, zone_w, fuel_tab,
                  nbr, dist, az, via, ign_i, ign_t, ign_kind,
                  wind_kmh, wind_from_deg, m1, m10, m100, mlive,
                  t_max, ros_adj, spotting, spot_rate, seed,
                  cx, cy, lookup, lx0, ly0, lres, is_edge, accel, k_long, k_jump,
                  sup_on, sup_arr, sup_units, sup_ceil, sup_ceil_air, air_t, sup_width, sup_rate, line_len):
    N, K = nbr.shape
    arrival = np.full(N, np.inf)
    intensity = np.zeros(N, dtype=np.float32)
    flame = np.zeros(N, dtype=np.float32)
    ros = np.zeros(N, dtype=np.float32)
    kind = np.zeros(N, dtype=np.int8)
    spot = np.zeros(N, dtype=np.bool_)
    how = np.zeros(N, dtype=np.int8)
    sup_line = np.zeros(N, dtype=np.float32)
    done = np.zeros(N, dtype=np.bool_)
    origin = np.full(N, NO_ORIGIN)
    ready = sup_arr.copy()
    built = np.zeros(2)
    held = np.zeros(2, dtype=np.int64)
    np.random.seed(seed)
    nh = wind_kmh.shape[0]
    LH, LW = lookup.shape
    n_spots = 0
    edge_hit = False
    heap = [(0.0, 0, 0)]
    heap.pop()
    for j in range(ign_i.shape[0]):
        i = ign_i[j]
        if i >= 0 and fuel[i] > 0 and barrier_w[i] <= 0 and ign_t[j] < arrival[i]:
            arrival[i] = ign_t[j]
            kind[i] = ign_kind[j]
            origin[i] = ign_t[j] if ign_kind[j] != KIND_BACKBURN else NO_ORIGIN
            heapq.heappush(heap, (float(ign_t[j]), int(i), int(ign_kind[j])))

    while len(heap) > 0:
        t, i, src_kind = heapq.heappop(heap)
        if done[i] or t > arrival[i] + 1e-6:
            continue
        done[i] = True
        if t > t_max:
            continue
        if is_edge[i]:
            edge_hit = True
        u_cell = np.random.random()
        h = min(int(t // 60.0), nh - 1)
        fm = fuel[i]
        row = fuel_tab[fm]
        r0, ir, sigma, beta, ratio = rothermel(row, load_mult[i], load_mult[i], m1[h], m10[h], m100[h], mlive)
        if r0 <= 0.0:
            continue
        u_mid = wind_kmh[h] / 1.15 * row[8] * 1000.0 / 0.3048 / 60.0
        wind_to = math.radians(wind_from_deg[h] + 180.0)
        r_head, head_az, ecc = head_fire(r0, ir, sigma, beta, ratio, u_mid, wind_to, tan_slope[i], upslope[i])
        t0 = origin[i]
        fac = accel_frac(t - t0, accel)
        i_head = byram_kw_m(ir, sigma, r_head * fac)
        if intensity[i] == 0.0:
            intensity[i] = i_head
            flame[i] = flame_length_m(i_head)
            ros[i] = r_head * ros_adj * fac * FT_PER_MIN_TO_M_PER_MIN
        in_zone = src_kind == KIND_BACKBURN and zone_w[i] > 0
        attack = sup_on and src_kind == KIND_MAIN
        for k in range(K):
            j = nbr[i, k]
            if j < 0 or done[j] or fuel[j] == 0:
                continue
            rk_ft = ros_direction(r_head, head_az, ecc, az[i, k])
            if rk_ft * FT_PER_MIN_TO_M_PER_MIN <= 1e-6:
                continue
            blocked_w = barrier_w[j] if barrier_w[j] > 0 else 0.0
            gap = 0
            nvia = 0
            lined = 0
            for v in range(2):
                p = via[i, k, v]
                if p < 0:
                    continue
                nvia += 1
                if barrier_w[p] > 0:
                    blocked_w = max(blocked_w, barrier_w[p])
                if fuel[p] == 0 or (done[p] and kind[p] != src_kind):
                    gap += 1  # no fuel, or already burned out by the other fire (backburn strip)
                if sup_line[p] > 0:
                    lined += 1
            if attack and lined > 0 and lined == nvia:
                continue  # a move may not pass between crew-built line cells
            i_dir = byram_kw_m(ir, sigma, fac * rk_ft)
            mode = HOW_SPREAD
            if blocked_w > 0:
                # Cannot land in a break; can jump one break cell. Long moves (k_long <= k < k_jump)
                # never cross a break.
                if barrier_w[j] > 0 or (k >= k_long and k < k_jump):
                    continue
                if u_cell >= breach_p(i_dir, blocked_w, fm):
                    continue
                if attack and _crews_hold(t, i_dir, sup_arr, sup_units, sup_ceil, sup_ceil_air, air_t):
                    held[0] += 1
                    continue
                mode = HOW_BREACH
            elif k >= k_jump:
                continue  # jump-only move and there is no break to jump
            elif k >= k_long:
                # A long move carries the source cell's rate the whole way, so it is allowed only
                # through uniform fuel: it may not skip a non-burnable cell or a different fuel.
                if gap > 0 or fuel[j] != fm:
                    continue
                mixed = False
                for v in range(2):
                    p = via[i, k, v]
                    if p >= 0 and (fuel[p] != fm or sup_line[p] > 0 or (in_zone and zone_w[p] <= 0)):
                        mixed = True
                if mixed:
                    continue
            elif nvia > 0 and gap == nvia:
                continue  # every cell between is non-burnable
            if in_zone and zone_w[j] <= 0:
                if i_dir < BACKBURN_HOLD_KW or u_cell >= breach_p(i_dir, zone_w[i], fm):
                    continue
                mode = HOW_ESCAPE
            if attack:
                if sup_line[j] > 0:
                    if _crews_hold(t, i_dir, sup_arr, sup_units, sup_ceil, sup_ceil_air, air_t):
                        held[1] += 1
                        continue
                    if u_cell >= breach_p(i_dir, sup_line[j], fm):
                        continue
                    mode = HOW_LINE_BREACH
                elif arrival[j] == np.inf:
                    cls = _build_line(t, i_dir, j, sup_arr, sup_units, sup_ceil, sup_ceil_air, air_t,
                                      sup_rate, line_len, ready, built)
                    if cls >= 0:
                        sup_line[j] = sup_width[cls]
                        continue
            ta = accel_arrival(t, t0, dist[i, k] / (rk_ft * FT_PER_MIN_TO_M_PER_MIN * ros_adj), accel)
            if ta < arrival[j]:
                arrival[j] = ta
                kind[j] = src_kind
                origin[j] = t0
                how[j] = mode
                heapq.heappush(heap, (ta, int(j), src_kind))

        if spotting and i_head > SPOT_MIN_KW and wind_kmh[h] > 5.0:
            n = np.random.poisson(spot_rate * min(i_head / 1000.0, 30.0))
            for _ in range(n):
                dd = math.exp(math.log(50.0 + 10.0 * wind_kmh[h]) + 0.6 * np.random.standard_normal())
                a = wind_to + 0.35 * np.random.standard_normal()
                x = cx[i] + dd * math.sin(a)
                y = cy[i] + dd * math.cos(a)
                lc = int((x - lx0) / lres)
                lr = int((ly0 - y) / lres)
                if lr < 0 or lc < 0 or lr >= LH or lc >= LW:
                    continue
                s = lookup[lr, lc]
                if s < 0 or fuel[s] == 0 or barrier_w[s] > 0 or done[s]:
                    continue
                if np.random.random() < 1.0 / (1.0 + math.exp(0.5 * (m1[h] * 100.0 - 8.0))):
                    ta = t + 5.0
                    if ta < arrival[s]:
                        arrival[s] = ta
                        kind[s] = src_kind
                        origin[s] = ta
                        spot[s] = True
                        how[s] = HOW_SPREAD
                        n_spots += 1
                        heapq.heappush(heap, (ta, int(s), src_kind))

    for i in range(N):
        if arrival[i] > t_max:
            arrival[i] = np.inf
            kind[i] = 0
            spot[i] = False
            how[i] = 0
    return arrival, intensity, flame, ros, kind, spot, how, sup_line, n_spots, edge_hit, held, built


def spread_graph(m: dict, fuel, tan_slope, upslope, load, barrier_w, zone_w, fuel_tab, ign, weather, *, t_max,
                 ros_adj=1.0, spotting=True, spot_rate=0.02, seed=1, accel=0.0, k_long=1 << 30, k_jump=1 << 30,
                 suppression=None, line_len=None):
    """Graph-engine wrapper: m is a mesh dict (sim/hexgrid.mesh); ign = (cell index, time, kind) arrays."""
    w = weather
    sup = engine_arrays(suppression, np.asarray(fuel), np.asarray(tan_slope),
                        line_len if line_len is not None else 100.0)
    out = _spread_graph(
        fuel, tan_slope, upslope, load, barrier_w, zone_w, fuel_tab,
        m["nbr"], m["dist"], m["az"], m["via"], *ign,
        np.asarray(w["wind_kmh"], float), np.asarray(w["wind_from_deg"], float), np.asarray(w["m1"], float),
        np.asarray(w["m10"], float), np.asarray(w["m100"], float), float(w["mlive"]),
        float(t_max), float(ros_adj), bool(spotting), float(spot_rate), int(seed),
        m["cx"], m["cy"], m["lookup"], m["lx0"], m["ly0"], m["lres"], m["is_edge"],
        float(accel), int(k_long), int(k_jump), *_sup_args(sup),
    )
    return _result(*out)
