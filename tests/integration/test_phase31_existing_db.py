"""Phase 3.1 connections — existing-database safety (source-review finding 3).

The owner's native installation runs the SQLite startup reconciliation path
(``create_all`` → verify → reconcile columns → reconcile indexes), NOT
``alembic upgrade``. Before round 2 that path added missing columns but never
missing indexes, so a pre-correctness database could silently lack the unique
``(tenant_id, reference)`` index that makes retried ticket/callback requests
duplicate-proof.

These tests exercise an EXISTING database copy (not only a fresh one) and are
complementary to ``tests/test_phase31_end_to_end.py::TestSqliteUpgrade``:

* fresh creation still yields the full schema and the phase-3.1 indexes;
* an index MISSING from an existing file is repaired by the startup path;
* repeated startup is idempotent;
* an existing pre-correctness database upgrades through BOTH supported paths —
  ``alembic upgrade head`` (subprocess) and the SQLite startup reconcilers —
  with agent settings, business facts and legacy rows preserved, and the
  ticket/callback workflow working afterwards;
* the owner's ``alembic_version`` (which may differ from head) is never
  stamped or rewritten by the SQLite path;
* pre-existing duplicate references are reported without deleting rows;
* records written before a full engine restart remain visible afterwards.

PostgreSQL/Docker execution of these paths is NOT RUN in this environment.
"""

from __future__ import annotations

import sqlite3
import uuid
from pathlib import Path
from typing import Any

import pytest
from app.db.base import Base
from app.db.session import _reconcile_sqlite_columns, _reconcile_sqlite_indexes
from app.models.contact import SupportTicket
from app.services.tool_services import ToolServices
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

pytestmark = pytest.mark.integration

REPO_ROOT = Path(__file__).resolve().parents[2]


# --------------------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------------------


async def _startup_path(conn: object) -> dict[str, Any]:
    """Mirror the SQLite branch of ``init_models`` exactly (owner startup path)."""
    import app.models  # noqa: F401  (registers every mapper)

    await conn.run_sync(Base.metadata.create_all)
    columns_added = await _reconcile_sqlite_columns(conn)
    indexes_added, conflicts = await _reconcile_sqlite_indexes(conn)
    return {
        "columns_added": columns_added,
        "indexes_added": indexes_added,
        "indexes_skipped": [str(c.get("index")) for c in conflicts],
        "conflicts": conflicts,
    }


def _alembic(*args: str, db_path: Path) -> Any:
    """Run alembic in a subprocess against a specific SQLite file (see test_migrations)."""
    import os
    import subprocess
    import sys

    env = dict(os.environ)
    env["DATABASE_URL"] = f"sqlite+aiosqlite:///{db_path.as_posix()}"
    env.pop("ENVIRONMENT", None)
    return subprocess.run(
        [sys.executable, "-m", "alembic", "-c", "alembic.ini", *args],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=300,
    )


def _indexes(db_path: Path, table: str) -> set[str]:
    con = sqlite3.connect(db_path)
    try:
        return {row[1] for row in con.execute(f'PRAGMA index_list("{table}")')}
    finally:
        con.close()


def _has_unique_index_on(db_path: Path, table: str, columns: set[str]) -> bool:
    """True when a unique index covers exactly ``columns`` (name may be an
    auto-generated sqlite_autoindex for table constraints)."""
    con = sqlite3.connect(db_path)
    try:
        for _seq, name, unique, _origin, _partial in con.execute(
            f'PRAGMA index_list("{table}")'
        ):
            if not unique:
                continue
            indexed = {row[2] for row in con.execute(f'PRAGMA index_info("{name}")')}
            if indexed == columns:
                return True
        return False
    finally:
        con.close()


def _columns(db_path: Path, table: str) -> set[str]:
    con = sqlite3.connect(db_path)
    try:
        return {row[1] for row in con.execute(f'PRAGMA table_info("{table}")')}
    finally:
        con.close()


def _insert_row(db_path: Path, table: str, values: dict[str, Any]) -> None:
    """Insert one row, filling required-but-unprovided columns with typed zeros.

    Used to seed a PRE-correctness schema with current-model-compatible data
    (the models gained columns after that schema was in use, so ORM inserts are
    not portable backwards — raw SQL against the actual table shape is).
    """
    con = sqlite3.connect(db_path)
    try:
        info = list(con.execute(f'PRAGMA table_info("{table}")'))
        row = dict(values)
        for _cid, name, type_, notnull, dflt, _pk in info:
            if name in row:
                continue
            if dflt is not None or not notnull:
                continue
            upper = (type_ or "").upper()
            if "INT" in upper:
                row[name] = 0
            elif "REAL" in upper or "FLOA" in upper or "DOUB" in upper:
                row[name] = 0.0
            elif name.endswith("_at") or "TIMESTAMP" in upper or "DATETIME" in upper:
                row[name] = "2026-01-01 00:00:00"
            elif "JSON" in upper:
                row[name] = "{}"
            else:
                row[name] = ""
        cols = ", ".join(f'"{c}"' for c in row)
        marks = ", ".join("?" for _ in row)
        con.execute(f'INSERT INTO "{table}" ({cols}) VALUES ({marks})', list(row.values()))
        con.commit()
    finally:
        con.close()


def _seed_pre_correctness(db_path: Path, tenant_id: str, agent_id: str) -> None:
    """Tenant + agent (with business facts) + contact + ticket + legacy callback."""
    _insert_row(
        db_path,
        "tenants",
        {
            "id": tenant_id,
            "name": "Bestandskunde GmbH",
            "slug": "bestandskunde",
            "country_code": "DE",
            "status": "active",
            "default_locale": "de",
        },
    )
    _insert_row(
        db_path,
        "agents",
        {
            "id": agent_id,
            "tenant_id": tenant_id,
            "name": "Bestands-Assistent",
            "business_facts": (
                '{"services": [{"name": "Dauerwelle", "price": "79", "currency": "EUR"}], '
                '"opening_hours": {"mon": "10:00-16:00"}, "exceptions": []}'
            ),
        },
    )
    _insert_row(
        db_path,
        "contacts",
        {"id": "11111111-1111-1111-1111-111111111111", "tenant_id": tenant_id,
         "first_name": "Alt", "last_name": "Kunde", "phone": "+491700000001"},
    )
    _insert_row(
        db_path,
        "support_tickets",
        {
            "id": "22222222-2222-2222-2222-222222222222",
            "tenant_id": tenant_id,
            "reference": "T-OLDCUST001",
            "subject": "Altbestand-Vorgang",
            "status": "open",
            "priority": "normal",
        },
    )
    # legacy callback: at the pre-correctness revision there is NO reference column
    _insert_row(
        db_path,
        "callbacks",
        {
            "id": "33333333-3333-3333-3333-333333333333",
            "tenant_id": tenant_id,
            "phone": "+491700000002",
            "status": "pending",
            "attempts": 0,
        },
    )


async def _workflow_after_upgrade(db_path: Path, tenant_id: str) -> None:
    """Ticket + callback persistence must work on the upgraded copy."""
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path.as_posix()}")
    try:
        maker = async_sessionmaker(bind=engine, expire_on_commit=False)
        async with maker() as session:
            svc = ToolServices(db=session, tenant_id=uuid.UUID(tenant_id))  # type: ignore[arg-type]
            ticket = await svc.create_ticket(subject="Nach dem Upgrade")
            assert ticket["reference"].startswith("T-")
            callback = await svc.queue_callback(phone="+491700000099")
            assert callback["reference"].startswith("R-")
            assert callback["status"] == "pending"
        # readable from a fresh session (restart visibility)
        async with maker() as session:
            count = int(
                (
                    await session.execute(
                        select(func.count())
                        .select_from(SupportTicket)
                        .where(SupportTicket.subject == "Nach dem Upgrade")
                    )
                ).scalar_one()
            )
            assert count == 1
    finally:
        await engine.dispose()


# --------------------------------------------------------------------------------------
# fresh creation + existing-file index repair (the SQLite startup path)
# --------------------------------------------------------------------------------------


class TestFreshAndExistingSqliteStartup:
    @pytest.mark.asyncio
    async def test_fresh_database_creation_yields_full_schema_and_indexes(
        self, tmp_path: Path
    ) -> None:
        db_path = tmp_path / "fresh.db"
        engine = create_async_engine(f"sqlite+aiosqlite:///{db_path.as_posix()}")
        try:
            async with engine.begin() as conn:
                await _startup_path(conn)
        finally:
            await engine.dispose()
        assert "uq_callbacks_tenant_reference" in _indexes(db_path, "callbacks")
        assert "ix_callbacks_reference" in _indexes(db_path, "callbacks")
        # the ticket constraint is a table UNIQUE (stored as sqlite_autoindex)
        assert _has_unique_index_on(db_path, "support_tickets", {"tenant_id", "reference"})

    @pytest.mark.asyncio
    async def test_existing_database_gets_missing_unique_index_on_startup(
        self, tmp_path: Path
    ) -> None:
        """REPRODUCTION: an existing file that lost the phase-3.1 unique index.

        ``create_all`` never alters an existing table, so before the round-2
        reconciler the startup path left the file without duplicate protection.
        """
        db_path = tmp_path / "existing.db"
        engine = create_async_engine(f"sqlite+aiosqlite:///{db_path.as_posix()}")
        try:
            async with engine.begin() as conn:
                await _startup_path(conn)
            # simulate a pre-correctness file: index absent
            async with engine.begin() as conn:
                from sqlalchemy import text

                await conn.execute(text('DROP INDEX IF EXISTS "uq_callbacks_tenant_reference"'))
                await conn.execute(text('DROP INDEX IF EXISTS "ix_callbacks_reference"'))
            assert "uq_callbacks_tenant_reference" not in _indexes(db_path, "callbacks")

            async with engine.begin() as conn:
                await _startup_path(conn)
        finally:
            await engine.dispose()

        assert "uq_callbacks_tenant_reference" in _indexes(db_path, "callbacks")
        assert "ix_callbacks_reference" in _indexes(db_path, "callbacks")

    @pytest.mark.asyncio
    async def test_repeated_startup_is_idempotent(self, tmp_path: Path) -> None:
        db_path = tmp_path / "repeat.db"
        engine = create_async_engine(f"sqlite+aiosqlite:///{db_path.as_posix()}")
        try:
            async with engine.begin() as conn:
                report1 = await _startup_path(conn)
            async with engine.begin() as conn:
                report2 = await _startup_path(conn)
        finally:
            await engine.dispose()
        # second startup adds nothing
        assert report2["columns_added"] == []
        assert report2["indexes_added"] == []
        assert report1["columns_added"] == []  # fresh file: create_all did it all


# --------------------------------------------------------------------------------------
# existing pre-correctness database: alembic path
# --------------------------------------------------------------------------------------


class TestExistingDatabaseAlembicUpgrade:
    @pytest.mark.asyncio
    async def test_upgrade_head_preserves_data_and_adds_indexes(self, tmp_path: Path) -> None:
        db_path = tmp_path / "pre_correctness_alembic.db"
        up_old = _alembic("upgrade", "p31a0bfacts01", db_path=db_path)
        assert up_old.returncode == 0, up_old.stderr
        assert "reference" not in _columns(db_path, "callbacks")

        tenant_id = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
        agent_id = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"
        _seed_pre_correctness(db_path, tenant_id, agent_id)

        up_head = _alembic("upgrade", "head", db_path=db_path)
        assert up_head.returncode == 0, up_head.stderr

        # column + unique indexes exist; legacy rows preserved with NULL reference
        assert "reference" in _columns(db_path, "callbacks")
        assert "uq_callbacks_tenant_reference" in _indexes(db_path, "callbacks")
        con = sqlite3.connect(db_path)
        try:
            legacy_ref = con.execute(
                "SELECT reference FROM callbacks WHERE id = '33333333-3333-3333-3333-333333333333'"
            ).fetchone()
            assert legacy_ref is not None and legacy_ref[0] is None
            facts = con.execute(
                "SELECT business_facts FROM agents WHERE id = ?", (agent_id,)
            ).fetchone()
            assert facts and "Dauerwelle" in facts[0]
            ticket = con.execute(
                "SELECT subject, reference FROM support_tickets WHERE tenant_id = ?",
                (tenant_id,),
            ).fetchall()
            assert ticket == [("Altbestand-Vorgang", "T-OLDCUST001")]
            version = con.execute("SELECT version_num FROM alembic_version").fetchone()
            # The exact head moves with every new migration — read it from the
            # script directory instead of pinning a revision string.
            from alembic.config import Config as AlembicConfig
            from alembic.script import ScriptDirectory

            expected_head = ScriptDirectory.from_config(
                AlembicConfig(str(REPO_ROOT / "alembic.ini"))
            ).get_current_head()
            assert version and version[0] == expected_head
        finally:
            con.close()

        # repeated upgrade is a no-op
        again = _alembic("upgrade", "head", db_path=db_path)
        assert again.returncode == 0, again.stderr

        await _workflow_after_upgrade(db_path, tenant_id)


# --------------------------------------------------------------------------------------
# existing pre-correctness database: SQLite startup reconciliation path (owner)
# --------------------------------------------------------------------------------------


class TestExistingDatabaseSqliteReconciliation:
    @pytest.mark.asyncio
    async def test_startup_reconciliation_preserves_data_and_adds_indexes(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        db_path = tmp_path / "pre_correctness_startup.db"
        up_old = _alembic("upgrade", "p31a0bfacts01", db_path=db_path)
        assert up_old.returncode == 0, up_old.stderr
        tenant_id = "cccccccc-cccc-cccc-cccc-cccccccccccc"
        agent_id = "dddddddd-dddd-dddd-dddd-dddddddddddd"
        _seed_pre_correctness(db_path, tenant_id, agent_id)
        # The owner's installation may sit on ANY alembic revision; the SQLite
        # path must neither read nor rewrite it.
        con = sqlite3.connect(db_path)
        owner_version = con.execute("SELECT version_num FROM alembic_version").fetchone()[0]
        con.close()
        assert owner_version == "p31a0bfacts01"

        engine = create_async_engine(f"sqlite+aiosqlite:///{db_path.as_posix()}")
        try:
            async with engine.begin() as conn:
                report = await _startup_path(conn)
        finally:
            await engine.dispose()

        # required column through the supported upgrade path, indexes actually there
        assert "reference" in _columns(db_path, "callbacks")
        assert "callbacks.reference" in report["columns_added"]
        assert "uq_callbacks_tenant_reference" in _indexes(db_path, "callbacks")
        assert "ix_callbacks_reference" in _indexes(db_path, "callbacks")

        # records, agent settings and business facts preserved; legacy row intact
        con = sqlite3.connect(db_path)
        try:
            facts = con.execute(
                "SELECT business_facts FROM agents WHERE id = ?", (agent_id,)
            ).fetchone()
            assert facts and "Dauerwelle" in facts[0]
            legacy = con.execute(
                "SELECT reference FROM callbacks WHERE id = '33333333-3333-3333-3333-333333333333'"
            ).fetchone()
            assert legacy is not None and legacy[0] is None
            tickets = con.execute(
                "SELECT COUNT(*) FROM support_tickets WHERE tenant_id = ?", (tenant_id,)
            ).fetchone()
            assert tickets and tickets[0] == 1
            # alembic_version untouched — no stamping, no blind upgrade
            version = con.execute("SELECT version_num FROM alembic_version").fetchone()[0]
            assert version == owner_version
        finally:
            con.close()

        # repeated startup: idempotent, no duplicate changes
        engine = create_async_engine(f"sqlite+aiosqlite:///{db_path.as_posix()}")
        try:
            async with engine.begin() as conn:
                report2 = await _startup_path(conn)
        finally:
            await engine.dispose()
        assert report2["columns_added"] == []
        assert report2["indexes_added"] == []

        await _workflow_after_upgrade(db_path, tenant_id)

    @pytest.mark.asyncio
    async def test_duplicate_references_reported_without_deleting_rows(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        """Pre-existing conflicts are reported; rows are never deleted."""
        db_path = tmp_path / "conflicted.db"
        engine = create_async_engine(f"sqlite+aiosqlite:///{db_path.as_posix()}")
        try:
            async with engine.begin() as conn:
                await _startup_path(conn)
        finally:
            await engine.dispose()

        con = sqlite3.connect(db_path)
        try:
            con.execute('DROP INDEX IF EXISTS "uq_callbacks_tenant_reference"')
            con.close()
            tenant = "eeeeeeee-eeee-eeee-eeee-eeeeeeeeeeee"
            _insert_row(
                db_path, "tenants",
                {"id": tenant, "name": "X", "slug": "x", "country_code": "DE",
                 "status": "active", "default_locale": "de"},
            )
            con = sqlite3.connect(db_path)
            for i in (1, 2):
                con.execute(
                    "INSERT INTO callbacks (id, tenant_id, reference, phone, status, attempts) "
                    "VALUES (?, ?, 'R-DUPLICATE', ?, 'pending', 0)",
                    (f"44444444-4444-4444-4444-44444444444{i}", tenant, f"+49170000010{i}"),
                )
            con.commit()
        finally:
            con.close()

        engine = create_async_engine(f"sqlite+aiosqlite:///{db_path.as_posix()}")
        try:
            with caplog.at_level("ERROR"):
                async with engine.begin() as conn:
                    report = await _startup_path(conn)
        finally:
            await engine.dispose()

        # index NOT created (would fail), conflict REPORTED, rows NOT deleted
        assert "uq_callbacks_tenant_reference" not in report["indexes_added"]
        assert "uq_callbacks_tenant_reference" not in _indexes(db_path, "callbacks")
        assert any("duplicate" in rec.message.lower() for rec in caplog.records), [
            rec.message for rec in caplog.records
        ]
        con = sqlite3.connect(db_path)
        try:
            count = con.execute(
                "SELECT COUNT(*) FROM callbacks WHERE reference = 'R-DUPLICATE'"
            ).fetchone()[0]
            assert count == 2
        finally:
            con.close()


# --------------------------------------------------------------------------------------
# requirement D — records survive a real application restart (engine teardown + reopen)
# --------------------------------------------------------------------------------------


class TestRecordsSurviveRestart:
    @pytest.mark.asyncio
    async def test_written_records_visible_after_full_engine_restart(
        self, tmp_path: Path
    ) -> None:
        db_path = tmp_path / "restart.db"
        tenant_id = "99999999-9999-9999-9999-999999999999"

        # --- first application lifetime: schema + one saved ticket ---
        engine = create_async_engine(f"sqlite+aiosqlite:///{db_path.as_posix()}")
        try:
            async with engine.begin() as conn:
                await _startup_path(conn)
            maker = async_sessionmaker(bind=engine, expire_on_commit=False)
            async with maker() as session:
                _insert_row(
                    db_path, "tenants",
                    {"id": tenant_id, "name": "Restart", "slug": "restart",
                     "country_code": "DE", "status": "active", "default_locale": "de"},
                )
                svc = ToolServices(db=session, tenant_id=uuid.UUID(tenant_id))  # type: ignore[arg-type]
                created = await svc.create_ticket(subject="Vor dem Neustart")
        finally:
            await engine.dispose()  # application stops

        # --- second application lifetime: reopen the same file ---
        engine2 = create_async_engine(f"sqlite+aiosqlite:///{db_path.as_posix()}")
        try:
            maker2 = async_sessionmaker(bind=engine2, expire_on_commit=False)
            async with maker2() as session:
                svc2 = ToolServices(db=session, tenant_id=uuid.UUID(tenant_id))  # type: ignore[arg-type]
                row = (
                    await session.execute(
                        select(SupportTicket).where(
                            SupportTicket.reference == created["reference"]
                        )
                    )
                ).scalar_one_or_none()
                assert row is not None
                assert row.subject == "Vor dem Neustart"
                # workflow still works after the restart
                again = await svc2.create_ticket(subject="Nach dem Neustart")
                assert again["reference"].startswith("T-")
        finally:
            await engine2.dispose()
