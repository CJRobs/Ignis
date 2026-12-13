# 05 The fire-spread simulator

The simulator computes when fire would reach each cell of a landscape window from one or more
ignition points. Rate of spread comes from Rothermel's (1972) surface fire model with Albini's
(1976) corrections, with wind and slope combined into an elliptical fire shape; a Dijkstra-style
minimum-travel-time search turns those rates into arrival times on H3 hexagons (the default) or a
100 m square grid. Fuel is assigned from land cover, weather can be typed in or loaded from hourly
ERA5, and everything it produces is **simulated**: a hypothetical scenario, not a forecast.

Code: `sim/fuels.py` (fuel models and mapping), `sim/rothermel.py` (physics), `sim/engine.py`
(spread on squares and on any neighbour graph), `sim/hexgrid.py` (H3 mesh), `sim/scenario.py`
(inputs, weather, fuel age, summaries), `sim/era5.py` (hourly weather), `backend/app/sim_api.py`
(API defaults).

## 1. Landscape window

A run covers a square window cut from the national 100 m grid (`scenario.make_window`):
`domain_km` wide (default 40 km; the API accepts 10 to 80), centred on the mean of the ignition
points, clipped at the edge of the national grid. Inputs per 100 m cell:

| Input | From | Label |
|---|---|---|
| Fuel model | WorldCover class through the mapping below | estimated |
| tan(slope) | `slope` layer | derived |
| Upslope direction | `aspect` + 180° | derived |
| Fuel load multiplier | Fuel age after earlier fires and prescribed burns (section 7) | estimated |
| Firebreak width | Interventions (06-interventions-and-optimisation.md) | simulated input |
| Population, built-up | WorldPop and WorldCover class 50, for the summary only | estimated / observed |

An ignition point on non-burnable land is moved to the nearest burnable cell within 5 cells (500 m),
with a note; if there is none, it is ignored, with a note.

## 2. Fuel models

There is no fuel map for Albania. Each 100 m cell's fuel model is **assigned** from its WorldCover
2021 class (`sim/fuels.py`, `LANDCOVER_TO_FUEL`):

| WorldCover class | Fuel model | Reason given in code |
|---|---|---|
| 10 Tree cover | 9, hardwood litter | Forests mostly broadleaf (oak, beech) and Mediterranean pine; surface fire carried by litter |
| 20 Shrubland | 6, dormant brush | Maquis and garrigue. Model 4 (chaparral) is the usual upper bound and is tested as an alternative |
| 30 Grassland | 1, short grass | Cured summer pasture |
| 40 Cropland | 1, short grass | Cereal stubble. Irrigated fields do not burn like this, so cropland spread is likely overstated |
| 90 Herbaceous wetland | 3, tall grass | Reed beds in coastal lagoons |
| 50 Built-up, 60 Bare, 70 Snow, 80 Water, 95 Mangroves, 100 Moss | non-burnable (0) | |

The alternative mapping `LANDCOVER_TO_FUEL_ALT` changes only shrubland, to model 4 (chaparral). It
can be chosen per run (`fuel_mapping: "alt"`) and is compared in validation (07-validation.md).

Fuel parameters are Anderson (1982) models as tabulated by Albini (1976), in the imperial units of
Rothermel's equations. The code holds models 1 to 10 (the docstring says "13 standard fuel models",
but the slash models 11 to 13 are not included; they are not needed by either mapping).

| Model | Name | 1-h | 10-h | 100-h | Live | SAV 1-h (1/ft) | SAV live (1/ft) | Depth (ft) | Moisture of extinction (%) | Wind adjustment factor |
|---|---|---|---|---|---|---|---|---|---|---|
| 1 | Short grass | 0.74 | 0 | 0 | 0 | 3500 | 1500 | 1.0 | 12 | 0.4 |
| 2 | Timber (grass and understory) | 2.00 | 1.00 | 0.50 | 0.50 | 3000 | 1500 | 1.0 | 15 | 0.3 |
| 3 | Tall grass | 3.01 | 0 | 0 | 0 | 1500 | 1500 | 2.5 | 25 | 0.4 |
| 4 | Chaparral | 5.01 | 4.01 | 2.00 | 5.01 | 2000 | 1500 | 6.0 | 20 | 0.5 |
| 5 | Brush | 1.00 | 0.50 | 0 | 2.00 | 2000 | 1500 | 2.0 | 20 | 0.4 |
| 6 | Dormant brush, hardwood slash | 1.50 | 2.50 | 2.00 | 0 | 1750 | 1500 | 2.5 | 25 | 0.4 |
| 7 | Southern rough | 1.13 | 1.87 | 1.50 | 0.37 | 1750 | 1550 | 2.5 | 40 | 0.4 |
| 8 | Closed timber litter | 1.50 | 1.00 | 2.50 | 0 | 2000 | 1500 | 0.2 | 30 | 0.2 |
| 9 | Hardwood litter | 2.92 | 0.41 | 0.15 | 0 | 2500 | 1500 | 0.2 | 25 | 0.2 |
| 10 | Timber (litter and understory) | 3.01 | 2.00 | 5.01 | 2.00 | 2000 | 1500 | 1.0 | 25 | 0.2 |

Loads are tons per acre. 10-h and 100-h surface-area-to-volume ratios are fixed at 109 and 30 per
foot. The wind adjustment factor converts 20 ft wind to midflame wind (Albini and Baughman 1979,
typical values): open fuels feel more of the wind than litter under a canopy.

Consequence worth knowing: the four models used by the default mapping (1, 3, 6, 9) have **no live
fuel**, so the live fuel moisture setting (default 90%) has no effect unless the alternative mapping
(model 4) is chosen.

## 3. Fuel moisture

**Dead fuel** (`rothermel.dead_fuel_moisture`), estimated from air temperature and relative
humidity each hour:

- 1-h moisture = the Simard (1968) equilibrium moisture content (three humidity regimes: below 10%,
  10-50%, 50% and above), floored at 2%.
- 10-h = 1-h + 1 percentage point; 100-h = 1-h + 2 points.
- Shading, time lag and drying after rain are ignored, except for the rain rule below.

**Rain rule** (`scenario.hourly_weather`): if any of the current or previous five hours had at least
1 mm of rain, dead fuel moisture is raised to at least 30% for that hour. That is above the moisture
of extinction of every fuel model used, so spread stops for those hours. Manual weather has no rain;
the rule only acts on ERA5 hourly weather.

**Live fuel**: one value for the whole run (`live_moisture_pct`, default 90%).

## 4. Rothermel surface spread

`rothermel.rothermel` computes the no-wind, no-slope spread rate R₀ for one fuel bed, following
Andrews (2018, RMRS-GTR-371). Constants: particle density 32 lb/ft³, low heat content 8,000 BTU/lb,
total mineral content 0.0555, effective mineral content 0.010.

In words:

1. Weight each fuel class by its surface area to get characteristic SAV σ and the dead and live
   shares.
2. Bulk density ρ_b = total load / depth; packing ratio β = ρ_b / 32; optimum packing ratio
   β_op = 3.348 σ^−0.8189.
3. Reaction velocity Γ from σ and β/β_op; mineral damping η_s; moisture damping η_M for dead and live
   fuel from moisture relative to the moisture of extinction (the live moisture of extinction is
   computed from the dead-to-live fine fuel ratio, as in Albini 1976).
4. Reaction intensity I_R = Γ × heat content × η_s × (net dead load × η_M,dead + net live load ×
   η_M,live).
5. Propagating flux ratio ξ, and heat sink ρ_b × ε × Q_ig from the moisture of each class.
6. R₀ = I_R ξ / (ρ_b ε Q_ig). If dead moisture reaches the moisture of extinction, R₀ = 0 and the
   cell does not carry fire.

**Fuel load multiplier.** Treatments and regrowth multiply load and depth by the same factor. Bulk
density and packing ratio are then unchanged, so R₀ scales in direct proportion to the multiplier and
fireline intensity (which multiplies I_R by the rate) scales with its square.

## 5. Wind, slope and fire shape

`rothermel.head_fire`:

- **Midflame wind** = ERA5 or typed 10 m wind ÷ 1.15 (10 m to 20 ft) × the fuel model's wind
  adjustment factor, converted to ft/min.
- **Wind limit**: midflame wind is capped at 0.9 × I_R, Rothermel's original limit.
- **Wind factor** φ_w = C U^B (β/β_op)^−E, with C, B, E from σ.
- **Slope factor** φ_s = 5.275 β^−0.3 tan²(slope).
- **Combination**: φ_w points downwind, φ_s points upslope; they are added as vectors. The head-fire
  rate is R_head = R₀ (1 + |φ|), in the direction of the vector sum.
- **Fire shape**: the effective wind speed that would give the same |φ| is converted to mph, and the
  length-to-breadth ratio is LB = 0.936 e^(0.2566 U) + 0.461 e^(−0.1548 U) − 0.397, bounded between 1
  and 8 (Anderson 1983). Eccentricity e = √(LB² − 1) / LB.
- **Rate in any direction** θ (`ros_direction`): R(θ) = R_head (1 − e) / (1 − e cos(θ − θ_head)),
  the polar form of an ellipse with the ignition at its rear focus.

**Intensity and flame length** (`byram_kw_m`, `flame_length_m`): Byram intensity
I = I_R × t_r × R with residence time t_r = 384 / σ minutes (Anderson 1969), converted to kW/m; flame
length L = 0.0775 I^0.46 metres (Byram 1959).

**Calibration factor.** Travel times use the directional rate multiplied by `ros_adj`. The API
default is the value fitted in validation, 0.5 (`data/processed/validation/calibration.json`, read by
`backend/app/sim_api.py`). It is a correction for everything the model leaves out, not physics
(07-validation.md), so it touches **only** how fast the fire travels. Intensity, flame length,
spotting, firebreak breaching and the intensity firefighters face all use the uncalibrated
Rothermel rate. Until December 2026 the factor was applied before intensity, which halved flame
lengths, so no firebreak was ever crossed and spot fires almost never started (chapter 06,
section 1). The stored ROS is the calibrated rate the fire travels at.

## 6. The spread engine

### Square grid (`engine._spread`)

The engine finds each cell's fire arrival time with a priority-queue (Dijkstra) search, the same
idea as FlamMap's minimum-travel-time method, simplified:

1. Ignition cells get their ignition time (0 for the main fire, the chosen time for backburns) and
   go into a queue ordered by time.
2. The earliest cell is taken from the queue and marked done. The hour of its arrival time selects
   the weather (wind speed and direction, dead moisture): weather index = floor(arrival minutes / 60),
   held at the last hour if the run is longer than the weather series.
3. Rothermel, wind and slope are evaluated **for that source cell**, giving R_head, its direction and
   the eccentricity. The cell's head-fire intensity, flame length and head ROS are stored.
4. For each of 16 moves (8 neighbours plus 8 "knight" moves of two cells and one, which reduce the
   octagonal look of shapes on a square grid), the rate in the move's direction is R(θ); travel time
   is distance ÷ rate. If the neighbour's arrival time would improve, it is updated and queued.
5. Repeat until the queue is empty. Cells with arrival time beyond the run length are cleared.

Details:
- Distances are cell size × the move's length (100 m, 141 m or 224 m).
- The rate over a move is the **source** cell's rate; the destination only needs to be burnable.
- **Natural fuel gaps**: a diagonal or knight move is blocked if both cells it passes between are
  non-burnable, or already burned out by the other fire (a backburn strip); a cardinal move needs
  only a burnable destination.
- **Interventions and firefighting** add rules to each move: firebreak crossing with Wilson's (1988)
  probability, backburn zones and escapes, and crew line building and holding. Chapter 06 describes
  them. Every burning cell draws one seeded random number, used for all its crossing attempts.
- There is no fixed time step. The run is event-driven, and the summary samples the arrival times
  every 10 minutes for the timeline charts.
- The stored intensity is the head-fire intensity at each cell, whatever direction the fire arrived
  from: a worst case. Flank and back intensities are lower.
- The engine is compiled with numba. docs/SIMULATION.md states a 40 × 40 km, 12-hour run takes well
  under a second (not re-measured here).
- `edge_hit` records whether the fire reached the edge of the window, which would cut it short.

### Acceleration from a point ignition

Rothermel gives an equilibrium (steady-state) rate. A fire lit from a point takes time to reach it:
the flaming front is narrow at first and has not yet built up the heat flux of a mature front.
McAlpine and Wakimoto (1991) measured this build-up in 29 wind-tunnel fires and fitted exponential
curves. The Canadian Fire Behavior Prediction (FBP) System adopted the exponential form (Forestry
Canada Fire Danger Group 1992, ST-X-3):

- eq. 70, rate at x minutes after ignition: R(x) = R_eq · (1 − e^(−a·x))
- eq. 71, head distance covered by then: D(x) = R_eq · (x + (e^(−a·x) − 1) / a)
- eq. 72, a = 0.115 per minute for point-source fires in open fuel types (FBP types C-1, O-1, S-1
  to S-3, D-1). The closed-canopy correction in eq. 72 depends on crown fraction burned, and this
  engine has no crown fire, so the open-fuel value is used everywhere.

With a = 0.115 the fire reaches 50% of its equilibrium rate after 6 minutes, 90% after 20 minutes
and 99% after 40 minutes. Far from the ignition the head runs 1/a ≈ 8.7 minutes behind an
equilibrium fire, so the effect matters most for the first hour and for small or short fires.

How the engine applies it (`accel_frac`, `accel_arrival` in `sim/engine.py`):

- Every burning cell carries the ignition time t0 of the fire that reached it. Main-fire ignitions
  start at their ignition time; **spot fires start a new build-up** when they land; **backburns** are
  line ignitions, which reach equilibrium much faster than point fires, and are treated as already
  at equilibrium (an assumption).
- A move of length d leaving at time t, with directional equilibrium rate R(θ), arrives at the time
  T that satisfies D(T − t0) − D(t − t0) = d / R(θ), the exact integral of eq. 70 along the move.
  It is solved by Newton's method from the right (D is convex and increasing, so this converges
  monotonically). Arrival is still monotonic in departure time, so the Dijkstra search stays valid.
- The intensity, flame length and ROS stored for a cell, the firebreak breach test, the spotting
  threshold and the firefighting limits all use R_eq · (1 − e^(−a·(t − t0))) at the moment the cell
  starts burning. The calibration factor multiplies only the travel times.
- The same rate fraction applies to head, flank and back, as in the FBP System.
- Scenario runs (`acceleration: true`, the default; Simulator: "Build-up from ignition") use it.
  `engine.spread` defaults to `accel=0` (equilibrium from the first minute), which the physics
  tests rely on. The validation replays pass `accel=ACCEL_POINT`, so the calibration factor is
  fitted with the same build-up the Simulator uses; `calibration.json` records the constant
  (07-validation.md). The matched-area shape test in the replays stays at equilibrium, since speed
  does not matter there.

Tests: `test_acceleration_follows_fbp_equations` checks eq. 70 (90% at 20.0 minutes), recovers t
from eq. 71 to 10⁻⁵ minutes, and checks that two half moves equal one whole move;
`test_engine_acceleration_delays_the_head_by_one_over_a` checks that on flat grass the far downwind
arrival lags the equilibrium run by 1/a within half a minute.

### Watching a run unfold

The engine returns an arrival time for every cell, so the browser can replay a run at any speed
without re-running it. After each run the Simulator rewinds to ignition and plays at 10× real time
(ten simulated minutes per real minute). Rewind and fast-forward buttons step the speed through
1×, 2×, 5×, 10×, 20×, 30×, 60×, 120×, 300×, 600× and 1200× (at 1200× a 12-hour run plays in 36 seconds).
The same controls play square and H3 hexagon runs. Newly reached cells brighten over their first five simulated minutes, and cells are
drawn as actively flaming for 45 simulated minutes after the front arrives. Both are display
choices, not physics: flaming residence time in fine fuels is seconds to minutes (Anderson 1969).

The map redraws every animation frame; the figures and charts beside it update four times a second,
which is enough to read and keeps playback smooth on slower machines. After each run the map zooms
to fit everything the fire (and its no-intervention baseline) burned, at least 2 km across.

### H3 hexagons (`sim/hexgrid.py`, `engine._spread_graph`)

The Simulator uses Uber's H3 grid at resolution 10 by default (API `grid: "hex"`): cells average
about 1.5 ha, and cell centres over Albania are about 140 m apart (measured: 138–141 m). Every
hexagon has six neighbours at the same distance.

- **Mesh**: all H3 cells covering the window, built once per window and cached. Neighbour tables come
  from H3 local IJ coordinates (every cell on one planar lattice, so a neighbour is a fixed offset and
  the whole table is a few array lookups), checked against `h3.grid_ring` on a sample of cells. About
  0.5 s for a 40 km window (94,644 cells), measured on the development machine; the earlier
  cell-by-cell build took 5.8 s.
- **Neighbours and directions**: 24 spread directions, never more than 19.6° apart (measured; 10.6°
  minimum). The square grid's 16-cell stencil leaves gaps of up to 26.6°.

  | Columns | Cells | Distance | Directions | Used for |
  |---|---|---|---|---|
  | 0–5 | ring 1, the six adjacent cells | ~140 m | 60° apart | spread |
  | 6–11 | ring 2, off-axis (between two ring-1 directions) | ~240 m | +30° from ring 1 | spread |
  | 12–23 | ring 3, off-axis | ~365–375 m | ±19.1° from ring 1 | spread, uniform fuel only |
  | 24–29 | ring 2, on-axis | ~280 m | same as ring 1 | jumping a one-cell firebreak only |

  An earlier version used all 12 ring-2 cells and described them as "18 directions about every
  20°". Six of those repeat the ring-1 directions, so there were 12 distinct directions 30° apart,
  and the repeated ones let fire skip the cell in between at the source cell's rate. They are now
  kept only for firebreak jumps.
- **Cells a move passes between** (`via`): for an off-axis ring-2 move, the two ring-1 cells it
  passes between; for ring-3 and on-axis ring-2 moves, the cells on the H3 line from the centre
  (`h3.grid_path_cells`). On a hexagonal grid, two connected chains of cells that cross must share
  a cell, so a move can never slip through a firebreak drawn as a connected chain.
- **Inputs**: each hexagon takes the fuel, slope, aspect and fuel-age values of the 100 m cell under
  its centre. Population is WorldPop per 100 m cell scaled by the hexagon's area.
- **Physics** is the same as on squares, with the same weather and calibration factor.
- **Natural fuel gaps**: an off-axis ring-2 move is blocked if both cells it passes between are
  non-burnable.
- **Long moves (ring 3)** carry the source cell's spread rate for ~370 m, so they are allowed only
  where the two cells between and the destination have the same fuel model as the source, and they
  never cross a firebreak. Without this rule, fast fuel "tunnels" through slower fuel: on the test
  scenario below the hexagon grid burned 1.46× the square grid's area, against 1.03× with it.
- **Hexagons against squares** (24-hour runs at 20.15°E 39.9°N, 38 °C, 12% humidity, no diurnal
  cycle, calibration 1.0, spotting off; measured): no wind 1,025 ha on hexagons against 999 ha on
  squares (1.03); 15 km/h wind 4,510 ha against 4,114 ha (1.10). The previous 18-neighbour mesh gave
  1.16 and 1.12. Small fires differ more, because a 1.5 ha hexagon is a coarse unit: a 6-hour
  no-wind run gave 20 ha against 12 ha.

docs/SIMULATION.md reports, as an example, 236 ha on hexagons and 276 ha on squares for the same
12-hour run. The test `test_hex_engine_matches_square_scale_and_firebreak_holds` requires the hex and
square burned areas of a 6-hour run to be within a factor of two of each other.

## 7. Fuel age after earlier fires

`scenario.build_inputs` reduces fuel where EFFIS mapped earlier fires (area > 0, before the run's
start date) in the window. For a cell last burned t years ago, load and bed depth are multiplied by

  f(t) = 1 − (1 − f₀) e^(−t/τ)

with residual f₀ = 0.10 after a wildfire. Where fires overlap, the most recent one sets t. Recovery
times τ (years, `REGROWTH_TAU_YEARS`):

| Model | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 | 9 | 10 |
|---|---|---|---|---|---|---|---|---|---|---|
| τ (years) | 0.4 | 1.5 | 0.4 | 2.5 | 2.2 | 2.2 | 2.2 | 2.0 | 2.0 | 2.5 |

So grass is back to about 93% after one year, shrub (model 6) to about 43% after one year and 77%
after three, and litter (model 9) to about 45% after one year (computed from the formula). The
shrub values follow the Mediterranean evidence that a prescribed burn in shrubland stays effective
for 2 to 4 years and barely beyond 5 (Fernandes and Botelho 2003; chapter 06, section 3). They were
3.0 years until December 2026. The others are assumptions, not fitted.
Validation excludes the replayed fire itself from this history.

## 8. Weather

### Manual mode (default)

The user sets temperature, minimum humidity, 10 m wind speed and direction, and live fuel moisture
(API defaults: 33 °C, 25%, 25 km/h from 315°, live 90%). These describe **mid-afternoon**. With the
daily cycle on (default), each hour gets a weight `day = 0.5 (1 + cos(2π (hour − 15) / 24))`, which is
1 at 15:00 and 0 at 03:00:

| Variable | Formula | At 03:00 |
|---|---|---|
| Temperature | T − 10 (1 − day) | 10 °C cooler |
| Humidity | RH + (min(2.5 RH, 90) − RH)(1 − day), capped at 100 | 2.5 times higher, at most 90% |
| Wind speed | W (0.6 + 0.4 day) | 60% of the afternoon value |
| Wind direction | constant | |

With the cycle off, the afternoon values hold all run. The default start time is 13:00 on
2024-08-01; the date sets fuel age, the hour sets where in the daily cycle the run begins.

### ERA5 hourly mode

`GET /api/sim/weather` fetches hourly ERA5 (`sim/era5.py`) for a place (rounded to 0.01°) and a past
date, from the hour of the chosen start, and the run uses those hours in sequence: temperature,
humidity, wind speed, wind direction and rain. All **estimated**: a ~25 km reanalysis cell.

In both modes wind is **uniform over the window**: there is no terrain steering of wind.

## 9. Spotting

Optional (on by default in the Simulator, off in validation) and seeded, so the same seed gives the
same result (`test_spotting_is_seeded`). It is a heuristic, not a validated ember transport model.

When a cell burns with head-fire intensity above 1,500 kW/m and the wind is above 5 km/h. That
threshold is where significant spotting begins (Alexander 2001, after Taylor and Wendel 1964 and
Hough and Albini 1978); it was 1,000 kW/m until December 2026.

| Step | Rule |
|---|---|
| Number of embers | Poisson with mean `spot_rate` × min(intensity / 1,000, 30); `spot_rate` default 0.02 |
| Distance | Lognormal, median 50 + 10 × wind (km/h) metres, log standard deviation 0.6 |
| Direction | Downwind plus a normal deviation with standard deviation 0.35 rad (about 20°) |
| Landing | Must be burnable, not a firebreak, not already burned, inside the window |
| Ignition chance | 1 / (1 + e^(0.5 (1-h moisture % − 8))): 50% at 8% moisture, lower when wetter |
| Timing | The spot fire starts 5 minutes after the source cell ignites |

Spot fires can land beyond a firebreak or a crew-built line; that is how embers breach them in the
model. The random draws come from the same seeded generator as breaching.

## 10. What a run reports

`scenario.summarise_core`, every 10 minutes and as totals: burned hectares; "active" hectares
(ignited in the last 30 minutes); people in burned cells (WorldPop); built-up hectares burned;
hectares burned by backburns; 90th percentile intensity of cells newly burned in each step; maximum
head ROS; 90th percentile intensity; maximum flame length; number of spot fires; whether the window
edge was reached; and settlements (OSM city, town, village) reached, defined as fire within about
200 m (two 100 m cells, or two H3 rings, about 150 m).

## 11. Checks against reference values

From `tests/test_phases_2_7.py`:

| Test | What it checks |
|---|---|
| `test_rothermel_matches_behaveplus` | Head-fire spread at 5 mph midflame wind, 6% dead moisture, no slope, against BehavePlus values in chains per hour: model 1 at 80 (within 20%), model 4 at 76 (within 15%), models 9 and 10 at 8.5 (within 15%) |
| `test_rothermel_physics_directions` | Drier fuel spreads faster; more wind spreads faster; model 1 does not spread above its 12% moisture of extinction |
| `test_flame_length_chaparral` | Model 4 flame length between 5 and 7.5 m (BehavePlus about 19 ft) |
| `test_engine_head_extent_matches_rothermel` | On flat uniform grass, the head fire's extent after 60 minutes matches head ROS × 60 within one cell |
| `test_engine_symmetry_and_slope` | With no wind and no slope, arrival is symmetric in four directions; on a slope, fire is faster uphill |
| `test_hex_engine_matches_square_scale_and_firebreak_holds` | Hex mesh has 30 neighbour columns (24 spread directions + 6 firebreak jumps); hex and square burned areas within a factor of two; a closed ring of 60 m breaks holds a low-intensity fire |
| `test_hex_directions_are_even_and_match_h3` | 24 distinct directions with no gap over 21°; neighbour columns match H3's own rings; each ring-3 move's two cells between form a connected H3 path |

docs/SIMULATION.md quotes, for model 4, 75.6 ch/h simulated against about 76 reference, and a flame
length of 6.0 m.

Also: `test_acceleration_follows_fbp_equations` and
`test_engine_acceleration_delays_the_head_by_one_over_a` (section 6, Acceleration).

## 12. Not modelled

Crown fire; fire-atmosphere coupling and pyroconvection; terrain-channelled wind (wind is uniform);
the tactics of suppression (firefighting is modelled only as line built and held within published
limits, chapter 06); fuel moisture from soil and drought beyond the
hourly weather (the FWI codes are not used); real fuel structure; spatial variation of weather
within the window. On squares, firebreaks are drawn at 100 m resolution.

## 13. Assumptions in one list

1. Fuel models assigned from land cover (no fuel map exists).
2. Dead fuel moisture from equilibrium moisture only, with the simple rain rule.
3. One live fuel moisture value (which has no effect under the default mapping).
4. Uniform wind over the window; diurnal cycle shape in manual mode is a fixed assumption.
5. Fuel recovery times τ and residuals (0.10 wildfire, 0.30 prescribed burn) are assumed.
6. Spotting parameters are heuristic.
7. Spread rate between cells uses the source cell only.
8. One calibration factor (0.5), fitted on squares with spotting off, is also used on hexagons,
   with spotting on and with firefighting on. It slows travel only.
9. Point-ignition build-up uses the FBP open-fuel constant a = 0.115/min for every fuel; backburns
   start at equilibrium.

## 14. Burn-probability ensembles (`sim/ensemble.py`)

A single run answers "where would this fire go if every input were exactly right". The inputs are
not right: ERA5 wind is a 25 km average that misses terrain channelling, fuel comes from a
land-cover map, the ignition point of a past fire is a guess, and the calibrated spread factor has
a measured error (chapter 07). The ensemble runs the scenario N times (20, 30 or 50 in the app,
10 to 100 through the API), each member with its inputs drawn from their uncertainty, and counts
how often each cell burns. This is the burn-probability idea behind FSim (Finney et al. 2011),
applied to one scenario rather than a season, and the input-uncertainty ensemble that Benali et al.
(2016) found covered large Iberian fires far better than single runs.

| Input | Perturbation per member (held for the whole run) | Reason |
|---|---|---|
| Wind speed | × exp(N(0, 0.25)) | ERA5 10 m wind in complex terrain is typically 20–30% out |
| Wind direction | + N(0, 20°) | Valley channelling, which ERA5 cannot resolve |
| Relative humidity | × exp(N(0, 0.15)), clipped to 3–100% | Sets dead fuel moisture |
| Spread factor | × 10^N(0, σ), σ = 0.31 | Sized from the replay validation, below |
| Ignition point | uniform within 250 m | Origins of mapped fires are unknown |
| Spotting and breaching | seed = scenario seed + 1000 × member | Spot fires and crossings are stochastic |

All members share one domain (pinned to the scenario's ignition centre), so their cells line up.
The draws are made by Latin hypercube sampling (McKay et al. 1979): each input's range is cut into
N equal-probability strata, each member takes one stratum per input, and the strata are paired at
random. Every ensemble then has balanced inputs. With plain random draws a 30-member ensemble can
easily have a median spread factor 30% off, which moves every result with it; an early version of
the validation hit exactly that (chapter 07).

**Sizing the spread-factor term.** Burned area grows roughly as factor^k, with k = 1.73 read off
the calibration curve (chapter 07). The robust spread (1.4826 × MAD) of log₁₀(simulated ÷ observed
area) over the replays at the calibrated factor, divided by k, is the factor spread that alone would
reproduce the observed area errors: σ = 0.31. A multiplier on σ was tried on 2016–2022, aiming for
80% of mapped areas inside the ensemble's 10th–90th percentile range: 0.5 covered 57%, 0.75 70%,
**1.0 82%**, 1.25 90%, 1.5 96%. So the factor carries exactly the measured spread, and the wind and
humidity terms add shape rather than much extra range. On the held-out 2023–2026 fires, 1.0 covers
84%. Chapter 07 has the full scores.

**Paired runs.** When the scenario has interventions or firefighting, each member is also run with
nothing done, with the same draws. The ensemble then reports burn probability with and without the
actions, the change between them, the paired area saved, and how often each action failed
(chapter 06, section 8).

**Outputs.** Per cell: the share of members that burned it, and the time by which half of them had
(the median arrival, missing if fewer than half burned it). Per run: burned area, edge contact and
spot fires. Summaries: the 10th, 50th and 90th percentile of burned area at every 10 minutes; for
each mapped settlement, the share of members that reached it (within ~200 m) and the median time;
and the Spearman correlation of each perturbation with burned area, as a quick sensitivity reading.

**Limits.** The perturbations are independent and constant through the run; real wind errors
change hour by hour and are correlated with humidity. Fuel type is not perturbed. The spread-factor
term is fitted to the replay record, so it inherits that record's biases: the ensemble is
calibrated for fires of 300 ha or more under suppression, and it still under-reaches the very
largest fires.

## References for this chapter (ensembles)

- McKay, M.D., Beckman, R.J., Conover, W.J. (1979). A comparison of three methods for selecting
  values of input variables in the analysis of output from a computer code. *Technometrics* 21, 239–245.
- Finney, M.A., McHugh, C.W., Grenfell, I.C., Riley, K.L., Short, K.C. (2011). A simulation of
  probabilistic wildfire risk components for the continental United States. *Stochastic
  Environmental Research and Risk Assessment* 25, 973–1000.
- Benali, A., Ervilha, A.R., Sá, A.C.L., Fernandes, P.M., Pinto, R.M.S., Trigo, R.M., Pereira, J.M.C.
  (2016). Deciphering the impact of uncertainty on the accuracy of large wildfire spread simulations.
  *Science of the Total Environment* 569–570, 73–85.

## References for this chapter (acceleration)

- McAlpine, R.S. and Wakimoto, R.H. (1991). The acceleration of fire from point source to
  equilibrium spread. *Forest Science* 37(5): 1314–1337.
- Forestry Canada Fire Danger Group (1992). *Development and structure of the Canadian Forest Fire
  Behavior Prediction System*. Information Report ST-X-3. Equations 70–72.
- Wotton, B.M., Alexander, M.E. and Taylor, S.W. (2009). *Updates and revisions to the 1992 Canadian
  Forest Fire Behavior Prediction System*. Information Report GLC-X-10.
- Anderson, H.E. (1969). *Heat transfer and fire spread*. USDA Forest Service Research Paper INT-69.
- Reference implementation checked: the `cffdrs` R package, `rate_of_spread_at_time.r` and
  `distance_at_time.r` (eqs 70–72).
