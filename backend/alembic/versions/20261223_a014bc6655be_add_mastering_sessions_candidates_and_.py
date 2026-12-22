"""add mastering sessions candidates and exports

Revision ID: a014bc6655be
Revises: 24120570dff1
Create Date: 2026-12-23 01:17:11.613858
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a014bc6655be"
down_revision: str | None = "24120570dff1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "mastering_sessions",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("project_id", sa.String(length=36), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("source_kind", sa.String(length=16), nullable=False),
        sa.Column("source_session_id", sa.Integer(), nullable=True),
        sa.Column("source_render_id", sa.String(length=36), nullable=True),
        sa.Column("source_track_id", sa.Integer(), nullable=True),
        sa.Column("source_revision", sa.Integer(), nullable=True),
        sa.Column("source_info", sa.JSON(), nullable=True),
        sa.Column("source_analysis", sa.JSON(), nullable=True),
        sa.Column("reference_file", sa.String(length=255), nullable=True),
        sa.Column("reference_options", sa.JSON(), nullable=False),
        sa.Column("profile", sa.JSON(), nullable=False),
        sa.Column("controls", sa.JSON(), nullable=False),
        sa.Column("config", sa.JSON(), nullable=True),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("history", sa.JSON(), nullable=False),
        sa.Column("worker_pid", sa.Integer(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
            name=op.f("fk_mastering_sessions_project_id_projects"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_mastering_sessions")),
    )
    with op.batch_alter_table("mastering_sessions", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_mastering_sessions_project_id"), ["project_id"], unique=False
        )

    op.create_table(
        "mastering_candidates",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("mastering_id", sa.String(length=36), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("stage", sa.String(length=24), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("cancel_requested", sa.Boolean(), nullable=False),
        sa.Column("start_seconds", sa.Double(), nullable=True),
        sa.Column("duration_seconds", sa.Double(), nullable=True),
        sa.Column("source_revision", sa.Integer(), nullable=True),
        sa.Column("settings_revision", sa.Integer(), nullable=False),
        sa.Column("config", sa.JSON(), nullable=False),
        sa.Column("explanation", sa.Text(), nullable=False),
        sa.Column("file_name", sa.String(length=255), nullable=True),
        sa.Column("analysis", sa.JSON(), nullable=True),
        sa.Column("evaluation", sa.JSON(), nullable=True),
        sa.Column("gain_reduction", sa.JSON(), nullable=False),
        sa.Column("loudness", sa.JSON(), nullable=True),
        sa.Column("finalized_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("processing_seconds", sa.Double(), nullable=True),
        sa.Column("worker_pid", sa.Integer(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["mastering_id"],
            ["mastering_sessions.id"],
            name=op.f("fk_mastering_candidates_mastering_id_mastering_sessions"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_mastering_candidates")),
    )
    with op.batch_alter_table("mastering_candidates", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_mastering_candidates_mastering_id"), ["mastering_id"], unique=False
        )

    op.create_table(
        "mastering_exports",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("candidate_id", sa.String(length=36), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("stage", sa.String(length=24), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("cancel_requested", sa.Boolean(), nullable=False),
        sa.Column("format", sa.String(length=8), nullable=False),
        sa.Column("sample_rate", sa.Integer(), nullable=False),
        sa.Column("bit_depth", sa.Integer(), nullable=True),
        sa.Column("file_name", sa.String(length=255), nullable=False),
        sa.Column("tags", sa.JSON(), nullable=False),
        sa.Column("verification", sa.JSON(), nullable=True),
        sa.Column("warnings", sa.JSON(), nullable=False),
        sa.Column("worker_pid", sa.Integer(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["candidate_id"],
            ["mastering_candidates.id"],
            name=op.f("fk_mastering_exports_candidate_id_mastering_candidates"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_mastering_exports")),
    )
    with op.batch_alter_table("mastering_exports", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_mastering_exports_candidate_id"), ["candidate_id"], unique=False
        )


def downgrade() -> None:
    with op.batch_alter_table("mastering_exports", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_mastering_exports_candidate_id"))

    op.drop_table("mastering_exports")
    with op.batch_alter_table("mastering_candidates", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_mastering_candidates_mastering_id"))

    op.drop_table("mastering_candidates")
    with op.batch_alter_table("mastering_sessions", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_mastering_sessions_project_id"))

    op.drop_table("mastering_sessions")
