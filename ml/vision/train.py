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

    # Weighted cross-entropy favouring recall on flooded class
    class_weights = torch.ones(num_classes, device=device)
    flooded_idx = CLASS_NAMES.index("flooded")
    class_weights[flooded_idx] = 2.0  # penalise missed floods more
    criterion = nn.CrossEntropyLoss(weight=class_weights)
    optimizer = torch.optim.AdamW(filter(lambda p: p.requires_grad, model.parameters()), lr=lr)
    scheduler = torch.optim.lr_scheduler.CosineAnnealingLR(optimizer, T_max=epochs)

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
            optimizer.step()
            train_loss += loss.item() * x.size(0)
        train_loss /= len(train_dl.dataset)

        # Validation
        model.eval()
        correct = 0
        total = 0
        with torch.no_grad():
            for x, y in val_dl:
                x, y = x.to(device), y.to(device)
                logits = model(x)
                pred = logits.argmax(1)
                correct += (pred == y).sum().item()
                total += y.size(0)
        val_acc = correct / max(1, total)
        scheduler.step()

        print(f"Epoch {epoch+1}/{epochs} train_loss={train_loss:.4f} val_acc={val_acc:.4f}")
        if val_acc > best_val:
            best_val = val_acc
            torch.save(model.state_dict(), save_path)
            print(f"  -> saved best model to {save_path}")

    print(f"Best val acc: {best_val:.4f}")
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
