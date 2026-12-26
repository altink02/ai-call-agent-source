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

#: Date-shaped spans ANYWHERE in an utterance (audit N4). Space-separated
#: dates ("29 12 2026", "am 29 12 2026") escaped F14's whole-string check:
#: ``_DIGIT_RUN`` chains them into ONE run, so ``29122026`` entered the
#: authorized set as if the caller had dictated a phone number — after
#: which the model could reformat those digits as a callback destination
#: and pass provenance. Spans are therefore masked out of transcript
#: extraction, and a candidate consisting of nothing but a date (digits
#: equal to a span's, possibly word-prefixed) is a placeholder.
_DATE_SPAN = re.compile(
    r"(?<!\d)(?:\d{1,2}[./-]\d{1,2}[./-]\d{2,4}|\d{4}[./-]\d{1,2}[./-]\d{1,2}"
    r"|\d{1,2}\s+\d{1,2}\s+\d{4}|\d{4}\s+\d{1,2}\s+\d{1,2})(?!\d)"
)


def _groups_form_date(text: str) -> bool:
    """True when three digit groups are a plausible calendar date span.

    Ranges are validated (day 1–31, month 1–12, 4-digit year 1900–2099) so
    ordinary spaced numbers survive: "0664 123 456" and "+43 664 1234567"
    form no span, and "12 34 56" / "25-13-2026" are invalid under BOTH
    readings below, so they stay numbers. Space-separated dates require a
    4-digit year — "29 12 26" is indistinguishable from a short number
    dictated in pairs, so it stays a number; dotted/dashed groupings are
    unambiguous and allow 2-digit years ("12/25/26").

    DMY **or** MDY (audit N4-R1): "29.12.2026" is DMY, "12-25-2026" is MDY.
    For phone *provenance* either calendar-valid reading makes the span a
    date — masking it only removes authorization (fail-safe: the caller is
    asked to state a number clearly), it never interprets an appointment
    date. Appointment-date resolution stays with the booking path and its
    business-timezone rules; this predicate must not be reused for that.
    """
    raw_groups = re.findall(r"\d+", text)
    if len(raw_groups) != 3:
        return False
    spaced_only = re.fullmatch(r"\d+\s+\d+\s+\d+", text.strip()) is not None
    a, b, c = (int(g) for g in raw_groups)
    if len(raw_groups[0]) == 4:  # ISO order: year month day
        year, month, day = a, b, c
        return 1900 <= year <= 2099 and 1 <= month <= 12 and 1 <= day <= 31

    def _year_ok() -> bool:
        if len(raw_groups[2]) == 4:
            return 1900 <= c <= 2099
        return not spaced_only  # 2-digit year: conclusive only with ./- separators

    if not _year_ok():
        return False
    dmy = 1 <= a <= 31 and 1 <= b <= 12
    mdy = 1 <= a <= 12 and 1 <= b <= 31
    return dmy or mdy


def date_spans(text: str) -> list[tuple[int, int]]:
    """Character spans of date-shaped triples in *text* (audit N4)."""
    return [
        m.span()
        for m in _DATE_SPAN.finditer(text)
        if _groups_form_date(m.group(0))
    ]


def _mask_date_spans(text: str) -> str:
    """Blank out date spans (length-preserving) before number extraction."""
    spans = date_spans(text)
    if not spans:
        return text
    chars = list(text)
    for start, end in spans:
        chars[start:end] = " " * (end - start)
    return "".join(chars)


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
    # N4: the candidate IS a date, possibly word-prefixed ("am 29 12 2026")
    # or space-separated ("29 12 2026") — its digits are calendar digits,
    # never a telephone destination, even if a date in the transcript put
    # them near the authorized set.
    for start, end in date_spans(raw):
        if normalize_digits(raw) == normalize_digits(raw[start:end]):
            return True
    digits = normalize_digits(raw)
    # A "number" with almost no digits (e.g. "maybe", "0170 5550", "?")
    # is ambiguous, not a destination.
    if len(digits) < 5:
        return True
    # Mostly non-digit junk: no digits at all beyond short fragments.
    return not digits and len(digits) < max(3, len(re.sub(r"\s", "", raw)) // 3)


def transcript_digits(texts: list[str]) -> set[str]:
    """Every ≥5-digit run the caller actually said, normalized to digits.

    Date spans are masked first (N4): "am 29 12 2026" authorizes NOTHING —
    its digits 29122026 must never become phone provenance that a generic
    confirmation could later bless. Real numbers in the same sentence are
    untouched (masking replaces the span with spaces, so a spaced number
    before/after a date still extracts as its own run).
    """
    found: set[str] = set()
    for text in texts:
        for match in _DIGIT_RUN.finditer(_mask_date_spans(str(text or ""))):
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
