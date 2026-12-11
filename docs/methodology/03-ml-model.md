# 03 The large-fire model and the national risk layer

A CatBoost model is trained to answer one question about each mapped fire: given the weather on the
day, the land around it, terrain, access and burn history, did it reach 100 ha? A second CatBoost
model predicts its area in log₁₀ hectares. Both are judged on fires they did not see, against two
simple baselines, under spatial, temporal and random cross-validation; SHAP values describe what the
classifier relies on, and the classifier is then mapped across Albania as a risk layer.

Code: `ml/train.py` (models, validation, SHAP), `ml/risk.py` (risk layer). Outputs in
`data/processed/ml/`: `results.json`, `catboost_large.cbm`, `catboost_area.cbm`, `risk_1km.tif`,
`risk_reference.json`. Exposed read-only through `GET /api/ml/summary`, `/api/ml/dependence/{feature}`,
`/api/ml/fire/{fire_id}` and the `risk` map layer (`backend/app/ml_api.py`, `backend/app/sim_api.py`).

## Data used

From `model_table.csv` (2,488 fires), `ml/train.py` keeps fires that are not flagged, have area
greater than 0 and have landscape inputs. That leaves **2,449 fires, 2016-2026**; 39 are excluded
(the 6 outside Albania and 33 with zero area). 20.3% of the 2,449 reached 100 ha
(`results.json`, `task`).

## Targets

| Task | Target | Definition |
|---|---|---|
| Classification | Large fire | 1 if `area_ha` (EFFIS reported area) ≥ 100 ha, else 0 |
| Regression | Fire size | log₁₀(`area_ha`) |

"Large" here means large among *mapped* fires. EFFIS maps mainly fires over about 30 ha, so the
comparison group is not all fires that occurred.

## Models

| Name in results | Inputs | Classifier | Regressor |
|---|---|---|---|
| No-skill baseline (`prev`, `reg_median`) | none | The training fold's share of large fires, given to every test fire | The training fold's median log₁₀ area |
| Fire-weather baseline (`lin`, `reg_lin`) | `fwi`, `wind_max_kmh`, `rh_min_pct` | Median imputation, standardisation, scikit-learn `LogisticRegression(max_iter=1000)` (default L2 penalty) | Same preprocessing, `LinearRegression` |
| CatBoost (`cat`, `reg_cat`) | all 35 features (02-features.md) | `CatBoostClassifier` | `CatBoostRegressor` |

CatBoost settings, identical for both tasks and fixed (no hyperparameter search, no early stopping):

| Setting | Value |
|---|---|
| `iterations` | 600 |
| `depth` | 5 |
| `learning_rate` | 0.04 |
| `l2_leaf_reg` | 5 |
| `random_seed` | 42 |
| `auto_class_weights` | None (classifier: no reweighting of the minority class) |
| `thread_count` | 4 |
| Loss | CatBoost defaults (Logloss for the classifier, RMSE for the regressor) |
| Missing values | CatBoost's default handling; in the current table no input is missing |

## Validation schemes

Random splits flatter spatial and temporal data: neighbouring fires share weather and landscape,
so a model can look good by recognising places. Three schemes are therefore run, and the random one
is shown only for comparison.

| Scheme | How | Test fires |
|---|---|---|
| **Spatial** | `GroupKFold(5)` with groups = 20 km × 20 km blocks of the UTM grid (97 occupied blocks). All fires in a block fall in the same fold, so nearby fires are never split across training and test | 2,449 (each fire predicted once, out of fold) |
| **Temporal** | Train on 2016-2022 (1,269 fires, 22.9% large), test on 2023-2026 (1,180 fires, 17.5% large). Also free of the WorldCover-2021 timing issue | 1,180 |
| **Random** | `KFold(5, shuffle=True, random_state=42)` | 2,449 |

Metrics are computed once on the pooled out-of-fold predictions of each scheme, not averaged per
fold.

Classification metrics: ROC AUC, average precision (AP), Brier score. Regression metrics: mean
absolute error of log₁₀ area, and Spearman rank correlation. The no-skill classifier's AUC is set to
0.5 by definition. Its AP is computed and is close to, but not exactly, the base rate, because the
constant differs a little between folds.

## Results on unseen data

From `data/processed/ml/results.json` (`metrics`):

| Scheme | n test | Large share | No-skill AUC / AP / Brier | Fire-weather logistic AUC / AP / Brier | **CatBoost AUC / AP / Brier** |
|---|---|---|---|---|---|
| Spatial | 2,449 | 0.203 | 0.5 / 0.186 / 0.1621 | 0.620 / 0.268 / 0.1576 | **0.749 / 0.423 / 0.1447** |
| Temporal | 1,180 | 0.175 | 0.5 / 0.175 / 0.1471 | 0.670 / 0.276 / 0.1408 | **0.754 / 0.420 / 0.1251** |
| Random (comparison only) | 2,449 | 0.203 | 0.5 / 0.195 / 0.1619 | 0.624 / 0.269 / 0.1574 | 0.764 / 0.467 / 0.1380 |

| Scheme | Median baseline MAE | Fire-weather linear MAE / Spearman | **CatBoost MAE / Spearman** |
|---|---|---|---|
| Spatial | 0.585 | 0.570 / 0.212 | **0.508 / 0.459** |
| Temporal | 0.699 | 0.680 / 0.265 | **0.602 / 0.370** |
| Random | 0.583 | 0.568 / 0.223 | 0.484 / 0.521 |

How to read these:

- **Ranking.** Under spatial and temporal validation CatBoost has an AUC of about 0.75: given one
  large and one small fire, it ranks the large one higher about three times in four. The
  fire-weather baseline manages 0.62 to 0.67.
- **Precision.** AP of about 0.42 against a base rate of about 0.18 to 0.20: roughly double the
  precision of guessing. This is real but moderate skill.
- **Generalisation.** Spatial and temporal results are close to each other and only a little below
  the random split (AP 0.467), so the model is not simply memorising places or years.
- **Size.** A log₁₀ MAE of 0.508 (spatial) is a typical error of a factor of about 3.2
  (10^0.508); in the temporal test, 0.602 is a factor of about 4.0. The size model ranks fires
  modestly (Spearman 0.36 to 0.45).

`tests/test_phases_2_7.py::test_model_beats_baselines_out_of_sample` checks that, for both spatial and
temporal schemes, CatBoost's AP exceeds the no-skill AP and its AUC exceeds 0.5.

## SHAP: what the model relies on

**Method.** After validation, a classifier with the same settings is fitted on all 2,449 fires and
saved (`catboost_large.cbm`, likewise `catboost_area.cbm` for the regressor). SHAP values are
computed for every fire with `shap.TreeExplainer`, in log-odds units. For each feature the mean
absolute SHAP value over all fires measures how much the model uses it; a group's importance is the
sum over its features. For the 12 most important features, the raw value and SHAP value of every fire
are stored for dependence plots. The model's expected value (base log-odds) is −2.046.

**Group importance** (sum of mean |SHAP|, `group_importance`):

| Group | Sum of mean \|SHAP\| | Features |
|---|---|---|
| Weather | 1.190 | 15 |
| Fuel | 0.850 | 7 |
| Human access | 0.670 | 4 |
| Terrain | 0.659 | 6 |
| Burn history | 0.562 | 2 |
| Season | 0.063 | 1 |

Group sums depend on how many features a group has, so weather's lead partly reflects its 15 inputs.
Per feature, the two burn-history inputs are among the strongest; `fires_10km_prev5y` leads.

**Top features** (mean |SHAP|, `importance`):

| Rank | Feature | Group | Mean \|SHAP\| |
|---|---|---|---|
| 1 | `fires_10km_prev5y` | history | 0.362 |
| 2 | `dist_built_m` | human | 0.269 |
| 3 | `slope_mean_1km` | terrain | 0.226 |
| 4 | `burned_3km_prev5y` | history | 0.199 |
| 5 | `dist_major_road_m` | human | 0.186 |
| 6 | `rh_min_pct` | weather | 0.179 |
| 7 | `lc_shrub_3km` | fuel | 0.176 |
| 8 | `dist_road_m` | human | 0.171 |
| 9 | `lc_tree_3km` | fuel | 0.168 |
| 10 | `lc_grass_3km` | fuel | 0.154 |
| 11 | `burnable_1km` | fuel | 0.144 |
| 12 | `burnable_3km` | fuel | 0.132 |

The weakest inputs are `lc_built_3km` (0.030), `wind_max_kmh` (0.033), `precip_7d_mm` (0.035) and
`days_since_rain` (0.035). The full list is in `results.json`.

**Interpretation, carefully** (following docs/MODEL.md):

- Recurrent fire neighbourhoods matter most. That could reflect fuel, ignition habits (for example
  pasture burning), or where EFFIS maps well. The model cannot separate these.
- Fires far from built-up land and roads more often get large. Late suppression and continuous fuel
  are both plausible; the data cannot distinguish them.
- Daily maximum wind from ERA5 carries little weight. This says the ~25 km daily value is a weak
  signal for this task, not that wind does not matter to fire spread.
- SHAP describes how the model uses an input, not what would happen if the input changed. These
  are associations in observational data.

**Per-fire output.** For each fire, `results.json` (`per_fire`) stores the spatial out-of-fold
probability of reaching 100 ha, the spatial out-of-fold predicted area, and the six largest SHAP
contributions. Note that the probability is out of fold, but the SHAP contributions come from the
model fitted on all fires, including that fire.

## National risk layer

`ml/risk.py` answers: **if a fire started in this 1 km cell on a typical July-August fire day, what
chance does the trained classifier give it of reaching 100 ha?** It is not the chance that a fire
starts, and it inherits every caveat of the model.

Method:

1. **Landscape inputs** are computed for every 100 m cell of the national grid with the same
   definitions as the training table: disk means by FFT convolution for land-cover shares, burnable
   shares and mean slope; maximum and minimum filters for relief; a disk sum for population; the
   distance layers and point values as they are.
2. **Burn history** is taken relative to the last fire in the record (2026-11-05): the share of
   each 3 km disk burned by fires in the five years before that date, and the number of fire
   interior points in a 10 km disk. (Training counts fires differently; see the note in
   02-features.md.)
3. **Weather** is one fixed reference day: the median of each weather input over all mapped
   July-August fires in `model_table.csv`, and `doy` = 213 (1 August). From
   `risk_reference.json`: `tmax_c` 32.4 °C, `rh_min_pct` 35.0%, `wind_max_kmh` 10.6 km/h,
   `gust_max_kmh` 31.7 km/h, `precip_7d_mm` 0.6, `precip_30d_mm` 15.7, `precip_60d_mm` 48.6,
   `days_since_rain` 8, `et0_30d_mm` 167.4, FFMC 92.7, DMC 118.8, DC 572.5, ISI 10.7, BUI 153.5,
   FWI 38.4.
4. The 100 m inputs are sampled at the centre cell of every 10 × 10 block (every tenth cell, offset
   by five), inside the country mask, and passed to `catboost_large.cbm`.
5. Cells with less than 20% burnable land within 1 km are set to no data.
6. Written as `risk_1km.tif` (UTM 34N, 1 km).

Result (computed from `risk_1km.tif`): 28,361 cells with a value; mean 0.17; 10th, 50th and 90th
percentiles 0.02, 0.12 and 0.40; range 0.002 to 0.97. Labelled **estimated** in the interface, with
the note "Modelled chance that a fire starting here reaches 100 ha, under high fire-danger weather".

Points to keep in mind:
- Each weather input is a separate median, so the reference day is not a day that actually
  occurred; its FWI (38.4) is the median FWI, not the FWI of the median temperature, humidity and wind.
- Because weather and season are held fixed, the map varies only through the landscape, access and
  burn-history inputs. It is a map of where the model thinks fires get large, under one weather
  setting.
- The sample is one 100 m cell per km², not an average over the square kilometre.

## Limitations and how to interpret

The caveats stored with the results (`results.json`, `caveats`), plus points from this review:

1. Associations, not causes. SHAP shows how the model uses an input, not what would happen if it
   changed.
2. Fires are located by an interior point of the burned area, not the ignition point.
3. "Large" means large among mapped fires; small fires are under-recorded.
4. Weather is ERA5 at ~25 km resolution for the first mapped date, describing the region, not the
   fire site or the ignition day.
5. Land cover is WorldCover 2021; for earlier fires it may show the landscape after burning. The
   temporal test avoids this.
6. Suppression effort, ignition cause and fuel moisture on the ground are not observed and not in
   the model.
7. Hyperparameters were fixed by hand, not tuned; results might change a little with tuning but the
   fixed settings avoid tuning on the test data.
8. Probabilities are not separately calibrated and no reliability curve has been checked. The
   Brier scores improve on the baselines, but until a reliability check is done a predicted 0.4 is
   safer read as "higher than most" than as a 40% frequency.
