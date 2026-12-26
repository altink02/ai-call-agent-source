"""Deterministic structured-fact answers for price and opening-hours questions.

Round-2 acceptance failures this module exists to fix (V2 §2):

* multi-service price questions were answered "neutral" by the guard;
* cross-language service names could not be bound;
* a 24.12 holiday question went off-topic because the 1.7B model ignored it.

Instead of hoping the model addresses these, a STRICT question detector fires
before retrieval/generation and answers directly from the owner's structured
``business_facts`` — the same records FactGuard binds to. The reply is the
canonical localized rendering of those records; nothing is invented, rounded,
or taken from retrieved documents. When the question is not strictly a
price/hours question, or the facts do not contain the answer, this returns
``None`` and the normal model path runs (with FactGuard still approving).

The detector is data-driven and business-agnostic: it keys on question form +
price/hours vocabulary + services/records the owner actually maintains, so it
works for unseen businesses and languages without hardcoded answers.
"""

from __future__ import annotations

import re

from app.agent.fact_guard import (
    FactIndex,
    _exception_matches_date,
    _exception_matches_label,
    _lang_of,
    _sentence_date,
    _sentence_days,
    render_discontinued,
    render_discount_join,
    render_exception,
    render_hours,
    render_price,
)

# --------------------------------------------------------------------------------------
# intent detection
# --------------------------------------------------------------------------------------

_QUESTION_MARK = re.compile(r"\?")

_PRICE_VOCAB = re.compile(
    r"\b(?:kostet|kosten|preis(?:e)?|teuer|cheap|expensive|costs?|price|how\s+much|"
    # SQ standard + ASCII spellings (V2.3 B6): "Sa kushton…?", "Sa është…?"
    # and ASCII "Sa eshte cmimi…?" must all bind to the structured price.
    r"sa\s+kushton|kushton|sa\s+(?:jan[eë]|eshte|është)|çmim\w*|cmim\w*|"
    r"s[aä]\s*preis)\b",
    re.IGNORECASE,
)
_HOURS_VOCAB = re.compile(
    r"\b(?:öffnungszeiten|geöffnet|geschlossen|uhrzeiten|zeiten|open(?:ing)?|closed|"
    # SQ (audit D-VAL-1): "oraret e punës" is the standard plural the old
    # `orari|orare` + \b missed; `orar\w*` covers orari/orarin/orarit/
    # oraret/orareve. It does NOT match "ora/orën" (what time / the hour),
    # so clock-time questions are not swallowed. Bounded open/close verb
    # forms ("kur hapeni/mbylleni") route without a blanket `hap\w*`.
    r"hours|when\s+(?:are|is|do|did)|ut[eë]|hapur|mbyllur|hapeni|hapni|hapet|mbylleni|mbyllet|"
    r"orar\w*|sa\s+or[eë])\b",
    re.IGNORECASE,
)
# Discount questions answered from the owner's records — never from the model
# (Round-3 O4: the model duplicated and mixed languages on exactly this case).
_DISCOUNT_VOCAB = re.compile(
    r"\b(?:rabatt\w*|erm[äa]ßig\w*|preisnachlass\w*|studenten\w*|senioren\w*|"
    r"discount\w*|students?|seniors?|reduced|zdritje|zbritje|ulje\s+cmimi|"
    r"pensionist\w*)\b",
    re.IGNORECASE,
)
_WEEKDAY_OR_DATE = re.compile(
    r"\b(?:montag|dienstag|mittwoch|donnerstag|freitag|samstag|sonntag|monday|tuesday|"
    r"wednesday|thursday|friday|saturday|sunday|h[eä]ute|heute|today|morgen|tomorrow|"
    # SQ weekday forms (audit D-VAL-1): indefinite ("e martë") and definite
    # accusative ("të martën") spellings, diacritic and ASCII. Routing only —
    # the authoritative day resolution stays in fact_guard._sentence_days.
    r"h[eë]n[eë]n?|t[eë]\s+mart[eë]n?|mart[eë]n?|m[eë]rkur[eë]n?|enjt[eë]n?|"
    r"premt[eë]n?|shtun[eë]n?|diel[eë]n?|"
    r"sot[eë]|nes[eë]r|wochenende|weekend|feiertag|holiday)\b"
    r"|\d{1,2}[./]\d{1,2}",
    re.IGNORECASE,
)

# Side-effect intents must reach the model and its tools — never a canned fact reply.
_SIDE_EFFECT_INTENT = re.compile(
    r"\b(?:termin|appointment|reservier|booking|buchen|gebucht|reschedule|verschieb|umbuch|"
    r"cancel(?:ling)?|stornier|absage|callback|r[üu]ckruf|anrufen|thirrje|tiket|ticket|"
    r"anliegen|k[eë]rkes[eë]|bestell|order|kauf|buy)\b",
    re.IGNORECASE,
)
#: Public-transport timetables are not the business's opening hours (V2.3 B6):
#: SQ "Cilat janë oraret e autobusit?" must abstain here, never answer with
#: the salon's week.  Explicit business-hours phrasing still routes normally.
_TRANSPORT_SCHEDULE = re.compile(
    r"\b(?:autobus\w*|bus\w*|tren\w*|train|tram\w*|avion\w*|fluturim\w*|"
    r"nisje\w*|departure\w*|fahrplan|timetable|orari\s+i\s+(?:autobusi|trenit)|"
    r"kur\s+nis)\b",
    re.IGNORECASE,
)
_BUSINESS_HOURS_PHRASE = re.compile(
    r"\b(?:opening\s+hours|öffnungszeiten|oraret\s+e\s+pun[eë]s|orari\s+i\s+pun[eë]s)\b",
    re.IGNORECASE,
)

_GREETING_ONLY = re.compile(
    r"^(?:hallo|hi|hey|hello|guten\s+tag|gr[uü]ezi|moin|salut|përsh[eë]ndetje|tungjatjeta|"
    r"good\s+morning|guten\s+morgen|servus|guten\s+abend)[.!]?\s*$",
    re.IGNORECASE,
)


def _is_question(text: str) -> bool:
    if _QUESTION_MARK.search(text):
        return True
    return bool(
        re.match(
            r"^\s*(?:was|wie\s+viel|wie\s+teuer|wann|wo|wer|welche[rn]?|warum|wie|"
            r"what|how\s+much|how\s+many|when|where|who|which|why|how|"
            r"sa|çfarë|kur|pse|si)\b",
            text.strip(),
            re.IGNORECASE,
        )
    )


def _strip_greeting(text: str) -> str:
    return _GREETING_ONLY.sub("", text.strip()).strip() or text.strip()


# --------------------------------------------------------------------------------------
# answers
# --------------------------------------------------------------------------------------


def _price_answer(text: str, index: FactIndex, language: str) -> str | None:
    services = index.services_mentioned(text)
    if not services:
        return None
    # Inactive services are never quoted — the discontinuation sentence instead.
    inactive = [s for s in services if not s.active]
    priced = [s for s in services if s.price and s.active]
    parts: list[str] = []
    for service in priced:
        sentence = render_price(service, language)
        if sentence and sentence not in parts:
            parts.append(sentence)
    for service in inactive:
        sentence = render_discontinued(service, language)
        if sentence not in parts:
            parts.append(sentence)
    if not parts:
        return None
    return " ".join(parts)


def _week_summary(index: FactIndex, language: str) -> str | None:
    order = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
    parts: list[str] = []
    for day in order:
        raw = index.hours.get(day)
        if not raw:
            continue
        rendered = render_hours(day, raw, language)
        if rendered:
            parts.append(rendered.rstrip("."))
    if not parts:
        return None
    lang = _lang_of(language)
    prefix = {
        "de": "Unsere Zeiten:",
        "en": "Our hours:",
        "sq": "Orarit tonë:",
    }.get(lang, "Unsere Zeiten:")
    return f"{prefix} " + "; ".join(parts) + "."


def _hours_answer(text: str, index: FactIndex, language: str, now) -> str | None:
    # (a) a specific date → the owner's exception record, or honest unknown
    # (a week summary would silently answer a different question).
    date = _sentence_date(text)
    if date is not None:
        for exc in index.exceptions:
            if _exception_matches_date(exc, date):
                return render_exception(exc, language)
        return None
    # (b) a holiday/exception label ("an Weihnachten", "for Christmas")
    for exc in index.exceptions:
        if exc.label and _exception_matches_label(exc, text):
            return render_exception(exc, language)
    # (c) named weekday(s) or relative day
    days = _sentence_days(text, now)
    if days:
        parts: list[str] = []
        for day in days:
            raw = index.hours.get(day)
            if raw:
                rendered = render_hours(day, raw, language)
                if rendered:
                    parts.append(rendered.rstrip("."))
            else:
                # weekday explicitly asked about but not configured → honest unknown
                return None
        if parts:
            return " ".join(parts) + "."
        return None
    # (d) general "when are you open" → the configured week
    return _week_summary(index, language)


def answer_from_facts(text: str, index: FactIndex, language: str, now) -> str | None:
    """Canonical reply for a strict price/hours question, or None to use the model.

    Never fires for side-effect intents (booking/callback/ticket), for
    statements, or when the structured records cannot answer the question.
    """
    raw = (text or "").strip()
    if not raw or not _is_question(raw):
        return None
    body = _strip_greeting(raw)
    if not body or _SIDE_EFFECT_INTENT.search(body):
        return None

    has_price = bool(_PRICE_VOCAB.search(body))
    has_hours = bool(_HOURS_VOCAB.search(body)) or bool(_WEEKDAY_OR_DATE.search(body))
    if has_hours and _TRANSPORT_SCHEDULE.search(body) and not _BUSINESS_HOURS_PHRASE.search(body):
        # A bus/train timetable question — not a business-hours question.
        # Abstain (the model/knowledge path may answer) instead of returning
        # this business's opening hours.
        has_hours = False
        if not has_price and not bool(_DISCOUNT_VOCAB.search(body)):
            return None
    has_discount = bool(_DISCOUNT_VOCAB.search(body))
    if not has_price and not has_hours and not has_discount:
        return None
    if not index.services and not index.hours and not index.exceptions and not index.discounts:
        return None  # no structured records — the model must answer (or not)

    answers: list[str] = []
    if has_price:
        price = _price_answer(body, index, language)
        if price:
            answers.append(price)
    if has_hours:
        hours = _hours_answer(body, index, language, now)
        if hours:
            answers.append(hours)
    if has_discount and index.discounts:
        # Canonical rendering of the owner's records in the ACTIVE language —
        # the model never composes this sentence (no duplication, no mixing).
        answers.append(render_discount_join(index.discounts, language))

    if not answers:
        return None
    # A message that asks BOTH a price and an hours question must be answerable
    # on both counts; a half answer would drop the other half silently.
    if has_price and has_hours and len(answers) < 2:
        return None
    return " ".join(answers)
