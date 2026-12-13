# 06 Interventions, firefighting and optimisation

The Simulator supports three interventions and one response:
- **firebreaks**: a cleared strip, crossed with a published probability;
- **prescribed burns**: an area where fuel was reduced in advance and is regrowing;
- **backburns**: fire lit along a line and held inside a zone towards the main fire;
- **firefighting**: hand crews, dozers and aircraft that build and hold line where the fire is
  within their reach.

Every run with interventions or firefighting is compared with the same fire with nothing done. A
burn-probability ensemble repeats that comparison under uncertain weather (section 8). Two searches
rank firebreak positions and backburn lighting times by rerunning the simulator. All results are
**simulated**, and only as good as the simulator.

Each rule below comes from a published study, or is marked as an assumption. The studies are listed
at the end of the chapter.

Code:
- `sim/suppression.py`: the published constants and line production rates;
- `sim/engine.py`: the crossing, holding and line-building rules, in both engines;
- `sim/scenario.py`: `build_inputs`, `regrowth` and `backburn_zone`;
- `sim/hexgrid.py`: the hexagon versions;
- `sim/ensemble.py`: paired ensembles;
- `sim/optimise.py`: the searches;
- `backend/app/sim_api.py`: the endpoints.

## Summary

| Action | Input | How it acts in the model | Source | Default |
|---|---|---|---|---|
| Firebreak | A line and a cleared width (m) | Fire cannot burn in break cells. Each burning cell next to a break crosses it with Wilson's breach probability for the intensity reaching the break, the width and whether woody fuel is near | Wilson 1988 | 20 m |
| Prescribed burn | A polygon and years since treatment | Fuel load and bed depth start at 30% and regrow, recovering over 2 to 5 years in shrub | Fernandes and Botelho 2003 | 1 year |
| Backburn | A line, a lighting time, a control-line width | Ignitions along the line at the lighting time. The burn may spread only in a zone between the line and the fire; crossing out of it is an escape | Alexander 2001 (holding limit), Wilson 1988 | lit at 60 min; 8 m |
| Firefighting | Hand crews, dozers, aircraft and their arrival times | Crews build line where the fire's intensity is within their reach, at published production rates. They hold line and firebreaks while it stays within reach | Alexander 2001; NWCG 2021 | off; 2 crews at 45 min, 1 dozer at 90 min |

## 1. The calibration factor no longer touches fire behaviour

The spread factor fitted to mapped fires (`ros_adj`, 0.5; chapter 07) slows how fast the fire
travels. Until this version it was applied to the Rothermel rate **before** intensity was computed.
That halved fireline intensity, flame length and the chance of spotting. As a result, no
firebreak was ever breached and no spot fire started in typical Albanian summer weather.

The factor exists to match burned **area**. It absorbs fuel-map error, unmodelled suppression and
other gaps; it is not evidence that flames were half as long. So now:

- travel times use `rate × ros_adj`;
- fireline intensity (Byram 1959), flame length, spotting, breaching and the intensity firefighters
  face all use the uncalibrated Rothermel rate;
- the stored spread rate (m/min) is the calibrated one, because that is the rate the fire moves at
  in the run.

The calibration replays have no barriers and no spotting, so this change does not alter them
(`test_calibration_factor_slows_spread_but_not_flames`).

## 2. Firebreaks: Wilson's breach model

**The model.** Wilson (1988) burned 113 experimental grass fires against firebreaks in the Northern
Territory of Australia. The breaks were 1.5 to 15 m wide; the fires ran at 70 to 17,000 kW/m. He fitted
a logistic regression for the probability that a fire crosses a break:

  P(breach) = 1 / (1 + exp(−(1.36 + 0.00036 I − b W)))

- I is the fireline intensity reaching the break, in kW/m.
- W is the break width, in m.
- b = 0.99 when no trees or shrubs stand within 20 m of the break, and 0.38 when they do. Trees near a
  break loft embers and burning debris across it.

The coefficients are as reproduced in eq. 1 of the Camp Williams fuel treatment study (Fire 5(3):78,
2022). Two checks against the published nomogram:
- a 5,000 kW/m grass fire crosses a 1 m break about 90% of the time (the formula gives 0.897);
- a 1,000 kW/m grass fire crosses a 6 m break about 1.4% of the time.

**How it is applied** (`engine.breach_p`, both engines):
1. Every burning cell draws one random number u from the run's seeded generator.
2. For each move that meets a break, the intensity is the fire's intensity **in the direction of
   that move**. Head moves are hot and flank moves cool, so most crossings happen at the head.
3. The move crosses if u < P(breach). The "trees within 20 m" switch is set by the burning cell's
   fuel: grass models 1 and 3 use b = 0.99, and every woody model uses 0.38.
4. Drawing u once per cell means a cell's head and flank moves share one roll. The cell crosses with
   the probability of its likeliest move; this avoids counting one stretch of break several times.

**Geometry.** Squares: cells the line touches become barriers. Knight moves never cross a break. A
crossing one-cell move jumps along its direction to the first non-barrier cell, up to five cells
ahead. Hexagons: fire never lands in a break cell. A straight two-cell move can pass over a break one
cell thick, and ring-3 moves never cross. A hex break two or more cells thick is crossed only by
spotting.

**Spotting** lands beyond a break, which is the other way breaks fail. Cells burning above
1,500 kW/m loft embers; Alexander (2001) puts the onset of significant spotting at 1,500 to
2,000 kW/m. The ember counts and distances remain a heuristic.

**Limits.**
- Wilson's fires were in grass. Applying them to shrub and forest edges is an extrapolation, and so
  are widths over 15 m.
- Each move is treated as one trial. Wilson's trials were plots of a fixed length, so a long break
  gets more trials than any of his plots did.

Tests: `test_wilson_breach_model_matches_published_values`,
`test_narrow_breaks_are_breached_more_often_than_wide`, `test_same_seed_same_breaches`,
`test_firebreak_blocks_wide_and_is_breached_narrow`.

## 3. Prescribed burns

The polygon is rasterised with cells whose centre falls inside (squares), or by H3 polygon fill
(hexagons). In those cells the load and depth multiplier becomes

  f(t) = 1 − (1 − 0.30) e^(−t/τ)

where t is the years since treatment. If an earlier wildfire left the cell's fuel lower, the lower
value is kept. Load and depth fall together, so the fuel bed keeps its packing and Rothermel's spread
rate falls roughly in proportion to load.

**Recovery times τ.** Grass (models 1 and 3) recovers within a season (τ = 0.4 years). Mediterranean
shrub (model 6, and 4 for the chaparral alternative) uses τ = 2.2 and 2.5 years. This follows the
evidence that prescribed burning in shrubland stays effective for 2 to 4 years (Fernandes and
Botelho 2003). A Portuguese shrubland study found the mitigation effect barely lasts beyond 5 years
(Fire Ecology 2023). With τ = 2.2 the fuel is back to 72% of normal after 2 years, 89% after 4 and
93% after 5. Litter (model 9) uses τ = 2.0. The 30% left just after a burn is an assumption.

**Why a treated patch often changes little on its own.** A fire that meets a treated area slows
down inside it, then flanks round it. Much of a treatment's value is that lower intensity lets crews
hold the fire there (Agee and Skinner 2005). In southern California, Syphard, Keeley and Brennan
(2011) found that firefighting activity was consistently important to whether fuel breaks stopped
large fires. With firefighting switched on, the model reproduces this: in a treated cell the fire's
intensity can drop below the crews' limit, so line gets built there.

`test_prescribed_burn_and_regrowth` checks four things:
- the curve starts at 0.30;
- it grows with time and exceeds 0.95 after ten years;
- grass recovers faster than shrub;
- a treated strip reduces burned area.

## 4. Backburns

1. Every cell touched by the line becomes an ignition at `start_min` (default 60 minutes after the
   main ignition). These cells are marked as backburn, so their area is reported separately. Line
   ignitions start at their full spread rate, with no build-up.
2. **The held zone** (`scenario.backburn_zone`). A backburn is lit to burn towards the fire, with
   crews holding its other edges. Its zone is a one-sided buffer of the line on the fire's side,
   reaching to within one cell of the main ignition, plus the line itself. Beyond the line's ends and
   on the far side of the line lie outside the zone.
3. **Escapes.** Backburn fire inside its zone may spread only within it. A move out of the zone is
   held if the backburn's intensity in that direction is below 2,000 kW/m. That is the limit of
   machinery and engines in Alexander's (2000) table: holding forces are part of lighting a
   backburn. Above the limit, the move crosses with Wilson's probability for a break of
   `control_width_m`. Fire that has escaped spreads freely. Backburn area outside the zone is
   reported as `backburn_escape_ha`. With `control_width_m` = 0, the burn is unheld and has no zone.
4. **Burned ground stops fire.** A cell already burned out by the other fire counts as a fuel gap for
   multi-cell moves: knight moves on squares, and ring-2 and ring-3 moves on hexagons. Without this
   the main fire could hop over a backburn strip one or two cells wide. Within a single fire nothing
   changes, so the calibration is unaffected.

The trade-offs the model reproduces:
- lit too late, the main fire arrives first;
- lit too short, the fire runs round its ends;
- in strong wind the backburn's own head can cross its control line;
- the backburn adds burned area of its own.

The ensemble (section 8) shows how often each happens.

Tests: `test_backburn_consumes_fuel_ahead_of_the_fire`,
`test_held_backburn_stays_in_its_zone_and_stops_the_fire`, `test_burned_strip_is_a_gap_for_multi_cell_moves`.

## 5. Firefighting

**What firefighters can hold.** Alexander (2001) gives fireline intensity classes for fire control,
in Table 1 of NZ Fire Service Commission Research Report 21, after Alexander and De Groot (1988)
and Alexander and Lanoville (1989). They are the same classes the Simulator's map legend uses:

| Intensity (kW/m) | Who can control the fire |
|---|---|
| below 500 | ground crews with hand tools, at the head and flanks |
| 500 to 2,000 | water under pressure and heavy machinery (dozers) |
| 2,000 to 4,000 | only with helicopters and airtankers dropping retardant |
| above 4,000 | very difficult if not impossible to control |

The model uses these as hard limits:
- hand crews hold fire below 500 kW/m;
- dozers hold fire below 2,000 kW/m;
- dozers hold fire below 4,000 kW/m once aircraft are on scene;
- nobody holds fire above 4,000 kW/m.

**How fast line is built.** The rates come from the NWCG Fireline Production Rate Tables (NWCG Fuels
Management Committee, July 2021; formerly in the Incident Management Field Guide, PMS 210). One chain
is 20.1168 m.

| Resource | Rate used | Source row |
|---|---|---|
| Hand crew (20 people, Type II, direct attack) | 10 ch/h in grass (models 1 to 3), 7 ch/h in shrub and timber | Sustained 20-person crew rates (San Dimas Technology and Development Center 2011) |
| Dozer (Type III, single pass, uphill) | Lower end of each published range by fuel group and slope class: grass 55 / 30 / 8 / 0 ch/h at 0–25 / 26–40 / 41–55 / 56–74% slope; models 6 and 9: 35 / 15 / 0 / 0; model 4: 20 / 10 / 0 / 0; steeper than 74%: none | Dozer fireline construction rates |

The lower end of each dozer range is used because published rates are maxima under good
conditions. A crew of 20 therefore builds about 200 m of line an hour in grass and 140 m in shrub.
A dozer builds about 1.1 km an hour on flat grass and nothing on slopes over 55% in shrub.

**How it is applied** (`engine._build_line`, both engines). Crews work only against the main fire,
from their arrival time. When a burning cell's move would carry fire into a cell that nothing has
threatened yet:
1. If a resource class on scene can hold the fire's intensity in that direction, and it has the
   time, it builds line across the target cell. Hand crews go first, then dozers. The fire does not
   enter the cell.
2. The work costs `line length ÷ (rate × number of units)` minutes. Line length is 100 m per square
   and the square root of the cell area (about 120 m) per hexagon. Each class has a clock: line
   built by time t must have started no earlier than t − 30 minutes. A crew cannot bank a morning
   of idle time and then build kilometres of line at once.
3. A cell with line in it holds while crews on scene can hold the fire meeting it. If that fire is
   beyond their reach (a run in the afternoon wind, say), it crosses with Wilson's probability for
   a break of the line's width: 1 m for hand line and 4 m for dozer line (assumed widths).
4. Multi-cell moves may not skip over line cells.
5. **Crews use firebreaks.** A firebreak crossing that crews on scene could hold is held. Syphard,
   Keeley and Brennan (2011) found that whether fuel breaks stopped large fires depended
   consistently on firefighting activity.
6. Spot fires are attacked like any other part of the main fire. Spotting can still land beyond a
   line.

**What it leaves out.**
- Crews are not moved, rested or prioritised by what is at risk, and never retreat.
- Engines and water are folded into the dozer class.
- Aircraft only raise the holding limit; their drops are not modelled one by one.
- Night-time production is the same as day-time.

Tests:
- `test_production_rates_follow_nwcg_tables`;
- `test_firefighting_builds_line_and_reduces_area`, which also checks that zero resources, or
  resources arriving after the run, change nothing;
- `test_crews_cannot_hold_intense_fire`.

## 6. Firefighting against past fires: a check, not a calibration

`validation/replay.py` also replays every mapped fire of 300 ha or more with firefighting on: the
assumed typical response of two hand crews at 45 minutes, one dozer at 90, and no aircraft. At the
calibrated factor the modelled response holds the fires to a **median 5% of the area they really
burned** (all 173 fires). Even at a spread factor of 1.4 it is 36%.

No factor is fitted from this, for two reasons:
- Every replayed fire escaped initial attack; that is why it grew past 300 ha. The fires that crews
  did contain are not in the sample, so a factor fitted here would be biased.
- The record does not say which resources reached each fire, or when.

What the check does say:
- Either the real response to these fires was smaller or later than assumed, or the published
  production rates and holding limits are optimistic for Albanian terrain and access. The replays
  cannot tell which.
- **Firefighting results in the Simulator are optimistic.** Read them as "what this response could
  achieve if it worked as the handbooks say", and compare options with each other rather than
  trusting the absolute area.

The same spread factor (0.5) is used with firefighting on and off. On these escaped fires the
historical response evidently did not stop spread. So the factor mostly reflects fuel and model
error rather than suppression, and modelled firefighting is best read as resources on top of what
those fires met.

## 7. The baseline comparison

`POST /api/sim/run` (with `compare=true`, the default) runs the scenario twice when it has
interventions or firefighting: once as given, and once with nothing done. The second run has no
interventions and no firefighting, but the same weather, fuel, window, calibration factor and random
seed. Within the model, the difference between the two is caused by the actions. Once the fire's
path changes, the random draws for spotting and breaching can fall differently.

The response also gives a **deadline** for each intervention: the earliest time the unchecked fire
reaches the intervention's cells. A firebreak or backburn that would only be ready after that time is
too late.

The single-run panel reports:
- whether firebreaks held, and at how many points they were crossed;
- whether the backburn escaped, and how much it burned outside its zone;
- how much line crews built, and whether the fire crossed it;
- whether the fire stopped spreading before the end of the run.

## 8. Paired ensembles: how often does it work?

One run is one roll of the dice. Breaching, escapes and holding all depend on intensity, which
depends on weather the inputs do not pin down. With interventions or firefighting in the scenario,
`sim/ensemble.py` runs each ensemble member twice: as planned, and with nothing done. Both runs use
the same draws of wind, humidity, spread factor, ignition point and seed. Comparing a member with its
own twin removes the weather noise from the difference; this is the method of common random numbers.

It reports:
- **burn probability with and without the actions**, and the change between them (a map);
- **area saved**: the median and 10th to 90th percentiles of the paired difference, in hectares and
  percent;
- **the share of members made better or worse** by more than half a hectare. A backburn can make
  things worse, by burning area itself or by escaping;
- **how often each action failed**: firebreak crossed, backburn escaped, crew line crossed, and the
  median line built;
- **settlements**: the chance each is reached, with and without the actions.

Example: a wind-driven grass and shrub fire, 30 km/h, 20% humidity, 12 hours, on hexagons. The
actions sit 1.5 km downwind; 12 members each.
- A 6 m firebreak saved a median 71% of the area and was crossed in 8% of members.
- A held backburn saved a median 8%. It made 75% of members better and 25% worse, and escaped in 17%.
- The default firefighting response saved a median 15% (10th to 90th percentile: 6% to 70%).

Test: `test_paired_ensemble_reports_the_effect_of_actions`.

## 9. Firebreak placement search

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

This is an exhaustive check of a small fixed set of candidates, not a continuous optimisation. Each
candidate is judged on one run with one seed. Since breaching is now random, check the chosen break
with a burn-probability ensemble.

## 10. Backburn timing search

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
  absolute spread is right only to within about a factor of two, and it does not beat a wind ellipse
  at predicting shape (07-validation.md).
- Firefighting results are optimistic (section 6).
- Breaching, escapes and spotting are random. Judge an action by its paired ensemble, not one run.
- Relative comparisons are the intended use: break A against break B, early against late lighting,
  two crews against four.

## References

- Agee, J.K., Skinner, C.N. (2005). Basic principles of forest fuel reduction treatments. Forest
  Ecology and Management 211, 83–96.
- Alexander, M.E. (2001). Fire behaviour as a factor in forest and rural fire suppression. Forest
  Research Bulletin 197, Forest Research, Rotorua; New Zealand Fire Service Commission Research
  Report 21 (November 2001). Table 1 is after Alexander and De Groot (1988) and Alexander and
  Lanoville (1989); the spotting onset of 1,500 to 2,000 kW/m is after Taylor and Wendel (1964) and
  Hough and Albini (1978).
- Byram, G.M. (1959). Combustion of forest fuels. In: Davis, K.P. (ed.), Forest Fire: Control and Use.
  McGraw-Hill, New York, 61–89.
- Fernandes, P.M., Botelho, H.S. (2003). A review of prescribed burning effectiveness in fire hazard
  reduction. International Journal of Wildland Fire 12, 117–128.
- NWCG Fuels Management Committee (2021). Fireline Production Rate Tables (memorandum of 26 July
  2021; tables formerly in the Wildland Fire Incident Management Field Guide, PMS 210). National
  Wildfire Coordinating Group.
- Syphard, A.D., Keeley, J.E., Brennan, T.J. (2011). Comparing the role of fuel breaks across
  southern California national forests. Forest Ecology and Management 261, 2038–2048.
- Wilson, A.A.G. (1988). Width of firebreak that is necessary to stop grass fires: some field
  experiments. Canadian Journal of Forest Research 18, 682–687. Coefficients as reproduced in:
  The application of fire behavior modeling to fuel treatment assessments at Army Garrison Camp
  Williams, Utah. Fire 5(3), 78 (2022), eq. 1.
- Portuguese shrubland prescribed-burning longevity study: Fire Ecology (2023), article
  s42408-023-00233-z.
- Zong, X., Wang, X., Coogan, S.C.P., Flannigan, M.D. (2026). Effectiveness of firebreaks: a review. Fire
  Ecology 22, 17. (Background reading for the firebreak rules.)
