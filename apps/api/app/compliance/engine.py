"""Compliance & disclosure policy engine (spec §2, §35, §36).

**This is deliberately outside the LLM.** A prompt-injected document, a clever caller or a
misbehaving model must not be able to disable a disclosure, place a call outside permitted hours
or dial a number on the do-not-call list. Every check here is a plain function over data the
model does not control (spec §38, ADR-009).

Scope note, stated plainly in the product as well: this engine **helps implement** a compliance
policy. It does not make a deployment legally compliant, and the product never claims that it
does (spec §35).
"""

from __future__ import annotations

import datetime as dt
import enum
from dataclasses import dataclass, field
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


class BlockReason(str, enum.Enum):
    NONE = "none"
    DO_NOT_CALL = "do_not_call"
    OPTED_OUT = "opted_out"
    NO_CONSENT = "no_consent"
    OUTSIDE_CALLING_HOURS = "outside_calling_hours"
    HOLIDAY = "holiday"
    TENANT_SUSPENDED = "tenant_suspended"
    CONCURRENCY_LIMIT = "concurrency_limit"
    QUOTA_EXCEEDED = "quota_exceeded"
    DISCLOSURE_NOT_POSSIBLE = "disclosure_not_possible"
    BLACKLISTED = "blacklisted"


@dataclass(slots=True)
class CompliancePolicy:
    """Resolved per-tenant + per-agent policy. Plain data, no DB access."""

    country_code: str = "DE"
    timezone: str = "Europe/Berlin"
    #: Local wall-clock window in which outbound calls may be placed.
    calling_window: tuple[str, str] = ("09:00", "18:00")
    allowed_weekdays: frozenset[int] = frozenset({1, 2, 3, 4, 5})  # Mon=1 … Sun=7
    holidays: tuple[str, ...] = ()
    #: Jurisdiction requires telling the caller they are speaking to a machine.
    disclosure_required: bool = True
    #: Jurisdiction requires consent before recording.
    recording_consent_required: bool = True
    recording_enabled: bool = False
    #: Jurisdiction requires prior consent for marketing calls.
    marketing_consent_required: bool = True
    max_retries: int = 2
    retry_spacing_minutes: int = 180
    max_concurrent_calls: int = 1
    monthly_minutes_quota: int = 500


@dataclass(slots=True)
class JurisdictionRule:
    code: str
    name: str
    disclosure_required: bool
    recording_consent_required: bool
    marketing_consent_required: bool
    calling_window: tuple[str, str]
    allowed_weekdays: frozenset[int]
    notes: str


#: A deliberately small, conservative starter set. A deployment MUST review this against local
#: law with a qualified adviser — the engine encodes defaults, not legal advice.
JURISDICTIONS: dict[str, JurisdictionRule] = {
    "DE": JurisdictionRule(
        code="DE",
        name="Germany",
        disclosure_required=True,
        recording_consent_required=True,
        marketing_consent_required=True,
        calling_window=("08:00", "20:00"),
        allowed_weekdays=frozenset({1, 2, 3, 4, 5, 6}),
        notes=(
            "UWG §7 requires prior express consent for telephone advertising to consumers; "
            "BDSG/DSGVO require a lawful basis for recording. Sundays and public holidays are "
            "generally excluded for advertising calls."
        ),
    ),
    "AT": JurisdictionRule(
        code="AT",
        name="Austria",
        disclosure_required=True,
        recording_consent_required=True,
        marketing_consent_required=True,
        calling_window=("08:00", "19:00"),
        allowed_weekdays=frozenset({1, 2, 3, 4, 5, 6}),
        notes="TKG §174 / UWG: prior consent required for automated marketing calls.",
    ),
    "CH": JurisdictionRule(
        code="CH",
        name="Switzerland",
        disclosure_required=True,
        recording_consent_required=True,
        marketing_consent_required=True,
        calling_window=("08:00", "20:00"),
        allowed_weekdays=frozenset({1, 2, 3, 4, 5, 6}),
        notes="UWG Art. 3(1)(o): consent required; 'Robinson list' / '*' entries must be respected.",
    ),
    "XK": JurisdictionRule(
        code="XK",
        name="Kosovo",
        disclosure_required=True,
        recording_consent_required=True,
        marketing_consent_required=True,
        calling_window=("08:00", "19:00"),
        allowed_weekdays=frozenset({1, 2, 3, 4, 5, 6}),
        notes="Law No. 06/L-082 on Protection of Personal Data; consent-based marketing.",
    ),
    "AL": JurisdictionRule(
        code="AL",
        name="Albania",
        disclosure_required=True,
        recording_consent_required=True,
        marketing_consent_required=True,
        calling_window=("08:00", "19:00"),
        allowed_weekdays=frozenset({1, 2, 3, 4, 5, 6}),
        notes="Law No. 9887 on Personal Data Protection; consent-based marketing.",
    ),
    "GB": JurisdictionRule(
        code="GB",
        name="United Kingdom",
        disclosure_required=True,
        recording_consent_required=False,
        marketing_consent_required=True,
        calling_window=("08:00", "20:00"),
        allowed_weekdays=frozenset({1, 2, 3, 4, 5, 6}),
        notes="PECR reg. 19-22; TPS/CTPS screening expected. UK GDPR for recordings.",
    ),
    "US": JurisdictionRule(
        code="US",
        name="United States (federal baseline)",
        disclosure_required=True,
        recording_consent_required=True,
        marketing_consent_required=True,
        calling_window=("08:00", "21:00"),
        allowed_weekdays=frozenset({1, 2, 3, 4, 5, 6, 7}),
        notes=(
            "TCPA: prior express written consent for marketing; internal DNC plus the National "
            "DNC Registry. Recording consent varies by state (all-party states are stricter) — "
            "the engine defaults to the strictest common denominator."
        ),
    ),
    "DEFAULT": JurisdictionRule(
        code="DEFAULT",
        name="Unknown jurisdiction (conservative defaults)",
        disclosure_required=True,
        recording_consent_required=True,
        marketing_consent_required=True,
        calling_window=("09:00", "18:00"),
        allowed_weekdays=frozenset({1, 2, 3, 4, 5}),
        notes="No jurisdiction matched — the strictest reasonable defaults are applied.",
    ),
}


def get_jurisdiction_rule(country_code: str | None) -> JurisdictionRule:
    if not country_code:
        return JURISDICTIONS["DEFAULT"]
    return JURISDICTIONS.get(country_code.upper(), JURISDICTIONS["DEFAULT"])


@dataclass(slots=True)
class ComplianceDecision:
    allowed: bool
    reason: BlockReason = BlockReason.NONE
    detail: str = ""
    #: Disclosures that MUST be played, in order.
    required_disclosures: list[str] = field(default_factory=list)
    #: True when the caller must consent before recording starts.
    requires_recording_consent: bool = False
    #: The next moment a call would be allowed, when blocked by hours.
    next_allowed_at: dt.datetime | None = None


class ComplianceEngine:
    """Evaluates policies. Pure functions over supplied data — easy to test exhaustively."""

    def __init__(self, policy: CompliancePolicy) -> None:
        self.policy = policy
        self.rule = get_jurisdiction_rule(policy.country_code)

    # -- timezone helpers ---------------------------------------------------------------

    def _tz(self) -> ZoneInfo:
        try:
            return ZoneInfo(self.policy.timezone)
        except (ZoneInfoNotFoundError, ValueError):
            return ZoneInfo("UTC")

    def local_now(self, now: dt.datetime | None = None) -> dt.datetime:
        base = now or dt.datetime.now(dt.UTC)
        if base.tzinfo is None:
            base = base.replace(tzinfo=dt.UTC)
        return base.astimezone(self._tz())

    # -- checks -------------------------------------------------------------------------

    def check_calling_hours(self, *, now: dt.datetime | None = None) -> ComplianceDecision:
        local = self.local_now(now)
        if local.strftime("%Y-%m-%d") in self.policy.holidays:
            return ComplianceDecision(
                False,
                BlockReason.HOLIDAY,
                f"{local.date().isoformat()} is a configured holiday",
                next_allowed_at=self._next_window(local),
            )

        # ISO weekday: Monday=1 … Sunday=7
        if local.isoweekday() not in self.policy.allowed_weekdays:
            return ComplianceDecision(
                False,
                BlockReason.OUTSIDE_CALLING_HOURS,
                f"weekday {local.isoweekday()} is not in the allowed set",
                next_allowed_at=self._next_window(local),
            )

        start, end = self.policy.calling_window
        start_t = dt.time.fromisoformat(start)
        end_t = dt.time.fromisoformat(end)
        current = local.time()
        if not (start_t <= current <= end_t):
            return ComplianceDecision(
                False,
                BlockReason.OUTSIDE_CALLING_HOURS,
                f"local time {current.strftime('%H:%M')} is outside "
                f"{start}-{end} ({self.policy.timezone})",
                next_allowed_at=self._next_window(local),
            )
        return ComplianceDecision(True)

    def _next_window(self, local: dt.datetime) -> dt.datetime:
        start, _end = self.policy.calling_window
        start_t = dt.time.fromisoformat(start)
        candidate = local.replace(hour=start_t.hour, minute=start_t.minute, second=0, microsecond=0)
        for _ in range(14):
            if (
                candidate.isoweekday() in self.policy.allowed_weekdays
                and candidate.strftime("%Y-%m-%d") not in self.policy.holidays
                and candidate > local
            ):
                return candidate
            candidate = (candidate + dt.timedelta(days=1)).replace(
                hour=start_t.hour, minute=start_t.minute, second=0, microsecond=0
            )
        return candidate

    def check_outbound(
        self,
        *,
        phone: str,
        is_marketing: bool = False,
        on_do_not_call: bool = False,
        opted_out: bool = False,
        has_marketing_consent: bool = False,
        attempts: int = 0,
        active_calls: int = 0,
        minutes_used: int = 0,
        now: dt.datetime | None = None,
    ) -> ComplianceDecision:
        """The single gate every outbound dial passes through (spec §36)."""
        if on_do_not_call:
            return ComplianceDecision(
                False, BlockReason.DO_NOT_CALL, f"{phone} is on the internal do-not-call list"
            )
        if opted_out:
            return ComplianceDecision(
                False, BlockReason.OPTED_OUT, f"{phone} has opted out of contact"
            )
        if attempts > self.policy.max_retries:
            return ComplianceDecision(
                False,
                BlockReason.NONE,
                f"retry limit reached ({attempts} > {self.policy.max_retries})",
            )
        if active_calls >= self.policy.max_concurrent_calls:
            return ComplianceDecision(
                False,
                BlockReason.CONCURRENCY_LIMIT,
                f"{active_calls} active calls (limit {self.policy.max_concurrent_calls})",
            )
        if minutes_used >= self.policy.monthly_minutes_quota:
            return ComplianceDecision(
                False, BlockReason.QUOTA_EXCEEDED, "monthly minute quota exhausted"
            )
        if is_marketing and self.rule.marketing_consent_required and not has_marketing_consent:
            return ComplianceDecision(
                False,
                BlockReason.NO_CONSENT,
                f"{self.rule.name} requires prior consent for marketing calls",
            )

        hours = self.check_calling_hours(now=now)
        if not hours.allowed:
            return hours

        disclosures: list[str] = []
        if self.rule.disclosure_required or self.policy.disclosure_required:
            disclosures.append("automation_disclosure")

        return ComplianceDecision(
            True,
            BlockReason.NONE,
            "outbound call permitted",
            required_disclosures=disclosures,
            requires_recording_consent=(
                self.policy.recording_enabled and self.rule.recording_consent_required
            ),
        )

    def check_inbound(self) -> ComplianceDecision:
        """Inbound calls are never blocked by calling hours — the caller dialled us."""
        disclosures: list[str] = []
        if self.rule.disclosure_required or self.policy.disclosure_required:
            disclosures.append("automation_disclosure")
        if self.policy.recording_enabled and self.rule.recording_consent_required:
            disclosures.append("recording_notice")
        return ComplianceDecision(
            True,
            BlockReason.NONE,
            "inbound call accepted",
            required_disclosures=disclosures,
            requires_recording_consent=(
                self.policy.recording_enabled and self.rule.recording_consent_required
            ),
        )

    def build_disclosure_text(self, language: str = "de", *, custom: str = "") -> str:
        if custom.strip():
            return custom.strip()
        return DEFAULT_DISCLOSURES.get(language, DEFAULT_DISCLOSURES["de"])

    def build_recording_notice(self, language: str = "de", *, custom: str = "") -> str:
        if custom.strip():
            return custom.strip()
        return DEFAULT_RECORDING_NOTICES.get(language, DEFAULT_RECORDING_NOTICES["de"])


DEFAULT_DISCLOSURES: dict[str, str] = {
    "de": (
        "Guten Tag, Sie sprechen mit einem automatischen Sprachassistenten. "
        "Wie kann ich Ihnen helfen?"
    ),
    "sq": ("Përshëndetje, po bisedoni me një asistent automatik zanor. Si mund t'ju ndihmoj?"),
    "en": "Hello, you are speaking with an automated voice assistant. How can I help you?",
}

DEFAULT_RECORDING_NOTICES: dict[str, str] = {
    "de": "Hinweis: Dieses Gespräch wird aufgezeichnet.",
    "sq": "Vërejtje: Ky bisedë po regjistrohet.",
    "en": "Please note: this call is being recorded.",
}
