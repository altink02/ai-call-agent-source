"""Phase 2: agent examples, playbook/instructions/rules, provider inference record.

Revision ID: p2a7e1x9q0z1
Revises: e3b845b91a4f
Create Date: 2026-12-22
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

import app.db.types

revision = "p2a7e1x9q0z1"
down_revision = "e3b845b91a4f"
branch_labels = None
depends_on = None


def _inspector() -> sa.Inspector:
    return sa.inspect(op.get_bind())


def _table_exists(name: str) -> bool:
    return _inspector().has_table(name)


def _column_exists(table: str, column: str) -> bool:
    return any(c["name"] == column for c in _inspector().get_columns(table))


def _index_exists(table: str, index: str) -> bool:
    return any(i["name"] == index for i in _inspector().get_indexes(table))


def upgrade() -> None:
    # 1. Examples & Training — owner-approved conversation examples and corrections.
    if not _table_exists("agent_examples"):
      op.create_table(
          "agent_examples",
          sa.Column("tenant_id", sa.Uuid(), nullable=False),
          sa.Column("agent_id", sa.Uuid(), nullable=False),
          sa.Column("customer_says", sa.Text(), nullable=False),
          sa.Column("assistant_should_say", sa.Text(), nullable=False),
          sa.Column("action_hint", sa.Text(), nullable=False),
          sa.Column("why", sa.Text(), nullable=False),
          sa.Column("language", sa.String(length=10), nullable=False),
          sa.Column("scenario", sa.String(length=80), nullable=False),
          sa.Column("status", sa.String(length=16), nullable=False),
          sa.Column("origin", sa.String(length=16), nullable=False),
          sa.Column("source_message", sa.Text(), nullable=False),
          sa.Column("source_reply", sa.Text(), nullable=False),
          sa.Column("created_by_id", sa.Uuid(), nullable=True),
          sa.Column("id", sa.Uuid(), nullable=False),
          sa.Column(
              "created_at",
              app.db.types.UTCDateTime(),
              server_default=sa.text("(CURRENT_TIMESTAMP)"),
              nullable=False,
          ),
          sa.Column(
              "updated_at",
              app.db.types.UTCDateTime(),
              server_default=sa.text("(CURRENT_TIMESTAMP)"),
              nullable=False,
          ),
          sa.ForeignKeyConstraint(["agent_id"], ["agents.id"], ondelete="CASCADE"),
          sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
          sa.PrimaryKeyConstraint("id"),
      )
    for idx_name, cols in (
        ("ix_agent_examples_agent_id", ["agent_id"]),
        ("ix_agent_examples_created_at", ["created_at"]),
        ("ix_agent_examples_status", ["agent_id", "status"]),
        ("ix_agent_examples_tenant_id", ["tenant_id"]),
    ):
        if not _index_exists("agent_examples", idx_name):
            op.create_index(idx_name, "agent_examples", cols, unique=False)

    # 2. Structured playbook / owner instructions / rules on the agent (draft config).
    #    server_default matches the model so `alembic check` stays clean, and lets the
    #    migration apply to an agents table that already has rows (SQLite requires a
    #    default for ADD COLUMN NOT NULL).
    if not _column_exists("agents", "playbook"):
        op.add_column(
            "agents",
            sa.Column("playbook", sa.JSON(), nullable=False, server_default="{}"),
        )
    if not _column_exists("agents", "instructions"):
        op.add_column(
            "agents",
            sa.Column("instructions", sa.JSON(), nullable=False, server_default="{}"),
        )
    if not _column_exists("agents", "agent_rules"):
        op.add_column(
            "agents",
            sa.Column("agent_rules", sa.JSON(), nullable=False, server_default="{}"),
        )

    # 3. Provider inference record — an HTTP health response is not inference; this is.
    if not _column_exists("provider_configs", "last_inference_at"):
        op.add_column(
            "provider_configs",
            sa.Column("last_inference_at", sa.DateTime(), nullable=True),
        )
    if not _column_exists("provider_configs", "last_inference"):
        op.add_column(
            "provider_configs",
            sa.Column("last_inference", sa.JSON(), nullable=False, server_default="{}"),
        )


def downgrade() -> None:
    op.drop_column("provider_configs", "last_inference")
    op.drop_column("provider_configs", "last_inference_at")
    op.drop_column("agents", "agent_rules")
    op.drop_column("agents", "instructions")
    op.drop_column("agents", "playbook")
    with op.batch_alter_table("agent_examples", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_agent_examples_tenant_id"))
        batch_op.drop_index(batch_op.f("ix_agent_examples_status"))
        batch_op.drop_index(batch_op.f("ix_agent_examples_created_at"))
        batch_op.drop_index(batch_op.f("ix_agent_examples_agent_id"))
    op.drop_table("agent_examples")
