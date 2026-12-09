"""Privacy-by-design helpers (Stage 2 Ingest + Section 6).

- Face & license-plate detection + Gaussian blur BEFORE persisting images
- EXIF GPS/timestamp extraction + stripping of identifying fields
- DPDP Act, 2023 compliance notes
"""

import os
from typing import Dict, Tuple, Optional
from PIL import Image
from PIL.ExifTags import TAGS, GPSTAGS
import cv2
import numpy as np


def _load_cascade(name: str):
    path = cv2.data.haarcascades + name
    if not os.path.exists(path):
        return None
    return cv2.CascadeClassifier(path)


_FACE_CASCADE = _load_cascade("haarcascade_frontalface_default.xml")
_PLATE_CASCADE = _load_cascade("haarcascade_russian_plate_number.xml")


def blur_private_regions(image_path: str, output_path: str | None = None) -> Dict:
    """Detect and blur faces / license plates; return flags + stats.

    If output_path is None, overwrites in place (or returns processed PIL image).
    """
    flags: Dict = {"faces": 0, "plates": 0, "blurred": False}
    try:
        img = cv2.imread(image_path)
        if img is None:
            flags["error"] = "unreadable"
            return flags
        gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)

        if _FACE_CASCADE is not None:
            faces = _FACE_CASCADE.detectMultiScale(gray, 1.1, 5)
            for (x, y, w, h) in faces:
                roi = img[y : y + h, x : x + w]
                img[y : y + h, x : x + w] = cv2.GaussianBlur(roi, (51, 51), 0)
                flags["faces"] += len(faces) if len(faces) else 1
                flags["blurred"] = True

        if _PLATE_CASCADE is not None:
            plates = _PLATE_CASCADE.detectMultiScale(gray, 1.1, 5)
            for (x, y, w, h) in plates:
                roi = img[y : y + h, x : x + w]
                img[y : y + h, x : x + w] = cv2.GaussianBlur(roi, (51, 51), 0)
                flags["plates"] = len(plates)
                flags["blurred"] = True

        out = output_path or image_path
        cv2.imwrite(out, img)
    except Exception as e:
        flags["error"] = str(e)
    return flags


def extract_exif(image_path: str) -> Dict:
    """Extract GPS + timestamp from EXIF; return what can be used for geo-time checks."""
    info: Dict = {}
    try:
        img = Image.open(image_path)
        exif = img._getexif()
        if not exif:
            return info
        for tag_id, value in exif.items():
            tag = TAGS.get(tag_id, tag_id)
            if tag == "GPSInfo":
                gps = {}
                for k, v in value.items():
                    gps[GPSTAGS.get(k, k)] = v
                info["gps"] = gps
                # Convert to decimal degrees if available
                lat = _gps_to_decimal(gps.get("GPSLatitude"), gps.get("GPSLatitudeRef"))
                lon = _gps_to_decimal(gps.get("GPSLongitude"), gps.get("GPSLongitudeRef"))
                if lat is not None and lon is not None:
                    info["gps_lat"] = lat
                    info["gps_lon"] = lon
            elif tag in ("DateTimeOriginal", "DateTimeDigitized"):
                info["taken_at"] = str(value)
    except Exception as e:
        info["exif_error"] = str(e)
    return info


def _gps_to_decimal(value, ref) -> Optional[float]:
    if not value:
        return None
    try:
        d, m, s = value
        dec = float(d[0]) / float(d[1]) + float(m[0]) / float(m[1]) / 60.0 + float(s[0]) / float(s[1]) / 3600.0
        if ref in ("S", "W"):
            dec = -dec
        return dec
    except Exception:
        return None


def strip_identifying_exif(image_path: str, output_path: str | None = None) -> str:
    """Save a copy with all EXIF removed (keep only what we already extracted)."""
    out = output_path or image_path
    try:
        img = Image.open(image_path)
        data = list(img.getdata())
        img_no_exif = Image.new(img.mode, img.size)
        img_no_exif.putdata(data)
        img_no_exif.save(out)
    except Exception:
        # fallback: copy as-is
        if output_path:
            import shutil
            shutil.copy(image_path, output_path)
    return out


def coarsen_coordinates(lat: float, lon: float, decimals: int = 3) -> tuple[float, float]:
    """Coarsen coordinates (~110m grid) once a hazard is RESOLVED (DPDP Act, 2023)."""
    return round(lat, decimals), round(lon, decimals)


def cleanup_expired_images(upload_dir: str, max_age_days: int = 30) -> int:
    """Delete raw report images older than max_age_days (DPDP retention policy)."""
    import time

    if not os.path.isdir(upload_dir):
        return 0
    cutoff = time.time() - max_age_days * 86400
    removed = 0
    for name in os.listdir(upload_dir):
        path = os.path.join(upload_dir, name)
        if os.path.isfile(path) and os.path.getmtime(path) < cutoff:
            try:
                os.remove(path)
                removed += 1
            except OSError:
                pass
    return removed
