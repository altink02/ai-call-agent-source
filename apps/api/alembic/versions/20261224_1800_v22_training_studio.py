"""Training Studio foundation tables (V2.2 Phase G).

Additive only: ``training_datasets``, ``training_dataset_items`` and
``training_dataset_versions``. No existing table is touched and no row can
be lost — downgrade drops only these three.

The tables are data-only: they snapshot owner-approved examples and
authorized audio *references*. They never store weights, adapters or
training state (weight fine-tuning is an unavailable method in V2.2 —
see docs/TRAINING_STUDIO.md).

Revision ID: v22train01
Revises: v22jsonnn01
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "v22train01"
down_revision = "v22jsonnn01"
branch_labels = None
depends_on = None


def _table_exists(name: str) -> bool:
    from sqlalchemy import inspect

    return inspect(op.get_bind()).has_table(name)


def _index_exists(table: str, name: str) -> bool:
    from sqlalchemy import inspect

    return any(i["name"] == name for i in inspect(op.get_bind()).get_indexes(table))


def upgrade() -> None:
    if not _table_exists("training_datasets"):
        op.create_table(
            "training_datasets",
            sa.Column("tenant_id", sa.Uuid(), nullable=False),
            sa.Column("agent_id", sa.Uuid(), nullable=False),
            sa.Column("name", sa.String(length=200), nullable=False),
            sa.Column("description", sa.Text(), nullable=False),
            sa.Column("variant", sa.String(length=16), nullable=False),
            sa.Column("modality", sa.String(length=16), nullable=False),
            sa.Column("split_seed", sa.String(length=64), nullable=False),
            sa.Column("eval_ratio", sa.Float(), nullable=False),
            sa.Column("status", sa.String(length=16), nullable=False),
            sa.Column("item_count", sa.Integer(), nullable=False),
            sa.Column("eval_count", sa.Integer(), nullable=False),
            sa.Column("created_by_id", sa.Uuid(), nullable=True),
            sa.Column("id", sa.Uuid(), nullable=False),
            sa.Column(
                "created_at",
                sa.DateTime(),
                nullable=False,
                server_default=sa.text("(CURRENT_TIMESTAMP)"),
            ),
            sa.Column(
                "updated_at",
                sa.DateTime(),
                nullable=False,
                server_default=sa.text("(CURRENT_TIMESTAMP)"),
            ),
            sa.ForeignKeyConstraint(
                ["tenant_id"], ["tenants.id"], ondelete="CASCADE"
            ),
            sa.ForeignKeyConstraint(["agent_id"], ["agents.id"], ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint(
                "tenant_id", "agent_id", "name", name="uq_training_dataset_name"
            ),
        )
        op.create_index(
            "ix_training_datasets_tenant_id", "training_datasets", ["tenant_id"]
        )
        op.create_index(
            "ix_training_datasets_agent_id", "training_datasets", ["agent_id"]
        )
        op.create_index(
            "ix_training_dataset_variant", "training_datasets", ["tenant_id", "variant"]
        )

    if not _table_exists("training_dataset_items"):
        op.create_table(
            "training_dataset_items",
            sa.Column("dataset_id", sa.Uuid(), nullable=False),
            sa.Column("tenant_id", sa.Uuid(), nullable=False),
            sa.Column("kind", sa.String(length=16), nullable=False),
            sa.Column("content_key", sa.String(length=64), nullable=False),
            sa.Column("split", sa.String(length=8), nullable=False),
            sa.Column("customer_says", sa.Text(), nullable=False),
            sa.Column("assistant_should_say", sa.Text(), nullable=False),
            sa.Column("language", sa.String(length=16), nullable=False),
            sa.Column("scenario", sa.String(length=80), nullable=False),
            sa.Column("origin", sa.String(length=16), nullable=False),
            sa.Column("audio_authorized", sa.Boolean(), nullable=False),
            sa.Column("recording_id", sa.Uuid(), nullable=True),
            sa.Column("recording_checksum", sa.String(length=64), nullable=True),
            sa.Column("source_example_id", sa.Uuid(), nullable=True),
            sa.Column("id", sa.Uuid(), nullable=False),
            sa.Column(
                "created_at",
                sa.DateTime(),
                nullable=False,
                server_default=sa.text("(CURRENT_TIMESTAMP)"),
            ),
            sa.Column(
                "updated_at",
                sa.DateTime(),
                nullable=False,
                server_default=sa.text("(CURRENT_TIMESTAMP)"),
            ),
            sa.ForeignKeyConstraint(
                ["dataset_id"], ["training_datasets.id"], ondelete="CASCADE"
            ),
            sa.ForeignKeyConstraint(
                ["tenant_id"], ["tenants.id"], ondelete="CASCADE"
            ),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint(
                "dataset_id", "content_key", name="uq_training_item_key"
            ),
        )
        op.create_index(
            "ix_training_dataset_items_dataset_id",
            "training_dataset_items",
            ["dataset_id"],
        )
        op.create_index(
            "ix_training_dataset_items_tenant_id",
            "training_dataset_items",
            ["tenant_id"],
        )
        op.create_index(
            "ix_training_dataset_items_content_key",
            "training_dataset_items",
            ["content_key"],
        )
        op.create_index(
            "ix_training_item_split", "training_dataset_items", ["dataset_id", "split"]
        )

    if not _table_exists("training_dataset_versions"):
        op.create_table(
            "training_dataset_versions",
            sa.Column("dataset_id", sa.Uuid(), nullable=False),
            sa.Column("tenant_id", sa.Uuid(), nullable=False),
            sa.Column("version", sa.Integer(), nullable=False),
            sa.Column("items", sa.JSON(), nullable=False),
            sa.Column("split", sa.JSON(), nullable=False),
            sa.Column("checksum_sha256", sa.String(length=64), nullable=False),
            sa.Column("notes", sa.Text(), nullable=False),
            sa.Column("created_by_id", sa.Uuid(), nullable=True),
            sa.Column("id", sa.Uuid(), nullable=False),
            sa.Column(
                "created_at",
                sa.DateTime(),
                nullable=False,
                server_default=sa.text("(CURRENT_TIMESTAMP)"),
            ),
            sa.Column(
                "updated_at",
                sa.DateTime(),
                nullable=False,
                server_default=sa.text("(CURRENT_TIMESTAMP)"),
            ),
            sa.ForeignKeyConstraint(
                ["dataset_id"], ["training_datasets.id"], ondelete="CASCADE"
            ),
            sa.ForeignKeyConstraint(
                ["tenant_id"], ["tenants.id"], ondelete="CASCADE"
            ),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint(
                "dataset_id", "version", name="uq_training_dataset_version"
            ),
        )
        op.create_index(
            "ix_training_dataset_versions_dataset_id",
            "training_dataset_versions",
            ["dataset_id"],
        )
        op.create_index(
            "ix_training_dataset_versions_tenant_id",
            "training_dataset_versions",
            ["tenant_id"],
        )

    # TimestampMixin + variant.index=True indexes that autogenerate expects.
    for name, table, cols in (
        ("ix_training_datasets_created_at", "training_datasets", ["created_at"]),
        ("ix_training_dataset_items_created_at", "training_dataset_items", ["created_at"]),
        (
            "ix_training_dataset_versions_created_at",
            "training_dataset_versions",
            ["created_at"],
        ),
        ("ix_training_datasets_variant", "training_datasets", ["variant"]),
    ):
        if not _index_exists(table, name):
            op.create_index(name, table, cols)


def downgrade() -> None:
    for table, name in (
        ("training_datasets", "ix_training_datasets_variant"),
        ("training_dataset_versions", "ix_training_dataset_versions_created_at"),
        ("training_dataset_items", "ix_training_dataset_items_created_at"),
        ("training_datasets", "ix_training_datasets_created_at"),
        ("training_datasets", "ix_training_dataset_variant"),
    ):
        if _table_exists(table) and _index_exists(table, name):
            op.drop_index(name, table_name=table)
    op.drop_table("training_dataset_versions")
    op.drop_table("training_dataset_items")
    op.drop_table("training_datasets")
