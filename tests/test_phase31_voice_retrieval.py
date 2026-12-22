"""Phase 3.1 — merge fixes: shared knowledge retrieval + voice language validation.

Simulated tests (fake STT/TTS/LLM engines, real database): they prove the wiring,
tenant isolation, freshness and the refusal of silent cross-language voice fallback —
NOT speech quality. Real-model evidence lives in docs/PHASE_3_1_ACCEPTANCE.md.
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from typing import Any

import pytest
from app.services.retrieval import DbRetriever
from app.voice.runtime import VoiceNotReady, _resolve_voice, prepare_voice_session
from app.voice.tickets import VoiceTicket
from provider_sdk import ProviderKind

# --------------------------------------------------------------------------------------
# Fakes for prepare_voice_session (engines only — the DB/retrieval side is real)
# --------------------------------------------------------------------------------------


class _FakeSTT:
    name = "fake-stt"

    def info(self) -> Any:
        return SimpleNamespace(name=self.name, description="fake")

    async def transcribe_segment(self, pcm: bytes, **kwargs: Any) -> Any:
        return SimpleNamespace(text="Hallo", language="de", confidence=0.9)


class _FakeLLM:
    name = "fake-llm"

    def info(self) -> Any:
        return SimpleNamespace(name=self.name, description="fake", default_model="fake-model")


class _FakeTTS:
    name = "fake-tts"

    def info(self) -> Any:
        return SimpleNamespace(name=self.name, description="fake")

    async def list_voices(self, language: str | None = None) -> list[Any]:
        voices = [
            SimpleNamespace(id="en_US-amy-medium", language="en"),
            SimpleNamespace(id="de_DE-thorsten-medium", language="de"),
            SimpleNamespace(id="sq_AL-edon-medium", language="sq"),
        ]
        if language:
            return [v for v in voices if v.language == language]
        return voices

    async def synthesize_stream(self, request: Any) -> Any:  # pragma: no cover - unused
        yield SimpleNamespace(data=b"\x00\x00" * 80, sample_rate=22050)


class _FakeRouter:
    def chain(self, kind: ProviderKind) -> list[Any]:
        if kind == ProviderKind.STT:
            return [_FakeSTT()]
        if kind == ProviderKind.TTS:
            return [_FakeTTS()]
        if kind == ProviderKind.LLM:
            return [_FakeLLM()]
        return []


@pytest.fixture()
def fake_voice_engines(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _fake_build(db: Any, tenant_id: Any, *, include_scripted: bool = False) -> Any:
        return SimpleNamespace(router=_FakeRouter())

    import app.voice.runtime as runtime_module

    monkeypatch.setattr(runtime_module, "build_router_for_tenant", _fake_build)


def _ticket(agent_id: str, tenant_id: str, **kwargs: Any) -> VoiceTicket:
    return VoiceTicket(
        ticket="test-ticket",
        user_id=uuid.uuid4(),
        tenant_id=uuid.UUID(tenant_id),
        permissions=frozenset({"*"}),
        agent_id=uuid.UUID(agent_id),
        **kwargs,
    )


@pytest.fixture(autouse=True)
def _clear_knowledge_bindings(client: Any, admin_session: dict[str, str], agent_id: str):
    """The agent fixture is session-scoped: never leak bindings into other files."""
    yield
    client.put(
        f"/api/v1/agents/{agent_id}/knowledge-bases",
        headers=admin_session,
        json={"knowledge_base_ids": []},
    )


def _ingest(client: Any, headers: dict[str, str], text: str) -> str:
    """Create a knowledge base with one pasted-text source; return the base id."""
    created = client.post(
        "/api/v1/knowledge",
        headers=headers,
        json={"name": f"kb-{uuid.uuid4().hex[:6]}", "language": "de"},
    )
    assert created.status_code == 201, created.text
    base_id = created.json()["id"]
    ingested = client.post(
        f"/api/v1/knowledge/{base_id}/sources",
        headers=headers,
        json={
            "source_type": "pasted_text",
            "name": "preise",
            "inline_text": text,
        },
    )
    assert ingested.status_code == 201, ingested.text
    return base_id


# --------------------------------------------------------------------------------------
# Merge fix #1 — the voice path receives the same DB-backed knowledge as text
# --------------------------------------------------------------------------------------


class TestVoiceKnowledgeRetrieval:
    async def test_voice_session_retrieves_bound_knowledge(
        self,
        client: Any,
        admin_session: dict[str, str],
        agent_id: str,
        tenant_id: str,
        db_session: Any,
        fake_voice_engines: None,
    ) -> None:
        base_id = _ingest(
            client, admin_session, "Der Preis für eine Dauerwelle beträgt 89 EUR."
        )
        bound = client.put(
            f"/api/v1/agents/{agent_id}/knowledge-bases",
            headers=admin_session,
            json={"knowledge_base_ids": [base_id]},
        )
        assert bound.status_code == 200, bound.text

        prepared = await prepare_voice_session(db_session, _ticket(agent_id, tenant_id))
        retriever = prepared.session.retriever
        assert isinstance(retriever, DbRetriever), "voice must use the shared DB retriever"

        hits = await retriever.retrieve(
            "Was kostet eine Dauerwelle?", tenant_id=tenant_id, agent_id=agent_id, top_k=5
        )
        assert hits, "voice retrieval returned no knowledge for a bound, ingested base"
        assert any("89" in h.text for h in hits), [h.text for h in hits]

    async def test_voice_retrieval_is_tenant_scoped(
        self,
        client: Any,
        admin_session: dict[str, str],
        second_tenant: dict[str, Any],
        agent_id: str,
        tenant_id: str,
        db_session: Any,
        fake_voice_engines: None,
    ) -> None:
        # A knowledge base of ANOTHER tenant, with a distinctive fact.
        foreign_base = _ingest(
            client, second_tenant["headers"], "Geheimnis: der Rabattcode ist BLAU-77."
        )
        own_base = _ingest(client, admin_session, "Die Dauerwelle kostet 89 EUR.")
        client.put(
            f"/api/v1/agents/{agent_id}/knowledge-bases",
            headers=admin_session,
            json={"knowledge_base_ids": [own_base]},
        )
        # Even a direct retriever row pointing at the foreign base must not leak:
        # knowledge.search filters by tenant_id regardless of the base id.
        leak = DbRetriever(db_session, tenant_id, [uuid.UUID(foreign_base)])
        foreign_hits = await leak.retrieve(
            "Rabattcode", tenant_id=tenant_id, agent_id=agent_id, top_k=5
        )
        assert foreign_hits == [], [h.text for h in foreign_hits]

        prepared = await prepare_voice_session(db_session, _ticket(agent_id, tenant_id))
        hits = await prepared.session.retriever.retrieve(
            "Rabattcode BLAU", tenant_id=tenant_id, agent_id=agent_id, top_k=5
        )
        assert all("BLAU-77" not in h.text for h in hits)

    async def test_voice_retrieval_empty_without_binding(
        self,
        client: Any,
        admin_session: dict[str, str],
        agent_id: str,
        tenant_id: str,
        db_session: Any,
        fake_voice_engines: None,
    ) -> None:
        _ingest(client, admin_session, "Nur ein Wissen-Eintrag ohne Bindung.")
        client.put(
            f"/api/v1/agents/{agent_id}/knowledge-bases",
            headers=admin_session,
            json={"knowledge_base_ids": []},
        )
        prepared = await prepare_voice_session(db_session, _ticket(agent_id, tenant_id))
        hits = await prepared.session.retriever.retrieve(
            "Wissen-Eintrag", tenant_id=tenant_id, agent_id=agent_id, top_k=5
        )
        assert hits == []

    async def test_deleted_source_is_not_retrieved(
        self,
        client: Any,
        admin_session: dict[str, str],
        agent_id: str,
        tenant_id: str,
        db_session: Any,
        fake_voice_engines: None,
    ) -> None:
        base_id = _ingest(client, admin_session, "Der Alt-Preis beträgt 39 EUR.")
        client.put(
            f"/api/v1/agents/{agent_id}/knowledge-bases",
            headers=admin_session,
            json={"knowledge_base_ids": [base_id]},
        )
        prepared = await prepare_voice_session(db_session, _ticket(agent_id, tenant_id))
        before = await prepared.session.retriever.retrieve(
            "Alt-Preis", tenant_id=tenant_id, agent_id=agent_id, top_k=5
        )
        assert before, "precondition: the document must be findable before deletion"

        # Delete every source of the base (chunks are purged with it).
        sources = client.get(
            f"/api/v1/knowledge/{base_id}/sources", headers=admin_session
        ).json()["items"]
        for source in sources:
            deleted = client.delete(
                f"/api/v1/knowledge/sources/{source['id']}", headers=admin_session
            )
            assert deleted.status_code == 200, deleted.text

        after = await prepared.session.retriever.retrieve(
            "Alt-Preis", tenant_id=tenant_id, agent_id=agent_id, top_k=5
        )
        assert after == [], [h.text for h in after]

    async def test_unbinding_takes_effect_on_next_turn(
        self,
        client: Any,
        admin_session: dict[str, str],
        agent_id: str,
        tenant_id: str,
        db_session: Any,
        fake_voice_engines: None,
    ) -> None:
        base_id = _ingest(client, admin_session, "Die Dauerwelle kostet 89 EUR.")
        client.put(
            f"/api/v1/agents/{agent_id}/knowledge-bases",
            headers=admin_session,
            json={"knowledge_base_ids": [base_id]},
        )
        prepared = await prepare_voice_session(db_session, _ticket(agent_id, tenant_id))
        retriever = prepared.session.retriever
        assert await retriever.retrieve(
            "Dauerwelle Preis", tenant_id=tenant_id, agent_id=agent_id, top_k=5
        )
        # Unbind AFTER the session exists: factory-mode retrieval re-reads bindings.
        client.put(
            f"/api/v1/agents/{agent_id}/knowledge-bases",
            headers=admin_session,
            json={"knowledge_base_ids": []},
        )
        assert await retriever.retrieve(
            "Dauerwelle Preis", tenant_id=tenant_id, agent_id=agent_id, top_k=5
        ) == []

    async def test_binding_api_rejects_unknown_or_foreign_base(
        self,
        client: Any,
        admin_session: dict[str, str],
        second_tenant: dict[str, Any],
        agent_id: str,
    ) -> None:
        foreign_base = _ingest(client, second_tenant["headers"], "Fremdes Wissen.")
        response = client.put(
            f"/api/v1/agents/{agent_id}/knowledge-bases",
            headers=admin_session,
            json={"knowledge_base_ids": [foreign_base]},
        )
        assert response.status_code == 404, response.text

    async def test_binding_roundtrip_get_put(
        self, client: Any, admin_session: dict[str, str], agent_id: str
    ) -> None:
        base_id = _ingest(client, admin_session, "Testwissen.")
        put = client.put(
            f"/api/v1/agents/{agent_id}/knowledge-bases",
            headers=admin_session,
            json={"knowledge_base_ids": [base_id]},
        )
        assert put.status_code == 200, put.text
        assert put.json()["knowledge_base_ids"] == [base_id]
        got = client.get(
            f"/api/v1/agents/{agent_id}/knowledge-bases", headers=admin_session
        )
        assert got.status_code == 200
        assert got.json()["knowledge_base_ids"] == [base_id]
        # Replace with the empty set — a full replace, not an append.
        cleared = client.put(
            f"/api/v1/agents/{agent_id}/knowledge-bases",
            headers=admin_session,
            json={"knowledge_base_ids": []},
        )
        assert cleared.json()["knowledge_base_ids"] == []


# --------------------------------------------------------------------------------------
# Merge fix #2 — no silent cross-language voice fallback
# --------------------------------------------------------------------------------------


class _LangTTS(_FakeTTS):
    def __init__(self, voices: list[tuple[str, str]]) -> None:
        self._voices = [SimpleNamespace(id=vid, language=lang) for vid, lang in voices]

    async def list_voices(self, language: str | None = None) -> list[Any]:
        return list(self._voices)


class TestVoiceLanguageValidation:
    async def test_picks_matching_language_not_first_installed(self) -> None:
        tts = _LangTTS([("en_US-amy-medium", "en"), ("de_DE-thorsten-medium", "de")])
        chosen = await _resolve_voice(tts, None, "de")
        assert chosen == "de_DE-thorsten-medium"

    async def test_region_variant_counts_as_match(self) -> None:
        tts = _LangTTS([("de_DE-thorsten-medium", "de")])
        chosen = await _resolve_voice(tts, None, "de-DE")
        assert chosen == "de_DE-thorsten-medium"

    async def test_missing_language_refuses_instead_of_falling_back(self) -> None:
        tts = _LangTTS([("de_DE-thorsten-medium", "de")])
        with pytest.raises(VoiceNotReady) as excinfo:
            await _resolve_voice(tts, None, "en")
        assert excinfo.value.code == "voice_language_missing"
        assert "en" in excinfo.value.message
        assert ".onnx" in excinfo.value.actionable or "install" in excinfo.value.actionable.lower()

    async def test_explicit_cross_language_voice_is_rejected(self) -> None:
        tts = _LangTTS([("de_DE-thorsten-medium", "de"), ("en_US-amy-medium", "en")])
        with pytest.raises(VoiceNotReady) as excinfo:
            await _resolve_voice(tts, "de_DE-thorsten-medium", "en")
        assert excinfo.value.code == "voice_language_mismatch"

    async def test_explicit_matching_voice_accepted(self) -> None:
        tts = _LangTTS([("de_DE-thorsten-medium", "de")])
        chosen = await _resolve_voice(tts, "de_DE-thorsten-medium", "de")
        assert chosen == "de_DE-thorsten-medium"

    async def test_uninstalled_explicit_voice_names_alternatives(self) -> None:
        tts = _LangTTS([("de_DE-thorsten-medium", "de")])
        with pytest.raises(VoiceNotReady) as excinfo:
            await _resolve_voice(tts, "xx_MISSING-voice", "de")
        assert excinfo.value.code == "voice_not_installed"
        assert "de_DE-thorsten-medium" in excinfo.value.actionable

    async def test_no_voices_at_all(self) -> None:
        tts = _LangTTS([])
        with pytest.raises(VoiceNotReady) as excinfo:
            await _resolve_voice(tts, None, "de")
        assert excinfo.value.code == "voice_not_installed"

    async def test_multi_language_marker_is_allowed(self) -> None:
        tts = _LangTTS([("mul_natural-medium", "mul")])
        chosen = await _resolve_voice(tts, None, "sq")
        assert chosen == "mul_natural-medium"
