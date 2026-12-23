"""add version history feedback and preferences

Revision ID: cb6f2fc959b0
Revises: a014bc6655be
Create Date: 2026-12-22 22:18:56.230036
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "cb6f2fc959b0"
down_revision: str | None = "a014bc6655be"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "preferences",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("scope", sa.String(length=80), nullable=False),
        sa.Column("project_id", sa.String(length=36), nullable=True),
        sa.Column("genre", sa.String(length=50), nullable=True),
        sa.Column("dimension", sa.String(length=32), nullable=False),
        sa.Column("amount", sa.Integer(), nullable=False),
        sa.Column("note", sa.String(length=300), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("source", sa.String(length=16), nullable=False),
        sa.Column("evidence", sa.JSON(), nullable=False),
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
            name=op.f("fk_preferences_project_id_projects"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_preferences")),
        sa.UniqueConstraint("scope", "dimension", name="uq_preference_scope"),
    )
    with op.batch_alter_table("preferences", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_preferences_project_id"), ["project_id"], unique=False)
        batch_op.create_index(batch_op.f("ix_preferences_scope"), ["scope"], unique=False)

    op.create_table(
        "session_revisions",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("session_id", sa.Integer(), nullable=False),
        sa.Column("number", sa.Integer(), nullable=False),
        sa.Column("parent_id", sa.String(length=36), nullable=True),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("author", sa.String(length=16), nullable=False),
        sa.Column("label", sa.String(length=200), nullable=True),
        sa.Column("summary", sa.String(length=300), nullable=False),
        sa.Column("changes", sa.JSON(), nullable=False),
        sa.Column("scope", sa.JSON(), nullable=False),
        sa.Column("explanation", sa.Text(), nullable=True),
        sa.Column("state", sa.JSON(), nullable=False),
        sa.Column("state_hash", sa.String(length=64), nullable=False),
        sa.Column("metrics", sa.JSON(), nullable=True),
        sa.Column("decision", sa.String(length=16), nullable=True),
        sa.Column("execution_id", sa.String(length=36), nullable=True),
        sa.Column("request_id", sa.String(length=64), nullable=True),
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
            ["parent_id"],
            ["session_revisions.id"],
            name=op.f("fk_session_revisions_parent_id_session_revisions"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["session_id"],
            ["audio_sessions.id"],
            name=op.f("fk_session_revisions_session_id_audio_sessions"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_session_revisions")),
        sa.UniqueConstraint("session_id", "number", name="uq_session_revision_number"),
        sa.UniqueConstraint("session_id", "request_id", name="uq_session_revision_request"),
    )
    with op.batch_alter_table("session_revisions", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_session_revisions_parent_id"), ["parent_id"], unique=False
        )
        batch_op.create_index(
            batch_op.f("ix_session_revisions_session_id"), ["session_id"], unique=False
        )

    op.create_table(
        "feedback",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("project_id", sa.String(length=36), nullable=False),
        sa.Column("target_type", sa.String(length=16), nullable=False),
        sa.Column("target_id", sa.String(length=64), nullable=False),
        sa.Column("conversation_id", sa.String(length=64), nullable=True),
        sa.Column("execution_id", sa.String(length=36), nullable=True),
        sa.Column("revision_id", sa.String(length=36), nullable=True),
        sa.Column("rating", sa.String(length=8), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("comment", sa.Text(), nullable=False),
        sa.Column("wishes", sa.JSON(), nullable=False),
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
            name=op.f("fk_feedback_project_id_projects"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["revision_id"],
            ["session_revisions.id"],
            name=op.f("fk_feedback_revision_id_session_revisions"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_feedback")),
        sa.UniqueConstraint("project_id", "target_type", "target_id", name="uq_feedback_target"),
    )
    with op.batch_alter_table("feedback", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_feedback_project_id"), ["project_id"], unique=False)

    with op.batch_alter_table("audio_sessions", schema=None) as batch_op:
        batch_op.add_column(sa.Column("import_report", sa.JSON(), nullable=True))

    with op.batch_alter_table("renders", schema=None) as batch_op:
        batch_op.add_column(sa.Column("revision_id", sa.String(length=36), nullable=True))
        batch_op.create_index(batch_op.f("ix_renders_revision_id"), ["revision_id"], unique=False)
        batch_op.create_foreign_key(
            batch_op.f("fk_renders_revision_id_session_revisions"),
            "session_revisions",
            ["revision_id"],
            ["id"],
            ondelete="SET NULL",
        )

    # Rebuild tracks with AUTOINCREMENT, so the id of a deleted track is never reused.
    # Foreign keys are off during migrations (see env.py), so the rebuild cascades nowhere.
    with op.batch_alter_table(
        "tracks", recreate="always", table_kwargs={"sqlite_autoincrement": True}
    ):
        pass


def downgrade() -> None:
    with op.batch_alter_table("renders", schema=None) as batch_op:
        batch_op.drop_constraint(
            batch_op.f("fk_renders_revision_id_session_revisions"), type_="foreignkey"
        )
        batch_op.drop_index(batch_op.f("ix_renders_revision_id"))
        batch_op.drop_column("revision_id")

    with op.batch_alter_table("audio_sessions", schema=None) as batch_op:
        batch_op.drop_column("import_report")

    with op.batch_alter_table("feedback", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_feedback_project_id"))

    op.drop_table("feedback")
    with op.batch_alter_table("session_revisions", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_session_revisions_session_id"))
        batch_op.drop_index(batch_op.f("ix_session_revisions_parent_id"))

    op.drop_table("session_revisions")
    with op.batch_alter_table("preferences", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_preferences_scope"))
        batch_op.drop_index(batch_op.f("ix_preferences_project_id"))

    op.drop_table("preferences")
