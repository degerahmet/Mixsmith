"""add song sections

Revision ID: 9a4d3e7c6b15
Revises: 7c2e5b9d1f04
Create Date: 2026-12-23 04:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "9a4d3e7c6b15"
down_revision: str | None = "7c2e5b9d1f04"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("audio_sessions", sa.Column("sections", sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column("audio_sessions", "sections")
