"""Prevent repeated peer votes from inflating hazard confidence.

Revision ID: 0005_hazard_votes
Revises: 0004_hazard_spatial_index
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0005_hazard_votes"
down_revision: Union[str, None] = "0004_hazard_spatial_index"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "hazard_votes",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "cluster_id",
            sa.Integer(),
            sa.ForeignKey("hazard_clusters.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("voter_key", sa.String(length=64), nullable=False),
        sa.Column("vote", sa.String(length=16), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("cluster_id", "voter_key", name="uq_hazard_vote_voter"),
    )
    op.create_index("ix_hazard_votes_id", "hazard_votes", ["id"])
    op.create_index("ix_hazard_votes_cluster_id", "hazard_votes", ["cluster_id"])


def downgrade() -> None:
    op.drop_index("ix_hazard_votes_cluster_id", table_name="hazard_votes")
    op.drop_index("ix_hazard_votes_id", table_name="hazard_votes")
    op.drop_table("hazard_votes")
