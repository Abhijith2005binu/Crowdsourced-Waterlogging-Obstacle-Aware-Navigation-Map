"""Add a geography index for nearby hazard lookups.

Revision ID: 0004_hazard_spatial_index
Revises: 0003_road_edge_oneway
Create Date: 2026-12-13
"""
from typing import Sequence, Union

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0004_hazard_spatial_index"
down_revision: Union[str, None] = "0003_road_edge_oneway"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Match the geography cast used by ST_DWithin in /hazards/nearby.
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_hazard_clusters_geom_geography "
        "ON hazard_clusters USING GIST ((geom::geography))"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_hazard_clusters_geom_geography")
