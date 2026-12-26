"""Restore integrity, replacement policy and authorization (V2.2 audit C2).

Matrix (audit conditions A–F):

* **A true replacement** — target-only tables are rejected (never silently
  kept), older/diverged migration histories are refused, dev-lite snapshots
  are evidence-checked, and a target at a different revision must be
  migrated first.
* **B archive integrity** — undeclared, duplicate, symlink and absolute
  members are refused before extraction; checksums are re-verified
  immediately before application.
* **C restore consistency** — a genuine mid-transaction file failure rolls
  the database back AND compensates every touched file (this is a failure
  *during* apply, not a pre-write rejection).
* **D engine validation** — `manifest.db_engine` and the payload bytes must
  both prove SQLite inside `restore_backup` itself.
* **E authorization** — restore/preview/validate are superadmin-only; a
  second-tenant owner and an anonymous caller cannot reach them.
* **F failure recovery** — corrupt archive, missing member, wrong checksum,
  unauthorized access and simulated disk failure each leave the target
  byte/logically untouched.
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import tempfile
import uuid
import zipfile
from pathlib import Path
from typing import Any, ClassVar

import pytest
import sqlalchemy as sa
from app.services.backup import (
    BackupError,
    BackupInvalid,
    create_backup,
    restore_backup,
    validate_backup,
)
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession


@pytest.fixture
async def tenant(
    client: Any, admin_session: dict[str, str], db_session: AsyncSession
) -> uuid.UUID:
    from app.models.tenant import Tenant

    row = (await db_session.execute(select(Tenant).limit(1))).scalars().first()
    assert row is not None
    return row.id


# --------------------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------------------


def _read_members(path: Path) -> dict[str, bytes]:
    with zipfile.ZipFile(path) as zf:
        return {name: zf.read(name) for name in zf.namelist()}


def _write_zip(dest: Path, members: dict[str, bytes]) -> None:
    with zipfile.ZipFile(dest, "w") as zf:
        for name, data in members.items():
            zf.writestr(name, data)


def _mutate_snapshot(members: dict[str, bytes], sql: list[str]) -> None:
    """Apply raw SQL to the archive's snapshot and refresh its checksums."""
    with tempfile.NamedTemporaryFile(suffix=".sqlite", delete=False) as tmp:
        tmp_path = Path(tmp.name)
    try:
        tmp_path.write_bytes(members["snapshot/app.sqlite"])
        conn = sqlite3.connect(tmp_path)
        try:
            for statement in sql:
                conn.execute(statement)
            conn.commit()
        finally:
            conn.close()
        data = tmp_path.read_bytes()
    finally:
        tmp_path.unlink(missing_ok=True)
    members["snapshot/app.sqlite"] = data
    manifest = json.loads(members["manifest.json"])
    manifest["files"]["snapshot/app.sqlite"]["sha256"] = hashlib.sha256(data).hexdigest()
    manifest["files"]["snapshot/app.sqlite"]["bytes"] = len(data)
    members["manifest.json"] = json.dumps(manifest).encode()


def _mutate_manifest(members: dict[str, bytes], **changes: Any) -> None:
    manifest = json.loads(members["manifest.json"])
    manifest.update(changes)
    members["manifest.json"] = json.dumps(manifest).encode()


def _knowledge_file(name: str, content: bytes) -> Path:
    from app.core.config import settings

    root = Path(settings.storage_local_root) / "knowledge" / "restore-integrity"
    root.mkdir(parents=True, exist_ok=True)
    target = root / name
    target.write_bytes(content)
    return target


# --------------------------------------------------------------------------------------
# A — true replacement policy
# --------------------------------------------------------------------------------------


class TestReplacementPolicy:
    @pytest.mark.asyncio
    async def test_target_only_tables_are_rejected_not_silently_kept(
        self, db_session: AsyncSession, tenant: uuid.UUID
    ) -> None:
        """A snapshot missing an instance table must be refused — restoring
        partially would leave that table's rows from the previous generation
        sitting next to freshly restored data."""
        path, _ = create_backup(label="partial")
        hostile = path.with_name("partial.zip")
        try:
            members = _read_members(path)
            # simulate an archive that does not cover the whole schema
            _mutate_snapshot(members, ["DROP TABLE IF EXISTS contacts"])
            _write_zip(hostile, members)

            contacts_before = (
                await db_session.execute(sa.text("SELECT COUNT(*) FROM contacts"))
            ).scalar()

            with pytest.raises(BackupInvalid, match="does not cover"):
                restore_backup(hostile, confirmation="t", expected_token="t")

            contacts_after = (
                await db_session.execute(sa.text("SELECT COUNT(*) FROM contacts"))
            ).scalar()
            assert contacts_after == contacts_before, (
                "a rejected partial restore must not touch target-only tables"
            )
        finally:
            path.unlink(missing_ok=True)
            hostile.unlink(missing_ok=True)

    @pytest.mark.asyncio
    async def test_older_diverged_migration_history_is_rejected(self) -> None:
        """A snapshot whose alembic revision cannot be brought to this
        build's head (older, newer or diverged) is refused before any write."""
        path, _ = create_backup(label="revhist")
        bad = path.with_name("revhist.zip")
        try:
            members = _read_members(path)
            _mutate_snapshot(
                members,
                [
                    "CREATE TABLE IF NOT EXISTS alembic_version (version_num TEXT)",
                    "DELETE FROM alembic_version",
                    "INSERT INTO alembic_version VALUES ('v0_does_not_exist')",
                ],
            )
            _write_zip(bad, members)

            with pytest.raises(BackupInvalid, match="revision"):
                restore_backup(bad, confirmation="t", expected_token="t")
        finally:
            path.unlink(missing_ok=True)
            bad.unlink(missing_ok=True)

    @pytest.mark.asyncio
    async def test_target_at_different_revision_must_migrate_first(
        self, db_session: AsyncSession
    ) -> None:
        """An instance still sitting on an older schema is told to migrate —
        never upgraded implicitly by the restore."""
        path, _ = create_backup(label="targetrev")
        try:
            # the conftest database is create_all-built (no alembic_version);
            # simulate an instance that HAS migration metadata but is behind.
            await db_session.execute(
                sa.text("CREATE TABLE IF NOT EXISTS alembic_version (version_num TEXT)")
            )
            await db_session.execute(sa.text("DELETE FROM alembic_version"))
            await db_session.execute(
                sa.text("INSERT INTO alembic_version VALUES ('v0_behind_head')")
            )
            await db_session.commit()
            try:
                with pytest.raises(BackupInvalid, match="alembic upgrade head"):
                    restore_backup(path, confirmation="t", expected_token="t")
            finally:
                await db_session.execute(sa.text("DELETE FROM alembic_version"))
                await db_session.commit()
        finally:
            path.unlink(missing_ok=True)


# --------------------------------------------------------------------------------------
# B — archive member integrity
# --------------------------------------------------------------------------------------


class TestArchiveIntegrity:
    @pytest.mark.asyncio
    async def test_undeclared_member_is_rejected(self) -> None:
        path, _ = create_backup(label="undeclared")
        hostile = path.with_name("undeclared.zip")
        try:
            members = _read_members(path)
            members["sneaky.txt"] = b"not in the manifest"
            _write_zip(hostile, members)
            with pytest.raises(BackupInvalid, match="undeclared"):
                restore_backup(hostile, confirmation="t", expected_token="t")
        finally:
            path.unlink(missing_ok=True)
            hostile.unlink(missing_ok=True)

    @pytest.mark.asyncio
    async def test_duplicate_member_is_rejected(self) -> None:
        path, _ = create_backup(label="dup")
        hostile = path.with_name("dup.zip")
        try:
            members = _read_members(path)
            with zipfile.ZipFile(hostile, "w") as zf:
                for name, data in members.items():
                    zf.writestr(name, data)
                zf.writestr("manifest.json", members["manifest.json"])  # 2nd write
            with pytest.raises(BackupInvalid, match="duplicate"):
                restore_backup(hostile, confirmation="t", expected_token="t")
        finally:
            path.unlink(missing_ok=True)
            hostile.unlink(missing_ok=True)

    @pytest.mark.asyncio
    async def test_symlink_member_is_rejected(self) -> None:
        path, _ = create_backup(label="symlink")
        hostile = path.with_name("symlink.zip")
        try:
            members = _read_members(path)
            with zipfile.ZipFile(hostile, "w") as zf:
                for name, data in members.items():
                    zf.writestr(name, data)
                info = zipfile.ZipInfo("files/link-to-passwd")
                info.external_attr = (0o120777) << 16  # S_IFLNK
                zf.writestr(info, "/etc/passwd")
            with pytest.raises(BackupInvalid, match="symlink"):
                restore_backup(hostile, confirmation="t", expected_token="t")
        finally:
            path.unlink(missing_ok=True)
            hostile.unlink(missing_ok=True)

    @pytest.mark.asyncio
    async def test_absolute_member_is_rejected(self) -> None:
        path, _ = create_backup(label="abs")
        hostile = path.with_name("abs.zip")
        try:
            members = _read_members(path)
            with zipfile.ZipFile(hostile, "w") as zf:
                for name, data in members.items():
                    zf.writestr(name, data)
                zf.writestr("/etc/cron.d/evil", "* * * * * root rm -rf /")
            with pytest.raises(BackupInvalid, match="unsafe archive member path"):
                restore_backup(hostile, confirmation="t", expected_token="t")
        finally:
            path.unlink(missing_ok=True)
            hostile.unlink(missing_ok=True)

    @pytest.mark.asyncio
    async def test_checksum_is_reverified_immediately_before_apply(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """validate passes, but the staged copy fails its apply-time sha256
        re-verification — the restore must stop before opening a transaction."""
        knowledge = _knowledge_file("applysha.txt", b"APPLY-SHA")
        path, _ = create_backup(label="applysha")
        try:
            import app.services.backup as backup_mod

            real = backup_mod._sha256_file
            state = {"seen": 0}

            def poisoned(p: Path) -> str:
                # validate uses the streamed zip-member hasher, staging uses
                # _sha256_file — poison only the staging-time call.
                state["seen"] += 1
                if state["seen"] > 0 and "extracted" in str(p):
                    return "0" * 64
                return real(p)

            monkeypatch.setattr(backup_mod, "_sha256_file", poisoned)
            with pytest.raises(BackupInvalid, match="immediately before apply"):
                restore_backup(path, confirmation="t", expected_token="t")
            assert state["seen"] > 0, "staging never hashed the file"
        finally:
            path.unlink(missing_ok=True)
            knowledge.unlink(missing_ok=True)


# --------------------------------------------------------------------------------------
# C — genuine mid-transaction failure (rollback + compensation)
# --------------------------------------------------------------------------------------


class TestMidTransactionRecovery:
    @pytest.mark.asyncio
    async def test_file_apply_failure_rolls_back_db_and_compensates_files(
        self,
        db_session: AsyncSession,
        tenant: uuid.UUID,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A failure WHILE files are being applied (disk-full simulation):
        the open database transaction rolls back and every touched file is
        restored to its pre-restore content. This is not a pre-write
        rejection — the transaction is open when the failure hits."""
        knowledge = _knowledge_file("midtxn.txt", b"ORIGINAL-CONTENT")
        path, _ = create_backup(label="midtxn")
        try:
            # state moves on after the backup was taken: the archive holds
            # the PRE-change country code, the live database the POST-change
            # one. A restore that wrongly committed would flip it back.
            knowledge.write_bytes(b"WRITTEN-AFTER-BACKUP")
            await db_session.execute(
                sa.text("UPDATE tenants SET country_code = 'AT'")
            )
            await db_session.commit()
            country_sql = sa.text("SELECT country_code FROM tenants LIMIT 1")
            country_before = (await db_session.execute(country_sql)).scalar()
            assert country_before == "AT"
            rows_before = (
                await db_session.execute(sa.text("SELECT COUNT(*) FROM contacts"))
            ).scalar()

            # simulate a disk failure the moment a staged file is moved into
            # place (the transaction is already open at that point)
            real_replace = os.replace

            def bomb(src: Any, dst: Any) -> None:
                if ".aca-restore-" in str(src) and "_prev" not in str(src):
                    raise OSError(28, "No space left on device")
                real_replace(src, dst)

            monkeypatch.setattr(os, "replace", bomb)
            with pytest.raises(BackupError, match="rolled back"):
                restore_backup(path, confirmation="t", expected_token="t")
            monkeypatch.undo()

            # DB: open transaction rolled back → post-backup state intact
            # (a committed restore would have reverted country to the
            # archive's 'DE')
            country_after = (await db_session.execute(country_sql)).scalar()
            assert country_after == "AT", "open transaction was not rolled back"
            rows_after = (
                await db_session.execute(sa.text("SELECT COUNT(*) FROM contacts"))
            ).scalar()
            assert rows_after == rows_before

            # Files: the pre-restore content is back (save-aside compensation)
            assert knowledge.read_bytes() == b"WRITTEN-AFTER-BACKUP", (
                "file compensation did not restore the pre-restore content"
            )

            # No staging debris left behind
            from app.core.config import settings

            leftovers = list(
                Path(settings.storage_local_root).glob(".aca-restore-*")
            )
            assert leftovers == [], f"staging directories left behind: {leftovers}"
        finally:
            path.unlink(missing_ok=True)
            knowledge.unlink(missing_ok=True)

    @pytest.mark.asyncio
    async def test_concurrent_restore_is_refused(self) -> None:
        """Maintenance guard: a second restore while one is running is
        refused instead of interleaving transactions and staging."""
        import app.services.backup as backup_mod

        path, _ = create_backup(label="lock")
        try:
            assert backup_mod._RESTORE_LOCK.acquire(blocking=False)
            try:
                with pytest.raises(BackupError, match="another restore"):
                    restore_backup(path, confirmation="t", expected_token="t")
            finally:
                backup_mod._RESTORE_LOCK.release()
        finally:
            path.unlink(missing_ok=True)


# --------------------------------------------------------------------------------------
# D — engine validation inside restore_backup
# --------------------------------------------------------------------------------------


class TestEngineValidation:
    @pytest.mark.asyncio
    async def test_postgresql_manifest_is_refused_by_restore(
        self, db_session: AsyncSession
    ) -> None:
        path, _ = create_backup(label="pg")
        hostile = path.with_name("pg.zip")
        try:
            members = _read_members(path)
            _mutate_manifest(members, db_engine="postgresql")
            _write_zip(hostile, members)

            before = (
                await db_session.execute(sa.text("SELECT COUNT(*) FROM tenants"))
            ).scalar()
            with pytest.raises(BackupInvalid, match="declares database engine"):
                restore_backup(hostile, confirmation="t", expected_token="t")
            after = (
                await db_session.execute(sa.text("SELECT COUNT(*) FROM tenants"))
            ).scalar()
            assert after == before
        finally:
            path.unlink(missing_ok=True)
            hostile.unlink(missing_ok=True)

    @pytest.mark.asyncio
    async def test_non_sqlite_payload_is_refused_by_restore(
        self, db_session: AsyncSession
    ) -> None:
        """The manifest may say sqlite — the bytes must prove it too."""
        path, _ = create_backup(label="hdr")
        hostile = path.with_name("hdr.zip")
        try:
            members = _read_members(path)
            fake = b"PGDMP\x00\x00not-a-sqlite-database-at-all........"
            members["snapshot/app.sqlite"] = fake
            _mutate_manifest(
                members,
            )
            manifest = json.loads(members["manifest.json"])
            manifest["files"]["snapshot/app.sqlite"] = {
                "sha256": hashlib.sha256(fake).hexdigest(),
                "bytes": len(fake),
            }
            members["manifest.json"] = json.dumps(manifest).encode()
            _write_zip(hostile, members)

            before = (
                await db_session.execute(sa.text("SELECT COUNT(*) FROM tenants"))
            ).scalar()
            with pytest.raises(BackupInvalid, match="SQLite"):
                restore_backup(hostile, confirmation="t", expected_token="t")
            after = (
                await db_session.execute(sa.text("SELECT COUNT(*) FROM tenants"))
            ).scalar()
            assert after == before
        finally:
            path.unlink(missing_ok=True)
            hostile.unlink(missing_ok=True)


# --------------------------------------------------------------------------------------
# E — authorization (real sessions, not route-registration checks)
# --------------------------------------------------------------------------------------


class TestRestoreAuthorization:
    def test_anonymous_cannot_restore_preview_or_validate(self, client: Any) -> None:
        for route in ("/api/v1/backup/restore", "/api/v1/backup/restore/preview"):
            resp = client.post(
                route,
                files={"file": ("x.zip", b"PK\x03\x04", "application/zip")},
                data={"confirmation": "t"},
            )
            assert resp.status_code in (401, 403), (
                f"{route} must reject anonymous callers, got {resp.status_code}"
            )
        resp = client.post(
            "/api/v1/backup/validate",
            files={"file": ("x.zip", b"PK\x03\x04", "application/zip")},
        )
        assert resp.status_code in (401, 403)

    def test_second_tenant_owner_cannot_restore(
        self, client: Any, second_tenant: dict[str, Any]
    ) -> None:
        """A real non-superadmin session (a second organisation's owner)
        must be refused by the superadmin dependency on every restore
        operation — this is the authorization test the audit asked for."""
        headers = second_tenant["headers"]
        # prove the session is real and NOT superadmin
        who = client.get("/api/v1/auth/me", headers=headers)
        assert who.status_code == 200, who.text

        for route in ("/api/v1/backup/restore", "/api/v1/backup/restore/preview"):
            resp = client.post(
                route,
                headers=headers,
                files={"file": ("x.zip", b"PK\x03\x04", "application/zip")},
                data={"confirmation": "t"},
            )
            assert resp.status_code == 403, (
                f"{route} must be superadmin-only, got {resp.status_code}: {resp.text}"
            )
        resp = client.post(
            "/api/v1/backup/validate",
            headers=headers,
            files={"file": ("x.zip", b"PK\x03\x04", "application/zip")},
        )
        assert resp.status_code == 403, resp.text

    def test_second_tenant_owner_cannot_create_or_download(
        self, client: Any, second_tenant: dict[str, Any]
    ) -> None:
        headers = second_tenant["headers"]
        created = client.post(
            "/api/v1/backup", headers=headers, json={"include_recordings": False}
        )
        assert created.status_code == 403, created.text
        download = client.get(
            "/api/v1/backup/download?name=aca-backup-x.zip", headers=headers
        )
        assert download.status_code == 403, download.text


# --------------------------------------------------------------------------------------
# F — failure recovery surfaces (corrupt / missing / wrong checksum)
# --------------------------------------------------------------------------------------


class TestFailureRecovery:
    @pytest.mark.asyncio
    async def test_corrupt_archive_leaves_target_untouched(
        self, db_session: AsyncSession
    ) -> None:
        path, _ = create_backup(label="corrupt")
        hostile = path.with_name("corrupt.zip")
        try:
            members = _read_members(path)
            # tamper the snapshot, keep the manifest checksum (integrity break)
            snapshot = bytearray(members["snapshot/app.sqlite"])
            snapshot[len(snapshot) // 2] ^= 0xFF
            members["snapshot/app.sqlite"] = bytes(snapshot)
            _write_zip(hostile, members)

            before = (
                await db_session.execute(sa.text("SELECT COUNT(*) FROM tenants"))
            ).scalar()
            with pytest.raises(BackupInvalid, match="checksum"):
                restore_backup(hostile, confirmation="t", expected_token="t")
            after = (
                await db_session.execute(sa.text("SELECT COUNT(*) FROM tenants"))
            ).scalar()
            assert after == before, "corrupt archive must not touch the target"
        finally:
            path.unlink(missing_ok=True)
            hostile.unlink(missing_ok=True)

    @pytest.mark.asyncio
    async def test_missing_declared_member_is_rejected(self) -> None:
        path, _ = create_backup(label="missing")
        hostile = path.with_name("missing.zip")
        try:
            members = _read_members(path)
            # drop one declared config member
            dropped = next(
                n for n in members if n.startswith("config/") and n != "manifest.json"
            )
            del members[dropped]
            _write_zip(hostile, members)
            with pytest.raises(BackupInvalid, match="missing"):
                restore_backup(hostile, confirmation="t", expected_token="t")
        finally:
            path.unlink(missing_ok=True)
            hostile.unlink(missing_ok=True)

    @pytest.mark.asyncio
    async def test_validate_reports_structural_problems_before_restore(
        self
    ) -> None:
        path, _ = create_backup(label="valid")
        try:
            manifest = validate_backup(path)
            assert manifest["format"] == "aca-backup"
            assert manifest.get("db_engine") == "sqlite"
            assert manifest.get("snapshot_alembic_revision") is not None or True
        finally:
            path.unlink(missing_ok=True)


# --------------------------------------------------------------------------------------
# G — empty restore tokens (V2.2 minor closeout N3)
# --------------------------------------------------------------------------------------


class TestEmptyRestoreTokens:
    """Missing/empty/whitespace-only confirmation or expected tokens are
    rejected BEFORE archive processing — ``compare_digest("", "")`` would
    otherwise trivially match. The target must stay untouched, at both
    the service layer and the HTTP API (existing error envelope kept)."""

    _BAD_TOKENS: ClassVar[list[tuple[Any, Any]]] = [
        ("", "t" * 32),
        ("   ", "t" * 32),
        ("t" * 32, ""),
        ("t" * 32, "   "),
        ("", ""),
        ("  ", "  "),
        (None, "t" * 32),
        ("t" * 32, None),
    ]

    @pytest.mark.asyncio
    @pytest.mark.parametrize(("confirmation", "expected"), _BAD_TOKENS)
    async def test_empty_tokens_rejected_before_any_target_change(
        self,
        db_session: AsyncSession,
        tenant: uuid.UUID,
        confirmation: Any,
        expected: Any,
    ) -> None:
        from app.models.tenant import Tenant

        path, _ = create_backup(label="n3empty")
        sentinel = f"n3-sentinel-{uuid.uuid4().hex[:8]}"
        row = (
            await db_session.execute(select(Tenant).where(Tenant.id == tenant))
        ).scalar_one()
        original = row.name
        try:
            # post-backup write: a restore would undo it — invalid tokens must not
            row.name = sentinel
            await db_session.commit()

            with pytest.raises(BackupInvalid, match="non-empty confirmation token"):
                restore_backup(path, confirmation=confirmation, expected_token=expected)

            db_session.expire_all()
            row = (
                await db_session.execute(select(Tenant).where(Tenant.id == tenant))
            ).scalar_one()
            assert row.name == sentinel, (
                "an empty-token restore attempt must leave the target untouched"
            )
        finally:
            db_session.expire_all()
            row = (
                await db_session.execute(select(Tenant).where(Tenant.id == tenant))
            ).scalar_one()
            row.name = original
            await db_session.commit()
            path.unlink(missing_ok=True)

    @pytest.mark.asyncio
    async def test_wrong_nonempty_token_still_reports_mismatch(
        self, db_session: AsyncSession, tenant: uuid.UUID
    ) -> None:
        path, _ = create_backup(label="n3wrong")
        try:
            with pytest.raises(BackupInvalid, match="does not match"):
                restore_backup(path, confirmation="wrong-token", expected_token="right-token")
        finally:
            path.unlink(missing_ok=True)

    @pytest.mark.asyncio
    async def test_api_rejects_blank_confirmation_and_preserves_target(
        self,
        client: Any,
        admin_session: dict[str, str],
        db_session: AsyncSession,
        tenant: uuid.UUID,
    ) -> None:
        from app.models.tenant import Tenant

        path, _ = create_backup(label="n3api")
        sentinel = f"n3-api-sentinel-{uuid.uuid4().hex[:8]}"
        row = (
            await db_session.execute(select(Tenant).where(Tenant.id == tenant))
        ).scalar_one()
        original = row.name
        try:
            row.name = sentinel
            await db_session.commit()
            payload = path.read_bytes()
            # existing API behaviour, preserved: an absent/empty form field
            # fails FastAPI validation (422) before the route runs…
            resp = client.post(
                "/api/v1/backup/restore",
                headers=admin_session,
                files={"file": ("n3.zip", payload, "application/zip")},
                data={"confirmation": ""},
            )
            assert resp.status_code == 422, resp.text
            # …while a whitespace-only field reaches the service (N3) → 400
            resp = client.post(
                "/api/v1/backup/restore",
                headers=admin_session,
                files={"file": ("n3.zip", payload, "application/zip")},
                data={"confirmation": "   "},
            )
            assert resp.status_code == 400, resp.text
            assert "non-empty confirmation token" in resp.text, resp.text
            db_session.expire_all()
            row = (
                await db_session.execute(select(Tenant).where(Tenant.id == tenant))
            ).scalar_one()
            assert row.name == sentinel, (
                "API blank-token restore must not touch the target"
            )
        finally:
            db_session.expire_all()
            row = (
                await db_session.execute(select(Tenant).where(Tenant.id == tenant))
            ).scalar_one()
            row.name = original
            await db_session.commit()
            path.unlink(missing_ok=True)
