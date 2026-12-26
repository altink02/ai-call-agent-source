"""Portable backup / restore for the owner's instance (V2.2 Phase C+D).

Format ``aca-backup`` v1 — one ZIP an owner can move between machines:

* ``manifest.json``          format/version, timestamps, scope, db engine,
                             alembic revision, row counts, includes,
                             per-file SHA-256 checksums, model/voice manifests;
* ``snapshot/app.sqlite``    a CONSISTENT SQLite snapshot taken with the
                             sqlite3 backup API (WAL-safe — never a raw file
                             copy of a live database);
* ``files/knowledge/**``     knowledge-base uploads;
* ``files/recordings/**``    call audio — ONLY when explicitly included;
* ``config/*.json``          model + voice manifests (locations/ids, not the
                             model files themselves).

Security contract:

* **No plaintext secrets ever.** SECRET_KEY / SECRETS_ENCRYPTION_KEY live in
  the environment, never in the archive; before an archive leaves the process
  its bytes are scanned and creation ABORTS if either configured secret
  appears anywhere inside (defense in depth — a secret accidentally stored in
  a text column must not travel). Provider credential rows are ciphertext
  (Fernet ``v1:`` envelopes): without the same SECRETS_ENCRYPTION_KEY they
  stay undecryptable on the target machine — the manifest says so.
* **Safe extraction.** Archive members are extracted only after their paths
  are validated against traversal (``..``, absolute paths, symlinks).
* **Restore is transactional.** The live database is replaced inside ONE
  SQLite transaction (ATTACH the prepared snapshot, delete+copy); any failure
  rolls back and the previous state is untouched. The snapshot itself is
  prepared in an isolated temp file first (integrity check + alembic upgrade
  to the current head) — the running database is never the migration target.
* **Compatibility is checked up front**: format version, checksums, engine and
  alembic revision are verified by ``validate_backup`` before anything can be
  written, and ``restore_preview`` shows row counts for confirmation.

Agent-scoped export (``create_agent_export``) bundles ONE agent's
intelligence — config, published versions, facts, knowledge bindings,
examples, simulations — as portable JSON WITHOUT customers, recordings or
credentials; knowledge chunks are included so retrieval works after import,
and are rebuildable from the documents either way.
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile
import threading
import uuid
import zipfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.core.config import settings
from app.core.logging import get_logger

logger = get_logger(__name__)

#: One restore at a time — a second concurrent restore would interleave
#: file compensation with another transaction's staging.
_RESTORE_LOCK = threading.Lock()

FORMAT_NAME = "aca-backup"
FORMAT_VERSION = 1

#: Tables whose rows ride along in a full snapshot (knowledge chunks included
#: so retrieval survives a machine move; they are rebuildable from the
#: documents either way).
_SNAPSHOT_EXCLUDED_TABLES: frozenset[str] = frozenset(
    {
        # alembic's own bookkeeping — the target's revision is authoritative
        # and the prepared snapshot is upgraded to head before restore.
        "alembic_version",
    }
)


class BackupError(Exception):
    """Base for user-facing backup failures (message is safe to show)."""


class BackupInvalid(BackupError):
    """The archive is corrupt, incomplete, malicious or incompatible."""


class BackupSecretLeak(BackupError):
    """A configured secret was found inside the would-be archive — aborted."""


# --------------------------------------------------------------------------------------
# small helpers
# --------------------------------------------------------------------------------------


def sqlite_path_from_url(url: str | None = None) -> Path | None:
    """The filesystem path behind ``sqlite+aiosqlite:///…`` (None when PG)."""
    raw = url if url is not None else settings.database_url
    if not raw.startswith("sqlite"):
        return None
    _, _, path_part = raw.partition("///")
    if not path_part:
        return None
    return Path(path_part).resolve()


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def backups_root() -> Path:
    root = Path(settings.storage_local_root) / "backups"
    root.mkdir(parents=True, exist_ok=True)
    return root


def _row_counts(conn: sqlite3.Connection) -> dict[str, int]:
    tables = [
        row[0]
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' "
            "AND name NOT LIKE 'sqlite_%' ORDER BY name"
        )
    ]
    counts: dict[str, int] = {}
    for table in tables:
        quoted = table.replace('"', '""')
        counts[table] = int(conn.execute(f'SELECT COUNT(*) FROM "{quoted}"').fetchone()[0])
    return counts


def _alembic_revision(conn: sqlite3.Connection) -> str | None:
    try:
        row = conn.execute("SELECT version_num FROM alembic_version").fetchone()
    except sqlite3.Error:
        return None
    return str(row[0]) if row else None


def _parse_assign(text: str, name: str) -> str | None:
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith(f"{name} ="):
            _, _, value = stripped.partition("=")
            value = value.strip().strip('"').strip("'")
            return value or None
    return None


def _current_head_revision() -> str | None:
    repo_root = Path(__file__).resolve().parents[4]
    versions_dir = repo_root / "apps" / "api" / "alembic" / "versions"
    revisions: list[str] = []
    downs: set[str] = set()
    for path in versions_dir.glob("*.py"):
        text = path.read_text(encoding="utf-8")
        rev = _parse_assign(text, "revision")
        down = _parse_assign(text, "down_revision")
        if rev:
            revisions.append(rev)
        if down:
            downs.update(part.strip().strip('"').strip("'") for part in down.split(",") if part.strip().strip("'\""))
    heads = [rev for rev in revisions if rev not in downs]
    return sorted(heads)[-1] if heads else None


def _secret_values() -> list[str]:
    values: list[str] = []
    for candidate in (
        getattr(settings, "secret_key", ""),
        getattr(settings, "secrets_encryption_key", ""),
    ):
        value = str(candidate or "").strip()
        # Tiny values would false-positive on ordinary content.
        if len(value) >= 12:
            values.append(value)
    return values


def _assert_no_secret_leak(data: bytes, *, where: str) -> None:
    for secret in _secret_values():
        if secret.encode("utf-8") in data:
            raise BackupSecretLeak(
                f"backup aborted: a configured secret appears inside {where} — "
                "remove it from the data or rotate the secret before exporting"
            )


def _assert_no_secret_leak_file(path: Path, *, where: str) -> None:
    """Streamed leak scan for large files (snapshots, recordings).

    Chunks with an overlap of ``max(len(secret)) - 1`` bytes so a secret
    straddling a chunk boundary is still found — without ever loading the
    whole file into memory.
    """
    secrets = [secret.encode("utf-8") for secret in _secret_values()]
    if not secrets:
        return
    overlap = max(len(secret) for secret in secrets) - 1
    carry = b""
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(8 * 1024 * 1024)
            if not chunk:
                break
            window = carry + chunk
            for secret in secrets:
                if secret in window:
                    raise BackupSecretLeak(
                        f"backup aborted: a configured secret appears inside {where} — "
                        "remove it from the data or rotate the secret before exporting"
                    )
            carry = window[-overlap:] if overlap else b""


def _sha256_zip_member(zf: zipfile.ZipFile, name: str) -> str:
    """Streamed sha256 of one archive member (never whole-member reads)."""
    digest = hashlib.sha256()
    with zf.open(name) as fh:
        while True:
            chunk = fh.read(8 * 1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _declared_members(manifest: dict[str, Any]) -> set[str]:
    """The ONLY members a well-formed archive may contain."""
    declared = set((manifest.get("files") or {}).keys())
    return {"manifest.json"} | declared


# --------------------------------------------------------------------------------------
# create
# --------------------------------------------------------------------------------------


def _snapshot_sqlite(source: Path, target: Path) -> None:
    """Consistent snapshot via the sqlite3 backup API (WAL-safe)."""
    src = sqlite3.connect(f"file:{source}?mode=ro", uri=True)
    try:
        dst = sqlite3.connect(target)
        try:
            src.backup(dst)  # copies committed state incl. WAL content
            # Purge freelist pages: a row deleted earlier (e.g. a secret
            # removed from a text column) can linger as raw bytes in freed
            # pages and would still trip the leak scan.
            dst.execute("VACUUM")
            dst.commit()
        finally:
            dst.close()
    finally:
        src.close()


def _model_manifest() -> dict[str, Any]:
    """Configured model locations/ids — paths and readiness, never the files."""
    return {
        "note": "Model files are NOT inside the archive; this manifest records "
        "what the source instance was configured to use so the target can "
        "remap paths (see docs/MODEL_RUNTIME_PROFILES.md).",
        "stt": {
            "model": settings.stt_model,
            "device": settings.stt_device,
            "compute_type": settings.stt_compute_type,
            "model_dir": str(settings.model_dir),
        },
        "tts": {
            "engine": settings.tts_engine,
            "piper_voices_dir": str(settings.piper_voices_dir),
            "piper_mode": settings.piper_tts_mode,
        },
        "llm": {
            # Machine-local endpoints — the target instance remaps these
            # (see docs/MODEL_RUNTIME_PROFILES.md, path remapping).
            "base_urls": {
                "llama_cpp": settings.llama_cpp_base_url,
                "ollama": settings.ollama_base_url,
                "vllm": settings.vllm_base_url,
            },
            "note": "Provider credentials are ciphertext rows in the snapshot; "
            "they decrypt only with the same SECRETS_ENCRYPTION_KEY.",
        },
    }


def _voice_manifest() -> dict[str, Any]:
    voices_dir = Path(settings.piper_voices_dir)
    installed: list[str] = []
    if voices_dir.is_dir():
        installed = sorted(p.name for p in voices_dir.glob("*.onnx"))[:200]
    return {
        "piper_voices_dir": str(voices_dir),
        "installed_voices": installed,
        "note": "Voice .onnx files are NOT inside the archive — copy the "
        "voices directory separately or install the same voices on the target.",
    }


def create_backup(
    *,
    include_recordings: bool = False,
    label: str = "",
) -> tuple[Path, dict[str, Any]]:
    """Create a full-instance ``aca-backup`` v1 archive. Returns (path, manifest)."""
    source = sqlite_path_from_url()
    if source is None:
        raise BackupError(
            "full-file backups are SQLite-only in format v1; on PostgreSQL use "
            "pg_dump (see docs/PORTABLE_BACKUP_AND_RESTORE.md)"
        )
    if not source.exists():
        raise BackupError(f"database file not found: {source}")

    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    safe_label = "".join(ch for ch in label if ch.isalnum() or ch in "-_")[:40]
    name = f"aca-backup-{stamp}{('-' + safe_label) if safe_label else ''}.zip"
    archive = backups_root() / name

    with tempfile.TemporaryDirectory(prefix="aca-backup-") as work:
        work_path = Path(work)
        snapshot = work_path / "app.sqlite"
        _snapshot_sqlite(source, snapshot)

        # Row counts + revision + secret scan on the SNAPSHOT bytes (what will
        # actually travel), not the live file.
        conn = sqlite3.connect(snapshot)
        try:
            counts = _row_counts(conn)
            revision = _alembic_revision(conn)
        finally:
            conn.close()
        _assert_no_secret_leak_file(snapshot, where="the database snapshot")

        files_meta: dict[str, dict[str, Any]] = {}
        staging = work_path / "staging"
        staging.mkdir()

        snapshot_rel = "snapshot/app.sqlite"
        (staging / "snapshot").mkdir()
        shutil.copy2(snapshot, staging / snapshot_rel)
        files_meta[snapshot_rel] = {
            "sha256": _sha256_file(staging / snapshot_rel),
            "bytes": (staging / snapshot_rel).stat().st_size,
        }

        # knowledge files (always) + recordings (opt-in)
        storage_root = Path(settings.storage_local_root)
        for section, active in (("knowledge", True), ("recordings", include_recordings)):
            src_dir = storage_root / section
            if not active or not src_dir.is_dir():
                continue
            for path in sorted(src_dir.rglob("*")):
                if not path.is_file():
                    continue
                rel = path.relative_to(storage_root)
                dest = staging / "files" / rel
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(path, dest)
                arc = f"files/{rel.as_posix()}"
                _assert_no_secret_leak_file(dest, where=arc)
                files_meta[arc] = {
                    "sha256": _sha256_file(dest),
                    "bytes": dest.stat().st_size,
                }

        config_dir = staging / "config"
        config_dir.mkdir()
        (config_dir / "model_manifest.json").write_text(
            json.dumps(_model_manifest(), indent=2, ensure_ascii=False), encoding="utf-8"
        )
        (config_dir / "voice_manifest.json").write_text(
            json.dumps(_voice_manifest(), indent=2, ensure_ascii=False), encoding="utf-8"
        )
        for cfg in ("model_manifest.json", "voice_manifest.json"):
            meta_key = f"config/{cfg}"
            files_meta[meta_key] = {
                "sha256": _sha256_file(config_dir / cfg),
                "bytes": (config_dir / cfg).stat().st_size,
            }

        head = _current_head_revision()
        manifest: dict[str, Any] = {
            "format": FORMAT_NAME,
            "format_version": FORMAT_VERSION,
            "created_at": datetime.now(UTC).isoformat(),
            "label": label,
            "scope": "full",
            "db_engine": "sqlite",
            "alembic_revision": revision,
            "alembic_head": head,
            "includes": {
                "knowledge_files": True,
                "recordings": include_recordings,
                "secrets": "never_plaintext",
                "credentials": "ciphertext_only_requires_key",
                "model_files": False,
                "voice_files": False,
            },
            "row_counts": counts,
            "files": files_meta,
            "model_manifest": _model_manifest(),
            "voice_manifest": _voice_manifest(),
        }
        manifest_path = staging / "manifest.json"
        manifest_bytes = json.dumps(manifest, indent=2, ensure_ascii=False).encode("utf-8")
        _assert_no_secret_leak(manifest_bytes, where="the manifest")
        manifest_path.write_bytes(manifest_bytes)

        with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for path in sorted(staging.rglob("*")):
                if path.is_file():
                    zf.write(path, path.relative_to(staging).as_posix())

    logger.info(
        "backup created",
        extra={"archive": str(archive), "rows": sum(counts.values())},
    )
    return archive, manifest


# --------------------------------------------------------------------------------------
# validate / inspect
# --------------------------------------------------------------------------------------


def validate_backup(path: Path) -> dict[str, Any]:
    """Strict structural validation. Returns the manifest (raises BackupInvalid)."""
    if not zipfile.is_zipfile(path):
        raise BackupInvalid("not a ZIP archive (corrupt or wrong file)")
    with zipfile.ZipFile(path) as zf:
        name_list = zf.namelist()
        names = set(name_list)
        # zip files may legally contain the same name twice — the LAST write
        # wins on extraction, so a duplicate is a smuggling vector.
        if len(name_list) != len(names):
            dupes = sorted({n for n in name_list if name_list.count(n) > 1})[:5]
            raise BackupInvalid(f"duplicate archive members: {dupes}")
        if "manifest.json" not in names:
            raise BackupInvalid("incomplete archive: manifest.json is missing")
        try:
            manifest = json.loads(zf.read("manifest.json"))
        except (ValueError, KeyError) as exc:
            raise BackupInvalid(f"manifest.json is unreadable: {exc}") from exc
        if manifest.get("format") != FORMAT_NAME:
            raise BackupInvalid(
                f"unknown archive format {manifest.get('format')!r} — "
                f"expected {FORMAT_NAME!r}"
            )
        version = manifest.get("format_version")
        if not isinstance(version, int) or version < 1:
            raise BackupInvalid("manifest.format_version is missing or invalid")
        if version > FORMAT_VERSION:
            raise BackupInvalid(
                f"archive format v{version} is newer than this build supports "
                f"(v{FORMAT_VERSION}) — upgrade the instance first"
            )
        if manifest.get("db_engine") not in (None, "sqlite", "postgresql"):
            raise BackupInvalid("manifest.db_engine is not recognised")

        declared = manifest.get("files") or {}
        if not isinstance(declared, dict) or not declared:
            raise BackupInvalid("manifest.files is missing — cannot verify checksums")
        allowed = _declared_members(manifest)
        for rel, meta in declared.items():
            if rel not in names:
                raise BackupInvalid(f"incomplete archive: {rel} is missing")
            expected = (meta or {}).get("sha256")
            if expected and _sha256_zip_member(zf, rel) != expected:
                raise BackupInvalid(f"checksum mismatch for {rel} (corrupt archive)")
            declared_bytes = (meta or {}).get("bytes")
            if declared_bytes is not None:
                actual = zf.getinfo(rel).file_size
                if int(declared_bytes) != actual:
                    raise BackupInvalid(f"size mismatch for {rel} (truncated archive)")

        # Structure checks on every member BEFORE anyone extracts:
        # traversal, absolute/drive paths, symlinks, and — critically —
        # members the manifest does not declare (anything else would be
        # applied without a checksum or an owner-visible record of it).
        for member in zf.infolist():
            name = member.filename
            if name.startswith("/") or name.startswith("\\"):
                raise BackupInvalid(f"unsafe archive member path: {name!r}")
            if len(name) >= 2 and name[1] == ":":
                raise BackupInvalid(f"unsafe archive member path: {name!r}")
            if ".." in Path(name).parts:
                raise BackupInvalid(f"unsafe archive member path: {name!r}")
            mode = member.external_attr >> 16
            if mode and stat.S_ISLNK(mode):
                raise BackupInvalid(f"symlink archive member forbidden: {name!r}")
            if name.endswith("/"):
                continue  # directory entry — no payload
            if name not in allowed:
                raise BackupInvalid(
                    f"undeclared archive member: {name!r} — only manifest.json and "
                    "manifest.files entries may travel"
                )

        if "snapshot/app.sqlite" not in names:
            raise BackupInvalid("incomplete archive: snapshot/app.sqlite is missing")

        # the snapshot itself must open and pass an integrity check
        # (streamed — snapshots may be gigabytes)
        with tempfile.NamedTemporaryFile(suffix=".sqlite", delete=False) as tmp:
            tmp_path = Path(tmp.name)
        try:
            with zf.open("snapshot/app.sqlite") as src, tmp_path.open("wb") as out:
                shutil.copyfileobj(src, out, length=8 * 1024 * 1024)
            conn = sqlite3.connect(tmp_path)
            try:
                try:
                    result = conn.execute("PRAGMA integrity_check").fetchone()
                except sqlite3.DatabaseError as exc:
                    raise BackupInvalid(
                        f"snapshot is not a valid SQLite database file: {exc}"
                    ) from exc
                if not result or str(result[0]).lower() != "ok":
                    raise BackupInvalid(
                        f"snapshot failed the SQLite integrity check: {result}"
                    )
                snapshot_revision = _alembic_revision(conn)
            finally:
                conn.close()
        finally:
            tmp_path.unlink(missing_ok=True)

    head = _current_head_revision()
    manifest["snapshot_alembic_revision"] = snapshot_revision
    manifest["target_alembic_head"] = head
    return manifest


def preview_restore(path: Path) -> dict[str, Any]:
    """What a restore would do — counts, revision, compatibility verdict."""
    manifest = validate_backup(path)
    source = sqlite_path_from_url()
    current_counts: dict[str, int] = {}
    if source is not None and source.exists():
        conn = sqlite3.connect(f"file:{source}?mode=ro", uri=True)
        try:
            current_counts = _row_counts(conn)
        finally:
            conn.close()
    snap_counts = dict(manifest.get("row_counts") or {})
    head = manifest.get("target_alembic_head")
    snap_rev = manifest.get("snapshot_alembic_revision")
    compatible = True
    notes: list[str] = []
    if head and snap_rev and snap_rev != head:
        notes.append(
            f"snapshot schema {snap_rev} differs from target head {head} — "
            "the snapshot will be upgraded in an isolated temp database first"
        )
    if manifest.get("db_engine") != "sqlite":
        compatible = False
        notes.append("non-SQLite archives are not restorable by this build")
    deltas = {
        table: {"backup": snap_counts.get(table), "current": current_counts.get(table)}
        for table in sorted(set(snap_counts) | set(current_counts))
        if snap_counts.get(table) != current_counts.get(table)
    }
    return {
        "manifest": manifest,
        "compatible": compatible,
        "notes": notes,
        "row_deltas": deltas,
        "current_row_counts": current_counts,
        "target": str(source) if source else None,
        "includes_recordings": bool(
            (manifest.get("includes") or {}).get("recordings")
        ),
    }


# --------------------------------------------------------------------------------------
# restore (live, transactional)
# --------------------------------------------------------------------------------------


def _prepare_snapshot(archive_path: Path, work: Path) -> Path:
    """Extract + upgrade the snapshot to the current head in ISOLATION."""
    extracted = work / "extracted"
    extracted.mkdir()
    with zipfile.ZipFile(archive_path) as zf:
        # Defense in depth: even though validate_backup already rejected
        # undeclared members, extraction applies exactly the manifest's list —
        # nothing else can ever reach the staging area.
        try:
            manifest = json.loads(zf.read("manifest.json"))
        except (ValueError, KeyError) as exc:
            raise BackupInvalid(f"manifest.json is unreadable: {exc}") from exc
        allowed = _declared_members(manifest)
        for member in zf.infolist():
            name = member.filename
            if name.startswith("/") or name.startswith("\\") or ".." in Path(name).parts:
                raise BackupInvalid(f"unsafe archive member path: {name!r}")
            if not name.endswith("/") and name not in allowed:
                raise BackupInvalid(f"undeclared archive member: {name!r}")
            target = (extracted / name).resolve()
            if not str(target).startswith(
                str(extracted.resolve()) + os.sep
            ) and target != extracted.resolve():
                raise BackupInvalid(f"archive member escapes extraction: {name!r}")
            if member.is_dir() or name.endswith("/"):
                target.parent.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(member) as src, target.open("wb") as out:
                shutil.copyfileobj(src, out)

    snapshot = extracted / "snapshot" / "app.sqlite"
    if not snapshot.exists():
        raise BackupInvalid("snapshot/app.sqlite missing after extraction")
    # Byte-level engine proof: whatever the manifest claims, the payload must
    # actually start with the SQLite magic. PostgreSQL dumps are rejected here
    # before a single statement runs against the target.
    with snapshot.open("rb") as fh:
        magic = fh.read(16)
    if magic != b"SQLite format 3\x00":
        raise BackupInvalid(
            "snapshot payload is not a SQLite database file "
            "(wrong engine or corrupted archive)"
        )

    # upgrade the ISOLATED snapshot to the code's head — the live database is
    # never a migration target
    head = _current_head_revision()
    conn = sqlite3.connect(snapshot)
    try:
        revision = _alembic_revision(conn)
        integrity = conn.execute("PRAGMA integrity_check").fetchone()
        if not integrity or str(integrity[0]).lower() != "ok":
            raise BackupInvalid("snapshot failed the integrity check before restore")
    finally:
        conn.close()
    if head and revision is None:
        # dev-lite schema (created by create_all, never stamped): the model
        # metadata IS the head — stamp instead of replaying migrations that
        # would collide with existing tables.
        env = dict(os.environ)
        env["DATABASE_URL"] = f"sqlite+aiosqlite:///{snapshot.as_posix()}"
        result = subprocess.run(
            [sys.executable, "-m", "alembic", "-c", "alembic.ini", "stamp", "head"],
            env=env,
            cwd=Path(__file__).resolve().parents[4],  # alembic.ini lives at repo root
            capture_output=True,
            text=True,
            timeout=120,
        )
        if result.returncode != 0:
            raise BackupInvalid(
                "could not stamp the dev-lite snapshot: "
                + (result.stderr or result.stdout)[-400:]
            )
    elif head and revision != head:
        upgraded = work / "upgraded.sqlite"
        shutil.copy2(snapshot, upgraded)
        env = dict(os.environ)
        env["DATABASE_URL"] = f"sqlite+aiosqlite:///{upgraded.as_posix()}"
        result = subprocess.run(
            [sys.executable, "-m", "alembic", "-c", "alembic.ini", "upgrade", "head"],
            env=env,
            cwd=Path(__file__).resolve().parents[4],  # alembic.ini lives at repo root
            capture_output=True,
            text=True,
            timeout=300,
        )
        if result.returncode != 0:
            detail = (result.stderr or result.stdout)[-400:]
            if revision and head:
                raise BackupInvalid(
                    f"snapshot schema revision {revision} cannot be brought to "
                    f"head {head} (older/newer or diverged migration history) — "
                    f"refusing a partial restore. alembic said: {detail}"
                )
            raise BackupInvalid(
                "could not upgrade the snapshot to the current schema: " + detail
            )
        snapshot = upgraded
    return snapshot


def _compensate_files(applied: list[tuple[Path, Path | None]]) -> None:
    """Put every touched file back the way it was (newest first)."""
    for dest, prev in reversed(applied):
        try:
            if prev is not None and prev.exists():
                os.replace(prev, dest)  # old file back
            else:
                dest.unlink(missing_ok=True)  # file did not exist before
        except OSError:  # pragma: no cover - best effort, logged
            logger.warning(
                "restore compensation could not revert %s", dest, exc_info=True
            )


def _recover_stale_stages(storage_root: Path) -> None:
    """Crash recovery for stage directories left by an interrupted restore.

    Files that were moved aside but never re-placed (destination missing) are
    put back; anything else keeps its on-disk state (see the crash-window
    note in docs/PORTABLE_BACKUP_AND_RESTORE.md).
    """
    for stale in storage_root.glob(".aca-restore-*"):
        prev_root = stale / "_prev"
        if prev_root.is_dir():
            for prev in prev_root.rglob("*"):
                if not prev.is_file():
                    continue
                dest = storage_root / prev.relative_to(prev_root)
                try:
                    if not dest.exists():
                        os.replace(prev, dest)
                except OSError:  # pragma: no cover
                    logger.warning("stale-stage recovery failed for %s", dest)
        shutil.rmtree(stale, ignore_errors=True)


def restore_backup(
    archive_path: Path,
    *,
    confirmation: str,
    expected_token: str,
) -> dict[str, Any]:
    """Replace this instance's state with a validated ``aca-backup`` archive.

    Failure-atomicity contract (V2.2 audit C2):

    * **Replacement policy** — a restore replaces the *whole* relational
      state: every table the archive covers is cleared and repopulated, and
      an archive that does not cover exactly the instance's table set is
      rejected outright (no silent stale rows, no partial restores).
    * **Staging** — every storage file is checksum-verified against the
      manifest and copied into a staging directory *before* the database
      transaction starts; the transaction stays open while staged files are
      moved into place, so a file failure rolls the database back.
    * **Save-aside** — each destination file that already exists is renamed
      aside first; on any failure both the transaction and every file are
      compensated back to the pre-restore state.
    * **Engine proof** — the manifest's declared engine and the snapshot's
      actual bytes must both be SQLite before anything is touched.
    * **Crash window** — a hard process death between file application and
      commit can leave files newer than the database; the next restore
      recovers saved-aside files whose destination is missing (see
      ``_recover_stale_stages``). Documented in PORTABLE_BACKUP_AND_RESTORE.
    """
    # the confirmation must be THIS upload's preview token (the console types
    # it back; the route computes it from the file bytes) — never a guessable
    # phrase and never accepted without a preview round-trip.
    # N3: missing/empty/whitespace-only tokens are rejected BEFORE any
    # archive processing or target change — compare_digest("", "") would
    # otherwise trivially "match" an empty expected token.
    confirmation_token = str(confirmation or "").strip()
    expected = str(expected_token or "").strip()
    if not confirmation_token or not expected:
        raise BackupInvalid(
            "a non-empty confirmation token matching this upload's preview "
            "token is required"
        )
    if not secrets.compare_digest(confirmation_token, expected):
        raise BackupInvalid("confirmation token does not match this file")
    if not _RESTORE_LOCK.acquire(blocking=False):
        raise BackupError(
            "another restore is already running on this instance — retry after "
            "it finishes"
        )
    try:
        return _restore_locked(archive_path)
    finally:
        _RESTORE_LOCK.release()


def _restore_locked(archive_path: Path) -> dict[str, Any]:
    # 1. structural validation (streamed reads, member policy, checksums)
    manifest = validate_backup(archive_path)

    # 2. C2-D: engine gate INSIDE the restore path itself — the declared
    #    engine must be sqlite (None only for pre-v1 archives) and the byte
    #    sniff inside _prepare_snapshot proves the payload really is SQLite.
    engine = manifest.get("db_engine")
    if engine not in (None, "sqlite"):
        raise BackupInvalid(
            f"archive declares database engine {engine!r} — only sqlite archives "
            "can be restored here (PostgreSQL instances use pg_dump, see "
            "docs/PORTABLE_BACKUP_AND_RESTORE.md)"
        )

    # 3. this build must know its own schema head before touching anything
    if not manifest.get("target_alembic_head"):
        raise BackupInvalid(
            "could not determine this instance's migration head — "
            "refusing to guess a compatible schema"
        )

    # 4. sqlite-only target (same rule as create_backup)
    source = sqlite_path_from_url()
    if source is None:
        raise BackupError(
            "full-file restores are SQLite-only in format v1; on PostgreSQL use "
            "pg_dump (see docs/PORTABLE_BACKUP_AND_RESTORE.md)"
        )
    if not source.exists():
        raise BackupError(f"database file not found: {source}")

    storage_root = Path(settings.storage_local_root)
    storage_root.mkdir(parents=True, exist_ok=True)
    _recover_stale_stages(storage_root)

    with tempfile.TemporaryDirectory(prefix="aca-restore-") as tmpdir:
        work = Path(tmpdir)
        snapshot = _prepare_snapshot(archive_path, work)

        # 4b. stage storage files: verify each checksum IMMEDIATELY before it
        # can be applied, into a same-filesystem staging area (atomic renames).
        stage_root = storage_root / f".aca-restore-{uuid.uuid4().hex}"
        files_to_apply: list[tuple[Path, Path]] = []
        try:
            extracted_files = work / "extracted" / "files"
            if extracted_files.is_dir():
                stage_root.mkdir(parents=True, exist_ok=True)
                for src in sorted(extracted_files.rglob("*")):
                    if not src.is_file():
                        continue
                    rel = src.relative_to(extracted_files)
                    manifest_key = f"files/{rel.as_posix()}"
                    meta = (manifest.get("files") or {}).get(manifest_key) or {}
                    expected_sha = meta.get("sha256")
                    if expected_sha and _sha256_file(src) != expected_sha:
                        raise BackupInvalid(
                            f"checksum mismatch for {manifest_key} immediately "
                            "before apply (tampered or corrupt archive)"
                        )
                    staged = stage_root / rel
                    staged.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(src, staged)
                    files_to_apply.append((staged, storage_root / rel))

            # 5. database transaction — held OPEN across the file application
            target_conn = sqlite3.connect(source)
            applied: list[tuple[Path, Path | None]] = []
            try:
                target_conn.execute("PRAGMA foreign_keys = OFF")
                target_conn.execute("BEGIN IMMEDIATE")
                target_conn.execute(
                    "ATTACH DATABASE ? AS restore_src", (str(snapshot),)
                )

                snap_tables = {
                    row[0]
                    for row in target_conn.execute(
                        "SELECT name FROM restore_src.sqlite_master "
                        "WHERE type = 'table' AND name NOT LIKE 'sqlite_%' "
                        "AND name != 'alembic_version'"
                    )
                }
                target_tables = {
                    row[0]
                    for row in target_conn.execute(
                        "SELECT name FROM main.sqlite_master "
                        "WHERE type = 'table' AND name NOT LIKE 'sqlite_%' "
                        "AND name != 'alembic_version'"
                    )
                }

                # 5a. compatibility gate: exact table-set equality. The
                # archive was upgraded/stamped to this build's head in
                # _prepare_snapshot, so any difference means an incompatible
                # or incomplete snapshot — refuse instead of partially
                # applying it (and never leave target-only tables holding
                # stale rows from an older generation).
                missing = sorted(snap_tables - target_tables)
                if missing:
                    raise BackupInvalid(
                        "archive carries tables this schema does not have: "
                        + ", ".join(missing[:6])
                    )
                extra = sorted(target_tables - snap_tables)
                if extra:
                    raise BackupInvalid(
                        "refusing a partial restore: this instance has tables "
                        "the archive does not cover: "
                        + ", ".join(extra[:6])
                        + " — a restore replaces the whole schema state"
                    )

                # 5b. target revision gate: a dev/test database without
                # alembic metadata is accepted only when the table sets match
                # (evidence-based); otherwise the instance must be migrated
                # to this build's head first.
                target_rev = _alembic_revision(target_conn)
                head = manifest.get("target_alembic_head")
                if target_rev is not None and head and target_rev != head:
                    raise BackupInvalid(
                        f"target database is at schema revision {target_rev} but "
                        f"this build expects {head} — run 'alembic upgrade head' "
                        "before restoring"
                    )

                # 5c. explicit replacement: clear + repopulate every covered
                # table inside one transaction (FKs off → order independent).
                # Column names come from the snapshot cursor, so a column that
                # moved position between schema generations still lands right.
                for table in sorted(snap_tables):
                    quoted = table.replace('"', '""')
                    target_conn.execute(f'DELETE FROM main."{quoted}"')
                counts: dict[str, int] = {}
                for table in sorted(snap_tables):
                    quoted = table.replace('"', '""')
                    cursor = target_conn.execute(
                        f'SELECT * FROM restore_src."{quoted}" LIMIT 0'
                    )
                    cols = [d[0] for d in cursor.description or []]
                    cursor.close()  # release the read statement so DETACH works
                    if not cols:
                        continue
                    col_list = ", ".join(f'"{c}"' for c in cols)
                    target_conn.execute(
                        f'INSERT INTO main."{quoted}" ({col_list}) '
                        f'SELECT {col_list} FROM restore_src."{quoted}"'
                    )
                    want = int(
                        target_conn.execute(
                            f'SELECT COUNT(*) FROM restore_src."{quoted}"'
                        ).fetchone()[0]
                    )
                    counts[table] = want
                # verify BEFORE the file phase / commit
                for table, want in counts.items():
                    quoted = table.replace('"', '""')
                    got = int(
                        target_conn.execute(
                            f'SELECT COUNT(*) FROM main."{quoted}"'
                        ).fetchone()[0]
                    )
                    if got != want:
                        raise BackupInvalid(
                            f"post-restore verification failed for {table}: "
                            f"expected {want} rows, found {got}"
                        )

                # No DETACH/DROP: CPython's sqlite3 statement cache keeps
                # prepared statements on the attachment and DETACH fails with
                # "database is locked". The attachment is released when the
                # connection closes; main.alembic_version (excluded from
                # snap_tables) keeps the target's own row.

                # 5d. apply staged files WHILE THE TRANSACTION IS STILL OPEN —
                # a file failure below rolls the database back as well.
                try:
                    for staged, dest in files_to_apply:
                        dest.parent.mkdir(parents=True, exist_ok=True)
                        prev: Path | None = None
                        if dest.exists():
                            prev = stage_root / "_prev" / dest.relative_to(storage_root)
                            prev.parent.mkdir(parents=True, exist_ok=True)
                            os.replace(dest, prev)  # save-aside (same filesystem)
                        # register BEFORE placement: if the very next replace
                        # fails, compensation must still put `prev` back
                        applied.append((dest, prev))
                        os.replace(staged, dest)  # atomic place
                    target_conn.commit()
                except BaseException as exc:
                    target_conn.rollback()
                    _compensate_files(applied)
                    raise BackupError(
                        f"restore aborted during file application: {exc} — the "
                        "database transaction was rolled back and touched files "
                        "were restored to their pre-restore state"
                    ) from exc

                logger.info(
                    "restore complete",
                    extra={
                        "archive": archive_path.name,
                        "tables": len(counts),
                        "rows": sum(counts.values()),
                        "files": len(files_to_apply),
                    },
                )
                return {
                    "ok": True,
                    "database": "restored",
                    "tables_restored": len(counts),
                    "rows_restored": sum(counts.values()),
                    "counts": counts,
                    "files_applied": len(files_to_apply),
                    "replacement": "full",
                    "manifest": manifest,
                }
            finally:
                target_conn.close()
                shutil.rmtree(stage_root, ignore_errors=True)
        except BaseException:
            shutil.rmtree(stage_root, ignore_errors=True)
            raise


async def agent_export_payload(
    db: Any, *, tenant_id: uuid.UUID, agent_id: uuid.UUID
) -> dict[str, Any]:
    """One agent's portable intelligence — NO customers, recordings or secrets.

    Includes: the agent row (config/facts/playbook), every published version
    snapshot, knowledge bindings + their documents and chunks (retrieval
    survives the move; chunks are also rebuildable), approved examples and
    simulation scenarios. IDs are preserved; the importer re-scopes what it
    must (documented in PORTABLE_BACKUP_AND_RESTORE.md).
    """
    from sqlalchemy import select

    from app.models.agent import (
        Agent,
        AgentExample,
        AgentKnowledgeBinding,
        AgentVersion,
    )
    from app.models.knowledge import Document as KnowledgeDocument
    from app.models.knowledge import DocumentChunk as KnowledgeChunk
    from app.models.knowledge import KnowledgeBase, KnowledgeSource

    async def _run() -> dict[str, Any]:
        agent = (
            await db.execute(
                select(Agent).where(Agent.tenant_id == tenant_id, Agent.id == agent_id)
            )
        ).scalar_one_or_none()
        if agent is None:
            raise BackupError("agent not found")

        versions = list(
            (
                await db.execute(
                    select(AgentVersion)
                    .where(AgentVersion.tenant_id == tenant_id, AgentVersion.agent_id == agent_id)
                    .order_by(AgentVersion.version_number)
                )
            ).scalars()
        )
        bindings = list(
            (
                await db.execute(
                    select(AgentKnowledgeBinding).where(
                        AgentKnowledgeBinding.tenant_id == tenant_id,
                        AgentKnowledgeBinding.agent_id == agent_id,
                    )
                )
            ).scalars()
        )
        kb_ids = [b.knowledge_base_id for b in bindings]
        kb_rows: list[KnowledgeBase] = []
        docs: list[KnowledgeDocument] = []
        chunks: list[KnowledgeChunk] = []
        if kb_ids:
            kb_rows = list(
                (
                    await db.execute(
                        select(KnowledgeBase).where(KnowledgeBase.id.in_(kb_ids))
                    )
                ).scalars()
            )
            # documents hang off sources; sources carry the knowledge_base_id
            docs = list(
                (
                    await db.execute(
                        select(KnowledgeDocument)
                        .join(
                            KnowledgeSource,
                            KnowledgeDocument.source_id == KnowledgeSource.id,
                        )
                        .where(KnowledgeSource.knowledge_base_id.in_(kb_ids))
                        .order_by(KnowledgeDocument.created_at)
                    )
                ).scalars()
            )
            doc_ids = [d.id for d in docs]
            if doc_ids:
                chunks = list(
                    (
                        await db.execute(
                            select(KnowledgeChunk).where(
                                KnowledgeChunk.document_id.in_(doc_ids)
                            )
                        )
                    ).scalars()
                )
        examples = list(
            (
                await db.execute(
                    select(AgentExample).where(
                        AgentExample.tenant_id == tenant_id, AgentExample.agent_id == agent_id
                    )
                )
            ).scalars()
        )
        def dump(rows: list[Any]) -> list[dict[str, Any]]:
            out: list[dict[str, Any]] = []
            for row in rows:
                record: dict[str, Any] = {}
                for column in row.__table__.columns:
                    value = getattr(row, column.name)
                    if hasattr(value, "isoformat"):
                        value = value.isoformat()
                    elif hasattr(value, "value"):  # str/enum columns
                        value = value.value
                    record[column.name] = value
                out.append(record)
            return out

        return {
            "format": "aca-agent-export",
            "format_version": 1,
            "created_at": datetime.now(UTC).isoformat(),
            "tenant_id": str(tenant_id),
            "agent": dump([agent])[0],
            "versions": dump(versions),
            "knowledge_bindings": dump(bindings),
            "knowledge_bases": dump(kb_rows),
            "knowledge_documents": dump(docs),
            "knowledge_chunks": dump(chunks),
            "examples": dump(examples),
            "includes": {
                "customers": False,
                "recordings": False,
                "credentials": False,
                "secrets": "never_plaintext",
            },
        }

    return await _run()


# re-export for callers that only need the root
__all__ = [
    "BackupError",
    "BackupInvalid",
    "BackupSecretLeak",
    "agent_export_payload",
    "backups_root",
    "create_backup",
    "preview_restore",
    "restore_backup",
    "sqlite_path_from_url",
    "validate_backup",
]
