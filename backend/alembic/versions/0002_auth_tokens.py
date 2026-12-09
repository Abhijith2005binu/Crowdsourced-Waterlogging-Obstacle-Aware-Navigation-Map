"""Ensure auth tokens / columns exist (idempotent guard after 0002_auth_fields).

Revision ID: 0002_auth_tokens
Revises: 0002_auth_fields
Create Date: 2026-12-10 00:00:00.000000
"""
from typing import Sequence, Union

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0002_auth_tokens"
down_revision: Union[str, None] = "0002_auth_fields"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 0002_auth_fields already created these columns & refresh_tokens table.
    # Keep idempotent SQL guards so upgrading from either state succeeds cleanly.
    op.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS google_sub VARCHAR(255)")
    op.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS auth_provider VARCHAR(32) NOT NULL DEFAULT 'local'")
    op.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS consent BOOLEAN NOT NULL DEFAULT FALSE")


def downgrade() -> None:
    pass
