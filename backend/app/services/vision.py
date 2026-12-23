"""Computer Vision pre-checks + inference (Stage 3).

- Perceptual hash (pHash) duplicate-image blocking
- Blur / tiny / screenshot rejection
- ONNX runtime inference (MobileNetV2 / EfficientNet-B0) for obstacle/flood classification
"""

import io
import os
from typing import Iterable

import imagehash
from PIL import Image
import cv2
import numpy as np

try:
    import onnxruntime as ort
    _ORT_AVAILABLE = True
except Exception:
    _ORT_AVAILABLE = False

MODEL_PATH = os.getenv("ML_MODEL_PATH", "./ml_models/model.onnx")
CLASS_NAMES = ["flooded", "wet", "dry_road", "fallen_tree", "roadblock", "pothole"]
_IMAGENET_MEAN = np.array([0.485, 0.456, 0.406], dtype=np.float32).reshape(3, 1, 1)
_IMAGENET_STD = np.array([0.229, 0.224, 0.225], dtype=np.float32).reshape(3, 1, 1)
_session = None
_session_mtime = None


def _get_onnx_session():
    global _session, _session_mtime
    if not _ORT_AVAILABLE or not os.path.exists(MODEL_PATH):
        _session = None
        _session_mtime = None
        return None
    mtime = os.path.getmtime(MODEL_PATH)
    if _session is not None and mtime == _session_mtime:
        return _session
    try:
        _session = ort.InferenceSession(MODEL_PATH, providers=["CPUExecutionProvider"])
        _session_mtime = mtime
        return _session
    except Exception:
        return None


def compute_phash(image_bytes: bytes) -> str:
    """Perceptual hash of an image (hex string)."""
    img = Image.open(io.BytesIO(image_bytes)).convert("L")
    return str(imagehash.phash(img))


def is_duplicate(
    phash_hex: str,
    existing_hashes: Iterable[str] | None = None,
    threshold: int = 5,
) -> bool:
    """True if phash is within Hamming `threshold` of an existing hash."""
    if not existing_hashes:
        return False
    h1 = imagehash.hex_to_hash(phash_hex)
    for h2_hex in existing_hashes:
        if not h2_hex:
            continue
        try:
            h2 = imagehash.hex_to_hash(h2_hex)
            if (h1 - h2) <= threshold:
                return True
        except Exception:
            continue
    return False


def blur_score(image_bytes: bytes) -> float:
    """Laplacian variance focus measure; lower = blurrier."""
    arr = np.frombuffer(image_bytes, np.uint8)
    img = cv2.imdecode(arr, cv2.IMREAD_GRAYSCALE)
    if img is None:
        return 0.0
    return float(cv2.Laplacian(img, cv2.CV_64F).var())


def is_tiny_or_screenshot(image_bytes: bytes, min_side: int = 256) -> bool:
    """Reject images smaller than min_side or likely screenshots."""
    try:
        img = Image.open(io.BytesIO(image_bytes))
        w, h = img.size
        if w < min_side or h < min_side:
            return True
        if max(w, h) / max(1, min(w, h)) > 3.0:
            return True
    except Exception:
        return True
    return False


def classify_image(image_bytes: bytes) -> dict:
    """Run ONNX classifier; return cnn_prob, predicted_depth, and predicted class."""
    sess = _get_onnx_session()
    if sess is None:
        # Lightweight visual water/reflection heuristic fallback when ONNX isn't trained yet
        arr = np.frombuffer(image_bytes, np.uint8)
        bgr = cv2.imdecode(arr, cv2.IMREAD_COLOR)
        if bgr is not None:
            hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
            low_sat_ratio = float(np.mean(hsv[:, :, 1] < 80))
            prob = round(min(0.85, max(0.45, 0.5 + (low_sat_ratio - 0.3) * 0.4)), 3)
        else:
            prob = 0.55
        return {"cnn_prob": prob, "predicted_depth": 0.4, "label": "flooded", "mock": True}

    img = Image.open(io.BytesIO(image_bytes)).convert("RGB").resize((224, 224))
    arr = np.asarray(img, dtype=np.float32) / 255.0
    arr = np.transpose(arr, (2, 0, 1))
    arr = ((arr - _IMAGENET_MEAN) / _IMAGENET_STD)[None, ...]

    input_name = sess.get_inputs()[0].name
    outputs = sess.run(None, {input_name: arr})
    logits = outputs[0][0]
    exp_logits = np.exp(logits - np.max(logits))
    probs = exp_logits / exp_logits.sum()
    idx = int(np.argmax(probs))
    label = CLASS_NAMES[idx] if idx < len(CLASS_NAMES) else f"class_{idx}"

    # Hazard confidence combines flooded/wet/obstacle classes (excludes dry_road)
    dry_idx = CLASS_NAMES.index("dry_road") if "dry_road" in CLASS_NAMES else -1
    hazard_prob = float(1.0 - probs[dry_idx]) if dry_idx >= 0 else float(probs[idx])
    depth_est = 0.7 if label == "flooded" else (0.3 if label == "wet" else 0.5)

    return {
        "cnn_prob": round(max(0.0, min(1.0, hazard_prob)), 4),
        "predicted_depth": depth_est,
        "label": label,
        "mock": False,
    }


async def run_vision_prechecks(
    image_path: str | None,
    existing_phashes: Iterable[str] | None = None,
) -> dict:
    """Full Stage 3 verify pipeline for a report image on disk."""
    result = {
        "cnn_prob": 0.0,
        "predicted_depth": 0.0,
        "phash": None,
        "flags": [],
        "rejected": False,
        "label": None,
    }

    if not image_path:
        result["flags"].append("no_image")
        return result

    image_bytes = None
    try:
        if os.path.exists(image_path):
            with open(image_path, "rb") as f:
                image_bytes = f.read()
    except Exception:
        image_bytes = None

    if image_bytes is None:
        result["flags"].append("image_unreadable")
        return result

    if is_tiny_or_screenshot(image_bytes):
        result["rejected"] = True
        result["flags"].append("tiny_or_screenshot")
        return result

    bscore = blur_score(image_bytes)
    if bscore < 35.0:
        result["rejected"] = True
        result["flags"].append("blurry")
        return result

    phash = compute_phash(image_bytes)
    result["phash"] = str(phash)
    if is_duplicate(phash, existing_phashes):
        result["rejected"] = True
        result["flags"].append("duplicate_image")
        return result

    cls = classify_image(image_bytes)
    result["cnn_prob"] = cls["cnn_prob"]
    result["predicted_depth"] = cls["predicted_depth"]
    result["label"] = cls.get("label", "unknown")
    result["flags"].append(cls.get("label", "unknown"))
    if cls.get("mock"):
        result["flags"].append("heuristic_fallback")

    return result
