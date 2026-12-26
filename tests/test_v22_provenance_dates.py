"""V2.2 minor closeout N4 — spaced dates must not become phone provenance.

The escape: "am 29 12 2026" (Albanian: "on 29 12 2026") chained into ONE
digit run by ``_DIGIT_RUN``, so ``29122026`` entered the authorized set as
if the caller had dictated a callback number. A model that reformatted
those date digits as a phone then passed provenance, and a generic "po"
confirmation could bless a destination the caller never gave.

Fix under test: date-shaped spans (validated day/month/year ranges) are
masked out of transcript extraction AND rejected as candidates — while
genuinely spaced telephone numbers keep working (the fix is NOT "reject
everything with spaces": "0664 123 456" still extracts and verifies).
Authorized caller-line / contact-record sources are untouched (covered by
the phase-A suite); here the transcript-derived set is the threat surface.
"""

from __future__ import annotations

import pytest
from app.agent.provenance import (
    looks_like_placeholder,
    transcript_digits,
    verify_destination_phone,
)


@pytest.mark.parametrize(
    ("value", "is_placeholder"),
    [
        ("29 12 2026", True),
        ("am 29 12 2026", True),
        ("2026 12 29", True),
        ("29.12.2026", True),
        ("2026-12-29", True),
        ("12/25/26", True),
        ("+43 664 1234567", False),
        ("0664 123 456", False),
        ("0664 123456", False),
        ("+43 664 123 456", False),
        ("12 34 56", False),  # month range fails — a number, not a date
        ("31 13 2026", False),  # month 13 — not a calendar date
    ],
)
def test_candidate_date_validation(value: str, is_placeholder: bool) -> None:
    assert looks_like_placeholder(value) is is_placeholder, value


@pytest.mark.parametrize(
    ("transcript", "expected"),
    [
        ("Am 29 12 2026, në ora 10.", set()),
        ("takimi është më 29.12.2026", set()),
        ("appointment on 2026-12-29 confirmed", set()),
        ("më 29 12 2026, numri im është 0664 123456", {"0664123456"}),
        ("my number is 0664 123 456", {"0664123456"}),
        ("telefonin tim +43 664 1234567", {"436641234567"}),
        ("Am 29 12 2026. Numri: 0664 123 456", {"0664123456"}),
    ],
)
def test_transcript_extraction_excludes_dates_keeps_numbers(
    transcript: str, expected: set[str]
) -> None:
    result = transcript_digits([transcript])
    assert result == expected, transcript
    assert "29122026" not in result


def test_reformatted_date_digits_do_not_verify() -> None:
    """The model-output attack: transcript contained only a date (plus a
    real number); the proposed callback is the date's digits reformatted.
    It must fail provenance → the conversation asks for a real number
    (clarification) instead of confirming an invented destination."""
    authorized = transcript_digits(
        ["Am 29 12 2026 mund të vij", "numri im është 0664 123456"]
    )
    assert authorized == {"0664123456"}
    for candidate in ("29122026", "+29 12 2026", "29 12 2026", "am 29 12 2026"):
        verdict = verify_destination_phone(
            candidate, authorized=set(authorized), enforce_provenance=True
        )
        assert verdict.ok is False, candidate
        assert verdict.reason in (
            "invalid_callback_number",
            "phone_not_verified",
        ), candidate


def test_real_spaced_numbers_still_verify() -> None:
    authorized = transcript_digits(["numri im është 0664 123 456"])
    assert authorized == {"0664123456"}
    exact = verify_destination_phone(
        "0664 123456", authorized=set(authorized), enforce_provenance=True
    )
    assert exact.ok is True
    assert exact.reason == "verified_input"
    # model adds the country code but keeps the national number intact
    contained = verify_destination_phone(
        "+43 0664 123456", authorized=set(authorized), enforce_provenance=True
    )
    assert contained.ok is True


def test_date_only_transcript_authorizes_nothing() -> None:
    """Ambiguous/date-only input: no provenance exists, so ANY candidate
    fails closed rather than being authorized by the date digits."""
    authorized = transcript_digits(["Am 29 12 2026 mund të vij në mëngjes"])
    assert authorized == set()
    verdict = verify_destination_phone(
        "0664123456", authorized=set(authorized), enforce_provenance=True
    )
    assert verdict.ok is False
    assert verdict.spoken_key == "not_verified"


# --------------------------------------------------------------------------------------
# N4-R1 (second acceptance) — US-order (MDY) dates leaked into provenance
# --------------------------------------------------------------------------------------


class TestN4R1MonthFirstDates:
    """WorkBuddy's live failure: a date-only transcript "12-25-2026" put
    "12252026" into the authorized set, and the model could later reformat
    those digits into a "verified" callback destination. The masking
    policy is now DMY-or-MDY calendar-valid — for provenance ONLY (it
    removes authorization fail-safely; it never interprets an appointment
    date, which stays with the booking path's business-timezone rules).
    """

    @pytest.mark.parametrize(
        "transcript",
        [
            "12-25-2026",
            "12 25 2026",
            "12-31-2026",
            "12.31.2026",
            "12/25/26",
            "appointment on 12-25-2026 confirmed",
            "takimi është më 25 12 2026",  # DMY spaced stays masked too
        ],
    )
    def test_mdy_and_dmy_dates_authorize_nothing(self, transcript: str) -> None:
        result = transcript_digits([transcript])
        assert result == set(), transcript

    def test_date_and_genuine_number_in_same_sentence(self) -> None:
        result = transcript_digits(
            ["Takimi është më 12-25-2026, telefoni im 0664 123456"]
        )
        assert result == {"0664123456"}

    def test_reformatted_mdy_digits_do_not_verify(self) -> None:
        authorized = transcript_digits(
            ["12-25-2026", "numri im është 0664 123456"]
        )
        assert authorized == {"0664123456"}
        for candidate in ("12252026", "+1 225 2026", "12 25 2026", "am 12-25-2026"):
            verdict = verify_destination_phone(
                candidate, authorized=set(authorized), enforce_provenance=True
            )
            assert verdict.ok is False, candidate

    def test_invalid_under_both_orders_stays_a_number(self) -> None:
        # 25-13-2026 is no calendar date in DMY or MDY order — blanket
        # banning would be wrong; the digits remain extractable from a
        # transcript. (As a LONE candidate the whole string is still
        # rejected as date-shaped by the pre-existing F14 check — a lone
        # date-like string is never a destination, valid date or not.)
        assert transcript_digits(["25-13-2026"]) == {"25132026"}
        assert looks_like_placeholder("25-13-2026") is True

    def test_genuine_formatted_numbers_still_verify(self) -> None:
        authorized = transcript_digits(["my number is 0664 123 456"])
        assert authorized == {"0664123456"}
        verdict = verify_destination_phone(
            "0664 123456", authorized=set(authorized), enforce_provenance=True
        )
        assert verdict.ok is True
