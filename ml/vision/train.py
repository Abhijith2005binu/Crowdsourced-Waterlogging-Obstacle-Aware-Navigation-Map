"""Model training (BUILD_PROMPT.md Section 5 Part A).

Fine-tunes MobileNetV2 or EfficientNet-B0 with transfer learning:
- freeze early backbone, unfreeze top blocks
- cosine annealing LR
- weighted cross-entropy favouring high recall (minimise missed floods)
"""

import os
import argparse
import numpy as np
import torch
import torch.nn as nn
from torch.utils.data import DataLoader

from dataset import CLASS_NAMES, get_dataloaders, bootstrap_sample_dataset


def build_model(name: str = "mobilenetv2", num_classes: int = 6, pretrained: bool = True):
    if name == "mobilenetv2":
        import torchvision.models as models
        weights = models.MobileNet_V2_Weights.DEFAULT if pretrained else None
        m = models.mobilenet_v2(weights=weights)
        # Freeze early backbone
        for p in m.features[:14].parameters():
            p.requires_grad = False
        in_f = m.classifier[1].in_features
        m.classifier = nn.Sequential(
            nn.Dropout(0.2),
            nn.Linear(in_f, num_classes),
        )
        return m
    elif name == "efficientnet_b0":
        import torchvision.models as models
        weights = models.EfficientNet_B0_Weights.DEFAULT if pretrained else None
        m = models.efficientnet_b0(weights=weights)
        for p in m.features[:6].parameters():
            p.requires_grad = False
        in_f = m.classifier[1].in_features
        m.classifier = nn.Sequential(
            nn.Dropout(0.2),
            nn.Linear(in_f, num_classes),
        )
        return m
    else:
        raise ValueError(f"Unknown model {name}")


def train(
    data_root: str,
    model_name: str = "mobilenetv2",
    epochs: int = 5,
    batch_size: int = 32,
    lr: float = 1e-3,
    device: str = None,
    bootstrap: bool = False,
    save_path: str = "model.pth",
):
    if bootstrap:
        bootstrap_sample_dataset(data_root)

    device = device or ("cuda" if torch.cuda.is_available() else "cpu")
    train_dl, val_dl, _ = get_dataloaders(data_root, batch_size=batch_size)
    num_classes = len(CLASS_NAMES)

    model = build_model(model_name, num_classes).to(device)

    # Inverse-frequency class weights with a mild recall boost on flooded
    counts = np.zeros(num_classes, dtype=np.float32)
    for _, cls_idx, _ in train_dl.dataset.samples:
        counts[cls_idx] += 1.0
    total_samples = max(1.0, counts.sum())
    weights_np = np.where(counts > 0, total_samples / (num_classes * counts), 1.0)
    flooded_idx = CLASS_NAMES.index("flooded")
    weights_np[flooded_idx] *= 1.35
    class_weights = torch.tensor(weights_np, dtype=torch.float32, device=device)

    criterion = nn.CrossEntropyLoss(weight=class_weights, label_smoothing=0.05)

    # Differential learning rate: lower LR for unfrozen backbone blocks, higher LR for head
    head_params = list(model.classifier.parameters())
    head_ids = {id(p) for p in head_params}
    backbone_params = [p for p in model.parameters() if p.requires_grad and id(p) not in head_ids]
    optimizer = torch.optim.AdamW(
        [
            {"params": backbone_params, "lr": lr * 0.2},
            {"params": head_params, "lr": lr},
        ],
        weight_decay=1e-2,
    )
    scheduler = torch.optim.lr_scheduler.CosineAnnealingLR(optimizer, T_max=epochs)

    best_score = -1.0
    best_val = 0.0
    for epoch in range(epochs):
        model.train()
        train_loss = 0.0
        for x, y in train_dl:
            x, y = x.to(device), y.to(device)
            optimizer.zero_grad()
            logits = model(x)
            loss = criterion(logits, y)
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), max_norm=2.0)
            optimizer.step()
            train_loss += loss.item() * x.size(0)
        train_loss /= max(1, len(train_dl.dataset))

        # Validation: compute accuracy + macro F1
        model.eval()
        all_preds, all_labels = [], []
        with torch.no_grad():
            for x, y in val_dl:
                x = x.to(device)
                logits = model(x)
                all_preds.append(logits.argmax(1).cpu().numpy())
                all_labels.append(y.numpy())
        preds = np.concatenate(all_preds) if all_preds else np.array([], dtype=int)
        labels = np.concatenate(all_labels) if all_labels else np.array([], dtype=int)
        val_acc = float((preds == labels).mean()) if len(labels) else 0.0

        f1s = []
        for c in range(num_classes):
            tp = int(((preds == c) & (labels == c)).sum())
            fp = int(((preds == c) & (labels != c)).sum())
            fn = int(((preds != c) & (labels == c)).sum())
            p = tp / (tp + fp) if (tp + fp) else 0.0
            r = tp / (tp + fn) if (tp + fn) else 0.0
            f1s.append((2 * p * r / (p + r)) if (p + r) else 0.0)
        macro_f1 = float(np.mean(f1s))
        scheduler.step()

        print(
            f"Epoch {epoch+1}/{epochs} train_loss={train_loss:.4f} "
            f"val_acc={val_acc:.4f} val_macro_f1={macro_f1:.4f}"
        )
        # Checkpoint by balanced accuracy + macro F1
        score = 0.5 * val_acc + 0.5 * macro_f1
        if score > best_score:
            best_score = score
            best_val = val_acc
            torch.save(model.state_dict(), save_path)
            print(f"  -> saved best model to {save_path}")

    print(f"Best val acc: {best_val:.4f} (combined score: {best_score:.4f})")
    return model


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-root", default="./data")
    parser.add_argument("--model", default="mobilenetv2", choices=["mobilenetv2", "efficientnet_b0"])
    parser.add_argument("--epochs", type=int, default=5)
    parser.add_argument("--batch-size", type=int, default=32)
    parser.add_argument("--lr", type=float, default=1e-3)
    parser.add_argument("--bootstrap", action="store_true")
    parser.add_argument("--save-path", default="model.pth")
    args = parser.parse_args()
    train(
        data_root=args.data_root,
        model_name=args.model,
        epochs=args.epochs,
        batch_size=args.batch_size,
        lr=args.lr,
        bootstrap=args.bootstrap,
        save_path=args.save_path,
    )
