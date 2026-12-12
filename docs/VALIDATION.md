# Validation by replaying historical fires (Phase 7)

Code: `validation/replay.py`. Output: `data/processed/validation/`. Method in the module docstring.

173 EFFIS fires of 300 ha or more (2016–2026) were replayed with their own hourly ERA5 weather from
12:00 on the first mapped day. Ignition is **estimated** as the upwind end of the perimeter.
Spotting was off for determinism.

## Calibration (fitted on 82 fires 2016–2022)

| Spread factor | 0.15 | 0.25 | 0.35 | **0.5** | 0.7 | 1.0 |
|---|---|---|---|---|---|---|
| Median simulated ÷ observed area | 0.16 | 0.42 | 0.67 | **1.26** | 2.07 | 4.43 |
| Median overlap (IoU) | 0.09 | 0.18 | 0.24 | **0.23** | 0.23 | 0.16 |

Fitted with the point-ignition build-up the Simulator uses (methodology chapter 05, section 6).
Uncalibrated Rothermel spread (factor 1.0) burns about 4.4 times the real area at the EFFIS
duration. That's expected: real fires were fought, and the durations are lower bounds. The chosen
factor ×0.5 is a correction for everything the model leaves out, not a physical constant.

## Held-out test (91 fires 2023–2026)

- Median simulated ÷ observed area **1.02**: the calibration transfers to new years.
- Typical area error **×2.3** (median |log₁₀ ratio| 0.37).
- Median overlap **0.22**; 32% of fires above 0.3.

## Shape test (matched area, 169 fires; 4 never reached the observed size)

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
vs 0.23) and raises the area ratio (1.40 vs 1.16). The data do not support switching; WorldCover
labels too little shrubland for the choice to matter much.

## What this means for use

The simulator is reasonable for comparing scenarios relative to each other: where breaks or burns
help, and how timing matters. Its absolute spread is only right to within about a factor of two,
and it is no better than a wind ellipse at predicting where a real fire goes. Treat every number
as simulated. Better ignition points (FIRMS) and terrain-adjusted wind are the first improvements to try.
