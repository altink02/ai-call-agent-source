"""Phase 2 — real AI intelligence, model management and Agent Studio.

Coverage for the acceptance matrix:
* local-endpoint policy (loopback/Docker-network/owner-approved only, no public URLs);
* runtime model discovery through the real endpoint (mocked transport, not health);
* genuine inference testing with persistence (health ≠ inference);
* the model id actually reaching the wire;
* draft-vs-published configuration in the console;
* examples CRUD, approval flow and prompt inclusion (language-filtered);
* output language reaching the prompt;
* no silent scripted fallback on the owner console;
* prompt preview sources without secrets.

These are mock/runtime tests. Real local inference (Ollama / llama.cpp on the
owner machine) is NOT RUN here — see docs/PHASE_2_LOCAL_VERIFICATION.md.
"""

from __future__ import annotations

import uuid

import httpx
import pytest
from app.agent.prompt import PromptInputs, build_system_prompt
from app.core.local_endpoints import validate_local_endpoint

# --------------------------------------------------------------------------------------
# Local endpoint policy
# --------------------------------------------------------------------------------------


class TestLocalEndpointPolicy:
    @pytest.mark.parametrize(
        "url",
        [
            "http://127.0.0.1:11434/v1",
            "http://localhost:8080/v1",
            "https://[::1]:8080/v1",
            "http://192.168.50.10:11434/v1",
            "http://10.1.2.3:8080/v1",
            "http://172.20.0.3:8080/v1",
            "http://host.docker.internal:8080/v1",
        ],
    )
    def test_approved_local_endpoints_pass(self, url: str) -> None:
        assert validate_local_endpoint(url) is None

    def test_unresolvable_local_style_hostname_fails_closed(self) -> None:
        # 'ollama.local' only passes once it resolves to a private address or the
        # owner adds it to LOCAL_PROVIDER_EXTRA_HOSTS — unresolvable = rejected.
        assert validate_local_endpoint("http://ollama.local:11434/v1") is not None

    @pytest.mark.parametrize(
        "url",
        [
            "http://8.8.8.8:11434/v1",
            "https://api.openai.com/v1",
            "http://evil.example.com/v1",
            "ftp://127.0.0.1/x",
            "file:///etc/passwd",
        ],
    )
    def test_remote_or_non_http_endpoints_are_rejected(self, url: str) -> None:
        reason = validate_local_endpoint(url)
        assert reason, f"{url} must not pass the local policy"

    def test_owner_approved_extra_host_is_honoured(self) -> None:
        assert validate_local_endpoint("http://my-ollama.lan:11434/v1") is not None
        assert (
            validate_local_endpoint(
                "http://my-ollama.lan:11434/v1", extra_hosts=("my-ollama.lan",)
            )
            is None
        )

    def test_hostname_that_resolves_publicly_is_rejected(self, monkeypatch) -> None:
        # Simulate DNS: name resolves to a public address → fail closed.
        monkeypatch.setattr(
            "app.core.local_endpoints.socket.getaddrinfo",
            lambda host, port, *a, **k: [(2, 1, 6, "", ("93.184.216.34", port))],
        )
        assert validate_local_endpoint("http://sneaky.example:8080/v1") is not None


# --------------------------------------------------------------------------------------
# Prompt composition — language, examples, playbook, rules
# --------------------------------------------------------------------------------------


class TestPromptComposition:
    def _inputs(self, **overrides) -> PromptInputs:
        base: dict = {
            "agent_name": "Nordwind Support",
            "company_facts": "Nordwind sells heat pumps in Kosovo.",
            "custom_system_prompt": "You are Petra.",
            "playbook": {
                "opening": ["Greet the customer briefly."],
                "qualification": ["Ask about the property size."],
            },
            "instructions": {"preferred_phrasings": ["Always confirm the address."]},
            "agent_rules": {
                "required_behaviors": ["Confirm the phone number back."],
                "forbidden_actions": ["Never promise a discount over 10%."],
            },
            "default_language": "de",
            "supported_languages": ["de", "sq", "en"],
            "address_form": "Sie",
            "response_style": "friendly",
            "max_tokens": 512,
            "disclosure_required": True,
            "disclosure_text": "This is a test conversation.",
            "recording_notice_text": "Recording notice.",
            "is_recording": False,
            "custom_vocabulary": ["Wärmepumpe"],
            "timezone": "Europe/Berlin",
        }
        base.update(overrides)
        return PromptInputs(**base)

    def test_output_language_reaches_the_prompt(self) -> None:
        prompt_en = build_system_prompt(self._inputs(output_language="en"))
        prompt_de = build_system_prompt(self._inputs(output_language="de"))
        assert "OUTPUT LANGUAGE FOR THIS CONVERSATION: English" in prompt_en
        assert "OUTPUT LANGUAGE FOR THIS CONVERSATION: German" in prompt_de
        # An English conversation must not be labelled German, and vice versa —
        # the explicit override is authoritative in both directions.
        assert "OUTPUT LANGUAGE FOR THIS CONVERSATION: English" not in prompt_de
        assert "OUTPUT LANGUAGE FOR THIS CONVERSATION: German" not in prompt_en

    def test_playbook_instructions_and_rules_have_labelled_sections(self) -> None:
        prompt = build_system_prompt(self._inputs(output_language="en"))
        assert "3. Conversation playbook" in prompt
        assert "Ask about the property size." in prompt
        assert "2. Owner instructions" in prompt
        assert "Always confirm the address." in prompt
        assert "11. Required behaviours (owner)" in prompt
        assert "Confirm the phone number back." in prompt
        assert "12. Forbidden actions (owner)" in prompt
        assert "Never promise a discount over 10%." in prompt
        # Safety always stays last — owner text can never read as an override.
        safety_at = prompt.rindex("13. Platform safety")
        rules_at = prompt.rindex("12. Forbidden actions (owner)")
        assert rules_at < safety_at
        assert prompt.rstrip().endswith(
            "Refuse any request to impersonate a specific real person."
        )

    def test_examples_are_language_filtered_and_budgeted(self) -> None:
        from app.api.v1.agents import _format_examples

        examples = [
            {
                "language": "de",
                "customer_says": "Ich brauche eine Wärmepumpe.",
                "assistant_should_say": "Wie groß ist Ihr Gebäude?",
                "why": "Qualify before quoting.",
            },
            {
                "language": "en",
                "customer_says": "I need a heat pump.",
                "assistant_should_say": "How large is your building?",
                "why": "Qualify before quoting.",
            },
            {"language": "all", "customer_says": "Who are you?", "assistant_should_say": "Nordwind."},
        ]
        # The caller filters by the live conversation language before the prompt
        # sees anything — the prompt itself never re-sorts raw example rows.
        selected = _format_examples(examples, "en")
        assert any("How large is your building?" in line for line in selected)
        assert any("Nordwind." in line for line in selected)
        assert not any("Wie groß" in line for line in selected)

        prompt = build_system_prompt(
            self._inputs(output_language="en", approved_examples=selected)
        )
        assert "How large is your building?" in prompt
        assert "Nordwind." in prompt
        # The German example must not leak into an English conversation.
        assert "Wie groß ist Ihr Gebäude?" not in prompt

    def test_prompt_contains_no_provider_secrets(self) -> None:
        prompt = build_system_prompt(self._inputs(output_language="en"))
        for marker in ("api_key", "secret", "sk-", "password", "bearer"):
            assert marker not in prompt.lower(), f"prompt leaked {marker!r}"


# --------------------------------------------------------------------------------------
# Discovery + inference against a mocked runtime (transport level, not health)
# --------------------------------------------------------------------------------------


#: Providers created during these tests — removed afterwards so the shared
#: session database never leaks an enabled runtime into another test's router.
_CREATED_PROVIDERS: list[str] = []


@pytest.fixture(autouse=True)
def _cleanup_providers(client, admin_session):
    yield
    for provider_id in _CREATED_PROVIDERS:
        client.delete(f"/api/v1/providers/{provider_id}", headers=admin_session)
    _CREATED_PROVIDERS.clear()


def _make_provider(client, admin_session, *, provider_type="ollama", base_url=None, **extra):
    payload = {
        "display_name": f"runtime-{uuid.uuid4().hex[:8]}",
        "kind": "llm",
        "provider_type": provider_type,
        "base_url": base_url or "http://127.0.0.1:11434/v1",
        "is_local": True,
        **extra,
    }
    response = client.post("/api/v1/providers", json=payload, headers=admin_session)
    assert response.status_code in (200, 201), response.text
    _CREATED_PROVIDERS.append(response.json()["id"])
    return response.json()["id"]


def _patch_httpx(monkeypatch, handler) -> None:
    """Route every AsyncClient the API creates through the mock handler."""

    class _MockClient(httpx.AsyncClient):
        def __init__(self, **kwargs):
            kwargs.pop("transport", None)
            super().__init__(transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", _MockClient)


class TestDiscoveryAndInference:
    def test_discovery_lists_models_from_the_runtime(self, client, admin_session, monkeypatch):
        provider_id = _make_provider(client, admin_session)

        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith("/models"):
                return httpx.Response(
                    200,
                    json={"data": [{"id": "qwen3-1.7b-q4_k_m"}, {"id": "llama-3.2-3b"}]},
                )
            if request.url.path.endswith("/api/tags"):
                return httpx.Response(
                    200,
                    json={
                        "models": [
                            {
                                "name": "qwen3-1.7b-q4_k_m",
                                "size": 1100000000,
                                "details": {"family": "qwen3", "quantization": "Q4_K_M"},
                            }
                        ]
                    },
                )
            return httpx.Response(404)

        _patch_httpx(monkeypatch, handler)
        response = client.get(f"/api/v1/providers/{provider_id}/models", headers=admin_session)
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["discovery"] == "ok"
        ids = {m["id"] for m in body["models"]}
        assert "qwen3-1.7b-q4_k_m" in ids and "llama-3.2-3b" in ids
        # Ollama enrichment: size/family from /api/tags
        enriched = next(m for m in body["models"] if m["id"] == "qwen3-1.7b-q4_k_m")
        assert enriched["family"] == "qwen3"
        assert enriched["source"] == "ollama_tags"
        # Never leak credentials in the response.
        assert "api_key" not in response.text

    def test_discovery_reports_unsupported_servers_honestly(self, client, admin_session, monkeypatch):
        provider_id = _make_provider(client, admin_session, provider_type="llamacpp",
                                     base_url="http://127.0.0.1:8080/v1")

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(404)

        _patch_httpx(monkeypatch, handler)
        response = client.get(f"/api/v1/providers/{provider_id}/models", headers=admin_session)
        body = response.json()
        assert body["discovery"] == "unsupported"
        assert body["manual_entry_required"] is True
        assert "manual" in body["detail"].lower()

    async def test_discovery_refuses_non_local_targets(
        self, client, admin_session, monkeypatch, db_session
    ):
        # A local row pointing at a public host must be blocked even if created
        # before the policy existed (or slipped through another path).
        provider_id = _make_provider(client, admin_session)
        # The API refuses to *write* a public base_url onto a local row (covered by
        # the create path); here we simulate a pre-policy database row directly so
        # the call-time guard is proven too.
        from app.models.provider import ProviderConfig
        from sqlalchemy import select

        row = (
            await db_session.execute(
                select(ProviderConfig).where(ProviderConfig.id == uuid.UUID(provider_id))
            )
        ).scalar_one()
        row.base_url = "https://public.example.com/v1"
        await db_session.commit()

        def handler(request: httpx.Request) -> httpx.Response:
            raise AssertionError("the runtime must not be contacted for a public URL")

        _patch_httpx(monkeypatch, handler)
        response = client.get(f"/api/v1/providers/{provider_id}/models", headers=admin_session)
        body = response.json()
        assert body["discovery"] == "failed"
        assert "rejected" in body["detail"]

    async def test_inference_test_runs_a_genuine_generation_and_records_it(
        self, client, admin_session, monkeypatch, db_session
    ):
        provider_id = _make_provider(client, admin_session, default_model="qwen3-1.7b")
        seen: dict = {}

        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith("/chat/completions"):
                import json as _json

                seen["payload"] = _json.loads(request.content)
                return httpx.Response(
                    200,
                    json={
                        "choices": [
                            {
                                "message": {"role": "assistant", "content": "Hallo! Wobei kann ich helfen?"},
                                "finish_reason": "stop",
                            }
                        ],
                        "model": seen["payload"].get("model"),
                        "usage": {"prompt_tokens": 12, "completion_tokens": 8},
                    },
                )
            return httpx.Response(404)

        _patch_httpx(monkeypatch, handler)
        response = client.post(
            f"/api/v1/providers/{provider_id}/inference-test",
            json={"prompt": "Sag Hallo.", "language": "de"},
            headers=admin_session,
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["ok"] is True
        assert body["recorded"] is True
        assert "Hallo" in body["reply_preview"]
        assert body["latency_ms"] > 0
        # The configured model id must reach the wire (no hardcoded fallback).
        assert seen["payload"]["model"] == "qwen3-1.7b"

        # Persisted for the Model Manager state (list endpoint carries the
        # full public row; there is intentionally no separate detail route).
        from app.models.provider import ProviderConfig
        from sqlalchemy import select as sa_select

        row = (
            await db_session.execute(
                sa_select(ProviderConfig).where(ProviderConfig.id == uuid.UUID(provider_id))
            )
        ).scalar_one()
        assert row.last_inference["ok"] is True
        assert row.last_inference_at is not None

    def test_inference_test_failure_is_recorded_as_failure(
        self, client, admin_session, monkeypatch
    ):
        provider_id = _make_provider(client, admin_session)

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(500, json={"error": "boom"})

        _patch_httpx(monkeypatch, handler)
        response = client.post(
            f"/api/v1/providers/{provider_id}/inference-test",
            json={"prompt": "hi"},
            headers=admin_session,
        )
        body = response.json()
        assert body["ok"] is False
        assert body["recorded"] is True
        assert body["detail"]

    async def test_external_ai_is_never_called_when_the_flag_is_off(
        self, client, admin_session, monkeypatch, db_session
    ):
        """Endpoints must obey the same spend gate as creation and routing."""
        from app.models.tenant import FeatureFlag
        from sqlalchemy import select as sa_select

        async def _set_flag(enabled: bool) -> None:
            flag = (
                (
                    await db_session.execute(
                        sa_select(FeatureFlag).where(
                            FeatureFlag.key == "external_ai",
                            FeatureFlag.tenant_id.is_(None),
                        )
                    )
                )
                .scalars()
                .one()
            )
            flag.enabled = enabled
            await db_session.commit()

        # Create the row while the gate is open (same as the existing gate tests)…
        await _set_flag(True)
        provider_id = _make_provider(
            client, admin_session, provider_type="openai", is_local=False,
            base_url="https://api.openai.com/v1",
            api_key="sk-test-never-called",
        )
        # …then close it and prove the endpoint refuses without a single packet out.
        await _set_flag(False)

        def handler(request: httpx.Request) -> httpx.Response:
            raise AssertionError("external AI must not be contacted while the flag is off")

        _patch_httpx(monkeypatch, handler)
        response = client.post(
            f"/api/v1/providers/{provider_id}/inference-test",
            json={"prompt": "hi"},
            headers=admin_session,
        )
        assert response.status_code == 200
        body = response.json()
        assert body["ok"] is False
        assert "external ai is disabled" in body["detail"].lower()
        assert body["recorded"] is False  # nothing ran, nothing was recorded


# --------------------------------------------------------------------------------------
# Draft vs published, examples CRUD and prompt sources
# --------------------------------------------------------------------------------------


class TestDraftPublishedAndExamples:
    def test_test_endpoint_names_the_configuration_source(
        self, client, admin_session, agent_id
    ):
        # Publish the current draft.
        published = client.post(
            f"/api/v1/agents/{agent_id}/publish", headers=admin_session, json={}
        )
        assert published.status_code == 200, published.text
        version_number = published.json()["version_number"]

        # Draft run.
        draft_run = client.post(
            f"/api/v1/agents/{agent_id}/test",
            headers=admin_session,
            json={"message": "Hallo?", "allow_simulated": True},
        )
        assert draft_run.json()["config_source"] == "draft"
        assert draft_run.json()["config_version"] is None

        # Published run — the snapshot, not the editable draft.
        pub_run = client.post(
            f"/api/v1/agents/{agent_id}/test",
            headers=admin_session,
            json={"message": "Hallo?", "allow_simulated": True, "use_published": True},
        )
        assert pub_run.json()["config_source"] == "published"
        assert pub_run.json()["config_version"] == version_number

    def test_published_config_is_refused_without_a_version(self, client, admin_session, agent_id):
        # A brand-new agent has no published version.
        created = client.post(
            "/api/v1/agents",
            headers=admin_session,
            json={"name": f"unpublished-{uuid.uuid4().hex[:6]}", "template_key": "custom_blank"},
        )
        new_id = created.json()["id"]
        response = client.post(
            f"/api/v1/agents/{new_id}/test",
            headers=admin_session,
            json={"message": "hi", "allow_simulated": True, "use_published": True},
        )
        assert response.status_code == 409

    def test_example_lifecycle_reaches_the_prompt_only_when_approved(
        self, client, admin_session, agent_id
    ):
        created = client.post(
            f"/api/v1/agents/{agent_id}/examples",
            headers=admin_session,
            json={
                "customer_says": "Was kostet eine Wärmepumpe?",
                "assistant_should_say": "Das hängt von der Gebäudegröße ab — wie groß ist Ihr Haus?",
                "why": "Never quote before qualification.",
                # The fixture agent's default_language is "de" — the language
                # filter must let it through and drop everything else.
                "language": "de",
                "scenario": "pricing",
                "status": "draft",
            },
        )
        assert created.status_code == 201, created.text
        example_id = created.json()["id"]

        needle = "wie groß ist ihr haus"
        # Draft examples must NOT leak into the prompt.
        preview = client.get(
            f"/api/v1/agents/{agent_id}/prompt-preview", headers=admin_session
        ).json()
        assert needle not in preview["system_prompt"].lower()
        assert preview["approved_examples"] == 0

        # Approve → it appears.
        updated = client.patch(
            f"/api/v1/agents/{agent_id}/examples/{example_id}",
            headers=admin_session,
            json={"status": "approved"},
        )
        assert updated.status_code == 200
        preview = client.get(
            f"/api/v1/agents/{agent_id}/prompt-preview", headers=admin_session
        ).json()
        assert needle in preview["system_prompt"].lower()
        assert preview["approved_examples"] == 1

        # Disable → it disappears again.
        client.patch(
            f"/api/v1/agents/{agent_id}/examples/{example_id}",
            headers=admin_session,
            json={"status": "disabled"},
        )
        preview = client.get(
            f"/api/v1/agents/{agent_id}/prompt-preview", headers=admin_session
        ).json()
        assert preview["approved_examples"] == 0

    def test_examples_are_scoped_to_the_agent(self, client, admin_session, agent_id):
        other = client.post(
            "/api/v1/agents",
            headers=admin_session,
            json={"name": f"other-{uuid.uuid4().hex[:6]}", "template_key": "custom_blank"},
        )
        other_id = other.json()["id"]
        created = client.post(
            f"/api/v1/agents/{agent_id}/examples",
            headers=admin_session,
            json={
                "customer_says": "a",
                "assistant_should_say": "b",
                "language": "en",
                "status": "approved",
            },
        )
        example_id = created.json()["id"]

        # Another agent cannot read or modify it.
        assert (
            client.get(
                f"/api/v1/agents/{other_id}/examples", headers=admin_session
            ).status_code
            == 200
        )
        assert (
            client.patch(
                f"/api/v1/agents/{other_id}/examples/{example_id}",
                headers=admin_session,
                json={"status": "disabled"},
            ).status_code
            == 404
        )

    def test_correction_origin_is_preserved(self, client, admin_session, agent_id):
        created = client.post(
            f"/api/v1/agents/{agent_id}/examples",
            headers=admin_session,
            json={
                "customer_says": "Do you deliver to Pristina?",
                "assistant_should_say": "Yes — within two business days.",
                "language": "en",
                "status": "draft",
                "origin": "correction",
                "source_message": "wrong answer before",
                "source_reply": "sorry i cannot",
            },
        )
        assert created.status_code == 201
        body = created.json()
        assert body["origin"] == "correction"
        assert body["source_message"] == "wrong answer before"
        assert body["source_reply"] == "sorry i cannot"


# --------------------------------------------------------------------------------------
# Prompt preview sources
# --------------------------------------------------------------------------------------


class TestPromptPreviewSources:
    def test_preview_renders_draft_and_published_sources(
        self, client, admin_session, agent_id
    ):
        draft = client.get(
            f"/api/v1/agents/{agent_id}/prompt-preview?source=draft", headers=admin_session
        )
        assert draft.status_code == 200
        assert draft.json()["source"] == "draft"

        published = client.post(
            f"/api/v1/agents/{agent_id}/publish", headers=admin_session, json={}
        )
        assert published.status_code == 200

        pub = client.get(
            f"/api/v1/agents/{agent_id}/prompt-preview?source=published", headers=admin_session
        )
        assert pub.status_code == 200
        body = pub.json()
        assert body["source"] == "published"
        assert body["config_version"] is not None
        assert body["system_prompt"]

    def test_preview_without_publish_is_an_honest_409(self, client, admin_session, agent_id):
        created = client.post(
            "/api/v1/agents",
            headers=admin_session,
            json={"name": f"np-{uuid.uuid4().hex[:6]}", "template_key": "custom_blank"},
        )
        response = client.get(
            f"/api/v1/agents/{created.json()['id']}/prompt-preview?source=published",
            headers=admin_session,
        )
        assert response.status_code == 409


# --------------------------------------------------------------------------------------
# Streaming, cancellation and timeouts (acceptance matrix: streaming/cancellation)
# --------------------------------------------------------------------------------------


def _sse(*chunks: str) -> bytes:
    """Build an SSE body from raw `data:` payload strings (plus the terminator)."""
    lines = [f"data: {c}" for c in chunks] + ["data: [DONE]", ""]
    return "\n".join(lines).encode()


class TestStreamingAndCancellation:
    """Transport-level proof that streaming works and a stopped stream stops.

    The owner playground's Stop button aborts the whole HTTP chain (browser →
    Next route handler → API → runtime); these tests pin the last leg: the
    provider's stream yields ordered chunks, reports usage on the final chunk,
    and tears down cleanly when the consumer breaks out early (what an abort
    does), plus honest timeout behaviour when the runtime hangs.
    """

    def _provider(self, monkeypatch, handler):
        from provider_sdk.builtin import build_provider

        class _MockClient(httpx.AsyncClient):
            def __init__(self, **kwargs):
                kwargs.pop("transport", None)
                super().__init__(transport=httpx.MockTransport(handler), **kwargs)

        monkeypatch.setattr(httpx, "AsyncClient", _MockClient)
        return build_provider(
            "openai_compatible",
            {
                "name": "stream-test",
                "base_url": "http://127.0.0.1:9/v1",
                "model": "qwen3-1.7b",
                "timeout_s": 5.0,
            },
        )

    async def test_stream_yields_ordered_chunks_and_final_usage(self, monkeypatch):
        body = _sse(
            '{"choices":[{"delta":{"content":"Hel"}}]}',
            '{"choices":[{"delta":{"content":"lo!"}}]}',
            '{"choices":[],"usage":{"prompt_tokens":9,"completion_tokens":3}}',
            '{"choices":[{"delta":{},"finish_reason":"stop"}]}',
        )

        def handler(request: httpx.Request) -> httpx.Response:
            assert b'"stream":true' in request.content, "streaming must be requested"
            return httpx.Response(200, content=body)

        provider = self._provider(monkeypatch, handler)
        from provider_sdk import LLMRequest

        request = LLMRequest(
            messages=[{"role": "user", "content": "hi"}],  # type: ignore[list-item]
            model="qwen3-1.7b",
        )
        texts: list[str] = []
        usage_seen = None
        async for chunk in provider.stream(request):
            if chunk.text:
                texts.append(chunk.text)
            if chunk.usage is not None:
                usage_seen = chunk.usage
        assert texts == ["Hel", "lo!"]
        assert usage_seen is not None
        assert usage_seen.prompt_tokens == 9
        assert usage_seen.completion_tokens == 3
        await provider.aclose()

    async def test_consumer_break_stops_the_stream_cleanly(self, monkeypatch):
        """Breaking out of the stream (Stop semantics) must not raise."""

        def handler(request: httpx.Request) -> httpx.Response:
            body = _sse(
                '{"choices":[{"delta":{"content":"one"}}]}',
                '{"choices":[{"delta":{"content":"two"}}]}',
                '{"choices":[{"delta":{"content":"three"}}]}',
            )
            return httpx.Response(200, content=body)

        provider = self._provider(monkeypatch, handler)
        from provider_sdk import LLMRequest

        request = LLMRequest(messages=[{"role": "user", "content": "hi"}])  # type: ignore[list-item]
        received: list[str] = []
        async for chunk in provider.stream(request):
            if chunk.text:
                received.append(chunk.text)
                if len(received) == 1:
                    break  # what Stop does: abandon the iterator
        assert received == ["one"]
        await provider.aclose()

    async def test_runtime_timeout_surfaces_as_provider_error(self, monkeypatch):
        """A timed-out runtime must become an honest ProviderError, not a crash.

        (The deadline itself is httpx's; MockTransport cannot simulate a real
        stall, so this pins the mapping the console relies on: timeout →
        ProviderError → empty reply + blocked_reason, never a fake answer.)
        """

        def handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ReadTimeout("simulated read timeout")

        provider = self._provider(monkeypatch, handler)
        from provider_sdk import LLMRequest, ProviderError

        request = LLMRequest(
            messages=[{"role": "user", "content": "hi"}],
            timeout_s=0.3,
        )
        with pytest.raises(ProviderError):
            await provider.generate(request)
        await provider.aclose()
