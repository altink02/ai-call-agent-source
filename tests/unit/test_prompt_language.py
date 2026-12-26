"""The system prompt must speak the conversation's output language, not only the default one.

Regression: a 1.7B local model answered English and Albanian callers in German because the
default disclosure sentence was always German even when the conversation language was English
or Albanian. Phase 2 added the explicit ``output_language`` directive; these tests pin the
directive and the language-aware default disclosure.
"""

from __future__ import annotations

from app.agent.prompt import PromptInputs, build_system_prompt


def _inputs(**overrides) -> PromptInputs:
    base = {
        "agent_name": "Reception",
        "default_language": "de",
        "supported_languages": ["de", "sq", "en"],
        "disclosure_required": True,
    }
    base.update(overrides)
    return PromptInputs(**base)


def test_output_language_is_stated_and_disclosure_is_localized() -> None:
    prompt = build_system_prompt(_inputs(output_language="en"))
    assert "OUTPUT LANGUAGE FOR THIS CONVERSATION: English (en)" in prompt
    assert "I am an automated voice assistant." in prompt
    assert "Ich bin ein automatischer Sprachassistent" not in prompt


def test_albanian_conversation_gets_albanian_disclosure() -> None:
    prompt = build_system_prompt(_inputs(output_language="sq"))
    assert "OUTPUT LANGUAGE FOR THIS CONVERSATION: Albanian (Shqip) (sq)" in prompt
    assert "Jam një asistent automatik zanor." in prompt


def test_default_language_prompt_keeps_german_disclosure_without_output_language() -> None:
    prompt = build_system_prompt(_inputs())
    assert "OUTPUT LANGUAGE FOR THIS CONVERSATION" not in prompt
    assert (
        'say exactly this, then continue: "Ich bin ein automatischer Sprachassistent. '
        'Das Gespräch wird nicht von einer Person geführt."'
    ) in prompt


def test_custom_disclosure_text_still_wins() -> None:
    prompt = build_system_prompt(
        _inputs(output_language="en", disclosure_text="Custom English notice.")
    )
    assert "Custom English notice." in prompt
    assert "I am an automated voice assistant." not in prompt


def test_only_active_language_rules_are_included() -> None:
    """A German session must not carry Albanian/English rule blocks (~350 wasted tokens)."""
    de_prompt = build_system_prompt(_inputs(output_language="de"))
    assert "Deutsch-Regeln (verbindlich)" in de_prompt
    assert "Rregulla për shqipen" not in de_prompt
    assert "English rules (binding)" not in de_prompt

    en_prompt = build_system_prompt(_inputs(output_language="en"))
    assert "English rules (binding)" in en_prompt
    assert "Deutsch-Regeln (verbindlich)" not in en_prompt

    sq_prompt = build_system_prompt(_inputs(output_language="sq"))
    assert "Rregulla për shqipen" in sq_prompt
    assert "Deutsch-Regeln (verbindlich)" not in sq_prompt
    # platform safety is never dropped
    assert "Safety and policy:" in sq_prompt


def test_localized_default_greetings() -> None:
    from app.agent.conversation import _default_greeting

    assert _default_greeting("Salon", "en").startswith("Hello")
    assert "Përshëndetje" in _default_greeting("Salon", "sq")
    assert _default_greeting("Salon", "de").startswith("Guten Tag")


# --- V2 review round 2: natural spoken conversation rules ---------------------------


def test_german_rules_cover_greeting_once_filler_free_and_names() -> None:
    prompt = build_system_prompt(_inputs())
    assert "NUR einmal zu Gesprächsbeginn" in prompt
    assert "Keine Fülllaute" in prompt
    assert "Namen und Adressen in natürlichen Gruppen" in prompt
    assert "kontextbezogen" in prompt
    assert "Niemals behaupten, ein Mensch zu sein" in prompt


def test_us_english_rules_cover_style_greeting_and_filler() -> None:
    prompt = build_system_prompt(_inputs(output_language="en"))
    assert "US style" in prompt
    assert '"$39" -> "thirty-nine dollars"' in prompt
    assert "Greet once at the start" in prompt
    assert 'No hesitation sounds ("uh", "um")' in prompt
    assert "Never claim to be a human being" in prompt
    assert "context-aware" in prompt


def test_albanian_rules_cover_greeting_filler_and_gheg_variant() -> None:
    prompt = build_system_prompt(_inputs(output_language="sq", albanian_variant="gheg"))
    assert "vetëm një herë në fillim" in prompt
    assert "Pa tinguj hezitimi" in prompt
    assert "gheg (Kosovë)" in prompt
    assert "Mos pretendohu kurrë se je njeri" in prompt
    # exactly one variant directive — no duplicated guidance
    assert prompt.count("Varianti:") == 1


def test_telephone_style_pauses_and_human_claim_rules() -> None:
    prompt = build_system_prompt(_inputs())
    assert "Greet once at the start of the call" in prompt
    assert "one natural pause" in prompt
    assert "Never claim to be a human being" in prompt
    assert "No hesitation sounds" in prompt


def test_compact_style_keeps_the_mandatory_natural_speech_rules() -> None:
    prompt = build_system_prompt(_inputs(compact=True))
    assert "Greet once" in prompt
    assert "No hesitation sounds" in prompt
    assert "Never claim to be a human being" in prompt


def test_identity_states_automated_not_human() -> None:
    prompt = build_system_prompt(_inputs())
    assert "an automated telephone agent" in prompt
    assert "not a human being" in prompt
