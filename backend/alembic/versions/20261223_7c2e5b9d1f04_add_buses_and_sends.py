"""add buses and sends

Revision ID: 7c2e5b9d1f04
Revises: 5d0c7be1a942
Create Date: 2026-12-23 03:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "7c2e5b9d1f04"
down_revision: str | None = "5d0c7be1a942"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "audio_sessions", sa.Column("buses", sa.JSON(), server_default="[]", nullable=False)
    )
    op.add_column("tracks", sa.Column("output_bus", sa.String(length=32), nullable=True))
    op.add_column("tracks", sa.Column("sends", sa.JSON(), server_default="[]", nullable=False))


def downgrade() -> None:
    op.drop_column("tracks", "sends")
    op.drop_column("tracks", "output_bus")
    op.drop_column("audio_sessions", "buses")
