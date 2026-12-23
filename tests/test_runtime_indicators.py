"""V2 review round 2 — runtime model/voice indicators must be truthful.

The rule these tests defend: a saved configuration is never reported as a
loaded model, a running process is never reported as a working voice, and a
stand-in is never reported as a real model. Requested vs actual, verified
vs configured, fallback vs primary — each distinction has to survive contact
with the UI's data source.
"""

from __future__ import annotations

import sys
import uuid
from pathlib import Path
from typing import Any

from app.models.agent import Agent
from app.models.provider import ProviderConfig
from sqlalchemy import select


def _items_by_key(body: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {item["key"]: item for item in body.get("items", [])}


async def _insert_provider(db: Any, tenant_id: str, **kw: Any) -> uuid.UUID:
    row = ProviderConfig(
        tenant_id=uuid.UUID(tenant_id),
        display_name=kw.pop("display_name"),
        provider_type=kw.pop("provider_type"),
        kind=kw.pop("kind"),
        **kw,
    )
    db.add(row)
    await db.commit()
    return row.id


class TestReadinessTruthfulness:
    async def test_configured_but_unverified_llm_is_not_ready(
        self, client: Any, admin_session: dict, db_session: Any, tenant_id: str
    ) -> None:
        # Make the tenant deterministic: no llm row may claim verification.
        rows = (
            (
                await db_session.execute(
                    select(ProviderConfig).where(
                        ProviderConfig.tenant_id == uuid.UUID(tenant_id),
                        ProviderConfig.kind == "llm",
                        ProviderConfig.deleted_at.is_(None),
                    )
                )
            )
            .scalars()
            .all()
        )
        for row in rows:
            row.last_inference = {}
        await _insert_provider(
            db_session,
            tenant_id,
            display_name=f"unverified-{uuid.uuid4().hex[:6]}",
            provider_type="ollama",
            kind="llm",
            enabled=True,
            is_local=True,
            default_model="requested-model",
            base_url="http://127.0.0.1:11434/v1",
        )
        try:
            res = client.get("/api/v1/voice/readiness", headers=admin_session)
            assert res.status_code == 200, res.text
            llm = _items_by_key(res.json())["llm"]
            # A saved provider WITHOUT a genuine inference test must not read as ready.
            assert llm["status"] == "not_tested"
            assert "has not been verified" in llm["detail"]
            assert "real inference verified" not in llm["detail"]
        finally:
            await _cleanup_named(db_session, tenant_id, "unverified-")

    async def test_verified_llm_reports_ready_and_names_the_model(
        self, client: Any, admin_session: dict, db_session: Any, tenant_id: str
    ) -> None:
        await _insert_provider(
            db_session,
            tenant_id,
            display_name=f"verified-{uuid.uuid4().hex[:6]}",
            provider_type="ollama",
            kind="llm",
            enabled=True,
            is_local=True,
            default_model="verified-model",
            base_url="http://127.0.0.1:11434/v1",
            last_inference={"ok": True},
        )
        try:
            res = client.get("/api/v1/voice/readiness", headers=admin_session)
            llm = _items_by_key(res.json())["llm"]
            assert llm["status"] == "ready"
            assert "real inference verified" in llm["detail"]
            assert "verified-model" in llm["detail"]
        finally:
            await _cleanup_named(db_session, tenant_id, "verified-")

    async def test_missing_stt_and_tts_report_missing_with_actions(
        self, client: Any, admin_session: dict, db_session: Any, tenant_id: str
    ) -> None:
        rows = (
            (
                await db_session.execute(
                    select(ProviderConfig).where(
                        ProviderConfig.tenant_id == uuid.UUID(tenant_id),
                        ProviderConfig.kind.in_(("stt", "tts")),
                        ProviderConfig.deleted_at.is_(None),
                        ProviderConfig.enabled.is_(True),
                    )
                )
            )
            .scalars()
            .all()
        )
        disabled = [(row.id, row.kind) for row in rows]
        for row in rows:
            row.enabled = False
        await db_session.commit()
        try:
            res = client.get("/api/v1/voice/readiness", headers=admin_session)
            items = _items_by_key(res.json())
            assert items["stt_engine"]["status"] == "missing"
            assert items["stt_engine"]["action"]
            assert items["tts_engine"]["status"] == "missing"
            assert items["tts_engine"]["action"]
        finally:
            for row_id, _kind in disabled:
                row = await db_session.get(ProviderConfig, row_id)
                if row is not None:
                    row.enabled = True
            await db_session.commit()

    async def test_piper_worker_legacy_mode_is_disclosed(
        self,
        client: Any,
        admin_session: dict,
        db_session: Any,
        tenant_id: str,
        tmp_path: Path,
        monkeypatch: Any,
    ) -> None:
        from app.core.config import settings

        monkeypatch.setattr(settings, "piper_tts_mode", "legacy")
        await _insert_provider(
            db_session,
            tenant_id,
            display_name=f"piper-{uuid.uuid4().hex[:6]}",
            provider_type="piper",
            kind="tts",
            enabled=True,
            is_local=True,
            extra={"executable": sys.executable, "voices_dir": str(tmp_path)},
        )
        try:
            res = client.get("/api/v1/voice/readiness", headers=admin_session)
            worker = _items_by_key(res.json())["tts_worker"]
            assert "mode=legacy" in worker["detail"]
            assert "rollback" in worker["detail"]
        finally:
            await _cleanup_named(db_session, tenant_id, "piper-")

    async def test_piper_worker_not_ready_without_real_synthesis(
        self,
        client: Any,
        admin_session: dict,
        db_session: Any,
        tenant_id: str,
        tmp_path: Path,
        monkeypatch: Any,
    ) -> None:
        from provider_sdk.builtin import piper_worker

        monkeypatch.setattr(
            piper_worker,
            "get_piper_worker_manager",
            lambda: type(
                "M",
                (),
                {
                    "snapshot": staticmethod(
                        lambda: {
                            "state": "idle",
                            "voice": "",
                            "restarts": 0,
                            "queue_depth": 0,
                            "queue_max": 4,
                            "last_error": "",
                        }
                    )
                },
            )(),
        )
        await _insert_provider(
            db_session,
            tenant_id,
            display_name=f"piper-{uuid.uuid4().hex[:6]}",
            provider_type="piper",
            kind="tts",
            enabled=True,
            is_local=True,
            extra={"executable": sys.executable, "voices_dir": str(tmp_path)},
        )
        try:
            res = client.get("/api/v1/voice/readiness", headers=admin_session)
            worker = _items_by_key(res.json())["tts_worker"]
            # A merely-running process must NEVER read as ready.
            assert worker["status"] == "not_tested"
            assert "no completed synthesis yet" in worker["detail"]
            assert "not a running process" in worker["detail"]
        finally:
            await _cleanup_named(db_session, tenant_id, "piper-")

    async def test_piper_worker_failed_state_surfaces_the_error(
        self,
        client: Any,
        admin_session: dict,
        db_session: Any,
        tenant_id: str,
        tmp_path: Path,
        monkeypatch: Any,
    ) -> None:
        from provider_sdk.builtin import piper_worker

        monkeypatch.setattr(
            piper_worker,
            "get_piper_worker_manager",
            lambda: type(
                "M",
                (),
                {
                    "snapshot": staticmethod(
                        lambda: {
                            "state": "failed",
                            "voice": "de_DE-x",
                            "restarts": 3,
                            "queue_depth": 0,
                            "queue_max": 4,
                            "last_error": "voice file missing",
                        }
                    )
                },
            )(),
        )
        await _insert_provider(
            db_session,
            tenant_id,
            display_name=f"piper-{uuid.uuid4().hex[:6]}",
            provider_type="piper",
            kind="tts",
            enabled=True,
            is_local=True,
            extra={"executable": sys.executable, "voices_dir": str(tmp_path)},
        )
        try:
            res = client.get("/api/v1/voice/readiness", headers=admin_session)
            worker = _items_by_key(res.json())["tts_worker"]
            assert worker["status"] == "failed"
            assert "state=failed" in worker["detail"]
            assert "voice file missing" in worker["detail"]
        finally:
            await _cleanup_named(db_session, tenant_id, "piper-")

    async def test_saved_voice_id_that_is_not_installed_reports_not_installed(
        self,
        client: Any,
        admin_session: dict,
        db_session: Any,
        tenant_id: str,
        agent_id: str,
        tmp_path: Path,
        monkeypatch: Any,
    ) -> None:
        _write_voice(tmp_path, "de_DE-kerstin-low")
        await _insert_provider(
            db_session,
            tenant_id,
            display_name=f"piper-{uuid.uuid4().hex[:6]}",
            provider_type="piper",
            kind="tts",
            enabled=True,
            is_local=True,
            extra={"executable": sys.executable, "voices_dir": str(tmp_path)},
        )
        agent = await db_session.get(Agent, uuid.UUID(agent_id))
        assert agent is not None
        previous_voice = agent.voice_id
        agent.voice_id = "ghost-voice-not-installed"
        await db_session.commit()
        try:
            res = client.get(
                "/api/v1/voice/readiness",
                params={"agent_id": agent_id},
                headers=admin_session,
            )
            voice = _items_by_key(res.json())["tts_voice"]
            assert voice["status"] == "not_installed"
            assert "ghost-voice-not-installed" in voice["detail"]
        finally:
            agent.voice_id = previous_voice
            await db_session.commit()
            await _cleanup_named(db_session, tenant_id, "piper-")

    async def test_language_coverage_gap_names_the_missing_language(
        self,
        client: Any,
        admin_session: dict,
        db_session: Any,
        tenant_id: str,
        agent_id: str,
        tmp_path: Path,
    ) -> None:
        _write_voice(tmp_path, "de_DE-kerstin-low")
        await _insert_provider(
            db_session,
            tenant_id,
            display_name=f"piper-{uuid.uuid4().hex[:6]}",
            provider_type="piper",
            kind="tts",
            enabled=True,
            is_local=True,
            extra={"executable": sys.executable, "voices_dir": str(tmp_path)},
        )
        agent = await db_session.get(Agent, uuid.UUID(agent_id))
        assert agent is not None
        previous_langs = list(agent.supported_languages or [])
        agent.supported_languages = ["de", "en"]
        await db_session.commit()
        try:
            res = client.get(
                "/api/v1/voice/readiness",
                params={"agent_id": agent_id},
                headers=admin_session,
            )
            coverage = _items_by_key(res.json())["voice_language"]
            assert coverage["status"] == "not_installed"
            assert "en" in coverage["detail"]
            assert "No installed voice speaks" in coverage["detail"]
        finally:
            agent.supported_languages = previous_langs
            await db_session.commit()
            await _cleanup_named(db_session, tenant_id, "piper-")


class TestProviderTestTruthfulness:
    def test_stand_in_provider_test_is_labelled(
        self, client: Any, admin_session: dict
    ) -> None:
        created = client.post(
            "/api/v1/providers",
            json={
                "display_name": f"stand-in-{uuid.uuid4().hex[:6]}",
                "kind": "llm",
                "provider_type": "scripted",
                "base_url": "",
                "is_local": True,
                "default_model": "requested-stand-in",
            },
            headers=admin_session,
        )
        assert created.status_code in (200, 201), created.text
        provider_id = created.json()["id"]
        try:
            res = client.post(
                f"/api/v1/providers/{provider_id}/test", headers=admin_session
            )
            assert res.status_code == 200, res.text
            body = res.json()
            # Never pretend a stand-in reached a real model.
            assert "SIMULATED STAND-IN" in body["detail"]
            # `model` / `requested_model` are the REQUESTED model from
            # configuration, not a loaded artefact — the loaded truth lives in
            # `detail` (and in GET /models discovery for OpenAI-compatible runtimes).
            assert body["model"] == "requested-stand-in"
            assert body["requested_model"] == "requested-stand-in"
        finally:
            client.delete(f"/api/v1/providers/{provider_id}", headers=admin_session)

    async def test_external_provider_test_never_calls_out(
        self, client: Any, admin_session: dict, db_session: Any, tenant_id: str
    ) -> None:
        row_id = await _insert_provider(
            db_session,
            tenant_id,
            display_name=f"external-{uuid.uuid4().hex[:6]}",
            provider_type="openai",
            kind="llm",
            enabled=True,
            is_local=False,
            default_model="gpt-x",
            base_url="https://api.example.invalid/v1",
        )
        try:
            res = client.post(
                f"/api/v1/providers/{row_id}/test", headers=admin_session
            )
            assert res.status_code == 200, res.text
            body = res.json()
            assert body["ok"] is False
            assert "external AI is disabled" in body["detail"]
            assert "was not called" in body["detail"]
        finally:
            await _cleanup_by_id(db_session, row_id)


async def _cleanup_named(db: Any, tenant_id: str, prefix: str) -> None:
    rows = (
        (
            await db.execute(
                select(ProviderConfig).where(
                    ProviderConfig.tenant_id == uuid.UUID(tenant_id),
                    ProviderConfig.display_name.startswith(prefix),
                    ProviderConfig.deleted_at.is_(None),
                )
            )
        )
        .scalars()
        .all()
    )
    for row in rows:
        await db.delete(row)
    await db.commit()


async def _cleanup_by_id(db: Any, row_id: uuid.UUID) -> None:
    row = await db.get(ProviderConfig, row_id)
    if row is not None:
        await db.delete(row)
        await db.commit()


def _write_voice(voices_dir: Path, stem: str) -> None:
    onnx = voices_dir / f"{stem}.onnx"
    onnx.write_bytes(b"fake-onnx")
    (voices_dir / f"{stem}.onnx.json").write_text(
        '{"audio": {"sample_rate": 22050}, "dataset": "synthetic-test"}',
        encoding="utf-8",
    )
