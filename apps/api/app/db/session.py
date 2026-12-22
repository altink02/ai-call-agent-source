"""Async engine / session management.

Works against SQLite (dev-lite) and PostgreSQL (local/gpu/cluster) with the same code path.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from sqlalchemy import Column, Table, UniqueConstraint, event, text
from sqlalchemy.dialects import sqlite as sqlite_dialect
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import StaticPool

from app.core.config import settings
from app.db.base import Base

logger = logging.getLogger(__name__)

#: Unique-index conflicts found by the last SQLite startup reconciliation (duplicate rows).
_last_reconcile_conflicts: list[dict[str, object]] = []

#: Repository root, derived from this file (apps/api/app/db/session.py -> parents[4]).
#: Used to locate alembic.ini so the schema check works regardless of the working directory.
REPO_ROOT = Path(__file__).resolve().parents[4]

_engine: AsyncEngine | None = None
_sessionmaker: async_sessionmaker[AsyncSession] | None = None


def _build_engine() -> AsyncEngine:
    url = settings.database_url

    kwargs: dict[str, object] = {
        "echo": settings.db_echo,
        "future": True,
        "pool_pre_ping": True,
    }

    if settings.is_sqlite:
        # Ensure the containing directory exists (./data/dev.db).
        if ":///" in url:
            raw_path = url.split(":///", 1)[1]
            if raw_path and raw_path != ":memory:":
                Path(raw_path).parent.mkdir(parents=True, exist_ok=True)
        if ":memory:" in url:
            # An in-memory SQLite DB must share one connection or each session sees an empty DB.
            kwargs["poolclass"] = StaticPool
            kwargs["connect_args"] = {"check_same_thread": False}
        else:
            kwargs["connect_args"] = {"timeout": 30}
    else:
        kwargs["pool_size"] = settings.db_pool_size
        kwargs["max_overflow"] = settings.db_pool_size * 2
        kwargs["pool_recycle"] = 1800

    engine = create_async_engine(url, **kwargs)

    if settings.is_sqlite:

        @event.listens_for(engine.sync_engine, "connect")
        def _sqlite_pragmas(dbapi_conn, _record) -> None:
            cursor = dbapi_conn.cursor()
            # WAL lets the API read while the worker writes — the same concurrency shape as
            # Postgres, which keeps dev-lite behaviourally honest.
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA synchronous=NORMAL")
            cursor.execute("PRAGMA busy_timeout=5000")
            cursor.close()

    return engine


def get_engine() -> AsyncEngine:
    global _engine
    if _engine is None:
        _engine = _build_engine()
        logger.info(
            "database engine created",
            extra={"dialect": "sqlite" if settings.is_sqlite else "postgresql"},
        )
    return _engine


def get_sessionmaker() -> async_sessionmaker[AsyncSession]:
    global _sessionmaker
    if _sessionmaker is None:
        _sessionmaker = async_sessionmaker(
            bind=get_engine(),
            class_=AsyncSession,
            expire_on_commit=False,
            autoflush=False,
        )
    return _sessionmaker


@asynccontextmanager
async def session_scope() -> AsyncIterator[AsyncSession]:
    """Transactional scope for background work (jobs, webhook delivery, retention)."""
    async with get_sessionmaker()() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise


async def get_db() -> AsyncIterator[AsyncSession]:
    """FastAPI dependency. Commits on success, rolls back on exception."""
    async with session_scope() as session:
        yield session


def alembic_head_revision() -> str | None:
    """The head revision declared by the migration scripts, or ``None`` if it cannot be read.

    Used by :func:`verify_schema` so the application can tell an operator *exactly* which
    revision the database should be at, instead of the useless "something is wrong".
    """
    try:
        from alembic.config import Config
        from alembic.script import ScriptDirectory

        cfg = Config(str(REPO_ROOT / "alembic.ini"))
        return ScriptDirectory.from_config(cfg).get_current_head()
    except Exception:
        return None


async def _current_revision() -> str | None:
    """The revision the connected database is stamped with, if it has been migrated at all."""
    try:
        engine = get_engine()
        async with engine.connect() as conn:
            result = await conn.execute(text("SELECT version_num FROM alembic_version"))
            return result.scalar_one_or_none()
    except Exception:
        return None


def _add_column_ddl(table: Table, column: Column) -> str | None:
    """Build an ``ALTER TABLE ... ADD COLUMN`` statement for SQLite, or return ``None``.

    SQLite's ``ADD COLUMN`` is more restrictive than a full ``CREATE TABLE``:

    * a ``NOT NULL`` column must carry a **constant** default,
    * a column with a non-constant default (a SQL expression, ``CURRENT_TIMESTAMP``) cannot be added.

    When neither applies the statement is not attempted: returning ``None`` lets the caller report
    the column as unreconciled instead of emitting DDL that SQLite will reject.
    """
    type_sql = column.type.compile(dialect=sqlite_dialect.dialect())
    parts = [f'ALTER TABLE "{table.name}" ADD COLUMN "{column.name}" {type_sql}']

    default_sql: str | None = None
    if column.server_default is not None:
        raw = getattr(column.server_default, "arg", None)
        if isinstance(raw, str):
            # SQLAlchemy treats a plain-string server_default as a quoted SQL literal (JSON
            # columns rely on this: server_default="{}" -> DEFAULT '{}'). Emitting it bare
            # produced `DEFAULT {}`, which SQLite rejects with `unrecognized token: "{"` on
            # startup as soon as a model adds a NOT NULL JSON column to an existing table.
            default_sql = "'" + raw.replace("'", "''") + "'"
    elif column.default is not None and getattr(column.default, "is_scalar", False):
        # `is_scalar` is what guarantees `.arg` exists; a callable or SQL default has no `.arg`.
        value = getattr(column.default, "arg", None)
        if isinstance(value, bool):
            default_sql = "1" if value else "0"
        elif isinstance(value, (int, float)):
            default_sql = str(value)
        elif isinstance(value, str):
            default_sql = "'" + value.replace("'", "''") + "'"

    if default_sql is not None:
        parts.append(f"DEFAULT {default_sql}")
    elif not column.nullable:
        return None

    return " ".join(parts)


async def _reconcile_sqlite_columns(conn: object, *, dry_run: bool = False) -> list[str]:
    """Add columns that exist in the models but not in the SQLite database.

    Why this exists: ``create_all`` creates *missing tables* and does nothing at all to *existing*
    tables. A column added to a model therefore never reaches a database that was created before
    the change. The old code only compared table counts, so that drift was invisible — the schema
    check passed, and the failure surfaced much later and much further away. In the reference
    environment it surfaced as ``no such column: voices.license_notes`` inside the seeder, whose
    exception is caught and logged as a warning, leaving the entire model and voice catalogue
    empty while every health check reported success.

    SQLite cannot drop or retype a column, so this only ever *adds*. Anything it cannot express
    (a ``NOT NULL`` column with no constant default) is returned as unreconciled rather than
    guessed at.

    Returns the list of columns added, as ``"table.column"`` strings.
    """
    import app.models  # noqa: F401  (side effect: registers every mapper)

    added: list[str] = []

    for table in Base.metadata.sorted_tables:
        exists = await conn.execute(  # type: ignore[attr-defined]
            text("SELECT name FROM sqlite_master WHERE type='table' AND name = :name"),
            {"name": table.name},
        )
        if exists.scalar_one_or_none() is None:
            continue  # create_all has just created it in full

        rows = await conn.execute(text(f'PRAGMA table_info("{table.name}")'))  # type: ignore[attr-defined]
        present = {row[1] for row in rows}
        missing = [c for c in table.columns if c.name not in present]

        for column in missing:
            ddl = _add_column_ddl(table, column)
            if ddl is None:
                logger.error(
                    "cannot reconcile column automatically",
                    extra={
                        "table": table.name,
                        "column": column.name,
                        "reason": "NOT NULL without a constant default",
                        "action": "add an alembic migration or recreate the database",
                    },
                )
                continue
            if dry_run:
                added.append(f"{table.name}.{column.name}")
                continue
            await conn.execute(text(ddl))  # type: ignore[attr-defined]
            added.append(f"{table.name}.{column.name}")

    return added



async def _reconcile_sqlite_indexes(
    conn: object, *, dry_run: bool = False
) -> tuple[list[str], list[dict[str, object]]]:
    """Create indexes declared in the models that are missing from an existing SQLite DB.

    ``create_all`` creates missing tables but never adds an index to an existing table.
    The Phase-3.1 correctness round added ``callbacks.reference`` with a unique index
    ``uq_callbacks_tenant_reference``; an existing dev database therefore got the column
    (via :func:`_reconcile_sqlite_columns`) but not the uniqueness guarantee. This adds
    every missing model index, idempotently.

    For a UNIQUE index, pre-existing duplicate rows are **reported, never deleted**: the
    index is skipped, a conflict entry is returned/logged (and :func:`verify_schema`
    reports the database as degraded) so the owner can resolve the rows deliberately.
    """
    import app.models  # noqa: F401  (side effect: registers every mapper)

    created: list[str] = []
    conflicts: list[dict[str, object]] = []
    for table in Base.metadata.sorted_tables:
        exists = await conn.execute(  # type: ignore[attr-defined]
            text("SELECT name FROM sqlite_master WHERE type='table' AND name = :name"),
            {"name": table.name},
        )
        if exists.scalar_one_or_none() is None:
            continue
        idx_rows = (
            await conn.execute(  # type: ignore[attr-defined]
                text("SELECT name FROM sqlite_master WHERE type='index' AND tbl_name = :t"),
                {"t": table.name},
            )
        ).fetchall()
        existing_names = {row[0] for row in idx_rows}
        # Inline UNIQUE constraints get sqlite_autoindex_* names; remember their column
        # sets so an equivalent named UniqueConstraint is not duplicated.
        unique_sets: set[tuple[str, ...]] = set()
        for pragma_row in (
            await conn.execute(text(f'PRAGMA index_list("{table.name}")'))  # type: ignore[attr-defined]
        ).fetchall():
            if int(pragma_row[2]) == 1:
                cols_rows = (
                    await conn.execute(text(f'PRAGMA index_info("{pragma_row[1]}")'))  # type: ignore[attr-defined]
                ).fetchall()
                unique_sets.add(tuple(str(c[2]) for c in cols_rows))

        specs: list[tuple[str, list[str], bool]] = []
        for idx in table.indexes:
            specs.append((str(idx.name), [c.name for c in idx.columns], bool(idx.unique)))
        for constraint in table.constraints:
            if isinstance(constraint, UniqueConstraint):
                cols = [c.name for c in constraint.columns]
                name = str(constraint.name or f"uq_{table.name}_{'_'.join(cols)}")
                specs.append((name, cols, True))

        for name, cols, unique in specs:
            if name in existing_names:
                continue
            if unique and tuple(cols) in unique_sets:
                continue
            if dry_run:
                created.append(f"{table.name}.{name}")
                continue
            cols_sql = ", ".join(f'"{c}"' for c in cols)
            if unique:
                not_null = " AND ".join(f'"{c}" IS NOT NULL' for c in cols)
                dup_sql = (
                    f'SELECT {cols_sql}, COUNT(*) AS n FROM "{table.name}" '
                    f"WHERE {not_null} GROUP BY {cols_sql} HAVING COUNT(*) > 1 LIMIT 5"
                )
                dups = (await conn.execute(text(dup_sql))).fetchall()  # type: ignore[attr-defined]
                if dups:
                    samples = [{"key": [str(v) for v in r[:-1]], "count": int(r[-1])} for r in dups]
                    conflict: dict[str, object] = {
                        "table": table.name,
                        "index": name,
                        "columns": cols,
                        "duplicates": samples,
                    }
                    conflicts.append(conflict)
                    logger.error(
                        "sqlite unique index not created: pre-existing duplicate rows preserved",
                        extra=conflict,
                    )
                    continue
            unique_sql = "UNIQUE " if unique else ""
            await conn.execute(  # type: ignore[attr-defined]
                text(f'CREATE {unique_sql}INDEX IF NOT EXISTS "{name}" ON "{table.name}" ({cols_sql})')
            )
            created.append(f"{table.name}.{name}")
    return created, conflicts

async def init_models() -> None:
    """Ensure the schema exists, using the strategy appropriate to the backend.

    * **SQLite (dev-lite)** — ``create_all``. This is what makes the zero-setup promise real:
      clone, install, run, and there is a working system with no migration step. Documented as a
      development-only shortcut in ``docs/KNOWN_ISSUES.md``.
    * **PostgreSQL (production)** — ``create_all`` is **refused**. Alembic owns the schema.

    Refusing matters. If the application created the tables itself, the operator's first
    ``alembic upgrade head`` would abort with "relation already exists", and the database would
    have no revision history — leaving the schema in a state that is neither migrated nor
    un-migrated, fixable only by hand. Failing loudly at startup with instructions is strictly
    better than a half-built production database.
    """
    if not settings.is_sqlite:
        head = alembic_head_revision()
        current = await _current_revision()
        if current is None:
            raise RuntimeError(
                "Refusing to create the schema on PostgreSQL with metadata.create_all.\n"
                "This database has no alembic_version row, so it has never been migrated.\n"
                f"Run:  alembic upgrade head    (expected head revision: {head})"
            )
        if head is not None and current != head:
            raise RuntimeError(
                f"Database is at revision {current!r} but the code expects {head!r}.\n"
                "Run:  alembic upgrade head"
            )
        logger.info("schema verified", extra={"revision": current, "managed_by": "alembic"})
        return

    engine = get_engine()
    async with engine.begin() as conn:
        # Importing the model package is what populates `Base.metadata`. Without it `create_all`
        # happily creates an *empty* schema and reports success, which then fails much later with
        # "no such table" in a completely different process. Importing here makes `init_models`
        # correct no matter what the caller happened to import first.
        import app.models  # noqa: F401  (side effect: registers every mapper)

        expected = len(Base.metadata.tables)
        await conn.run_sync(Base.metadata.create_all)

        # Verify rather than assume. A partial schema that looks successful is worse than an error.
        if settings.is_sqlite:
            result = await conn.execute(
                text(
                    "SELECT count(*) FROM sqlite_master "
                    "WHERE type='table' AND name NOT LIKE 'sqlite_%' AND name != 'alembic_version'"
                )
            )
            actual = int(result.scalar_one())
            if actual < expected:
                raise RuntimeError(
                    f"schema is incomplete: {actual} tables present, {expected} expected. "
                    "This usually means a model module was never imported."
                )

            # Counting tables is not enough: `create_all` never alters an existing table, so a
            # column added to a model is silently absent from a database created before the
            # change. Reconcile it here, and say so at WARNING level so the drift is visible in
            # the log rather than discovered later as a mysterious empty table.
            reconciled = await _reconcile_sqlite_columns(conn)
            indexes_created, index_conflicts = await _reconcile_sqlite_indexes(conn)
            _last_reconcile_conflicts[:] = index_conflicts
            if indexes_created:
                logger.warning(
                    "schema drift repaired: missing indexes were created",
                    extra={"backend": "sqlite (dev-lite)", "indexes_created": indexes_created},
                )
            if index_conflicts:
                logger.error(
                    "schema reconciliation found duplicate rows; unique index(es) not created",
                    extra={
                        "backend": "sqlite (dev-lite)",
                        "conflicts": index_conflicts,
                        "note": "rows were preserved; resolve the duplicates manually, then restart",
                    },
                )
            if reconciled:
                logger.warning(
                    "schema drift repaired: columns missing from the database were added",
                    extra={
                        "backend": "sqlite (dev-lite)",
                        "columns_added": reconciled,
                        "note": (
                            "metadata.create_all only creates missing tables. This database "
                            "predates the column(s), so they were added with ALTER TABLE. "
                            "Production uses alembic; this path exists only for dev-lite."
                        ),
                    },
                )
            logger.info(
                "schema created via metadata.create_all",
                extra={"backend": "sqlite (dev-lite)", "tables": actual},
            )
        else:  # pragma: no cover - PostgreSQL takes the Alembic path above
            logger.info("schema created via metadata.create_all", extra={"tables": expected})


async def verify_schema() -> tuple[bool, str]:
    """Report whether the database schema is usable, without ever changing it.

    Powers the honest ``degraded`` state on ``/system/health``: an unmigrated production database
    should surface as a specific, actionable reason rather than a generic failure.
    """
    if settings.is_sqlite:
        if _last_reconcile_conflicts:
            names = ", ".join(
                f"{c['table']}.{c['index']}" for c in _last_reconcile_conflicts
            )
            return False, (
                "sqlite schema has duplicate rows; unique index(es) missing: "
                f"{names} (rows preserved — resolve duplicates and restart)"
            )
        return True, "sqlite schema created by create_all (dev-lite)"

    head = alembic_head_revision()
    current = await _current_revision()
    if current is None:
        return False, f"database is not migrated; run `alembic upgrade head` (head={head})"
    if head is not None and current != head:
        return (
            False,
            f"database at revision {current}, code expects {head}; run `alembic upgrade head`",
        )
    return True, f"postgresql at revision {current}"


async def check_database() -> tuple[bool, str]:
    """Health probe for /health and the superadmin system page."""
    try:
        engine = get_engine()
        async with engine.connect() as conn:
            if settings.is_sqlite:
                await conn.execute(text("SELECT 1"))
                return True, "sqlite ok"
            version = (await conn.execute(text("SELECT version()"))).scalar_one()
            has_vector = (
                await conn.execute(text("SELECT 1 FROM pg_extension WHERE extname = 'vector'"))
            ).scalar_one_or_none()
            suffix = "pgvector ok" if has_vector else "pgvector MISSING (RAG will degrade)"
            return True, f"{str(version).split(',')[0]}; {suffix}"
    except Exception as exc:
        return False, f"{type(exc).__name__}: {exc}"


async def dispose_engine() -> None:
    global _engine, _sessionmaker
    if _engine is not None:
        await _engine.dispose()
    _engine = None
    _sessionmaker = None
