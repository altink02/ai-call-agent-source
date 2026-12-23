"""Phase 3.1 §3 — factual accuracy foundation (structured business facts).

Simulated tests: they prove that owner-maintained exact values reach the prompt
unchanged, that dated exceptions override weekly hours, that unknowns trigger the
callback rule, and that the whole feature is generic (no benchmark business is
hard-coded). Model behaviour on real inference is WorkBuddy's benchmark run.
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from typing import Any

from app.agent.prompt import PromptInputs, build_system_prompt, business_facts_block


def _inputs(**overrides: Any) -> PromptInputs:
    base: dict[str, Any] = {
        "agent_name": "Testagent",
        "default_language": "de",
        "supported_languages": ["de"],
        "output_language": "de",
    }
    base.update(overrides)
    return PromptInputs(**base)


BIKE_FACTS = {
    "services": [
        {"name": "Inspection", "price": "49.90", "currency": "EUR", "notes": "basic"},
        {"name": "Wheel true", "price": "", "currency": "EUR", "notes": "ask shop"},
    ],
    "opening_hours": {"mon": "09:00-18:00", "sat": "10:00-14:00", "sun": "closed"},
    "exceptions": [
        {"date": "2026-12-25", "label": "Christmas", "closed": True, "hours": ""},
        {"date": "2026-01-02", "label": "Short day", "closed": False, "hours": "10:00-13:00"},
    ],
}


class TestBusinessFactsPrompt:
    def test_exact_price_is_quoted_verbatim(self) -> None:
        block = business_facts_block(BIKE_FACTS)
        assert "Inspection: 49.90 EUR" in block
        # String preservation: never rounded to 50, never parsed as a number.
        assert "49.90" in block
        assert "Wheel true: price not set" in block

    def test_hours_and_exceptions_render(self) -> None:
        block = business_facts_block(BIKE_FACTS)
        assert "Monday: 09:00-18:00" in block
        assert "Sunday: closed" in block
        assert "2026-12-25 (Christmas): CLOSED" in block
        assert "2026-01-02 (Short day): 10:00-13:00" in block
        assert "exception date always overrides the weekly hours" in block

    def test_no_invention_rules_present(self) -> None:
        block = business_facts_block(BIKE_FACTS)
        assert "EXACTLY as written" in block
        assert "never calculate, round, discount or invent" in block
        assert "offer a callback" in block

    def test_prompt_includes_facts_section(self) -> None:
        prompt = build_system_prompt(_inputs(business_facts=BIKE_FACTS))
        assert "Business facts (authoritative)" in prompt
        assert "Inspection: 49.90 EUR" in prompt

    def test_prompt_without_facts_has_no_section(self) -> None:
        prompt = build_system_prompt(_inputs(business_facts={}))
        assert "Business facts (authoritative)" not in prompt
        assert business_facts_block({}) == ""

    def test_natural_conversation_rules_in_both_styles(self) -> None:
        """Phase 3.1 §6: unexpected questions, memory of the caller's answers
        and objection handling are in BOTH style variants (compaction must not
        drop them)."""
        from app.agent.prompt import TELEPHONE_STYLE, TELEPHONE_STYLE_COMPACT

        for style in (TELEPHONE_STYLE, TELEPHONE_STYLE_COMPACT):
            assert "unexpected" in style
            assert "already told you" in style
            assert "objections" in style.lower()

    def test_arbitrary_business_not_hard_coded(self) -> None:
        """The feature must serve any business — no salon benchmark in code."""
        facts = {
            "services": [{"name": "Dental cleaning", "price": "120", "currency": "CHF"}],
            "opening_hours": {},
            "exceptions": [],
        }
        block = business_facts_block(facts)
        assert "Dental cleaning: 120 CHF" in block
        from pathlib import Path as _Path

        source = _Path("apps/api/app/agent/prompt.py").read_text(encoding="utf-8")
        assert "Dauerwelle" not in source
        assert "Friseur" not in source


class TestBusinessFactsApi:
    def test_patch_roundtrip_and_preview(
        self, client: Any, admin_session: dict[str, str], agent_id: str
    ) -> None:
        payload = {
            "business_facts": {
                "services": [{"name": "Tune-up", "price": "79", "currency": "EUR"}],
                "opening_hours": {"tue": "10:00-16:00"},
                "exceptions": [{"date": "2026-05-01", "label": "Labour Day", "closed": True}],
            }
        }
        patched = client.patch(
            f"/api/v1/agents/{agent_id}", headers=admin_session, json=payload
        )
        assert patched.status_code == 200, patched.text
        facts = patched.json()["business_facts"]
        assert facts["services"][0]["price"] == "79"
        assert facts["opening_hours"]["tue"] == "10:00-16:00"
        assert facts["exceptions"][0]["closed"] is True

        preview = client.get(
            f"/api/v1/agents/{agent_id}/prompt-preview", headers=admin_session
        )
        assert preview.status_code == 200, preview.text
        prompt = preview.json()["system_prompt"]
        assert "Tune-up: 79 EUR" in prompt
        assert "2026-05-01 (Labour Day): CLOSED" in prompt

        # Clearing is a full replace, not a merge with stale rows.
        cleared = client.patch(
            f"/api/v1/agents/{agent_id}",
            headers=admin_session,
            json={"business_facts": {"services": [], "opening_hours": {}, "exceptions": []}},
        )
        assert cleared.status_code == 200, cleared.text
        assert cleared.json()["business_facts"]["services"] == []

    def test_create_accepts_business_facts(self, client: Any, admin_session: dict[str, str]) -> None:
        """Round-2 defect D13: AgentCreate used to silently drop business_facts."""
        payload = {
            "name": f"Facts Create {uuid.uuid4().hex[:6]}",
            "template": "customer_support",
            "default_language": "de",
            "supported_languages": ["de", "en"],
            "business_facts": {
                "services": [
                    {
                        "name": "Damenhaarschnitt",
                        "price": "39",
                        "currency": "EUR",
                        "aliases": ["women's haircut"],
                    }
                ],
                "opening_hours": {"mon": "09:00-17:00"},
                "exceptions": [],
                "discounts": [{"description": "10% student discount", "conditions": "Mon-Thu"}],
            },
        }
        created = client.post("/api/v1/agents", headers=admin_session, json=payload)
        assert created.status_code == 201, created.text
        facts = created.json()["business_facts"]
        assert facts["services"][0]["aliases"] == ["women's haircut"]
        assert facts["discounts"][0]["description"] == "10% student discount"

        preview = client.get(
            f"/api/v1/agents/{created.json()['id']}/prompt-preview", headers=admin_session
        )
        assert preview.status_code == 200, preview.text
        prompt = preview.json()["system_prompt"]
        assert "also called: women's haircut" in prompt
        assert "10% student discount" in prompt

    def test_rejects_malformed_facts(
        self, client: Any, admin_session: dict[str, str], agent_id: str
    ) -> None:
        response = client.patch(
            f"/api/v1/agents/{agent_id}",
            headers=admin_session,
            json={"business_facts": {"services": "not-a-list"}},
        )
        assert response.status_code == 422, response.text

    def test_session_config_carries_facts(self) -> None:
        from app.api.v1.agents import _session_config

        agent = SimpleNamespace(
            id="a1",
            name="A",
            company_facts="",
            business_facts={"services": [{"name": "X", "price": "1"}]},
            system_prompt="",
            greeting="",
            ending="",
            default_language="de",
            supported_languages=["de"],
            address_form="Sie",
            albanian_variant="auto",
            response_style="concise",
            temperature=0.4,
            max_tokens=220,
            max_call_seconds=600,
            silence_timeout_seconds=12,
            disclosure_required=False,
            disclosure_text="",
            recording_notice_text="",
            recording_mode="off",
            custom_vocabulary=[],
            pronunciation_lexicon={},
            timezone="Europe/Berlin",
            llm_model_key=None,
            playbook={},
            instructions={},
            agent_rules={},
        )
        principal = SimpleNamespace(
            tenant_id="00000000-0000-0000-0000-000000000001",
            permissions=frozenset(),
        )
        config = _session_config(agent, principal, [])
        assert config.business_facts["services"][0]["price"] == "1"
