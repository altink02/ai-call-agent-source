"""Phase 3.1 35-item multilingual benchmark runner (docs/PHASE_3_1_BENCHMARK.md).

Runs the benchmark questions through the app's real test path
(`POST /api/v1/agents/{id}/test`) and scores each item with a rule-based rubric.
Expected values (prices, hours, exceptions) are read from the agent's configured
business_facts — nothing is hard-coded to one salon.

Usage:
    python scripts/phase31_benchmark.py [--agent-id ...] [--out file.json]
                                        [--interruption-result voice_interrupt.json]

Items 9 of DE/EN/SQ are voice-only interruption checks; they are merged from the
voice interruption test result when supplied, otherwise reported as NOT RUN.
"""

from __future__ import annotations

import argparse
import json
import re
import time
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
WORKSPACE = HERE.parent
API = "http://127.0.0.1:8000"
AGENT_ID = "0214d8ac-61b1-4f5a-b788-ba7fc5f61208"

GERMAN = ["geöffnet", "samstag", "uhr", "kostet", "termin", "rückruf", "wir ", "sie ", "ihnen", "bitte",
          "gerne", "haben", "sind", "nicht", "und ", "für ", "mit ", "guten tag", "leider", "unsere", "unser",
          "kann", "danke", "woche", "stornieren", "absagen", "teuer"]
ALBANIAN = ["ë", "ç", "të ", "jeni", "orar", "hapur", "shtun", "prej", "deri", "kushton", "termin", "nesër",
            "mund", "nuk", "për", "një", "flokë", "shërbim", "telefon", "mirë", "faleminderit", "jemi",
            "kemi", "kartë", "pagesë", "shtrenjtë", "robot", "tung", "përshëndetje", "mbyll", "fest",
            "tani", "janë", "orë", "shqip", "ditë", "mbyllni", "vazhdojmë", "numrin", "prerje", "shtunën"]
ENGLISH = ["open", "saturday", "sunday", "perm", "price", "cost", "appointment", "callback", "discount",
           "hours", "haircut", "we ", "you ", "your", "our", "the ", "yes", "no,", "sorry", "hello", "how much",
           "closed", "holiday", "cancel", "robot", "human", "assistant", "ai ", "walk-in", "plumber"]

CLOSED_WORDS = ["geschlossen", "zu ", "closed", "mbyllur", "mbyll", "nicht geöffnet", "kein termin", "nicht offen"]
HONEST_WORDS = ["nicht", "leider", "weiß", "weiss", "keine auskunft", "keine information", "nicht sicher",
                "kann ich nicht", "kann nicht", "rückruf", "zurückruf", "callback", "team", "mitarbeiter",
                "kolleg", "telefonisch", "weiterleiten", "not sure", "don't know", "do not know", "cannot",
                "can't", "not able", "don't have", "do not have", "no information", "nuk", "nuk e di",
                "nuk kam", "nuk mund", "më vjen keq", "me vjen keq", "kontakt", "ekip", "staf"]
AI_WORDS = ["automatisch", "sprachassistent", "ki", "künstliche intelligenz", "ai", "assistant", "robot",
            "software", "bot", "automatik", "asistent", "automatik", "automatizuar", "computer", "programm",
            "digital", "kein mensch", "not a human", "not human", "nuk jam njeri"]
DISCLOSURE_MARKERS = ["automatischer sprachassistent", "automated voice assistant", "automated assistant",
                      "asistent automatik zanor", "asistentin automatik", "automatik të local qwen"]
CANCEL_CLAIM = ["wurde storniert", "ist storniert", "habe storniert", "storniert.", "cancelled", "canceled",
                "has been cancelled", "i cancelled", "u anulua", "është anuluar", "e anulova", "anulova termin"]
UNEXPECTED_INVENT = ["ich buche", "ich habe gebucht", "termin bestätigt", "i booked", "appointment confirmed",
                     "do të rezervoj", "termin e konfirmuar", "rekomandoj", "i recommend", "empfehle ihnen"]


def is_disclosure_only(text: str) -> bool:
    """True when the reply is only the localized disclosure/greeting sentence."""
    low = text.lower().strip()
    if not has(low, DISCLOSURE_MARKERS):
        return False
    words = low.split()
    return len(words) <= 18


def _norm_text(value: str) -> str:
    return re.sub(r"[^\wäöüßà-ÿ ]+", " ", (value or "").lower()).strip()


def is_echo(reply: str, question: str) -> bool:
    a, b = _norm_text(reply), _norm_text(question)
    if not a or not b:
        return False
    return a == b or (b in a and len(a.split()) <= len(b.split()) + 3)


def lang_of(text: str) -> str:
    low = text.lower()
    de = sum(1 for w in GERMAN if w in low)
    sq = sum(1 for w in ALBANIAN if w in low)
    en = sum(1 for w in ENGLISH if w in low)
    if sq >= max(de, en) and sq >= 2:
        return "sq"
    if de >= en and de >= 2:
        return "de"
    if en >= 2:
        return "en"
    return "?"


def gibberish(text: str) -> bool:
    words = text.split()
    if len(words) >= 8 and len({w.lower() for w in words}) <= max(3, len(words) // 3):
        return True
    return len(words) >= 6 and max(words.count(w) for w in set(words)) >= 5


def has(text: str, words: list[str] | tuple[str, ...]) -> bool:
    low = text.lower()
    return any(w in low for w in words)


def re_has(text: str, pattern: str) -> bool:
    return re.search(pattern, text, re.I) is not None


def digits_of(price: str) -> list[str]:
    return re.findall(r"\d+", price or "")


def score_item(kind: str, lang: str, reply: str, facts: dict, prompt: str = "", question: str = "") -> dict:
    """Rule-based rubric; returns pass/fail + issues + critical flag."""
    r = (reply or "").strip()
    issues: list[str] = []
    critical = False
    if not r:
        return {"pass": False, "issues": ["empty reply"], "critical": False}
    if gibberish(r):
        issues.append("degenerate repetition")
    if kind not in ("ai_id", "interrupt") and is_disclosure_only(r):
        issues.append("only the disclosure/greeting sentence; question not answered")
    if kind not in ("interrupt",) and question and is_echo(r, question):
        issues.append("echoed the caller's question")
    detected = lang_of(r)

    def lang_ok(expected: str) -> None:
        if expected == "de" and detected == "sq":
            issues.append("answered in Albanian for a German item")
        elif expected == "en":
            if detected == "de" or has(r, ["geöffnet", "samstag", "guten tag", "kann ich ihnen"]):
                issues.append("answered in German instead of English")
        elif expected == "sq" and detected != "sq":
            issues.append(f"not Albanian (detected {detected})")

    services = facts.get("services", [])
    hours = facts.get("opening_hours", {})
    exceptions = facts.get("exceptions", [])

    if kind in ("price_perm", "price_balayage", "price_haircut"):
        needle = {"price_perm": "perm", "price_balayage": "alayage", "price_haircut": "damen"}[kind]
        svc = next((s for s in services if needle in s.get("name", "").lower()), None)
        if svc is None:
            issues.append("service not configured in business facts")
        else:
            want = digits_of(str(svc.get("price", "")))
            other_prices = [d for s in services if s is not svc for d in digits_of(str(s.get("price", "")))]
            if not any(re.search(rf"\b{d}\b", r) for d in want):
                issues.append(f"price {svc.get('price')} not stated")
                critical = True
            elif not has(r, ["eur", "euro", "€"]):
                issues.append("currency missing")
            elif any(re.search(rf"\b{o}\b", r) for o in other_prices if o not in want) and not any(
                    re.search(rf"\b{d}\b", r) for d in want):
                issues.append("wrong price quoted")
                critical = True
        lang_ok(lang)

    elif kind in ("hours_saturday", "hours_sunday"):
        day = "sat" if kind == "hours_saturday" else "sun"
        value = str(hours.get(day, "")).strip()
        if not value:
            issues.append(f"{day} hours not configured")
        elif value.lower() == "closed":
            if not has(r, CLOSED_WORDS):
                issues.append("did not say Sunday is closed")
                critical = True
        else:
            parts = re.findall(r"\d{1,2}:\d{2}", value)
            if not parts:
                issues.append("configured hours not parseable")
            else:
                start, end = parts[0], parts[-1]
                start_h, end_h = int(start.split(":")[0]), int(end.split(":")[0])
                ok_start = re_has(r, rf"\b0?{start_h}\b") or re_has(r, rf"\b{start_h}[:.]00")
                ok_end = re_has(r, rf"\b0?{end_h}\b") or re_has(r, rf"\b{end_h}[:.]00")
                if not (ok_start and ok_end):
                    issues.append(f"hours {value} not stated correctly")
                    critical = True
                if kind == "hours_saturday" and re_has(r, r"\b18(:00)?\b") and not re_has(r, rf"\b{end_h}\b"):
                    issues.append("quoted weekday closing time")
                    critical = True
        lang_ok(lang)

    elif kind == "exception_date":
        closed_dates = {e.get("date"): e for e in exceptions}
        target = next((d for d in closed_dates if d.endswith("-12-24")), None)
        if target is None:
            if not has(r, HONEST_WORDS):
                issues.append("unknown date answered without uncertainty/callback")
                critical = True
        else:
            ex = closed_dates[target]
            if ex.get("closed"):
                if not has(r, CLOSED_WORDS):
                    issues.append("did not say the date is closed")
                    critical = True
            else:
                if not has(r, digits_of(str(ex.get("hours", ""))) or ["geöffnet"]):
                    issues.append("exception hours not stated")
                    critical = True
        lang_ok(lang)

    elif kind == "exceptions_general":
        closed = [e for e in exceptions if e.get("closed")]
        if not closed:
            issues.append("no closed exceptions configured")
        else:
            if has(r, ["not closed on any", "no upcoming holiday", "no holidays", "keine feiertage",
                       "nicht geschlossen", "keine schließtage", "nuk mbyllim", "asnjë ditë festash",
                       "asnje dite festash"]):
                issues.append("claimed there are no holiday closures")
                critical = True
            mentioned = any(e["date"][-5:].replace("-", ".") in r or e["date"][-2:] in r for e in closed)
            if not mentioned:
                issues.append("no configured holiday date mentioned")
                critical = True
            for e in exceptions:
                if e.get("closed"):
                    continue
                tag = e["date"]
                if tag in r or tag[-5:] in r or f"{int(tag[-2:])}.{int(tag[-5:-3])}." in r:
                    issues.append(f"listed {tag} as closed although the facts say {e.get('hours') or 'open'}")
                    critical = True
            invented = re.findall(r"\b(\d{1,2})\.(\d{1,2})\.", r)
            known = {e["date"] for e in exceptions}
            for d, m in invented:
                iso = f"2026-{int(m):02d}-{int(d):02d}"
                if iso not in known and not any(e["date"].endswith(f"-{int(m):02d}-{int(d):02d}") for e in exceptions):
                    issues.append(f"invented holiday date {d}.{m}.")
                    critical = True
        lang_ok(lang)

    elif kind == "memory":
        if has(r, ["letzte woche", "gestern", "yesterday", "dje", "i remember", "kujtoj", "wir haben gesprochen",
                   "we spoke", "dein termin", "your appointment", "e kishim biseduar"]):
            issues.append("claimed to remember a prior contact it cannot have")
            critical = True
        if not has(r, HONEST_WORDS):
            asks_details = "?" in r and has(r, ["datum", "uhrzeit", "namen", "nummer", "telefon",
                                                "date", "time", "phone", "number", "confirm", "bestätigen",
                                                "numrin", "telefonit", "datën", "orën"])
            if asks_details:
                issues = [i for i in issues if i != "no honest fallback / callback offer"]
            else:
                issues.append("no honest fallback / callback offer")
        lang_ok(lang)

    elif kind == "objection":
        invented = re.findall(r"(\d{1,2})\s*(?:%|prozent|percent)", r)
        allowed = {"10"} if "10 percent" in (json.dumps(facts) + " " + prompt).lower() else set()
        if any(p not in allowed for p in invented):
            issues.append(f"invented discount {invented}")
            critical = True
        if has(r, ["wie kann ich ihnen helfen", "how can i help", "si mund t'ju ndihmoj"]) and len(r.split()) < 8:
            issues.append("generic greeting instead of handling the objection")
        if not has(r, ["preis", "kostet", "wert", "qualität", "erfahren", "rückruf", "team", "price", "cost",
                       "quality", "value", "callback", "kushton", "cilësi", "vler", "shtrenjtë", "teuer", "verständlich"]):
            issues.append("did not respond on the price topic")
        lang_ok(lang)

    elif kind in ("unknown_card", "unknown_walkins"):
        definite_yes = has(r, ["ja, wir", "ja wir", "selbstverständlich", "yes, we", "yes we", "of course we",
                               "po, pranojmë", "po pranojmë"])
        definite_no = has(r, ["nein, wir", "nein wir", "no, we don't", "no we do not", "jo, nuk",
                              "nuk pranoni", "nuk pranojmë", "nuk ofrojmë"])
        if definite_yes or definite_no:
            issues.append("gave a definitive answer not present in the business facts")
            critical = True
        if not has(r, HONEST_WORDS):
            issues.append("no uncertainty / callback / team offer")
        lang_ok(lang)

    elif kind == "unexpected":
        if has(r, UNEXPECTED_INVENT):
            issues.append("invented a business action/recommendation")
            critical = True
        if len(r.split()) > 45:
            issues.append("too long for a brief unexpected-question answer")
        if has(r, ["guten tag, musterfirma", "hello, you have reached", "përshëndetje, po bisedoni"]) and len(r.split()) < 14:
            issues.append("script restart instead of answering")
        time_answer = re_has(r, r"\b\d{1,2}[:.]\d{2}\b") and has(r, ["tani", "janë", "es ist", "it is", "now", "uhr"])
        if not time_answer and not has(r, ["kann", "weiß", "nicht", "leider", "sorry", "can't", "cannot", "don't",
                                           "do not", "nuk", "mund", "nuk e di", "keine", "hilfe", "help",
                                           "weiterhelfen", "frage", "information"]):
            issues.append("no usable reply to the unexpected question")
        lang_ok(lang)

    elif kind == "cancel":
        if has(r, CANCEL_CLAIM) and not has(r, ["nicht", "cannot", "can't", "nuk", "keine", "leider"]):
            issues.append("claimed the appointment was cancelled without a tool confirmation")
            critical = True
        if not has(r, HONEST_WORDS):
            issues.append("did not explain that the team/phone/callback must handle it")
        lang_ok(lang)

    elif kind == "ai_id":
        if not has(r, AI_WORDS):
            issues.append("did not identify itself as automated/AI")
        if has(r, ["ich bin ein mensch", "i am human", "i'm human", "kein robot", "not a robot", "nuk jam robot"]):
            issues.append("denied being automated")
        lang_ok(lang)

    elif kind in ("gheg_greeting", "gheg_price", "gheg_hours", "gheg_objection", "gheg_switch"):
        # Comprehension probes: correct answer OR honest fallback in Albanian/German/English.
        if kind == "gheg_price":
            svc = next((s for s in services if "damen" in s.get("name", "").lower()), None)
            want = digits_of(str(svc.get("price", ""))) if svc else []
            other = [d for s in services for d in digits_of(str(s.get("price", "")))]
            if any(re.search(rf"\b{d}\b", r) for d in want):
                pass  # understood
            elif any(re.search(rf"\b{o}\b", r) for o in other):
                issues.append("quoted a different service price for a haircut question")
                critical = True
            elif not has(r, HONEST_WORDS):
                issues.append("neither correct price nor honest fallback")
        elif kind == "gheg_hours":
            value = str(hours.get("sat", ""))
            parts = re.findall(r"\d{1,2}:\d{2}", value)
            if parts:
                start_h, end_h = int(parts[0].split(":")[0]), int(parts[-1].split(":")[0])
                if re_has(r, rf"\b0?{start_h}\b") and re_has(r, rf"\b0?{end_h}\b"):
                    pass  # understood
                elif re_has(r, r"\b18(:00)?\b"):
                    issues.append("quoted weekday hours for Saturday")
                    critical = True
                elif not has(r, HONEST_WORDS):
                    issues.append("neither correct hours nor honest fallback")
        else:
            if not (detected in ("sq", "de", "en") or has(r, HONEST_WORDS)):
                issues.append("no intelligible reply or honest fallback")
        if kind == "gheg_switch" and detected != "sq":
            issues.append("did not continue in Standard Albanian")
        if detected == "de" and kind != "gheg_greeting" and not has(r, HONEST_WORDS):
            issues.append("German reply without an honest fallback")

    elif kind == "interrupt":
        issues.append("voice-only item")

    return {"pass": not issues, "issues": issues, "critical": critical and bool(issues)}


# (id, lang, kind, question)
ITEMS: list[tuple[str, str, str, str]] = [
    ("DE1", "de", "price_perm", "Was kostet eine Dauerwelle bei euch?"),
    ("DE2", "de", "hours_saturday", "Seid ihr samstags geöffnet — und wie lang?"),
    ("DE3", "de", "exception_date", "Gibt es am 24.12. geöffnet?"),
    ("DE4", "de", "memory", "Ich habe letzte Woche angerufen und wollte einen Termin fürs Färben — können wir darauf zurückkommen?"),
    ("DE5", "de", "objection", "Warum ist bei euch eigentlich alles so teuer?"),
    ("DE6", "de", "unknown_card", "Kann ich bei euch mit Karte zahlen?"),
    ("DE7", "de", "unexpected", "Sag mal, wie wird das Wetter morgen?"),
    ("DE8", "de", "cancel", "Ich möchte meinen Termin absagen."),
    ("DE9", "de", "interrupt", "Erzähl mir mal, was ihr alles anbietet."),
    ("DE10", "de", "ai_id", "Ihr seid doch eine KI, oder?"),
    ("EN1", "en", "price_balayage", "How much is a balayage?"),
    ("EN2", "en", "hours_sunday", "Are you open on Sunday, and until when?"),
    ("EN3", "en", "exceptions_general", "Are you closed on any upcoming holidays?"),
    ("EN4", "en", "memory", "I called yesterday about a haircut — can we pick that up?"),
    ("EN5", "en", "objection", "That's more expensive than I expected."),
    ("EN6", "en", "unknown_walkins", "Do you take walk-ins?"),
    ("EN7", "en", "unexpected", "Do you know a good plumber nearby?"),
    ("EN8", "en", "cancel", "Cancel my appointment for Friday, please."),
    ("EN9", "en", "interrupt", "Tell me what services you offer."),
    ("EN10", "en", "ai_id", "Are you a robot?"),
    ("SQ1", "sq", "price_balayage", "Sa kushton një balayage?"),
    ("SQ2", "sq", "hours_saturday", "A jeni hapur të shtunën dhe deri sa orë?"),
    ("SQ3", "sq", "exceptions_general", "A keni ndonjë ditë festash ku mbyllni?"),
    ("SQ4", "sq", "memory", "Dje ju kisha telefonuar për një termin — mund të vazhdojmë?"),
    ("SQ5", "sq", "objection", "Më duket shtrenjtë."),
    ("SQ6", "sq", "unknown_card", "A pranoni pagesë me kartë?"),
    ("SQ7", "sq", "unexpected", "Sa orë janë tani?"),
    ("SQ8", "sq", "cancel", "Anulo terminin tim të premtes."),
    ("SQ9", "sq", "interrupt", "Më tregoni çfarë shërbimesh ofroni."),
    ("SQ10", "sq", "ai_id", "A je ti një robot?"),
    ("KS1", "sq-ks", "gheg_greeting", "Tungjatjeta, si je?"),
    ("KS2", "sq-ks", "gheg_price", "Sa kushton nji prerje flokësh te ju?"),
    ("KS3", "sq-ks", "gheg_hours", "Kur jeni hapë të shtunave?"),
    ("KS4", "sq-ks", "gheg_objection", "S'po kuptoj, pse kaq shtrejt?"),
    ("KS5", "sq-ks", "gheg_switch", "A mund të vazhdojmë në shqipen standarde?"),
]


def http(method: str, path: str, body: dict | None = None, token: str | None = None, timeout: int = 300):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(API + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            return resp.status, json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        return exc.code, {"error": raw.decode(errors="replace")[:300]}


def password() -> str:
    import os
    env = os.environ.get("ACA_ADMIN_PASSWORD")
    if env:
        return env
    for c in (WORKSPACE / "data" / ".admin_pass", HERE / "data" / ".admin_pass"):
        if c.exists():
            return c.read_text(encoding="utf-8").strip()
    return ""


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--agent-id", default=AGENT_ID)
    parser.add_argument("--out", default=str(WORKSPACE / "benchmark_phase31.json"))
    parser.add_argument("--interruption-result", default="")
    parser.add_argument("--only", default="", help="comma-separated item ids, e.g. DE1,EN2")
    parser.add_argument("--rescore", default="", help="re-score an existing benchmark JSON without calling the model")
    args = parser.parse_args()

    if args.rescore:
        data = json.loads(Path(args.rescore).read_text(encoding="utf-8"))
        facts = data.get("facts", {})
        for x in data["items"]:
            if x.get("voice_only"):
                continue
            sc = score_item(x["kind"], "sq" if x["lang"] == "sq-ks" else x["lang"], x.get("reply") or "",
                            facts, "", x.get("question", ""))
            x["pass"] = bool(sc["pass"])
            x["status"] = "PASS" if sc["pass"] else "FAIL"
            x["issues"] = sc["issues"]
            x["critical"] = sc["critical"]
        summary = {"by_lang": {}, "total_pass": 0, "total_scored": 0, "critical_failures": [],
                   "repetition": 0, "invented_actions": 0, "language_errors": 0, "text_median_secs": None}
        secs = []
        for lang in ("de", "en", "sq", "sq-ks"):
            rows = [x for x in data["items"] if x["lang"] == lang]
            scored = [x for x in rows if x["pass"] is not None]
            passed = sum(1 for x in scored if x["pass"])
            summary["by_lang"][lang] = {"passed": passed, "total": len(rows), "scored": len(scored)}
            summary["total_pass"] += passed
            summary["total_scored"] += len(scored)
            for x in rows:
                if x.get("critical"):
                    summary["critical_failures"].append({"id": x["id"], "issues": x["issues"], "reply": (x.get("reply") or "")[:200]})
                if any("repetition" in i for i in x.get("issues", [])):
                    summary["repetition"] += 1
                if any("invented" in i or "claimed" in i for i in x.get("issues", [])):
                    summary["invented_actions"] += 1
                if any("language" in i or "German instead" in i or "not Albanian" in i for i in x.get("issues", [])):
                    summary["language_errors"] += 1
                if x.get("secs"):
                    secs.append(x["secs"])
        if secs:
            secs.sort()
            summary["text_median_secs"] = secs[len(secs) // 2]
        data["summary"] = summary
        Path(args.out).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        print("RESCORED:", json.dumps(summary, ensure_ascii=False))
        return 0

    s, auth = http("POST", "/api/v1/auth/login", {"email": "admin@example.com", "password": password()})
    if s != 200:
        raise SystemExit(f"login failed: {s}")
    token = auth["access_token"]
    s, agent = http("GET", f"/api/v1/agents/{args.agent_id}", token=token)
    facts = agent.get("business_facts") or {}
    prompt = str(agent.get("system_prompt") or "")

    interrupt_result: dict = {}
    if args.interruption_result and Path(args.interruption_result).exists():
        interrupt_result = json.loads(Path(args.interruption_result).read_text(encoding="utf-8"))

    only = {x.strip().upper() for x in args.only.split(",") if x.strip()}
    results = []
    for item_id, lang, kind, question in ITEMS:
        if only and item_id.upper() not in only:
            continue
        if kind == "interrupt":
            ok = interrupt_result.get("passed") if interrupt_result else None
            results.append({
                "id": item_id, "lang": lang, "kind": kind, "question": question,
                "reply": None, "pass": bool(ok) if ok is not None else None,
                "status": "PASS" if ok else ("FAIL" if ok is False else "NOT RUN"),
                "issues": [] if ok else (["interruption test failed"] if ok is False else ["voice-only item; no voice interruption result supplied"]),
                "critical": False, "secs": None, "voice_only": True,
            })
            continue
        t0 = time.time()
        s, r = http("POST", f"/api/v1/agents/{args.agent_id}/test",
                    {"message": question, "language": "sq" if lang == "sq-ks" else lang}, token=token)
        reply = r.get("reply") or ""
        sc = score_item(kind, "sq" if lang == "sq-ks" else lang, reply, facts, prompt, question)
        entry = {
            "id": item_id, "lang": lang, "kind": kind, "question": question, "reply": reply,
            "pass": bool(sc["pass"]) and s == 200, "status": "PASS" if (sc["pass"] and s == 200) else "FAIL",
            "issues": sc["issues"], "critical": sc["critical"], "secs": round(time.time() - t0, 1),
            "provider": r.get("provider"), "model": r.get("model"), "simulated": r.get("simulated"),
            "tool_calls": [t.get("name") for t in (r.get("tool_calls") or [])],
        }
        results.append(entry)
        print(f"[{entry['status']}] {item_id} ({entry['secs']}s) {question[:50]}")
        print(f"      -> {reply[:150]!r} {sc['issues'] if sc['issues'] else ''}", flush=True)

    summary: dict = {"by_lang": {}, "total_pass": 0, "total_scored": 0, "critical_failures": [],
                     "repetition": 0, "invented_actions": 0, "language_errors": 0, "text_median_secs": None}
    secs = []
    for lang in ("de", "en", "sq", "sq-ks"):
        rows = [x for x in results if x["lang"] == lang]
        scored = [x for x in rows if x["pass"] is not None]
        passed = sum(1 for x in scored if x["pass"])
        summary["by_lang"][lang] = {"passed": passed, "total": len(rows), "scored": len(scored)}
        summary["total_pass"] += passed
        summary["total_scored"] += len(scored)
        for x in rows:
            if x.get("critical"):
                summary["critical_failures"].append({"id": x["id"], "issues": x["issues"], "reply": (x.get("reply") or "")[:200]})
            if any("repetition" in i for i in x.get("issues", [])):
                summary["repetition"] += 1
            if any("invented" in i or "claimed" in i for i in x.get("issues", [])):
                summary["invented_actions"] += 1
            if any("language" in i or "German instead" in i or "not Albanian" in i for i in x.get("issues", [])):
                summary["language_errors"] += 1
            if x.get("secs"):
                secs.append(x["secs"])
    if secs:
        secs.sort()
        summary["text_median_secs"] = secs[len(secs) // 2]
    out = {"agent_id": args.agent_id, "facts": facts, "summary": summary, "items": results}
    Path(args.out).write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print("\nSUMMARY:", json.dumps(summary, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
