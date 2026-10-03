"""PII detection and redaction (spec §73).

Redaction happens on the stored transcript; the raw text is retained only when the tenant's
policy explicitly allows it, and it is a separate column so it can be dropped independently.

Deliberately conservative: it over-redacts rather than under-redacts. A false positive costs a
little readability in a call review; a false negative is a data-protection incident.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field


@dataclass(frozen=True, slots=True)
class PiiPattern:
    name: str
    pattern: re.Pattern[str]
    replacement: str
    #: Optional validator to cut false positives (e.g. Luhn for card numbers).
    validator: str | None = None


# --------------------------------------------------------------------------------------
# Patterns
# --------------------------------------------------------------------------------------

#: Payment-card-shaped digit runs. Validated with Luhn before redaction.
_CARD = re.compile(r"\b(?:\d[ -]?){13,19}\b")
_IBAN = re.compile(r"\b[A-Z]{2}\d{2}(?:[ ]?[A-Z0-9]{4}){2,7}[ ]?[A-Z0-9]{0,4}\b")
_EMAIL = re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]{2,}\b")
#: German/EU-style and international phone numbers.
_PHONE = re.compile(r"(?:(?:\+|00)\d{1,3}[\s/-]?)?(?:\(?\d{2,5}\)?[\s/-]?)?\d{3,4}[\s/-]?\d{3,6}")
#: German tax ids, social-security-shaped numbers, passport-shaped numbers.
_DE_TAX_ID = re.compile(r"\b\d{2}[/ ]?\d{3}[/ ]?\d{3}[/ ]?\d{3}\b")
_DE_SSN = re.compile(r"\b\d{2}\s?\d{6}\s?[A-Z]\s?\d{3}\b")
#: Order/invoice references that often embed customer identifiers.
_ORDER_REF = re.compile(r"\b(?:ORD|BEST|RE|INV|AZ|Kd)[-_ ]?\d{4,12}\b", re.IGNORECASE)

PATTERNS: tuple[PiiPattern, ...] = (
    PiiPattern("credit_card", _CARD, "[KARTE-REDIGIERT]", validator="luhn"),
    PiiPattern("iban", _IBAN, "[IBAN-REDIGIERT]"),
    PiiPattern("email", _EMAIL, "[E-MAIL-REDIGIERT]"),
    PiiPattern("tax_id", _DE_TAX_ID, "[STEUER-ID-REDIGIERT]"),
    PiiPattern("social_security", _DE_SSN, "[SOZIALVERSICHERUNG-REDIGIERT]"),
    PiiPattern("order_reference", _ORDER_REF, "[REFERENZ-REDIGIERT]"),
    PiiPattern("phone", _PHONE, "[TELEFON-REDIGIERT]"),
)


def _luhn(digits: str) -> bool:
    total = 0
    reverse = digits[::-1]
    for index, char in enumerate(reverse):
        if not char.isdigit():
            return False
        value = int(char)
        if index % 2 == 1:
            value *= 2
            if value > 9:
                value -= 9
        total += value
    return total % 10 == 0


def _passes(validator: str | None, match: str) -> bool:
    if validator == "luhn":
        digits = re.sub(r"\D", "", match)
        return 11 <= len(digits) <= 19 and _luhn(digits)
    return True


@dataclass
class RedactionResult:
    text: str
    counts: dict[str, int] = field(default_factory=dict)

    @property
    def had_pii(self) -> bool:
        return bool(self.counts)

    @property
    def total(self) -> int:
        return sum(self.counts.values())


def redact(text: str, *, patterns: tuple[PiiPattern, ...] = PATTERNS) -> RedactionResult:
    """Redact PII from ``text``, returning the cleaned string and a per-pattern count."""
    if not text:
        return RedactionResult(text=text)

    counts: dict[str, int] = {}
    result = text

    for item in patterns:

        def _replace(match: re.Match[str], item: PiiPattern = item) -> str:
            if not _passes(item.validator, match.group(0)):
                return match.group(0)
            counts[item.name] = counts.get(item.name, 0) + 1
            return item.replacement

        result = item.pattern.sub(_replace, result)

    return RedactionResult(text=result, counts=counts)


def contains_pii(text: str) -> bool:
    return redact(text).had_pii


def redact_turns(turns: list[dict[str, str]]) -> tuple[list[dict[str, str]], dict[str, int]]:
    """Redact a list of ``{"speaker": ..., "text": ...}`` turns (used post-call)."""
    totals: dict[str, int] = {}
    output: list[dict[str, str]] = []
    for turn in turns:
        outcome = redact(turn.get("text", ""))
        for key, value in outcome.counts.items():
            totals[key] = totals.get(key, 0) + value
        output.append({**turn, "text": outcome.text})
    return output, totals


#: Fields the call-summary extractor is allowed to keep in structured form even when redaction
#: is on, because they are the whole point of the extraction.
SUMMARY_SAFE_FIELDS: frozenset[str] = frozenset(
    {"intent", "outcome", "appointment_date", "appointment_time", "product", "sentiment"}
)
