"""Add push subscriptions, dispatch assignments, and authority zones.

Revision ID: 0006_push_authority
Revises: 0005_hazard_votes
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from geoalchemy2 import Geometry

revision: str = "0006_push_authority"
down_revision: Union[str, None] = "0005_hazard_votes"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _table_exists(conn, table_name: str) -> bool:
    res = conn.execute(
        sa.text("SELECT to_regclass(:t)"), {"t": table_name}
    )
    return res.scalar() is not None


def upgrade() -> None:
    conn = op.get_bind()

    # Push notification subscriptions
    if not _table_exists(conn, "push_subscriptions"):
        op.create_table(
            "push_subscriptions",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column(
                "user_id",
                sa.Integer(),
                sa.ForeignKey("users.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("endpoint", sa.Text(), nullable=False),
            sa.Column("p256dh", sa.Text(), nullable=False),
            sa.Column("auth", sa.Text(), nullable=False),
            sa.Column("area_lat", sa.Float(), nullable=True),
            sa.Column("area_lon", sa.Float(), nullable=True),
            sa.Column("radius_m", sa.Float(), default=5000.0, nullable=False),
            sa.Column("active", sa.Boolean(), default=True, nullable=False),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                server_default=sa.func.now(),
                nullable=False,
            ),
        )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_push_subscriptions_user_id "
        "ON push_subscriptions (user_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_push_subscriptions_active "
        "ON push_subscriptions (active)"
    )

    # Authority dispatch assignments
    if not _table_exists(conn, "dispatch_assignments"):
        op.create_table(
            "dispatch_assignments",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column(
                "cluster_id",
                sa.Integer(),
                sa.ForeignKey("hazard_clusters.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "assigned_to_user_id",
                sa.Integer(),
                sa.ForeignKey("users.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column(
                "assigned_by_user_id",
                sa.Integer(),
                sa.ForeignKey("users.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column(
                "status",
                sa.String(length=32),
                default="assigned",
                nullable=False,
            ),
            sa.Column("notes", sa.Text(), nullable=True),
            sa.Column(
                "assigned_at",
                sa.DateTime(timezone=True),
                server_default=sa.func.now(),
                nullable=False,
            ),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_dispatch_assignments_cluster_id "
        "ON dispatch_assignments (cluster_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_dispatch_assignments_assigned_to "
        "ON dispatch_assignments (assigned_to_user_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_dispatch_assignments_status "
        "ON dispatch_assignments (status)"
    )

    # Authority coverage zones (polygons)
    if not _table_exists(conn, "authority_zones"):
        op.create_table(
            "authority_zones",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("name", sa.String(length=255), nullable=False),
            sa.Column("description", sa.Text(), nullable=True),
            sa.Column("geom", Geometry("POLYGON", srid=4326), nullable=False),
            sa.Column(
                "created_by_user_id",
                sa.Integer(),
                sa.ForeignKey("users.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                server_default=sa.func.now(),
                nullable=False,
            ),
        )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_authority_zones_created_by "
        "ON authority_zones (created_by_user_id)"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_authority_zones_created_by")
    op.drop_table("authority_zones")
    op.execute("DROP INDEX IF EXISTS ix_dispatch_assignments_status")
    op.execute("DROP INDEX IF EXISTS ix_dispatch_assignments_assigned_to")
    op.execute("DROP INDEX IF EXISTS ix_dispatch_assignments_cluster_id")
    op.drop_table("dispatch_assignments")
    op.execute("DROP INDEX IF EXISTS ix_push_subscriptions_active")
    op.execute("DROP INDEX IF EXISTS ix_push_subscriptions_user_id")
    op.drop_table("push_subscriptions")
