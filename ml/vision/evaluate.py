"""Evaluation & export metrics (BUILD_PROMPT.md Section 5 Part A).

Outputs accuracy, precision, recall, F1, ECE, confusion matrix JSON/plots.
"""

import os
import argparse
import json
import numpy as np
import torch
from torch.utils.data import DataLoader
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

from dataset import CLASS_NAMES, get_dataloaders
from calibrate import TemperatureScaling, ece_score
from train import build_model


def evaluate(model_path: str, data_root: str, model_name: str = "mobilenetv2",
             calibrated: bool = False, device: str = None,
             out_dir: str = "./eval_output"):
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

    all_probs, all_preds, all_labels = [], [], []
    with torch.no_grad():
        for x, y in test_dl:
            x = x.to(device)
            logits = model(x)
            if calibrated:
                probs = torch.softmax(logits, dim=1)
            else:
                probs = torch.softmax(logits, dim=1)
            all_probs.append(probs.cpu().numpy())
            all_preds.append(probs.argmax(1).cpu().numpy())
            all_labels.append(y.numpy())

    probs = np.concatenate(all_probs)
    preds = np.concatenate(all_preds)
    labels = np.concatenate(all_labels)

    acc = (preds == labels).mean()
    ece = ece_score(probs, labels)

    # Per-class precision / recall / f1
    cm = np.zeros((num_classes, num_classes), dtype=int)
    for p, t in zip(preds, labels):
        cm[t, p] += 1

    per_class = {}
    for i, name in enumerate(CLASS_NAMES):
        tp = cm[i, i]
        fp = cm[:, i].sum() - tp
        fn = cm[i, :].sum() - tp
        prec = tp / (tp + fp) if (tp + fp) else 0.0
        rec = tp / (tp + fn) if (tp + fn) else 0.0
        f1 = 2 * prec * rec / (prec + rec) if (prec + rec) else 0.0
        per_class[name] = {"precision": round(prec, 4), "recall": round(rec, 4), "f1": round(f1, 4)}

    macro_p = np.mean([v["precision"] for v in per_class.values()])
    macro_r = np.mean([v["recall"] for v in per_class.values()])
    macro_f1 = np.mean([v["f1"] for v in per_class.values()])

    metrics = {
        "accuracy": round(float(acc), 4),
        "ece": round(float(ece), 4),
        "macro_precision": round(float(macro_p), 4),
        "macro_recall": round(float(macro_r), 4),
        "macro_f1": round(float(macro_f1), 4),
        "per_class": per_class,
        "confusion_matrix": cm.tolist(),
        "class_names": CLASS_NAMES,
    }

    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, "metrics.json"), "w") as f:
        json.dump(metrics, f, indent=2)

    # Confusion matrix plot
    fig, ax = plt.subplots(figsize=(6, 5))
    im = ax.imshow(cm, interpolation="nearest", cmap=plt.cm.Blues)
    ax.figure.colorbar(im, ax=ax)
    ax.set(
        xticks=np.arange(num_classes), yticks=np.arange(num_classes),
        xticklabels=CLASS_NAMES, yticklabels=CLASS_NAMES,
        ylabel="True label", xlabel="Predicted label",
        title="Confusion Matrix",
    )
    plt.setp(ax.get_xticklabels(), rotation=45, ha="right", rotation_mode="anchor")
    for i in range(num_classes):
        for j in range(num_classes):
            ax.text(j, i, cm[i, j], ha="center", va="center",
                    color="white" if cm[i, j] > cm.max() / 2 else "black")
    fig.tight_layout()
    fig.savefig(os.path.join(out_dir, "confusion_matrix.png"), dpi=150)
    plt.close(fig)

    print(json.dumps({k: v for k, v in metrics.items() if k not in ("per_class", "confusion_matrix")}, indent=2))
    return metrics


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--model-path", required=True)
    parser.add_argument("--data-root", default="./data")
    parser.add_argument("--model", default="mobilenetv2")
    parser.add_argument("--calibrated", action="store_true")
    parser.add_argument("--out-dir", default="./eval_output")
    args = parser.parse_args()
    evaluate(args.model_path, args.data_root, args.model, args.calibrated, out_dir=args.out_dir)
