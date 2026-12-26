"""Fetch real CC-licensed street hazard photos from Wikimedia Commons API
into ml/vision/data/{train,val,test}/<class>/ for GeoFlux vision training.

No API key, login, or scraping required: uses Wikimedia's official MediaWiki API.
"""

import io
import os
import random
import shutil
import time
from typing import Iterable

import requests
from PIL import Image

API_URL = "https://commons.wikimedia.org/w/api.php"
HEADERS = {"User-Agent": "GeoFluxAcademicResearch/1.0 (https://example.org; research@example.org)"}

CLASS_QUERIES: dict[str, list[str]] = {
    "flooded": ["flooded street", "flooded road water", "urban flooding road", "monsoon flooded street"],
    "wet": ["wet asphalt road rain", "rainy street wet road", "wet road reflection"],
    "dry_road": ["empty asphalt road", "dry paved street", "city asphalt road sunny"],
    "fallen_tree": ["fallen tree blocking road", "fallen tree street storm"],
    "roadblock": ["roadblock barrier street", "road closed barricade", "traffic cones roadwork"],
    "pothole": ["road pothole asphalt", "pothole street damage"],
}

OUT_ROOT = os.path.join(os.path.dirname(__file__), "data_real")
TARGET_PER_CLASS = 36  # ~24 train / 6 val / 6 test per class


def search_image_urls(query: str, limit: int = 30) -> list[str]:
    params = {
        "action": "query",
        "generator": "search",
        "gsrnamespace": 6,  # File:
        "gsrsearch": f"{query} filetype:bitmap",
        "gsrlimit": limit,
        "prop": "imageinfo",
        "iiprop": "url|mime|size",
        "iiurlwidth": 448,
        "format": "json",
    }
    resp = requests.get(API_URL, params=params, headers=HEADERS, timeout=20)
    resp.raise_for_status()
    pages = resp.json().get("query", {}).get("pages", {})
    urls: list[str] = []
    for page in pages.values():
        infos = page.get("imageinfo") or []
        if not infos:
            continue
        info = infos[0]
        mime = info.get("mime", "")
        if mime not in ("image/jpeg", "image/png", "image/webp"):
            continue
        w = info.get("width", 0)
        h = info.get("height", 0)
        if w < 300 or h < 250 or max(w, h) / max(1, min(w, h)) > 2.5:
            continue
        url = info.get("thumburl") or info.get("url")
        if url:
            urls.append(url)
    return urls


def download_and_validate(url: str) -> Image.Image | None:
    try:
        r = requests.get(url, headers=HEADERS, timeout=15)
        if r.status_code != 200 or len(r.content) < 4096:
            return None
        img = Image.open(io.BytesIO(r.content)).convert("RGB")
        if img.size[0] < 200 or img.size[1] < 200:
            return None
        return img.resize((224, 224), Image.Resampling.LANCZOS)
    except Exception:
        return None


def save_splits(cls_name: str, images: Iterable[Image.Image], seed: int = 42) -> tuple[int, int, int]:
    imgs = list(images)
    rng = random.Random(seed)
    rng.shuffle(imgs)
    n = len(imgs)
    n_test = max(2, int(n * 0.17))
    n_val = max(2, int(n * 0.17))
    n_train = max(1, n - n_val - n_test)

    splits = {
        "train": imgs[:n_train],
        "val": imgs[n_train : n_train + n_val],
        "test": imgs[n_train + n_val :],
    }
    for split, items in splits.items():
        d = os.path.join(OUT_ROOT, split, cls_name)
        os.makedirs(d, exist_ok=True)
        for idx, im in enumerate(items):
            im.save(os.path.join(d, f"{cls_name}_{idx:03d}.jpg"), format="JPEG", quality=92)
    return len(splits["train"]), len(splits["val"]), len(splits["test"])


def main() -> None:
    if os.path.exists(OUT_ROOT):
        shutil.rmtree(OUT_ROOT)
    os.makedirs(OUT_ROOT, exist_ok=True)

    for cls_name, queries in CLASS_QUERIES.items():
        print(f"\n=== Fetching class: {cls_name} ===")
        seen_urls: set[str] = set()
        candidates: list[str] = []
        for q in queries:
            try:
                urls = search_image_urls(q, limit=25)
                for u in urls:
                    if u not in seen_urls:
                        seen_urls.add(u)
                        candidates.append(u)
                time.sleep(0.3)
            except Exception as exc:
                print(f"  query '{q}' failed: {exc}")

        random.Random(42).shuffle(candidates)
        downloaded: list[Image.Image] = []
        for u in candidates:
            if len(downloaded) >= TARGET_PER_CLASS:
                break
            im = download_and_validate(u)
            if im is not None:
                downloaded.append(im)
            time.sleep(0.15)

        tr, va, te = save_splits(cls_name, downloaded)
        print(f"  Saved {len(downloaded)} real photos -> train={tr}, val={va}, test={te}")


if __name__ == "__main__":
    main()
