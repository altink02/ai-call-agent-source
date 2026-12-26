"""Close the nullable-JSON drifts on agents/provider_configs (V2.2 A4 / V21-N8).

The owner database was originally created via ``create_all`` while these four
columns were still nullable in the models; the later migrations then skipped
them (``_column_exists`` short-circuit), so the live schema stayed nullable
while the models and fresh migration chains declare ``nullable=False`` —
exactly what ``alembic check`` reports as drift on the acceptance database.

This migration is idempotent and non-destructive:

1. backfill every NULL to ``{}`` (no row is deleted or rewritten otherwise);
2. flip only the columns that are still nullable to ``NOT NULL`` with the
   same server default the models declare.

Fresh databases (already NOT NULL) are untouched — the inspector check makes
it a no-op there. No data is dropped; no reset.

Revision ID: v22jsonnn01
Revises: adptvscn01
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "v22jsonnn01"
down_revision = "adptvscn01"
branch_labels = None
depends_on = None

_TARGETS: tuple[tuple[str, str], ...] = (
    ("agents", "playbook"),
    ("agents", "instructions"),
    ("agents", "agent_rules"),
    ("provider_configs", "last_inference"),
)


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    for table, column in _TARGETS:
        if not inspector.has_table(table):
            continue
        columns = {c["name"]: c for c in inspector.get_columns(table)}
        target = columns.get(column)
        if target is None:
            continue
        # 1) preserve every existing row: NULL → {}
        bind.execute(
            sa.text(f"UPDATE {table} SET {column} = '{{}}' WHERE {column} IS NULL")
        )
        # 2) only flip columns that actually drifted
        if target.get("nullable", True):
            with op.batch_alter_table(table) as batch_op:
                batch_op.alter_column(
                    column,
                    existing_type=sa.JSON(),
                    nullable=False,
                    server_default="{}",
                )


def downgrade() -> None:
    # Reintroducing nullable JSON would recreate the drift this migration
    # closes; the schema stays stricter on downgrade (records are preserved).
    pass
