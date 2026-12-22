"""add session revision and render worker

Revision ID: 4c1f0a9e2b7d
Revises: e1132c8981cb
Create Date: 2026-12-22 23:10:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "4c1f0a9e2b7d"
down_revision: str | None = "e1132c8981cb"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("audio_sessions", schema=None) as batch_op:
        batch_op.add_column(sa.Column("revision", sa.Integer(), server_default="1", nullable=False))
    with op.batch_alter_table("renders", schema=None) as batch_op:
        batch_op.add_column(sa.Column("worker_pid", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("session_revision", sa.Integer(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("renders", schema=None) as batch_op:
        batch_op.drop_column("session_revision")
        batch_op.drop_column("worker_pid")
    with op.batch_alter_table("audio_sessions", schema=None) as batch_op:
        batch_op.drop_column("revision")
