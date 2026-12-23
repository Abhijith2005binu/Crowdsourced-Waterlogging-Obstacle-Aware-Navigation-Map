"""Continuous feedback / active retraining exporter (BUILD_PROMPT.md Section 5 Part A).

Exports verified, high-trust crowd-submitted images (trust >= 0.85, status TRUSTED,
within 30-day DPDP retention window) into an incremental training dataset
structured as out_dir/<class_name>/<report_id>.jpg.
"""

import argparse
import asyncio
import os
import shutil
import sys
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker

# Allow importing backend ORM models when run from repo root
REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
BACKEND_DIR = os.path.join(REPO_ROOT, "backend")
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

TRUST_THRESHOLD = 0.85
MAX_IMG_AGE_DAYS = 30
SEVERITY_TO_CLASS = {
    "wet": "wet",
    "ankle": "flooded",
    "ankle-deep": "flooded",
    "knee": "flooded",
    "knee-deep": "flooded",
    "impassable": "flooded",
    "fallen_tree": "fallen_tree",
    "landslide": "roadblock",
    "roadblock": "roadblock",
    "severe_pothole": "pothole",
    "pothole": "pothole",
    "dry": "dry_road",
    "dry_road": "dry_road",
}


def _resolve_image_path(image_url: str, uploads_dir: str) -> str | None:
    if not image_url:
        return None
    filename = os.path.basename(image_url)
    candidate = os.path.join(uploads_dir, filename)
    return candidate if os.path.isfile(candidate) else None


async def export_trusted_images(
    session: AsyncSession,
    out_dir: str,
    uploads_dir: str = "./uploads",
    limit: int = 1000,
) -> int:
    from app.models.schemas import HazardCluster, Report

    cutoff = datetime.now(timezone.utc) - timedelta(days=MAX_IMG_AGE_DAYS)
    stmt = (
        select(Report, HazardCluster)
        .join(HazardCluster, Report.edge_id == HazardCluster.edge_id)
        .where(
            HazardCluster.status == "TRUSTED",
            HazardCluster.trust >= TRUST_THRESHOLD,
            Report.image_url.isnot(None),
            Report.created_at >= cutoff,
        )
        .order_by(Report.created_at.desc())
        .limit(limit)
    )
    rows = (await session.execute(stmt)).all()

    os.makedirs(out_dir, exist_ok=True)
    seen_hashes: set[str] = set()
    exported = 0

    for report, _cluster in rows:
        if report.image_phash and report.image_phash in seen_hashes:
            continue
        src = _resolve_image_path(report.image_url, uploads_dir)
        if src is None:
            continue
        label = SEVERITY_TO_CLASS.get(
            (report.reported_severity or "").lower(),
            "flooded" if report.obstacle_type == "waterlogging" else "roadblock",
        )
        cls_dir = os.path.join(out_dir, label)
        os.makedirs(cls_dir, exist_ok=True)
        ext = os.path.splitext(src)[1] or ".jpg"
        dst = os.path.join(cls_dir, f"report_{report.id}{ext}")
        if not os.path.exists(dst):
            shutil.copy2(src, dst)
            exported += 1
        if report.image_phash:
            seen_hashes.add(report.image_phash)

    print(f"[retrain_pipeline] exported {exported} unique trusted images to {out_dir}")
    return exported


async def _run_from_env(out_dir: str, uploads_dir: str, limit: int) -> None:
    db_url = os.getenv("DATABASE_URL", "postgresql+asyncpg://srp:srp_password@localhost:5432/srp")
    if db_url.startswith("postgresql+psycopg2://"):
        db_url = db_url.replace("postgresql+psycopg2://", "postgresql+asyncpg://")
    elif db_url.startswith("postgresql+psycopg://"):
        db_url = db_url.replace("postgresql+psycopg://", "postgresql+asyncpg://")
    elif db_url.startswith("postgresql://"):
        db_url = db_url.replace("postgresql://", "postgresql+asyncpg://")

    engine = create_async_engine(db_url, echo=False)
    async_session = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    try:
        async with async_session() as session:
            await export_trusted_images(session, out_dir=out_dir, uploads_dir=uploads_dir, limit=limit)
    finally:
        await engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--out-dir", default="./ml/vision/data/curated")
    parser.add_argument("--uploads-dir", default="./uploads")
    parser.add_argument("--limit", type=int, default=1000)
    args = parser.parse_args()
    asyncio.run(_run_from_env(args.out_dir, args.uploads_dir, args.limit))
