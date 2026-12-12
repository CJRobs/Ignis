"""Run the simulator on Uber's H3 hexagonal grid instead of 100 m squares.

Why hexagons: every H3 cell has six neighbours at the same distance, so fire spreading on a
hexagonal mesh shows less directional bias than on squares (where diagonal neighbours are further
away). Cells also have a stable global ID, which makes results easy to join with other H3 data.

Resolution 10 is used: average cell area 1.5 ha, edge about 66 m (a 100 m square is 1 ha).
Each cell takes the landscape value (fuel, slope, aspect, fuel age) of the 100 m grid cell under
its centre, so the hex run inherits the same inputs and assumptions. Spread uses 24 directions:
the 6 adjacent cells, the 6 off-axis ring-2 cells and the 12 off-axis ring-3 cells, never more than
19.1 degrees apart (the square grid's 16-cell stencil leaves gaps up to 26.6 degrees). Cell centres
are about 140 m apart at resolution 10.

Firebreaks on hexagons: a cell touched by the line becomes a break. Fire can jump a break one cell
thick when flames are longer than its cleared width, using the straight two-cell moves kept for that
purpose only (the square grid allows thicker jumps). Ring-3 moves never cross a break.
"""
from __future__ import annotations

import functools
import math

import h3
import numpy as np
from shapely.geometry import LineString, Point, Polygon

from sim import scenario as sc
from sim.engine import KIND_BACKBURN, KIND_MAIN, _spread_graph
from sim.fuels import fuel_table

RES = 10


# Move classes in the neighbour table (columns of nbr / via), see _move_templates.
K_LONG = 12  # columns 12-23: ring-3 moves (no firebreak crossing; any non-burnable cell between blocks)
K_JUMP = 24  # columns 24-29: straight ring-2 moves, used only to jump a firebreak one cell thick


def _move_templates(anchor: str):
    """Neighbour offsets in H3 local IJ coordinates, and the cells each move passes between.

    Columns:
      0-5    ring 1: the six adjacent cells (60 degrees apart)
      6-11   ring 2, off-axis: the cells between two ring-1 directions (30 degrees from them)
      12-23  ring 3, off-axis: 19.1 and 40.9 degrees from the ring-1 directions
      24-29  ring 2, on-axis: same directions as ring 1, two cells away (firebreak jumps only)
    Together the first 24 give spread directions no more than 19.1 degrees apart (every 15 degrees on
    average). On-axis ring-2 and ring-3 cells are left out of normal spread: they repeat ring-1
    directions and would let fire skip the cell in between at the source cell's rate.
    """
    ai, aj = h3.cell_to_local_ij(anchor, anchor)

    def off(c):
        i, j = h3.cell_to_local_ij(anchor, c)
        return i - ai, j - aj

    unit = [off(c) for c in h3.grid_ring(anchor, 1)]
    on_axis = lambda o, k: any(o == (k * u[0], k * u[1]) for u in unit)  # noqa: E731
    r2 = [c for c in h3.grid_ring(anchor, 2)]
    r2_off = [c for c in r2 if not on_axis(off(c), 2)]
    r2_on = [c for c in r2 if on_axis(off(c), 2)]
    r3_off = [c for c in h3.grid_ring(anchor, 3) if not on_axis(off(c), 3)]
    ring1 = set(h3.grid_ring(anchor, 1))
    offsets, vias = [], []
    for c in h3.grid_ring(anchor, 1):
        offsets.append(off(c)); vias.append([])
    for c in r2_off:  # passes between the two ring-1 cells it touches
        offsets.append(off(c)); vias.append([off(m) for m in ring1.intersection(h3.grid_ring(c, 1))])
    for c in r3_off:  # the two cells on the hex line from the centre
        offsets.append(off(c)); vias.append([off(m) for m in h3.grid_path_cells(anchor, c)[1:-1]])
    for c in r2_on:  # jumps the ring-1 cell in the middle
        offsets.append(off(c)); vias.append([off(m) for m in h3.grid_path_cells(anchor, c)[1:-1]])
    assert len(offsets) == 30 and all(len(v) <= 2 for v in vias)
    return np.array(offsets), vias


@functools.lru_cache(maxsize=4)
def mesh(row0: int, col0: int, height: int, width: int):
    """H3 cells covering a landscape window, with neighbour tables. Cached per window."""
    meta, transform, layers = sc.landscape()
    from rasterio.transform import Affine

    wt = transform * Affine.translation(col0, row0)
    x0, y1 = wt * (0, 0)
    x1, y0 = wt * (width, height)
    corners = [sc.TO_WGS84.transform(x, y) for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))]
    poly = h3.LatLngPoly([(lat, lon) for lon, lat in corners])
    cells = list(h3.polygon_to_cells(poly, RES))
    index = {c: i for i, c in enumerate(cells)}
    N = len(cells)
    lat = np.empty(N)
    lon = np.empty(N)
    for i, c in enumerate(cells):
        lat[i], lon[i] = h3.cell_to_latlng(c)
    cx, cy = sc.TO_METRIC.transform(lon, lat)
    cx, cy = np.asarray(cx), np.asarray(cy)

    # Neighbour tables from H3 local IJ coordinates: every cell's position on one planar lattice,
    # so a neighbour is a fixed offset away and the whole table is a few array lookups.
    anchor = cells[N // 2]
    offsets, vias = _move_templates(anchor)
    K = len(offsets)
    ij = np.array([h3.cell_to_local_ij(anchor, c) for c in cells], dtype=np.int64)
    pad = 4
    lo = ij.min(axis=0) - pad
    table = np.full(tuple(ij.max(axis=0) - lo + pad + 1), -1, dtype=np.int64)
    table[ij[:, 0] - lo[0], ij[:, 1] - lo[1]] = np.arange(N)

    def at(o):
        return table[ij[:, 0] + o[0] - lo[0], ij[:, 1] + o[1] - lo[1]]

    nbr = np.stack([at(o) for o in offsets], axis=1)
    via = np.full((N, K, 2), -1, dtype=np.int64)
    for k, vs in enumerate(vias):
        for v, o in enumerate(vs):
            via[:, k, v] = at(o)
    via[nbr < 0] = -1
    is_edge = (nbr[:, :6] < 0).any(axis=1)
    # Check the lattice against H3 itself (it would differ near a pentagon or an icosahedron edge).
    for i in range(0, N, max(1, N // 500)):
        if {cells[j] for j in nbr[i, :6] if j >= 0} != {n for n in h3.grid_ring(cells[i], 1) if n in index}:
            raise RuntimeError("H3 local IJ lattice is not regular over this window")

    valid = nbr >= 0
    jj = np.where(valid, nbr, 0)
    dx, dy = cx[jj] - cx[:, None], cy[jj] - cy[:, None]
    dist = np.where(valid, np.hypot(dx, dy), 1.0)
    az = np.where(valid, np.arctan2(dx, dy), 0.0)

    # Window grid cell -> hex index, for spotting and for locating points quickly.
    rows, cols = np.mgrid[0:height, 0:width]
    gx, gy = wt * (cols + 0.5, rows + 0.5)
    glon, glat = sc.TO_WGS84.transform(gx.ravel(), gy.ravel())
    lookup = np.array([index.get(h3.latlng_to_cell(la, lo_, RES), -1) for la, lo_ in zip(glat, glon)],
                      dtype=np.int64).reshape(height, width)
    # Landscape window cell under each hex centre.
    inv = ~wt
    gc, gr = inv * (cx, cy)
    r = np.clip(np.floor(gr).astype(int), 0, height - 1)
    q = np.clip(np.floor(gc).astype(int), 0, width - 1)
    area_m2 = np.array([h3.cell_area(c, "m^2") for c in cells])
    return {"cells": cells, "index": index, "cx": cx, "cy": cy, "nbr": nbr, "via": via, "dist": dist, "az": az,
            "is_edge": is_edge, "lookup": lookup, "rc": (r, q), "area_m2": area_m2,
            "lx0": float(x0), "ly0": float(y1), "lres": float(transform.a)}


def _cells_along(line_metric: LineString, index: dict, step: float = 15.0) -> set[int]:
    n = max(2, int(line_metric.length / step) + 1)
    out = set()
    for d in np.linspace(0, line_metric.length, n):
        p = line_metric.interpolate(d)
        lon, lat = sc.TO_WGS84.transform(p.x, p.y)
        j = index.get(h3.latlng_to_cell(lat, lon, RES), -1)
        if j >= 0:
            out.add(j)
    return out


def build_hex_inputs(scn: dict):
    sq = sc.build_inputs({**scn, "interventions": []})  # landscape, fuel age, weather, ignitions
    win = sq["win"]
    m = mesh(win.row0, win.col0, win.height, win.width)
    r, q = m["rc"]
    fuel = sq["fuel"][r, q].astype(np.int64)
    load = sq["load"][r, q].astype(np.float64)
    tan_slope = sq["tan_slope"][r, q].astype(np.float64)
    upslope = sq["upslope"][r, q].astype(np.float64)
    lc = sq["lc"][r, q]
    # WorldPop is people per 100 m cell; scale to the hexagon's area.
    pop = sq["population"][r, q] * (m["area_m2"] / (win.transform.a ** 2))
    barrier = np.zeros(len(fuel))
    treated = np.zeros(len(fuel), dtype=bool)
    ign_i, ign_t, ign_k = [], [], []
    for rr, cc, t, k in sq["ignitions"]:
        j = m["lookup"][rr, cc]
        if j >= 0:
            ign_i.append(j); ign_t.append(t); ign_k.append(k)
    ign_xy = [sc.TO_METRIC.transform(p["lon"], p["lat"]) for p in scn["ignitions"]]
    fx, fy = np.mean([p[0] for p in ign_xy]), np.mean([p[1] for p in ign_xy])
    for iv in scn.get("interventions", []):
        if iv["type"] == "firebreak":
            for j in _cells_along(LineString(sc._to_metric(iv["line"])), m["index"]):
                barrier[j] = max(barrier[j], float(iv.get("width_m", 20)))
        elif iv["type"] == "prescribed_burn":
            ring = [(lat, lon) for lon, lat in iv["polygon"]]
            cells = h3.polygon_to_cells(h3.LatLngPoly(ring), RES)
            idx = np.array([m["index"][c] for c in cells if c in m["index"]], dtype=int)
            if idx.size:
                f = sc.regrowth(fuel[idx], np.full(idx.size, float(iv.get("years_since", 1)), dtype=np.float32), sc.RESIDUAL_PRESCRIBED)
                load[idx] = np.minimum(load[idx], f)
                treated[idx] = True
        elif iv["type"] == "backburn":
            line = LineString(sc._to_metric(iv["line"]))
            for j in _cells_along(line, m["index"]):
                ign_i.append(j); ign_t.append(float(iv.get("start_min", 60))); ign_k.append(KIND_BACKBURN)
            cw = float(iv.get("control_width_m", 8))
            if cw > 0:
                off = 120.0  # about two hexagon widths, on the side away from the fire
                left, right = line.offset_curve(off), line.offset_curve(-off)
                away = left if left.distance(Point(fx, fy)) > right.distance(Point(fx, fy)) else right
                for j in _cells_along(away, m["index"]):
                    barrier[j] = max(barrier[j], cw)
    return dict(sq=sq, m=m, fuel=fuel, load=load, tan_slope=tan_slope, upslope=upslope, lc=lc, pop=pop,
                barrier=barrier, treated=treated, ign=(np.array(ign_i, dtype=np.int64), np.array(ign_t, dtype=np.float64),
                                                      np.array(ign_k, dtype=np.int64)))


def run(scn: dict):
    hx = build_hex_inputs(scn)
    m, w = hx["m"], hx["sq"]["weather"]
    hours = int(scn.get("hours", 12))
    out = _spread_graph(
        hx["fuel"], hx["tan_slope"], hx["upslope"], hx["load"], hx["barrier"], fuel_table(),
        m["nbr"], m["dist"], m["az"], m["via"], *hx["ign"],
        np.asarray(w["wind_kmh"], float), np.asarray(w["wind_from_deg"], float), np.asarray(w["m1"], float),
        np.asarray(w["m10"], float), np.asarray(w["m100"], float), float(w["mlive"]),
        float(hours * 60), float(scn.get("ros_adj", 1.0)), bool(scn.get("spotting", True)),
        float(scn.get("spot_rate", 0.02)), int(scn.get("seed", 1)),
        m["cx"], m["cy"], m["lookup"], m["lx0"], m["ly0"], m["lres"], m["is_edge"],
        sc.accel_constant(scn), K_LONG, K_JUMP,
    )
    arrival, intensity, flame, ros, kind, spot, n_spots, edge = out
    res = {"arrival": arrival.astype(np.float32), "intensity": intensity, "flame": flame, "ros": ros,
           "kind": kind, "spot": spot, "n_spots": int(n_spots), "edge_hit": bool(edge)}
    summary = summarise(res, hx, hours)
    return res, hx, summary


def summarise(res, hx, hours):
    m = hx["m"]

    def reached(px, py):
        lon, lat = sc.TO_WGS84.transform(px, py)
        c = h3.latlng_to_cell(lat, lon, RES)
        ids = [m["index"].get(n, -1) for n in h3.grid_disk(c, 2)]  # within ~150 m
        t = [res["arrival"][j] for j in ids if j >= 0]
        return float(min(t)) if t else math.inf

    built = hx["lc"] == 50
    return sc.summarise_core(res, hx["pop"], built, m["area_m2"] / 1e4, hours, hx["sq"]["win"], reached, hx["sq"]["notes"])


def payload(res, hx) -> dict:
    """Only cells that burned or carry an intervention: what the map needs to draw."""
    m = hx["m"]
    burned = np.isfinite(res["arrival"])
    keep = np.nonzero(burned | (hx["barrier"] > 0) | hx["treated"])[0]
    kind = res["kind"].astype(np.uint8)
    kind[res["spot"]] |= 4
    return {
        "h3_res": RES,
        "cells": [m["cells"][i] for i in keep],
        "arrival": np.where(burned[keep], res["arrival"][keep], -1).round(2).tolist(),
        "intensity": res["intensity"][keep].round(0).tolist(),
        "kind": kind[keep].tolist(),
        "barrier": ((hx["barrier"][keep] > 0).astype(np.uint8) | (hx["treated"][keep].astype(np.uint8) << 1)).tolist(),
    }
