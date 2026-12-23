"""V2 §3 — genuine services catalogue: lifecycle fields, contradiction
prevention at save time, and the runtime integrations that consume them.

* save-time validation rejects duplicate names and ambiguous aliases — two
  records that would make entity matching guess;
* price_qualifier is exactly one of exact | from | estimate;
* inactive services are never quoted (guard + deterministic answers), and the
  prompt marks them so the model cannot resurrect them;
* booking eligibility and duration come from the OWNER's record, enforced
  outside the model in the conversation's tool path.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from app.agent.conversation import AgentSession, AgentSessionConfig
from app.agent.fact_guard import (
    FactIndex,
    booking_refusal,
    render_discontinued,
    render_price,
    service_duration,
)
from app.agent.prompt import business_facts_block
from app.services.tool_catalogue import get_tool_registry
from provider_sdk import ToolCall


def _facts(**service_overrides: Any) -> dict[str, Any]:
    service = {
        "name": "Damenhaarschnitt",
        "price": "39",
        "currency": "EUR",
        "duration_minutes": 45,
        "active": True,
        "bookable": True,
    }
    service.update(service_overrides)
    return {"services": [service], "opening_hours": {"mon": "09:00-17:00"}}


def _create(client: Any, headers: dict[str, str], facts: dict[str, Any]) -> Any:
    return client.post(
        "/api/v1/agents",
        headers=headers,
        json={
            "name": f"Catalogue {uuid.uuid4().hex[:6]}",
            "template": "customer_support",
            "default_language": "de",
            "supported_languages": ["de", "en"],
            "business_facts": facts,
        },
    )


# --------------------------------------------------------------------------------------
# save-time validation
# --------------------------------------------------------------------------------------


class TestSaveValidation:
    def test_duplicate_service_names_rejected(
        self, client: Any, admin_session: dict[str, str]
    ) -> None:
        facts = {
            "services": [
                {"name": "Damenhaarschnitt", "price": "39"},
                {"name": "damenhaarschnitt ", "price": "45"},
            ]
        }
        resp = _create(client, admin_session, facts)
        assert resp.status_code == 422, resp.text
        assert "duplicate service name" in resp.text

    def test_alias_matching_other_service_name_rejected(
        self, client: Any, admin_session: dict[str, str]
    ) -> None:
        facts = {
            "services": [
                {"name": "Damenhaarschnitt", "price": "39"},
                {"name": "Herrenschnitt", "price": "35", "aliases": ["Damenhaarschnitt"]},
            ]
        }
        resp = _create(client, admin_session, facts)
        assert resp.status_code == 422, resp.text
        assert "ambiguous" in resp.text

    def test_alias_shared_by_two_services_rejected(
        self, client: Any, admin_session: dict[str, str]
    ) -> None:
        facts = {
            "services": [
                {"name": "Damenhaarschnitt", "price": "39", "aliases": ["cut"]},
                {"name": "Herrenschnitt", "price": "35", "aliases": ["cut"]},
            ]
        }
        resp = _create(client, admin_session, facts)
        assert resp.status_code == 422, resp.text
        assert "ambiguous" in resp.text

    def test_estimate_qualifier_accepted_and_unknown_rejected(
        self, client: Any, admin_session: dict[str, str]
    ) -> None:
        ok = _create(client, admin_session, _facts(price_qualifier="estimate"))
        assert ok.status_code == 201, ok.text
        assert ok.json()["business_facts"]["services"][0]["price_qualifier"] == "estimate"

        bad = _create(client, admin_session, _facts(price_qualifier="whatever"))
        assert bad.status_code == 422, bad.text

    def test_lifecycle_fields_round_trip(
        self, client: Any, admin_session: dict[str, str]
    ) -> None:
        resp = _create(
            client,
            admin_session,
            _facts(active=False, bookable=False, duration_minutes=60),
        )
        assert resp.status_code == 201, resp.text
        service = resp.json()["business_facts"]["services"][0]
        assert service["active"] is False
        assert service["bookable"] is False
        assert service["duration_minutes"] == 60


# --------------------------------------------------------------------------------------
# inactive services are never quoted
# --------------------------------------------------------------------------------------


class TestInactiveNeverQuoted:
    def test_guard_refuses_price_claim_about_inactive_service(self) -> None:
        from app.agent.fact_guard import TurnGuard

        index = FactIndex.from_facts(_facts(active=False))
        guard = TurnGuard(index=index, language="de", timezone="Europe/Berlin")
        approved = guard.approve("Damenhaarschnitt kostet 39 EUR.", evidence=[])
        assert "39" not in approved
        assert "nicht angeboten" in approved

    def test_deterministic_price_answer_uses_discontinuation(self) -> None:
        from app.agent.fact_answers import answer_from_facts

        index = FactIndex.from_facts(_facts(active=False))
        answer = answer_from_facts(
            "Was kostet der Damenhaarschnitt?", index, "de", datetime.now(UTC)
        )
        assert answer is not None
        assert "39" not in answer
        assert "nicht angeboten" in answer

    def test_mixed_mention_prices_active_and_discontinues_inactive(self) -> None:
        from app.agent.fact_guard import TurnGuard

        facts = {
            "services": [
                {"name": "Damenhaarschnitt", "price": "39", "active": True},
                {"name": "Herrenschnitt", "price": "35", "active": False},
            ]
        }
        guard = TurnGuard(
            index=FactIndex.from_facts(facts), language="de", timezone="Europe/Berlin"
        )
        approved = guard.approve(
            "Damenhaarschnitt kostet 39 EUR und Herrenschnitt kostet 35 EUR.",
            evidence=[],
        )
        assert "39" in approved
        assert "Herrenschnitt wird aktuell nicht angeboten" in approved

    def test_active_service_still_quoted(self) -> None:
        index = FactIndex.from_facts(_facts())
        service = index.services[0]
        out = render_price(service, "de")
        assert "kostet ab" not in out  # exact qualifier, no prefix
        assert "kostet 39 EUR" in out

    def test_estimate_and_from_prices_never_render_as_exact(self) -> None:
        estimate = FactIndex.from_facts(_facts(price_qualifier="estimate")).services[0]
        assert render_price(estimate, "de").startswith("Damenhaarschnitt kostet ca.")
        assert render_price(estimate, "en").startswith("Damenhaarschnitt costs approx.")
        starting = FactIndex.from_facts(_facts(price_qualifier="from")).services[0]
        assert render_price(starting, "de").startswith("Damenhaarschnitt kostet ab")

    def test_discontinued_sentence_is_language_correct(self) -> None:
        inactive = FactIndex.from_facts(_facts(active=False)).services[0]
        assert render_discontinued(inactive, "de").endswith("wird aktuell nicht angeboten.")
        assert render_discontinued(inactive, "en").endswith("is currently not offered.")
        assert render_discontinued(inactive, "sq").endswith("nuk ofrohet aktualisht.")


# --------------------------------------------------------------------------------------
# prompt block + booking helpers
# --------------------------------------------------------------------------------------


class TestPromptAndHelpers:
    def test_prompt_marks_lifecycle_duration_and_estimate(self) -> None:
        facts = _facts(price_qualifier="estimate", bookable=False)
        facts["services"].append(
            {"name": "Old Cut", "price": "10", "active": False, "currency": "EUR"}
        )
        block = business_facts_block(facts)
        assert "ca. 39 EUR" in block
        assert "(~45 min)" in block
        assert "[not bookable online" in block
        assert "[NOT OFFERED — never quote a price, never book]" in block

    def test_booking_refusal_matrix(self) -> None:
        inactive = FactIndex.from_facts(_facts(active=False))
        assert "nicht angeboten" in (booking_refusal(inactive, "Damenhaarschnitt", "de") or "")

        not_bookable = FactIndex.from_facts(_facts(bookable=False))
        refusal = booking_refusal(not_bookable, "Damenhaarschnitt", "de")
        assert refusal is not None and "rufen" in refusal

        ok = FactIndex.from_facts(_facts())
        assert booking_refusal(ok, "Damenhaarschnitt", "de") is None
        assert booking_refusal(ok, "something unknown", "de") is None

        ambiguous = FactIndex.from_facts(
            {
                "services": [
                    {"name": "Damenhaarschnitt", "active": False},
                    {"name": "Herrenschnitt", "active": False},
                ]
            }
        )
        assert booking_refusal(ambiguous, "schnitt", "de") is None

    def test_service_duration_from_owner_record(self) -> None:
        index = FactIndex.from_facts(_facts())
        assert service_duration(index, "Damenhaarschnitt") == 45
        inactive = FactIndex.from_facts(_facts(active=False))
        assert service_duration(inactive, "Damenhaarschnitt") is None
        no_duration = FactIndex.from_facts(_facts(duration_minutes=None))
        assert service_duration(no_duration, "Damenhaarschnitt") is None


# --------------------------------------------------------------------------------------
# runtime: the conversation enforces eligibility and duration outside the model
# --------------------------------------------------------------------------------------


class TestBookingRuntime:
    def _session(self, facts: dict[str, Any]) -> AgentSession:
        config = AgentSessionConfig(
            agent_id=str(uuid.uuid4()),
            agent_name="Catalogue Agent",
            tenant_id=str(uuid.uuid4()),
            default_language="de",
            supported_languages=["de"],
            business_facts=facts,
            enabled_tools=["book_appointment", "list_available_slots"],
            permissions=frozenset({"*"}),
        )

        class _RouterStub:
            async def complete(self, *_a: Any, **_k: Any) -> Any:
                raise AssertionError("the model must not be consulted by _execute_tool")

        return AgentSession(
            config,
            router=_RouterStub(),  # type: ignore[arg-type]
            tools=get_tool_registry(),
        )

    @pytest.mark.asyncio
    async def test_duration_defaults_from_service_record(self) -> None:
        session = self._session(_facts())
        start = datetime.now(UTC) + timedelta(days=3)
        execution = await session._execute_tool(
            ToolCall(
                id=f"c-{uuid.uuid4().hex[:8]}",
                name="book_appointment",
                arguments={"start_at": start.isoformat(), "service": "Damenhaarschnitt"},
            )
        )
        # requires_confirmation → the pending proposal carries the OWNER's duration
        assert execution.result.get("pending_confirmation") is True
        assert execution.arguments.get("duration_minutes") == 45

    @pytest.mark.asyncio
    async def test_inactive_service_booking_refused_before_confirmation(self) -> None:
        session = self._session(_facts(active=False))
        start = datetime.now(UTC) + timedelta(days=3)
        execution = await session._execute_tool(
            ToolCall(
                id=f"c-{uuid.uuid4().hex[:8]}",
                name="book_appointment",
                arguments={"start_at": start.isoformat(), "service": "Damenhaarschnitt"},
            )
        )
        assert execution.ok is False
        assert execution.error == "service_not_bookable"
        assert "nicht angeboten" in (execution.spoken or "")
        # nothing became pending — an ineligible service never reaches confirmation
        assert session._pending_action is None

    @pytest.mark.asyncio
    async def test_explicit_duration_is_never_overwritten(self) -> None:
        session = self._session(_facts())
        start = datetime.now(UTC) + timedelta(days=3)
        execution = await session._execute_tool(
            ToolCall(
                id=f"c-{uuid.uuid4().hex[:8]}",
                name="book_appointment",
                arguments={
                    "start_at": start.isoformat(),
                    "service": "Damenhaarschnitt",
                    "duration_minutes": 30,
                },
            )
        )
        assert execution.arguments.get("duration_minutes") == 30
