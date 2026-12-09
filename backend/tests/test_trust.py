"""Unit tests for the trust engine & decay (BUILD_PROMPT.md Section 3)."""

import pytest
from app.services.trust_engine import compute_trust, decay_trust, lifecycle_status, should_resolve
from datetime import datetime, timezone, timedelta


def test_trust_formula_range():
    T = compute_trust(1.0, 1.0, 1.0, 1.0)
    assert 0.0 <= T <= 1.0
    assert abs(T - 1.0) < 1e-6


def test_trust_weighted_sum():
    # T = 0.35I + 0.25G + 0.20D + 0.20P
    T = compute_trust(image_conf=1.0, geo_time=0.0, duplicate_support=0.0, peer_confirm=0.0)
    assert abs(T - 0.35) < 1e-6
    T = compute_trust(image_conf=0.0, geo_time=1.0, duplicate_support=0.0, peer_confirm=0.0)
    assert abs(T - 0.25) < 1e-6
    T = compute_trust(image_conf=0.0, geo_time=0.0, duplicate_support=1.0, peer_confirm=0.0)
    assert abs(T - 0.20) < 1e-6
    T = compute_trust(image_conf=0.0, geo_time=0.0, duplicate_support=0.0, peer_confirm=1.0)
    assert abs(T - 0.20) < 1e-6


def test_lifecycle_thresholds():
    assert lifecycle_status(0.0) == "UNVERIFIED"
    assert lifecycle_status(0.39) == "UNVERIFIED"
    assert lifecycle_status(0.40) == "PROVISIONAL"
    assert lifecycle_status(0.68) == "PROVISIONAL"
    assert lifecycle_status(0.69) == "PROVISIONAL"
    assert lifecycle_status(0.70) == "TRUSTED"
    assert lifecycle_status(1.0) == "TRUSTED"


def test_exponential_decay_reduces_trust():
    base = 0.9
    t1 = decay_trust(base, 0.0)
    t2 = decay_trust(base, 10.0)
    assert 0.0 < t2 < t1 <= base


def test_should_resolve_clear_votes():
    assert should_resolve("TRUSTED", 0.9, None, clear_votes=3, confirmations=0) is True


def test_should_resolve_age():
    old = datetime.now(timezone.utc) - timedelta(hours=3)
    assert should_resolve("TRUSTED", 0.5, old, clear_votes=0, confirmations=0) is True

    recent = datetime.now(timezone.utc) - timedelta(minutes=10)
    assert should_resolve("TRUSTED", 0.9, recent, clear_votes=0, confirmations=0) is False
