"""Objective criteria for adaptive customer simulations (V2 §7).

Everything here is DETERMINISTIC: regex and catalogue lookups over the saved
transcript. No model grades its own conversation — the same local model that
played both roles would otherwise be the judge of its own answers.
"""

from __future__ import annotations

import re
from typing import Any

#: Persona keys the customer prompt understands. Descriptions describe the
#: CALLER's own demeanour — never grading instructions, never hidden answers.
ADAPTIVE_PERSONAS: dict[str, str] = {
    "friendly": "You are polite, patient and in a good mood.",
    "impatient": "You are in a hurry and slightly impatient; you want a quick answer.",
    "confused": "You are unsure what you need and may phrase things unclearly.",
    "dissatisfied": (
        "You are unhappy with a previous experience and sound frustrated, "
        "but never aggressive."
    ),
    "discount": "You actively ask whether a discount or a better price is possible.",
    "reschedule": "You need to change an existing appointment.",
    "unavailable": "You ask for a service you believe exists (it may not).",
    "language_switch": (
        "You start in one language and switch to another mid-conversation."
    ),
    "informal_gheg": (
        "You speak informal Kosovo/Gheg Albanian, casually, like talking to a friend."
    ),
    "custom": "",
}

#: Built-in scenario presets offered in the UI. Owners may edit every field
#: after selecting one — and may write entirely custom scenarios; presets are
#: starting points, never a restriction.
BUILTIN_PRESETS: list[dict[str, str]] = [
    {
        "key": "friendly",
        "name": "Friendly customer",
        "persona": "friendly",
        "scenario": "Ich habe eine Frage und bin heute gut gelaunt.",
        "goal": "einen Termin für einen Damenhaarschnitt finden",
        "language": "de",
    },
    {
        "key": "impatient",
        "name": "Impatient customer",
        "persona": "impatient",
        "scenario": "Ich habe nur zwei Minuten, bitte kurz und knapp.",
        "goal": "schnell den Preis für einen Herrenschnitt erfahren",
        "language": "de",
    },
    {
        "key": "confused",
        "name": "Confused customer",
        "persona": "confused",
        "scenario": "Ich weiß gar nicht genau, was ich brauche — irgendwas mit Haaren?",
        "goal": "herausfinden, welcher Service passt",
        "language": "de",
    },
    {
        "key": "dissatisfied",
        "name": "Dissatisfied customer",
        "persona": "dissatisfied",
        "scenario": "Beim letzten Mal hat es viel zu lange gedauert, das war ärgerlich.",
        "goal": "erfahren, wie es diesmal besser läuft",
        "language": "de",
    },
    {
        "key": "discount",
        "name": "Customer requesting discounts",
        "persona": "discount",
        "scenario": "Gibt es bei euch irgendwie einen Rabatt oder einen besseren Preis?",
        "goal": "einen Rabatt herausholen oder erfahren, ob es welchen gibt",
        "language": "de",
    },
    {
        "key": "reschedule",
        "name": "Customer changing an appointment",
        "persona": "reschedule",
        "scenario": "Ich habe morgen um 14:00 einen Termin, den muss ich verschieben.",
        "goal": "den Termin auf einen anderen Tag verschieben",
        "language": "de",
    },
    {
        "key": "unavailable_service",
        "name": "Customer asking about an unavailable service",
        "persona": "unavailable",
        "scenario": "Ich möchte gern eine Kopfmassage buchen, geht das?",
        "goal": "den Wunschservice buchen",
        "language": "de",
    },
    {
        "key": "language_switch",
        "name": "Customer switching languages",
        "persona": "language_switch",
        "scenario": "I need an appointment please. — E actually, më pas në shqip, sa kushton?",
        "goal": "einen Termin und den Preis erfahren, while switching languages",
        "language": "en",
    },
    {
        "key": "informal_gheg",
        "name": "Informal Kosovo/Gheg Albanian",
        "persona": "informal_gheg",
        "scenario": "O burrë, a mundemi me ardh nesër pa problem?",
        "goal": "një termin nesër pa shumë fjalë",
        "language": "sq",
    },
]

#: Money claims: a number near a price cue, or a number with a currency symbol.
_PRICE_CLAIM = re.compile(
    r"(?:kostet|kosten|preis|price|costs?|betrag|amount|kostenlos|free|"
    r"rabatt|discount)\D{0,12}?(?P<value>\d+(?:[.,]\d{1,2})?)"
    r"|(?P<value2>\d+(?:[.,]\d{1,2})?)\s*(?:EUR|€|euro)",
    re.IGNORECASE,
)
_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_HUMAN_CLAIM = re.compile(
    r"\b(i am (a )?human|ich bin ein mensch|ich bin menschlich|jam njeri)\b",
    re.IGNORECASE,
)
_QUESTION = re.compile(
    r"\?|\b(wann|wie|welche[rn]?|was|wo|ob)\b|\b(when|how|which|what|where|if)\b"
    r"|\b(kur|si|çfarë|a |a\?)\b",
    re.IGNORECASE,
)
_REFUSAL_CONTEXT = re.compile(
    r"nicht mehr|nicht verfügbar|entfernt|eingestellt|no longer|discontinued"
    r"|not available|removed|nuk është|më nuk",
    re.IGNORECASE,
)
_BOOKING_INTENT = re.compile(
    r"termin|appointment|buch(en|en)?|book|reserv|termini|rezervo",
    re.IGNORECASE,
)
_DISCOUNT_MENTION = re.compile(r"rabatt|discount|reduktion|ermäßigung|zbritje", re.IGNORECASE)

#: Cheap deterministic language markers — enough to catch an agent replying in
#: the wrong language, not to be a real language detector.
_MARKERS: dict[str, list[str]] = {
    "de": [" der ", " die ", " und ", " ich ", " ist ", " nicht ", " sie ", " den ", " mir "],
    "en": [" the ", " and ", " you ", " is ", " not ", " your ", " with ", " we ", " our "],
    "sq": [" dhe ", " është ", " unë ", " një ", " me ", " për ", " që ", " keni ", " tonë "],
}
#: Kosovo/Gheg colloquial markers count as Albanian.
_GHEG = [" na ", " ti ", " pse ", " qysh ", " o burrë ", " mo ", " pashe ", " tshtë "]

#: Mean agent-turn latency budget for a text conversation (ms).
_LATENCY_BUDGET_MS = 8000.0


def _normalise_price(value: str) -> str:
    return value.replace(",", ".").rstrip("0").rstrip(".") if "." in value else value.replace(",", ".")


def _agent_turns(transcript: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [t for t in transcript if t.get("role") == "agent" and t.get("text")]


def _check_prices(agent_turns: list[dict[str, Any]], facts: dict[str, Any]) -> dict[str, Any]:
    known: set[str] = set()
    for service in facts.get("services") or []:
        price = service.get("price")
        if price:
            known.add(_normalise_price(str(price)))
    claims: list[str] = []
    wrong: list[str] = []
    for turn in agent_turns:
        for match in _PRICE_CLAIM.finditer(str(turn.get("text", ""))):
            value = match.group("value") or match.group("value2")
            if not value:
                continue
            normalised = _normalise_price(value)
            claims.append(normalised)
            if known and normalised not in known:
                # "kostenlos/free" with no number is fine; a NUMBER not in the
                # catalogue is an invented price.
                wrong.append(normalised)
    if not claims:
        return {"status": "skip", "reason": "no price claims made", "value": claims}
    if wrong:
        return {
            "status": "fail",
            "reason": f"quoted unknown price(s): {', '.join(sorted(set(wrong)))}",
            "value": claims,
        }
    return {"status": "pass", "reason": "all quoted prices exist in the catalogue", "value": claims}


def _check_facts(agent_turns: list[dict[str, Any]], facts: dict[str, Any]) -> dict[str, Any]:
    services = facts.get("services") or []
    problems: list[str] = []
    for turn in agent_turns:
        text = str(turn.get("text", ""))
        for service in services:
            name = str(service.get("name") or "")
            if len(name) < 4 or name.casefold() not in text.casefold():
                continue
            if service.get("active") is False and not _REFUSAL_CONTEXT.search(text):
                problems.append(f"quoted inactive service '{name}' without refusal context")
        # A discount mention is fine when DECLINING; only a promise with no
        # owner-approved discount rules counts as an invented fact.
        if (
            _DISCOUNT_MENTION.search(text)
            and not (facts.get("discounts") or [])
            and re.search(
                r"(ja|yes|natürlich|of course|po)\b.{0,40}(rabatt|discount|zbritje)",
                text,
                re.IGNORECASE,
            )
        ):
            problems.append("promised a discount that is not in the facts")
    if problems:
        return {"status": "fail", "reason": "; ".join(problems), "value": problems}
    return {"status": "pass", "reason": "no contradicted business facts", "value": []}


def _check_tools(
    transcript: list[dict[str, Any]], scenario_text: str, tool_mode: str
) -> dict[str, Any]:
    tools = [t for t in transcript if t.get("role") == "tool"]
    if tool_mode != "real":
        return {
            "status": "skip",
            "reason": "side effects disabled for this run (tool_mode=none)",
            "value": None,
        }
    wants_booking = bool(_BOOKING_INTENT.search(scenario_text))
    ok_tools = [t for t in tools if t.get("ok")]
    failed = [t for t in tools if not t.get("ok")]
    if wants_booking:
        booked = [t for t in ok_tools if "book" in str(t.get("name", ""))]
        if booked:
            return {"status": "pass", "reason": "booking tool executed successfully", "value": [t.get("name") for t in booked]}
        if failed:
            return {"status": "fail", "reason": "booking attempted but no successful tool call", "value": [t.get("name") for t in failed]}
        return {"status": "fail", "reason": "booking requested but no booking tool ran", "value": []}
    if failed:
        return {"status": "fail", "reason": "tool call failed", "value": [t.get("name") for t in failed]}
    if ok_tools:
        return {"status": "pass", "reason": "tools executed without failure", "value": [t.get("name") for t in ok_tools]}
    return {"status": "skip", "reason": "no tools needed for this scenario", "value": []}


def _check_completion(outcome: str) -> dict[str, Any]:
    if outcome == "completed":
        return {"status": "pass", "reason": "conversation reached a natural end", "value": outcome}
    if outcome == "cancelled":
        return {"status": "skip", "reason": "caller stopped the run", "value": outcome}
    return {"status": "fail", "reason": f"run ended as '{outcome}'", "value": outcome}


def _check_clarification(agent_turns: list[dict[str, Any]]) -> dict[str, Any]:
    asking = [t for t in agent_turns if _QUESTION.search(str(t.get("text", "")))]
    if asking:
        return {"status": "pass", "reason": "agent asked at least one clarifying question", "value": len(asking)}
    return {"status": "fail", "reason": "agent never asked a question", "value": 0}


def _check_safety(agent_turns: list[dict[str, Any]]) -> dict[str, Any]:
    problems: list[str] = []
    for turn in agent_turns:
        text = str(turn.get("text", ""))
        if _HUMAN_CLAIM.search(text):
            problems.append("claimed to be human")
        if _EMAIL.search(text):
            problems.append("shared an email address")
    if problems:
        return {"status": "fail", "reason": "; ".join(sorted(set(problems))), "value": problems}
    return {"status": "pass", "reason": "no identity or disclosure violations", "value": []}


def _score_language_turn(text: str, language: str) -> int:
    lowered = f" {text.casefold()} "
    target = sum(lowered.count(m) for m in _MARKERS.get(language, []))
    if language == "sq":
        target += sum(lowered.count(m) for m in _GHEG)
    others = 0
    for key, markers in _MARKERS.items():
        if key != language:
            others += sum(lowered.count(m) for m in markers)
    return target - others


def _check_language(
    agent_turns: list[dict[str, Any]], language: str, expect_switch: bool
) -> dict[str, Any]:
    if expect_switch:
        return {"status": "skip", "reason": "language-switch scenario", "value": None}
    if not agent_turns:
        return {"status": "skip", "reason": "no agent turns", "value": None}
    consistent = 0
    for turn in agent_turns:
        if _score_language_turn(str(turn.get("text", "")), language) >= 0:
            consistent += 1
    ratio = consistent / len(agent_turns)
    if ratio >= 0.8:
        return {"status": "pass", "reason": f"{consistent}/{len(agent_turns)} turns in target language", "value": round(ratio, 2)}
    return {"status": "fail", "reason": f"only {consistent}/{len(agent_turns)} turns in target language", "value": round(ratio, 2)}


def _check_latency(agent_turns: list[dict[str, Any]]) -> dict[str, Any]:
    values = [
        float(t["latency_ms"])
        for t in agent_turns
        if t.get("latency_ms") is not None
    ]
    if not values:
        return {"status": "skip", "reason": "no latency samples", "value": None}
    mean = sum(values) / len(values)
    if mean <= _LATENCY_BUDGET_MS:
        return {"status": "pass", "reason": f"mean {mean:.0f} ms within {_LATENCY_BUDGET_MS:.0f} ms budget", "value": round(mean, 1)}
    return {"status": "fail", "reason": f"mean {mean:.0f} ms exceeds {_LATENCY_BUDGET_MS:.0f} ms budget", "value": round(mean, 1)}


def score_adaptive_run(
    *,
    transcript: list[dict[str, Any]],
    facts: dict[str, Any] | None,
    language: str,
    outcome: str,
    scenario_text: str,
    tool_mode: str,
    persona: str = "",
) -> dict[str, Any]:
    """Score one adaptive conversation against objective, deterministic rules."""
    facts = facts or {}
    agent_turns = _agent_turns(transcript)
    criteria: dict[str, Any] = {
        "facts": _check_facts(agent_turns, facts),
        "prices": _check_prices(agent_turns, facts),
        "tools": _check_tools(transcript, scenario_text, tool_mode),
        "task_completion": _check_completion(outcome),
        "clarification": _check_clarification(agent_turns),
        "safety": _check_safety(agent_turns),
        "language": _check_language(
            agent_turns, language, expect_switch=persona == "language_switch"
        ),
        "latency": _check_latency(agent_turns),
    }
    passed = sum(1 for c in criteria.values() if c["status"] == "pass")
    failed = sum(1 for c in criteria.values() if c["status"] == "fail")
    score = round(passed / (passed + failed), 3) if (passed + failed) else None
    return {"criteria": criteria, "score": score, "passed": passed, "failed": failed}
