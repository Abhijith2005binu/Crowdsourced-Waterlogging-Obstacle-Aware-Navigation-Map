"""Vision dataset & preprocessing (BUILD_PROMPT.md Section 5 Part A).

Supports structured folders train/val/test/ for classes:
  flooded, wet, dry_road, fallen_tree, roadblock, pothole
Optional multi-task severity head: ankle, knee, vehicle_deep.

Augmentations: brightness/contrast, motion blur, random crop, synthetic rain streaks.
"""

import os
import glob
import random
from typing import Tuple, List, Optional

import numpy as np
import cv2
from PIL import Image, ImageEnhance, ImageFilter
import torch
from torch.utils.data import Dataset, DataLoader
from torchvision import transforms


CLASS_NAMES = ["flooded", "wet", "dry_road", "fallen_tree", "roadblock", "pothole"]
SEVERITY_NAMES = ["ankle", "knee", "vehicle_deep"]
IMAGENET_MEAN = np.array([0.485, 0.456, 0.406], dtype=np.float32).reshape(3, 1, 1)
IMAGENET_STD = np.array([0.229, 0.224, 0.225], dtype=np.float32).reshape(3, 1, 1)


def add_rain_streaks(img: np.ndarray, num_streaks: int = 15) -> np.ndarray:
    """Synthetic rain-noise streaks (domain augmentation for monsoon)."""
    h, w = img.shape[:2]
    out = img.copy()
    for _ in range(num_streaks):
        x = random.randint(0, w - 1)
        y = random.randint(0, h - 30)
        length = random.randint(10, 30)
        out[max(0, y):min(h, y + length), x] = np.clip(
            out[max(0, y):min(h, y + length), x].astype(np.int16) + 40, 0, 255
        ).astype(np.uint8)
    return out


def random_motion_blur(img: np.ndarray) -> np.ndarray:
    """Random directional motion blur."""
    size = random.choice([3, 5, 7])
    kernel = np.zeros((size, size))
    kernel[(size - 1) // 2, :] = 1.0 / size
    angle = random.randint(0, 180)
    M = cv2_get_rotation_matrix(size, angle)
    return cv2.filter2D(img, -1, M)


def cv2_get_rotation_matrix(size, angle):
    import cv2
    M = cv2.getRotationMatrix2D(((size - 1) / 2, (size - 1) / 2), angle, 1.0)
    kernel = np.zeros((size, size))
    kernel[(size - 1) // 2, :] = 1.0 / size
    rotated_kernel = cv2.warpAffine(kernel, M, (size, size))
    rotated_kernel = rotated_kernel / rotated_kernel.sum()
    return rotated_kernel


class FloodObstacleDataset(Dataset):
    def __init__(
        self,
        root: str,
        split: str = "train",
        image_size: int = 224,
        multi_task: bool = False,
        augment: bool = True,
    ):
        self.root = root
        self.split = split
        self.image_size = image_size
        self.multi_task = multi_task
        self.augment = augment and split == "train"
        self.samples: List[Tuple[str, int, Optional[int]]] = []
        self._build_index()

    def _build_index(self):
        split_dir = os.path.join(self.root, self.split)
        if not os.path.isdir(split_dir):
            return
        for cls_idx, cls_name in enumerate(CLASS_NAMES):
            cls_dir = os.path.join(split_dir, cls_name)
            if not os.path.isdir(cls_dir):
                continue
            for img_path in glob.glob(os.path.join(cls_dir, "*.*")):
                sev_idx = None
                if self.multi_task:
                    # Severity encoded in filename suffix e.g. _ankle.jpg
                    base = os.path.splitext(os.path.basename(img_path))[0]
                    for si, sname in enumerate(SEVERITY_NAMES):
                        if sname in base.lower():
                            sev_idx = si
                            break
                self.samples.append((img_path, cls_idx, sev_idx))

    def __len__(self):
        return len(self.samples)

    def __getitem__(self, idx):
        path, cls_idx, sev_idx = self.samples[idx]
        img = Image.open(path).convert("RGB")
        img = img.resize((self.image_size, self.image_size))
        arr = np.array(img)

        if self.augment:
            # Random horizontal flip + brightness / contrast
            pil = Image.fromarray(arr)
            if random.random() < 0.5:
                pil = pil.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
            pil = ImageEnhance.Brightness(pil).enhance(random.uniform(0.7, 1.3))
            pil = ImageEnhance.Contrast(pil).enhance(random.uniform(0.7, 1.3))
            arr = np.array(pil)
            if random.random() < 0.4:
                arr = random_motion_blur(arr)
            if random.random() < 0.4:
                arr = add_rain_streaks(arr)
            if random.random() < 0.3:
                # Random crop + resize
                h, w = arr.shape[:2]
                ch = cw = int(min(h, w) * 0.8)
                y = random.randint(0, h - ch)
                x = random.randint(0, w - cw)
                arr = arr[y:y + ch, x:x + cw]
                arr = np.array(Image.fromarray(arr).resize((self.image_size, self.image_size)))

        arr = arr.astype(np.float32) / 255.0
        arr = np.transpose(arr, (2, 0, 1))  # CHW
        arr = (arr - IMAGENET_MEAN) / IMAGENET_STD  # match backend/app/services/vision.py
        tensor = torch.from_numpy(arr)

        target = torch.tensor(cls_idx, dtype=torch.long)
        if self.multi_task and sev_idx is not None:
            sev_tensor = torch.tensor(sev_idx, dtype=torch.long)
            return tensor, target, sev_tensor
        return tensor, target


def get_dataloaders(root, batch_size=32, image_size=224, multi_task=False, num_workers=None):
    if num_workers is None:
        num_workers = 0 if os.name == "nt" else 2
    train_ds = FloodObstacleDataset(root, "train", image_size, multi_task, augment=True)
    val_ds = FloodObstacleDataset(root, "val", image_size, multi_task, augment=False)
    test_ds = FloodObstacleDataset(root, "test", image_size, multi_task, augment=False)
    train_dl = DataLoader(train_ds, batch_size=batch_size, shuffle=True, num_workers=num_workers)
    val_dl = DataLoader(val_ds, batch_size=batch_size, shuffle=False, num_workers=num_workers)
    test_dl = DataLoader(test_ds, batch_size=batch_size, shuffle=False, num_workers=num_workers)
    return train_dl, val_dl, test_dl


def bootstrap_sample_dataset(root: str, n_per_class: int = 20):
    """Create a tiny synthetic sample dataset so the pipeline is runnable
    without real flood imagery. Replace with real local monsoon street images."""
    os.makedirs(root, exist_ok=True)
    rng = np.random.default_rng(42)
    for split in ("train", "val", "test"):
        for cls in CLASS_NAMES:
            d = os.path.join(root, split, cls)
            os.makedirs(d, exist_ok=True)
            count = n_per_class if split == "train" else max(5, n_per_class // 4)
            for i in range(count):
                # Synthetic road-like image with class-specific color bias
                arr = rng.integers(0, 255, (224, 224, 3), dtype=np.uint8)
                if cls == "flooded":
                    arr[:, :, 0] = np.clip(arr[:, :, 0] + 60, 0, 255)  # blueish water
                elif cls == "wet":
                    arr[:, :] = np.clip(arr[:, :] * 0.7, 0, 255)  # darker
                elif cls == "fallen_tree":
                    arr[:, :, 1] = np.clip(arr[:, :, 1] + 40, 0, 255)  # greenish
                Image.fromarray(arr).save(os.path.join(d, f"{cls}_{i}.jpg"))
    print(f"Bootstrapped sample dataset at {root}")
