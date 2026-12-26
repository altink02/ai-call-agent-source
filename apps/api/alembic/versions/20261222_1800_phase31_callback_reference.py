"""Phase 3.1 correctness: owner-visible, idempotent callback reference.

The assistant must announce the SAME reference the stored row carries, and a
retried request must find the existing row instead of creating a duplicate.
`callbacks.reference` (nullable for pre-existing rows) is that handle.

Revision ID: p31a0bfref01
Revises: p31a0bfacts01
Create Date: 2026-12-22 18:00:00
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "p31a0bfref01"
down_revision = "p31a0bfacts01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    columns = {c["name"] for c in inspector.get_columns("callbacks")}
    indexes = {i["name"] for i in inspector.get_indexes("callbacks")}
    if "reference" not in columns:
        op.add_column("callbacks", sa.Column("reference", sa.String(length=64), nullable=True))
    if "ix_callbacks_reference" not in indexes:
        op.create_index("ix_callbacks_reference", "callbacks", ["reference"])
    # Idempotency: one row per (tenant, reference). A retried submission that races
    # past the lookup hits the unique index instead of creating a duplicate; the
    # writer then re-reads the existing row. NULL references (legacy rows) stay
    # exempt — SQLite treats NULLs as distinct in unique indexes.
    # Unique INDEX (not a table constraint): SQLite cannot ALTER in a constraint.
    if "uq_callbacks_tenant_reference" not in indexes:
        op.create_index(
            "uq_callbacks_tenant_reference",
            "callbacks",
            ["tenant_id", "reference"],
            unique=True,
        )


def downgrade() -> None:
    op.drop_index("uq_callbacks_tenant_reference", table_name="callbacks")
    op.drop_index("ix_callbacks_reference", table_name="callbacks")
    op.drop_column("callbacks", "reference")
