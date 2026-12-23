"""add track automation

Revision ID: c3f81b6a2e97
Revises: 771da87ba58f
Create Date: 2026-12-23 05:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c3f81b6a2e97"
down_revision: str | None = "771da87ba58f"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("tracks", sa.Column("automation", sa.JSON(), nullable=False, server_default="[]"))


def downgrade() -> None:
    op.drop_column("tracks", "automation")
