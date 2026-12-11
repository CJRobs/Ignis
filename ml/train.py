"""Which conditions are associated with large wildfires in Albania? (Phase 3)

Usage:
    python -m ml.train

Two tasks on the EFFIS record (2016-2026):
- classification: does a mapped fire reach >= 100 ha?
- regression: log10 of burned area

Models: a no-skill baseline, a simple fire-weather baseline (logistic / linear regression on FWI,
wind and humidity), and CatBoost on all features.

Validation, because random splits flatter spatial and temporal data:
- random:   5-fold, shown only to expose how optimistic it is
- spatial:  5-fold grouped by 20 km blocks, so nearby fires are never split across train and test
- temporal: train on 2016-2022, test on 2023-2026 (also free of the WorldCover-2021 timing issue)

Explanations: SHAP values (TreeExplainer) for the CatBoost model fitted on all data.

CAUSAL CAVEAT: these are associations in observational data, not causes. Example: fires far
from roads may be large because suppression arrives late, or because remote land carries more
fuel; the model cannot tell which. Selection bias also matters: EFFIS maps mainly fires over
~30 ha, so "large" here means large among mapped fires.

Outputs in data/processed/ml/: results.json (metrics, importance, dependence, per-fire
out-of-fold predictions and SHAP), catboost_large.cbm, catboost_area.cbm.
"""
import json

import numpy as np
import pandas as pd
import shap
from catboost import CatBoostClassifier, CatBoostRegressor
from scipy.stats import spearmanr
from sklearn.linear_model import LinearRegression, LogisticRegression
from sklearn.metrics import average_precision_score, brier_score_loss, mean_absolute_error, roc_auc_score
from sklearn.model_selection import GroupKFold, KFold
from sklearn.pipeline import make_pipeline
from sklearn.impute import SimpleImputer
from sklearn.preprocessing import StandardScaler

from pipeline.config import PROCESSED

OUT = PROCESSED / "ml"
LARGE_HA = 100
SEED = 42

FEATURES = {
    "weather": ["tmax_c", "rh_min_pct", "wind_max_kmh", "gust_max_kmh", "precip_7d_mm", "precip_30d_mm",
                "precip_60d_mm", "days_since_rain", "et0_30d_mm", "ffmc", "dmc", "dc", "isi", "bui", "fwi"],
    "fuel": ["lc_tree_3km", "lc_shrub_3km", "lc_grass_3km", "lc_crop_3km", "lc_built_3km", "burnable_1km",
             "burnable_3km"],
    "terrain": ["elevation_m", "elev_range_1km", "slope_mean_1km", "northness", "eastness", "dist_sea_km"],
    "human": ["pop_3km", "dist_road_m", "dist_major_road_m", "dist_built_m"],
    "history": ["burned_3km_prev5y", "fires_10km_prev5y"],
    "season": ["doy"],
}
ALL = [f for group in FEATURES.values() for f in group]
GROUP_OF = {f: g for g, fs in FEATURES.items() for f in fs}
BASELINE_FEATURES = ["fwi", "wind_max_kmh", "rh_min_pct"]

LABELS = {
    "tmax_c": "Max temperature (°C)", "rh_min_pct": "Min humidity (%)", "wind_max_kmh": "Max wind (km/h)",
    "gust_max_kmh": "Max gust (km/h)", "precip_7d_mm": "Rain, previous 7 days (mm)",
    "precip_30d_mm": "Rain, previous 30 days (mm)", "precip_60d_mm": "Rain, previous 60 days (mm)",
    "days_since_rain": "Days since ≥1 mm rain", "et0_30d_mm": "Evapotranspiration, 30 days (mm)",
    "ffmc": "FFMC (fine fuel dryness)", "dmc": "DMC (duff dryness)", "dc": "DC (deep drought)",
    "isi": "ISI (spread index)", "bui": "BUI (fuel available)", "fwi": "Fire Weather Index",
    "lc_tree_3km": "Tree cover share, 3 km", "lc_shrub_3km": "Shrub share, 3 km", "lc_grass_3km": "Grass share, 3 km",
    "lc_crop_3km": "Cropland share, 3 km", "lc_built_3km": "Built-up share, 3 km",
    "burnable_1km": "Burnable share, 1 km", "burnable_3km": "Burnable share, 3 km",
    "elevation_m": "Elevation (m)", "elev_range_1km": "Relief within 1 km (m)", "slope_mean_1km": "Mean slope, 1 km (°)",
    "northness": "Northness (aspect)", "eastness": "Eastness (aspect)", "dist_sea_km": "Distance to sea (km)",
    "pop_3km": "Population within 3 km", "dist_road_m": "Distance to road or track (m)",
    "dist_major_road_m": "Distance to main road (m)", "dist_built_m": "Distance to built-up land (m)",
    "burned_3km_prev5y": "Share burned in previous 5 years, 3 km", "fires_10km_prev5y": "Fires within 10 km, previous 5 years",
    "doy": "Day of year",
}


def spatial_groups(df: pd.DataFrame, block_m: float = 20_000) -> np.ndarray:
    return (np.floor(df.x / block_m).astype(int) * 1000 + np.floor(df.y / block_m).astype(int)).to_numpy()


def splits(df: pd.DataFrame, scheme: str):
    idx = np.arange(len(df))
    if scheme == "random":
        yield from KFold(5, shuffle=True, random_state=SEED).split(idx)
    elif scheme == "spatial":
        yield from GroupKFold(5).split(idx, groups=spatial_groups(df))
    elif scheme == "temporal":
        yield np.where(df.year <= 2022)[0], np.where(df.year >= 2023)[0]


def cat_clf():
    return CatBoostClassifier(iterations=600, depth=5, learning_rate=0.04, l2_leaf_reg=5, random_seed=SEED,
                              verbose=False, auto_class_weights=None, thread_count=4)


def cat_reg():
    return CatBoostRegressor(iterations=600, depth=5, learning_rate=0.04, l2_leaf_reg=5, random_seed=SEED,
                             verbose=False, thread_count=4)


def lin_clf():
    return make_pipeline(SimpleImputer(strategy="median"), StandardScaler(), LogisticRegression(max_iter=1000))


def lin_reg():
    return make_pipeline(SimpleImputer(strategy="median"), StandardScaler(), LinearRegression())


def evaluate(df: pd.DataFrame) -> tuple[dict, dict]:
    y_cls = (df.area_ha >= LARGE_HA).astype(int).to_numpy()
    y_reg = np.log10(df.area_ha.to_numpy())
    X, Xb = df[ALL], df[BASELINE_FEATURES]
    metrics, oof = {}, {}
    for scheme in ("random", "spatial", "temporal"):
        preds = {k: np.full(len(df), np.nan) for k in ("prev", "lin", "cat", "reg_median", "reg_lin", "reg_cat")}
        for tr, te in splits(df, scheme):
            preds["prev"][te] = y_cls[tr].mean()
            preds["lin"][te] = lin_clf().fit(Xb.iloc[tr], y_cls[tr]).predict_proba(Xb.iloc[te])[:, 1]
            preds["cat"][te] = cat_clf().fit(X.iloc[tr], y_cls[tr]).predict_proba(X.iloc[te])[:, 1]
            preds["reg_median"][te] = np.median(y_reg[tr])
            preds["reg_lin"][te] = lin_reg().fit(Xb.iloc[tr], y_reg[tr]).predict(Xb.iloc[te])
            preds["reg_cat"][te] = cat_reg().fit(X.iloc[tr], y_reg[tr]).predict(X.iloc[te])
        m = np.isfinite(preds["cat"])
        res = {"n_test": int(m.sum()), "positive_rate": round(float(y_cls[m].mean()), 3)}
        for name, label in (("prev", "No-skill baseline"), ("lin", "Fire-weather logistic"), ("cat", "CatBoost, all features")):
            p = preds[name][m]
            res[name] = {
                "label": label,
                "roc_auc": round(float(roc_auc_score(y_cls[m], p)), 3) if name != "prev" else 0.5,
                "avg_precision": round(float(average_precision_score(y_cls[m], p)), 3),
                "brier": round(float(brier_score_loss(y_cls[m], p)), 4),
            }
        for name, label in (("reg_median", "Median baseline"), ("reg_lin", "Fire-weather linear"), ("reg_cat", "CatBoost, all features")):
            p = preds[name][m]
            res[name] = {
                "label": label,
                "mae_log10": round(float(mean_absolute_error(y_reg[m], p)), 3),
                "spearman": round(float(spearmanr(y_reg[m], p).statistic), 3) if name != "reg_median" else 0.0,
            }
        metrics[scheme] = res
        oof[scheme] = preds
        print(f"{scheme:9s} n={res['n_test']:5d}  AUC lin {res['lin']['roc_auc']:.3f} cat {res['cat']['roc_auc']:.3f} | "
              f"AP prev {res['prev']['avg_precision']:.3f} lin {res['lin']['avg_precision']:.3f} cat {res['cat']['avg_precision']:.3f} | "
              f"MAE log10 med {res['reg_median']['mae_log10']:.3f} cat {res['reg_cat']['mae_log10']:.3f}")
    return metrics, oof


def explain(df: pd.DataFrame) -> dict:
    y_cls = (df.area_ha >= LARGE_HA).astype(int)
    model = cat_clf().fit(df[ALL], y_cls)
    reg = cat_reg().fit(df[ALL], np.log10(df.area_ha))
    OUT.mkdir(parents=True, exist_ok=True)
    model.save_model(str(OUT / "catboost_large.cbm"))
    reg.save_model(str(OUT / "catboost_area.cbm"))
    sv = shap.TreeExplainer(model).shap_values(df[ALL])  # log-odds contributions
    mean_abs = np.abs(sv).mean(axis=0)
    order = np.argsort(-mean_abs)
    importance = [{"feature": ALL[i], "label": LABELS[ALL[i]], "group": GROUP_OF[ALL[i]],
                   "mean_abs_shap": round(float(mean_abs[i]), 4)} for i in order]
    group_imp = {g: round(float(sum(mean_abs[ALL.index(f)] for f in fs)), 4) for g, fs in FEATURES.items()}
    dependence = {}
    for i in order[:12]:
        f = ALL[i]
        vals = df[f].to_numpy()
        ok = np.isfinite(vals)
        dependence[f] = {"x": np.round(vals[ok], 3).tolist(), "shap": np.round(sv[ok, i], 4).tolist()}
    return {"importance": importance, "group_importance": group_imp, "dependence": dependence, "shap": sv,
            "expected_value": float(np.ravel(shap.TreeExplainer(model).expected_value)[0])}


def main() -> None:
    table = pd.read_csv(PROCESSED / "model_table.csv")
    df = table[~table.flagged & table.area_ha.gt(0) & table.elevation_m.notna()].reset_index(drop=True)
    print(f"{len(df)} fires used ({len(table) - len(df)} excluded: flagged, zero area or outside the grid); "
          f"{(df.area_ha >= LARGE_HA).mean():.1%} are >= {LARGE_HA} ha")
    metrics, oof = evaluate(df)
    ex = explain(df)

    per_fire = []
    for i, r in df.iterrows():
        contrib = sorted(((ALL[j], float(ex["shap"][i, j])) for j in range(len(ALL))), key=lambda t: -abs(t[1]))[:6]
        per_fire.append({
            "fire_id": r.fire_id,
            "p_large_spatial_oof": round(float(oof["spatial"]["cat"][i]), 3),
            "pred_area_ha_spatial_oof": round(float(10 ** oof["spatial"]["reg_cat"][i]), 1),
            "top_shap": [{"feature": f, "label": LABELS[f], "value": None if pd.isna(r[f]) else round(float(r[f]), 2),
                          "shap": round(s, 3)} for f, s in contrib],
        })
    results = {
        "task": {"large_ha": LARGE_HA, "n_fires": len(df), "positive_rate": round(float((df.area_ha >= LARGE_HA).mean()), 3),
                 "years": [int(df.year.min()), int(df.year.max())]},
        "features": {g: [{"feature": f, "label": LABELS[f]} for f in fs] for g, fs in FEATURES.items()},
        "baseline_features": BASELINE_FEATURES,
        "metrics": metrics,
        "importance": ex["importance"],
        "group_importance": ex["group_importance"],
        "dependence": ex["dependence"],
        "expected_log_odds": ex["expected_value"],
        "per_fire": per_fire,
        "caveats": [
            "Associations, not causes. SHAP shows how the model uses a feature, not what would happen if it changed.",
            "Fires are located by an interior point of the burned area, not the ignition point, which is unknown.",
            f"EFFIS mainly maps fires over ~30 ha, so 'large' (>= {LARGE_HA} ha) means large among mapped fires.",
            "Weather is ERA5 reanalysis at ~25 km resolution, describing the region, not the fire site.",
            "Land cover is WorldCover 2021: for earlier fires it may show the landscape after burning. The temporal test (2023+) avoids this.",
            "Suppression effort, ignition cause and fuel moisture on the ground are not observed and are not in the model.",
        ],
    }
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "results.json").write_text(json.dumps(results))
    print("top features:", [d["feature"] for d in ex["importance"][:10]])
    print("group importance:", ex["group_importance"])


if __name__ == "__main__":
    main()
