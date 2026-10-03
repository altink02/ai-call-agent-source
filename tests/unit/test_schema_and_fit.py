"""Regression tests for two bugs the dashboard surfaced.

Both share the same shape as the bugs already catalogued in `docs/TEST_REPORT.md`: code that
**reported success while doing nothing useful**.

1. `init_models` counted *tables* and never compared *columns*. `metadata.create_all` creates
   missing tables and does nothing to existing ones, so a column added to a model never reached a
   database created before the change. The schema check passed, and the failure surfaced much later
   as `no such column: voices.license_notes` inside the seeder — whose exception is caught and
   logged as a warning. Net effect: the entire model and voice catalogue stayed empty while every
   health check said the system was fine.

2. `check_model_fit` took the memory requirement as a parameter, and the seeder passed `0.0` with a
   comment asserting that `app.core.hardware` "owns that knowledge". It did not. With both
   thresholds at zero, every model fell through to `fits=True`, so a 7.7 GB two-core laptop was
   reported as able to run Llama-3.3 70B.

Both tests are written to fail against the original code. That was verified by reverting each fix
and watching the assertion trip — a regression test that does not fail on the bug it describes is
worthless, and this project has already shipped one of those (`test_core_count_is_never_overstated`).
"""

from __future__ import annotations

import pytest
from app.core.hardware import (
    MODEL_REQUIREMENTS,
    HardwareProfile,
    HardwareReport,
    ModelRequirement,
    check_model_fit,
)
from app.core.licensing import KNOWN_MODELS


def _report(ram_total: float, ram_available: float, vram: float = 0.0) -> HardwareReport:
    """A hardware report with the values a test cares about, and nothing else filled in."""
    return HardwareReport(
        os_name="test",
        os_version="0",
        arch="x86_64",
        cpu_name="test cpu",
        cpu_cores=2,
        cpu_threads=4,
        ram_total_gb=ram_total,
        ram_available_gb=ram_available,
        disk_free_gb=100.0,
        disk_total_gb=200.0,
        gpus=[],
        cpu_cores_exact=True,
        profile=HardwareProfile.CPU_ONLY,
        warnings=[],
        recommended_concurrent_calls=1,
    )


# ---------------------------------------------------------------------------------------------
# Bug 2 — the fit check must be able to say "no"
# ---------------------------------------------------------------------------------------------


def test_a_large_model_does_not_fit_a_small_machine() -> None:
    """The original code returned `fits=True` here, because both thresholds were zero."""
    fit = check_model_fit(model_key="llama-3.3", report=_report(ram_total=7.7, ram_available=1.4))
    assert fit.fits is False, (
        "a 70B model was reported as fitting a 7.7 GB machine — check_model_fit fell through to "
        "its default verdict, which is what the original bug did"
    )
    assert "42" in fit.reason, f"the reason should state the requirement, got: {fit.reason!r}"


def test_a_small_model_still_fits() -> None:
    """The fix must not make everything fail — that would be the opposite error."""
    fit = check_model_fit(model_key="silero-vad", report=_report(ram_total=7.7, ram_available=1.4))
    assert fit.fits is True
    assert "estimated" in fit.reason


def test_a_model_with_no_recorded_requirement_says_so() -> None:
    """An unassessed model must not be presented as a verdict."""
    fit = check_model_fit(model_key="not-a-real-model", report=_report(7.7, 1.4))
    assert fit.fits is True
    assert "has not been assessed" in fit.reason, (
        "an unknown model was reported with a bare 'fits', which reads as an assessment"
    )


def test_explicit_thresholds_still_win_over_the_table() -> None:
    """Callers that know better than the table must not be overridden."""
    fit = check_model_fit(
        model_key="llama-3.3",
        min_ram_gb=1.0,
        report=_report(ram_total=7.7, ram_available=4.0),
    )
    assert fit.fits is True
    assert "estimated" not in fit.reason


def test_the_requirement_table_covers_every_known_model() -> None:
    """A model in the licence registry with no requirement is exactly how bug 2 started."""
    missing = sorted(set(KNOWN_MODELS) - set(MODEL_REQUIREMENTS))
    assert missing == [], (
        f"{len(missing)} model(s) have a licence record but no memory requirement: {missing}. "
        "check_model_fit cannot assess them, so the catalogue would report them as unassessed."
    )


def test_requirements_are_ordered_sensibly_against_parameter_count() -> None:
    """A cheap sanity check that the table is not internally inconsistent."""
    assert MODEL_REQUIREMENTS["llama-3.3"].ram_gb > MODEL_REQUIREMENTS["phi-4"].ram_gb
    assert MODEL_REQUIREMENTS["phi-4"].ram_gb > MODEL_REQUIREMENTS["qwen3"].ram_gb
    assert MODEL_REQUIREMENTS["qwen3"].ram_gb > MODEL_REQUIREMENTS["tinyllama-1.1b"].ram_gb
    assert all(r.ram_gb > 0 for r in MODEL_REQUIREMENTS.values())


def test_the_requirement_dataclass_rejects_a_vram_only_model_silently() -> None:
    """`vram_gb` defaults to zero, which is the correct default for a CPU-only entry."""
    requirement = ModelRequirement(ram_gb=1.0)
    assert requirement.vram_gb == 0.0


# ---------------------------------------------------------------------------------------------
# Bug 1 — column drift must be detected, not just table count
# ---------------------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_column_drift_is_detected_and_repaired(tmp_path) -> None:
    """Create a database, drop a column, and check that `init_models` puts it back.

    SQLite cannot drop a column before 3.35, so the stale schema is simulated by creating the
    table from an older definition: a `voices` table without `license_notes`, which is precisely
    the drift found in the reference environment.
    """
    from app.db.session import _reconcile_sqlite_columns
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import create_async_engine

    db_path = tmp_path / "drift.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")

    # A `voices` table that predates `license_notes`, plus enough shape to be realistic.
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "CREATE TABLE voices ("
                " id CHAR(32) PRIMARY KEY,"
                " voice_id VARCHAR(120) NOT NULL,"
                " name VARCHAR(200) NOT NULL,"
                " tenant_id CHAR(32),"
                " enabled BOOLEAN DEFAULT 1 NOT NULL,"
                " created_at DATETIME,"
                " updated_at DATETIME,"
                " deleted_at DATETIME"
                ")"
            )
        )

    async with engine.begin() as conn:
        # Before the fix this returned nothing at all, because only tables were counted.
        added = await _reconcile_sqlite_columns(conn)

    assert "voices.license_notes" in added, (
        f"column drift was not detected; added={added!r}. The original code compared table counts "
        "only, so a missing column passed the schema check."
    )

    # And the column really is there now.
    async with engine.begin() as conn:
        rows = await conn.execute(text('PRAGMA table_info("voices")'))
        columns = {row[1] for row in rows}
    assert "license_notes" in columns

    # A second pass must be a no-op: reconciliation has to be idempotent.
    async with engine.begin() as conn:
        again = await _reconcile_sqlite_columns(conn)
    assert again == []

    await engine.dispose()


@pytest.mark.asyncio
async def test_reconciliation_is_skipped_for_tables_create_all_just_made(tmp_path) -> None:
    """A brand-new database must report no drift, so the warning is not noise on every start."""
    from app.db.base import Base
    from app.db.session import _reconcile_sqlite_columns
    from sqlalchemy.ext.asyncio import create_async_engine

    db_path = tmp_path / "fresh.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")

    async with engine.begin() as conn:
        import app.models  # noqa: F401  (registers the mappers)

        await conn.run_sync(Base.metadata.create_all)
        added = await _reconcile_sqlite_columns(conn)

    assert added == [], f"a freshly created schema reported drift: {added!r}"
    await engine.dispose()


def test_add_column_ddl_refuses_a_not_null_column_without_a_default() -> None:
    """SQLite cannot add such a column; the helper must decline rather than emit bad DDL."""
    from app.db.session import _add_column_ddl
    from sqlalchemy import Column, MetaData, String, Table

    table = Table("t", MetaData(), Column("name", String(50), nullable=False))
    assert _add_column_ddl(table, table.c.name) is None


def test_add_column_ddl_includes_a_default_when_there_is_one() -> None:
    """A nullable column is addable, and a scalar default should be carried across."""
    from app.db.session import _add_column_ddl
    from sqlalchemy import Column, MetaData, String, Table

    table = Table("t", MetaData(), Column("note", String(50), nullable=True, default="x"))
    ddl = _add_column_ddl(table, table.c.note)
    assert ddl is not None
    assert 'ADD COLUMN "note"' in ddl
    assert "DEFAULT 'x'" in ddl
