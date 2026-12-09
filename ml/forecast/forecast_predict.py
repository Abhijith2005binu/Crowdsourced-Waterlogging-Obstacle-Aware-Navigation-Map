"""Future-risk inference (BUILD_PROMPt.md Section 5 Part B).

Loads the trained forecast model and predicts P_future in [0, 1] for a road
segment over the next 1-6 hours, given cluster frequency + rainfall.
"""

import argparse
import os
import numpy as np
import joblib


def predict(model_path: str, cluster_freq: float, elevation: float,
            hour: int, rainfall_mm: float) -> float:
    if not os.path.exists(model_path):
        # Deterministic fallback proxy so the API always returns a value
        import math
        score = 0.4 * min(cluster_freq / 5, 1.0) + 0.3 * rainfall_mm / 20
        score += 0.2 * (1 if 10 <= hour <= 16 else 0)
        score -= 0.2 * (elevation - 50) / 50
        return float(max(0.0, min(1.0, 1 / (1 + math.exp(-score)))))

    clf = joblib.load(model_path)
    hour_sin = np.sin(2 * np.pi * hour / 24)
    hour_cos = np.cos(2 * np.pi * hour / 24)
    X = np.array([[cluster_freq, elevation, hour_sin, hour_cos, rainfall_mm]], dtype=float)
    if hasattr(clf, "predict_proba"):
        p = float(clf.predict_proba(X)[0][1])
    else:
        p = float(clf.predict(X)[0])
    return max(0.0, min(1.0, p))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--model-path", default="forecast_model.joblib")
    parser.add_argument("--cluster-freq", type=float, default=1.0)
    parser.add_argument("--elevation", type=float, default=50.0)
    parser.add_argument("--hour", type=int, default=14)
    parser.add_argument("--rainfall-mm", type=float, default=5.0)
    args = parser.parse_args()
    p = predict(args.model_path, args.cluster_freq, args.elevation,
                args.hour, args.rainfall_mm)
    print(f"Future risk probability: {p:.3f}")
