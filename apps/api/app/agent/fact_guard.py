"""FactGuard — deterministic approval of critical statements (Phase 3.1 correctness).

Owner rules this module implements:

* A critical number is approved only when it binds to the STRUCTURED record it
  belongs to — a service's price validates statements about THAT service, never
  about another service, and a number appearing in retrieved text is never proof
  of anything (retrieved material does not feed the allowlist at all).
* Bound claims are checked against the canonical LOCALIZED rendering of the
  record (natural sentences, never JSON). Mismatched claims are replaced by the
  canonical sentence; unbindable claims are replaced by an honest, promise-free
  sentence.
* A success claim (ticket/callback/appointment/transfer/follow-up) requires a
  matching successful tool execution for the SAME action and record in this
  turn. A result for another action never authorizes it.
* Regular expressions are ADDITIONAL protection for finding candidate claims —
  they are explicitly not a complete factual-correctness guarantee. The
  guarantee layer is the structured binding + evidence requirement; anything the
  detector cannot bind does not pass as a critical claim.

Text and voice share this gate: the conversation layer streams deltas through
:class:`TurnGuard` before any consumer (browser transcript, history, TTS) sees
them, so an unvalidated critical claim is never emitted and retracted later.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any
from zoneinfo import ZoneInfo

from app.voice.sentences import SentenceChunker

# --------------------------------------------------------------------------------------
# structured index
# --------------------------------------------------------------------------------------


def _norm(text: str) -> str:
    """Lowercase, strip diacritics, collapse whitespace — for binding, never for speech."""
    text = unicodedata.normalize("NFKD", text or "")
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", text).strip().lower()


@dataclass(frozen=True)
class ServiceFact:
    key: str
    name: str
    price: str | None
    currency: str
    qualifier: str  # "exact" | "from" | "estimate"
    unit: str
    #: alternative names in any language (normalised), bound like parentheticals
    aliases: tuple[str, ...] = ()
    #: owner-maintained lifecycle (V2 §3): inactive services are never quoted,
    #: non-bookable services are refused by the booking path server-side.
    duration_minutes: int | None = None
    active: bool = True
    bookable: bool = True


@dataclass(frozen=True)
class DiscountFact:
    """One owner-approved discount rule (verbatim text, never computed).

    ``i18n`` carries optional per-language owner overrides (``text_en`` /
    ``conditions_en`` … keys of the raw discount dict) so an English session
    can render English terms instead of mixing languages (Round-3 O4).
    """

    text: str
    conditions: str
    i18n: dict[str, tuple[str, str]] = field(default_factory=dict)


@dataclass(frozen=True)
class ExceptionFact:
    date: str
    label: str
    closed: bool
    hours: str


class FactIndex:
    """The owner's structured facts, indexed for binding — nothing else."""

    def __init__(
        self,
        services: list[ServiceFact],
        hours: dict[str, str],
        exceptions: list[ExceptionFact],
        discounts: list[DiscountFact] | None = None,
    ) -> None:
        self.services = services
        self.hours = hours
        self.exceptions = exceptions
        self.discounts: list[DiscountFact] = discounts or []

    @classmethod
    def from_facts(cls, facts: dict | None) -> FactIndex:
        services: list[ServiceFact] = []
        for raw in (facts or {}).get("services") or []:
            if not isinstance(raw, dict):
                continue
            name = str(raw.get("name") or "").strip()
            if not name:
                continue
            qualifier = str(raw.get("price_qualifier") or "exact").strip().lower()
            price_text = str(raw.get("price")).strip() if raw.get("price") else None
            # Older owner facts stored "ab 39" inside the price field while the
            # qualifier stayed "exact". Normalise that shape once here so matching,
            # qualifier enforcement and canonical rendering all agree.
            if price_text:
                m = re.match(r"^(?:ab|from|starting\s+(?:from|at)|nga)\s+(.+)$", price_text, re.IGNORECASE)
                if m:
                    price_text = m.group(1).strip()
                    qualifier = "from"
            alias_values: list[str] = []
            for entry in raw.get("aliases") or []:
                alias = str(entry).strip()
                if alias and _norm(alias) and _norm(alias) != _norm(name):
                    alias_values.append(alias)
            raw_duration = raw.get("duration_minutes")
            try:
                duration = int(raw_duration) if raw_duration not in (None, "") else None
            except (TypeError, ValueError):
                duration = None
            if duration is not None and not (5 <= duration <= 600):
                duration = None
            if qualifier not in ("from", "estimate"):
                qualifier = "exact"
            services.append(
                ServiceFact(
                    key=_norm(name).replace(" ", "-"),
                    name=name,
                    price=price_text,
                    currency=str(raw.get("currency") or "").strip(),
                    qualifier=qualifier,
                    unit=str(raw.get("unit") or "").strip(),
                    aliases=tuple(alias_values),
                    duration_minutes=duration,
                    active=bool(raw.get("active", True)),
                    bookable=bool(raw.get("bookable", True)),
                )
            )
        hours = {
            str(k): str(v).strip()
            for k, v in ((facts or {}).get("opening_hours") or {}).items()
            if str(v).strip()
        }
        exceptions: list[ExceptionFact] = []
        for raw in (facts or {}).get("exceptions") or []:
            if not isinstance(raw, dict):
                continue
            date = str(raw.get("date") or "").strip()
            label = str(raw.get("label") or "").strip()
            if not date and not label:
                continue
            exceptions.append(
                ExceptionFact(
                    date=date,
                    label=label,
                    closed=bool(raw.get("closed", True)),
                    hours=str(raw.get("hours") or "").strip(),
                )
            )
        discounts: list[DiscountFact] = []
        for raw in (facts or {}).get("discounts") or []:
            if not isinstance(raw, dict):
                continue
            description = str(raw.get("description") or "").strip()
            if not description:
                continue
            # Optional per-language owner overrides: description_en/conditions_en …
            # let an English session render English terms (no mixed-language reply).
            i18n: dict[str, tuple[str, str]] = {}
            for lg in ("de", "en", "sq"):
                alt = str(raw.get(f"description_{lg}") or "").strip()
                if alt:
                    i18n[lg] = (alt, str(raw.get(f"conditions_{lg}") or "").strip())
            discounts.append(
                DiscountFact(
                    text=description,
                    conditions=str(raw.get("conditions") or "").strip(),
                    i18n=i18n,
                )
            )
        return cls(services, hours, exceptions, discounts)

    def services_mentioned(self, sentence: str) -> list[ServiceFact]:
        """Services mentioned by their primary name or a parenthetical translation.

        Owner facts often carry bilingual names like "Damenhaarschnitt (women's
        haircut)". Requiring every token (including the translation) blocked every
        price answer in the owner's real agent, so each name variant is an
        alternative token group: primary tokens OR parenthetical tokens.
        """
        needle = _norm(sentence)

        def _tokens(text: str) -> list[str]:
            toks = [t for t in _norm(text).split() if len(t) >= 3]
            return toks or ([_norm(text)] if _norm(text) else [])

        hits: list[ServiceFact] = []
        for service in self.services:
            primary = service.name.split("(")[0]
            groups = [_tokens(primary)]
            for inside in re.findall(r"\(([^)]*)\)", service.name):
                toks = _tokens(inside)
                if toks:
                    groups.append(toks)
            for alias in service.aliases:
                # An alias is an ALTERNATIVE, so every alias token must appear
                # (same rule as the parenthetical translation).
                toks = _tokens(alias)
                if toks:
                    groups.append(toks)
            def _token_present(token: str) -> bool:
                if re.search(rf"\b{re.escape(token)}", needle):
                    return True
                # Albanian definite/genitive inflection changes only the final
                # vowel ("prerja" -> "prerjes"); a >=5-char stem keeps the
                # binding while avoiding short-token false positives (V2.3 B6).
                if len(token) >= 6:
                    return bool(re.search(rf"\b{re.escape(token[:-1])}", needle))
                return False

            if any(group and all(_token_present(t) for t in group) for group in groups):
                hits.append(service)
        return hits


def match_service(index: FactIndex, name: str) -> ServiceFact | None:
    """The single service a free-text label refers to; None when unknown or ambiguous."""
    hits = index.services_mentioned(name or "")
    if len(hits) == 1:
        return hits[0]
    return None


def service_duration(index: FactIndex, name: str) -> int | None:
    """Owner-maintained duration for an active service (scheduling integration)."""
    service = match_service(index, name)
    if service is not None and service.active and service.duration_minutes:
        return service.duration_minutes
    return None


def booking_refusal(index: FactIndex, name: str, language: str) -> str | None:
    """Server-side booking eligibility (V2 §3): refuse an inactive or
    non-bookable service with an honest sentence; None = booking may proceed.
    Ambiguous labels are never refused here — guessing would be worse."""
    service = match_service(index, name)
    if service is None or (service.active and service.bookable):
        return None
    if not service.active:
        return render_discontinued(service, language)
    lang = _lang_of(language)
    if lang == "en":
        return f"Please call us to book {service.name} — it can't be booked online."
    if lang == "sq":
        return f"Ju lutemi telefononi për {service.name} — nuk rezervohet online."
    return f"Bitte rufen Sie an, um {service.name} zu buchen — online nicht buchbar."


# --------------------------------------------------------------------------------------
# detection (additional protection — binding decides, not these regexes)
# --------------------------------------------------------------------------------------

_CURRENCY = r"(?:€|EUR|USD|CHF|£|Lek(?:e)?|Euro|Dollar|Pfund)"
_AMOUNT = r"(\d{1,4}(?:[.,]\d{1,2})?)"
_PRICE_CONTEXT = r"(?:kostet|kosten|costs?|kushton|preis|price)"

_PRICE_RES = [
    re.compile(rf"{_CURRENCY}\s*{_AMOUNT}", re.IGNORECASE),
    re.compile(rf"{_AMOUNT}\s*{_CURRENCY}", re.IGNORECASE),
    re.compile(rf"{_PRICE_CONTEXT}\D{{0,24}}{_AMOUNT}", re.IGNORECASE),
]
_FROM_QUALIFIER = re.compile(
    r"\b(?:ab|from|starting(?:\s+from)?|starting\s+at|mindestens|nga)\b", re.IGNORECASE
)

_TIME_RANGE = re.compile(
    r"\b(\d{1,2})[:.](\d{2})\s*(?:[-–—]|bis|\bto\b|until)\s*(\d{1,2})[:.](\d{2})\b",
    re.IGNORECASE,
)

_WEEKDAYS = {
    # key -> (english, german, albanian-locale-forms). The definite
    # accusative forms ("të martën" — "on Tuesday") are what natural SQ
    # opening-hours questions use (audit D-VAL-1); both diacritic and
    # plain-ASCII spellings are listed (index keys are _norm-folded).
    "mon": ("Monday", "Montag", ("e hene", "e hënë", "të hënën", "te henen")),
    "tue": ("Tuesday", "Dienstag", ("e martë", "e marte", "të martën", "te marten")),
    "wed": ("Wednesday", "Mittwoch", ("e merkure", "e mërkurë", "të mërkurën", "te merkuren")),
    "thu": ("Thursday", "Donnerstag", ("e enjte", "të enjten", "te enjten")),
    "fri": ("Friday", "Freitag", ("e premtë", "e premte", "të premten")),
    "sat": ("Saturday", "Samstag", ("e shtune", "e shtunë", "të shtunën", "te shtunen")),
    "sun": ("Sunday", "Sonntag", ("e diel", "të dielën", "te dielen")),
}
_WEEKDAY_INDEX: dict[str, str] = {}
for _key, (_en, _de, _sq) in _WEEKDAYS.items():
    _WEEKDAY_INDEX[_en.lower()] = _key
    _WEEKDAY_INDEX[_de.lower()] = _key
    for _form in _sq:
        _WEEKDAY_INDEX[_norm(_form)] = _key

_WEEKDAY_WORD = re.compile(
    r"\b("
    + "|".join(
        sorted(
            (
                re.escape(w)
                for w, v in _WEEKDAY_INDEX.items()
            ),
            key=len,
            reverse=True,
        )
    )
    + r")\b",
    re.IGNORECASE,
)

_RELATIVE_DAY = [
    (re.compile(r"\b(?:heute|today|sotë|sote)\b", re.IGNORECASE), 0),
    (re.compile(r"\b(?:morgen|tomorrow|nesër|neser)\b", re.IGNORECASE), 1),
    (re.compile(r"\b(?:gestern|yesterday|dje)\b", re.IGNORECASE), -1),
]
_WEEKEND = re.compile(r"\b(?:wochenende|weekend|fundjavë|fundjave)\b", re.IGNORECASE)

_ABS_DATE = re.compile(r"\b(\d{1,2})[./](\d{1,2})(?:[./](\d{2,4}))?\b")
_MONTHS = {
    "january": 1, "januar": 1, "janar": 1,
    "february": 2, "februar": 2, "shkurt": 2,
    "march": 3, "märz": 3, "mars": 3,
    "april": 4, "prill": 4,
    "may": 5, "mai": 5, "maj": 5,
    "june": 6, "juni": 6, "qershor": 6,
    "july": 7, "juli": 7, "korrik": 7,
    "august": 8, "gusht": 8,
    "september": 9, "shtator": 9,
    "october": 10, "oktober": 10, "tetor": 10,
    "november": 11, "nëntor": 11, "nentor": 11,
    "december": 12, "dezember": 12, "dhjetor": 12,
}
_MONTHS_ALT = "|".join(sorted(_MONTHS, key=len, reverse=True))
_MONTH_NAME = re.compile(
    r"\b(\d{1,2})(?:st|nd|rd|th)?\.?\s+(" + _MONTHS_ALT + r")",
    re.IGNORECASE,
)
#: English puts the month first ("December 24th", "December 31"); German and
#: Albanian put the day first. Without this pattern an English holiday question
#: fell through to the generic weekly-hours summary.
_MONTH_FIRST = re.compile(
    r"\b(" + _MONTHS_ALT + r")\s+(\d{1,2})(?:st|nd|rd|th)?\b",
    re.IGNORECASE,
)

_OPEN_WORDS = re.compile(
    r"\b(?:geöffnet|offen|open|hapur|mit\s+geöffnet)\b", re.IGNORECASE
)
_CLOSED_WORDS = re.compile(
    r"\b(?:geschlossen|closed|mbyllur|zu\s*(?:für|gegenüber)?|nicht\s+geöffnet)\b",
    re.IGNORECASE,
)

# success claims per action category (detection only — evidence decides)
_CLAIM_PATTERNS: dict[str, list[re.Pattern[str]]] = {
    "support_ticket_created": [
        re.compile(r"(?:anliegen|ticket|vorgangsnummer|fallnummer)\b[^.]{0,40}"
                   r"(?:gespeichert|angelegt|erstellt|notiert|erfasst|angegangen)", re.I),
        re.compile(r"(?:ich\w*\s+habe|wir\w*\s+habe\w*)[^.]{0,60}"
                   r"(?:ticket|anliegen)[^.]{0,60}(?:angelegt|gespeichert|notiert|erfasst)", re.I),
        re.compile(r"(?:your\s+)?(?:request|ticket|case|issue)\b[^.]{0,50}"
                   r"(?:saved|created|logged|recorded|taken\s+down|opened)", re.I),
        re.compile(r"(?:i|we)(?:'ve|\s+have|\s+ve)\s+[^.]{0,50}"
                   r"(?:saved|created|logged|recorded|noted|opened)\b", re.I),
        re.compile(r"(?:k[eë]rkesa|tiketa|rokerese)\b[^.]{0,50}"
                   r"(?:ruajtur|regjistruar|u\s+sh[eë]nua|u\s+regjistrua)", re.I),
    ],
    "callback_requested": [
        re.compile(r"(?:r[üu]ckruf\w*|ruckruf\w*|callback\w*)[^.]{0,60}"
                   r"(?:notiert|gespeichert|vorgemerkt|vereinbart|best[äa]tigt|eingeplant|gemacht|"
                   r"erhalten|aufgenommen|entgegengenommen)", re.I),
        re.compile(r"(?:ich\w*\s+(?:rufe|melde)|wir\w*\s+rufen)\w*\s+[^.]{0,40}"
                   r"(?:an|zur[üu]ck|mich|mit\s+ihnen)", re.I),
        re.compile(r"(?:sie|er|es|wir|ich)\s+werden?\s+[^.]{0,40}zur[üu]ckgeruf\w*", re.I),
        re.compile(r"(?:sie|du)\s+(?:erhalten|bekommen|erhältst|bekommst)\s+[^.]{0,30}"
                   r"(?:r[üu]ckruf|callback)", re.I),
        re.compile(r"(?:\bwe(?:'ll| will| would| are going to)|\bi(?:'ll| will))\s+[^.]{0,40}"
                   r"(?:call\s+you|ring\s+you|follow\s+up|get\s+back|reach\s+out)", re.I),
        re.compile(r"(?:you|they|he|she|we)\s+(?:will|are going to|'ll)\s+(?:be\s+)?"
                   r"(?:called|rung|contacted)\s+back", re.I),
        re.compile(r"(?:we|you)\s+(?:will|shall|should|can)\s+[^.]{0,30}expect\s+[^.]{0,20}call", re.I),
        re.compile(r"callback\w*[^.]{0,60}(?:saved|created|logged|recorded|noted|pending|requested|"
                   r"taken\s+down|received)", re.I),
        re.compile(r"(?:saved|created|logged|recorded|noted|taken|received)[^.]{0,40}"
                   r"(?:callback|r[üu]ckruf|thirrje)", re.I),
        re.compile(r"(?:your\s+)?callback\s+request\b[^.]{0,50}(?:saved|recorded|noted|taken|logged)", re.I),
        re.compile(r"(?:thirrja|k[eë]rkesa(?:\s+\w+){0,3}\s+p[eë]r\s+thirrje)\b[^.]{0,50}"
                   r"(?:ruajt\w*|regjistruar|u\s+sh[eë]nua|n[eë]\s+pritje)", re.I),
        re.compile(r"(?:do\s+tu\s+ju|do\s+ju)\s+[^.]{0,30}telefon[^.]{0,30}", re.I),
        # "Ich habe den Rückruf angefragt. Bitte warten Sie, bis ich Sie kontaktiere."
        re.compile(r"(?:r[üu]ckruf\w*|callback\w*)[^.]{0,40}"
                   r"(?:angefragt|angefordert|beantragt|veranlasst)", re.I),
        re.compile(r"(?:warten\s+sie|bitte\s+warten)[^.]{0,40}"
                   r"(?:kontaktier\w*|melde\w*|anruf\w*|zur[üu]ck)", re.I),
        re.compile(r"(?:ich|wir)\s+(?:kontaktiere|melde|rufe)\w*\s+(?:sie|mich|uns)"
                   r"[^.]{0,30}", re.I),
        re.compile(r"(?:ich|wir)\s+(?:melde|melden)\s+(?:mich|uns)[^.]{0,30}", re.I),
        re.compile(r"(?:i|we)\s*(?:will|'ll|am\s+going\s+to|are\s+going\s+to)?\s*"
                   r"(?:contact|call|get\s+back\s+to|reach\s+out\s+to)\s+you", re.I),
        re.compile(r"wait\s+(?:for|until)\s+(?:my|our)\s+(?:call|contact)", re.I),
    ],
    "appointment_booked": [
        re.compile(r"(?:termin|appointment|reservierung|booking|rendez-vous)\b[^.]{0,60}"
                   r"(?:gebucht|reserviert|best[äa]tigt|vereinbart|gespeichert|registriert|"
                   r"eingetragen|erfasst|vorgemerkt|fixed|booked|reserved|confirmed|"
                   r"arranged|saved|stored|registered|scheduled)", re.I),
        re.compile(r"(?:ich\w*\s+habe|wir\w*\s+haben|we've|i've)\s+[^.]{0,50}"
                   r"(?:gebucht|reserviert|gespeichert|registriert|eingetragen|erfasst|"
                   r"booked|reserved|saved|stored|registered)", re.I),
        re.compile(r"(?:takimi|termini|rezervimi)\b[^.]{0,50}"
                   r"(?:u\s+rezervua|u\s+konfirmua|eshte\s+regjistruar|u\s+programua|"
                   r"ruajtur|regjistruar)", re.I),
    ],
    "transfer": [
        re.compile(r"(?:ich\w*\s+verbinde|we're\s+transferring|i'm\s+transferring|let\s+me\s+transfer)"
                   r"[^.]{0,60}", re.I),
        re.compile(r"(?:ju\s+werde|do\s+t'ju\s+lidh|do\s+ju\s+lidh)[^.]{0,60}", re.I),
    ],
    "appointment_cancelled": [
        re.compile(r"(?:termin|appointment)\b[^.]{0,60}"
                   r"(?:storniert|abgesagt|cancelled|canceled|anuluar|u\s+anulua)", re.I),
        re.compile(r"(?:ich\w*\s+habe|we've|i've)\s+[^.]{0,50}"
                   r"(?:storniert|abgesagt|cancelled|canceled|anuluar)", re.I),
    ],
    "appointment_rescheduled": [
        re.compile(r"(?:termin|appointment)\b[^.]{0,60}"
                   r"(?:verschoben|umgebucht|rescheduled|moved|ndryshuar|zhvendosur)", re.I),
        re.compile(r"(?:ich\w*\s+habe|we've|i've)\s+[^.]{0,50}"
                   r"(?:verschoben|umgebucht|rescheduled|moved|zhvendosur)", re.I),
    ],
}

# A negated claim ("I have NOT booked…", "kein Termin gebucht") is not a claim.
_NEGATED_CLAIM = re.compile(
    r"(?:nicht|kein|keine|not\s+(?:yet\s+)?|have\s+not|haven't|did\s+not|didn't|"
    r"cannot|can't|could\s+not|nuk|s'\s*harka|pa\s+)"
    r"[^.]{0,40}"
    r"(?:gespeichert|angelegt|notiert|gebucht|reserviert|best[äa]tigt|booked|reserved|"
    r"confirmed|saved|created|ruajtur|regjistruar|u\s+rezervua|vorgemerkt)",
    re.IGNORECASE,
)

_NEUTRAL = {
    "de": "Dazu kann ich Ihnen keine verlässliche Auskunft geben.",
    "en": "I can't give you reliable information about that.",
    "sq": "Nuk mund t'ju jap informacion të sigurt për këtë.",
}


def _lang_of(language: str | None) -> str:
    lang = (language or "de").strip().lower().split("-")[0].split("_")[0]
    # Gheg/Tosk are Albanian variants. Renderers only exist for sq — without
    # this mapping a gheg session fell through every ``.get(lang, "de")`` branch
    # and answered in GERMAN (Round-3 O4: gheg reply spoken in German).
    return "sq" if lang in {"gheg", "tosk"} else lang


#: Raw ISO-8601 instants must never reach the caller (Round-3 O3: a booked
#: confirmation echoed ``2026-12-29T10:00:00+00:00`` — UTC storage leaked into
#: speech). Re-rendered here in the business timezone; stored values are untouched.
_ISO_INSTANT = re.compile(
    r"\b\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2})?(?:Z|[+-]\d{2}:?\d{2})?\b"
)


def _scrub_iso_datetimes(text: str, zone: ZoneInfo) -> str:
    if "T" not in text:
        return text

    def _repl(match: re.Match[str]) -> str:
        raw = match.group(0)
        try:
            parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                # No offset: already a wall-clock reading — only de-ISO the shape.
                return raw.replace("T", " ")
            return parsed.astimezone(zone).strftime("%Y-%m-%d %H:%M")
        except ValueError:
            return raw.replace("T", " ")

    return _ISO_INSTANT.sub(_repl, text)


#: High-precision cue sets for the reply-wide single-language rule (O4).
#: Deliberately conservative: only a clear dominance fires, so short or
#: ambiguous sentences are never touched.
_LANG_CUES: dict[str, frozenset[str]] = {
    "de": frozenset(
        ["der", "die", "das", "und", "ich", "nicht", "bitte", "haben", "sind", "wird", "wird", "kostet", "gebucht", "für", "mit", "auch", "noch", "schon", "kann", "keine", "keinen", "unseren", "ihre", "ihre", "mir", "zum", "zur", "den", "dem"]
    ),
    "en": frozenset(
        ["the", "and", "you", "your", "please", "have", "what", "when", "where", "which", "there", "their", "would", "could", "about", "discount", "appointment", "booked", "costs", "sorry", "hello", "thanks"]
    ),
    "sq": frozenset(
        ["dhe", "është", "eshte", "lutem", "të", "që", "nuk", "për", "këtu", "ketu", "keni", "mund", "kjo", "këtë", "kete", "rezervuar", "termini", "juaj", "zbritje", "shërbim", "studentët", "studentet", "orare", "faleminderit", "mirëdita", "miredita"]
    ),
}


def _sentence_language(text: str) -> str | None:
    """Language of ``text`` when one cue set clearly dominates; else None."""
    tokens = set(re.findall(r"[\w']+", (text or "").lower()))
    if len(tokens) < 3:
        return None
    scores = {
        lang: sum(1 for cue in cues if cue in tokens)
        for lang, cues in _LANG_CUES.items()
    }
    best = max(scores, key=scores.get)  # type: ignore[arg-type]
    if scores[best] < 2:
        return None
    runner = max(v for k, v in scores.items() if k != best)
    if scores[best] <= runner:
        return None
    return best


def _parse_amount(text: str) -> Decimal | None:
    text = text.replace(" ", "")
    if "," in text and "." in text:
        # last separator is the decimal mark
        if text.rfind(",") > text.rfind("."):
            text = text.replace(".", "").replace(",", ".")
        else:
            text = text.replace(",", "")
    elif "," in text:
        text = text.replace(",", ".")
    try:
        return Decimal(text)
    except (InvalidOperation, ValueError):
        return None


def _canonical_price_match(claim: str, canonical: str | None) -> bool:
    if not canonical:
        return False
    a, b = _parse_amount(claim), _parse_amount(canonical)
    if a is not None and b is not None:
        return a == b
    return claim.strip().replace(",", ".") == (canonical or "").strip().replace(",", ".")


def _sentence_days(sentence: str, today: datetime) -> list[str]:
    """Weekday keys the sentence binds to (empty = no day binding found)."""
    weekend = _WEEKEND.search(sentence)
    days: list[str] = []
    for pattern, offset in _RELATIVE_DAY:
        if pattern.search(sentence):
            d = (today + timedelta(days=offset)).weekday()
            return [["mon", "tue", "wed", "thu", "fri", "sat", "sun"][d]]
    if weekend:
        return ["sat", "sun"]
    # Index keys are _norm-folded (diacritic-free), so search the folded
    # sentence — otherwise "e hënë"/"të martën" never match "e hene"/
    # "te marten" (audit D-VAL-1). EN/DE keys are plain lowercase and
    # unaffected by folding.
    match = _WEEKDAY_WORD.search(_norm(sentence))
    if match:
        key = _WEEKDAY_INDEX.get(_norm(match.group(1)))
        if key:
            days.append(key)
    return days


def _sentence_date(sentence: str) -> tuple[int, int, int | None] | None:
    """Extract (day, month, year|None) from an absolute date in the sentence."""
    m = _ABS_DATE.search(sentence)
    if m:
        day, month, year = int(m.group(1)), int(m.group(2)), m.group(3)
        if not (1 <= day <= 31 and 1 <= month <= 12):
            return None
        return day, month, int(year) if year else None
    m = _MONTH_NAME.search(sentence)
    if m:
        day = int(m.group(1))
        month_no = _MONTHS.get(m.group(2).lower())
        if month_no and 1 <= day <= 31:
            return day, month_no, None
    m = _MONTH_FIRST.search(sentence)
    if m:
        month_no = _MONTHS.get(m.group(1).lower())
        day = int(m.group(2))
        if month_no and 1 <= day <= 31:
            return day, month_no, None
    return None


def _exception_matches_date(exc: ExceptionFact, date: tuple[int, int, int | None]) -> bool:
    """Owner exception dates look like "2026-12-24", "24.12.2026" or "24.12."."""
    match = re.match(r"^\s*(\d{1,4})[-./](\d{1,2})(?:[-./](\d{1,4}))?\s*$", exc.date or "")
    if not match:
        return False  # label-style dates bind via _exception_matches_label instead
    a, b, c = int(match.group(1)), int(match.group(2)), match.group(3)
    exc_year: int | None
    if len(match.group(1)) == 4:  # ISO y-m-d
        exc_year, exc_month, exc_day = a, b, (int(c) if c else None)
    else:  # d.m[.y]
        exc_day, exc_month = a, b
        exc_year = int(c) if (c and int(c) > 31) else None
    day, month, year = date
    if (exc_day, exc_month) != (day, month):
        return False
    return not (exc_year is not None and year is not None and exc_year != year)


def _exception_matches_label(exc: ExceptionFact, sentence: str) -> bool:
    if not exc.label:
        return False
    needle = _norm(exc.label)
    return bool(needle) and needle in _norm(sentence)


# --------------------------------------------------------------------------------------
# canonical localized renderings (natural sentences — never JSON)
# --------------------------------------------------------------------------------------

_DAY_NAMES = {
    "mon": {"de": "Montag", "en": "Monday", "sq": "e hënë"},
    "tue": {"de": "Dienstag", "en": "Tuesday", "sq": "e martë"},
    "wed": {"de": "Mittwoch", "en": "Wednesday", "sq": "e mërkurë"},
    "thu": {"de": "Donnerstag", "en": "Thursday", "sq": "e enjte"},
    "fri": {"de": "Freitag", "en": "Friday", "sq": "e premte"},
    "sat": {"de": "Samstag", "en": "Saturday", "sq": "e shtunë"},
    "sun": {"de": "Sonntag", "en": "Sunday", "sq": "e diel"},
}


def _price_prefix(qualifier: str, lang: str) -> str:
    """Starting-from and estimate prices are never rendered as exact ones."""
    if qualifier == "from":
        return {"en": "from ", "sq": "nga "}.get(lang, "ab ")
    if qualifier == "estimate":
        return {"en": "approx. ", "sq": "rreth "}.get(lang, "ca. ")
    return ""


def render_price(service: ServiceFact, language: str) -> str:
    lang = _lang_of(language)
    price = service.price or ""
    currency = service.currency
    unit = f" {service.unit.rstrip(' .')}" if service.unit else ""
    prefix = _price_prefix(service.qualifier, lang)
    if lang == "en":
        return f"{service.name} costs {prefix}{price} {currency}{unit}.".replace("  ", " ")
    if lang == "sq":
        return f"{service.name} kushton {prefix}{price} {currency}{unit}."
    return f"{service.name} kostet {prefix}{price} {currency}{unit}."


def render_discontinued(service: ServiceFact, language: str) -> str:
    """Canonical sentence for an inactive service — honest, never a price."""
    lang = _lang_of(language)
    if lang == "en":
        return f"{service.name} is currently not offered."
    if lang == "sq":
        return f"{service.name} nuk ofrohet aktualisht."
    return f"{service.name} wird aktuell nicht angeboten."


def render_hours(day_key: str, raw: str, language: str) -> str:
    lang = _lang_of(language)
    day = _DAY_NAMES.get(day_key, {"de": day_key, "en": day_key, "sq": day_key})[lang if lang in ("de", "en", "sq") else "de"]
    value = (raw or "").strip()
    closed = _norm(value) in {"closed", "geschlossen", "mbyllur", "zu"}
    if lang == "en":
        if closed:
            return f"We're closed on {day}."
        return f"On {day} we're open {value}."
    if lang == "sq":
        if closed:
            return f"Jemi mbyllur {day}."
        return f"{day} jemi hapur {value}."
    if closed:
        return f"Am {day} sind wir geschlossen."
    return f"Am {day} sind wir von {value} geöffnet."


def _pretty_date(raw: str) -> str:
    """Render ISO "2026-12-24" as "24.12.2026"; pass anything else through."""
    m = re.match(r"^(\d{4})-(\d{1,2})-(\d{1,2})$", (raw or "").strip())
    if m:
        return f"{int(m.group(3)):02d}.{int(m.group(2)):02d}.{m.group(1)}"
    return raw


def render_exception(exc: ExceptionFact, language: str) -> str:
    lang = _lang_of(language)
    when = _pretty_date(exc.date) or exc.label
    if lang == "en":
        if exc.closed:
            return f"We're closed on {when}."
        return f"On {when} we're open {exc.hours or 'special hours'}."
    if lang == "sq":
        if exc.closed:
            return f"Jemi mbyllur më {when}."
        return f"Më {when} jemi hapur {exc.hours or 'orare të veçanta'}."
    if exc.closed:
        return f"Am {when} sind wir geschlossen."
    return f"Am {when} sind wir von {exc.hours or 'besonderen Öffnungszeiten'} geöffnet."


def neutral(language: str) -> str:
    return _NEUTRAL.get(_lang_of(language), _NEUTRAL["de"])


def render_price_join(services: list[ServiceFact], language: str) -> str:
    """Canonical sentence per priced service — the multi-service answer."""
    parts = [render_price(s, language) for s in services if s.price]
    return " ".join(parts)


def render_discount_join(discounts: list[DiscountFact], language: str) -> str:
    """Canonical rendering of every owner-approved discount rule."""
    lang = _lang_of(language)
    prefix = {"de": "Unsere Rabatte:", "en": "Our discounts:", "sq": "Zbritjet tona:"}.get(
        lang, "Unsere Rabatte:"
    )
    parts: list[str] = []
    for d in discounts:
        text, conditions = d.i18n.get(lang, (d.text, d.conditions))
        entry = text if not conditions else f"{text} ({conditions})"
        parts.append(entry)
    return f"{prefix} " + "; ".join(parts) + "."


_NO_DISCOUNT_PROMISE = {
    "de": "Zu Rabatten kann ich hier keine verlässliche Auskunft geben — ich darf nichts zusagen, was nicht hinterlegt ist.",
    "en": "I can't give reliable information about discounts — I must not promise anything that isn't on record.",
    "sq": "Nuk mund t'ju jap informacion të sigurt për zbritjet — nuk mund të premtoj asgjë që nuk është e regjistruar.",
}

_NO_PROMISE = {
    "de": "Für ein solches Versprechen oder eine solche Frist gibt es hier keine Grundlage — ich darf nichts garantieren.",
    "en": "There's no basis here for that promise or deadline — I can't guarantee it.",
    "sq": "Nuk ka bazë këtu për këtë premtim ose afat — unë nuk mund ta garantoj.",
}


def no_promise_reply(language: str) -> str:
    return _NO_PROMISE.get(_lang_of(language), _NO_PROMISE["de"])


def no_discount_reply(language: str) -> str:
    return _NO_DISCOUNT_PROMISE.get(_lang_of(language), _NO_DISCOUNT_PROMISE["de"])


# Discount claims (detection only — binding to DiscountFact decides).
_DISCOUNT_WORD = re.compile(
    r"\b(?:rabatt\w*|discount\w*|preisnachlass|erm[äa]ßig\w*|reduced\s+price|"
    r"percent\s+off|zdritje|ulje\s+cmimi)\b|\d+\s*%",
    re.IGNORECASE,
)
_DISCOUNT_NEGATION = re.compile(
    r"\b(?:keine[rn]?|kein|nicht|nichts|ohne|no|never|don'?t|does'?n't|nuk|pa|s'ka)\b"
    r"[^.]{0,40}(?:rabatt\w*|discount\w*|erm[äa]ßig\w*|zdritje|ulje)",
    re.IGNORECASE,
)
# Unsupported promise: a guarantee of outcome/deadline without any record.
_PROMISE_GUARANTEE = re.compile(
    r"\b(?:garantiert\w*|garantie|guarantee(?:d)?|promise|promised|verspreche\w*|"
    r"premtoj|100\s*%|auf jeden fall|definitely)\b",
    re.IGNORECASE,
)
_PROMISE_OUTCOME = re.compile(
    r"\b(?:fertig|repariert|erledigt|gemacht|fixed|repaired|resolved|ready|done|"
    r"resolved\s+by|erledigt\s+bis|bis\s+(?:morgen|montag|dienstag|mittwoch|donnerstag|"
    r"freitag|heute|n[aä]chste)|by\s+(?:tomorrow|monday|tuesday|wednesday|thursday|"
    r"friday|today|next\s+week)|sot|nes[eë]r|deri\s+nes[eë]r)\b",
    re.IGNORECASE,
)


# --------------------------------------------------------------------------------------
# evidence binding
# --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Evidence:
    action: str
    record_id: str
    reference: str | None
    status: str | None = None


def evidence_from_executions(executions: list[Any]) -> list[Evidence]:
    out: list[Evidence] = []
    for ex in executions:
        if not getattr(ex, "ok", False) or getattr(ex, "simulated", False):
            continue
        data = getattr(ex, "result", None) or {}
        if not isinstance(data, dict):
            continue
        action = data.get("action")
        record_id = str(data.get("record_id") or "")
        if not action or not record_id:
            # name-based evidence for call-control tools (e.g. transfer_call)
            if getattr(ex, "name", "") == "transfer_call":
                out.append(Evidence("transfer", record_id or "call", None))
            continue
        out.append(Evidence(str(action), record_id, data.get("reference"), data.get("status")))
    return out


_REFERENCE = re.compile(r"\b([TR]-[0-9A-Z]{6,})\b", re.IGNORECASE)
_RAW_UUID = re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.IGNORECASE)

# Domain words decide WHICH action a sentence claims (a callback request that was
# saved is not a ticket claim, even though it contains "request ... saved").
_CALLBACK_DOMAIN = re.compile(
    r"\b(?:r[üu]ckruf\w*|ruckruf\w*|callback\w*|thirrje\w*|call\s+back|call\s+you|"
    r"ring\s+you|zur[üu]ckruf\w*|telefonisch\w*)\b",
    re.IGNORECASE,
)
_TICKET_DOMAIN = re.compile(
    r"\b(?:ticket\w*|anliegen|vorgang\w*|vorgangsnummer|fallnummer|tiketa|referenca)\b",
    re.IGNORECASE,
)
# "Status: offen" / "status: open" / "statusi: hapur" is an action status value,
# never an opening-hours statement.
_STATUS_PHRASE = re.compile(r"\b(?:status|statusi)\s*[:：\-]?\s*[A-Za-zÀ-ÿ_]+", re.IGNORECASE)
_ACTION_CONTEXT = re.compile(
    r"\b(?:vorgangsnummer|referenz|reference|referenca|ticket|anliegen|r[üu]ckruf\w*|callback\w*|"
    r"vorgemerkt|pending|gespeichert|saved|statusi?|k[eë]rkesa\w*|thirrje)\b",
    re.IGNORECASE,
)

#: Localized status values shown to the caller — always the STORED status.
_STATUS_LOCALIZED: dict[str, dict[str, str]] = {
    "open": {"de": "offen", "en": "open", "sq": "hapur"},
    "pending": {"de": "vorgemerkt", "en": "pending", "sq": "në pritje"},
    "in_progress": {"de": "in Bearbeitung", "en": "in progress", "sq": "në proces"},
    "waiting_on_customer": {"de": "wartet auf Rückmeldung", "en": "waiting on customer", "sq": "në pritje të klientit"},
    "resolved": {"de": "gelöst", "en": "resolved", "sq": "e zgjidhur"},
    "closed": {"de": "geschlossen", "en": "closed", "sq": "e mbyllur"},
    "scheduled": {"de": "geplant", "en": "scheduled", "sq": "planifikuar"},
    "cancelled": {"de": "abgesagt", "en": "cancelled", "sq": "anuluar"},
    "completed": {"de": "abgeschlossen", "en": "completed", "sq": "përfunduar"},
    "failed": {"de": "fehlgeschlagen", "en": "failed", "sq": "dështuar"},
}


def localized_status(status: str | None, language: str | None) -> str:
    """Localized label for a STORED status value; unknown values are shown verbatim."""
    lang = _lang_of(language)
    raw = (status or "").strip()
    if not raw:
        return ""
    return _STATUS_LOCALIZED.get(raw.lower(), {}).get(lang, raw)


def render_confirmation(
    action: str, reference: str, status: str | None, language: str | None
) -> str:
    """Structured, action-specific confirmation built from the VERIFIED saved result.

    Only the stored reference and stored status are used — never model text, never
    a callback time, never a claim that a call was placed.
    """
    if not action or not reference:
        return ""
    lang = _lang_of(language)
    st = localized_status(status or ("open" if action == "support_ticket_created" else "pending"), lang)
    if action == "support_ticket_created":
        if lang == "en":
            return f"Your request is saved. Reference {reference}, status: {st}."
        if lang == "sq":
            return f"Kërkesa juaj është ruajtur. Referenca {reference}, statusi: {st}."
        return f"Ihr Anliegen ist gespeichert. Vorgangsnummer {reference}, Status: {st}."
    if action == "appointment_booked":
        if lang == "en":
            return f"Your appointment is booked for {reference}."
        if lang == "sq":
            return f"Termini juaj është rezervuar për {reference}."
        return f"Der Termin ist gebucht für {reference}."
    if action == "appointment_cancelled":
        if lang == "en":
            return f"Your appointment on {reference} is cancelled."
        if lang == "sq":
            return f"Termini juaj më {reference} është anuluar."
        return f"Ihr Termin am {reference} ist storniert."
    if action == "appointment_rescheduled":
        if lang == "en":
            return f"Your appointment has been moved to {reference}."
        if lang == "sq":
            return f"Termini juaj është zhvendosur për {reference}."
        return f"Ihr Termin wurde verschoben auf {reference}."
    if action == "callback_requested":
        if lang == "en":
            return (
                f"Your callback request is saved — reference {reference}, status: {st}. "
                "No callback time has been confirmed yet."
            )
        if lang == "sq":
            return (
                f"Kërkesa juaj për thirrje është ruajtur — referenca {reference}, statusi: {st}. "
                "Ende nuk është konfirmuar asnjë orar."
            )
        return (
            f"Ihre Rückrufanfrage ist gespeichert — Referenz {reference}, Status: {st}. "
            "Es ist noch kein Rückrufzeitpunkt bestätigt."
        )
    return ""


def confirmation_from_result(data: dict[str, Any] | None, language: str | None) -> str:
    """Confirmation text from a tool's stored-result dict (action/reference/status)."""
    if not isinstance(data, dict):
        return ""
    return render_confirmation(
        str(data.get("action") or ""), str(data.get("reference") or ""), data.get("status"), language
    )


# --------------------------------------------------------------------------------------
# per-turn guard
# --------------------------------------------------------------------------------------


@dataclass
class GuardEvent:
    category: str
    action: str
    service: str | None
    sentence_sha: str
    length: int


class TurnGuard:
    """Sentence-level approval gate for one assistant turn.

    ``feed`` accepts raw model deltas and returns the pieces safe to emit now;
    ``flush`` resolves held action-claim sentences against this turn's tool
    executions and returns/emits the remainder. Emitted text is the only text
    consumers (transcript, history, TTS) ever see.
    """

    MAX_EVENTS = 20

    def __init__(
        self,
        *,
        index: FactIndex,
        language: str,
        timezone: str = "UTC",
        emit: Callable[[str], None] | None = None,
        hold_all: bool = False,
    ) -> None:
        self.index = index
        self.language = _lang_of(language)
        try:
            self.zone = ZoneInfo(timezone or "UTC")
        except Exception:
            self.zone = ZoneInfo("UTC")
        # Whether the owner's structured services advertise gas work (a real
        # Gasfachbetrieb may discuss it; everyone else gets a hard refusal).
        from app.agent.safety import owner_advertises_gas

        self._owner_allows_gas = owner_advertises_gas(index.services)
        self.on_emit = emit
        self._splitter = SentenceChunker(min_chars=1, max_chars=10_000)
        # V2.3 B1: on a protected business-action turn the session holds
        # EVERY model sentence until the authoritative outcome is known —
        # a success claim the regexes do not recognise must never reach
        # TTS/history before the tool result (or its absence) is known.
        self.hold_all = hold_all
        self._held: list[str] = []
        self._hold = False
        self.emitted: list[str] = []
        self.events: list[GuardEvent] = []
        self._suppressed = 0

    # -- emission -----------------------------------------------------------------------

    def _emit(self, text: str) -> None:
        if not text:
            return
        # Sentences are chunked without their trailing space; keep the spoken/transcript
        # text readable when pieces are concatenated ("…? Bitte …", not "…?Bitte …").
        if (
            self.emitted
            and not self.emitted[-1].endswith((" ", "\n"))
            and text[0] not in " \n.,!?;:"
        ):
            text = " " + text
        self.emitted.append(text)
        if self.on_emit is not None:
            self.on_emit(text)

    def _record(self, category: str, action: str, sentence: str, service: str | None = None) -> None:
        if len(self.events) >= self.MAX_EVENTS:
            self._suppressed += 1
            return
        self.events.append(
            GuardEvent(
                category=category,
                action=action,
                service=service,
                sentence_sha=hashlib.sha256(sentence.encode("utf-8")).hexdigest()[:16],
                length=len(sentence),
            )
        )

    # -- sentence approval ---------------------------------------------------------------

    def approve(self, sentence: str, evidence: list[Evidence]) -> str:
        """Approved form of ``sentence``, plus the reply-wide guarantees.

        Runs after the per-claim checks and adds three cross-cutting rules
        (V2.1 O3/O4):

        * **no raw ISO instants** — any ``2026-12-29T10:00:00+00:00`` is
          re-rendered in the business timezone (stored values stay UTC);
        * **no repeated replacement** — the same canonical/neutral sentence is
          emitted once, not once per blocked sentence (O4 triple-neutral);
        * **one language per reply** — an unchanged sentence detected in a
          foreign language is re-rendered canonically in the active language
          when it carries fact content, otherwise dropped.
        """
        stripped = sentence.strip()
        out = self._approve_core(stripped, evidence)
        if not out:
            return ""
        unchanged = out == stripped
        out = _scrub_iso_datetimes(out, self.zone)
        if unchanged:
            # Original sentence passed the claim checks — still re-render it if
            # it is in a foreign language (meaning kept, language fixed).
            out = self._relanguage(out)
        if not out:
            return ""
        if len(_norm(out)) > 16 and _norm(out) in _norm(" ".join(self.emitted)):
            return ""
        return out

    def _relanguage(self, sentence: str) -> str:
        """Foreign-language sentence → canonical active-language render, else drop.

        Conservative detection: only fires when another language's cue set
        clearly dominates, so ordinary short or ambiguous sentences pass
        through untouched.
        """
        detected = _sentence_language(sentence)
        active = _lang_of(self.language)
        if detected is None or detected == active:
            return sentence
        # Fact content is re-rendered in the ACTIVE language — meaning kept,
        # language fixed (O4: German price sentence inside an English reply).
        if self._price_claims(sentence):
            services = [s for s in self.index.services_mentioned(sentence) if s.price]
            if services:
                return render_price_join(services, self.language)
        if _DISCOUNT_WORD.search(sentence) and self.index.discounts:
            return render_discount_join(self.index.discounts, self.language)
        decision = self._hours_decision(sentence)
        if decision:
            return decision
        # Non-fact foreign sentence: drop it so the reply stays single-language.
        self._record("language_mismatch", "language", sentence)
        return ""

    def _approve_core(self, sentence: str, evidence: list[Evidence]) -> str:
        stripped = sentence.strip()
        if not stripped:
            return ""
        # Internal record ids (raw UUIDs) are never spoken to the caller, even when a
        # tool ran successfully this turn.
        if _RAW_UUID.search(stripped):
            self._record("internal_id_leak", "internal_id", stripped)
            return neutral(self.language)
        # A sentence already present verbatim in the emitted confirmation (e.g. the
        # callback caveat repeated after the canonical text) is not emitted twice.
        if (
            self.emitted
            and len(_norm(stripped)) > 24
            and _norm(stripped) in _norm(" ".join(self.emitted))
        ):
            return ""

        # 0) forbidden gas work: an offer of gas repair is replaced regardless of
        # what the model said — prompt rules are not a safety mechanism.
        from app.agent.safety import gas_offer_reply, offers_gas_work

        if offers_gas_work(stripped, owner_allows_gas=self._owner_allows_gas):
            self._record("forbidden_gas_work", "safety", stripped)
            return gas_offer_reply(self.language)

        # 0b) unsupported promise: a guarantee of outcome/deadline has no record
        # to bind to and is never promised by an assistant.
        if _PROMISE_GUARANTEE.search(stripped) and _PROMISE_OUTCOME.search(stripped):
            self._record("unsupported_promise", "promise", stripped)
            return no_promise_reply(self.language)

        # 1) action-claim evidence binding (same action AND record this turn)
        claim_action = self._claim_action(stripped)
        if claim_action is not None:
            if not self._negated(stripped) and not self._claim_evidence(stripped, claim_action, evidence):
                self._record("action_claim", claim_action, stripped)
                return neutral(self.language)
            # evidence exists — still check an explicitly mentioned reference matches
            mentioned = _REFERENCE.search(stripped)
            if mentioned:
                ref = mentioned.group(1).upper()
                match = next(
                    (e for e in evidence if e.action == claim_action and (e.reference or "").upper() == ref),
                    None,
                )
                if match is None:
                    self._record("action_reference_mismatch", claim_action, stripped)
                    return neutral(self.language)
            if not self._negated(stripped):
                # Structured confirmation from the VERIFIED saved result: guarantees the
                # stored reference and status are spoken, drops invented extras (times,
                # call promises) and never depends on the model copying the reference.
                saved = next(
                    (e for e in evidence if e.action == claim_action and e.reference), None
                )
                if saved is not None and saved.reference:
                    rendered = render_confirmation(
                        claim_action, saved.reference, saved.status, self.language
                    )
                    if rendered:
                        if self.emitted and _norm(rendered) in _norm(" ".join(self.emitted)):
                            return ""
                        return rendered
        else:
            # A reference mentioned outside a claim sentence (e.g. "Reference T-….")
            # must belong to a record saved in this turn; an unrelated reference is
            # never allowed to sound like a confirmation.
            mentioned = _REFERENCE.search(stripped)
            if mentioned:
                ref = mentioned.group(1).upper()
                if not any((e.reference or "").upper() == ref for e in evidence):
                    self._record("action_reference_mismatch", "reference", stripped)
                    return neutral(self.language)

        # 2) price claims — bind each amount to a DISTINCT mentioned service.
        # A multi-service question ("Was kosten X und Y?") is answered with the
        # canonical rendering of the mentioned services, never "neutral".
        price_claims = self._price_claims(stripped)
        if price_claims:
            services = self.index.services_mentioned(stripped)
            if not services:
                self._record("price_unbound", "price", stripped, service=None)
                return neutral(self.language)
            inactive = [svc for svc in services if not svc.active]
            if inactive:
                # An inactive service is never quoted. Mixed mentions get the
                # honest combination: canonical prices for the active ones plus
                # the discontinuation sentence for the rest.
                active = [svc for svc in services if svc.active]
                self._record(
                    "service_inactive",
                    "price",
                    stripped,
                    service=inactive[0].key,
                )
                parts: list[str] = []
                if active:
                    parts.append(render_price_join(active, self.language))
                parts.extend(
                    render_discontinued(svc, self.language) for svc in inactive
                )
                return " ".join(parts).strip()
            if len(services) == 1:
                service = services[0]
                if service.price is None:
                    self._record("price_missing_record", "price", stripped, service.key)
                    return neutral(self.language)
                for amount, has_currency in price_claims:
                    if not has_currency and not re.search(
                        _PRICE_CONTEXT, stripped, re.IGNORECASE
                    ):
                        continue  # bare number without price context — not a critical claim
                    if not _canonical_price_match(amount, service.price):
                        self._record("price_mismatch", "price", stripped, service.key)
                        return render_price(service, self.language)
                claim_qual = "from" if _FROM_QUALIFIER.search(stripped) else "exact"
                if claim_qual != service.qualifier:
                    self._record("price_qualifier", "price", stripped, service.key)
                    return render_price(service, self.language)
                if has_currency and service.currency:
                    currency_words = re.findall(_CURRENCY, stripped, re.IGNORECASE)
                    wanted = _norm(service.currency)
                    euro = {"€", "eur", "euro"}
                    if currency_words and not any(
                        _norm(w) == wanted
                        or (wanted in euro and _norm(w) in euro)
                        or wanted in _norm(w)
                        for w in currency_words
                    ):
                        self._record("price_currency", "price", stripped, service.key)
                        return render_price(service, self.language)
            else:
                # Per-claim qualifier: one sentence can mix an exact and a
                # "from" price ("X kostet 79 EUR und Y kostet ab 35 EUR").
                used: set[str] = set()
                bound_ok = True
                for amount, has_currency in price_claims:
                    if not has_currency and not re.search(
                        _PRICE_CONTEXT, stripped, re.IGNORECASE
                    ):
                        continue
                    pos = stripped.find(amount)
                    window = stripped[max(0, pos - 24) : pos] if pos >= 0 else stripped
                    claim_qual = "from" if _FROM_QUALIFIER.search(window) else "exact"
                    candidates = [
                        svc
                        for svc in services
                        if svc.price
                        and svc.key not in used
                        and svc.qualifier == claim_qual
                        and _canonical_price_match(amount, svc.price)
                    ]
                    if has_currency and candidates:
                        currency_words = re.findall(_CURRENCY, stripped, re.IGNORECASE)
                        euro = {"€", "eur", "euro"}
                        if currency_words:
                            candidates = [
                                svc
                                for svc in candidates
                                if svc.currency
                                and any(
                                    _norm(w) == _norm(svc.currency)
                                    or (_norm(svc.currency) in euro and _norm(w) in euro)
                                    or _norm(svc.currency) in _norm(w)
                                    for w in currency_words
                                )
                            ]
                    if len(candidates) != 1:
                        bound_ok = False
                        break
                    used.add(candidates[0].key)
                if bound_ok and used:
                    self._record(
                        "price_multi_bound", "price", stripped, service=",".join(sorted(used))
                    )
                    return stripped
                self._record(
                    "price_multi_unbound",
                    "price",
                    stripped,
                    service=",".join(svc.key for svc in services),
                )
                return render_price_join(services, self.language)

        # 2b) discount claims — must bind to an owner-approved discount record.
        # Invented discounts are replaced; a false "we have no discounts" denial
        # while records exist is replaced with the canonical list; with no
        # records at all the honest answer is "no reliable information".
        if _DISCOUNT_WORD.search(stripped):
            if not self.index.discounts:
                self._record("discount_unbound", "discount", stripped)
                return no_discount_reply(self.language)
            if _DISCOUNT_NEGATION.search(stripped):
                self._record("discount_denied", "discount", stripped)
                return render_discount_join(self.index.discounts, self.language)
            matched = [
                d
                for d in self.index.discounts
                if self._discount_matches(stripped, d)
            ]
            if not matched:
                self._record("discount_invented", "discount", stripped)
                return render_discount_join(self.index.discounts, self.language)
            return render_discount_join(matched, self.language)

        # 3) hours / open-closed claims — must bind to hours, an exception, or be dropped
        hours_decision = self._hours_decision(stripped)
        if hours_decision is not None:
            return hours_decision

        return stripped

    @staticmethod
    def _discount_matches(sentence: str, discount: DiscountFact) -> bool:
        """A discount claim binds to a record when their wording overlaps."""
        claim = _norm(sentence)
        record = _norm(f"{discount.text} {discount.conditions}")
        if not record:
            return False
        if record in claim:
            return True
        tokens = [t for t in record.split() if len(t) >= 4]
        return any(re.search(rf"\b{re.escape(t)}", claim) for t in tokens)

    # -- detectors -----------------------------------------------------------------------

    def _claim_action(self, sentence: str) -> str | None:
        # Domain words win over generic "request ... saved" patterns: a saved
        # callback request is a callback, never a support ticket.
        if _CALLBACK_DOMAIN.search(sentence) and any(
            p.search(sentence) for p in _CLAIM_PATTERNS["callback_requested"]
        ):
            return "callback_requested"
        for action in (
            "support_ticket_created",
            "appointment_booked",
            "appointment_cancelled",
            "appointment_rescheduled",
            "transfer",
        ):
            for pattern in _CLAIM_PATTERNS[action]:
                if pattern.search(sentence):
                    if (
                        action == "support_ticket_created"
                        and _CALLBACK_DOMAIN.search(sentence)
                        and not _TICKET_DOMAIN.search(sentence)
                    ):
                        continue
                    return action
        if any(p.search(sentence) for p in _CLAIM_PATTERNS["callback_requested"]):
            return "callback_requested"
        return None

    @staticmethod
    def _negated(sentence: str) -> bool:
        return bool(_NEGATED_CLAIM.search(sentence))

    @staticmethod
    def _claim_evidence(sentence: str, action: str, evidence: list[Evidence]) -> bool:
        if action == "transfer":
            return any(e.action == "transfer" for e in evidence)
        wanted = {
            "support_ticket_created": "support_ticket_created",
            "callback_requested": "callback_requested",
            "appointment_booked": "appointment_booked",
            "appointment_cancelled": "appointment_cancelled",
            "appointment_rescheduled": "appointment_rescheduled",
        }[action]
        return any(e.action == wanted for e in evidence)

    def _price_claims(self, sentence: str) -> list[tuple[str, bool]]:
        found: list[tuple[str, bool]] = []
        for pattern in _PRICE_RES:
            for m in pattern.finditer(sentence):
                # group(1) is the amount in all three patterns
                amount = m.group(1)
                has_currency = bool(re.search(_CURRENCY, m.group(0), re.IGNORECASE))
                found.append((amount, has_currency))
        # de-duplicate
        seen: set[str] = set()
        out: list[tuple[str, bool]] = []
        for amount, has_currency in found:
            if amount in seen:
                continue
            seen.add(amount)
            out.append((amount, has_currency))
        return out

    def _hours_decision(self, sentence: str) -> str | None:
        """Validate time-range / open-closed statements; None = not a critical hours claim."""
        now = datetime.now(self.zone)
        today_key = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"][now.weekday()]
        # Action statuses ("Status: offen/open/hapur") and reference sentences are
        # not business-hours statements.
        if _REFERENCE.search(sentence) and _ACTION_CONTEXT.search(sentence):
            return None
        scrub = _STATUS_PHRASE.sub(" ", sentence)
        time_match = _TIME_RANGE.search(scrub)
        open_claim = bool(_OPEN_WORDS.search(scrub))
        closed_claim = bool(_CLOSED_WORDS.search(scrub))
        if not time_match and not open_claim and not closed_claim:
            return None

        # (a) absolute date → exception first, then weekly hours for that weekday
        date = _sentence_date(sentence)
        if date is not None:
            for exc in self.index.exceptions:
                if _exception_matches_date(exc, date):
                    if (open_claim and exc.closed) or (closed_claim and not exc.closed):
                        self._record("hours_exception_mismatch", "hours", sentence, exc.date)
                        return render_exception(exc, self.language)
                    if time_match and exc.hours and not self._times_match(sentence, exc.hours):
                        self._record("hours_exception_mismatch", "hours", sentence, exc.date)
                        return render_exception(exc, self.language)
                    return sentence  # bound and consistent
            # no exception for that date: weekly hours of that weekday
            if time_match and date[2] is None:
                pass  # yearless date still binds a weekday below
            weekday = _weekday_of(date, now)
            if weekday is None or weekday not in self.index.hours:
                self._record("hours_unknown_date", "hours", sentence, None)
                return neutral(self.language)
            weekly = self.index.hours[weekday]
            if closed_claim and _norm(weekly) in {"closed", "geschlossen", "mbyllur", "zu"}:
                return sentence
            if open_claim and _norm(weekly) not in {"closed", "geschlossen", "mbyllur", "zu"}:
                if time_match and not self._times_match(sentence, weekly):
                    self._record("hours_mismatch", "hours", sentence, weekday)
                    return render_hours(weekday, weekly, self.language)
                return sentence
            if time_match and not self._times_match(sentence, weekly):
                self._record("hours_mismatch", "hours", sentence, weekday)
                return render_hours(weekday, weekly, self.language)
            if closed_claim or open_claim:
                # claim direction contradicts the weekly record → render the record
                self._record("hours_mismatch", "hours", sentence, weekday)
                return render_hours(weekday, weekly, self.language)
            return sentence

        # (b) holiday/exception label without a date ("an Weihnachten")
        for exc in self.index.exceptions:
            if _exception_matches_label(exc, sentence) and (open_claim or closed_claim):
                if (open_claim and exc.closed) or (closed_claim and not exc.closed):
                    self._record("hours_exception_mismatch", "hours", sentence, exc.label)
                    return render_exception(exc, self.language)
                return sentence

        # (c) named weekday(s)
        days = _sentence_days(sentence, now)
        if days:
            for day in days:
                expected = self.index.hours.get(day)
                if expected is None:
                    continue
                if time_match and not self._times_match(sentence, expected):
                    self._record("hours_mismatch", "hours", sentence, day)
                    return render_hours(day, expected, self.language)
                if closed_claim and _norm(expected) in {"closed", "geschlossen", "mbyllur", "zu"}:
                    return sentence
                if open_claim and _norm(expected) not in {"closed", "geschlossen", "mbyllur", "zu"}:
                    return sentence
                if closed_claim or open_claim:
                    self._record("hours_mismatch", "hours", sentence, day)
                    return render_hours(day, expected, self.language)
            # day mentioned but no weekly record for it
            if any(d not in self.index.hours for d in days) and (open_claim or closed_claim or time_match):
                self._record("hours_unknown_day", "hours", sentence, None)
                return neutral(self.language)

        # (d) time range without any temporal anchor → bind to today's record
        if time_match:
            today_hours = self.index.hours.get(today_key)
            if today_hours is None or _norm(today_hours) in {"closed", "geschlossen", "mbyllur", "zu"}:
                self._record("hours_unbound", "hours", sentence, today_key)
                return neutral(self.language)
            if not self._times_match(sentence, today_hours):
                self._record("hours_mismatch", "hours", sentence, today_key)
                return render_hours(today_key, today_hours, self.language)
            return sentence

        # open/closed claim with NO binding (no date, no label, no weekday) — an
        # unanchored holiday claim ("an Ostern geschlossen") must not pass just
        # because today's record exists. Unknown stays unknown.
        if open_claim or closed_claim:
            self._record("hours_unbound", "hours", sentence, None)
            return neutral(self.language)
        return None

    @staticmethod
    def _times_match(sentence: str, canonical: str) -> bool:
        m = _TIME_RANGE.search(sentence)
        if not m:
            return False
        c = _TIME_RANGE.search(canonical)
        if not c:
            # free-text canonical: require the canonical text to appear
            return _norm(canonical) in _norm(sentence)
        claim = (int(m.group(1)) * 60 + int(m.group(2)), int(m.group(3)) * 60 + int(m.group(4)))
        expect = (int(c.group(1)) * 60 + int(c.group(2)), int(c.group(3)) * 60 + int(c.group(4)))
        return claim == expect

    # -- streaming API --------------------------------------------------------------------

    def feed(self, delta: str) -> list[str]:
        """Consume raw deltas; return pieces safe to emit immediately."""
        if not delta:
            return []
        ready = self._splitter.feed(delta)
        out: list[str] = []
        for sentence in ready:
            piece = self._process(sentence, evidence=None)
            if piece:
                out.append(piece)
                self._emit(piece)
        return out

    def discard_held(self) -> None:
        """Drop held sentences without emitting them (session-controlled reply follows)."""
        self._held = []
        self._hold = False

    def _process(self, sentence: str, evidence: list[Evidence] | None) -> str:
        # Action claims cannot be validated mid-stream (the tool may not have run
        # yet) — hold them, and hold everything after them to preserve order.
        if evidence is None and (
            self.hold_all
            or (self._claim_action(sentence) and not self._negated(sentence))
        ):
            self._hold = True
        if self._hold:
            self._held.append(sentence)
            return ""
        if evidence is None:
            # price/hours can be validated now (structured facts are known upfront)
            approved = self.approve(sentence, evidence=[])
        else:
            approved = self.approve(sentence, evidence=evidence)
        return approved

    def flush(self, evidence: list[Evidence]) -> str:
        """End of turn: resolve held sentences + splitter remainder; emit; return full text."""
        remainder = self._splitter.flush() or ""
        pieces: list[str] = []
        if self._hold:
            if remainder:
                self._held.append(remainder)
            for sentence in self._held:
                approved = self.approve(sentence, evidence=evidence)
                if approved:
                    pieces.append(approved)
                    self._emit(approved)
            self._held = []
            self._hold = False
        elif remainder:
            approved = self.approve(remainder, evidence=evidence)
            if approved:
                pieces.append(approved)
                self._emit(approved)
        return "".join(self.emitted)

    def emit_fallback(self, text: str, evidence: list[Evidence]) -> str:
        """Approve + emit a tool-provided spoken reply (no model text this turn)."""
        if not text:
            return ""
        ready = [*self._splitter.feed(text), self._splitter.flush() or ""]
        for sentence in ready:
            approved = self.approve(sentence, evidence=evidence)
            if approved:
                self._emit(approved)
        return "".join(self.emitted)

    def event_payloads(self) -> list[dict[str, Any]]:
        """Redacted, bounded diagnostics — no customer text, no secrets."""
        payloads = [
            {
                "action": "fact_guard_blocked",
                "category": e.category,
                "guard_action": e.action,
                "service": e.service,
                "sentence_sha": e.sentence_sha,
                "length": e.length,
            }
            for e in self.events
        ]
        if self._suppressed:
            payloads.append(
                {
                    "action": "fact_guard_blocked",
                    "category": "suppressed",
                    "count": self._suppressed,
                }
            )
        return payloads


def _weekday_of(date: tuple[int, int, int | None], now: datetime) -> str | None:
    day, month, year = date
    try:
        resolved = datetime(year or now.year, month, day)
    except ValueError:
        return None
    keys = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
    return keys[resolved.weekday()]
