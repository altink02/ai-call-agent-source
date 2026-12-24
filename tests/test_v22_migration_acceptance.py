"""V2.2 Phase I — migration acceptance: isolated env A → export → env B.

The owner's migration workflow, exercised end to end **without touching
the owner's private database** (everything runs on the conftest temp DB
plus a scratch file that stands in for machine B):

1. build real state in env A (agent + business facts with i18n discounts,
   approved examples, published version, knowledge base + source,
   contact, appointment, a knowledge file on disk);
2. export with the portable backup format;
3. initialize an ISOLATED env B (fresh SQLite file + `alembic upgrade
   head`, exactly like a fresh install) and restore the archive into it —
   env A must remain byte-for-byte untouched;
4. verify row counts, records, knowledge, versions and file checksums,
   and re-run the equivalent business scenarios against B's rows;
5. prove a failed restore leaves the target untouched, and that a
   cross-engine (PostgreSQL) target is refused explicitly rather than
   half-restored.

Same-machine restore vs cross-machine migration is documented in
docs/PORTABLE_BACKUP_AND_RESTORE.md §11 and summarized in the V2.2
release manifest; this suite is the machine-B half of that story.
"""

from __future__ import annotations

import hashlib
import itertools
import json
import os
import sqlite3
import subprocess
import sys
import uuid
import zipfile
from pathlib import Path
from typing import Any

import pytest
from app.core.config import settings
from app.services.backup import (
    BackupError,
    BackupInvalid,
    create_backup,
    preview_restore,
    restore_backup,
    sqlite_path_from_url,
    validate_backup,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
PYTHON = sys.executable

#: Monotonic slot counter — every env-A appointment in this process gets a
#: distinct day/hour/minute (the booking API refuses overlaps per tenant,
#: and random tags could theoretically collide).
_SLOT_COUNTER = itertools.count()


def _unique_slot() -> str:
    n = next(_SLOT_COUNTER)
    hour = 8 + n % 10
    minute = (n // 10) % 60
    day = 1 + (n // 600) % 27
    return f"2027-04-{day:02d}T{hour:02d}:{minute:02d}:00+01:00"

#: Tables the acceptance workflow actually populates — compared A↔B.
PROBES = (
    "agents",
    "agent_examples",
    "agent_versions",
    "contacts",
    "appointments",
    "knowledge_bases",
    "knowledge_sources",
    "documents",
)


def _alembic_b(*args: str, db_path: Path) -> subprocess.CompletedProcess[str]:
    """Run alembic against env B's file in a subprocess (same rationale as
    tests/integration/test_migrations.py: alembic.env must not poison the
    in-process app)."""
    env = dict(os.environ)
    env["DATABASE_URL"] = f"sqlite+aiosqlite:///{db_path.as_posix()}"
    env.pop("ENVIRONMENT", None)
    return subprocess.run(
        [PYTHON, "-m", "alembic", "-c", "alembic.ini", *args],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=300,
    )


def _counts(db_path: Path, tables: tuple[str, ...] = PROBES) -> dict[str, int]:
    conn = sqlite3.connect(db_path.as_posix())
    try:
        return {
            t: int(conn.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0])
            for t in tables
        }
    finally:
        conn.close()


def _one(db_path: Path, sql: str, params: tuple = ()) -> Any:
    conn = sqlite3.connect(db_path.as_posix())
    try:
        return conn.execute(sql, params).fetchone()
    finally:
        conn.close()


@pytest.fixture
def phase_a(client: Any, admin_session: dict[str, str]) -> dict[str, Any]:
    """Env A: a small but real slice of owner state, all uniquely named."""
    tag = uuid.uuid4().hex[:8]
    h = admin_session

    agent = client.post(
        "/api/v1/agents",
        headers=h,
        json={
            "name": f"PhaseI Agent {tag}",
            "system_prompt": "You are the Phase I migration acceptance agent.",
            "default_language": "de",
            "supported_languages": ["de", "sq"],
        },
    )
    assert agent.status_code == 201, agent.text
    agent_id = agent.json()["id"]

    facts = {
        "services": [
            {
                "name": "Haircut",
                "price": "25",
                "currency": "EUR",
                "price_qualifier": "exact",
                "duration_minutes": 30,
            }
        ],
        "opening_hours": {"mon": "09:00-18:00"},
        "discounts": [
            {
                "description": "10% for students",
                "conditions": "with student ID",
                "description_de": "10% für Studierende",
                "description_sq": "10% për studentë",
            }
        ],
    }
    patched = client.patch(
        f"/api/v1/agents/{agent_id}", headers=h, json={"business_facts": facts}
    )
    assert patched.status_code == 200, patched.text

    ex_de = client.post(
        f"/api/v1/agents/{agent_id}/examples",
        headers=h,
        json={
            "customer_says": "Guten Tag, was kostet ein Haarschnitt?",
            "assistant_should_say": "Ein Haarschnitt kostet 25 Euro.",
            "language": "de",
            "status": "approved",
        },
    )
    assert ex_de.status_code == 201, ex_de.text
    ex_gheg = client.post(
        f"/api/v1/agents/{agent_id}/examples",
        headers=h,
        json={
            "customer_says": "Sa ke çmimin e prerjes së flokëve?",
            "assistant_should_say": "Prerja e flokëve kushton 25 euro.",
            "language": "gheg",
            "status": "approved",
        },
    )
    assert ex_gheg.status_code == 201, ex_gheg.text

    kb = client.post(
        "/api/v1/knowledge",
        headers=h,
        json={"name": f"PhaseI KB {tag}", "description": "Phase I acceptance"},
    )
    assert kb.status_code == 201, kb.text
    kb_id = kb.json()["id"]
    src = client.post(
        f"/api/v1/knowledge/{kb_id}/sources",
        headers=h,
        json={
            "source_type": "pasted_text",
            "name": f"phasei-{tag}",
            "inline_text": "Opening hours mon 09:00-18:00. Haircut costs 25 EUR.",
        },
    )
    assert src.status_code == 201, src.text
    docs_created = int(src.json().get("documents") or 0)

    # unique per run — phone numbers are unique per tenant and the tenant
    # outlives this module's tests
    phone = f"+49151{int(tag[:8], 16) % 10**8:08d}"
    contact = client.post(
        "/api/v1/contacts",
        headers=h,
        json={
            "first_name": "Phase",
            "last_name": f"I{tag}",
            "phone": phone,
            "language": "de",
        },
    )
    assert contact.status_code == 201, contact.text

    appt = client.post(
        "/api/v1/calendar/appointments",
        headers=h,
        json={
            "start_at": _unique_slot(),
            "duration_minutes": 45,
            "service": "Haircut",
            "notes": f"Phase I {tag}",
        },
    )
    assert appt.status_code == 201, appt.text

    published = client.post(
        f"/api/v1/agents/{agent_id}/publish",
        headers=h,
        json={"label": "Phase I baseline", "changelog": "migration acceptance"},
    )
    assert published.status_code == 200, published.text

    # File channel: a knowledge file on disk (the pasted_text source covers
    # the DB channel above; this covers bytes + checksums in transit).
    file_rel = Path("knowledge") / f"phasei-{tag}.txt"
    file_abs = Path(settings.storage_local_root) / file_rel
    file_abs.parent.mkdir(parents=True, exist_ok=True)
    payload = f"phase-i file {tag}".encode()
    file_abs.write_bytes(payload)

    a_db = sqlite_path_from_url()
    assert a_db is not None
    return {
        "tag": tag,
        "agent_id": agent_id,
        "db": a_db,
        "file_rel": file_rel.as_posix(),
        "file_sha": hashlib.sha256(payload).hexdigest(),
        "docs_created": docs_created,
        "phone": phone,
        "counts_before_restore": _counts(a_db),
        "facts": facts,
    }


@pytest.fixture
async def archive(phase_a: dict[str, Any]) -> Any:
    path, manifest = create_backup(label=f"phasei-{phase_a['tag']}")
    phase_a["manifest"] = manifest
    yield path
    path.unlink(missing_ok=True)
    path.with_name(path.name + ".tmp").unlink(missing_ok=True)


@pytest.fixture
def env_b(
    archive: Path, phase_a: dict[str, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> dict[str, Any]:
    """Isolated machine B: fresh file, migrated to head, then restored into.

    The restore target and the file root are redirected via settings — env
    A's live database and storage are never in the write path.
    """
    b_root = tmp_path / "machine-b"
    b_db = b_root / "app.sqlite"
    b_files = b_root / "files"
    b_root.mkdir(parents=True, exist_ok=True)

    up = _alembic_b("upgrade", "head", db_path=b_db)
    assert up.returncode == 0, f"env B init failed:\n{up.stdout}\n{up.stderr}"

    monkeypatch.setattr(settings, "database_url", f"sqlite+aiosqlite:///{b_db.as_posix()}")
    monkeypatch.setattr(settings, "storage_local_root", str(b_files))

    # same token the API route mints (api/v1/backup.py): sha256(upload)[:32]
    preview_restore(archive)  # validates compatibility first
    token = hashlib.sha256(archive.read_bytes()).hexdigest()[:32]
    result = restore_backup(archive, confirmation=token, expected_token=token)

    return {
        "db": b_db,
        "files": b_files,
        "result": result,
        "phase_a": phase_a,
        "archive": archive,
    }


class TestMigrationAcceptance:
    async def test_env_b_receives_every_record_and_env_a_stays_untouched(
        self, env_b: dict[str, Any]
    ) -> None:
        a_db: Path = env_b["phase_a"]["db"]
        b_db: Path = env_b["db"]
        phase_a = env_b["phase_a"]

        counts_b = _counts(b_db)
        for table, n in phase_a["counts_before_restore"].items():
            assert counts_b[table] == n, f"{table}: B={counts_b[table]} A={n}"

        # env A untouched by the restore into B
        counts_a_after = _counts(a_db)
        assert counts_a_after == phase_a["counts_before_restore"], (
            "restoring into isolated B modified env A"
        )

        # agent identity + business facts (incl. i18n discount fields)
        row = _one(
            b_db,
            "SELECT name, system_prompt, business_facts, current_version_id "
            "FROM agents WHERE id = ?",
            (phase_a["agent_id"].replace("-", ""),),
        )
        assert row is not None, "agent missing in B"
        assert row[0] == f"PhaseI Agent {phase_a['tag']}"
        assert "migration acceptance agent" in row[1]
        facts = json.loads(row[2])
        assert facts["discounts"][0]["description_sq"] == "10% për studentë"
        assert facts["services"][0]["price"] == "25"
        assert row[3] is not None, "published version pointer missing in B"

        # published version snapshot carries the same facts
        vrow = _one(
            b_db,
            "SELECT config FROM agent_versions WHERE agent_id = ? "
            "ORDER BY version_number DESC LIMIT 1",
            (phase_a["agent_id"].replace("-", ""),),
        )
        assert vrow is not None
        vcfg = json.loads(vrow[0])
        assert vcfg["business_facts"]["discounts"][0]["description_de"] == "10% für Studierende"

        # approved examples (both languages) travelled
        examples = _one(
            b_db,
            "SELECT COUNT(*) FROM agent_examples WHERE agent_id = ? AND status = 'approved'",
            (phase_a["agent_id"].replace("-", ""),),
        )
        assert examples[0] == 2

        # contact + appointment records — byte-identical between A and B
        contact_sql = "SELECT phone, first_name FROM contacts WHERE last_name = ?"
        contact_b = _one(b_db, contact_sql, (f"I{phase_a['tag']}",))
        contact_a = _one(a_db, contact_sql, (f"I{phase_a['tag']}",))
        assert contact_b and contact_b[0].startswith("+49")
        assert contact_b == contact_a, "contact row differs between A and B"

        appt_sql = (
            "SELECT service, start_at, duration_minutes, notes "
            "FROM appointments WHERE notes LIKE ?"
        )
        appt_args = (f"%Phase I {phase_a['tag']}%",)
        appt_b = _one(b_db, appt_sql, appt_args)
        appt_a = _one(a_db, appt_sql, appt_args)
        assert appt_b and appt_b[0] == "Haircut" and appt_b[2] == 45
        assert appt_b == appt_a, "appointment row differs between A and B"

    async def test_knowledge_rows_and_files_survive_with_matching_checksums(
        self, env_b: dict[str, Any]
    ) -> None:
        phase_a = env_b["phase_a"]
        b_db: Path = env_b["db"]

        # DB channel: base + source + ingested documents
        kb = _one(
            b_db, "SELECT id FROM knowledge_bases WHERE name = ?",
            (f"PhaseI KB {phase_a['tag']}",),
        )
        assert kb, "knowledge base missing in B"
        src = _one(
            b_db,
            "SELECT id FROM knowledge_sources WHERE knowledge_base_id = ? AND name = ?",
            (kb[0], f"phasei-{phase_a['tag']}"),
        )
        assert src, "knowledge source missing in B"
        docs = _one(
            b_db, "SELECT COUNT(*) FROM documents WHERE source_id = ?", (src[0],)
        )
        assert docs[0] == phase_a["docs_created"], (
            f"document rows: B={docs[0]} A-created={phase_a['docs_created']}"
        )

        # File channel: bytes landed in B's storage root with the same digest
        b_file = Path(env_b["files"]) / phase_a["file_rel"]
        assert b_file.is_file(), f"knowledge file not applied to B: {b_file}"
        b_sha = hashlib.sha256(b_file.read_bytes()).hexdigest()
        assert b_sha == phase_a["file_sha"]
        assert env_b["result"]["files_applied"] >= 1

        # archive manifest recorded the same per-file checksum
        files_meta = env_b["phase_a"]["manifest"].get("files") or {}
        entry = next(
            (v for k, v in files_meta.items() if k.endswith(phase_a["file_rel"])), None
        )
        assert entry is not None, f"file missing from manifest: {list(files_meta)}"
        assert entry["sha256"] == phase_a["file_sha"]

    async def test_equivalent_business_scenarios_hold_in_b(
        self, env_b: dict[str, Any]
    ) -> None:
        """The same deterministic scenario checks, computed from B's rows."""
        phase_a = env_b["phase_a"]
        b_db: Path = env_b["db"]
        agent_hex = phase_a["agent_id"].replace("-", "")

        # Scenario 1 (A1/A3): a German price question is answerable from B —
        # approved example + exact service price + SQ discount rendering.
        ex = _one(
            b_db,
            "SELECT customer_says, assistant_should_say FROM agent_examples "
            "WHERE agent_id = ? AND status='approved' AND language='de'",
            (agent_hex,),
        )
        assert ex and "25 Euro" in ex[1]
        facts = json.loads(
            _one(b_db, "SELECT business_facts FROM agents WHERE id = ?", (agent_hex,))[0]
        )
        assert facts["services"][0]["price_qualifier"] == "exact"
        assert facts["discounts"][0]["description_sq"].startswith("10%")

        # Scenario 2 (Gheg): the gheg example is present and separate
        gheg = _one(
            b_db,
            "SELECT COUNT(*) FROM agent_examples WHERE agent_id = ? "
            "AND language='gheg' AND status='approved'",
            (agent_hex,),
        )
        assert gheg[0] == 1

        # Scenario 3 (A1 provenance): the caller's contact phone exists in B
        # and equals env A's stored value exactly (same normalization path)
        phone_sql = "SELECT phone FROM contacts WHERE phone = ?"
        a_db: Path = phase_a["db"]
        phone_b = _one(b_db, phone_sql, (phase_a["phone"],))
        phone_a = _one(a_db, phone_sql, (phase_a["phone"],))
        assert phone_b, "provenance phone missing in B"
        assert phone_b == phone_a

        # Scenario 4 (booking): identical booking state in both environments
        appt_sql = "SELECT start_at, duration_minutes FROM appointments WHERE notes LIKE ?"
        appt_args = (f"%Phase I {phase_a['tag']}%",)
        appt_b = _one(b_db, appt_sql, appt_args)
        appt_a = _one(a_db, appt_sql, appt_args)
        assert appt_b and appt_b[1] == 45
        assert appt_b == appt_a, "booking state differs between A and B"

        # Scenario 5 (knowledge): the ingested source text is queryable state
        src = _one(
            b_db,
            "SELECT name FROM knowledge_sources WHERE name = ?",
            (f"phasei-{phase_a['tag']}",),
        )
        assert src

    async def test_model_manifest_travels_for_path_removal(
        self, env_b: dict[str, Any]
    ) -> None:
        """config/model_manifest.json rides along so the owner can remap
        machine paths on machine B (docs/MODEL_RUNTIME_PROFILES.md §3)."""
        with zipfile.ZipFile(env_b["archive"]) as zf:
            assert "config/model_manifest.json" in zf.namelist()
            manifest = json.loads(zf.read("config/model_manifest.json"))

        # shape written by backup._model_manifest(): every configured
        # location the target must remap, plus the remap instruction
        assert "remap paths" in manifest.get("note", "")
        assert manifest["stt"]["model_dir"], "STT model_dir missing"
        assert manifest["tts"]["piper_voices_dir"], "Piper voices dir missing"
        base_urls = manifest["llm"]["base_urls"]
        assert {"llama_cpp", "ollama", "vllm"} <= set(base_urls)
        # machine-local values travelled — machine B replaces them per
        # docs/MODEL_RUNTIME_PROFILES.md §3 (path remapping)
        assert base_urls["llama_cpp"]

    async def test_failed_restore_leaves_target_untouched(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Corrupt archive → validation fails BEFORE any target write."""
        source, _ = create_backup(label=f"phasei-corrupt-{uuid.uuid4().hex[:6]}")
        try:
            bad = source.with_name("phasei-corrupt.zip")
            with zipfile.ZipFile(source) as zf, zipfile.ZipFile(bad, "w") as out:
                for name in zf.namelist():
                    data = zf.read(name)
                    if name == "config/model_manifest.json":
                        data = b"tampered"
                    out.writestr(name, data)

            b_root = tmp_path / "machine-b-fail"
            b_db = b_root / "app.sqlite"
            b_root.mkdir(parents=True, exist_ok=True)
            up = _alembic_b("upgrade", "head", db_path=b_db)
            assert up.returncode == 0, up.stderr

            # the target (freshly migrated, seed data included) must come
            # out of a refused restore BYTE-FOR-BYTE unchanged — stronger
            # than any single-row marker
            before_bytes = b_db.read_bytes()

            monkeypatch.setattr(
                settings, "database_url", f"sqlite+aiosqlite:///{b_db.as_posix()}"
            )
            token = hashlib.sha256(bad.read_bytes()).hexdigest()[:32]
            with pytest.raises(BackupInvalid):
                # preview validates first; if it lets a corrupt archive
                # through, restore must still refuse before any write
                preview_restore(bad)
                restore_backup(bad, confirmation=token, expected_token=token)

            assert b_db.read_bytes() == before_bytes, (
                "failed restore modified the target database"
            )
            bad.unlink(missing_ok=True)
        finally:
            source.unlink(missing_ok=True)

    async def test_cross_engine_target_is_refused_explicitly(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """A PostgreSQL target is refused with guidance — never half-restored."""
        source, _ = create_backup(label=f"phasei-pg-{uuid.uuid4().hex[:6]}")
        try:
            monkeypatch.setattr(
                settings, "database_url", "postgresql+psycopg://owner:pw@db/aica"
            )
            with pytest.raises(BackupError, match="SQLite-only"):
                restore_backup(source, confirmation="t", expected_token="t")
        finally:
            source.unlink(missing_ok=True)

    async def test_archive_validates_clean_for_the_owner_download(
        self, archive: Path, phase_a: dict[str, Any]
    ) -> None:
        """The exact artifact the owner downloads passes validation and
        records the alembic head needed by machine B."""
        manifest = validate_backup(archive)
        assert manifest["format"].startswith("aca-backup")
        assert manifest["alembic_head"]
        assert manifest["row_counts"]["agents"] >= 1
        assert any(
            v.get("sha256") == phase_a["file_sha"]
            for v in (manifest.get("files") or {}).values()
        ), "knowledge file checksum missing from validated manifest"
