"""Evaluation & efficiency benchmarking (BUILD_PROMPT.md Section 5 Part A).

Evaluates either a PyTorch checkpoint (.pth) or a deployed ONNX model (.onnx)
and outputs accuracy, precision, recall, F1, ECE, latency (mean/p50/p95 ms/img),
throughput (images/sec), and confusion matrix JSON/plot.
"""

import argparse
import json
import os
import time

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

from calibrate import ece_score
from dataset import CLASS_NAMES, get_dataloaders


def _softmax(logits: np.ndarray) -> np.ndarray:
    shifted = logits - logits.max(axis=1, keepdims=True)
    exps = np.exp(shifted)
    return exps / exps.sum(axis=1, keepdims=True)


def _compute_metrics(probs: np.ndarray, labels: np.ndarray, latencies_ms: list[float], model_label: str, out_dir: str):
    preds = probs.argmax(axis=1)
    num_classes = len(CLASS_NAMES)

    acc = float((preds == labels).mean()) if len(labels) else 0.0
    ece = float(ece_score(probs, labels)) if len(labels) else 0.0

    cm = np.zeros((num_classes, num_classes), dtype=int)
    for p, t in zip(preds, labels):
        cm[int(t), int(p)] += 1

    per_class = {}
    for i, name in enumerate(CLASS_NAMES):
        tp = int(cm[i, i])
        fp = int(cm[:, i].sum() - tp)
        fn = int(cm[i, :].sum() - tp)
        prec = tp / (tp + fp) if (tp + fp) else 0.0
        rec = tp / (tp + fn) if (tp + fn) else 0.0
        f1 = 2 * prec * rec / (prec + rec) if (prec + rec) else 0.0
        per_class[name] = {
            "precision": round(prec, 4),
            "recall": round(rec, 4),
            "f1": round(f1, 4),
            "support": int(cm[i, :].sum()),
        }

    macro_p = float(np.mean([v["precision"] for v in per_class.values()]))
    macro_r = float(np.mean([v["recall"] for v in per_class.values()]))
    macro_f1 = float(np.mean([v["f1"] for v in per_class.values()]))

    mean_ms = float(np.mean(latencies_ms)) if latencies_ms else 0.0
    p50_ms = float(np.percentile(latencies_ms, 50)) if latencies_ms else 0.0
    p95_ms = float(np.percentile(latencies_ms, 95)) if latencies_ms else 0.0
    throughput = (1000.0 / mean_ms) if mean_ms > 0 else 0.0

    metrics = {
        "model": model_label,
        "samples": int(len(labels)),
        "accuracy": round(acc, 4),
        "ece": round(ece, 4),
        "macro_precision": round(macro_p, 4),
        "macro_recall": round(macro_r, 4),
        "macro_f1": round(macro_f1, 4),
        "latency_ms": {
            "mean_per_image": round(mean_ms, 3),
            "p50_per_image": round(p50_ms, 3),
            "p95_per_image": round(p95_ms, 3),
            "images_per_sec": round(throughput, 2),
        },
        "per_class": per_class,
        "confusion_matrix": cm.tolist(),
        "class_names": CLASS_NAMES,
    }

    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, "metrics.json"), "w", encoding="utf-8") as f:
        json.dump(metrics, f, indent=2)

    fig, ax = plt.subplots(figsize=(6, 5))
    im = ax.imshow(cm, interpolation="nearest", cmap=plt.cm.Blues)
    ax.figure.colorbar(im, ax=ax)
    ax.set(
        xticks=np.arange(num_classes),
        yticks=np.arange(num_classes),
        xticklabels=CLASS_NAMES,
        yticklabels=CLASS_NAMES,
        ylabel="True label",
        xlabel="Predicted label",
        title=f"Confusion Matrix ({model_label})",
    )
    plt.setp(ax.get_xticklabels(), rotation=45, ha="right", rotation_mode="anchor")
    threshold = cm.max() / 2 if cm.size else 0
    for i in range(num_classes):
        for j in range(num_classes):
            ax.text(
                j, i, cm[i, j],
                ha="center", va="center",
                color="white" if cm[i, j] > threshold else "black",
            )
    fig.tight_layout()
    fig.savefig(os.path.join(out_dir, "confusion_matrix.png"), dpi=150)
    plt.close(fig)

    summary = {k: v for k, v in metrics.items() if k not in ("per_class", "confusion_matrix")}
    print(json.dumps(summary, indent=2))
    return metrics


def evaluate_onnx(onnx_path: str, data_root: str, out_dir: str = "./eval_output"):
    import onnxruntime as ort

    _, _, test_dl = get_dataloaders(data_root, batch_size=64)
    sess = ort.InferenceSession(onnx_path, providers=["CPUExecutionProvider"])
    input_name = sess.get_inputs()[0].name

    all_probs, all_labels, latencies_ms = [], [], []
    for x, y in test_dl:
        arr = x.numpy().astype(np.float32)
        t0 = time.perf_counter()
        logits = sess.run(None, {input_name: arr})[0]
        dt_ms = (time.perf_counter() - t0) * 1000.0
        per_img = dt_ms / max(1, len(arr))
        latencies_ms.extend([per_img] * len(arr))
        all_probs.append(_softmax(logits))
        all_labels.append(y.numpy())

    probs = np.concatenate(all_probs)
    labels = np.concatenate(all_labels)
    return _compute_metrics(probs, labels, latencies_ms, f"onnx:{os.path.basename(onnx_path)}", out_dir)


def evaluate(
    model_path: str,
    data_root: str,
    model_name: str = "mobilenetv2",
    calibrated: bool = False,
    device: str | None = None,
    out_dir: str = "./eval_output",
):
    import torch
    from calibrate import TemperatureScaling
    from train import build_model

    device = device or ("cuda" if torch.cuda.is_available() else "cpu")
    _, _, test_dl = get_dataloaders(data_root, batch_size=64)
    num_classes = len(CLASS_NAMES)

    base = build_model(model_name, num_classes, pretrained=False).to(device)
    if calibrated:
        ts = TemperatureScaling(base).to(device)
        ts.load_state_dict(torch.load(model_path, map_location=device))
        model = ts
    else:
        base.load_state_dict(torch.load(model_path, map_location=device))
        model = base
    model.eval()

    all_probs, all_labels, latencies_ms = [], [], []
    with torch.no_grad():
        for x, y in test_dl:
            x = x.to(device)
            t0 = time.perf_counter()
            logits = model(x)
            if device == "cuda":
                torch.cuda.synchronize()
            dt_ms = (time.perf_counter() - t0) * 1000.0
            per_img = dt_ms / max(1, x.size(0))
            latencies_ms.extend([per_img] * x.size(0))
            probs = torch.softmax(logits, dim=1)
            all_probs.append(probs.cpu().numpy())
            all_labels.append(y.numpy())

    probs = np.concatenate(all_probs)
    labels = np.concatenate(all_labels)
    label = f"{model_name}{'_calibrated' if calibrated else ''}"
    return _compute_metrics(probs, labels, latencies_ms, label, out_dir)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--model-path", default=None, help="PyTorch .pth checkpoint")
    parser.add_argument("--onnx-path", default=None, help="Exported .onnx model to benchmark")
    parser.add_argument("--data-root", default="./data")
    parser.add_argument("--model", default="mobilenetv2")
    parser.add_argument("--calibrated", action="store_true")
    parser.add_argument("--out-dir", default="./eval_output")
    args = parser.parse_args()

    if args.onnx_path:
        evaluate_onnx(args.onnx_path, args.data_root, out_dir=args.out_dir)
    elif args.model_path:
        evaluate(args.model_path, args.data_root, args.model, args.calibrated, out_dir=args.out_dir)
    else:
        raise SystemExit("Provide either --model-path or --onnx-path")
