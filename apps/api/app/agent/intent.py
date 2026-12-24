"""Structured intent validation for tool dispatch (V2.1 O2).

Round-3 acceptance failures this module exists to fix:

* DE ``"Erstelle bitte ein Support-Ticket. Betreff: V2 Final Retest Termin."``
  → the model called ``request_callback`` with a placeholder phone;
* Gheg ``"Rezervo termin më 29 dhjetor 2026 në 13:00 …"`` → also
  ``request_callback`` (the invalid-phone guard fired, the routing was wrong).

Prompt instructions are not a routing guarantee for a small model. This module
compares the WRITE tool the model chose against what the caller actually asked
for, using deterministic, per-language cues:

* **clear mismatch, derivable arguments** → the correct tool is substituted
  (ticket subjects are explicit: ``Betreff:`` / ``Subject:`` / ``Titulli:``);
* **clear mismatch, arguments not derivable** → NO execution; a clarification
  question in the active language replaces the reply (booking/call-back details
  cannot be guessed safely);
* **no mismatch / read-only tools / no detected action intent** → untouched —
  natural conversation and every existing flow behave exactly as before.

The detector is intentionally conservative: it only fires for the three
action families the acceptance run measured (booking, ticket, callback), and
only when the caller's own words clearly point at ONE of them.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum

from app.agent.fact_guard import _lang_of


class Intent(str, Enum):
    BOOKING = "booking"
    TICKET = "ticket"
    CALLBACK = "callback"
    NONE = "none"


@dataclass(frozen=True)
class IntentVerdict:
    intent: Intent
    #: Write tools that belong to this intent family.
    tools: frozenset[str]


# -- caller-side detection (the CUSTOMER's words, not the model's) ---------------------

# Action-oriented cues: a bare noun ("mein Termin") is NOT a booking request —
# Round-3 test input "Ich habe ein Problem mit meinem Termin." is genuinely
# ambiguous and must NOT be hijacked by the intent layer.
_BOOKING_CUES = re.compile(
    r"\b(?:termin(?:e)?\s+(?:buchen|reservier|vereinbar|änder|andern|verschieb|"
    r"stornier|absag|umbuch)|(?:möchte|will|wünsche|brauche|bitte)\s+(?:den\s+|"
    r"einen\s+|eine\s+)?termin|buchen|gebucht|reservier\w*|umbuch\w*|verschieb\w*|"
    r"stornier\w*|verschob\w*|cancel(?:ling|ed|l)?\s+(?:my\s+|the\s+|den\s+|meinen\s+)?"
    r"(?:termin|appointment|slot|meeting)|book\s+(?:me\s+)?(?:an\s+|the\s+)?"
    r"(?:appointment|slot|termin|meeting)|appointment\s+(?:for|on|at|to)\s|"
    r"prerje|takim\w*|rezerv\w*|planif\w*)\b",
    re.IGNORECASE,
)
_TICKET_CUES = re.compile(
    r"\b(?:support[- ]?ticket|ticket|tiket\w*|anliegen|vorgang\w*|beschwer\w*|reklam\w*|"
    r"problem\s+melden|issue\s+report|raise\s+(?:a\s+)?(?:support[- ]?)?ticket|"
    r"raise\s+(?:a\s+|an?\s+)?issue|open\s+(?:a\s+)?(?:support[- ]?)?"
    r"(?:ticket|issue|case)|erstell\w*\s+(?:ein|eins|eine)\s+"
    r"(?:support[- ]?)?ticket|k[eë]rkes\w*|report\s+an?\s+issue|incident)\b",
    re.IGNORECASE,
)
_CALLBACK_CUES = re.compile(
    r"\b(?:r[üu]ckruf\w*|ruckruf\w*|callback\w*|call\s*back|return\s+my\s+call|"
    r"ring\s+me|call\s+me\s+back|bitte\s+anruf\w*|anruf\w*\s+zur[üu]ck|"
    r"(?:bitte\s+)?rufen\s+(?:mich|sie|uns)\b|telefonier\w*|thirrje\w*|"
    r"telefonat\w*|contact\s+me\s+back)\b",
    re.IGNORECASE,
)

#: Tool → intent family (only WRITE/DESTRUCTIVE dispatch is validated).
ACTION_TOOL_INTENT: dict[str, Intent] = {
    "book_appointment": Intent.BOOKING,
    "reschedule_appointment": Intent.BOOKING,
    "cancel_appointment": Intent.BOOKING,
    "create_support_ticket": Intent.TICKET,
    "request_callback": Intent.CALLBACK,
}


def detect_intent(text: str) -> Intent:
    """The single action family the caller's words clearly point at, else NONE.

    When cues for several families appear the request is ambiguous — NONE
    (the model keeps full control and the clarification path stays silent),
    because acting on a guessed family is exactly the Round-3 failure.
    """
    raw = (text or "").strip()
    if not raw:
        return Intent.NONE
    hits = {
        Intent.BOOKING: bool(_BOOKING_CUES.search(raw)),
        Intent.TICKET: bool(_TICKET_CUES.search(raw)),
        Intent.CALLBACK: bool(_CALLBACK_CUES.search(raw)),
    }
    present = [intent for intent, hit in hits.items() if hit]
    if len(present) == 1:
        return present[0]
    return Intent.NONE


# -- clarification questions -------------------------------------------------------------

_CLARIFICATIONS: dict[Intent, dict[str, str]] = {
    Intent.BOOKING: {
        "de": (
            "Meinen Sie einen Termin zu buchen? Bitte nennen Sie mir Service, "
            "Datum und Uhrzeit."
        ),
        "en": (
            "Do you mean to book an appointment? Please tell me the service, "
            "the date and the time."
        ),
        "sq": (
            "A dëshironi të rezervoni një termin? Ju lutem jepni shërbimin, "
            "datën dhe orën."
        ),
    },
    Intent.CALLBACK: {
        "de": (
            "Meinen Sie einen Rückruf? Bitte nennen Sie mir Ihre Telefonnummer "
            "und den Anlass."
        ),
        "en": (
            "Do you mean a callback? Please give me your phone number and "
            "the reason."
        ),
        "sq": (
            "A dëshironi një thirrje prapa? Ju lutem jepni numrin tuaj të "
            "telefonit dhe arsyen."
        ),
    },
    Intent.TICKET: {
        "de": (
            "Meinen Sie ein Support-Ticket? Bitte beschreiben Sie Ihr Anliegen "
            "in einem Satz."
        ),
        "en": (
            "Do you mean a support ticket? Please describe your issue in one "
            "sentence."
        ),
        "sq": (
            "A dëshironi një tiketë mbështetje? Përshkruani problemin tuaj me "
            "një fjali."
        ),
    },
}


def clarification_reply(intent: Intent, language: str | None) -> str:
    lang = _lang_of(language)
    variants = _CLARIFICATIONS.get(intent) or _CLARIFICATIONS[Intent.BOOKING]
    return variants.get(lang, variants["de"])


# -- ticket argument derivation -----------------------------------------------------------

_SUBJECT_PATTERNS = (
    re.compile(r"\bbetreff\s*[:：]\s*(.+)$", re.IGNORECASE | re.MULTILINE),
    re.compile(r"\bsubject\s*[:：]\s*(.+)$", re.IGNORECASE | re.MULTILINE),
    re.compile(r"\btitulli\s*[:：]\s*(.+)$", re.IGNORECASE | re.MULTILINE),
)


def ticket_subject_from(text: str) -> str:
    """Explicit ``Betreff:``/``Subject:``/``Titulli:`` line, else the caller's text.

    The registry validates subject length (80) — truncate here so the corrected
    call always passes ``validate_arguments`` before the confirmation question.
    """
    raw = (text or "").strip()
    for pattern in _SUBJECT_PATTERNS:
        match = pattern.search(raw)
        if match and match.group(1).strip():
            # Drop the sentence-final period — it is punctuation, not content.
            return match.group(1).strip().rstrip(".").strip()[:80]
    return re.sub(r"\s+", " ", raw).strip().rstrip(".")[:80]
