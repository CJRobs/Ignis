"""Fire likelihood per hexagon and month: how likely is a mapped wildfire to start here this month?

Usage:
    python -m ml.occurrence

Data: data/processed/hex/hex_month.csv.gz (pipeline/hexcells.py), one row per H3 resolution-7
hexagon (~5.2 km²) and month from January 2017. Target: an EFFIS-mapped fire's interior point falls
in the hexagon and its first mapped date in the month.

Models
- seasonal: the training rate of each calendar month, the same everywhere. Tests whether anything
  beats "August is bad".
- seasonal + history: logistic regression on the calendar month and past satellite fire activity
  around the hexagon. Tests whether anything beats "August is bad, and so is this valley".
- CatBoost on all inputs (season, month's weather, climate, terrain, land cover, access, history).
No class weights: the outputs are meant to be read as probabilities, so they are left calibrated.

Validation (the scores that matter are on data the model did not see)
- temporal: train 2017-2022, test 2023 onwards: the next-seasons test
- spatial: 5 folds grouped by 20 km blocks: places the model never saw
Metrics: ROC AUC, average precision (compare with the base rate), Brier score, the share of fires
captured by the 10% of hexagon-months ranked riskiest, and expected vs observed fire counts.

CAUSAL CAVEAT: associations, not causes. Many inputs stand in for things that are not measured,
above all where people burn pasture and stubble. "Probability" means the model's estimate of the
chance of a MAPPED fire (EFFIS maps mainly fires over ~30 ha), given the month's actual weather.

Outputs in data/processed/occurrence/: results.json (metrics, importance, calibration, seasonal
profile), occurrence.cbm (model on all data), predictions.npz (per hexagon and month: the fitted
probability and the spatial out-of-fold probability; plus the typical month, 2017-2025 average).
"""
import gzip
import json

import numpy as np
import pandas as pd
from catboost import CatBoostClassifier, Pool
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score, brier_score_loss, log_loss, roc_auc_score
from sklearn.model_selection import GroupKFold
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler
from sklearn.compose import ColumnTransformer

from pipeline.config import PROCESSED

DATA = PROCESSED / "hex" / "hex_month.csv.gz"
OUT = PROCESSED / "occurrence"
SEED = 42
TEST_FROM = 2023
BLOCK_M = 20_000

FEATURES = {
    "season": ["cal_month", "month_sin", "month_cos"],
    "weather": ["tmax_mean_c", "tmax_anom_c", "tmax_est_c", "rhmin_mean_pct", "wind_max_mean_kmh", "precip_mm",
                "precip_ratio", "precip_est_mm", "precip_prev3m_mm", "fwi_mean", "fwi_p90", "fwi_ge30_days", "dc_mean",
                "wind_from_sin", "wind_from_cos", "wind_steadiness", "wind_upslope"],
    "climate": ["clim_tmax_c", "clim_precip_mm"],
    "terrain": ["elev_mean_m", "elev_std_m", "elev_range_m", "slope_mean_deg", "slope_p90_deg", "northness",
                "eastness", "dist_sea_km"],
    "land_cover": ["lc_tree", "lc_shrub", "lc_grass", "lc_crop", "lc_built", "lc_bare", "lc_water", "lc_wetland",
                   "burnable", "land_frac"],
    "human": ["pop", "dist_road_m", "dist_major_road_m", "dist_built_m", "dist_crop_m"],
    "history": ["modis_hex_prev5y", "modis_10km_prev5y", "modis_10km_samemonth_prev5y", "viirs_hex_prev3y",
                "viirs_10km_prev3y", "effis_hex_prev12m", "effis_10km_prev12m"],
}
ALL = [f for fs in FEATURES.values() for f in fs]
GROUP_OF = {f: g for g, fs in FEATURES.items() for f in fs}
LABELS = {
    "cal_month": "Calendar month", "month_sin": "Season (sine)", "month_cos": "Season (cosine)",
    "tmax_mean_c": "Max temperature, month mean (ERA5)", "tmax_anom_c": "Max temperature anomaly",
    "tmax_est_c": "Max temperature, downscaled", "rhmin_mean_pct": "Min humidity, month mean",
    "wind_max_mean_kmh": "Max wind, month mean", "precip_mm": "Rain in the month (ERA5)",
    "precip_ratio": "Rain vs normal for the month", "precip_est_mm": "Rain in the month, downscaled",
    "precip_prev3m_mm": "Rain in the previous 3 months", "fwi_mean": "Fire Weather Index, month mean",
    "fwi_p90": "Fire Weather Index, 90th percentile day", "fwi_ge30_days": "Days with FWI ≥ 30",
    "dc_mean": "Drought Code, month mean", "clim_tmax_c": "Normal max temperature (CHELSA)",
    "clim_precip_mm": "Normal rain for the month (CHELSA)", "elev_mean_m": "Altitude, mean",
    "elev_std_m": "Altitude, spread", "elev_range_m": "Altitude range", "slope_mean_deg": "Slope, mean",
    "slope_p90_deg": "Slope, steepest 10%", "northness": "North-facing", "eastness": "East-facing",
    "dist_sea_km": "Distance to sea", "lc_tree": "Tree cover share", "lc_shrub": "Shrub share",
    "lc_grass": "Grassland share", "lc_crop": "Cropland share", "lc_built": "Built-up share", "lc_bare": "Bare ground share",
    "lc_water": "Water share", "lc_wetland": "Wetland share", "burnable": "Burnable share", "land_frac": "Share of hexagon on land",
    "pop": "Population", "dist_road_m": "Distance to any road", "dist_major_road_m": "Distance to main road",
    "dist_built_m": "Distance to built-up land", "dist_crop_m": "Distance to farmland",
    "wind_from_sin": "Wind from the east (+) or west (−)", "wind_from_cos": "Wind from the north (+) or south (−)",
    "wind_steadiness": "Wind direction steadiness", "wind_upslope": "Wind blowing up the slopes", "modis_hex_prev5y": "Satellite fire detections here, previous 5 years",
    "modis_10km_prev5y": "Satellite fire detections within 10 km, previous 5 years",
    "modis_10km_samemonth_prev5y": "Detections within 10 km, same month, previous 5 years",
    "viirs_hex_prev3y": "VIIRS detections here, previous 3 years", "viirs_10km_prev3y": "VIIRS detections within 10 km, previous 3 years",
    "effis_hex_prev12m": "Mapped fires here, previous 12 months", "effis_10km_prev12m": "Mapped fires within 10 km, previous 12 months",
}
CAT_PARAMS = dict(iterations=700, depth=6, learning_rate=0.06, l2_leaf_reg=5, random_seed=SEED, verbose=0,
                  thread_count=-1, allow_writing_files=False)


def load() -> pd.DataFrame:
    with gzip.open(DATA, "rt") as fh:
        df = pd.read_csv(fh)
    return df


def fit_cat(X, y) -> CatBoostClassifier:
    m = CatBoostClassifier(**CAT_PARAMS)
    m.fit(X, y)
    return m


def history_baseline():
    pre = ColumnTransformer([
        ("month", OneHotEncoder(handle_unknown="ignore"), ["cal_month"]),
        ("hist", StandardScaler(), ["log_modis10", "log_modis10_m", "land_frac"]),
    ])
    return make_pipeline(pre, LogisticRegression(max_iter=2000))


def with_logs(df: pd.DataFrame) -> pd.DataFrame:
    d = df[["cal_month", "land_frac"]].copy()
    d["log_modis10"] = np.log1p(df.modis_10km_prev5y)
    d["log_modis10_m"] = np.log1p(df.modis_10km_samemonth_prev5y)
    return d


def scores(y, p) -> dict:
    y, p = np.asarray(y), np.clip(np.asarray(p), 1e-6, 1 - 1e-6)
    top = p >= np.quantile(p, 0.9)
    return {"roc_auc": round(float(roc_auc_score(y, p)), 4), "avg_precision": round(float(average_precision_score(y, p)), 4),
            "brier": round(float(brier_score_loss(y, p)), 6), "log_loss": round(float(log_loss(y, p)), 5),
            "recall_top10": round(float(y[top].sum() / max(1, y.sum())), 4),
            "expected_fires": round(float(p.sum()), 1), "observed_fires": int(y.sum())}


def evaluate(df: pd.DataFrame, train: np.ndarray, test: np.ndarray) -> tuple[dict, np.ndarray]:
    tr, te = df[train], df[test]
    season = tr.groupby("cal_month").y_fire.mean()
    p_season = te.cal_month.map(season).to_numpy()
    hb = history_baseline().fit(with_logs(tr), tr.y_fire)
    p_hist = hb.predict_proba(with_logs(te))[:, 1]
    cat = fit_cat(tr[ALL], tr.y_fire)
    p_cat = cat.predict_proba(te[ALL])[:, 1]
    return {
        "n_test": int(len(te)), "base_rate": round(float(te.y_fire.mean()), 6),
        "season": {"label": "Seasonal rate only", **scores(te.y_fire, p_season)},
        "history": {"label": "Season + past satellite fires", **scores(te.y_fire, p_hist)},
        "cat": {"label": "CatBoost, all inputs", **scores(te.y_fire, p_cat)},
    }, p_cat


def calibration(y, p, bins=10) -> list[dict]:
    q = pd.qcut(pd.Series(p).rank(method="first"), bins, labels=False)
    out = []
    for b in range(bins):
        s = q == b
        out.append({"bin": b + 1, "mean_pred": round(float(np.mean(p[s])), 6), "observed": round(float(np.mean(np.asarray(y)[s])), 6), "n": int(s.sum())})
    return out


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    df = load()
    df = df.dropna(subset=["fwi_mean"]).reset_index(drop=True)
    print(f"{len(df):,} hexagon-months, {df.h3.nunique():,} hexagons, {df.month.min()} to {df.month.max()}; "
          f"{df.y_fire.sum():,} with a mapped fire ({df.y_fire.mean():.3%})")
    metrics = {}

    # Temporal: train 2017-2022, test 2023 onwards.
    train, test = (df.year < TEST_FROM).to_numpy(), (df.year >= TEST_FROM).to_numpy()
    metrics["temporal"], p_temporal = evaluate(df, train, test)
    te = df[test].assign(p=p_temporal)
    monthly = te.groupby("cal_month").agg(observed=("y_fire", "sum"), expected=("p", "sum")).round(1)
    by_year = te.groupby("year").agg(observed=("y_fire", "sum"), expected=("p", "sum")).round(1)
    calib_temporal = calibration(te.y_fire, te.p)

    # Spatial: 5 folds grouped by 20 km blocks.
    static = pd.read_csv(PROCESSED / "hex" / "hex_static.csv", usecols=["h3", "x", "y"])
    blocks = df[["h3"]].merge(static, on="h3", how="left")
    groups = (blocks.x // BLOCK_M).astype(int).astype(str) + "_" + (blocks.y // BLOCK_M).astype(int).astype(str)
    oof = np.zeros(len(df))
    parts = []
    for k, (tr_i, te_i) in enumerate(GroupKFold(n_splits=5).split(df, df.y_fire, groups)):
        tr_m = np.zeros(len(df), bool); tr_m[tr_i] = True
        te_m = np.zeros(len(df), bool); te_m[te_i] = True
        m, p = evaluate(df, tr_m, te_m)
        oof[te_i] = p
        parts.append(m)
        print(f"  spatial fold {k + 1}: AUC {m['cat']['roc_auc']:.3f} (seasonal {m['season']['roc_auc']:.3f})")
    metrics["spatial"] = {"n_test": int(len(df)), "base_rate": round(float(df.y_fire.mean()), 6)}
    season_oof = np.zeros(len(df)); hist_oof = np.zeros(len(df))
    for tr_i, te_i in GroupKFold(n_splits=5).split(df, df.y_fire, groups):
        tr = df.iloc[tr_i]
        season_oof[te_i] = df.iloc[te_i].cal_month.map(tr.groupby("cal_month").y_fire.mean()).to_numpy()
        hist_oof[te_i] = history_baseline().fit(with_logs(tr), tr.y_fire).predict_proba(with_logs(df.iloc[te_i]))[:, 1]
    metrics["spatial"]["season"] = {"label": "Seasonal rate only", **scores(df.y_fire, season_oof)}
    metrics["spatial"]["history"] = {"label": "Season + past satellite fires", **scores(df.y_fire, hist_oof)}
    metrics["spatial"]["cat"] = {"label": "CatBoost, all inputs", **scores(df.y_fire, oof)}

    for s in ("temporal", "spatial"):
        m = metrics[s]
        print(f"{s:9s} n={m['n_test']:,} base {m['base_rate']:.4f} | AUC season {m['season']['roc_auc']:.3f} "
              f"history {m['history']['roc_auc']:.3f} cat {m['cat']['roc_auc']:.3f} | AP season {m['season']['avg_precision']:.4f} "
              f"history {m['history']['avg_precision']:.4f} cat {m['cat']['avg_precision']:.4f} | top-10% recall cat {m['cat']['recall_top10']:.2f}")
    print("temporal test, expected vs observed by year:\n" + by_year.to_string())

    # Final model on everything, SHAP on all fires plus a random sample of the rest.
    final = fit_cat(df[ALL], df.y_fire)
    final.save_model(str(OUT / "occurrence.cbm"))
    p_all = final.predict_proba(df[ALL])[:, 1]
    rng = np.random.default_rng(SEED)
    idx = np.concatenate([np.flatnonzero(df.y_fire == 1), rng.choice(np.flatnonzero(df.y_fire == 0), 30_000, replace=False)])
    sv = final.get_feature_importance(Pool(df.loc[idx, ALL]), type="ShapValues")[:, :-1]
    mean_abs = np.abs(sv).mean(0)
    order = np.argsort(-mean_abs)
    importance = [{"feature": ALL[i], "label": LABELS[ALL[i]], "group": GROUP_OF[ALL[i]], "mean_abs_shap": round(float(mean_abs[i]), 4)} for i in order]
    group_imp = {g: round(float(sum(mean_abs[ALL.index(f)] for f in fs)), 4) for g, fs in FEATURES.items()}
    dep = {}
    for i in order[:12]:
        f = ALL[i]
        pick = rng.choice(len(idx), min(1500, len(idx)), replace=False)
        x = df.loc[idx, f].to_numpy()[pick]
        dep[f] = {"x": [None if np.isnan(v) else round(float(v), 3) for v in x], "shap": [round(float(v), 3) for v in sv[pick, i]]}

    # Predictions as hexagon x month matrices.
    cells = sorted(df.h3.unique())
    months = sorted(df.month.unique())
    ci = {c: i for i, c in enumerate(cells)}
    mi = {m: i for i, m in enumerate(months)}
    P = np.full((len(cells), len(months)), np.nan, dtype="float32")
    O = np.full_like(P, np.nan)
    Y = np.zeros(P.shape, dtype="int8")
    r, c = df.h3.map(ci).to_numpy(), df.month.map(mi).to_numpy()
    P[r, c], O[r, c], Y[r, c] = p_all, oof, df.y_fire.to_numpy()
    full_years = [m for m in months if int(m[:4]) <= 2025]
    typical = np.stack([np.nanmean(P[:, [mi[m] for m in full_years if int(m[5:7]) == k]], axis=1) for k in range(1, 13)], axis=1)
    np.savez_compressed(OUT / "predictions.npz", cells=np.array(cells), months=np.array(months), p=P, p_spatial_oof=O,
                        observed=Y, typical=typical.astype("float32"))

    # Typical-month explanations per hexagon: SHAP (log-odds) and input values averaged over 2017-2025.
    full = df[df.year <= 2025]
    sv_full = final.get_feature_importance(Pool(full[ALL]), type="ShapValues")
    key = full.h3.map(ci).to_numpy() * 12 + (full.cal_month.to_numpy() - 1)
    n_keys = len(cells) * 12
    counts = np.bincount(key, minlength=n_keys).astype("float64")
    counts[counts == 0] = np.nan

    def mean_by_key(values: np.ndarray) -> np.ndarray:
        return np.stack([np.bincount(key, weights=np.nan_to_num(values[:, j]), minlength=n_keys) / counts
                         for j in range(values.shape[1])], axis=1).reshape(len(cells), 12, values.shape[1]).astype("float32")

    np.savez_compressed(OUT / "explain.npz", cells=np.array(cells), features=np.array(ALL),
                        shap=mean_by_key(sv_full[:, :-1]), values=mean_by_key(full[ALL].to_numpy(dtype="float64")),
                        expected_value=np.float32(sv_full[0, -1]))

    season_profile = [{"month": k, "observed_rate": round(float(df[df.cal_month == k].y_fire.mean()), 6),
                       "mean_pred": round(float(typical[:, k - 1].mean()), 6)} for k in range(1, 13)]
    results = {
        "task": {"unit": "H3 resolution-7 hexagon (~5.2 km²) and calendar month", "target": "an EFFIS-mapped wildfire starts in the hexagon that month",
                 "n_rows": int(len(df)), "n_cells": len(cells), "first_month": months[0], "last_month": months[-1],
                 "n_fires": int(df.y_fire.sum()), "base_rate": round(float(df.y_fire.mean()), 6), "test_from": TEST_FROM},
        "features": {g: [{"feature": f, "label": LABELS[f]} for f in fs] for g, fs in FEATURES.items()},
        "metrics": metrics, "importance": importance, "group_importance": group_imp, "dependence": dep,
        "calibration_temporal": calib_temporal,
        "temporal_by_month": [{"month": int(k), **v} for k, v in monthly.to_dict("index").items()],
        "temporal_by_year": [{"year": int(k), **v} for k, v in by_year.to_dict("index").items()],
        "season_profile": season_profile,
        "caveats": [
            "Associations, not causes. Past fire activity and land cover stand in for where people burn pasture and stubble, which is not measured.",
            "The target is a MAPPED fire (EFFIS maps mainly fires over about 30 ha). Small fires and agricultural burns are mostly not counted.",
            "Fire location is the burned area's interior point, not the ignition point (unknown).",
            "Weather is the month's actual ERA5 weather at a 0.5° point (about 50 km), downscaled with CHELSA normals. Maps of a past month are hindcasts, not forecasts.",
            "EFFIS mapping completeness may vary between years; 2016 is excluded as the archive's first, sparse year.",
            "WorldCover land cover is from 2021 and labels much maquis as tree or grass.",
        ],
    }
    (OUT / "results.json").write_text(json.dumps(results, allow_nan=False, default=float))
    print(f"top features: {[d['feature'] for d in importance[:10]]}")
    print(f"group importance: {group_imp}")
    print("typical month, mean probability per hexagon:", [round(float(typical[:, k].mean()), 5) for k in range(12)])


if __name__ == "__main__":
    main()
