# Large-fire model (Phase 3)

**Question.** Given the weather on the day, the land around a fire, the terrain, access and burn
history, did a mapped fire reach 100 ha? (And how large did it get, as log₁₀ hectares.)

Data: 2,449 EFFIS fires 2016–2026 (39 flagged records excluded); 20.3% reached 100 ha.
Code: `pipeline/features.py` (inputs), `ml/train.py` (models), `ml/risk.py` (national layer).

## Inputs and leakage rules

| Group | Inputs | Kind |
|---|---|---|
| Weather | max temperature, min humidity, max wind and gust, rain over 7/30/60 days, days since rain, 30-day evapotranspiration, FFMC, DMC, DC, ISI, BUI, FWI | estimated (ERA5) |
| Fuel | share of tree, shrub, grass, crop, built-up within 3 km; burnable share within 1 and 3 km | observed (WorldCover) |
| Terrain | elevation, relief and mean slope within 1 km, northness, eastness, distance to sea | derived (DEM) |
| Human access | population within 3 km, distance to road or track, main road, built-up land | derived / estimated |
| Burn history | share burned within 3 km and fires within 10 km in the previous 5 years, **earlier fires only** | derived |
| Season | day of year | derived |

Landscape inputs are measured in fixed circles around the fire's interior point, never inside its
perimeter. EFFIS's land-cover breakdown (measured on the burned area itself) is excluded. Year and
location are excluded, so the model cannot simply memorise places or trends. A test enforces these rules.

## Results on unseen data

| Validation | n test | No-skill AUC / AP | Fire-weather logistic AUC / AP | **CatBoost AUC / AP** | Size MAE (log₁₀), median → CatBoost |
|---|---|---|---|---|---|
| Spatial (20 km blocks, 5 folds) | 2,449 | 0.50 / 0.19 | 0.62 / 0.27 | **0.75 / 0.42** | 0.585 → 0.508 |
| Temporal (train ≤2022, test 2023–26) | 1,180 | 0.50 / 0.18 | 0.67 / 0.28 | **0.75 / 0.42** | 0.699 → 0.602 |
| Random 5-fold (for comparison only) | 2,449 | 0.50 / 0.20 | 0.62 / 0.27 | 0.76 / 0.47 | 0.583 → 0.484 |

AP = average precision; compare it with the base rate (~0.19). The model has real but moderate
skill: it roughly doubles precision over chance and ranks fires clearly better than fire weather
alone. It also holds up on new places and new years. Size predictions remain typically off by a factor of about 3.

## What the model relies on (SHAP, model fitted on all fires)

By group (sum of mean |SHAP|): weather 1.19, fuel 0.85, human access 0.67, terrain 0.66, burn
history 0.56, season 0.06. Strongest single inputs: fires within 10 km in the previous 5 years,
distance to built-up land, mean slope, recent burned share, distance to main road, minimum humidity,
shrub share, distance to any road.

How to read this, carefully:
- Recurrent fire neighbourhoods matter most. That could reflect fuel, ignition habits (pasture
  burning), or where EFFIS maps well. The model cannot separate these.
- Fires far from built-up land and roads more often get large. Late suppression and continuous
  fuel are both plausible causes; the data cannot distinguish them.
- These are associations in observational data, not causes. SHAP describes the model, not the world.

## National risk layer (`ml/risk.py`)

For each 1 km cell: if a fire started there on a typical July–August fire day (median weather of
mapped Jul–Aug fires: 32 °C, 35% min humidity, FWI 38), what is the modelled chance it reaches
100 ha? Mean 0.17, 10th–90th percentile 0.02–0.40. This is not the chance of a fire starting.
Labelled estimated.
