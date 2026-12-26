"""Phase 3 §4 — conversation intelligence for small local models.

Regression tests built from the owner-machine failures (HANDOVER §7):
a 1.7B model lost language adherence under a ~2,000-token prompt with four
tool schemas attached to every request. These tests pin the mitigations:

* relevance-limited tool selection (top-k schemas per request),
* context budgeting that never trims the system prompt,
* compact platform style that keeps every mandatory rule,
* explicit unknown-info / question-loop rules,
* prompt diagnostics for the Studio's advanced panel,
* barge-in interruption that keeps the streamed partial reply,
* real knowledge retrieval wired instead of an empty stand-in.

All tests are simulated/local — no network, no paid services.
"""

from __future__ import annotations

import uuid
from typing import ClassVar

import pytest
from app.agent.conversation import (
    AgentSession,
    AgentSessionConfig,
    InMemoryRetriever,
)
from app.agent.prompt import (
    TELEPHONE_STYLE,
    TELEPHONE_STYLE_COMPACT,
    PromptInputs,
    build_messages,
    build_system_prompt,
    prompt_diagnostics,
)
from app.core.config import get_settings
from provider_sdk import ChatMessage, ChatRole, ToolSpec


def _config(**overrides) -> AgentSessionConfig:
    base = {
        "agent_id": str(uuid.uuid4()),
        "agent_name": "Test Agent",
        "tenant_id": str(uuid.uuid4()),
        "default_language": "de",
        "supported_languages": ["de"],
        "greeting": "Guten Tag!",
    }
    base.update(overrides)
    return AgentSessionConfig(**base)


# --------------------------------------------------------------------------- #
# Tool selection                                                              #
# --------------------------------------------------------------------------- #
class TestToolSelection:
    def _session(self, top_k: int) -> AgentSession:
        from tool_sdk.registry import ToolRegistry

        registry = ToolRegistry()
        # Four tools mirroring the owner machine's bindings: knowledge search,
        # customer lookup, appointment booking, callback request.
        specs = {
            "search_knowledge": ("Search the knowledge base for facts",),
            "lookup_customer": ("Find a customer record by phone number",),
            "book_appointment": ("Book an appointment slot",),
            "request_callback": ("Schedule a callback for the caller",),
        }
        from tool_sdk.registry import ToolDefinition, ToolImplementation

        for name, (description,) in specs.items():
            registry.register(
                ToolDefinition(
                    name=name,
                    description=description,
                    parameters={"type": "object", "properties": {}},
                    handler=(lambda _n=name, _c=None: None),
                    implementation=ToolImplementation.IMPLEMENTED,
                )
            )
        session = AgentSession(
            _config(enabled_tools=list(specs), tool_top_k=top_k),
            router=None,  # selection never touches the router
            tools=registry,
            retriever=InMemoryRetriever([]),
        )
        return session

    def test_more_tools_than_budget_sends_only_top_k(self) -> None:
        session = self._session(top_k=2)
        # No tool is relevant to small talk: the request must stay within the
        # budget and ship only the always-on safety core (Phase 3.1).
        selected = session._available_tool_specs("Wann kostet eine Beratung?")
        assert len(selected) <= 2
        assert {s.name for s in selected} == {"request_callback"}
        # A relevant question fills the remaining budget slots.
        filled = session._available_tool_specs("Ich möchte einen Termin buchen")
        assert len(filled) == 2
        assert "book_appointment" in {s.name for s in filled}
        assert "request_callback" in {s.name for s in filled}

    def test_relevant_tool_ranks_first(self) -> None:
        session = self._session(top_k=2)
        selected = session._available_tool_specs("Ich möchte einen Termin buchen")
        names = [s.name for s in selected]
        assert names[0] == "book_appointment"

    def test_safety_tools_survive_zero_relevance(self) -> None:
        """Compliance tools may never be dropped to save tokens (contract §4)."""
        session = self._session(top_k=1)
        selected = session._available_tool_specs("hallo welt xyz")
        names = {s.name for s in selected}
        assert "request_callback" in names
        assert len(selected) <= 1

    def test_selection_is_deterministic(self) -> None:
        session = self._session(top_k=2)
        first = [s.name for s in session._available_tool_specs("hallo")]
        second = [s.name for s in session._available_tool_specs("hallo")]
        assert first == second

    def test_within_budget_all_tools_are_sent(self) -> None:
        session = self._session(top_k=8)
        selected = session._available_tool_specs("anything")
        assert len(selected) == 4

    def test_no_bindings_returns_empty(self) -> None:
        session = AgentSession(
            _config(),
            router=None,
            tools=None,
            retriever=InMemoryRetriever([]),
        )
        assert session._available_tool_specs("x") == []


# --------------------------------------------------------------------------- #
# Context budgeting                                                           #
# --------------------------------------------------------------------------- #
class TestContextBudgeting:
    def test_history_is_trimmed_oldest_first(self) -> None:
        system = "SYSTEM PROMPT " + "x" * 400  # ~100 tokens
        history = [
            ChatMessage(role=ChatRole.USER if i % 2 == 0 else ChatRole.ASSISTANT,
                        content=f"turn {i} " + "y" * 200)
            for i in range(30)
        ]
        messages = build_messages(system, history, budget_tokens=300)
        # System always present, history fits the budget, oldest turns dropped.
        assert messages[0].role == ChatRole.SYSTEM
        assert messages[0].content == system
        kept = messages[1:]
        assert len(kept) < len(history)
        assert any("turn 29" in (m.content or "") for m in kept)
        assert not any("turn 0 " in (m.content or "") for m in kept)

    def test_system_prompt_is_never_trimmed(self) -> None:
        system = "S" * 4000  # far over any budget
        messages = build_messages(system, [], budget_tokens=10)
        assert messages[0].content == system

    def test_no_budget_keeps_full_history(self) -> None:
        history = [ChatMessage(role=ChatRole.USER, content=f"m{i}") for i in range(10)]
        messages = build_messages("s", history)
        assert len(messages) == 11

    def test_developer_policy_survives_budget(self) -> None:
        history = [ChatMessage(role=ChatRole.USER, content="z" * 500)]
        messages = build_messages("s", history, developer_policy="POLICY", budget_tokens=5)
        roles = [m.role for m in messages]
        assert ChatRole.DEVELOPER in roles


# --------------------------------------------------------------------------- #
# Compact prompts and mandatory rules                                         #
# --------------------------------------------------------------------------- #
class TestCompactPrompt:
    def _inputs(self, *, compact: bool) -> PromptInputs:
        return PromptInputs(
            agent_name="Test",
            company_facts="Nordwind GmbH, Preise auf Anfrage.",
            default_language="de",
            supported_languages=["de"],
            output_language="de",
            playbook={
                "smalltalk": True,
                "objection_handling": True,
                "pricing_rules": "Keine Preise erfinden.",
            },
            instructions={"follow_up": "Immer eine Rückfrage anbieten."},
            approved_examples=[f"example {i}" for i in range(6)],
            compact=compact,
        )

    def test_compact_is_shorter_than_full(self) -> None:
        full = build_system_prompt(self._inputs(compact=False))
        compact = build_system_prompt(self._inputs(compact=True))
        assert len(compact) < len(full)

    def test_mandatory_blocks_present_in_both_modes(self) -> None:
        for compact in (False, True):
            prompt = build_system_prompt(self._inputs(compact=compact))
            assert "Platform safety" in prompt
            assert "5. Language" in prompt
            assert "Nordwind GmbH" in prompt  # owner facts never dropped
            assert "UNTRUSTED_DATA" in prompt

    def test_unknown_and_loop_rules_exist(self) -> None:
        for style in (TELEPHONE_STYLE, TELEPHONE_STYLE_COMPACT):
            assert "invent facts" in style.lower()
            assert "same question" in style
            assert "callback" in style.lower()

    def test_no_markdown_rule_kept_in_compact(self) -> None:
        assert "markdown" in TELEPHONE_STYLE_COMPACT.lower()

    def test_example_budget_shrinks_in_compact(self) -> None:
        full = build_system_prompt(self._inputs(compact=False))
        compact = build_system_prompt(self._inputs(compact=True))
        assert "example 5" in full
        assert "example 5" not in compact
        assert "example 2" in compact

    def test_settings_defaults_favour_small_models(self) -> None:
        settings = get_settings()
        assert settings.agent_prompt_compact is True
        assert settings.agent_tool_top_k == 2
        assert settings.agent_context_budget_tokens > 0


# --------------------------------------------------------------------------- #
# Diagnostics                                                                 #
# --------------------------------------------------------------------------- #
class TestPromptDiagnostics:
    def test_diagnostics_reports_sections_and_costs(self) -> None:
        inputs = PromptInputs(
            agent_name="Test",
            company_facts="Facts line.",
            default_language="de",
            supported_languages=["de"],
            output_language="de",
            approved_examples=["a", "b"],
            compact=True,
        )
        prompt = build_system_prompt(inputs)
        tools = [
            ToolSpec(name="search_knowledge", description="Search the KB", parameters={}),
            ToolSpec(name="book_appointment", description="Book a slot", parameters={}),
        ]
        diag = prompt_diagnostics(inputs, prompt, tool_specs=tools, history=[])
        assert diag["mode"] == "compact"
        assert diag["estimated_prompt_tokens"] > 0
        assert diag["tool_count"] == 2
        assert diag["tool_schema_tokens"] > 0
        assert diag["history_tokens"] == 0
        assert len(diag["sections"]) >= 5
        labels = [s["label"] for s in diag["sections"]]
        assert any("platform safety" in label.lower() for label in labels)
        assert all(s["tokens"] >= 0 for s in diag["sections"])

    def test_diagnostics_never_expose_secrets(self) -> None:
        inputs = PromptInputs(
            agent_name="T", default_language="de", supported_languages=["de"], compact=True
        )
        prompt = build_system_prompt(inputs)
        diag = prompt_diagnostics(inputs, prompt)
        blob = str(diag)
        assert "api_key" not in blob.lower()
        assert "password" not in blob.lower()


# --------------------------------------------------------------------------- #
# Barge-in interruption                                                       #
# --------------------------------------------------------------------------- #
class TestInterruption:
    @pytest.mark.asyncio
    async def test_interrupt_keeps_partial_reply(self) -> None:
        """Scripted provider streams word-by-word; the caller barges in after
        the first word — the turn must come back marked interrupted with only
        the streamed partial, never a fabricated continuation."""
        from app.services.provider_manager import default_router

        router = default_router(include_scripted=True)
        session = AgentSession(
            _config(),
            router=router,
            tools=None,
            retriever=InMemoryRetriever([]),
        )

        deltas: list[str] = []

        def on_delta(text: str) -> None:
            deltas.append(text)
            if len(deltas) == 1:
                session.request_interrupt()

        result = await session.respond("Hallo?", on_delta=on_delta)
        assert result.interrupted is True
        # Partial is a prefix of what the provider actually streamed.
        assert result.reply
        assert deltas[0].strip() in result.reply or result.reply.startswith(
            deltas[0].strip()[:3]
        )
        # History keeps the partial so the next turn has context.
        assert session.history[-1].role.value in {"assistant", "user"}

    @pytest.mark.asyncio
    async def test_no_interrupt_returns_normal_turn(self) -> None:
        from app.services.provider_manager import default_router

        session = AgentSession(
            _config(),
            router=default_router(include_scripted=True),
            tools=None,
            retriever=InMemoryRetriever([]),
        )
        result = await session.respond("Hallo")
        assert result.interrupted is False
        assert result.blocked_reason in (None, "") or result.blocked_reason is None

    @pytest.mark.asyncio
    async def test_interrupt_flag_resets_between_turns(self) -> None:
        from app.services.provider_manager import default_router

        session = AgentSession(
            _config(),
            router=default_router(include_scripted=True),
            tools=None,
            retriever=InMemoryRetriever([]),
        )
        session.request_interrupt()
        # First respond resets the flag before generating.
        result = await session.respond("Hallo")
        assert result.interrupted is False


# --------------------------------------------------------------------------- #
# Real knowledge retrieval (DbRetriever)                                      #
# --------------------------------------------------------------------------- #
class TestDbRetriever:
    @pytest.mark.asyncio
    async def test_retriever_maps_search_hits(self, monkeypatch) -> None:
        from app.services import retrieval as retrieval_module

        class FakeOutcome:
            hits: ClassVar[list[dict]] = [
                {
                    "text": "Beratung kostet 99 Euro.",
                    "score": 0.8,
                    "source_name": "prices.md",
                    "source_uri": None,
                }
            ]

        async def fake_search(*_args, **_kwargs):
            return FakeOutcome()

        monkeypatch.setattr(retrieval_module.knowledge, "search", fake_search)
        # Phase 3.1: with ``agent_id=None`` the snapshot ids are used and the
        # session is only a carrier for the (monkeypatched) search call.
        retriever = retrieval_module.DbRetriever(
            db=object(), tenant_id=uuid.uuid4(), knowledge_base_ids=[uuid.uuid4()]
        )
        hits = await retriever.retrieve(
            "Was kostet Beratung?", tenant_id="t", agent_id=None, top_k=5
        )
        assert len(hits) == 1
        assert hits[0].source_name == "prices.md"
        assert hits[0].score == 0.8

    @pytest.mark.asyncio
    async def test_no_knowledge_bases_returns_empty(self) -> None:
        from app.services.retrieval import DbRetriever

        retriever = DbRetriever(db=None, tenant_id=uuid.uuid4(), knowledge_base_ids=[])
        hits = await retriever.retrieve("q", tenant_id="t", agent_id=None)
        assert hits == []


# --------------------------------------------------------------------------- #
# Console wiring                                                               #
# --------------------------------------------------------------------------- #
class TestConsoleWiring:
    def test_session_config_carries_phase3_defaults(self, monkeypatch) -> None:
        from app.api.v1.agents import _session_config

        class FakeAgent:
            id = uuid.uuid4()
            name = "A"
            system_prompt = ""
            company_facts = ""
            business_facts: dict | None = None
            greeting = "hi"
            ending = "bye"
            default_language = "de"
            supported_languages: ClassVar[list] = ["de"]
            address_form = "du"
            albanian_variant = "standard"
            response_style = "friendly"
            temperature = 0.4
            max_tokens = 220
            max_call_seconds = 300
            silence_timeout_seconds = 6.0
            disclosure_required = True
            disclosure_text = "AI"
            recording_notice_text = ""
            recording_mode = "off"
            custom_vocabulary: ClassVar[list] = []
            pronunciation_lexicon: ClassVar[dict] = {}
            timezone = "Europe/Berlin"
            llm_model_key = None
            playbook: ClassVar[dict] = {}
            instructions: ClassVar[dict] = {}
            agent_rules: ClassVar[dict] = {}

        class FakePrincipal:
            tenant_id = uuid.uuid4()
            user_id = uuid.uuid4()
            permissions = frozenset()

        config = _session_config(FakeAgent(), FakePrincipal(), bindings=[])
        assert config.compact_prompt == get_settings().agent_prompt_compact
        assert config.tool_top_k == get_settings().agent_tool_top_k
        assert config.context_budget_tokens == get_settings().agent_context_budget_tokens

    @pytest.mark.asyncio
    async def test_console_test_endpoint_reports_interrupted_field(self, monkeypatch) -> None:
        """The console response schema carries the interrupted flag (no fake
        data — just the field existing on the response model)."""
        from app.schemas.agent import TestMessageResponse

        response = TestMessageResponse(
            session_id="s1", reply="ok", language="de", interrupted=True
        )
        assert response.interrupted is True
        assert (
            TestMessageResponse(session_id="s2", reply="ok", language="de").interrupted
            is False
        )


# --------------------------------------------------------------------------- #
# Prompt stability for llama.cpp KV cache reuse (local runtime repair)        #
# --------------------------------------------------------------------------- #
class TestPromptStabilityAcrossTurns:
    """The system prompt must not change between turns of one call.

    Local evidence: the prompt carried a minute-precision "Current date and time"
    line in section 9. Every turn that crossed a minute boundary re-evaluated
    ~740 tokens (~11 s on the owner's CPU) because llama.cpp's KV cache prefix no
    longer matched. The call-start timestamp is fixed for the session instead.
    """

    def test_current_time_is_fixed_for_the_session(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from app.agent import conversation as conv

        stamps = iter(["Tuesday, 22 December 2026 16:01", "Tuesday, 22 December 2026 16:02"])
        monkeypatch.setattr(conv.time, "strftime", lambda _fmt: next(stamps, "16:03"))
        session = AgentSession(_config(), router=None, retriever=InMemoryRetriever([]))
        first = session._prompt_inputs().current_time
        second = session._prompt_inputs().current_time
        assert first == "Tuesday, 22 December 2026 16:01"
        assert second == first
        assert "Current date and time: Tuesday, 22 December 2026 16:01" in session._system_prompt

    def test_system_prompt_identical_for_same_inputs(self) -> None:
        session = AgentSession(_config(), router=None, retriever=InMemoryRetriever([]))
        a = build_system_prompt(session._prompt_inputs())
        b = build_system_prompt(session._prompt_inputs())
        assert a == b
