"""add session usage to conversations

Codex reports the tokens of a whole thread, but runs stored that total as their own. This
turns stored totals into what each run used, and keeps the last total to count on from.

Revision ID: 5d0c7be1a942
Revises: cb6f2fc959b0
Create Date: 2026-12-23 01:20:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "5d0c7be1a942"
down_revision: str | None = "cb6f2fc959b0"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

COUNTS = ("input_tokens", "output_tokens")

conversations = sa.table(
    "agent_conversations",
    sa.column("id", sa.String),
    sa.column("session_usage", sa.JSON),
)
runs = sa.table(
    "agent_runs",
    sa.column("id", sa.String),
    sa.column("conversation_id", sa.String),
    sa.column("provider", sa.String),
    sa.column("created_at", sa.DateTime),
    *(sa.column(name, sa.Integer) for name in COUNTS),
)


def codex_runs(db: sa.Connection) -> Sequence[sa.Row]:
    return db.execute(
        sa.select(runs)
        .where(runs.c.provider == "codex", runs.c.input_tokens.is_not(None))
        .order_by(runs.c.created_at, runs.c.id)
    ).all()


def upgrade() -> None:
    with op.batch_alter_table("agent_conversations") as batch:
        batch.add_column(sa.Column("session_usage", sa.JSON(), nullable=True))

    db = op.get_bind()
    last: dict[str, dict[str, int]] = {}
    for row in codex_runs(db):
        total = {name: getattr(row, name) or 0 for name in COUNTS}
        before = last.get(row.conversation_id)
        # A smaller total means that a new thread started.
        if before and all(total[name] >= before[name] for name in COUNTS):
            own = {name: total[name] - before[name] for name in COUNTS}
            db.execute(runs.update().where(runs.c.id == row.id).values(**own))
        last[row.conversation_id] = total
    for conversation_id, total in last.items():
        db.execute(
            conversations.update()
            .where(conversations.c.id == conversation_id)
            .values(session_usage=total)
        )


def downgrade() -> None:
    """Turn each run's tokens back into thread totals, or upgrading again would subtract
    twice. The saved total fixes the last thread; earlier ones count up from their first run."""
    db = op.get_bind()
    saved = dict(db.execute(sa.select(conversations.c.id, conversations.c.session_usage)).all())
    by_conversation: dict[str, list[sa.Row]] = {}
    for row in codex_runs(db):
        by_conversation.setdefault(row.conversation_id, []).append(row)
    for conversation_id, items in by_conversation.items():
        totals: dict[str, dict[str, int]] = {}
        left = {name: (saved[conversation_id] or {}).get(name) or 0 for name in COUNTS}
        while items and left["input_tokens"] > 0:
            row = items.pop()
            totals[row.id] = dict(left)
            left = {name: max(0, left[name] - (getattr(row, name) or 0)) for name in COUNTS}
        total = dict.fromkeys(COUNTS, 0)
        for row in items:
            total = {name: total[name] + (getattr(row, name) or 0) for name in COUNTS}
            totals[row.id] = total
        for run_id, values in totals.items():
            db.execute(runs.update().where(runs.c.id == run_id).values(**values))

    with op.batch_alter_table("agent_conversations") as batch:
        batch.drop_column("session_usage")
