# 06 Interventions and optimisation

The Simulator supports three interventions: firebreaks (a cleared strip that fire crosses only if
its flames are longer than the strip is wide, or by spotting), prescribed burns (an area where fuel
was reduced in advance and is regrowing) and backburns (fires lit along a line at a chosen time).
Every run with interventions is compared with the same fire without them, and two searches rank
firebreak positions and backburn lighting times by rerunning the simulator. All results are
**simulated**, and only as good as the simulator.

Code: `sim/scenario.py` (`build_inputs`, `regrowth`), `sim/engine.py` (barrier rules),
`sim/hexgrid.py` (hexagon versions), `sim/optimise.py` (searches), `backend/app/sim_api.py`
(`/api/sim/run`, `/api/sim/optimise/firebreak`, `/api/sim/optimise/backburn`).

## Summary

| Intervention | Input | How it acts in the model | Default |
|---|---|---|---|
| Firebreak | A line and a cleared width in metres | Cells on the line become barriers. Fire cannot burn in them; it crosses only if the flame length from the source cell, in the direction of the move, is longer than the width, or by spotting | 20 m |
| Prescribed burn | A polygon and years since treatment | Fuel load and bed depth multiplied by the regrowth curve starting from 30% | 1 year since treatment |
| Backburn | A line, a lighting time, a control-line width | Ignitions along the line at the lighting time, spreading by the same physics; a held control line on the side away from the fire | lit at 60 min; control line 8 m |

## Firebreaks

**Drawing.** On squares, the line is rasterised onto the window with `all_touched=True`, so every
100 m cell the line touches becomes a barrier carrying the stated width. If breaks overlap, the
larger width is kept. On hexagons, points are sampled every 15 m along the line and each H3 cell they
fall in becomes a barrier.

**Crossing rules on squares** (`engine._spread`). For each move from a burning cell:
1. If the destination or a cell the move passes between is a barrier, the move is checked against the
   widest of those barriers.
2. Knight moves (two cells and one) never cross a barrier.
3. For the eight one-cell moves, the flame length is computed from the source cell's rate **in that
   direction** (so flanks have shorter flames than the head). If it is not longer than the width, the
   move is blocked.
4. If it is longer, the fire jumps along the same direction to the first non-barrier cell, looking up
   to five cells ahead, so a break up to four cells thick can be crossed. Travel time uses the full
   distance.

**Crossing rules on hexagons** (`engine._spread_graph`): fire can never land in a break cell; a
ring-2 move can pass over a one-cell break if the directional flame length exceeds the width (the
six on-axis ring-2 moves exist only for this). Ring-3 moves never cross a break. A hex
break two or more cells thick cannot be crossed except by spotting.

**Spotting** can land beyond a break (but not on it), which is how embers breach breaks.

Note that on a 100 m grid a break drawn as 20 m wide still removes a whole row of 100 m cells from
burning, while the crossing test uses the stated 20 m. The tests check both sides of the rule: grass
flames (about 1.5 m) do not cross a 30 m break, and do cross a 0.5 m one
(`test_firebreak_blocks_or_is_breached_by_flame_length`).

## Prescribed burns

The polygon is rasterised with cells whose centre falls inside (squares) or by H3 polygon fill
(hexagons). In those cells the load multiplier becomes

  f(t) = 1 − (1 − 0.30) e^(−t/τ)

where t is the years since treatment (default 1) and τ the fuel model's recovery time (05-spread-simulator.md,
section 7). If the cell's fuel was already reduced more by an earlier wildfire, the
lower value is kept. Since load and depth fall together, spread rate falls in proportion and
intensity with its square.

docs/SIMULATION.md says fuel "drops to 30%". That is the value at t = 0. At the default of one year
the multiplier is about 0.94 for grass (model 1), 0.50 for shrub (model 6) and 0.58 for litter
(model 9), computed from the formula. `test_prescribed_burn_and_regrowth` checks the curve starts at
0.30, grows with time, exceeds 0.95 after ten years, recovers faster for grass than shrub, and that a
treated strip reduces burned area.

## Backburns

1. Every cell touched by the line becomes an ignition at `start_min` (default 60 minutes after the
   main ignition), marked as backburn so its area is reported separately.
2. If `control_width_m` > 0 (default 8 m), a held control line (a road or dozer line) is added as a
   barrier of that width, parallel to the backburn line and offset 150 m on squares (1.5 cells) or
   120 m on hexagons, on the side further from the main ignition point. This stops the backburn
   running away from the fire unless its flames exceed the control-line width.
3. The backburn spreads with the same physics and weather as the main fire. Where it burns first,
   the main fire finds no fuel.

The trade-off the model reproduces: lit too late, the main fire arrives first; in strong wind the
backburn itself can be intense enough to cross its control line. `test_backburn_consumes_fuel_ahead_of_the_fire`
checks that a backburn line burns more than 100 cells and stops the main fire
before the line.

## The baseline comparison

`POST /api/sim/run` (with `compare=true`, the default) runs the scenario twice when it has
interventions: once as given, and once with the interventions removed, with the same weather, fuel,
window, calibration factor and random seed. Any difference between the two is therefore caused by the
interventions within the model (with spotting on, the random draws can still fall differently once
the fire's path changes).

The response also gives a **deadline** for each intervention: the earliest time the unchecked fire
reaches the intervention's cells. A firebreak or backburn that would only be ready after that time is
too late.

## Firebreak placement search

`optimise.suggest_firebreaks` (`POST /api/sim/optimise/firebreak`). It always runs on the 100 m square
grid, whatever grid the user chose.

1. **Baseline run** of the scenario. If it burns less than 5 ha, the search stops.
2. **Main spread axis**: from the first ignition to the centre of the cells in the last quarter of
   arrival times (arrival ≥ 75th percentile). The reach is the furthest burned cell along that axis.
3. **Candidates**: straight breaks of `length_km` (default 2 km) perpendicular to the axis, at 7
   distances evenly spaced from 15% to 85% of the reach, each at 3 lateral offsets (−0.5, 0, +0.5
   of the half-length): 21 candidates.
4. **Feasibility**: building takes `length_km ÷ build_rate_km_h` (defaults 2 km at 0.5 km/h, so 240
   minutes). Crews are assumed to start at ignition. A candidate is feasible if the unchecked fire
   never reaches its cells, or first reaches any of them after the build time.
5. **Evaluation**: each feasible candidate is added (width `width_m`, default 20 m) and the scenario
   rerun.
6. **Ranking** by percentage reduction against the baseline in the chosen objective: burned hectares
   (default) or people in burned cells. Infeasible candidates are listed after the ranked ones.

This is an exhaustive check of a small fixed set of candidates, not a continuous optimisation, and
each candidate is judged on one run with one seed.

## Backburn timing search

`optimise.backburn_timing` (`POST /api/sim/optimise/backburn`, given the index of a backburn in the
scenario):

1. Rerun the scenario with that backburn lit at 0, 30, 60, ... minutes up to the run length.
2. Record total burned hectares (including the backburn's own area), backburn hectares and people in
   burned cells for each time.
3. Run once more without that backburn (other interventions kept) as the reference.
4. Report the time with the smallest total burned area as "best".

It runs on the scenario's grid (hexagons by default).

## How to use the results

- Rankings say which options work best **inside the model**, not on a real fire. The simulator's
  absolute spread is right only to within about a factor of two, and it does not beat a wind
  ellipse at predicting shape (07-validation.md).
- Suppression is not modelled, so "the fire reaches the break" means an unopposed fire.
- Spotting is random. docs/ROADMAP.md lists averaging rankings over several seeds as a next step;
  the current searches use one seed.
- Relative comparisons (break A against break B, early against late lighting) are the intended use.
