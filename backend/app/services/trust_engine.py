"""Trust Engine (Stage 5).

Trust formula from BUILD_PROMPT.md Section 3:
    T = 0.35 * I + 0.25 * G + 0.20 * D + 0.20 * P

Freshness / exponential time decay:
    T(t) = T0 * exp(-k * dt)

Lifecycle states:
    SUBMITTED | UNVERIFIED (T < 0.40) | PROVISIONAL (0.40 <= T < 0.69) |
    TRUSTED (T >= 0.70) | RESOLVED
"""

import math
from datetime import datetime, timezone, timedelta

# Weights per spec
W_IMAGE = 0.35
W_GEO_TIME = 0.25
W_DUPLICATE = 0.20
W_PEER = 0.20

# Decay constant k (per hour). T drops ~37% every 1/k hours.
K_DECAY = 0.15

# Status thresholds
THRESH_UNVERIFIED = 0.40
THRESH_PROVISIONAL = 0.69
THRESH_TRUSTED = 0.70

RESOLVED_AGE_HOURS = 2.0  # auto-resolve after ~2h without fresh evidence


def compute_trust(
    image_conf: float,
    geo_time: float,
    duplicate_support: float,
    peer_confirm: float,
    cluster_age_hours: float = 0.0,
    base_trust: float | None = None,
) -> float:
    """Compute (and optionally decay) a trust score in [0, 1].

    If base_trust is provided, apply exponential decay from that base over
    cluster_age_hours instead of recomputing from raw signals.
    """
    if base_trust is not None and cluster_age_hours > 0:
        decayed = base_trust * math.exp(-K_DECAY * cluster_age_hours)
        return max(0.0, min(1.0, decayed))

    I = max(0.0, min(1.0, image_conf))
    G = max(0.0, min(1.0, geo_time))
    D = max(0.0, min(1.0, duplicate_support))
    P = max(0.0, min(1.0, peer_confirm))

    T = W_IMAGE * I + W_GEO_TIME * G + W_DUPLICATE * D + W_PEER * P
    return max(0.0, min(1.0, T))


def decay_trust(base_trust: float, age_hours: float) -> float:
    """Apply exponential time decay to an existing trust score."""
    return compute_trust(0, 0, 0, 0, cluster_age_hours=age_hours, base_trust=base_trust)


def lifecycle_status(trust: float) -> str:
    """Map a trust score to a lifecycle state."""
    if trust < THRESH_UNVERIFIED:
        return "UNVERIFIED"
    if trust < THRESH_TRUSTED:
        return "PROVISIONAL"
    return "TRUSTED"


def should_resolve(
    status: str,
    trust: float,
    updated_at: datetime | None,
    clear_votes: int,
    confirmations: int,
    clear_vote_threshold: int = 3,
) -> bool:
    """Decide whether a cluster should transition to RESOLVED."""
    if status == "RESOLVED":
        return True
    # Sufficient "Road is Clear" peer confirmations
    if clear_votes >= clear_vote_threshold:
        return True
    # Auto-resolve after ~2 hours with no fresh evidence and low trust
    if updated_at is not None:
        age_hours = (datetime.now(timezone.utc) - updated_at).total_seconds() / 3600.0
        if age_hours >= RESOLVED_AGE_HOURS and trust < THRESH_TRUSTED:
            return True
    return False
