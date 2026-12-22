"""SQLite dev-lite column reconciliation must emit valid DDL for string server defaults.

Regression: Phase 2 added NOT NULL JSON columns with ``server_default="{}"``. The reconciler
emitted ``DEFAULT {}`` (unquoted) and the API refused to start on an existing SQLite database
with ``unrecognized token: "{"``.
"""

from __future__ import annotations

import sqlalchemy as sa
from app.db.session import _add_column_ddl


def _table_with(column: sa.Column) -> sa.Table:
    return sa.Table("agents", sa.MetaData(), sa.Column("id", sa.Integer), column)


def test_json_string_server_default_is_quoted() -> None:
    table = _table_with(
        sa.Column("playbook", sa.JSON(), nullable=False, server_default="{}")
    )
    ddl = _add_column_ddl(table, table.c.playbook)
    assert ddl is not None
    assert ddl.endswith("DEFAULT '{}'"), ddl


def test_string_server_default_with_quote_is_escaped() -> None:
    table = _table_with(sa.Column("note", sa.String(20), nullable=True, server_default="it's"))
    ddl = _add_column_ddl(table, table.c.note)
    assert ddl is not None
    assert ddl.endswith("DEFAULT 'it''s'"), ddl


def test_not_null_without_constant_default_is_not_attempted() -> None:
    table = _table_with(
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP"))
    )
    assert _add_column_ddl(table, table.c.created_at) is None
