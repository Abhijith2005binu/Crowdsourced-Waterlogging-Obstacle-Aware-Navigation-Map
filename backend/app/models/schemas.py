"""SQLAlchemy + GeoAlchemy2 models matching BUILD_PROMPT.md Section 6 (Database Schema).

Tables:
- users
- road_edges
- reports
- hazard_clusters
- hazard_audit_logs
"""

from datetime import datetime
from typing import Optional

from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import declarative_base, relationship
from sqlalchemy.dialects.postgresql import JSONB
from geoalchemy2 import Geometry

Base = declarative_base()


class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    pseudonym = Column(String(64), unique=True, nullable=False, index=True)
    email = Column(String(255), unique=True, nullable=True, index=True)
    password_hash = Column(String(255), nullable=True)
    role = Column(String(32), default="user", nullable=False)  # user | moderator
    is_active = Column(Boolean, default=True, nullable=False)
    consent = Column(Boolean, default=False, nullable=False)  # DPDP Act consent
    consent_at = Column(DateTime(timezone=True), nullable=True)
    google_sub = Column(String(255), unique=True, nullable=True, index=True)
    auth_provider = Column(String(32), default="local", nullable=False)
    reputation = Column(Float, default=1.0, nullable=False)
    report_count = Column(Integer, default=0, nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    reports = relationship("Report", back_populates="user", cascade="all, delete-orphan")


class RefreshToken(Base):
    __tablename__ = "refresh_tokens"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    jti = Column(String(64), unique=True, nullable=False, index=True)
    revoked = Column(Boolean, default=False, nullable=False)
    expires_at = Column(DateTime(timezone=True), nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class RoadEdge(Base):
    __tablename__ = "road_edges"

    id = Column(Integer, primary_key=True, index=True)
    osm_way_id = Column(String(64), unique=True, nullable=False, index=True)
    name = Column(String(255), nullable=True)
    geom = Column(Geometry("LINESTRING", srid=4326), nullable=False)
    length_m = Column(Float, nullable=False)
    base_cost = Column(Float, default=1.0, nullable=False)
    elevation_m = Column(Float, default=0.0, nullable=False)
    hazard_factor = Column(Float, default=0.0, nullable=False)
    one_way = Column(Boolean, default=False, nullable=False)

    reports = relationship("Report", back_populates="edge", cascade="all, delete-orphan")
    clusters = relationship("HazardCluster", back_populates="edge", cascade="all, delete-orphan")


class Report(Base):
    __tablename__ = "reports"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    edge_id = Column(Integer, ForeignKey("road_edges.id", ondelete="SET NULL"), nullable=True, index=True)
    geom = Column(Geometry("POINT", srid=4326), nullable=False)
    image_url = Column(Text, nullable=True)
    image_phash = Column(String(64), nullable=True, index=True)
    obstacle_type = Column(String(64), nullable=False)  # waterlogging / road_obstacle
    reported_severity = Column(String(32), nullable=False)  # wet/ankle/knee/impassable or obstacle class
    taken_at = Column(DateTime(timezone=True), nullable=False)
    cnn_prob = Column(Float, default=0.0, nullable=False)
    predicted_depth = Column(Float, default=0.0, nullable=False)
    meta_flags = Column(JSONB, default=dict, nullable=False)
    geo_time_score = Column(Float, default=0.0, nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    user = relationship("User", back_populates="reports")
    edge = relationship("RoadEdge", back_populates="reports")


class HazardCluster(Base):
    __tablename__ = "hazard_clusters"

    id = Column(Integer, primary_key=True, index=True)
    edge_id = Column(Integer, ForeignKey("road_edges.id", ondelete="SET NULL"), nullable=True, index=True)
    geom = Column(Geometry("POINT", srid=4326), nullable=False)
    obstacle_type = Column(String(64), nullable=False)
    support = Column(Integer, default=1, nullable=False)  # number of merged distinct reports
    trust = Column(Float, default=0.0, nullable=False)
    severity = Column(String(32), nullable=False)
    status = Column(String(32), default="SUBMITTED", nullable=False, index=True)
    # SUBMITTED | UNVERIFIED | PROVISIONAL | TRUSTED | RESOLVED
    confirmations = Column(Integer, default=0, nullable=False)
    clear_votes = Column(Integer, default=0, nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)
    expires_at = Column(DateTime(timezone=True), nullable=True)

    edge = relationship("RoadEdge", back_populates="clusters")
    audit_logs = relationship("HazardAuditLog", back_populates="cluster", cascade="all, delete-orphan")


class HazardAuditLog(Base):
    __tablename__ = "hazard_audit_logs"

    id = Column(Integer, primary_key=True, index=True)
    cluster_id = Column(Integer, ForeignKey("hazard_clusters.id", ondelete="CASCADE"), nullable=False, index=True)
    stage = Column(String(64), nullable=False)  # capture/ingest/verify/cluster/score/route
    details = Column(JSONB, default=dict, nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    cluster = relationship("HazardCluster", back_populates="audit_logs")


class HazardVote(Base):
    """One peer decision per voter and hazard, preventing repeat-vote inflation."""

    __tablename__ = "hazard_votes"
    __table_args__ = (UniqueConstraint("cluster_id", "voter_key", name="uq_hazard_vote_voter"),)

    id = Column(Integer, primary_key=True, index=True)
    cluster_id = Column(Integer, ForeignKey("hazard_clusters.id", ondelete="CASCADE"), nullable=False, index=True)
    voter_key = Column(String(64), nullable=False)
    vote = Column(String(16), nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class PushSubscription(Base):
    """Web Push subscription for area-based hazard alerts."""

    __tablename__ = "push_subscriptions"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    endpoint = Column(Text, nullable=False)
    p256dh = Column(Text, nullable=False)
    auth = Column(Text, nullable=False)
    area_lat = Column(Float, nullable=True)
    area_lon = Column(Float, nullable=True)
    radius_m = Column(Float, default=5000.0, nullable=False)
    active = Column(Boolean, default=True, nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    user = relationship("User")


class DispatchAssignment(Base):
    """Municipal dispatch assignment for a hazard cluster."""

    __tablename__ = "dispatch_assignments"

    id = Column(Integer, primary_key=True, index=True)
    cluster_id = Column(Integer, ForeignKey("hazard_clusters.id", ondelete="CASCADE"), nullable=False, index=True)
    assigned_to_user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    assigned_by_user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    status = Column(String(32), default="assigned", nullable=False)  # assigned | in_progress | resolved | rejected
    notes = Column(Text, nullable=True)
    assigned_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), nullable=True)
    resolved_at = Column(DateTime(timezone=True), nullable=True)


class AuthorityZone(Base):
    """Municipal coverage zone (polygon) for scoped dispatch."""

    __tablename__ = "authority_zones"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(255), nullable=False)
    description = Column(Text, nullable=True)
    geom = Column(Geometry("POLYGON", srid=4326), nullable=False)
    created_by_user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
