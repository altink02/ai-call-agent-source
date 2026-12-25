"""Server-side provenance for consequential telephone arguments (V2.2 A1).

Round-3/V2.1 acceptance failure this module exists to fix (V21-N1): a misrouted
SQ ticket request made the model INVENT a callback number (``0043123456789``);
the confirmation question repeated it and, on ``Po.``, the row was saved — a
number the caller never gave became a business record.

Rules implemented here (owner contract):

* a callback/SMS destination must originate from **verified customer input**
  (the digits appear in this session's caller transcript), from the **calling
  line itself** (``caller_number``), or from an **explicitly authorized
  customer record** (the linked contact's stored phone / phone_alt);
* placeholders (``XXX``, ``maybe``), missing numbers and ambiguous references
  are rejected BEFORE any confirmation question is asked — a generic "yes"
  can never authorize a fabricated argument;
* the check is deterministic and digits-based (formatting-insensitive), so it
  complements — never replaces — the intent classifier and schema validation.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

#: Any run of ≥5 digits inside a spoken/transcribed utterance counts as a
#: number the caller actually said (STT may insert spaces or dashes).
_DIGIT_RUN = re.compile(r"(?<!\d)\d(?:[\s\-()]?\d){4,}(?!\d)")

#: Placeholder / non-number patterns that must never be stored.
_PLACEHOLDER = re.compile(
    r"^(?:x{3,}[\sx]*|[\s\-().]*0+[\s\-().]*|none|null|n/a|maybe|unknown|"
    r"keine|keiner|gar nicht|asnjë|pa numër|\?+)$",
    re.IGNORECASE,
)

#: Dates spoken instead of a number ("29.12.2026", "2026-12-29", "12/25/26")
#: carry ≥5 digits and would otherwise pass the length check — they are
#: calendar values, never telephone destinations (audit F14).
_DATE_LIKE = re.compile(
    r"^(?:\d{1,2}[./-]\d{1,2}[./-]\d{2,4}|\d{4}-\d{1,2}-\d{1,2})$"
)


def normalize_digits(value: str | None) -> str:
    """Digits only — formatting (spaces, dashes, brackets, plus) is irrelevant."""
    return re.sub(r"\D", "", str(value or ""))


def looks_like_placeholder(value: str | None) -> bool:
    """True for empty/placeholder/ambiguous number strings (V21-N3)."""
    raw = str(value or "").strip()
    if not raw:
        return True
    if _PLACEHOLDER.match(raw):
        return True
    if _DATE_LIKE.match(raw):
        return True
    digits = normalize_digits(raw)
    # A "number" with almost no digits (e.g. "maybe", "0170 5550", "?")
    # is ambiguous, not a destination.
    if len(digits) < 5:
        return True
    # Mostly non-digit junk: no digits at all beyond short fragments.
    return not digits and len(digits) < max(3, len(re.sub(r"\s", "", raw)) // 3)


def transcript_digits(texts: list[str]) -> set[str]:
    """Every ≥5-digit run the caller actually said, normalized to digits."""
    found: set[str] = set()
    for text in texts:
        for match in _DIGIT_RUN.finditer(str(text or "")):
            digits = normalize_digits(match.group(0))
            if len(digits) >= 5:
                found.add(digits)
    return found


@dataclass(frozen=True)
class PhoneVerdict:
    ok: bool
    #: machine-stable reason (logged / shown in tool_invocations, never spoken)
    reason: str
    #: localized "ask the caller for a real number" reply when not ok
    spoken_key: str = ""


def verify_destination_phone(
    phone: str | None,
    *,
    authorized: set[str],
    enforce_provenance: bool,
) -> PhoneVerdict:
    """Validate one telephone destination against provenance rules.

    ``authorized`` holds normalized digit strings: the calling line, every
    ≥5-digit run in the caller's transcript this session, and the linked
    contact record's stored numbers. ``enforce_provenance`` is set by the
    conversation layer for live sessions; direct registry calls (unit tests,
    internal tooling) run validity checks only.
    """
    if looks_like_placeholder(phone):
        reason = "no_callback_number" if not str(phone or "").strip() else "invalid_callback_number"
        return PhoneVerdict(False, reason, "ask_number")
    digits = normalize_digits(phone)
    if len(digits) < 5:
        return PhoneVerdict(False, "invalid_callback_number", "ask_number")
    if not enforce_provenance:
        return PhoneVerdict(True, "validity_only")
    if digits in authorized:
        return PhoneVerdict(True, "verified_input")
    # The model may reformat a dictated number (country code added, leading
    # zero dropped): accept a destination that CONTAINS a long authorized
    # line. Short authorized runs stay exact-match only — a5-digit fragment
    # must never authorize an unrelated longer number.
    if any(len(auth) >= 7 and auth in digits for auth in authorized):
        return PhoneVerdict(True, "verified_input")
    return PhoneVerdict(False, "phone_not_verified", "not_verified")
