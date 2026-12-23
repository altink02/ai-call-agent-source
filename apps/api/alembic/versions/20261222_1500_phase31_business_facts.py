"""Phase 3.1: structured business facts on the agent (prices/hours/exceptions).

Revision ID: p31a0bfacts01
Revises: p2a7e1x9q0z1
Create Date: 2026-12-22
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "p31a0bfacts01"
down_revision = "p2a7e1x9q0z1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    existing = {c["name"] for c in inspector.get_columns("agents")}
    if "business_facts" not in existing:
        op.add_column("agents", sa.Column("business_facts", sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column("agents", "business_facts")
