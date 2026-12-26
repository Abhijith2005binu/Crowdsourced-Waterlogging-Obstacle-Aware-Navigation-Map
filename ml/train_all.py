"""End-to-end GeoFlux ML training, calibration, evaluation, and export runner.

Places production artifacts directly in ./ml_models/, which docker-compose.yml
mounts into the backend container at /app/ml_models:ro:
  - ./ml_models/model.onnx
  - ./ml_models/forecast_model.joblib

Examples:
  # Real data training
  python ml/train_all.py --vision-data ./ml/vision/data --forecast-csv ./data/observed.csv --epochs 10

  # Smoke test pipeline with synthetic data
  python ml/train_all.py --bootstrap --epochs 3
"""

import argparse
import os
import subprocess
import sys

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
MODELS_DIR = os.path.join(REPO_ROOT, "ml_models")
VISION_DIR = os.path.join(REPO_ROOT, "ml", "vision")
FORECAST_DIR = os.path.join(REPO_ROOT, "ml", "forecast")


def _run(cmd: list[str], cwd: str) -> None:
    print(f"\n>>> {' '.join(cmd)} (cwd={cwd})")
    subprocess.run(cmd, cwd=cwd, check=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="Train & export GeoFlux Vision + Forecast models")
    parser.add_argument("--vision-data", default=os.path.join(VISION_DIR, "data"))
    parser.add_argument("--vision-model", default="mobilenetv2", choices=["mobilenetv2", "efficientnet_b0"])
    parser.add_argument("--epochs", type=int, default=5)
    parser.add_argument("--batch-size", type=int, default=32)
    parser.add_argument("--forecast-csv", default=None, help="CSV with cluster_freq,elevation,hour,rainfall_mm,label")
    parser.add_argument("--bootstrap", action="store_true", help="Run smoke test with synthetic demo data")
    parser.add_argument("--skip-vision", action="store_true")
    parser.add_argument("--skip-forecast", action="store_true")
    args = parser.parse_args()

    os.makedirs(MODELS_DIR, exist_ok=True)
    py = sys.executable

    if not args.skip_vision:
        vision_data = os.path.abspath(args.vision_data)
        pth = os.path.join(MODELS_DIR, "model.pth")
        cal_pth = os.path.join(MODELS_DIR, "calibrated_model.pth")
        onnx_path = os.path.join(MODELS_DIR, "model.onnx")
        eval_dir = os.path.join(VISION_DIR, "eval_output")

        train_cmd = [
            py, "train.py",
            "--data-root", vision_data,
            "--model", args.vision_model,
            "--epochs", str(args.epochs),
            "--batch-size", str(args.batch_size),
            "--save-path", pth,
        ]
        if args.bootstrap:
            train_cmd.append("--bootstrap")
        _run(train_cmd, cwd=VISION_DIR)

        _run([
            py, "calibrate.py",
            "--model-path", pth,
            "--data-root", vision_data,
            "--model", args.vision_model,
            "--out-path", cal_pth,
        ], cwd=VISION_DIR)

        _run([
            py, "export_onnx.py",
            "--model-path", cal_pth,
            "--model", args.vision_model,
            "--calibrated",
            "--out-path", onnx_path,
        ], cwd=VISION_DIR)

        _run([
            py, "evaluate.py",
            "--onnx-path", onnx_path,
            "--data-root", vision_data,
            "--out-dir", eval_dir,
        ], cwd=VISION_DIR)

    if not args.skip_forecast:
        out_joblib = os.path.join(MODELS_DIR, "forecast_model.joblib")
        f_cmd = [py, "forecast_train.py", "--out-path", out_joblib]
        if args.forecast_csv:
            f_cmd.extend(["--data-path", args.forecast_csv])
        elif args.bootstrap:
            f_cmd.append("--synthetic")
        else:
            raise SystemExit("Provide --forecast-csv for real training, or --bootstrap for a smoke test.")
        _run(f_cmd, cwd=FORECAST_DIR)

    print(f"\nDone! Artifacts ready in {MODELS_DIR}")


if __name__ == "__main__":
    main()
