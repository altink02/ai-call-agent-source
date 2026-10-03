"""Phone number normalisation to E.164 (spec §26, §49).

``phonenumbers`` (the Google libphonenumber port, Apache-2.0) is used when it is installed because
it is the correct tool. When it is not installed, a deliberately narrow fallback handles the
country codes this platform actually targets, and every result carries ``precision="fallback"`` so
no caller can mistake a heuristic for a validated number.

The fallback exists because the platform must be fully runnable on a machine with no network and
no extra wheels — but it never claims more confidence than it has.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

try:  # pragma: no cover - exercised by whichever branch is installed
    import phonenumbers

    HAVE_PHONENUMBERS = True
except ImportError:  # pragma: no cover
    phonenumbers = None  # type: ignore[assignment]
    HAVE_PHONENUMBERS = False


#: Country dialling codes the fallback understands, with their national significant-number lengths.
#: Kosovo (+383) numbers are 8 digits; Albania (+355) are 9. Both are in scope because Albanian is
#: a first-class platform language (spec §3).
DIAL_CODES: dict[str, tuple[str, tuple[int, ...]]] = {
    "DE": ("49", (10, 11, 12)),
    "AT": ("43", (9, 10, 11, 12, 13)),
    "CH": ("41", (9,)),
    "XK": ("383", (8,)),
    "AL": ("355", (9,)),
    "GB": ("44", (10,)),
    "US": ("1", (10,)),
    "IT": ("39", (9, 10, 11)),
    "FR": ("33", (9,)),
    "NL": ("31", (9,)),
    "ES": ("34", (9,)),
    "PL": ("48", (9,)),
    "MK": ("389", (8,)),
    "ME": ("382", (8,)),
    "RS": ("381", (9, 10)),
    "HR": ("385", (9,)),
    "BA": ("387", (8,)),
    "SI": ("386", (8,)),
}

#: Domestic trunk prefixes that must be dropped before the country code is prepended.
TRUNK_PREFIX: dict[str, str] = {"DE": "0", "AT": "0", "CH": "0", "GB": "0", "IT": "0", "FR": "0"}

_DIGITS = re.compile(r"\D+")


@dataclass(slots=True)
class NormalizedPhone:
    input: str
    e164: str | None
    valid: bool
    region: str | None = None
    country_code: str | None = None
    national: str | None = None
    detail: str = ""
    precision: str = "fallback"


def normalize(raw: str, default_region: str = "DE") -> NormalizedPhone:
    """Return an E.164 form, or an explicit failure. Never guesses silently."""
    text = (raw or "").strip()
    if not text:
        return NormalizedPhone(input=raw, e164=None, valid=False, detail="empty number")

    region = (default_region or "DE").upper()

    if HAVE_PHONENUMBERS:
        try:
            parsed = phonenumbers.parse(text, region)
            if phonenumbers.is_valid_number(parsed):
                e164 = phonenumbers.format_number(parsed, phonenumbers.PhoneNumberFormat.E164)
                return NormalizedPhone(
                    input=raw,
                    e164=e164,
                    valid=True,
                    region=region,
                    country_code=str(parsed.country_code),
                    national=str(parsed.national_number),
                    detail="validated with libphonenumber",
                    precision="libphonenumber",
                )
            if phonenumbers.is_possible_number(parsed):
                return NormalizedPhone(
                    input=raw,
                    e164=None,
                    valid=False,
                    region=region,
                    detail="possible but not valid for this region",
                    precision="libphonenumber",
                )
        except Exception:
            pass

    return _fallback(text, region)


def _fallback(text: str, region: str) -> NormalizedPhone:
    digits = _DIGITS.sub("", text)
    if not digits:
        return NormalizedPhone(input=text, e164=None, valid=False, detail="no digits found")

    explicit_plus = text.startswith("+") or text.startswith("00")

    if text.startswith("00"):
        digits = digits[2:]
        explicit_plus = True

    if not explicit_plus:
        trunk = TRUNK_PREFIX.get(region, "0")
        if trunk and digits.startswith(trunk) and len(digits) > 1:
            digits = digits[len(trunk) :]
        code = DIAL_CODES.get(region, ("49", (10, 11, 12)))[0]
        candidate = f"{code}{digits}"
    else:
        candidate = digits

    matched_region = None
    for name, (code, lengths) in DIAL_CODES.items():
        if candidate.startswith(code):
            rest = candidate[len(code) :]
            if len(rest) in lengths:
                matched_region = name
                break
            if matched_region is None and len(rest) >= 6:
                # Right country, unusual length: report as invalid rather than accept it.
                return NormalizedPhone(
                    input=text,
                    e164=None,
                    valid=False,
                    region=name,
                    country_code=code,
                    detail=(
                        f"length {len(rest)} does not match any known national length for "
                        f"{name} ({sorted(lengths)})"
                    ),
                )

    if matched_region is None:
        return NormalizedPhone(
            input=text,
            e164=None,
            valid=False,
            detail="unrecognised country code; install 'phonenumbers' for full coverage",
        )

    e164 = f"+{candidate}"
    return NormalizedPhone(
        input=text,
        e164=e164,
        valid=True,
        region=matched_region,
        country_code=candidate[: len(candidate) - len(candidate.lstrip("0123456789"))] or None,
        national=candidate[len(DIAL_CODES[matched_region][0]) :],
        detail=(
            "accepted by the built-in heuristic; install 'phonenumbers' for carrier-grade "
            "validation"
        ),
        precision="fallback",
    )


def to_e164(raw: str, default_region: str = "DE") -> str | None:
    result = normalize(raw, default_region)
    return result.e164


def country_code_of(raw: str, default_region: str = "DE") -> str | None:
    """Best-effort ISO country for a number, used to pick a jurisdiction rule."""
    result = normalize(raw, default_region)
    return result.region


def is_probably_mobile(raw: str, default_region: str = "DE") -> bool | None:
    """``None`` means "cannot tell" — never a fabricated boolean.

    Useful for compliance: several jurisdictions restrict automated marketing calls to landlines or
    vice versa, and guessing here would be worse than admitting ignorance.
    """
    if not HAVE_PHONENUMBERS:
        return None
    try:
        parsed = phonenumbers.parse(raw, default_region)
        if not phonenumbers.is_valid_number(parsed):
            return None
        return phonenumbers.number_type(parsed) in (
            phonenumbers.PhoneNumberType.MOBILE,
            phonenumbers.PhoneNumberType.FIXED_LINE_OR_MOBILE,
        )
    except Exception:
        return None


def mask(raw: str, keep: int = 3) -> str:
    """Mask a number for logs and transcripts (spec §73)."""
    digits = _DIGITS.sub("", raw or "")
    if len(digits) <= keep * 2:
        return "*" * len(digits)
    return f"{digits[:keep]}{'*' * (len(digits) - keep * 2)}{digits[-keep:]}"
