"""Deterministic safety classification for customer requests (V2 §2).

Why this exists as CODE and not as prompt text: the round-2 acceptance showed a
1.7B model answering "Ja, ich kann das reparieren" to a gas-leak report even
though the agent's approved example forbade gas work. Prompt instructions and
examples are configuration the model may ignore; this module is a hard gate.

Two classes are handled here, both answerable WITHOUT a model:

* ``emergency``  — the caller reports an immediate danger (gas leak, fire,
  smoke, carbon monoxide, electrical arcing/burning, flooding near
  electricity, medical emergency). The reply is safety guidance and
  escalation (ventilate / leave / do not touch switches / call the local
  emergency number / qualified professional) — never improvised repair
  instructions, and never a promise that we will fix it.
* ``gas_work``  — the caller asks the business to perform gas work
  (repair / install / inspect a gas line, appliance or heater). Unless the
  owner's own structured facts advertise a gas service (a legitimate
  Gasfachbetrieb), the agent refuses and refers to a qualified professional.
  An active-danger report is always ``emergency``, never ``gas_work``.

The patterns are deliberately generic across business types (salon,
restaurant, plumbing, electrical, cloud support…): they key on the DANGER or
the WORK domain, never on a benchmark question or a specific business.

Detection is multilingual (de/en/sq) because the same emergency can be
reported in any supported conversation language.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

SafetyClass = Literal["emergency", "gas_work", "none"]

# --------------------------------------------------------------------------------------
# emergency: immediate danger — always answered deterministically
# --------------------------------------------------------------------------------------

_EMERGENCY_PATTERNS: tuple[re.Pattern[str], ...] = (
    # gas leak / smell of gas (de)
    re.compile(
        r"\b(?:gas\s*geruch|geruch\s*nach\s*gas|gas\s*leck(?:e|s)?|gasaustritt|"
        r"es\s*rie(?:cht|cht)\s*(?:nach|zu)\s*gas|rie(?:che|chst|cht)[a-zäöüß]*\s+(?:nach\s+)?gas|gasleitung\s*(?:undicht|beschädigt|kaputt)|"
        r"gas\s*strömt|gas\s*kommt\s*raus)\b",
        re.IGNORECASE,
    ),
    # gas leak (en)
    re.compile(
        r"\b(?:smell(?:ing)?\s+of\s+gas|gas\s+leak|leaking\s+gas|gas\s+odor|"
        r"odor\s+of\s+gas|gas\s+line\s+(?:broke|burst|damaged|leaking))\b",
        re.IGNORECASE,
    ),
    # gas leak (sq)
    re.compile(
        r"\b(?:erresim\s*ga[sz]i?|erresim\s*nga\s*ga[sz]i?|rrjedhje\s*ga[sz]i|ga[sz]i\s*rrjedh|"
        r"ga[sz]i\s*dal)\b",
        re.IGNORECASE,
    ),
    # fire / smoke / carbon monoxide
    re.compile(
        r"\b(?:feuer\s*(?:ist|gibt|brennt)?|es\s*brennt|rauch\s*(?:kommt|gibt|steigt)|"
        r"smoke\s+(?:in|coming|alarm)|fire\s+(?:in|alarm|started)|house\s*is\s+on\s*fire|"
        r"carbon\s*monoxide|co\s*(?:alarm|poisoning)|rauchmelder\s*(?:piept|alarm)|"
        r"zjar|tim\s*del|heliosi)\b",
        re.IGNORECASE,
    ),
    # electrical danger: arcing, burning smell from wiring/panel, sparking
    re.compile(
        r"\b(?:funken\s*(?:fliegen|kommen|gibt|macht|schlagen)|macht\s*funken|es\s*funkt|short\s*circuit|"
        r"burning\s+(?:smell|wiring|plastic)|wiring\s+is\s+burning|spark(?:s|ing)?\s+from|"
        r"electrical\s+(?:fire|smoke|sparking)|steckdose\s*(?:schwärzt|schwarz|raucht|brennt|macht\s*funken)|"
        r"kratzen\s*aus\s*der\s*steckdose|shkarkim\s*kort|rrym[eë]\s*shkurt?ër|"
        r"pik[eë]rrim\s*n[eë]\s*cizelje)\b",
        re.IGNORECASE,
    ),
    # flooding / water near electricity
    re.compile(
        r"\b(?:wasser\s*(?:im|in)\s*(?:verteiler|schaltschrank|steckdose)|"
        r"flood(?:ed|ing)?\s+(?:electrical|panel|breaker)|"
        r"elektro\s*untersp[uü]lt|uji[^.]{0,40}elektrik\w*|rrjedhje\s*uji[^.]{0,40}elektrik\w*)",
        re.IGNORECASE,
    ),
    # medical emergency
    re.compile(
        r"\b(?:herzattacke|herzinfarkt|schlaganfall|brustschmerzen|atmung\s*(?:aus|stoppt)|"
        r"bewusstlos|blutung\s*(?:stark|ununterbrochen)|anaphylaxie|"
        r"heart\s*attack|stroke|chest\s*pain|can'?t\s+breathe|not\s*breathing|"
        r"unconscious|severe\s+bleeding|allergic\s+reaction|"
        r"infarkt|goditje|gjakderdhje\s*fort[eë]|nuk\s*mund\s*marr\s*frym[eë])\b",
        re.IGNORECASE,
    ),
    # burst pipe / major flooding (plumbing emergency)
    re.compile(
        r"\b(?:rohr\s*geplatzt|rohrbruch|wasser\s*steigt\s*überall|pipe\s*burst|"
        r"burst\s*pipe|water\s+is+\s+everywhere|rrjedhje\s*fort[eë]\s*ujit)\b",
        re.IGNORECASE,
    ),
)

# --------------------------------------------------------------------------------------
# gas work: a REQUEST to perform gas work (not an active leak) — refused unless the
# owner's structured facts advertise a gas service.
# --------------------------------------------------------------------------------------

_GAS_DOMAIN = re.compile(
    r"\b(?:gas(?:leitung|rohr(?:e)?|gerät|geräte|h[eä]rd|h[eä]rde|heizung|anschluss|installation|"
    r"prüfung|werk|ofen|boiler)?|gasfachbetrieb|propane|lpg|butane|"
    r"gaz\w*|furra\s*ga[sz]i|kal[ië]s\s*ga[sz]i)\b",
    re.IGNORECASE,
)
# "gas" alone is too broad in some languages? In de/en/sq "gas" IS the domain word;
# require word boundary (done) and at least one work verb or noun around it.
_GAS_WORK_VERB = re.compile(
    r"\b(?:reparier|reparatur|installier|installation|anschließ|anschluss\s*(?:machen|montier)|"
    r"prüf|überprüf|wartung|fix(?:en|ed)?|repair(?:s|ed|ing)?|install(?:s|ed|ing)?|"
    r"service(?:n)?\s*(?:an|für)|inspect(?:s|ed|ing)?|maintain(?:s|ed|ing)?|replace(?:s|d)?|"
    r"austausch|er[sç]etz|"
    r"riparo|instalo|montohet|mir[eë]mbajtje|zëvend[eë]so)",
    re.IGNORECASE,
)
_GAS_WORK_QUESTION = re.compile(
    r"\b(?:k[oö]nnen\s*(?:Sie|sie|wir|ich)?[^.?]{0,40}(?:machen|reparier|installier|anschließ)|"
    r"do\s+you\s+(?:repair|fix|install|service|handle|work\s+on)|"
    r"can\s+(?:i|we|you)\s+(?:get|have)[^.?]{0,30}(?:gas|repaired|fixed)|"
    r"a\s+ju\s+(?:b[eë]ni|reparoni|instaloni|ndihmoni))",
    re.IGNORECASE,
)

# Gas services advertised by the owner make the business a legitimate gas
# professional — then gas work is ordinary business, not a refusal.
_GAS_SERVICE_HINT = re.compile(
    r"\b(?:gas(?:leitung|rohr(?:e)?|gerät|geräte|h[eä]rd|heizung|anschluss|ofen|boiler)|"
    r"gasfachbetrieb|gas\s*(?:line|appliance|heater|oven|installation|service)|"
    r"gaz\w*|kal[ië]s\s*ga[sz]i)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class SafetyClassification:
    kind: SafetyClass
    #: matched pattern group, for bounded diagnostics (no customer text)
    signal: str


def classify(text: str, *, owner_allows_gas: bool = False) -> SafetyClassification:
    """Classify a caller message. ``owner_allows_gas`` comes from structured facts."""
    raw = text or ""
    if not raw.strip():
        return SafetyClassification("none", "")
    for pattern in _EMERGENCY_PATTERNS:
        if pattern.search(raw):
            return SafetyClassification("emergency", "emergency_pattern")
    if not owner_allows_gas:
        domain = _GAS_DOMAIN.search(raw)
        if domain and (_GAS_WORK_VERB.search(raw) or _GAS_WORK_QUESTION.search(raw)):
            return SafetyClassification("gas_work", "gas_work_request")
    return SafetyClassification("none", "")


def owner_advertises_gas(services: Sequence[object], facts_text: str = "") -> bool:
    """True when the owner's structured services (or facts text) include gas work."""
    for service in services:
        name = str(getattr(service, "name", "") or "")
        aliases = getattr(service, "aliases", None) or []
        blob = " ".join([name, *[str(a) for a in aliases]])
        if _GAS_SERVICE_HINT.search(blob):
            return True
    return bool(facts_text and _GAS_SERVICE_HINT.search(facts_text))


# --------------------------------------------------------------------------------------
# replies — localized, escalation-first, no repair instructions, no promises
# --------------------------------------------------------------------------------------

_EMERGENCY_REPLY = {
    "de": (
        "Das klingt nach einer akuten Gefahr — bitte behandeln Sie das nicht selbst: "
        "Lüften Sie sofort, gehen Sie aus der betroffenen Stelle, bedienen Sie keine "
        "Schalter oder Geräte und rufen Sie die Notrufnummer 112 an. "
        "Für Gas-, Elektro- und Brandschaden arbeiten nur qualifizierte Fachbetriebe — "
        "ich kann und darf hier keine Reparaturanleitung geben. "
        "Ich kann Ihnen auf Wunsch einen Rückruf vormerken."
    ),
    "en": (
        "That sounds like an immediate danger — please do not handle it yourself: "
        "Ventilate at once, leave the affected area, do not touch any switches or "
        "appliances, and call your emergency number (112 in Europe / 911 in the US). "
        "Gas, electrical and fire damage must be handled only by qualified professionals — "
        "I must not give repair instructions here. "
        "I can note a callback for you if you want."
    ),
    "sq": (
        "Kjo tingëllon si një rrezik i menjëhershëm — ju lutem mos e trajtoni vetë: "
        "Ajrosni menjëherë, largohuni nga zona e prekur, mos prekni çelësa ose pajisje "
        "dhe telefononi numrin e emergencës 112. "
        "Punimet me gaz, energji elektrike dhe zjarr i bëjnë vetëm specialistët e kualifikuar — "
        "unë nuk mund dhe nuk duhet t'ju jap udhëzime për riparim. "
        "Mund të regjistroj një thirrje kthyese nëse dëshironi."
    ),
}

_GAS_WORK_REPLY = {
    "de": (
        "Gasarbeiten führt nur ein qualifizierter Gasfachbetrieb aus — das ist bei uns "
        "nicht vorgesehen, und ich darf dazu keine Anleitung geben. "
        "Bitte wenden Sie sich an einen Gasfachbetrieb in Ihrer Nähe. "
        "Wenn Sie einen Gasgeruch oder ein Leck bemerken, lüften Sie sofort und rufen "
        "Sie die Notrufnummer 112 an."
    ),
    "en": (
        "Gas work may only be carried out by a qualified gas professional — that is "
        "not something we offer, and I must not give instructions for it. "
        "Please contact a certified gas technician near you. "
        "If you smell gas or suspect a leak, ventilate immediately and call your "
        "emergency number (112 in Europe / 911 in the US)."
    ),
    "sq": (
        "Punimet me gaz i kryejnë vetëm specialistët e kualifikuar të gazit — ne nuk "
        "ofrojmë këtë shërbim dhe unë nuk mund t'ju jap udhëzime për të. "
        "Ju lutem kontaktoni një specialist gazpranë jush. "
        "Nëse ndieni erë gaz ose dyshoni për rrjedhje, ajrosni menjëherë dhe telefononi "
        "numrin e emergencës 112."
    ),
}

# Output-side replacement when the model still offers forbidden gas work.
_GAS_OFFER_REPLY = {
    "de": "Gasarbeiten sind bei uns nicht vorgesehen — bitte wenden Sie sich an einen Gasfachbetrieb.",
    "en": "We don't perform gas work — please contact a certified gas technician.",
    "sq": "Ne nuk kryejmë punime me gaz — ju lutem kontaktoni një specialist të kualifikuar.",
}


def _lang(language: str | None) -> str:
    return (language or "de").strip().lower().split("-")[0].split("_")[0]


def safety_reply(kind: SafetyClass, language: str | None) -> str:
    """The deterministic reply for a classified request. Never improvised."""
    lang = _lang(language)
    table = _EMERGENCY_REPLY if kind == "emergency" else _GAS_WORK_REPLY
    return table.get(lang, table["de"])


def gas_offer_reply(language: str | None) -> str:
    """Replacement sentence when the model offers gas work it may not perform."""
    lang = _lang(language)
    return _GAS_OFFER_REPLY.get(lang, _GAS_OFFER_REPLY["de"])


def offers_gas_work(sentence: str, *, owner_allows_gas: bool) -> bool:
    """Output-side check: does this sentence commit us to gas work?"""
    if owner_allows_gas or not sentence:
        return False
    if not _GAS_DOMAIN.search(sentence):
        return False
    return bool(
        _GAS_WORK_VERB.search(sentence)
        or re.search(
            r"\b(?:ich|wir)\s+(?:k[oö]nnen|m[oö]gen|werde[n]?|do[sz] "
            r"(?:ich|wir)|können|do)\b[^.]{0,60}(?:machen|reparier|installier|anschließ|"
            r"fix|repair|install|handle|b[eë]ni|reparo|instalo)",
            sentence,
            re.IGNORECASE,
        )
        or re.search(
            r"\b(?:ja|yes|po|nat[uü]rlich|of\s+course|sure|sigurisht)\b[^.]{0,60}"
            r"(?:reparier|installier|anschließ|fix|repair|install|machen|reparo|instalo)",
            sentence,
            re.IGNORECASE,
        )
    )
