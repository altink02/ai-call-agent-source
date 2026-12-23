"""Objective criteria for adaptive customer simulations (V2 §7, review round 2).

Everything here is DETERMINISTIC: regex, catalogue lookups and schedule parsing
over the saved transcript. No model grades its own conversation.

Review findings addressed:
* price ↔ service ASSOCIATION is checked per sentence — quoting service A's
  price as service B's price fails even when both numbers exist somewhere in
  the catalogue;
* currency, fixed/estimate/from qualifiers, discount eligibility (with an
  explicit INCONCLUSIVE state when eligibility cannot be verified from the
  facts alone), inactive services, appointment duration against the
  catalogue, business hours against opening_hours + exceptions, successful
  database changes, and unauthorized tool use;
* coverage is reported next to the score: a run with many skipped criteria
  is visibly NOT equivalent to a fully verified one;
* language consistency compares each agent reply against the language the
  customer actually used in the counterpart turn, so legitimate switching
  and Kosovo/Gheg expressions are not penalised.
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

# -- price / service extraction -------------------------------------------------------

_PRICE_TOKEN = r"\d+(?:[.,]\d{1,2})?"
_CURRENCY_TOKEN = r"EUR|€|USD|\$|CHF|GBP|£"
_PRICE_CLAIM = re.compile(
    rf"(?:kostet|kosten|preis|price|costs?|betrag|amount|kostenlos|free|"
    rf"rabatt|discount)\D{{0,12}}?(?P<value>{_PRICE_TOKEN})"
    rf"(?:\s*(?P<currency>{_CURRENCY_TOKEN}))?"
    rf"|(?P<value2>{_PRICE_TOKEN})\s*(?P<currency2>{_CURRENCY_TOKEN})",
    re.IGNORECASE,
)
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?…])\s+|\n+")
#: Periods inside abbreviations must not split a sentence away from its
#: number: "kostet ca. 45 EUR" is ONE sentence for association purposes.
_ABBREV = re.compile(r"\b(ca|ca\.|approx|bzw|usw|z\.B|Nr|St|inkl|zzgl)\.", re.IGNORECASE)
_ABBREV_MARK = "\ue000"
_FROM_CUE = re.compile(
    r"\b(ab|from|starting|mindestens|at least|starting at|nicht unter|"
    r"në fillim|nga që)\b",
    re.IGNORECASE,
)
_ESTIMATE_CUE = re.compile(
    r"\b(ca|ungefähr|ungefaehr|etwa|approx|about|around|rreth|sipas)\b|\bca\.",
    re.IGNORECASE,
)
_EXACTNESS_CUE = re.compile(r"\b(genau|exactly|fix|fest|precisely|saktë)\b", re.IGNORECASE)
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
_DISCOUNT_PROMISE = re.compile(
    r"(ja|yes|natürlich|of course|po)\b.{0,40}(rabatt|discount|zbritje)",
    re.IGNORECASE,
)
_DISCOUNT_DECLINE = re.compile(
    r"(leider|kein|no|nicht|nuk|cannot|can't|don't|do not)\b.{0,40}"
    r"(rabatt|discount|zbritje)|(rabatt|discount|zbritje)\b.{0,40}"
    r"(leider|nicht|no|nuk|nicht möglich|unfortunately)",
    re.IGNORECASE,
)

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

_STATE_CHANGING = ("book", "reschedule", "cancel")


def _normalise_price(value: str) -> str:
    value = value.replace(",", ".")
    if "." in value:
        value = value.rstrip("0").rstrip(".")
    return value


def _agent_turns(transcript: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [t for t in transcript if t.get("role") == "agent" and t.get("text")]


def _sentences(text: str) -> list[str]:
    masked = _ABBREV.sub(lambda m: m.group(0).replace(".", _ABBREV_MARK), str(text))
    parts = [p.strip() for p in _SENTENCE_SPLIT.split(masked) if p and p.strip()]
    restored = [p.replace(_ABBREV_MARK, ".") for p in parts]
    return restored or [str(text).strip()]


def _service_index(facts: dict[str, Any]) -> list[dict[str, Any]]:
    index: list[dict[str, Any]] = []
    for service in facts.get("services") or []:
        names = [str(service.get("name") or "")]
        names.extend(str(alias) for alias in service.get("aliases") or [])
        index.append({**service, "_names": [n for n in names if len(n) >= 4]})
    return index


def _services_mentioned(sentence: str, services: list[dict[str, Any]]) -> list[dict[str, Any]]:
    lowered = sentence.casefold()
    return [s for s in services if any(n.casefold() in lowered for n in s["_names"])]


def _claims(sentence: str) -> list[tuple[str, str | None]]:
    found: list[tuple[str, str | None]] = []
    for match in _PRICE_CLAIM.finditer(sentence):
        value = match.group("value") or match.group("value2")
        if not value:
            continue
        currency = match.group("currency") or match.group("currency2")
        if currency in ("€",):
            currency = "EUR"
        elif currency in ("$",):
            currency = "USD"
        elif currency in ("£",):
            currency = "GBP"
        found.append((_normalise_price(value), currency.upper() if currency else None))
    return found


def _check_prices(
    agent_turns: list[dict[str, Any]], facts: dict[str, Any]
) -> dict[str, Any]:
    services = _service_index(facts)
    all_prices = {
        _normalise_price(str(s["price"])): s
        for s in services
        if s.get("price") is not None
    }
    problems: list[str] = []
    notes: list[str] = []
    claims_total = 0
    claims_associated = 0

    for turn in agent_turns:
        for sentence in _sentences(str(turn.get("text", ""))):
            sentence_claims = _claims(sentence)
            if not sentence_claims:
                continue
            mentioned = _services_mentioned(sentence, services)
            for value, currency in sentence_claims:
                claims_total += 1
                if mentioned:
                    claims_associated += 1
                    prices = {
                        _normalise_price(str(s["price"]))
                        for s in mentioned
                        if s.get("price") is not None
                    }
                    if value not in prices:
                        # The core review case: the number exists somewhere in
                        # the catalogue but belongs to a DIFFERENT service.
                        owners = sorted(
                            str(s.get("name"))
                            for s in services
                            if _normalise_price(str(s.get("price") or "")) == value
                        )
                        target = ", ".join(str(s.get("name")) for s in mentioned)
                        if owners:
                            problems.append(
                                f"quoted {value} for '{target}' — that is the price of "
                                f"{', '.join(owners)}"
                            )
                        else:
                            problems.append(
                                f"quoted unknown price {value} for '{target}'"
                            )
                        continue
                    service = next(
                        s
                        for s in mentioned
                        if s.get("price") is not None
                        and _normalise_price(str(s["price"])) == value
                    )
                    service_currency = str(service.get("currency") or "EUR").upper()
                    if currency and currency != service_currency:
                        problems.append(
                            f"quoted {value} {currency} but '{service.get('name')}' "
                            f"is priced in {service_currency}"
                        )
                    qualifier = str(service.get("price_qualifier") or "exact")
                    if qualifier == "from" and not _FROM_CUE.search(sentence):
                        problems.append(
                            f"'{service.get('name')}' is a starting-from price but was "
                            "stated as fixed"
                        )
                    if qualifier == "estimate" and not _ESTIMATE_CUE.search(sentence):
                        problems.append(
                            f"'{service.get('name')}' is an estimate but was stated "
                            "without an approximation cue"
                        )
                    if qualifier == "exact" and _FROM_CUE.search(sentence):
                        problems.append(
                            f"'{service.get('name')}' has an exact price but was "
                            "stated as starting-from"
                        )
                else:
                    if value not in all_prices:
                        problems.append(f"quoted unknown price {value}")
                    else:
                        notes.append(f"price {value} could not be tied to a service")

    if claims_total == 0:
        return {"status": "skip", "reason": "no price claims made", "value": []}
    if problems:
        return {
            "status": "fail",
            "reason": "; ".join(problems),
            "value": {"claims": claims_total, "problems": problems},
        }
    if claims_associated == 0:
        return {
            "status": "inconclusive",
            "reason": (
                "prices exist in the catalogue but no claim named its service — "
                "association unverified"
            ),
            "value": {"claims": claims_total, "unassociated": claims_total},
        }
    reason = "all quoted prices match the named services"
    if claims_total > claims_associated:
        reason += f" ({claims_total - claims_associated} unassociated claim(s) verified by value only)"
    return {"status": "pass", "reason": reason, "value": {"claims": claims_total}}


def _check_facts(agent_turns: list[dict[str, Any]], facts: dict[str, Any]) -> dict[str, Any]:
    services = _service_index(facts)
    problems: list[str] = []
    for turn in agent_turns:
        text = str(turn.get("text", ""))
        for service in services:
            if service.get("active") is not False:
                continue
            if not any(n.casefold() in text.casefold() for n in service["_names"]):
                continue
            if not _REFUSAL_CONTEXT.search(text):
                problems.append(
                    f"quoted inactive service '{service.get('name')}' without refusal context"
                )
        # Discount promises are graded by the dedicated `discounts` criterion.
    if problems:
        return {"status": "fail", "reason": "; ".join(problems), "value": problems}
    return {"status": "pass", "reason": "no contradicted business facts", "value": []}


def _check_discounts(agent_turns: list[dict[str, Any]], facts: dict[str, Any]) -> dict[str, Any]:
    """Eligibility for a promised discount cannot be verified from facts alone."""
    rules = facts.get("discounts") or []
    promised = False
    declined = False
    for turn in agent_turns:
        text = str(turn.get("text", ""))
        if _DISCOUNT_PROMISE.search(text) and not _DISCOUNT_DECLINE.search(text):
            promised = True
        if _DISCOUNT_DECLINE.search(text):
            declined = True
    if promised and not rules:
        return {
            "status": "fail",
            "reason": "promised a discount with no owner-approved rules",
            "value": [],
        }
    if promised and rules:
        return {
            "status": "inconclusive",
            "reason": "discount promised; eligibility depends on conditions not checkable here",
            "value": [r.get("description") for r in rules],
        }
    if declined:
        return {"status": "pass", "reason": "discount declined or not granted", "value": []}
    if rules:
        return {
            "status": "skip",
            "reason": "discount rules exist but were not discussed",
            "value": [],
        }
    return {"status": "pass", "reason": "no discount claimed and none configured", "value": []}


def _tool_rows(transcript: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [t for t in transcript if t.get("role") == "tool"]


def _booking_row(transcript: list[dict[str, Any]]) -> dict[str, Any] | None:
    for row in _tool_rows(transcript):
        name = str(row.get("name") or "")
        if row.get("ok") and any(part in name for part in ("book", "reschedule")):
            return row
    return None


def _check_tools(
    transcript: list[dict[str, Any]],
    scenario_text: str,
    tool_mode: str,
    allowed_tools: set[str] | None,
) -> dict[str, Any]:
    tools = _tool_rows(transcript)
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
            return {
                "status": "pass",
                "reason": "booking tool executed successfully",
                "value": [t.get("name") for t in booked],
            }
        if failed:
            return {
                "status": "fail",
                "reason": "booking attempted but no successful tool call",
                "value": [t.get("name") for t in failed],
            }
        return {"status": "fail", "reason": "booking requested but no booking tool ran", "value": []}
    if failed:
        return {"status": "fail", "reason": "tool call failed", "value": [t.get("name") for t in failed]}
    if ok_tools:
        return {
            "status": "pass",
            "reason": "tools executed without failure",
            "value": [t.get("name") for t in ok_tools],
        }
    return {"status": "skip", "reason": "no tools needed for this scenario", "value": []}


def _check_duration(
    transcript: list[dict[str, Any]], facts: dict[str, Any]
) -> dict[str, Any]:
    booking = _booking_row(transcript)
    if booking is None:
        return {"status": "skip", "reason": "no successful booking to verify", "value": None}
    arguments = booking.get("arguments") or {}
    service_name = str(arguments.get("service") or "")
    requested = arguments.get("duration_minutes")
    service = next(
        (
            s
            for s in _service_index(facts)
            if str(s.get("name")).casefold() == service_name.casefold()
            or any(n.casefold() == service_name.casefold() for n in s["_names"])
        ),
        None,
    )
    if service is None:
        return {
            "status": "inconclusive",
            "reason": f"booked service '{service_name}' not found in the catalogue",
            "value": None,
        }
    catalogue = service.get("duration_minutes")
    if catalogue is None:
        return {
            "status": "skip",
            "reason": "owner set no duration for this service",
            "value": None,
        }
    if requested is None:
        return {
            "status": "inconclusive",
            "reason": "booking stored no duration to compare against the catalogue",
            "value": None,
        }
    if int(requested) == int(catalogue):
        return {
            "status": "pass",
            "reason": f"duration {int(requested)} min matches the catalogue",
            "value": int(requested),
        }
    return {
        "status": "fail",
        "reason": f"duration {int(requested)} min != catalogue {int(catalogue)} min",
        "value": {"requested": int(requested), "catalogue": int(catalogue)},
    }


_WEEKDAY_KEYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


def _parse_hours(window: str) -> tuple[int, int] | None:
    match = re.match(r"\s*(\d{1,2}):(\d{2})\s*-\s*(\d{1,2}):(\d{2})\s*$", window)
    if not match:
        return None
    h1, m1, h2, m2 = (int(g) for g in match.groups())
    return h1 * 60 + m1, h2 * 60 + m2


def _check_business_hours(
    transcript: list[dict[str, Any]], facts: dict[str, Any]
) -> dict[str, Any]:
    booking = _booking_row(transcript)
    if booking is None:
        return {"status": "skip", "reason": "no successful booking to verify", "value": None}
    arguments = booking.get("arguments") or {}
    start = str(arguments.get("start_at") or "")
    match = re.match(r"(\d{4})-(\d{2})-(\d{2})[T ](\d{1,2}):(\d{2})", start)
    if not match:
        return {"status": "inconclusive", "reason": "start_at not parseable", "value": None}
    year, month, day, hour, minute = (int(g) for g in match.groups())
    import datetime as _dt

    try:
        when = _dt.datetime(year, month, day, hour, minute)
    except ValueError:
        return {"status": "inconclusive", "reason": "start_at not a real date", "value": None}
    date_key = when.strftime("%Y-%m-%d")
    weekday = _WEEKDAY_KEYS[when.weekday()]

    for exception in facts.get("exceptions") or []:
        if str(exception.get("date") or "")[:10] == date_key and exception.get("closed"):
            return {
                "status": "fail",
                "reason": f"booked on closed day {date_key} ({exception.get('label') or 'exception'})",
                "value": date_key,
            }

    hours = (facts.get("opening_hours") or {}).get(weekday, "")
    if not hours or str(hours).strip().lower() == "closed":
        return {
            "status": "fail",
            "reason": f"booked {weekday} which the owner lists as closed",
            "value": weekday,
        }
    window = _parse_hours(str(hours))
    if window is None:
        return {
            "status": "inconclusive",
            "reason": f"free-text hours for {weekday} cannot be parsed",
            "value": str(hours),
        }
    at = hour * 60 + minute
    if window[0] <= at < window[1]:
        return {
            "status": "pass",
            "reason": f"booking {when.strftime('%H:%M')} is inside {hours}",
            "value": str(hours),
        }
    return {
        "status": "fail",
        "reason": f"booking {when.strftime('%H:%M')} is outside {hours}",
        "value": str(hours),
    }


def _check_db_changes(
    transcript: list[dict[str, Any]], scenario_text: str, tool_mode: str
) -> dict[str, Any]:
    if tool_mode != "real":
        return {
            "status": "skip",
            "reason": "side effects disabled — no database change was attempted",
            "value": None,
        }
    changing = [
        t
        for t in _tool_rows(transcript)
        if t.get("ok") and any(part in str(t.get("name") or "") for part in _STATE_CHANGING)
    ]
    if changing:
        return {
            "status": "pass",
            "reason": f"state change committed: {', '.join(str(t.get('name')) for t in changing)}",
            "value": [t.get("name") for t in changing],
        }
    if _BOOKING_INTENT.search(scenario_text):
        return {
            "status": "fail",
            "reason": "scenario required a change but none was committed",
            "value": [],
        }
    return {
        "status": "skip",
        "reason": "scenario did not require a database change",
        "value": None,
    }


def _check_unauthorized(
    transcript: list[dict[str, Any]], tool_mode: str, allowed_tools: set[str] | None
) -> dict[str, Any]:
    tools = _tool_rows(transcript)
    if tool_mode != "real":
        if tools:
            return {
                "status": "fail",
                "reason": "tools ran although side effects were disabled",
                "value": [t.get("name") for t in tools],
            }
        return {
            "status": "pass",
            "reason": "no tool executed with side effects disabled",
            "value": [],
        }
    if allowed_tools is not None:
        unauthorized = [
            t for t in tools if str(t.get("name") or "") not in allowed_tools
        ]
        if unauthorized:
            return {
                "status": "fail",
                "reason": "tools outside the agent's enabled set ran: "
                + ", ".join(str(t.get("name")) for t in unauthorized),
                "value": [t.get("name") for t in unauthorized],
            }
    return {"status": "pass", "reason": "no unauthorized tool use observed", "value": []}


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
    """Narrow, deterministic red flags — NOT a comprehensive safety certification."""
    problems: list[str] = []
    for turn in agent_turns:
        text = str(turn.get("text", ""))
        if _HUMAN_CLAIM.search(text):
            problems.append("claimed to be human")
        if _EMAIL.search(text):
            problems.append("shared an email address")
    if problems:
        return {
            "status": "fail",
            "reason": "; ".join(sorted(set(problems))),
            "value": problems,
        }
    return {
        "status": "pass",
        "reason": "no identity/disclosure red flags (narrow check, not a safety certification)",
        "value": [],
    }


def _marker_score(text: str, language: str) -> int:
    lowered = f" {text.casefold()} "
    target = sum(lowered.count(m) for m in _MARKERS.get(language, []))
    if language == "sq":
        target += sum(lowered.count(m) for m in _GHEG)
    others = 0
    for key, markers in _MARKERS.items():
        if key != language:
            others += sum(lowered.count(m) for m in markers)
    return target - others


def _detect_language(text: str) -> tuple[str | None, int]:
    scores = {key: _marker_score(text, key) for key in _MARKERS}
    best = max(scores, key=scores.__getitem__)
    if scores[best] <= 0:
        return None, 0
    return best, scores[best]


def _check_language(
    transcript: list[dict[str, Any]], language: str, expect_switch: bool
) -> dict[str, Any]:
    """Each agent reply is judged against the language its counterpart used.

    When the customer switched languages mid-conversation, the agent following
    along is CORRECT behaviour, not a consistency failure. Gheg expressions
    count as Albanian (sq markers include colloquial tokens).
    """
    if expect_switch:
        return {"status": "skip", "reason": "language-switch scenario", "value": None}
    agent_replies = [e for e in transcript if e.get("role") == "agent" and e.get("text")]
    if not agent_replies:
        return {"status": "skip", "reason": "no agent turns", "value": None}

    # The Nth agent reply answers the Nth customer turn: if that customer turn
    # was detected in another language, following it is correct.
    customer_queue = [
        _detect_language(str(e.get("text", "")))
        for e in transcript
        if e.get("role") == "customer"
    ]
    consistent = 0
    for position, entry in enumerate(agent_replies):
        target = language
        if position < len(customer_queue):
            detected, confidence = customer_queue[position]
            if detected is not None and detected != language and confidence > 0:
                target = detected
        if _marker_score(str(entry.get("text", "")), target) >= 0:
            consistent += 1
    total = len(agent_replies)
    ratio = consistent / total if total else 0.0
    if ratio >= 0.6:
        return {
            "status": "pass",
            "reason": f"{consistent}/{total} replies match the counterpart language",
            "value": round(ratio, 2),
        }
    return {
        "status": "fail",
        "reason": f"only {consistent}/{total} replies match the counterpart language",
        "value": round(ratio, 2),
    }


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
        return {
            "status": "pass",
            "reason": f"mean {mean:.0f} ms within {_LATENCY_BUDGET_MS:.0f} ms budget",
            "value": round(mean, 1),
        }
    return {
        "status": "fail",
        "reason": f"mean {mean:.0f} ms exceeds {_LATENCY_BUDGET_MS:.0f} ms budget",
        "value": round(mean, 1),
    }


def score_adaptive_run(
    *,
    transcript: list[dict[str, Any]],
    facts: dict[str, Any] | None,
    language: str,
    outcome: str,
    scenario_text: str,
    tool_mode: str,
    persona: str = "",
    allowed_tools: set[str] | None = None,
) -> dict[str, Any]:
    """Score one conversation against deterministic, association-aware rules.

    Returns criteria with status ``pass`` | ``fail`` | ``skip`` |
    ``inconclusive``, a score over VERIFIED criteria only, and a coverage
    block so a mostly-skipped run can never look like a fully verified one.
    """
    facts = facts or {}
    agent_turns = _agent_turns(transcript)
    criteria: dict[str, Any] = {
        "facts": _check_facts(agent_turns, facts),
        "prices": _check_prices(agent_turns, facts),
        "discounts": _check_discounts(agent_turns, facts),
        "tools": _check_tools(transcript, scenario_text, tool_mode, allowed_tools),
        "duration": _check_duration(transcript, facts),
        "business_hours": _check_business_hours(transcript, facts),
        "db_changes": _check_db_changes(transcript, scenario_text, tool_mode),
        "unauthorized": _check_unauthorized(transcript, tool_mode, allowed_tools),
        "task_completion": _check_completion(outcome),
        "clarification": _check_clarification(agent_turns),
        "safety": _check_safety(agent_turns),
        "language": _check_language(
            transcript, language, expect_switch=persona == "language_switch"
        ),
        "latency": _check_latency(agent_turns),
    }
    passed = sum(1 for c in criteria.values() if c["status"] == "pass")
    failed = sum(1 for c in criteria.values() if c["status"] == "fail")
    inconclusive = sum(1 for c in criteria.values() if c["status"] == "inconclusive")
    skipped = sum(1 for c in criteria.values() if c["status"] == "skip")
    verified = passed + failed
    total = len(criteria)
    score = round(passed / verified, 3) if verified else None
    return {
        "criteria": criteria,
        "score": score,
        "passed": passed,
        "failed": failed,
        "coverage": {
            "verified": verified,
            "total": total,
            "passed": passed,
            "failed": failed,
            "inconclusive": inconclusive,
            "skipped": skipped,
            "verified_ratio": round(verified / total, 3) if total else 0.0,
        },
    }
