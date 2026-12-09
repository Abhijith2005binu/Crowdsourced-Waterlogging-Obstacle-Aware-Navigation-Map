"""Continuous feedback / active retraining (BUILD_PROMPT.md Section 5 Part A).

Exports verified, high-trust crowd-submitted images (trust >= 0.85, peer
confirmed, non-expired, non-blurry) into an incremental training dataset so
the model continuously learns from real local road conditions.
"""

import os
import argparse
import shutil
from datetime import datetime, timezone

try:
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import AsyncSession
except Exception:
    AsyncSession = None

TRUST_THRESHOLD = 0.85
MAX_IMG_AGE_DAYS = 30


def export_trusted_images(session: AsyncSession, out_dir: str, limit: int = 1000):
    """Placeholder: query reports whose linked cluster is TRUSTED with trust>=0.85,
    copy the (already privacy-blurred) image into out_dir/<label>/ for retraining."""
    os.makedirs(out_dir, exist_ok=True)
    exported = 0
    # NOTE: real implementation joins reports -> hazard_clusters and filters by
    # trust >= TRUST_THRESHOLD, status == TRUSTED, created_at within MAX_IMG_AGE_DAYS,
    # and image_phash not already exported.
    print(f"[retrain_pipeline] would export up to {limit} trusted images to {out_dir}")
    return exported


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--out-dir", default="./curated_training_data")
    parser.add_argument("--limit", type=int, default=1000)
    args = parser.parse_args()
    export_trusted_images(None, args.out_dir, args.limit)
