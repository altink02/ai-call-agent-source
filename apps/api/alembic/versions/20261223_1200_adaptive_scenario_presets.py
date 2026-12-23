"""Adaptive simulation scenario presets (V2 §7).

Owner-saved customer scenarios for the adaptive roleplay runner. Built-in
presets (friendly, impatient, confused, dissatisfied, discount, reschedule,
unavailable service, language switch, informal Gheg) are code constants merged
at read time — only owner-created presets are stored, tenant-scoped.

Revision ID: adptvscn01
Revises: p31a0bfref01
"""

from __future__ import annotations

import contextlib

import app.db.types as dt
import sqlalchemy as sa
from alembic import op

revision = "adptvscn01"
down_revision = "p31a0bfref01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if inspector.has_table("adaptive_presets"):
        indexes = {i["name"] for i in inspector.get_indexes("adaptive_presets")}
        if "ix_adaptive_presets_tenant_id" not in indexes:
            op.create_index("ix_adaptive_presets_tenant_id", "adaptive_presets", ["tenant_id"])
        if "ix_adaptive_presets_created_at" not in indexes:
            op.create_index("ix_adaptive_presets_created_at", "adaptive_presets", ["created_at"])
        return
    op.create_table(
        "adaptive_presets",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("persona", sa.String(length=40), nullable=False),
        sa.Column("scenario", sa.Text(), nullable=False),
        sa.Column("goal", sa.String(length=500), nullable=False),
        sa.Column("language", sa.String(length=8), nullable=False),
        sa.Column(
            "created_at",
            dt.UTCDateTime(),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            dt.UTCDateTime(),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", "name", name="uq_adaptive_preset_name"),
    )
    op.create_index("ix_adaptive_presets_tenant_id", "adaptive_presets", ["tenant_id"])
    op.create_index(
        "ix_adaptive_presets_created_at", "adaptive_presets", ["created_at"]
    )


def downgrade() -> None:
    # Tolerant drops: this table shipped in two steps while the index list was
    # being corrected, so a partially-created schema must still roll back.
    for index in ("ix_adaptive_presets_created_at", "ix_adaptive_presets_tenant_id"):
        with contextlib.suppress(Exception):  # index may be absent on this database
            op.drop_index(index, table_name="adaptive_presets")
    op.drop_table("adaptive_presets")
