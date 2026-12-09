"""initial schema

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-12-09 20:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from geoalchemy2 import Geometry

# revision identifiers, used by Alembic.
revision: str = "0001_initial_schema"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS postgis")
    op.execute("CREATE EXTENSION IF NOT EXISTS postgis_topology")

    op.create_table(
        "users",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("pseudonym", sa.String(length=64), nullable=False),
        sa.Column("reputation", sa.Float(), nullable=False, server_default="1.0"),
        sa.Column("report_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("pseudonym"),
    )
    op.create_index(op.f("ix_users_pseudonym"), "users", ["pseudonym"], unique=True)

    op.create_table(
        "road_edges",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("osm_way_id", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=True),
        sa.Column("geom", Geometry("LINESTRING", srid=4326), nullable=False),
        sa.Column("length_m", sa.Float(), nullable=False),
        sa.Column("base_cost", sa.Float(), nullable=False, server_default="1.0"),
        sa.Column("elevation_m", sa.Float(), nullable=False, server_default="0.0"),
        sa.Column("hazard_factor", sa.Float(), nullable=False, server_default="0.0"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("osm_way_id"),
    )
    op.create_index(op.f("ix_road_edges_osm_way_id"), "road_edges", ["osm_way_id"], unique=True)

    op.create_table(
        "reports",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("edge_id", sa.Integer(), nullable=True),
        sa.Column("geom", Geometry("POINT", srid=4326), nullable=False),
        sa.Column("image_url", sa.Text(), nullable=True),
        sa.Column("image_phash", sa.String(length=64), nullable=True),
        sa.Column("obstacle_type", sa.String(length=64), nullable=False),
        sa.Column("reported_severity", sa.String(length=32), nullable=False),
        sa.Column("taken_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("cnn_prob", sa.Float(), nullable=False, server_default="0.0"),
        sa.Column("predicted_depth", sa.Float(), nullable=False, server_default="0.0"),
        sa.Column("meta_flags", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("geo_time_score", sa.Float(), nullable=False, server_default="0.0"),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["edge_id"], ["road_edges.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_reports_user_id"), "reports", ["user_id"])
    op.create_index(op.f("ix_reports_edge_id"), "reports", ["edge_id"])
    op.create_index(op.f("ix_reports_image_phash"), "reports", ["image_phash"])

    op.create_table(
        "hazard_clusters",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("edge_id", sa.Integer(), nullable=True),
        sa.Column("geom", Geometry("POINT", srid=4326), nullable=False),
        sa.Column("obstacle_type", sa.String(length=64), nullable=False),
        sa.Column("support", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("trust", sa.Float(), nullable=False, server_default="0.0"),
        sa.Column("severity", sa.String(length=32), nullable=False),
        sa.Column(
            "status", sa.String(length=32), nullable=False, server_default="SUBMITTED"
        ),
        sa.Column("confirmations", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("clear_votes", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["edge_id"], ["road_edges.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_hazard_clusters_edge_id"), "hazard_clusters", ["edge_id"])
    op.create_index(op.f("ix_hazard_clusters_status"), "hazard_clusters", ["status"])

    op.create_table(
        "hazard_audit_logs",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("cluster_id", sa.Integer(), nullable=False),
        sa.Column("stage", sa.String(length=64), nullable=False),
        sa.Column("details", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["cluster_id"], ["hazard_clusters.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_hazard_audit_logs_cluster_id"), "hazard_audit_logs", ["cluster_id"])


def downgrade() -> None:
    op.drop_table("hazard_audit_logs")
    op.drop_table("hazard_clusters")
    op.drop_table("reports")
    op.drop_table("road_edges")
    op.drop_table("users")
    op.execute("DROP EXTENSION IF EXISTS postgis_topology")
    op.execute("DROP EXTENSION IF EXISTS postgis")
