"""Future waterlogging / obstacle risk predictor (BUILD_PROMPT.md Section 5 Part B).

Trains a tabular classifier (XGBoost or LogisticRegression) on:
- historical hazard_clusters frequency per road_edge
- road elevation/slope proxies
- time-of-day
- rainfall intensity (mocked Open-Meteo / IMD)

Saves a joblib model for inference.
"""

import argparse
import os
import numpy as np
import joblib

try:
    from xgboost import XGBClassifier
    HAS_XGB = True
except Exception:
    HAS_XGB = False

from sklearn.linear_model import LogisticRegression
from sklearn.model_selection import train_test_split
from sklearn.metrics import roc_auc_score


def build_synthetic_dataset(n_samples: int = 2000, seed: int = 42):
    """Synthetic training data so the pipeline runs without a live DB/rain API.

    Features: [cluster_freq, elevation, hour_sin, hour_cos, rainfall_mm]
    Label: future waterlogging/obstacle within horizon.
    """
    rng = np.random.default_rng(seed)
    cluster_freq = rng.exponential(scale=2.0, size=n_samples)
    elevation = rng.normal(50, 20, size=n_samples)
    hour = rng.integers(0, 24, size=n_samples)
    hour_sin = np.sin(2 * np.pi * hour / 24)
    hour_cos = np.cos(2 * np.pi * hour / 24)
    rainfall = rng.exponential(scale=5.0, size=n_samples)

    # Higher risk with more clusters, lower elevation, night/early morning, heavy rain
    logit = (
        0.6 * np.minimum(cluster_freq, 10) / 10
        - 0.4 * (elevation - 50) / 50
        + 0.5 * rainfall / 20
        + 0.3 * ((hour >= 10) & (hour <= 16)).astype(float)  # monsoon afternoon
    )
    prob = 1 / (1 + np.exp(-logit))
    label = (rng.random(n_samples) < prob).astype(int)

    X = np.stack([cluster_freq, elevation, hour_sin, hour_cos, rainfall], axis=1)
    return X, label


def train(data_path: str | None = None, use_xgb: bool = True,
          out_path: str = "forecast_model.joblib", test_size: float = 0.2):
    if data_path and os.path.exists(data_path):
        # Real DB-backed loader would go here (join hazard_clusters + road_edges + rainfall)
        raise NotImplementedError("DB-backed loader not implemented; use synthetic mode")
    X, y = build_synthetic_dataset()
    Xtr, Xte, ytr, yte = train_test_split(X, y, test_size=test_size, random_state=42, stratify=y)

    if use_xgb and HAS_XGB:
        clf = XGBClassifier(n_estimators=100, max_depth=4, learning_rate=0.1,
                            subsample=0.8, eval_metric="logloss", n_jobs=1)
    else:
        clf = LogisticRegression(max_iter=1000)

    clf.fit(Xtr, ytr)
    if hasattr(clf, "predict_proba"):
        auc = roc_auc_score(yte, clf.predict_proba(Xte)[:, 1])
    else:
        auc = float((clf.predict(Xte) == yte).mean())
    print(f"Forecast model trained. ROC-AUC={auc:.4f} (xgb={use_xgb and HAS_XGB})")

    joblib.dump(clf, out_path)
    print(f"Saved forecast model to {out_path}")
    return clf


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-path", default=None)
    parser.add_argument("--no-xgb", action="store_true")
    parser.add_argument("--out-path", default="forecast_model.joblib")
    args = parser.parse_args()
    train(data_path=args.data_path, use_xgb=not args.no_xgb, out_path=args.out_path)
