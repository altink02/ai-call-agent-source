"""Authoritative business-action outcomes and caller-stated booking details.

V2.3 Phase A (B1/B2): a consequential assistant claim must be grounded in a
server-side outcome for *this* session, action and argument set — never in
the model's wording alone.  :class:`ActionOutcome` is that outcome.  The
conversation layer records it at every transition (proposed, awaiting
confirmation, cancelled/superseded, authorized execution, success, failure,
already completed, ambiguous) and renders user-facing outcome sentences from
it in the conversation language.

:class:`BookingDraft` is the non-executable slot state carried across turns:
the service/date/time the *caller* stated (or the previously proposed,
now-superseded appointment's details).  It lets a correction create a newly
validated proposal without resurrecting the cancelled one, and lets the
session ask only for genuinely missing fields when the model emits no tool
call.  A draft is never executable by itself — execution still requires the
server-owned confirmation flow in :mod:`app.agent.conversation`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from enum import Enum
from zoneinfo import ZoneInfo

from app.agent.fact_guard import (
    _WEEKDAY_INDEX,
    _WEEKDAY_WORD,
    FactIndex,
    _lang_of,
    _norm,
    _sentence_date,
    render_confirmation,
)
from app.agent.intent import Intent

# --------------------------------------------------------------------------------------
# outcomes
# --------------------------------------------------------------------------------------


class ActionStatus(str, Enum):
    NONE = "none"
    MISSING_INFORMATION = "missing_information"
    AWAITING_CONFIRMATION = "awaiting_confirmation"
    AUTHORIZED_EXECUTION = "authorized_execution"
    SUCCEEDED = "successful_result"
    FAILED = "failed_result"
    CANCELLED = "cancelled"
    SUPERSEDED = "superseded"
    ALREADY_COMPLETED = "already_completed"
    AMBIGUOUS = "ambiguous_execution_outcome"


#: Statuses after which a stray "yes" can never execute or claim success.
TERMINAL_STATUSES = frozenset(
    {
        ActionStatus.CANCELLED,
        ActionStatus.SUPERSEDED,
        ActionStatus.FAILED,
        ActionStatus.MISSING_INFORMATION,
        ActionStatus.AMBIGUOUS,
        ActionStatus.SUCCEEDED,
        ActionStatus.ALREADY_COMPLETED,
    }
)


@dataclass
class ActionOutcome:
    """The authoritative state of the latest consequential action attempt."""

    status: ActionStatus = ActionStatus.NONE
    action: str | None = None
    fingerprint: str | None = None
    reference: str | None = None
    record_id: str | None = None
    turn_index: int = 0
    detail: dict = field(default_factory=dict)

    @classmethod
    def from_execution(
        cls, execution, *, turn_index: int = 0, fingerprint: str | None = None
    ) -> ActionOutcome:
        """Map a ``ToolExecution`` (conversation layer) to its outcome.

        The execution's ``result`` dict is the evidence channel: a
        ``pending_confirmation`` payload means the server asked and is
        waiting (nothing executed); ``ok`` with stored ``action`` /
        ``reference`` / ``status`` fields is a verified success; anything
        else is a failure whose ``spoken`` text (already localized by the
        tool / validation layer) is the honest thing to say.
        """
        result = getattr(execution, "result", None)
        if not isinstance(result, dict):
            result = {}
        name = str(getattr(execution, "name", "") or "")
        if result.get("pending_confirmation"):
            return cls(
                status=ActionStatus.AWAITING_CONFIRMATION,
                action=name,
                fingerprint=fingerprint,
                turn_index=turn_index,
                detail={
                    "question": str(
                        result.get("question") or getattr(execution, "spoken", "") or ""
                    )
                },
            )
        simulated = bool(
            getattr(execution, "simulated", False) or result.get("simulated")
        )
        if getattr(execution, "ok", False):
            return cls(
                status=ActionStatus.SUCCEEDED,
                action=name,
                fingerprint=fingerprint,
                reference=str(result.get("reference") or "") or None,
                record_id=str(result.get("record_id") or "") or None,
                turn_index=turn_index,
                detail={
                    "result_action": str(result.get("action") or ""),
                    "status": result.get("status"),
                    "simulated": simulated,
                    "spoken": str(getattr(execution, "spoken", "") or ""),
                },
            )
        return cls(
            status=ActionStatus.FAILED,
            action=name,
            fingerprint=fingerprint,
            turn_index=turn_index,
            detail={
                "result_action": str(result.get("action") or ""),
                "spoken": str(getattr(execution, "spoken", "") or ""),
                "error": str(getattr(execution, "error", "") or ""),
            },
        )


_PHONE_REPLIES: dict[str, dict[str, str]] = {
    "ask_number": {
        "de": "Unter welcher Nummer erreichen wir Sie am besten? "
        "Bitte nennen Sie mir die vollständige Nummer.",
        "en": "What number can we reach you on? Please say the full number.",
        "sq": "Nën çfarë numri mund t'ju kontaktojmë? Ju lutem jepni numrin e plotë.",
    },
    "not_verified": {
        "de": "Diese Nummer stammt nicht aus unserem Gespräch. Bitte nennen Sie mir "
        "die Nummer, auf der wir Sie erreichen sollen — erst dann nehme ich sie auf.",
        "en": "I don't have that number from you in this call. Please say the number "
        "you'd like us to use — I'll only take it down once you've told me.",
        "sq": "Unë nuk e kam këtë numër nga ju në këtë thirrje. Ju lutem thoni numrin "
        "që doni të përdorim — vetëm atëherë do ta regjistroj.",
    },
}


def phone_verdict_reply(key: str, language: str | None) -> str:
    """Localized reply for a rejected/missing telephone destination."""
    variants = _PHONE_REPLIES.get(key, _PHONE_REPLIES["ask_number"])
    return variants.get(_lang_of(language), variants["de"])


_FIELD_LABELS: dict[str, dict[str, str]] = {
    "service": {"de": "die Leistung", "en": "the service", "sq": "shërbimin"},
    "date": {"de": "das Datum", "en": "the date", "sq": "datën"},
    "time": {"de": "die Uhrzeit", "en": "the time", "sq": "orën"},
    "phone": {
        "de": "Ihre Telefonnummer",
        "en": "your phone number",
        "sq": "numrin tuaj të telefonit",
    },
    "subject": {"de": "das Anliegen", "en": "the issue", "sq": "çështjen"},
}


def missing_info_reply(
    action: str | None, missing: list[str] | tuple[str, ...], language: str | None
) -> str:
    """One focused, localized question naming only the genuinely missing fields."""
    lang = _lang_of(language)
    fields = [f for f in missing if f in _FIELD_LABELS]
    if action == "request_callback" and fields == ["phone"]:
        return phone_verdict_reply("ask_number", language)
    labels = [_FIELD_LABELS[f][lang] for f in fields]
    if lang == "en":
        joined = ", ".join(labels[:-1]) + (f" and {labels[-1]}" if len(labels) > 1 else "")
        if labels:
            return f"I still need {joined}. Please tell me {joined}."
        return "Please tell me the details I still need."
    if lang == "sq":
        joined = ", ".join(labels)
        if joined:
            return f"Më mungon ende: {joined}. Ju lutem jepni {joined}."
        return "Ju lutem jepni detajet që mungojnë."
    joined = ", ".join(labels[:-1]) + (f" und {labels[-1]}" if len(labels) > 1 else "")
    if joined:
        return f"Mir fehlt noch: {joined}. Bitte nennen Sie mir {joined}."
    return "Bitte nennen Sie mir die noch fehlenden Angaben."


def _failure_text(language: str | None) -> str:
    return {
        "de": "Das konnte ich nicht ausführen — es wurde nichts gespeichert.",
        "en": "I couldn't carry that out — nothing was saved.",
        "sq": "Nuk mund ta kryeja atë — asgjë nuk u ruajt.",
    }.get(_lang_of(language), "Das konnte ich nicht ausführen — es wurde nichts gespeichert.")


def outcome_reply(outcome: ActionOutcome, language: str | None) -> str:
    """Localized, server-rendered sentence for an authoritative outcome.

    Success text is built from the stored reference/status (or the verified
    tool-result fields) — never from model wording.  Failure/cancelled/
    superseded/ambiguous text never claims success.
    """
    lang = _lang_of(language)
    status = outcome.status
    detail = outcome.detail or {}
    if status in (ActionStatus.SUCCEEDED, ActionStatus.ALREADY_COMPLETED):
        if outcome.reference:
            rendered = render_confirmation(
                str(detail.get("result_action") or outcome.action or ""),
                outcome.reference,
                detail.get("status"),
                language,
            )
            if rendered:
                return rendered
        if outcome.action in ("send_sms", "send_confirmation_message"):
            if detail.get("simulated"):
                return {
                    "de": "Ich habe die Nachricht nur vorbereitet — sie wurde in dieser "
                    "Umgebung nicht tatsächlich gesendet.",
                    "en": "I only prepared the message — it was not actually sent in "
                    "this environment.",
                    "sq": "E përgatita vetëm mesazhin — në këtë ambient nuk u dërgua "
                    "realisht.",
                }[lang]
            return {
                "de": "Ich habe die Nachricht gesendet.",
                "en": "I've sent the message.",
                "sq": "E dërgova mesazhin.",
            }[lang]
        if outcome.action == "save_opt_out":
            return {
                "de": "Ich habe vermerkt, dass Sie nicht mehr kontaktiert werden möchten.",
                "en": "I've recorded that you don't want to be contacted again.",
                "sq": "E regjistova që nuk dëshironi të kontaktoheni më.",
            }[lang]
        spoken = str(detail.get("spoken") or "").strip()
        if spoken:
            return spoken
        return {"de": "Erledigt.", "en": "Done.", "sq": "U krye."}[lang]
    if status is ActionStatus.AMBIGUOUS:
        return {
            "de": "Ich kann nicht sicher bestätigen, ob diese Aktion abgeschlossen wurde. "
            "Ich behaupte daher weder Erfolg noch Misserfolg.",
            "en": "I can't confirm for certain whether that action completed. "
            "So I won't claim success or failure.",
            "sq": "Nuk mund të konfirmoj me siguri nëse ky veprim u përfundua. "
            "Prandaj nuk pohoj as sukses as dështim.",
        }[lang]
    if status is ActionStatus.CANCELLED:
        return {
            "de": "In Ordnung, ich habe nichts gespeichert.",
            "en": "Okay, I haven't saved anything.",
            "sq": "Në rregull, nuk ruajta asgjë.",
        }[lang]
    if status is ActionStatus.SUPERSEDED:
        return {
            "de": "Verstanden. Der vorherige Vorschlag ist verworfen, und es wurde "
            "nichts gespeichert. Bitte nennen Sie mir die korrigierten Angaben.",
            "en": "Understood. The previous proposal has been discarded and nothing "
            "was saved. Please tell me the corrected details.",
            "sq": "Kuptova. Propozimi i mëparshëm u hodh poshtë dhe asgjë nuk u ruajt. "
            "Ju lutemi jepni detajet e korrigjuara.",
        }[lang]
    if status is ActionStatus.MISSING_INFORMATION:
        reply = str(detail.get("reply") or "").strip()
        if reply:
            return reply
        missing = detail.get("missing") or []
        return missing_info_reply(outcome.action, list(missing), language)
    if status is ActionStatus.AWAITING_CONFIRMATION:
        question = str(detail.get("question") or "").strip()
        if question:
            return question
    if status is ActionStatus.FAILED:
        spoken = str(detail.get("spoken") or "").strip()
        if spoken:
            return spoken
        reply = str(detail.get("reply") or "").strip()
        if reply:
            return reply
    return _failure_text(language)


# --------------------------------------------------------------------------------------
# booking draft (caller-stated slots; never executable by itself)
# --------------------------------------------------------------------------------------

_ISO_DATE = re.compile(r"\b(20\d{2})-(\d{1,2})-(\d{1,2})\b")
_NUMERIC_DATE = re.compile(
    r"\b(\d{1,2})([./-])(\d{1,2})(?:(?:[./-])(\d{2,4}))?\b"
)
_RELATIVE_DAYS: list[tuple[re.Pattern[str], int]] = [
    (re.compile(r"\b(?:übermorgen|ubermorgen|day\s+after\s+tomorrow|pasnes[eë]r)\b", re.I), 2),
    (re.compile(r"\b(?:morgen|tomorrow|nes[eë]r)\b", re.I), 1),
    (re.compile(r"\b(?:heute|today|sot[eë]?)\b", re.I), 0),
    (re.compile(r"\b(?:gestern|yesterday|dje)\b", re.I), -1),
]
_WEEKDAY_KEYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


def _yearless(day: int, month: int, today: date) -> date | None:
    try:
        candidate = date(today.year, month, day)
    except ValueError:
        return None
    if candidate < today:
        try:
            candidate = date(today.year + 1, month, day)
        except ValueError:
            return None
    return candidate


def _candidate_date(text: str, language: str, today: date) -> tuple[date | None, bool]:
    """(date, ambiguous) parsed from caller words; locale-aware, never guessed.

    Numeric dates: German/Albanian readings are day-first; an English
    month-first reading is accepted only when day-first is impossible
    (``12/29/2026``).  Both-plausible English numerics stay ambiguous and
    the caller is asked — appointment interpretation is never invented here
    beyond what the stated words conclusively mean.
    """
    lang = _lang_of(language)
    m = _ISO_DATE.search(text)
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3))), False
        except ValueError:
            return None, True
    for m in _NUMERIC_DATE.finditer(text):
        # "10.30 Uhr" is a time of day, not a numeric date — leave it to the
        # time extractor instead of misreading it as 10\.30 (MDY).
        if text[m.end():].lstrip().lower().startswith(("uhr", "oclock", "o'clock")):
            continue
        a, b = int(m.group(1)), int(m.group(3))
        year_raw = m.group(4)
        year = None
        if year_raw:
            year = int(year_raw) if len(year_raw) == 4 else 2000 + int(year_raw)
        if lang == "en":
            if a > 12 and 1 <= b <= 12:  # DMY conclusive
                day, month = a, b
            elif b > 12 and 1 <= a <= 12:  # MDY conclusive
                day, month = b, a
            elif 1 <= a <= 12 and 1 <= b <= 12:
                return None, True  # genuinely ambiguous — ask, never guess
            else:
                continue
        elif 1 <= a <= 31 and 1 <= b <= 12:  # de/sq readings are day-first
            day, month = a, b
        else:
            continue
        if year is not None:
            try:
                return date(year, month, day), False
            except ValueError:
                return None, True
        candidate = _yearless(day, month, today)
        return candidate, candidate is None
    parsed = _sentence_date(text)
    if parsed is not None:
        day, month, year = parsed
        if year is not None:
            try:
                return date(year, month, day), False
            except ValueError:
                return None, True
        candidate = _yearless(day, month, today)
        return candidate, candidate is None
    for pattern, offset in _RELATIVE_DAYS:
        if pattern.search(text):
            return today + timedelta(days=offset), False
    keys: list[str] = []
    for match in _WEEKDAY_WORD.finditer(_norm(text)):
        key = _WEEKDAY_INDEX.get(_norm(match.group(1)))
        if key and key not in keys:
            keys.append(key)
    if len(keys) == 1:
        delta = (_WEEKDAY_KEYS.index(keys[0]) - today.weekday()) % 7
        return today + timedelta(days=delta), False
    if len(keys) > 1:
        return None, True
    return None, False


def _mask_numeric_dates(text: str) -> str:
    """Blank conclusive numeric-date spans so their numbers are not read as times."""
    chars = list(text)
    for pattern in (_ISO_DATE, _NUMERIC_DATE):
        for m in pattern.finditer(text):
            a = int(m.group(1)) if pattern is _NUMERIC_DATE else int(m.group(2))
            b = int(m.group(2)) if pattern is _ISO_DATE else int(m.group(3))
            month_part = int(m.group(2)) if pattern is _ISO_DATE else int(m.group(3))
            day_part = int(m.group(3)) if pattern is _ISO_DATE else int(m.group(1))
            followed_by_uhr = text[m.end():].lstrip().lower().startswith(
                ("uhr", "oclock", "o'clock")
            )
            if not followed_by_uhr and (
                (1 <= day_part <= 31 and 1 <= month_part <= 12)
                or (1 <= a <= 12 and 1 <= b <= 31)
            ):
                for i in range(m.start(), m.end()):
                    chars[i] = " "
    return "".join(chars)


_TIME_COLON = re.compile(r"\b(\d{1,2}):(\d{2})(?!\d)")
_TIME_DOT_UHR = re.compile(
    r"\b(\d{1,2})\.(\d{2})\s*(?:uhr|oclock|o'clock)\b", re.IGNORECASE
)
_TIME_UHR = re.compile(r"\b(\d{1,2})\s*(?:uhr|oclock|o'clock)\b", re.IGNORECASE)
_TIME_AMPM = re.compile(r"\b(\d{1,2})\s*([ap])\.?m\.?\b", re.IGNORECASE)
_TIME_CONTEXT = re.compile(
    r"\b(?:um|at|ora|orën|oren|në|ne)\s+(\d{1,2})(?!\d)", re.IGNORECASE
)


def _extract_time(text: str) -> tuple[time | None, bool]:
    masked = _mask_numeric_dates(text)
    found: list[time] = []
    for m in _TIME_COLON.finditer(masked):
        hour, minute = int(m.group(1)), int(m.group(2))
        if hour <= 23 and minute <= 59:
            found.append(time(hour, minute))
    for m in _TIME_DOT_UHR.finditer(text):
        hour, minute = int(m.group(1)), int(m.group(2))
        if hour <= 23 and minute <= 59:
            found.append(time(hour, minute))
    for m in _TIME_UHR.finditer(masked):
        hour = int(m.group(1))
        if hour <= 23:
            found.append(time(hour, 0))
    for m in _TIME_AMPM.finditer(masked):
        hour = int(m.group(1))
        if 1 <= hour <= 12:
            if m.group(2).lower() == "p" and hour != 12:
                hour += 12
            if m.group(2).lower() == "a" and hour == 12:
                hour = 0
            found.append(time(hour, 0))
    if not found:
        for m in _TIME_CONTEXT.finditer(masked):
            hour = int(m.group(1))
            if hour <= 23:
                found.append(time(hour, 0))
    distinct = sorted(set(found))
    if len(distinct) == 1:
        return distinct[0], False
    if len(distinct) > 1:
        return None, True
    return None, False


@dataclass
class BookingDraft:
    """Caller-stated booking slots carried across turns (not executable)."""

    service: str | None = None
    booking_date: date | None = None
    booking_time: time | None = None

    def is_active(self) -> bool:
        return bool(self.service or self.booking_date or self.booking_time)

    def clear(self) -> None:
        self.service = None
        self.booking_date = None
        self.booking_time = None

    def merge_arguments(self, arguments: dict, *, overwrite: bool = True) -> bool:
        """Fold a proposed/executed booking's arguments into the draft."""
        changed = False
        service = arguments.get("service")
        if (
            isinstance(service, str)
            and service.strip()
            and (overwrite or not self.service)
        ):
            if self.service != service.strip():
                changed = True
            self.service = service.strip()
        start = str(arguments.get("start_at") or "").strip()
        if start:
            try:
                parsed = datetime.fromisoformat(start.replace("Z", "+00:00"))
            except ValueError:
                parsed = None
            if parsed is not None and (overwrite or self.booking_date is None):
                if self.booking_date != parsed.date() or self.booking_time != parsed.time().replace(tzinfo=None):
                    changed = True
                self.booking_date = parsed.date()
                self.booking_time = parsed.time().replace(tzinfo=None)
        return changed

    def merge_text(
        self, text: str, index: FactIndex, language: str, now: datetime
    ) -> bool:
        """Merge caller-stated service/date/time from one utterance. True if changed."""
        changed = False
        services = index.services_mentioned(text or "")
        if len(services) == 1 and self.service != services[0].name:
            self.service = services[0].name
            changed = True
        today = now.date()
        found_date, ambiguous_date = _candidate_date(text or "", language, today)
        if ambiguous_date:
            if self.booking_date is not None:
                self.booking_date = None
                changed = True
        elif found_date is not None:
            if found_date < today:
                if self.booking_date is not None:
                    self.booking_date = None
                    changed = True
            elif self.booking_date != found_date:
                self.booking_date = found_date
                changed = True
        found_time, ambiguous_time = _extract_time(text or "")
        if ambiguous_time:
            if self.booking_time is not None:
                self.booking_time = None
                changed = True
        elif found_time is not None and self.booking_time != found_time:
            self.booking_time = found_time
            changed = True
        # "on Friday at 9" said after 9am on Friday means the next Friday.
        if (
            self.booking_date == today
            and self.booking_time is not None
            and self.booking_time <= now.time()
        ):
            self.booking_date = today + timedelta(days=7)
            changed = True
        return changed

    def missing_fields(self, index: FactIndex) -> list[str]:
        missing: list[str] = []
        bookable = [s for s in index.services if s.active and s.bookable]
        if bookable and not self.service:
            missing.append("service")
        if self.booking_date is None:
            missing.append("date")
        if self.booking_time is None:
            missing.append("time")
        return missing

    def arguments(self, timezone: str) -> dict:
        if self.booking_date is None or self.booking_time is None:
            return {}
        start = datetime.combine(
            self.booking_date, self.booking_time, tzinfo=ZoneInfo(timezone or "UTC")
        )
        args: dict = {"start_at": start.isoformat()}
        if self.service:
            args["service"] = self.service
        return args

    def summary(self) -> str:
        parts: list[str] = []
        if self.service:
            parts.append(f"service={self.service}")
        if self.booking_date:
            parts.append(f"date={self.booking_date.isoformat()}")
        if self.booking_time:
            parts.append(f"time={self.booking_time.strftime('%H:%M')}")
        return ", ".join(parts)


def intent_of(action: str | None) -> Intent:
    return {
        "book_appointment": Intent.BOOKING,
        "reschedule_appointment": Intent.BOOKING,
        "cancel_appointment": Intent.BOOKING,
        "create_support_ticket": Intent.TICKET,
        "request_callback": Intent.CALLBACK,
    }.get(action or "", Intent.NONE)
