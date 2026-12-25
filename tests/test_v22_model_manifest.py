"""V2.2 Checkpoint 4 — model & runtime manifest (Phase E).

Covers: configured-vs-actual availability, licence/upstream provenance from
the seeded ModelConfig catalogue, data-flow disclosure with the external-AI
gate, endpoint locality classification, explicit fallback chains (scripted
flagged as a test double), configured-vs-effective runtime profile, and the
optional checksum mode.

Probes are monkeypatched — no test ever opens a network connection, and the
one real probe test targets a closed loopback port (connection refused).
"""

from __future__ import annotations

import hashlib
import uuid
from pathlib import Path
from typing import Any

import pytest
from app.services import model_manifest as mm
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession


@pytest.fixture
async def tenant(client: Any, admin_session: dict[str, str], db_session: AsyncSession):
    from app.models.tenant import Tenant

    row = (await db_session.execute(select(Tenant).limit(1))).scalars().first()
    assert row is not None
    return row.id


async def _cleanup_rows(db: AsyncSession, *names: str) -> None:
    """Remove seeded provider rows so the shared suite DB stays pristine."""
    from app.models.provider import ProviderConfig

    rows = (
        (
            await db.execute(
                select(ProviderConfig).where(ProviderConfig.display_name.in_(names))
            )
        )
        .scalars()
        .all()
    )
    for row in rows:
        await db.delete(row)
    await db.commit()


async def _seed_llm_row(
    db: AsyncSession,
    tenant_id: Any,
    *,
    provider_type: str,
    display_name: str,
    base_url: str | None,
    is_local: bool,
    default_model: str | None = None,
    is_fallback: bool = False,
) -> None:
    from app.models.provider import ProviderConfig, ProviderKindEnum

    db.add(
        ProviderConfig(
            tenant_id=tenant_id,
            provider_type=provider_type,
            kind=ProviderKindEnum.LLM,
            display_name=display_name,
            base_url=base_url,
            is_local=is_local,
            default_model=default_model,
            is_fallback=is_fallback,
        )
    )
    await db.commit()


# --------------------------------------------------------------------------------------
# classification + probe units
# --------------------------------------------------------------------------------------


class TestClassifyAndProbe:
    def test_classify_endpoint(self) -> None:
        assert mm.classify_endpoint("http://127.0.0.1:8080/v1") == "loopback"
        assert mm.classify_endpoint("http://localhost:8080/v1") == "loopback"
        assert mm.classify_endpoint("http://192.168.1.10:8000/v1") == "private"
        assert mm.classify_endpoint("http://10.0.0.5/v1") == "private"
        assert mm.classify_endpoint("http://ollama-cpu:11434/v1") == "hostname"
        assert mm.classify_endpoint("https://api.openai.com/v1") == "public"
        assert mm.classify_endpoint(None) == "none"

    @pytest.mark.asyncio
    async def test_probe_closed_loopback_port_is_unreachable(self) -> None:
        # connection refused on a closed loopback port — no internet involved
        result = await mm.probe_endpoint("http://127.0.0.1:1", timeout_s=1.0)
        assert result["reachable"] is False
        assert result["http_status"] is None
        assert result["detail"]


# --------------------------------------------------------------------------------------
# endpoint / HTTP tests
# --------------------------------------------------------------------------------------


class TestManifestEndpoint:
    def test_requires_authentication(self, client: Any) -> None:
        resp = client.get("/api/v1/system/model-manifest")
        assert resp.status_code == 401

    def test_shape_for_owner(
        self,
        client: Any,
        admin_session: dict[str, str],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        probes: list[str] = []

        async def fake_probe(url: str, *, timeout_s: float = 2.5) -> dict[str, Any]:
            probes.append(url)
            return {"reachable": True, "http_status": 200, "latency_ms": 1.0, "detail": "stub"}

        monkeypatch.setattr(mm, "probe_endpoint", fake_probe)

        resp = client.get("/api/v1/system/model-manifest", headers=admin_session)
        assert resp.status_code == 200, resp.text
        body = resp.json()

        # top-level shape
        assert body["runtime_profile"]["configured"] in {
            "auto",
            "windows-cpu",
            "linux-cpu",
            "local-cuda",
            "remote-inference",
            "full-cloud",
        }
        assert body["runtime_profile"]["effective"] in {
            "windows-cpu",
            "linux-cpu",
            "local-cuda",
            "remote-inference",
            "full-cloud",
        }
        assert isinstance(body["authorization"]["statement"], str)
        assert "external_ai_flag" in body["authorization"]
        assert isinstance(body["entries"], list) and body["entries"]
        assert "llm" in body["fallback_chains"]
        assert isinstance(body["warnings"], list)

        by_role = {e["role"] for e in body["entries"]}
        assert {"stt", "tts", "vad"} <= by_role

        # every entry answers configured-vs-actual
        for entry in body["entries"]:
            assert "data_flow" in entry
            assert "availability" in entry
            assert entry["data_flow"] in {"local", "remote-authorized", "remote-blocked"}

        # provenance: whisper entry carries licence + upstream
        stt = next(e for e in body["entries"] if e["role"] == "stt" and e["route"] == "settings.stt_model")
        assert stt["upstream"] and "whisper" in stt["upstream"].lower()
        assert stt["license"] and "MIT" in stt["license"]
        assert stt["availability"]["files_present"] in (True, False)

        # no probes were needed for file-backed entries; endpoint rows may probe
        assert all(isinstance(p, str) for p in probes)

    @pytest.mark.asyncio
    async def test_local_llm_row_probed_and_reported_local(
        self,
        client: Any,
        admin_session: dict[str, str],
        db_session: AsyncSession,
        tenant: Any,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        probes: list[str] = []

        async def fake_probe(url: str, *, timeout_s: float = 2.5) -> dict[str, Any]:
            probes.append(url)
            return {"reachable": True, "http_status": 200, "latency_ms": 2.0, "detail": "stub"}

        monkeypatch.setattr(mm, "probe_endpoint", fake_probe)
        await _seed_llm_row(
            db_session,
            tenant,
            provider_type="llamacpp",
            display_name="local-llm",
            base_url="http://127.0.0.1:8080/v1",
            is_local=True,
            default_model="qwen3-1.7b",
        )

        try:
            resp = client.get("/api/v1/system/model-manifest", headers=admin_session)
            assert resp.status_code == 200, resp.text
            entry = next(e for e in resp.json()["entries"] if e["route"] == "local-llm")
            assert entry["data_flow"] == "local"
            assert entry["location_class"] == "loopback"
            assert entry["availability"]["reachable"] is True
            assert "127.0.0.1:8080" in probes[0]
            # provenance for the local default model
            assert entry["upstream"] and "Qwen" in entry["upstream"]
            assert entry["quantization"]
            assert entry["commercial_allowed"] is True
        finally:
            await _cleanup_rows(db_session, "local-llm")

    @pytest.mark.asyncio
    async def test_external_row_blocked_when_flag_off(
        self,
        client: Any,
        admin_session: dict[str, str],
        db_session: AsyncSession,
        tenant: Any,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        async def forbidden_probe(url: str, *, timeout_s: float = 2.5) -> dict[str, Any]:
            raise AssertionError("a blocked endpoint must never be probed")

        monkeypatch.setattr(mm, "probe_endpoint", forbidden_probe)
        await _seed_llm_row(
            db_session,
            tenant,
            provider_type="openai",
            display_name="cloud-llm",
            base_url="https://api.openai.com/v1",
            is_local=False,
            default_model="gpt-4o-mini",
        )

        try:
            resp = client.get("/api/v1/system/model-manifest", headers=admin_session)
            assert resp.status_code == 200, resp.text
            body = resp.json()
            entry = next(e for e in body["entries"] if e["route"] == "cloud-llm")
            assert entry["data_flow"] == "remote-blocked"
            assert entry["availability"]["reachable"] is None
            assert "feature flag is OFF" in entry["availability"]["detail"]
            assert body["authorization"]["external_ai_flag"] is False
            assert "BLOCKED" in body["authorization"]["statement"]
        finally:
            await _cleanup_rows(db_session, "cloud-llm")

    @pytest.mark.asyncio
    async def test_external_row_authorized_when_flag_on(
        self,
        client: Any,
        admin_session: dict[str, str],
        db_session: AsyncSession,
        tenant: Any,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        async def fake_probe(url: str, *, timeout_s: float = 2.5) -> dict[str, Any]:
            return {"reachable": True, "http_status": 200, "latency_ms": 3.0, "detail": "stub"}

        monkeypatch.setattr(mm, "probe_endpoint", fake_probe)

        from app.models.tenant import FeatureFlag

        # The seed already owns exactly one global external_ai row — flip it,
        # never insert a second (is_enabled() is one_or_none by contract).
        flag = (
            await db_session.execute(
                select(FeatureFlag).where(
                    FeatureFlag.key == "external_ai", FeatureFlag.tenant_id.is_(None)
                )
            )
        ).scalars().first()
        assert flag is not None, "seeded global external_ai flag must exist"
        original = bool(flag.enabled)
        flag.enabled = True
        await db_session.commit()

        await _seed_llm_row(
            db_session,
            tenant,
            provider_type="deepseek",
            display_name="deepseek-remote",
            base_url="https://api.deepseek.com/v1",
            is_local=False,
            default_model="deepseek-chat",
        )

        try:
            resp = client.get("/api/v1/system/model-manifest", headers=admin_session)
            assert resp.status_code == 200, resp.text
            body = resp.json()
            entry = next(e for e in body["entries"] if e["route"] == "deepseek-remote")
            assert entry["data_flow"] == "remote-authorized"
            assert entry["availability"]["reachable"] is True
            assert body["authorization"]["external_ai_flag"] is True
            assert "AUTHORIZED" in body["authorization"]["statement"]
        finally:
            # restore the seeded global flag and remove the row under test
            from app.models.tenant import FeatureFlag as FF

            for row in (
                (
                    await db_session.execute(
                        select(FF).where(
                            FF.key == "external_ai", FF.tenant_id.is_(None)
                        )
                    )
                )
                .scalars()
                .all()
            ):
                row.enabled = original
            await db_session.commit()
            await _cleanup_rows(db_session, "deepseek-remote")

    @pytest.mark.asyncio
    async def test_misdeclared_public_local_row_is_reported_remote(
        self,
        client: Any,
        admin_session: dict[str, str],
        db_session: AsyncSession,
        tenant: Any,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        async def forbidden_probe(url: str, *, timeout_s: float = 2.5) -> dict[str, Any]:
            raise AssertionError("a misdeclared public row must not be probed while blocked")

        monkeypatch.setattr(mm, "probe_endpoint", forbidden_probe)
        # seed directly: the write path refuses to save this shape (Phase 2 policy)
        await _seed_llm_row(
            db_session,
            tenant,
            provider_type="openai_compatible",
            display_name="legacy-misdeclared",
            base_url="https://models.example.com/v1",
            is_local=True,  # the lie
            default_model="some-model",
        )

        try:
            resp = client.get("/api/v1/system/model-manifest", headers=admin_session)
            assert resp.status_code == 200, resp.text
            body = resp.json()
            entry = next(e for e in body["entries"] if e["route"] == "legacy-misdeclared")
            assert entry["data_flow"] == "remote-blocked"
            assert entry["is_local_declared"] is False
            assert any("declared local" in w for w in body["warnings"])
        finally:
            await _cleanup_rows(db_session, "legacy-misdeclared")


# --------------------------------------------------------------------------------------
# fallback chains + runtime profile
# --------------------------------------------------------------------------------------


class TestChainsAndProfile:
    def test_scripted_fallback_is_flagged(
        self, client: Any, admin_session: dict[str, str]
    ) -> None:
        resp = client.get("/api/v1/system/model-manifest", headers=admin_session)
        assert resp.status_code == 200, resp.text
        body = resp.json()
        llm_chain = body["fallback_chains"]["llm"]
        # the scripted stand-in must be LAST and marked is_fallback
        assert llm_chain[-1]["route"] == "scripted"
        assert llm_chain[-1]["is_fallback"] is True
        assert any("scripted stand-in" in w for w in body["warnings"])

    def test_effective_profile_derived_when_auto(
        self, client: Any, admin_session: dict[str, str], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from app.core.config import settings

        monkeypatch.setattr(settings, "runtime_profile", "auto", raising=False)
        resp = client.get("/api/v1/system/model-manifest", headers=admin_session)
        body = resp.json()
        assert body["runtime_profile"]["configured"] == "auto"
        assert body["runtime_profile"]["effective"] in {
            "windows-cpu",
            "linux-cpu",
            "local-cuda",
            "remote-inference",
            "full-cloud",
        }

    def test_profile_mismatch_warns(
        self, client: Any, admin_session: dict[str, str], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from app.core.config import settings

        monkeypatch.setattr(settings, "runtime_profile", "full-cloud", raising=False)
        resp = client.get("/api/v1/system/model-manifest", headers=admin_session)
        body = resp.json()
        assert body["runtime_profile"]["configured"] == "full-cloud"
        if body["runtime_profile"]["effective"] != "full-cloud":
            assert any("does not match" in w for w in body["warnings"])


# --------------------------------------------------------------------------------------
# files + checksums
# --------------------------------------------------------------------------------------


class TestFileModels:
    @pytest.mark.asyncio
    async def test_piper_voices_availability_and_checksum(
        self,
        client: Any,
        admin_session: dict[str, str],
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from app.core.config import settings

        voices = tmp_path / "voices"
        (voices / "de_DE").mkdir(parents=True)
        payload = b"fake-onnx-bytes"
        (voices / "de_DE" / "voice.onnx").write_bytes(payload)
        monkeypatch.setattr(settings, "piper_voices_dir", voices, raising=False)

        # without checksums: existence only
        resp = client.get("/api/v1/system/model-manifest", headers=admin_session)
        tts = next(e for e in resp.json()["entries"] if e["route"] == "settings.tts_engine")
        assert tts["availability"]["files_present"] is True

        # with checksums: sha256 of the voice file
        resp = client.get(
            "/api/v1/system/model-manifest?checksums=true", headers=admin_session
        )
        tts = next(e for e in resp.json()["entries"] if e["route"] == "settings.tts_engine")
        digest = tts["voices_dir"]["sha256"]["voice.onnx"]
        assert digest == hashlib.sha256(payload).hexdigest()

    @pytest.mark.asyncio
    async def test_missing_voice_dir_reports_absent(
        self,
        client: Any,
        admin_session: dict[str, str],
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from app.core.config import settings

        monkeypatch.setattr(
            settings, "piper_voices_dir", tmp_path / "nope", raising=False
        )
        resp = client.get("/api/v1/system/model-manifest", headers=admin_session)
        tts = next(e for e in resp.json()["entries"] if e["route"] == "settings.tts_engine")
        assert tts["availability"]["files_present"] is False
        assert "nothing is downloaded" in tts["availability"]["detail"]


class TestSttConfiguredPath:
    """Audit C4-B — STT ``files_present`` must inspect the CONFIGURED
    faster-whisper reference (provider row ``extra.model_size`` / path),
    not only guess well-known cache locations.

    Five states: configured dir with payload · configured dir without
    payload (authoritative even when a fallback copy exists) · logical name
    resolved against the model dir · logical name with nothing installed ·
    no provider row falling back to ``settings.stt_model``.
    """

    async def _seed_stt_row(
        self, db: AsyncSession, tenant_id: Any, *, model_size: str, name: str
    ) -> None:
        from app.models.provider import ProviderConfig, ProviderKindEnum

        db.add(
            ProviderConfig(
                tenant_id=tenant_id,
                provider_type="faster_whisper",
                kind=ProviderKindEnum.STT,
                display_name=name,
                base_url=None,
                is_local=True,
                default_model="whisper",
                extra={"model_size": model_size},
            )
        )
        await db.commit()

    async def _stt_entry(self, client: Any, admin_session: dict[str, str]) -> dict:
        resp = client.get("/api/v1/system/model-manifest", headers=admin_session)
        assert resp.status_code == 200, resp.text
        return next(
            e
            for e in resp.json()["entries"]
            if e["role"] == "stt" and e["route"] == "settings.stt_model"
        )

    @pytest.mark.asyncio
    async def test_configured_path_with_payload_is_present(
        self,
        client: Any,
        admin_session: dict[str, str],
        db_session: AsyncSession,
        tenant: Any,
        tmp_path: Path,
    ) -> None:
        model_dir = tmp_path / "fw-configured"
        model_dir.mkdir()
        (model_dir / "model.bin").write_bytes(b"weights")
        name = f"fw-path-ok-{uuid.uuid4().hex[:6]}"
        await self._seed_stt_row(
            db_session, tenant, model_size=str(model_dir), name=name
        )
        try:
            stt = await self._stt_entry(client, admin_session)
            assert stt["availability"]["files_present"] is True
            assert stt["configured_reference"] == str(model_dir)
            assert stt["configured_reference_source"] == "provider_row"
            assert "model.bin" in stt["availability"]["detail"]
        finally:
            await _cleanup_rows(db_session, name)

    @pytest.mark.asyncio
    async def test_configured_path_without_payload_is_absent_authoritatively(
        self,
        client: Any,
        admin_session: dict[str, str],
        db_session: AsyncSession,
        tenant: Any,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """The configured directory wins even when a fallback copy exists
        elsewhere — the runtime would load the configured path, so an empty
        one is NOT 'present'."""
        empty = tmp_path / "fw-empty"
        empty.mkdir()
        # a perfectly good fallback in the settings model dir
        fallback = tmp_path / "models" / "faster-whisper-small"
        fallback.mkdir(parents=True)
        (fallback / "model.bin").write_bytes(b"weights")
        monkeypatch.setattr(
            "app.core.config.settings.model_dir", tmp_path / "models", raising=False
        )
        monkeypatch.setenv("HF_HOME", str(tmp_path / "no-hf"))
        name = f"fw-path-empty-{uuid.uuid4().hex[:6]}"
        await self._seed_stt_row(
            db_session, tenant, model_size=str(empty), name=name
        )
        try:
            stt = await self._stt_entry(client, admin_session)
            assert stt["availability"]["files_present"] is False, (
                "an empty configured path must not be reported as present "
                "just because another copy exists"
            )
            assert "missing or has no model.bin" in stt["availability"]["detail"]
        finally:
            await _cleanup_rows(db_session, name)

    @pytest.mark.asyncio
    async def test_logical_name_resolves_against_model_dir(
        self,
        client: Any,
        admin_session: dict[str, str],
        db_session: AsyncSession,
        tenant: Any,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setenv("HF_HOME", str(tmp_path / "no-hf"))
        models = tmp_path / "models"
        (models / "faster-whisper-base").mkdir(parents=True)
        (models / "faster-whisper-base" / "model.bin").write_bytes(b"weights")
        monkeypatch.setattr(
            "app.core.config.settings.model_dir", models, raising=False
        )
        name = f"fw-logical-{uuid.uuid4().hex[:6]}"
        await self._seed_stt_row(db_session, tenant, model_size="base", name=name)
        try:
            stt = await self._stt_entry(client, admin_session)
            assert stt["availability"]["files_present"] is True
            assert stt["configured_reference"] == "base"
        finally:
            await _cleanup_rows(db_session, name)

    @pytest.mark.asyncio
    async def test_logical_name_with_nothing_installed_is_absent(
        self,
        client: Any,
        admin_session: dict[str, str],
        db_session: AsyncSession,
        tenant: Any,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setenv("HF_HOME", str(tmp_path / "no-hf"))
        monkeypatch.setattr(
            "app.core.config.settings.model_dir", tmp_path / "empty-models", raising=False
        )
        name = f"fw-none-{uuid.uuid4().hex[:6]}"
        await self._seed_stt_row(db_session, tenant, model_size="large", name=name)
        try:
            stt = await self._stt_entry(client, admin_session)
            assert stt["availability"]["files_present"] is False
        finally:
            await _cleanup_rows(db_session, name)

    @pytest.mark.asyncio
    async def test_no_provider_row_falls_back_to_settings(
        self,
        client: Any,
        admin_session: dict[str, str],
        db_session: AsyncSession,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """No faster_whisper row → the settings default is inspected, and
        with no files anywhere the answer is honestly False."""
        from app.models.provider import ProviderConfig
        from sqlalchemy import delete, select

        rows = (
            (
                await db_session.execute(
                    select(ProviderConfig).where(
                        ProviderConfig.provider_type == "faster_whisper"
                    )
                )
            )
            .scalars()
            .all()
        )
        names = [r.display_name for r in rows]
        await db_session.execute(
            delete(ProviderConfig).where(
                ProviderConfig.provider_type == "faster_whisper"
            )
        )
        await db_session.commit()
        monkeypatch.setenv("HF_HOME", str(tmp_path / "no-hf"))
        monkeypatch.setattr(
            "app.core.config.settings.model_dir", tmp_path / "empty-models", raising=False
        )
        try:
            stt = await self._stt_entry(client, admin_session)
            assert stt["configured_reference_source"] == "settings.stt_model"
            assert stt["availability"]["files_present"] is False
        finally:
            for name in names:
                await _cleanup_rows(db_session, name)
