"""Future waterlogging / obstacle risk predictor (BUILD_PROMPT.md Section 5 Part B).

Trains a tabular classifier (XGBoost or LogisticRegression) on:
- historical hazard_clusters frequency per road_edge
- road elevation/slope proxies
- time-of-day
- rainfall intensity (mocked Open-Meteo / IMD)

Saves a joblib model for inference.
"""

import argparse
import csv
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
from sklearn.metrics import average_precision_score, recall_score, roc_auc_score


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


def load_labeled_csv(path: str):
    """Load observed segment outcomes; label=1 means hazardous in the horizon."""
    required = {"cluster_freq", "elevation", "hour", "rainfall_mm", "label"}
    samples = []
    with open(path, newline="", encoding="utf-8-sig") as source:
        reader = csv.DictReader(source)
        missing = required - set(reader.fieldnames or [])
        if missing:
            raise ValueError(f"Training CSV is missing columns: {', '.join(sorted(missing))}")
        for line, record in enumerate(reader, start=2):
            try:
                hour = int(record["hour"]) % 24
                features = [
                    float(record["cluster_freq"]),
                    float(record["elevation"]),
                    np.sin(2 * np.pi * hour / 24),
                    np.cos(2 * np.pi * hour / 24),
                    float(record["rainfall_mm"]),
                ]
                label = int(record["label"])
                if label not in (0, 1):
                    raise ValueError("label must be 0 or 1")
                samples.append((record.get("observed_at", ""), features, label))
            except (TypeError, ValueError) as exc:
                raise ValueError(f"Invalid training row at CSV line {line}: {exc}") from exc
    if len(samples) < 100 or len({sample[2] for sample in samples}) < 2:
        raise ValueError("Need at least 100 labeled examples and at least two examples per class")
    chronological = all(sample[0] for sample in samples)
    if chronological:
        samples.sort(key=lambda sample: sample[0])
    features = np.asarray([sample[1] for sample in samples], dtype=float)
    labels = np.asarray([sample[2] for sample in samples], dtype=int)
    return features, labels, chronological


def train(data_path: str | None = None, use_xgb: bool = True,
          synthetic: bool = False,
          out_path: str = "forecast_model.joblib", test_size: float = 0.2):
    if data_path:
        if not os.path.exists(data_path):
            raise FileNotFoundError(data_path)
        X, y, chronological = load_labeled_csv(data_path)
    elif synthetic:
        X, y = build_synthetic_dataset()
        chronological = False
        print("WARNING: training on synthetic demo data; do not deploy this model.")
    else:
        raise ValueError("Provide --data-path with observed labeled data (or --synthetic for a demo only).")
    if data_path and chronological:
        split_at = max(1, min(len(y) - 1, int(len(y) * (1 - test_size))))
        Xtr, Xte, ytr, yte = X[:split_at], X[split_at:], y[:split_at], y[split_at:]
        if len(set(ytr)) < 2 or len(set(yte)) < 2:
            raise ValueError("Chronological holdout must contain both labels; add more dated observations")
    else:
        if data_path:
            print("WARNING: observed_at is missing; using random stratified holdout. Prefer chronological data.")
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
    probs = clf.predict_proba(Xte)[:, 1] if hasattr(clf, "predict_proba") else clf.predict(Xte)
    recall = recall_score(yte, probs >= 0.5, zero_division=0)
    pr_auc = average_precision_score(yte, probs)
    print(
        f"Forecast model trained. ROC-AUC={auc:.4f} "
        f"PR-AUC={pr_auc:.4f} Recall@0.5={recall:.4f} "
        f"(xgb={use_xgb and HAS_XGB})"
    )

    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    joblib.dump(clf, out_path)
    print(f"Saved forecast model to {out_path}")
    return clf


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-path", default=None, help="CSV with cluster_freq,elevation,hour,rainfall_mm,label")
    parser.add_argument("--synthetic", action="store_true", help="Use synthetic demo data; not suitable for deployment")
    parser.add_argument("--no-xgb", action="store_true")
    parser.add_argument("--out-path", default="forecast_model.joblib")
    args = parser.parse_args()
    train(data_path=args.data_path, use_xgb=not args.no_xgb,
          synthetic=args.synthetic, out_path=args.out_path)
