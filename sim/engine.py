"""Grid fire-spread engine: minimum travel time on a 100 m grid (Phase 4).

Fire arrival time is found with a Dijkstra-style search over a 16-neighbour stencil
(8 neighbours plus 8 "knight" moves, which keeps fire shapes from looking octagonal).
The rate of spread along each move comes from Rothermel's model with wind and slope combined into
an elliptical fire shape, evaluated with the weather of the hour in which the source cell ignites.
This is the same idea as FlamMap's minimum-travel-time method, simplified.

Interventions act through the inputs:
- firebreaks: barrier cells with a cleared width in metres. Fire cannot enter them; it can jump
  across only if the flame length at the source cell exceeds the cleared width, or by spotting.
- prescribed burns and fuel regrowth: per-cell fuel load and depth multipliers.
- backburns: extra ignitions placed at a chosen time, which then spread by the same physics.

Acceleration (optional, on in scenario runs): a fire lit from a point does not spread at its
equilibrium Rothermel rate straight away. Following McAlpine and Wakimoto (1991) as adopted in the
Canadian FBP System (Forestry Canada Fire Danger Group 1992, ST-X-3 eqs 70-72), the rate at time x
since ignition is R(x) = R_eq * (1 - exp(-a x)) with a = 0.115 per minute for point-source fires in
open fuels, so a fire reaches 90% of its equilibrium rate after about 20 minutes. Travel times use the
integrated distance D(x) = R_eq * (x + (exp(-a x) - 1) / a) (eq 71), solved exactly per move. Each
burning cell carries the ignition time of the fire that reached it; spot fires start a new
acceleration phase. Backburns are line ignitions and are treated as already at equilibrium.

Spotting is optional and stochastic (seeded): cells burning above 1,000 kW/m loft embers that
land downwind and may start new fires depending on fine fuel moisture. It is a heuristic, not a
validated ember transport model.

Everything here is SIMULATED. No fire suppression is modelled.
"""
import heapq
import math

import numba as nb
import numpy as np

from sim.rothermel import FT_PER_MIN_TO_M_PER_MIN, byram_kw_m, flame_length_m, head_fire, ros_direction, rothermel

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
def _spread(fuel, tan_slope, upslope, load_mult, depth_mult, barrier_w, fuel_tab,
            ign_r, ign_c, ign_t, ign_kind,
            wind_kmh, wind_from_deg, m1, m10, m100, mlive,
            t_max, ros_adj, cell, spotting, spot_rate, seed, offsets, via, accel):
    H, W = fuel.shape
    arrival = np.full((H, W), np.inf, dtype=np.float64)  # float64: float32 rounding breaks the stale-entry test
    intensity = np.zeros((H, W), dtype=np.float32)
    flame = np.zeros((H, W), dtype=np.float32)
    ros = np.zeros((H, W), dtype=np.float32)
    kind = np.zeros((H, W), dtype=np.int8)
    spot = np.zeros((H, W), dtype=np.bool_)
    done = np.zeros((H, W), dtype=np.bool_)
    origin = np.full((H, W), NO_ORIGIN)  # ignition time of the fire that reached each cell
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
        h = min(int(t // 60.0), nh - 1)
        fm = fuel[r, c]
        row = fuel_tab[fm]
        r0, ir, sigma, beta, ratio = rothermel(row, load_mult[r, c], depth_mult[r, c], m1[h], m10[h], m100[h], mlive)
        if r0 <= 0.0:
            continue
        u_mid = wind_kmh[h] / 1.15 * row[8] * 1000.0 / 0.3048 / 60.0
        wind_to = math.radians(wind_from_deg[h] + 180.0)
        r_head, head_az, ecc = head_fire(r0, ir, sigma, beta, ratio, u_mid, wind_to, tan_slope[r, c], upslope[r, c])
        r_head *= ros_adj
        t0 = origin[r, c]
        fac = accel_frac(t - t0, accel)  # share of the equilibrium rate reached by now
        i_head = byram_kw_m(ir, sigma, r_head * fac)
        if intensity[r, c] == 0.0:
            intensity[r, c] = i_head  # head-fire intensity at the cell (worst case)
            flame[r, c] = flame_length_m(i_head)
            ros[r, c] = r_head * fac * FT_PER_MIN_TO_M_PER_MIN

        for k in range(16):
            rk = ros_direction(r_head, head_az, ecc, az[k]) * FT_PER_MIN_TO_M_PER_MIN  # m/min
            if rk <= 1e-6:
                continue
            nr, nc = r + offsets[k, 0], c + offsets[k, 1]
            if nr < 0 or nc < 0 or nr >= H or nc >= W:
                continue
            # obstacles on the way: firebreaks (any) and natural fuel gaps (both side cells)
            blocked_w = 0.0
            gap = 0
            for v in range(2):
                vr, vc = via[k, v, 0], via[k, v, 1]
                if vr == -99:
                    continue
                pr, pc = r + vr, c + vc
                if barrier_w[pr, pc] > 0:
                    blocked_w = max(blocked_w, barrier_w[pr, pc])
                if fuel[pr, pc] == 0:
                    gap += 1
            if barrier_w[nr, nc] > 0:
                blocked_w = max(blocked_w, barrier_w[nr, nc])
            d = dist[k]
            if blocked_w > 0:
                if k >= 8:
                    continue
                # breach: flames longer than the cleared width carry fire across it
                fl = flame_length_m(byram_kw_m(ir, sigma, fac * rk / FT_PER_MIN_TO_M_PER_MIN))
                if fl <= blocked_w:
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
            elif gap == 2:
                continue
            if fuel[nr, nc] == 0 or done[nr, nc]:
                continue
            ta = accel_arrival(t, t0, d / rk, accel)
            if ta < arrival[nr, nc]:
                arrival[nr, nc] = ta
                kind[nr, nc] = src_kind
                origin[nr, nc] = t0
                heapq.heappush(heap, (ta, nr * W + nc, src_kind))

        if spotting and i_head > 1000.0 and wind_kmh[h] > 5.0:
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
                        n_spots += 1
                        heapq.heappush(heap, (ta, sr * W + sc, src_kind))

    for r in range(H):
        for c in range(W):
            if arrival[r, c] > t_max:
                arrival[r, c] = np.inf
                kind[r, c] = 0
                spot[r, c] = False
    return arrival, intensity, flame, ros, kind, spot, n_spots, edge_hit


def spread(fuel, tan_slope, upslope, fuel_tab, ignitions, weather, *, load_mult=None, depth_mult=None,
           barrier_w=None, t_max=24 * 60, ros_adj=1.0, cell=100.0, spotting=True, spot_rate=0.02, seed=1,
           accel=0.0):
    """Run one simulation.

    ignitions: list of (row, col, time_min, kind)
    weather: dict of hourly arrays: wind_kmh (10 m), wind_from_deg, m1, m10, m100 (fractions), plus mlive
    accel: point-source acceleration constant per minute (ACCEL_POINT = 0.115); 0 = spread at the
        equilibrium rate from the first minute, as in the calibration and validation replays.
    Returns dict of arrays (arrival minutes, intensity kW/m, flame m, ros m/min, kind, spot) and counters.
    """
    shape = fuel.shape
    ones = np.ones(shape, dtype=np.float32)
    ig = np.array(ignitions, dtype=np.float64).reshape(-1, 4)
    out = _spread(
        fuel.astype(np.int64), tan_slope.astype(np.float64), upslope.astype(np.float64),
        (load_mult if load_mult is not None else ones).astype(np.float64),
        (depth_mult if depth_mult is not None else ones).astype(np.float64),
        (barrier_w if barrier_w is not None else np.zeros(shape)).astype(np.float64),
        fuel_tab,
        ig[:, 0].astype(np.int64), ig[:, 1].astype(np.int64), ig[:, 2].astype(np.float64), ig[:, 3].astype(np.int64),
        np.asarray(weather["wind_kmh"], dtype=np.float64), np.asarray(weather["wind_from_deg"], dtype=np.float64),
        np.asarray(weather["m1"], dtype=np.float64), np.asarray(weather["m10"], dtype=np.float64),
        np.asarray(weather["m100"], dtype=np.float64), float(weather["mlive"]),
        float(t_max), float(ros_adj), float(cell), bool(spotting), float(spot_rate), int(seed), OFFSETS, VIA,
        float(accel),
    )
    arrival, intensity, flame, ros, kind, spot, n_spots, edge_hit = out
    return {"arrival": arrival.astype(np.float32), "intensity": intensity, "flame": flame, "ros": ros, "kind": kind, "spot": spot,
            "n_spots": int(n_spots), "edge_hit": bool(edge_hit)}


# ---------------------------------------------------------------------------
# Graph version: the same physics on any cell layout given as neighbour lists.
# Used for H3 hexagons (sim/hexgrid.py): each cell lists its neighbours with the distance and compass
# bearing to each, and up to two cells each move passes between. Columns k >= k_long are long moves
# (never cross a firebreak, blocked by any non-burnable cell between); columns k >= k_jump are used
# only to jump a firebreak.
# ---------------------------------------------------------------------------

@nb.njit(cache=True)
def _spread_graph(fuel, tan_slope, upslope, load_mult, barrier_w, fuel_tab,
                  nbr, dist, az, via, ign_i, ign_t, ign_kind,
                  wind_kmh, wind_from_deg, m1, m10, m100, mlive,
                  t_max, ros_adj, spotting, spot_rate, seed,
                  cx, cy, lookup, lx0, ly0, lres, is_edge, accel=0.0, k_long=1 << 30, k_jump=1 << 30):
    N, K = nbr.shape
    arrival = np.full(N, np.inf)
    intensity = np.zeros(N, dtype=np.float32)
    flame = np.zeros(N, dtype=np.float32)
    ros = np.zeros(N, dtype=np.float32)
    kind = np.zeros(N, dtype=np.int8)
    spot = np.zeros(N, dtype=np.bool_)
    done = np.zeros(N, dtype=np.bool_)
    origin = np.full(N, NO_ORIGIN)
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
        h = min(int(t // 60.0), nh - 1)
        row = fuel_tab[fuel[i]]
        r0, ir, sigma, beta, ratio = rothermel(row, load_mult[i], load_mult[i], m1[h], m10[h], m100[h], mlive)
        if r0 <= 0.0:
            continue
        u_mid = wind_kmh[h] / 1.15 * row[8] * 1000.0 / 0.3048 / 60.0
        wind_to = math.radians(wind_from_deg[h] + 180.0)
        r_head, head_az, ecc = head_fire(r0, ir, sigma, beta, ratio, u_mid, wind_to, tan_slope[i], upslope[i])
        r_head *= ros_adj
        t0 = origin[i]
        fac = accel_frac(t - t0, accel)
        i_head = byram_kw_m(ir, sigma, r_head * fac)
        if intensity[i] == 0.0:
            intensity[i] = i_head
            flame[i] = flame_length_m(i_head)
            ros[i] = r_head * fac * FT_PER_MIN_TO_M_PER_MIN
        for k in range(K):
            j = nbr[i, k]
            if j < 0 or done[j] or fuel[j] == 0:
                continue
            rk = ros_direction(r_head, head_az, ecc, az[i, k]) * FT_PER_MIN_TO_M_PER_MIN
            if rk <= 1e-6:
                continue
            blocked_w = barrier_w[j] if barrier_w[j] > 0 else 0.0
            gap = 0
            nvia = 0
            for v in range(2):
                p = via[i, k, v]
                if p < 0:
                    continue
                nvia += 1
                if barrier_w[p] > 0:
                    blocked_w = max(blocked_w, barrier_w[p])
                if fuel[p] == 0:
                    gap += 1
            if blocked_w > 0:
                # Cannot land in a break; can jump one break cell if flames are longer than its width.
                # Long moves (k_long <= k < k_jump) never cross a break.
                if barrier_w[j] > 0 or (k >= k_long and k < k_jump):
                    continue
                if flame_length_m(byram_kw_m(ir, sigma, fac * rk / FT_PER_MIN_TO_M_PER_MIN)) <= blocked_w:
                    continue
            elif k >= k_jump:
                continue  # jump-only move and there is no break to jump
            elif k >= k_long:
                # A long move carries the source cell's rate the whole way, so it is allowed only
                # through uniform fuel: it may not skip a non-burnable cell or a different fuel.
                if gap > 0 or fuel[j] != fuel[i]:
                    continue
                mixed = False
                for v in range(2):
                    p = via[i, k, v]
                    if p >= 0 and fuel[p] != fuel[i]:
                        mixed = True
                if mixed:
                    continue
            elif nvia > 0 and gap == nvia:
                continue  # every cell between is non-burnable
            ta = accel_arrival(t, t0, dist[i, k] / rk, accel)
            if ta < arrival[j]:
                arrival[j] = ta
                kind[j] = src_kind
                origin[j] = t0
                heapq.heappush(heap, (ta, int(j), src_kind))

        if spotting and i_head > 1000.0 and wind_kmh[h] > 5.0:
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
                        n_spots += 1
                        heapq.heappush(heap, (ta, int(s), src_kind))

    for i in range(N):
        if arrival[i] > t_max:
            arrival[i] = np.inf
            kind[i] = 0
            spot[i] = False
    return arrival, intensity, flame, ros, kind, spot, n_spots, edge_hit
