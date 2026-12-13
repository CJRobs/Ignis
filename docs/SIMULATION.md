# Fire-spread simulator

Everything the simulator produces is **simulated**: a hypothetical scenario for planning and
learning. It is not a forecast of a real fire and must not be used for operational decisions.

## What it models

| Part | Method | Source |
|---|---|---|
| Surface spread rate and intensity | Rothermel (1972) with Albini (1976) corrections | `sim/rothermel.py` |
| Wind and slope | Combined as vectors (Rothermel), elliptical fire shape (Anderson 1983) | `sim/rothermel.py` |
| Spread over the landscape | Minimum travel time on a 100 m grid, 16-neighbour stencil (Dijkstra) | `sim/engine.py` |
| Changing weather | Spread rates use the weather of the hour in which each cell ignites | `sim/engine.py` |
| Build-up from ignition | A point ignition accelerates to its equilibrium rate: R(t) = R_eq·(1 − e^(−0.115·t)), t in minutes; 90% after 20 min. Spot fires start their own build-up; backburns start at full rate | McAlpine & Wakimoto (1991); Canadian FBP ST-X-3 eqs 70–72; `sim/engine.py` |
| Fuel | Anderson (1982) fuel models assigned from ESA WorldCover 2021 (see below) | `sim/fuels.py` |
| Dead fuel moisture | Simard (1968) equilibrium moisture from temperature and humidity; 10-h = 1-h + 1%, 100-h = 1-h + 2% | `sim/rothermel.py` |
| Fuel age | Earlier EFFIS fires reduce fuel, which regrows: f(t) = 1 − (1 − f0)·e^(−t/τ) | `sim/scenario.py` |
| Spotting | Optional, seeded: cells above 1,000 kW/m loft embers downwind (lognormal distance); ignition probability falls with fine fuel moisture | `sim/engine.py` |

The engine is compiled with numba. A 40 × 40 km run over 12 hours takes well under a second.

### Checks against reference values (tests/test_phases_2_7.py)

- Head-fire spread at 5 mph midflame wind and 6% moisture matches BehavePlus within 20% for
  models 1, 4, 9 and 10 (chaparral: 75.6 ch/h simulated, ~76 reference; flame length 6.0 m).
- On flat uniform grass the simulated head fire reaches the distance Rothermel predicts within one cell.
- Spread is symmetric with no wind and no slope, and faster uphill than downhill.
- Acceleration matches FBP eqs 70–71, and far downwind the head lags an equilibrium fire by 1/a ≈ 8.7 min.

### Playback

The browser replays a finished run against a clock, since every cell has an arrival time. After a run
it plays from ignition at 10× real time; the ⏪ and ⏩ buttons step the speed between 1× and 1200×.
Methodology: docs/methodology/05-spread-simulator.md, section 6.

## Fuel: the main assumption

There is no fuel map for Albania. Fuel models are assigned from land cover:

| WorldCover class | Fuel model | Reason |
|---|---|---|
| Tree cover | 9, hardwood litter | Broadleaf oak/beech and Mediterranean pine; surface fire carried by litter |
| Shrubland | 6, dormant brush | Maquis/garrigue; model 4 (chaparral) is the upper bound and tested in Phase 7 |
| Grassland, cropland | 1, short grass | Cured summer pasture and stubble; irrigated fields will be overstated |
| Herbaceous wetland | 3, tall grass | Reed beds in coastal lagoons |
| Built-up, bare, water, snow | non-burnable | |

**Known weakness:** inside mapped burn scars WorldCover reports 56% grassland, 35% tree cover and
7% shrubland, while EFFIS (from CORINE) reports about a third shrubland. WorldCover labels much
Mediterranean maquis as grass or trees, so shrub fire behaviour is under-represented.

## Interventions

| Intervention | How it acts | Why it is distinct |
|---|---|---|
| **Firebreak** | Cells on the line become a barrier with a cleared width in metres. Each burning cell next to it crosses with Wilson's (1988) measured probability, from the fire's intensity at the break, the width and whether woody fuel is near. Embers can also cross. | Passive: removes fuel in a strip. Holds against low-intensity fire; hot fire and embers cross it. |
| **Prescribed burn** | Fuel load and bed depth in the polygon drop to 30% and regrow with the fuel-type recovery curve (grass τ = 0.4 years, shrub τ = 2.2, litter τ = 2): effective for 2–4 years in shrub (Fernandes and Botelho 2003). | Area treatment done in advance. Lowers spread rate and intensity, mainly helping crews hold the fire there. |
| **Backburn** | Ignitions along a line at a chosen time; they spread by the same physics and consume fuel ahead of the main fire. The burn is held in a zone between the line and the fire; crossing out of it is an escape (held below 2,000 kW/m, then Wilson's probability for the control-line width). | Active and time-critical: too late and the main fire arrives first; too short and it runs round the ends; in strong wind the backburn itself escapes. |
| **Firefighting** | Hand crews, dozers and aircraft arrive at set times and build line where the fire is within their reach (Alexander 2001: hand tools < 500 kW/m, machines < 2,000, < 4,000 with aircraft), at NWCG (2021) production rates. They hold lines and firebreaks while the fire stays within reach. | Optimistic: against past Albanian fires it holds them to about 5% of their real area (VALIDATION.md). |

The calibration factor (×0.5) slows the fire's travel only; intensity, flames, spotting and
breaching use the uncalibrated Rothermel rate. Results always show the same fire with nothing done
(same weather, fuel and random seed), so the difference is caused by the actions alone. Breaching,
escapes and spotting are random, so judge an action by its burn-probability ensemble, which repeats
the comparison in every run. The method and sources are in methodology chapter 06.

### Intervention search (Phase 7)

- **Best firebreak**: tries straight breaks across the main spread direction at several distances
  and offsets. A position counts only if a crew building at the given rate (default 0.5 km/h)
  finishes before the unchecked fire arrives. Ranked by burned area or by people in burned cells.
- **Backburn timing**: reruns a backburn at 30-minute steps and plots total burned area against
  lighting time, with the no-backburn result as reference.

These rankings are only as good as the simulator.

## Not modelled

Crown fire, fire-atmosphere coupling and pyroconvection, terrain-channelled wind (wind is uniform
over the domain), suppression (crews, aircraft, engines), fuel moisture from soil and drought
beyond the weather inputs, and real fuel structure. Firebreaks are drawn at 100 m resolution.

## Calibration

A single spread-rate factor (`ros_adj`) is fitted in Phase 7 so that, on fires from 2016–2022,
the median simulated area at the EFFIS duration matches the observed area. It absorbs suppression
and fuel-map error. It is a correction factor, not physics, and the Simulator says so.

## Burn probability (`sim/ensemble.py`)

**Burn probability** runs the scenario 20, 30 or 50 times. Each run draws its own wind speed
(×exp(N(0, 0.25))), wind direction (±N(0, 20°)), humidity (×exp(N(0, 0.15))), spread factor
(×10^N(0, 0.31)) and ignition point (within 250 m), by Latin hypercube so every ensemble is
balanced, with its own spotting seed. The map shows the share of runs that burned each cell; the
panel shows the 10th, 50th and 90th percentile of burned area over time, the chance that each
mapped settlement is reached and its median arrival time, and which input drives the range of
outcomes. Thirty runs take about a second on squares and two on hexagons. The spread-factor width is
the error spread measured by the replay validation; on held-out fires the real area fell inside the
10th–90th percentile range 84% of the time (VALIDATION.md). Method: FSim-style burn probability
(Finney et al. 2011), input-uncertainty ensembles (Benali et al. 2016).

## Grids: H3 hexagons (default) or 100 m squares

The Simulator runs on Uber's H3 hexagonal grid by default (`sim/hexgrid.py`, resolution 10:
~1.5 ha cells, centres ~140 m apart). Fire spreads in 24 directions, never more than 19.6° apart
(squares: 16 directions, gaps up to 26.6°): the 6 adjacent cells, 6 off-axis ring-2 cells and 12
off-axis ring-3 cells. Ring-3 moves are allowed only through uniform fuel and never cross a firebreak.
Each hexagon takes the landscape values of the 100 m cell under its centre, so both grids share
the same inputs. Over 24-hour test runs the hexagon grid burns 1.03× (no wind) and 1.10× (15 km/h)
the square grid's area (methodology chapter 05, section 6).

Differences: a hex firebreak can be jumped only if it is one cell thick (squares allow up to five
cells); the firebreak search runs on squares; calibration and validation were done on squares.
The first run in a new area builds its hexagon mesh (~6 s); later runs there take well under a second.
