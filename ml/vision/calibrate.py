"""Temperature Scaling calibration (BUILD_PROMPt.md Section 5 Part A).

Applies temperature scaling on the validation set so softmax probabilities
are calibrated (e.g. 0.80 confidence ~= 80% empirical accuracy).
"""

import os
import argparse
import numpy as np
import torch
import torch.nn as nn
from torch.utils.data import DataLoader

from dataset import CLASS_NAMES, get_dataloaders


class TemperatureScaling(nn.Module):
    def __init__(self, model):
        super().__init__()
        self.model = model
        self.temperature = nn.Parameter(torch.ones(1) * 1.5)

    def forward(self, x):
        logits = self.model(x)
        return logits / self.temperature


def ece_score(probs, labels, n_bins=15):
    """Expected Calibration Error."""
    confidences = probs.max(axis=1)
    predictions = probs.argmax(axis=1)
    accuracies = (predictions == labels)
    ece = 0.0
    for b in range(n_bins):
        lo, hi = b / n_bins, (b + 1) / n_bins
        mask = (confidences > lo) & (confidences <= hi)
        if mask.sum() == 0:
            continue
        acc = accuracies[mask].mean()
        conf = confidences[mask].mean()
        ece += (mask.sum() / len(confidences)) * abs(acc - conf)
    return float(ece)


def calibrate(model_path: str, data_root: str, model_name: str = "mobilenetv2",
              device: str = None, out_path: str = "calibrated_model.pth"):
    from train import build_model
    device = device or ("cuda" if torch.cuda.is_available() else "cpu")
    _, val_dl, _ = get_dataloaders(data_root, batch_size=64)

    num_classes = len(CLASS_NAMES)
    base = build_model(model_name, num_classes, pretrained=False).to(device)
    base.load_state_dict(torch.load(model_path, map_location=device))
    base.eval()

    model = TemperatureScaling(base).to(device)

    # Collect logits + labels
    logits_list, labels_list = [], []
    with torch.no_grad():
        for x, y in val_dl:
            x = x.to(device)
            logits = base(x)
            logits_list.append(logits.cpu().numpy())
            labels_list.append(y.numpy())
    logits = np.concatenate(logits_list)
    labels = np.concatenate(labels_list)

    # Optimize temperature (minimize NLL)
    logits_t = torch.from_numpy(logits).to(device)
    labels_t = torch.from_numpy(labels).to(device)
    temp = nn.Parameter(torch.ones(1, device=device) * 1.5)
    opt = torch.optim.LBFGS([temp], lr=0.01, max_iter=100)
    ce = nn.CrossEntropyLoss()

    def closure():
        opt.zero_grad()
        loss = ce(logits_t / temp, labels_t)
        loss.backward()
        return loss

    opt.step(closure)
    t = temp.item()
    print(f"Optimal temperature: {t:.3f}")

    # Evaluate ECE before / after
    probs_before = np.exp(logits - logits.max(axis=1, keepdims=True))
    probs_before /= probs_before.sum(axis=1, keepdims=True)
    ece_before = ece_score(probs_before, labels)

    probs_after = np.exp(logits / t - (logits / t).max(axis=1, keepdims=True))
    probs_after /= probs_after.sum(axis=1, keepdims=True)
    ece_after = ece_score(probs_after, labels)

    print(f"ECE before: {ece_before:.4f} | after: {ece_after:.4f}")

    # Save temperature-scaled wrapper
    ts = TemperatureScaling(base)
    ts.temperature.data = torch.tensor([t])
    torch.save(ts.state_dict(), out_path)
    print(f"Saved calibrated model to {out_path}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--model-path", required=True)
    parser.add_argument("--data-root", default="./data")
    parser.add_argument("--model", default="mobilenetv2")
    parser.add_argument("--out-path", default="calibrated_model.pth")
    args = parser.parse_args()
    calibrate(args.model_path, args.data_root, args.model, out_path=args.out_path)
