# Validation by replaying historical fires (Phase 7)

Code: `validation/replay.py`. Output: `data/processed/validation/`. Method in the module docstring.

173 EFFIS fires of 300 ha or more (2016–2026) were replayed with their own hourly ERA5 weather from
12:00 on the first mapped day. Ignition is **estimated** as the upwind end of the perimeter.
Spotting was off for determinism.

## Calibration (fitted on 82 fires 2016–2022)

| Spread factor | 0.15 | 0.25 | 0.35 | **0.5** | 0.7 | 1.0 |
|---|---|---|---|---|---|---|
| Median simulated ÷ observed area | 0.16 | 0.42 | 0.68 | **1.30** | 2.20 | 4.44 |
| Median overlap (IoU) | 0.09 | 0.19 | 0.24 | **0.23** | 0.23 | 0.17 |

Fitted with the point-ignition build-up the Simulator uses (methodology chapter 05, section 6).
Uncalibrated Rothermel spread (factor 1.0) burns about 4.4 times the real area at the EFFIS
duration. That's expected: real fires were fought, and the durations are lower bounds. The chosen
factor ×0.5 is a correction for everything the model leaves out, not a physical constant.

## Held-out test (91 fires 2023–2026)

- Median simulated ÷ observed area **1.04**: the calibration transfers to new years.
- Typical area error **×2.3** (median |log₁₀ ratio| 0.37).
- Median overlap **0.22**; 32% of fires above 0.3.

## Shape test (matched area, 170 fires; 3 never reached the observed size)

| Model, same estimated ignition | Median overlap |
|---|---|
| Circle | 0.21 |
| Wind-stretched ellipse (length:breadth 2.5) | **0.40** |
| Simulator (Rothermel, terrain, fuel, hourly wind) | 0.36 |

The simulator beats the circle in 86% of fires but beats the simple wind ellipse in only 47%.
**With current inputs, terrain and fuel physics do not improve fire shape over wind direction
alone.** Likely reasons:
1. The ignition point is estimated from the perimeter's upwind end, which suits an ellipse anchored there by construction.
2. ERA5 wind is a 25 km average and misses terrain-channelled wind.
3. The fuel map comes from land cover that under-labels Mediterranean shrubland.
4. Real perimeters are shaped by suppression lines.

## Fuel assumption test

Treating shrubland as chaparral (fuel model 4) instead of model 6 barely changes overlap (0.23
vs 0.23) and raises the area ratio (1.44 vs 1.14). The data do not support switching; WorldCover
labels too little shrubland for the choice to matter much.

## Burn-probability ensembles (`validation/ensemble.py`)

Each of the 173 fires was also run as a 30-member ensemble: the same scenario with wind speed,
wind direction, humidity, the spread factor and the ignition point drawn from their uncertainty by
Latin hypercube sampling (methodology chapter 05, section 14). The spread-factor uncertainty is the
error spread the replays measured (σ = 0.31 in log₁₀); a multiplier on it was tried on 2016–2022 and
1.0 put closest to 80% of mapped areas inside the ensemble's 10th–90th percentile range.

| | Fitted, 82 fires 2016–2022 | **Held out, 91 fires 2023–2026** |
|---|---|---|
| Mapped area inside the 10th–90th percentile range | 84% | **84%** |
| Mapped area above the 90th percentile | 9% | 11% |
| Mapped area below the 10th percentile | 7% | 5% |
| Ensemble median area ÷ mapped area (median) | | 1.04 |
| Brier score, burn probability (median) | 0.058 | **0.058** |
| Brier score, single run (median) | 0.072 | 0.080 |
| Fires where the burn-probability map scores better | 92% | 89% |

The probabilities rank well (the share of cells inside the perimeter rises steadily with the
probability) but overstate in absolute terms: cells burned in 90% or more of the runs were inside
the mapped perimeter 60% of the time, cells at 50–60% 24% of the time, cells under 10% 2% of the
time. The area is right more often than the place, because the simulator's shape skill is limited
(see the shape test). Six of the eight largest fires now fall inside the range; EFFIS-277838
(10,565 ha) and EFFIS-51780 (4,408 ha) do not, because the simulated fire stalls in every run
(single runs 285 and 279 ha). The spread factor dominates the range of outcomes (rank correlation
with area 0.92), then humidity (−0.29) and wind speed (0.14).

An earlier version gave every fire the same random seed, so all 173 ensembles shared one set of
draws, and that set happened to have a low median spread factor: the ensemble median came out at
0.46 of the mapped area. Latin hypercube sampling and a seed per fire fixed it.

## Firefighting check

The replays were repeated with the firefighting model on (two hand crews at 45 minutes, one dozer
at 90). At the calibrated factor the modelled response holds the fires to a median **5%** of the
area they really burned (0.355 even at factor 1.4). These fires all escaped initial attack, so the
sample cannot calibrate firefighting, and no factor is fitted. Firefighting results in the Simulator
are optimistic: compare options with each other rather than trusting the absolute area
(methodology chapter 06, section 6).

## "Simulate this fire" from the History tab

The History tab now hands a fire to the Simulator as the validation does: hourly ERA5 weather from
12:00 on the first mapped day, for the EFFIS duration (1–3 days), with the mapped perimeter drawn
for comparison. On 153 fires with satellite detections this cut the typical area error from ×5.8
(the earlier 12-hour run on the day's summary weather, median area ratio 0.17) to ×2.3 (ratio 1.29),
and raised the median overlap from 0.13 to 0.29. Starting from the fire's interior point scored
better than the upwind estimate (overlap 0.29 against 0.24) or the first FIRMS detection (0.23).

## What this means for use

The simulator is reasonable for comparing scenarios relative to each other: where breaks or burns
help, and how timing matters. Its absolute spread is only right to within about a factor of two,
and it is no better than a wind ellipse at predicting where a real fire goes. Treat every number
as simulated, and prefer the burn-probability ensemble: its range covered 84% of held-out fires. Better ignition points (FIRMS) and terrain-adjusted wind are the first improvements to try.
