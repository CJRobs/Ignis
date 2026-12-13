# 07 Validation by replaying historical fires

The simulator is tested by replaying 173 EFFIS fires of 300 ha or more with their own hourly ERA5
weather from an estimated ignition point, and comparing the result with the mapped perimeter. One
spread-rate factor is fitted on 2016-2022 and tested on 2023-2026, and the simulated shapes are
compared with two simple reference models, a circle and a wind-stretched ellipse. The honest
headline: after calibration the area is right on average to within about a factor of two, but the
simulator does not predict shape better than the wind ellipse.

Code: `validation/replay.py`. Outputs: `data/processed/validation/replays.json` (summary plus every
fire's runs and scenario) and `calibration.json` (the fitted factor and curve, read by the
Simulator's API). Served by `GET /api/validation/summary` and `/api/validation/fire/{fire_id}`.

## Which fires

EFFIS fires with reported area ≥ 300 ha, not flagged as outside Albania or zero area, and mapped
more than 10 days before the run date. 173 fires qualify and all 173 were replayed (none failed).
By year: 2016: 4, 2017: 24, 2018: 1, 2019: 7, 2020: 17, 2021: 14, 2022: 15, 2023: 7, 2024: 33,
2025: 32, 2026: 19. So 82 fall in the calibration period (2016-2022) and 91 in the test period
(2023-2026).

## How each fire is replayed

1. **Start time**: 12:00 local time on the first mapped date (assumed; the real start is unknown).
2. **Duration**: the EFFIS duration (`duration_days`) clipped to 1 to 3 days, as 24, 48 or 72 hours.
   136 fires ran for 72 hours, 25 for 48 and 12 for 24. EFFIS durations are mapping dates and so
   lower bounds.
3. **Weather**: hourly ERA5 (`sim/era5.py`) at the perimeter's centroid, from the start hour:
   temperature, humidity, wind speed and direction, rain. **Estimated**.
4. **Window**: a square centred on the perimeter's centroid, side 4 × √(area) clipped to 20 to 60 km.
5. **Observed fire**: the perimeter rasterised onto the window's 100 m grid (cells whose centre is
   inside).
6. **Ignition, estimated**: the afternoon wind direction is the speed-weighted vector mean of the
   first seven hours (12:00 to 18:00). Among observed cells, take those in the upwind 5% along that
   wind direction, and of those the one closest to the perimeter's central line along the wind. The
   simulator then snaps it to the nearest burnable cell if needed.
7. **Fuel**: the default mapping, with fuel age from earlier EFFIS fires, excluding the replayed
   fire itself. Live fuel moisture 90%.
8. **Settings**: square 100 m grid, spotting off (so runs are deterministic), no interventions.

## Two tests per fire

### Fixed-duration test (area and overlap)

The fire is run for the EFFIS duration at each spread factor `ros_adj` in {0.15, 0.25, 0.35, 0.5,
0.7, 1.0}, with both the default fuel mapping and the alternative (shrubland as model 4). For each
run:

- **Area ratio** = simulated burned cells ÷ observed cells.
- **IoU** = cells burned in both ÷ cells burned in either.

This test mixes up spread rate and suppression, which the simulator does not model, and depends on
the estimated ignition and start time.

### Matched-area test (shape)

To separate shape from speed, the fire is run with `ros_adj` = 1.0 for up to 50 times its duration
(weather after the last hour is held at the last hour's values), and the simulated fire is taken at
the moment its burned cells equal the observed count. Its IoU with the observed perimeter is
compared with two reference shapes of the same area from the same estimated ignition:

- **Circle** centred on the ignition.
- **Ellipse** with length-to-breadth ratio 2.5, its long axis along the afternoon wind, with the
  ignition at the rear focus.

If the simulator, with its terrain and fuel physics and hourly wind, cannot beat the ellipse, then
terrain and fuel are adding nothing to shape with the current inputs.

## Calibration

A single factor `ros_adj` is chosen on the 2016-2022 fires: the value whose median fixed-duration area
ratio is closest to 1 on a log scale. The fixed-duration runs use the point-ignition build-up the
Simulator uses (`accel` = 0.115/min, chapter 05 section 6; recorded in `calibration.json` as
`acceleration`). From `calibration.json` (n = 82, default fuel mapping; rebuilt 2026-12-13 with the
shrub recovery times of chapter 05, section 7):

| ros_adj | 0.15 | 0.25 | 0.35 | **0.5** | 0.7 | 1.0 |
|---|---|---|---|---|---|---|
| Median area ratio | 0.158 | 0.417 | 0.677 | **1.295** | 2.195 | 4.439 |
| Median \|log₁₀ ratio\| | 0.803 | 0.403 | 0.328 | **0.405** | 0.511 | 0.683 |
| Median IoU | 0.090 | 0.186 | 0.239 | **0.233** | 0.234 | 0.165 |
| Share of fires with IoU > 0.3 | 0.110 | 0.220 | 0.317 | **0.378** | 0.293 | 0.207 |

The chosen factor is **0.5** (|log₁₀ 1.295| = 0.112 beats |log₁₀ 0.677| = 0.169). The Simulator
uses it by default. Before the build-up was added the same rule also chose 0.5 (area ratio 1.247),
and with the earlier, slower shrub recovery it gave 1.264.

Uncalibrated Rothermel spread (factor 1.0) burns about 4.4 times the mapped area at the EFFIS
duration. That is expected: real fires were fought, and the durations are lower bounds. The factor
absorbs suppression, fuel-map error and everything else the model leaves out. It is a correction
factor, not a physical constant.

Note that 0.35 has a smaller typical error per fire (median |log₁₀ ratio| 0.328 against 0.405) and
a similar median IoU. The rule chosen targets an unbiased median area, not the smallest per-fire
error; the two criteria would pick different factors.

## Results

**Held-out test, 2023-2026** (n = 91, `ros_adj` 0.5, `replays.json` → `test`):

| Measure | Value |
|---|---|
| Median area ratio | 1.037 |
| Median \|log₁₀ ratio\| | 0.365 (a typical error of a factor of 2.3) |
| Median IoU | 0.222 |
| Share with IoU > 0.3 | 0.319 |

The median area ratio near 1 on new years means the calibration transfers. The typical error for an
individual fire remains about a factor of two either way.

**Calibration period at the chosen factor** (n = 82): median ratio 1.295, median |log₁₀ ratio|
0.405, median IoU 0.233, 37.8% above 0.3.

**Shape test** (matched area, `matched_area`): 170 of 173 fires; 3 never reached the observed size.
This test runs at the equilibrium rate (speed does not matter when area is matched), so it is
unchanged by the build-up.

| Model, same estimated ignition | Median IoU |
|---|---|
| Circle | 0.213 |
| Wind ellipse (LB 2.5) | **0.398** |
| Simulator (Rothermel, terrain, fuel, hourly wind) | 0.361 |

The simulator beats the circle in 85.9% of fires but beats the wind ellipse in only 47.1%.

**Fuel assumption test** (all 173 fires at `ros_adj` 0.5, `fuel_mapping_alt`):

| Mapping | Median area ratio | Median \|log₁₀ ratio\| | Median IoU | IoU > 0.3 |
|---|---|---|---|---|
| Default (shrub as model 6) | 1.136 | 0.376 | 0.227 | 0.347 |
| Alternative (shrub as model 4, chaparral) | 1.441 | 0.415 | 0.231 | 0.353 |

Switching shrubland to chaparral barely changes overlap and raises the area ratio. The data do not
support switching; WorldCover labels too little shrubland for the choice to matter much.

## Burn-probability ensembles (`validation/ensemble.py`)

The same 173 fires were run as 30-member ensembles (chapter 05, section 14) from the saved replay
scenarios, on the square grid, at the calibrated factor. Each fire is scored four ways:

- **Coverage.** Is the mapped area inside the ensemble's 10th–90th percentile range? A well-spread
  ensemble covers about 80% of fires; much less means it is overconfident.
- **Rank.** Where the mapped area falls among the members. A flat histogram means the spread is right.
- **Brier score.** Mean squared error of the burn probability against the mapped perimeter, over the
  cells any member or the perimeter touched, against the single central run (0 or 1 per cell).
- **Reliability.** Across all fires, how often cells given a probability p were inside the perimeter.

The spread-factor term carries the replay error spread (σ = 0.31 in log₁₀); a multiplier on it was
tried on 2016–2022 and 1.0 put closest to 80% of mapped areas inside the range (chapter 05,
section 14). Each fire has its own random seed. Results (`ensemble.json` → `train`, `test`):

| Measure | 2016–2022 (n = 82) | 2023–2026 (n = 91) |
|---|---|---|
| Inside the 10th–90th percentile range | 0.841 | 0.835 |
| Above the 90th percentile | 0.085 | 0.110 |
| Below the 10th percentile | 0.073 | 0.055 |
| Rank histogram, five bins from below all members to above all | 13, 20, 22, 9, 18 | 8, 21, 31, 12, 19 |
| Median Brier score, burn probability | 0.058 | 0.058 |
| Median Brier score, single run | 0.072 | 0.080 |
| Share of fires where the burn-probability map scores better | 0.915 | 0.890 |
| Median IoU, cells burned in half the members or more | 0.256 | 0.212 |
| Median IoU, single run | 0.233 | 0.222 |

Reliability, all 173 fires:

| Probability | 0–0.1 | 0.1–0.2 | 0.2–0.3 | 0.3–0.4 | 0.4–0.5 | 0.5–0.6 | 0.6–0.7 | 0.7–0.8 | 0.8–0.9 | 0.9–1 |
|---|---|---|---|---|---|---|---|---|---|---|
| Share inside the perimeter | 0.02 | 0.04 | 0.09 | 0.14 | 0.18 | 0.24 | 0.31 | 0.37 | 0.45 | 0.60 |

What this shows. The range is honest: coverage transfers to new years, the misses fall on both
sides, and the ensemble median area matches the mapped area (median ratio 1.04 on 2023–2026). The
burn-probability map beats the single run's Brier score on nearly nine fires in ten. The
probabilities rank cells well but overstate in absolute terms, because the area is right more often
than the place: the shape test above shows the simulator's limited skill on direction. Read a cell
at 50% as "among the likelier half of the footprint", not as an even chance. Six of the eight
largest fires fall inside the range; EFFIS-277838 and EFFIS-51780 do not, because the simulated
fire stalls in every run (single runs 285 and 279 ha against 10,565 and 4,408 ha mapped).

## Firefighting against past fires (`replays.json` → `suppression_check`)

The replays are repeated with the firefighting model on (chapter 06, section 5), using the assumed
typical response: two 20-person hand crews at 45 minutes, one dozer at 90, no aircraft. Median
simulated ÷ mapped area, all 173 fires:

| Spread factor | 0.35 | **0.5** | 0.7 | 1.0 | 1.4 |
|---|---|---|---|---|---|
| Median area ratio, with firefighting | 0.044 | **0.053** | 0.070 | 0.118 | 0.355 |
| Median IoU, with firefighting | 0.025 | **0.030** | 0.040 | 0.058 | 0.094 |

At the calibrated factor the modelled response holds these fires to about 5% of what they really
burned. No factor is fitted from this. Every fire here is 300 ha or more, so every one escaped
initial attack, and the fires crews did contain are missing from the sample; the record also does
not say which resources reached each fire. Either the real response was smaller or later, or the
published production rates and holding limits (NWCG 2021; Alexander 2001) are optimistic for
Albanian terrain and access. The Simulator therefore keeps one spread factor and labels firefighting
results as optimistic.

The per-fire sensitivity (Spearman correlation of each perturbation with burned area, median over
fires) is spread factor 0.92, humidity −0.29, wind speed 0.14, ignition point −0.01, wind direction
−0.01. Once the calibration uncertainty is admitted, it dominates the range of outcomes. That points
to better fuel and suppression information, not more weather detail, as the way to narrow it.

**A sampling error that was caught.** The first version gave every fire the same seed, so all 173
ensembles used one shared set of 30 draws. That set had a low median spread factor, and every
ensemble median came out at about 0.46 of the mapped area, with misses lopsided towards
under-prediction. Isolating each input showed no single one was biased; the shared draws were.
Latin hypercube sampling and a seed per fire removed the bias (ensemble median ÷ single run 0.95).

## Why the simulator does not beat the ellipse

From docs/VALIDATION.md, with one addition from reading the code:

1. **The ignition is estimated from the perimeter's upwind end**, which suits an ellipse anchored
   there by construction.
2. **ERA5 wind is a 25 km average** and misses terrain-channelled wind.
3. **The fuel map** comes from land cover that under-labels Mediterranean shrubland.
4. **Real perimeters are shaped by suppression lines.**
5. **The reference shapes ignore fuel.** The circle and ellipse can cover non-burnable cells (water,
   bare ground, built-up) inside the observed perimeter, while the simulator cannot burn them. The
   share of each perimeter that is burnable is stored per fire (`obs_burnable_share`). This could
   favour either side and has not been quantified.

## Limitations of the validation

- Ignition location and time are both estimated, and errors in them affect every metric.
- The matched-area test runs at `ros_adj` 1.0, not the calibrated 0.5. With hourly weather the two
  can reach the same area at different times of day, so shapes can differ a little.
- Only fires of 300 ha or more are tested; behaviour of small fires is not validated.
- Calibration and validation were done on the square grid with spotting off. The Simulator defaults
  to hexagons with spotting on (docs/SIMULATION.md notes this).
- 82 fires is a small calibration set, and 2018 and 2016 contribute very few.
- The ensemble's spread-factor width was sized from the replay errors of all years, so its coverage
  is not fully out of sample even on 2023–2026; the multiplier on it was chosen on 2016–2022 only.

## What this means for use

The simulator is reasonable for comparing scenarios relative to each other: where breaks or burns
help, and how timing matters. Its absolute spread is right only to within about a factor of two, and
it is no better than a wind ellipse at predicting where a real fire goes. Better ignition points
(NASA FIRMS) and terrain-adjusted wind are the first improvements to try (docs/ROADMAP.md).
