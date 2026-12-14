"""Store OSM road direction for legal directed routing."""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0003_road_edge_oneway"
down_revision: Union[str, None] = "0002_auth_tokens"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "road_edges",
        sa.Column("one_way", sa.Boolean(), nullable=False, server_default=sa.false()),
    )


def downgrade() -> None:
    op.drop_column("road_edges", "one_way")
