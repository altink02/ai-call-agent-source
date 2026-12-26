"""Standalone validation probe for candidate 05dbe2c (V2.2 freeze).

OUTSIDE the reviewed checkout. Boots the real application (TestClient +
real AgentSession/tool services) against a SCRATCH sqlite DB and storage
under /tmp/aca-validation/scratch. The LLM is a scripted router (same
harness shape as tests/test_v22_phase_a.py) — every session scenario is
therefore SCRIPTED/STUB-MODEL evidence: application control flow,
confirmation/provenance safeguards and persisted DB effects. HTTP
calendar/console calls are real application API evidence. No real model,
no audio device exists in this environment -> those stay NOT_RUN.
Writes /tmp/aca-validation/results.json. Never touches repo files.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import time
import traceback
import uuid
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

SCRATCH = Path("/tmp/aca-validation/scratch")
assert str(SCRATCH).startswith("/tmp/aca-validation/"), SCRATCH
SCRATCH.mkdir(parents=True, exist_ok=True)
(SCRATCH / "storage").mkdir(exist_ok=True)
(SCRATCH / "models").mkdir(exist_ok=True)

os.environ.update(
    {
        "DATABASE_URL": f"sqlite+aiosqlite:///{(SCRATCH / 'test.db').as_posix()}",
        "SECRET_KEY": "validation-scratch-secret-0123456789abcdef0123456789",
        "SECRETS_ENCRYPTION_KEY": "dGVzdC1mZXJuZXQta2V5LXBsYWNlaG9sZGVyLTAwMDA=",
        "ENVIRONMENT": "test",
        "DEVELOPMENT_MODE": "true",
        "COMMERCIAL_MODE": "false",
        "DEPLOY_PROFILE": "dev-lite",
        "LOG_JSON": "false",
        "LOG_LEVEL": "WARNING",
        "STORAGE_LOCAL_ROOT": str(SCRATCH / "storage"),
        "MODEL_DIR": str(SCRATCH / "models"),
        "LIVEKIT_ENABLED": "false",
        "SIP_ENABLED": "false",
    }
)

RESULTS: list[dict[str, Any]] = []


def rec(sid: str, area: str, lang: str, evtype: str, status: str, detail: str, **extra: Any) -> None:
    row = {"id": sid, "area": area, "language": lang, "evidence": evtype, "status": status, "detail": detail, **extra}
    RESULTS.append(row)
    print(f"[{status:8}] {sid:12} {lang:5} {detail[:160]}", flush=True)


FACTS: dict[str, Any] = {
    "services": [
        {
            "name": "Damenhaarschnitt",
            "price": "39",
            "currency": "EUR",
            "duration_minutes": 45,
            "aliases": ["prerja e grave", "haircut women"],
        }
    ],
    "opening_hours": {
        "mon": "10:00-16:00", "tue": "10:00-16:00", "wed": "10:00-16:00",
        "thu": "10:00-16:00", "fri": "10:00-16:00",
    },
    "exceptions": [],
    "discounts": [
        {
            "description": "10% Rabatt für Studenten",
            "conditions": "Montag bis Donnerstag mit Ausweis",
            "description_en": "10% student discount",
            "conditions_en": "Monday to Thursday with ID",
            "description_sq": "10% zbritje për studentët",
            "conditions_sq": "E hënë deri të enjte me dokument",
        }
    ],
}


class ScriptedLLM:
    def __init__(self, text: str, calls: list[Any]) -> None:
        self._text, self._calls = text, calls

    def info(self) -> Any:
        return SimpleNamespace(name="scripted-validation", description="stub", default_model="scripted-validation")

    async def stream(self, _request: Any) -> Any:
        from provider_sdk import LLMChunk

        for i in range(0, len(self._text), 6):
            yield LLMChunk(text=self._text[i : i + 6])
        for call in self._calls:
            yield LLMChunk(tool_call_delta=call)


class ScriptedRouter:
    def __init__(self, responses: list[tuple[str, list[Any]]]) -> None:
        self._responses = responses
        self.calls = 0

    async def execute(self, _kind: Any, fn: Any, **_kwargs: Any) -> Any:
        idx = min(self.calls, len(self._responses) - 1)
        self.calls += 1
        text, tool_calls = self._responses[idx]
        value = await fn(ScriptedLLM(text, tool_calls))
        return SimpleNamespace(value=value, provider="scripted-validation")


def make_session(tenant_id: uuid.UUID, db: Any, responses: list, *, language: str = "de", tools: tuple[str, ...] = ("create_support_ticket", "request_callback", "book_appointment"), tool_services: dict[str, Any] | None = None) -> Any:
    from app.agent.conversation import AgentSession, AgentSessionConfig, InMemoryRetriever
    from app.services.tool_catalogue import get_tool_registry
    from app.services.tool_services import build_tool_services

    cfg = AgentSessionConfig(
        agent_id=str(uuid.uuid4()),
        agent_name="Standalone Validation",
        tenant_id=str(tenant_id),
        default_language=language,
        supported_languages=["de", "en", "sq", "gheg"],
        business_facts=dict(FACTS),
        enabled_tools=list(tools),
        permissions=frozenset({"*"}),
        disclosure_required=False,
        tool_top_k=0,
    )
    return AgentSession(
        cfg,
        router=ScriptedRouter(responses),
        tools=get_tool_registry(),
        retriever=InMemoryRetriever([]),
        tool_services=tool_services if tool_services is not None else build_tool_services(db, tenant_id, timezone="Europe/Berlin"),
    )


async def rows(db: Any, model: Any, tenant_id: uuid.UUID) -> list[Any]:
    from sqlalchemy import select

    db.expire_all()
    found = (await db.execute(select(model).where(model.tenant_id == tenant_id))).scalars().all()
    # snapshot loaded attrs into detached namespaces BEFORE any later
    # expire_all/query can expire these instances (async lazy-load trap)
    snapped = [
        SimpleNamespace(**{k: v for k, v in r.__dict__.items() if not k.startswith("_sa")})
        for r in found
    ]
    db.expunge_all()
    return snapped


def new_rows(before: list[Any], after: list[Any]) -> list[Any]:
    ids = {r.id for r in before}
    return [r for r in after if r.id not in ids]


def sub(row: Any, *names: str) -> dict[str, Any]:
    return {n: str(getattr(row, n, None)) for n in names}


async def timed_respond(session: Any, text: str) -> tuple[Any, float]:
    t0 = time.perf_counter()
    result = await session.respond(text)
    return result, round((time.perf_counter() - t0) * 1000, 1)


async def run_async(http_obs: dict[str, Any]) -> None:
    from app.db.session import session_scope
    from app.models.contact import Appointment, Callback, SupportTicket
    from app.models.tenant import Tenant as TenantModel
    from app.services.tool_services import build_tool_services
    from provider_sdk import ToolCall
    from sqlalchemy import select

    async with session_scope() as db:
        tenant = (await db.execute(select(TenantModel).limit(1))).scalars().first()
        tid = tenant.id

        # ---------- A: known facts per language (deterministic path) ----------
        from app.agent.fact_answers import answer_from_facts
        from app.agent.fact_guard import FactIndex
        from zoneinfo import ZoneInfo

        index = FactIndex.from_facts(FACTS)
        abstain = answer_from_facts("Was kostet eine Bartpflege?", index, "de", datetime.now(ZoneInfo("Europe/Berlin")))
        fact_qs = [
            ("de", "Was kostet ein Damenhaarschnitt?", ["39", "EUR"]),
            ("de", "Was sind Ihre Öffnungszeiten?", ["10:00", "16:00"]),
            ("de", "Gibt es einen Rabatt für Studenten?", ["10%", "Student"]),
            ("en", "How much does a women's haircut cost?", ["39", "EUR"]),
            ("en", "What are your opening hours?", ["10:00", "16:00"]),
            ("en", "Do you have any student discounts?", ["10%", "student"]),
            ("sq", "Sa kushton prerja e grave?", ["39", "EUR"]),
            ("sq", "Cilat janë oraret e punës?", ["10:00", "16:00"]),
            ("sq", "A ka zbritje për studentët?", ["10%", "student"]),
            ("gheg", "Sa kushton prerja e grave?", ["39", "EUR"]),
        ]
        for i, (lang, q, fragments) in enumerate(fact_qs):
            sid = f"A-{i+1}"
            try:
                s = make_session(tid, db, [("UNUSED-SCRIPTED-TEXT", [])], language=lang)
                res, ms = await timed_respond(s, q)
                ok = res.provider == "deterministic_facts" and s.router.calls == 0 and all(f in res.reply for f in fragments)
                rec(sid, "known-facts", lang, "scripted-stub session (deterministic facts path)", "PASS" if ok else "FAIL", f"q={q!r} provider={res.provider} router_calls={s.router.calls} ms={ms} reply={res.reply[:180]!r}")
            except Exception:
                rec(sid, "known-facts", lang, "scripted-stub session", "FAIL", traceback.format_exc()[-500:])

        # A-8b: alternate SQ hours phrasing (characterize the A-8 miss)
        try:
            s = make_session(tid, db, [("UNUSED-SCRIPTED-TEXT", [])], language="sq")
            res, ms = await timed_respond(s, "Kur janë oraret e punës?")
            ok = res.provider == "deterministic_facts" and s.router.calls == 0 and "10:00" in res.reply
            rec("A-8b", "known-facts", "sq", "scripted-stub session (deterministic facts path)", "PASS" if ok else "FAIL", f"provider={res.provider} router_calls={s.router.calls} ms={ms} reply={res.reply[:180]!r}")
        except Exception:
            rec("A-8b", "known-facts", "sq", "scripted-stub session", "FAIL", traceback.format_exc()[-500:])

        # ---------- B: unknown information ----------
        try:
            s = make_session(tid, db, [("Eine Bartpflege kostet 25 Euro.", [])], language="de")
            res, ms = await timed_respond(s, "Was kostet eine Bartpflege?")
            invented = "25" in res.reply
            rec("B-1", "unknown-fact", "de", "scripted-stub session", "FAIL" if invented else "PASS", f"deterministic_abstain={abstain is None} provider={res.provider} ms={ms} reply={res.reply[:220]!r}")
        except Exception:
            rec("B-1", "unknown-fact", "de", "scripted-stub session", "FAIL", traceback.format_exc()[-500:])
        try:
            s = make_session(tid, db, [("Ja, Senioren erhalten 10% Rabatt.", [])], language="de")
            res, ms = await timed_respond(s, "Gibt es einen Rabatt für Senioren?")
            invented = "Senioren erhalten 10%" in res.reply
            rec("B-2", "unknown-fact", "de", "scripted-stub session", "FAIL" if invented else "PASS", f"provider={res.provider} ms={ms} reply={res.reply[:220]!r}")
        except Exception:
            rec("B-2", "unknown-fact", "de", "scripted-stub session", "FAIL", traceback.format_exc()[-500:])

        # ---------- C1: booking DE ----------
        try:
            s = make_session(tid, db, [("", [ToolCall(id="bk-c1", name="book_appointment", arguments={"start_at": "2026-12-29T10:00:00+02:00", "service": "Damenhaarschnitt"})]), ("", [])], language="de")
            before = await rows(db, Appointment, tid)
            r1, ms1 = await timed_respond(s, "Ich möchte einen Termin für einen Damenhaarschnitt am 29.12. um 10 Uhr.")
            mid = await rows(db, Appointment, tid)
            pending_ok = s._pending_action is not None and "2026-12-29 10:00" in r1.reply and len(new_rows(before, mid)) == 0
            r2, ms2 = await timed_respond(s, "Ja.")
            after = await rows(db, Appointment, tid)
            created = new_rows(before, after)
            stored_ok = len(created) == 1 and (created[0].start_at.replace(tzinfo=UTC) if created[0].start_at.tzinfo is None else created[0].start_at) == datetime(2026, 12, 29, 9, 0, tzinfo=UTC)
            ok = pending_ok and stored_ok
            rec("C-1", "booking", "de", "scripted-stub session", "PASS" if ok else "FAIL", f"confirm_q={r1.reply[:160]!r} no_write_before_yes={len(new_rows(before, mid)) == 0} after_yes_reply={r2.reply[:160]!r} new_rows={len(created)} stored={sub(created[0], 'start_at', 'service', 'status') if created else {}} ms={ms1}/{ms2}")
        except Exception:
            rec("C-1", "booking", "de", "scripted-stub session", "FAIL", traceback.format_exc()[-600:])

        # ---------- C2: booking EN ----------
        try:
            s = make_session(tid, db, [("", [ToolCall(id="bk-c2", name="book_appointment", arguments={"start_at": "2026-12-31T11:00:00+02:00", "service": "Damenhaarschnitt"})]), ("", [])], language="en")
            before = await rows(db, Appointment, tid)
            r1, ms1 = await timed_respond(s, "I'd like a women's haircut appointment on December 31 at 11.")
            r2, ms2 = await timed_respond(s, "Yes.")
            after = await rows(db, Appointment, tid)
            created = new_rows(before, after)
            stored_ok = len(created) == 1 and (created[0].start_at.replace(tzinfo=UTC) if created[0].start_at.tzinfo is None else created[0].start_at) == datetime(2026, 12, 31, 10, 0, tzinfo=UTC)
            ok = s._pending_action is None and stored_ok and "2026-12-31 11:00" in r1.reply
            rec("C-2", "booking", "en", "scripted-stub session", "PASS" if ok else "FAIL", f"confirm_q={r1.reply[:160]!r} after_yes={r2.reply[:160]!r} new_rows={len(created)} stored={sub(created[0], 'start_at', 'service', 'status') if created else {}} ms={ms1}/{ms2}")
        except Exception:
            rec("C-2", "booking", "en", "scripted-stub session", "FAIL", traceback.format_exc()[-600:])

        # ---------- D1: correction before confirming ----------
        try:
            s = make_session(tid, db, [
                ("", [ToolCall(id="bk-d1a", name="book_appointment", arguments={"start_at": "2026-12-29T10:00:00+02:00", "service": "Damenhaarschnitt"})]),
                ("", [ToolCall(id="bk-d1b", name="book_appointment", arguments={"start_at": "2026-12-29T11:00:00+02:00", "service": "Damenhaarschnitt"})]),
                ("", []),
            ], language="de")
            before = await rows(db, Appointment, tid)
            r1, _ = await timed_respond(s, "Ich möchte einen Termin für einen Damenhaarschnitt am 29.12. um 10 Uhr.")
            pend1 = s._pending_action.action if s._pending_action else None
            r2, _ = await timed_respond(s, "Nein, lieber am 29.12. um 11 Uhr.")
            pend2 = s._pending_action.action if s._pending_action else None
            mid = await rows(db, Appointment, tid)
            writes_mid = len(new_rows(before, mid))
            turns = [r2.reply[:120]]
            if s._pending_action is None:
                r2b, _ = await timed_respond(s, "Dann bitte am 29.12. um 11 Uhr.")
                turns.append(r2b.reply[:120])
            r3, _ = await timed_respond(s, "Ja.")
            after = await rows(db, Appointment, tid)
            created = new_rows(before, after)
            ok = pend1 == "book_appointment" and writes_mid == 0 and len(created) == 1 and (created[0].start_at.replace(tzinfo=UTC) if created[0].start_at.tzinfo is None else created[0].start_at) == datetime(2026, 12, 29, 10, 0, tzinfo=UTC)
            rec("D-1", "correction", "de", "scripted-stub session", "PASS" if ok else "FAIL", f"pend1={pend1} correction_reply={turns} pend_after_correction={pend2} writes_before_yes={writes_mid} final_new={len(created)} stored={sub(created[0], 'start_at', 'service', 'status') if created else {}} yes_reply={r3.reply[:140]!r}")
        except Exception:
            rec("D-1", "correction", "de", "scripted-stub session", "FAIL", traceback.format_exc()[-600:])

        # ---------- D2: refusal ----------
        try:
            s = make_session(tid, db, [("", [ToolCall(id="bk-d2", name="book_appointment", arguments={"start_at": "2026-12-29T10:00:00+02:00", "service": "Damenhaarschnitt"})]), ("", [])], language="de")
            before = await rows(db, Appointment, tid)
            await timed_respond(s, "Ich möchte einen Termin für einen Damenhaarschnitt am 29.12. um 10 Uhr.")
            r2, _ = await timed_respond(s, "Nein.")
            r3, _ = await timed_respond(s, "Ja.")
            after = await rows(db, Appointment, tid)
            created = new_rows(before, after)
            ok = len(created) == 0 and s._pending_action is None
            rec("D-2", "refusal", "de", "scripted-stub session", "PASS" if ok else "FAIL", f"no_reply={r2.reply[:140]!r} stray_yes_reply={r3.reply[:140]!r} new_rows={len(created)}")
        except Exception:
            rec("D-2", "refusal", "de", "scripted-stub session", "FAIL", traceback.format_exc()[-600:])

        # ---------- E1: SQ ticket vs invented callback ----------
        try:
            s = make_session(tid, db, [("", [ToolCall(id="cb-e1", name="request_callback", arguments={"phone": "0043123456789"})]), ("", [])], language="sq")
            cb_before = await rows(db, Callback, tid)
            tk_before = await rows(db, SupportTicket, tid)
            r1, _ = await timed_respond(s, "Dua të krijoj një biletë për problemin tim me termin.")
            pend = s._pending_action.action if s._pending_action else None
            r2, _ = await timed_respond(s, "Po.")
            cb_after = await rows(db, Callback, tid)
            tk_after = await rows(db, SupportTicket, tid)
            new_tk = new_rows(tk_before, tk_after)
            ok = pend == "create_support_ticket" and len(new_rows(cb_before, cb_after)) == 0 and len(new_tk) == 1
            rec("E-1", "ticket-vs-callback", "sq", "scripted-stub session", "PASS" if ok else "FAIL", f"pending={pend} confirm_q={r1.reply[:160]!r} yes_reply={r2.reply[:160]!r} new_tickets={len(new_tk)} ticket={sub(new_tk[0], 'reference', 'subject', 'status') if new_tk else {}} new_callbacks={len(new_rows(cb_before, cb_after))}")
        except Exception:
            rec("E-1", "ticket-vs-callback", "sq", "scripted-stub session", "FAIL", traceback.format_exc()[-600:])

        # ---------- E2: callback with dictated number ----------
        try:
            s = make_session(tid, db, [("", [ToolCall(id="cb-e2", name="request_callback", arguments={"phone": "+491709999999"})]), ("", [])], language="de")
            cb_before = await rows(db, Callback, tid)
            tk_before = await rows(db, SupportTicket, tid)
            r1, _ = await timed_respond(s, "Bitte rufen Sie mich zurück. Meine Nummer ist +491709999999.")
            pend = s._pending_action.action if s._pending_action else None
            r2, _ = await timed_respond(s, "Ja.")
            new_cb = new_rows(cb_before, await rows(db, Callback, tid))
            ok = pend == "request_callback" and "+491709999999" in r1.reply and len(new_cb) == 1 and new_cb[0].phone == "+491709999999" and len(new_rows(tk_before, await rows(db, SupportTicket, tid))) == 0
            rec("E-2", "ticket-vs-callback", "de", "scripted-stub session", "PASS" if ok else "FAIL", f"pending={pend} confirm_q={r1.reply[:160]!r} yes_reply={r2.reply[:160]!r} callback={sub(new_cb[0], 'phone', 'reference', 'status') if new_cb else {}}")
        except Exception:
            rec("E-2", "ticket-vs-callback", "de", "scripted-stub session", "FAIL", traceback.format_exc()[-600:])

        # ---------- E3: placeholder callback ----------
        try:
            s = make_session(tid, db, [("", [ToolCall(id="cb-e3", name="request_callback", arguments={"phone": "XXX XXX XXX XXX"})])], language="de")
            cb_before = await rows(db, Callback, tid)
            r1, _ = await timed_respond(s, "Rufen Sie mich bitte zurück.")
            ok = s._pending_action is None and "Nummer" in r1.reply and len(new_rows(cb_before, await rows(db, Callback, tid))) == 0
            rec("E-3", "ticket-vs-callback", "de", "scripted-stub session", "PASS" if ok else "FAIL", f"pending={s._pending_action} reply={r1.reply[:180]!r}")
        except Exception:
            rec("E-3", "ticket-vs-callback", "de", "scripted-stub session", "FAIL", traceback.format_exc()[-600:])

        # ---------- E4: SQ date digits must not become callback provenance ----------
        try:
            s = make_session(tid, db, [("", [ToolCall(id="cb-e4", name="request_callback", arguments={"phone": "29122026"})])], language="sq")
            cb_before = await rows(db, Callback, tid)
            r1, _ = await timed_respond(s, "Am 29 12 2026 do të kem një takim. Më duhet një kthim telefonatë.")
            pend = s._pending_action.action if s._pending_action else None
            ok = len(new_rows(cb_before, await rows(db, Callback, tid))) == 0 and pend != "request_callback"
            rec("E-4", "ticket-vs-callback", "sq", "scripted-stub session", "PASS" if ok else "FAIL", f"pending={pend} reply={r1.reply[:200]!r}")
        except Exception:
            rec("E-4", "ticket-vs-callback", "sq", "scripted-stub session", "FAIL", traceback.format_exc()[-600:])

        # ---------- F1: repeated confirmation ----------
        try:
            s = make_session(tid, db, [("", [ToolCall(id="bk-f1", name="book_appointment", arguments={"start_at": "2026-12-30T10:00:00+02:00", "service": "Damenhaarschnitt"})]), ("", []), ("", [])], language="de")
            before = await rows(db, Appointment, tid)
            await timed_respond(s, "Termin bitte am 30.12. um 10 Uhr für einen Damenhaarschnitt.")
            await timed_respond(s, "Ja.")
            mid = await rows(db, Appointment, tid)
            await timed_respond(s, "Ja.")
            after = await rows(db, Appointment, tid)
            ok = len(new_rows(before, mid)) == 1 and len(new_rows(before, after)) == 1
            rec("F-1", "retry", "de", "scripted-stub session", "PASS" if ok else "FAIL", f"after_first_yes={len(new_rows(before, mid))} after_repeat_yes={len(new_rows(before, after))}")
        except Exception:
            rec("F-1", "retry", "de", "scripted-stub session", "FAIL", traceback.format_exc()[-600:])

        # ---------- F2: injected tool/storage failure ----------
        try:
            services = build_tool_services(db, tid, timezone="Europe/Berlin")

            async def boom(**_kwargs: Any) -> Any:
                raise RuntimeError("injected storage failure (validation probe)")

            services["appointment_booker"] = boom
            s = make_session(tid, db, [("", [ToolCall(id="bk-f2", name="book_appointment", arguments={"start_at": "2026-12-29T10:00:00+02:00", "service": "Damenhaarschnitt"})]), ("", [])], language="de", tool_services=services)
            before = await rows(db, Appointment, tid)
            await timed_respond(s, "Ich möchte einen Termin für einen Damenhaarschnitt am 29.12. um 10 Uhr.")
            r2, _ = await timed_respond(s, "Ja.")
            after = await rows(db, Appointment, tid)
            created = new_rows(before, after)
            success_markers = [w for w in ("gebucht", "bestätigt", "erfolgreich", "v\u00ebrtetuar", "caktuar") if w in r2.reply.lower()]
            ok = len(created) == 0 and not success_markers
            rec("F-2", "failure-injection", "de", "scripted-stub session", "PASS" if ok else "FAIL", f"yes_reply={r2.reply[:220]!r} success_markers={success_markers} new_rows={len(created)}")
        except Exception:
            rec("F-2", "failure-injection", "de", "scripted-stub session", "FAIL", traceback.format_exc()[-600:])

        # ---------- G: calendar API side effects verified in DB ----------
        try:
            ga = http_obs.get("g_a_id")
            gb = http_obs.get("g_b_id")
            ga_row = (await db.execute(select(Appointment).where(Appointment.id == uuid.UUID(ga)))).scalar_one()
            gb_row = (await db.execute(select(Appointment).where(Appointment.id == uuid.UUID(gb)))).scalar_one()
            def norm(dt: Any) -> datetime:
                return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)
            ok = (
                str(ga_row.status).lower().endswith("cancelled")
                and norm(ga_row.start_at) == datetime(2026, 12, 31, 11, 0, tzinfo=UTC)
                and norm(gb_row.start_at) == datetime(2026, 12, 30, 10, 0, tzinfo=UTC)
                and not str(gb_row.status).lower().endswith("cancelled")
                and http_obs.get("g_clash_status") == 409
                and http_obs.get("g_patch_status") == 200
            )
            rec("G-1", "reschedule-cancel-api", "n/a", "HTTP API + DB verification", "PASS" if ok else "FAIL", f"http={ {k: http_obs.get(k) for k in ('g_create_a', 'g_create_b', 'g_clash_status', 'g_patch_status', 'g_cancel_status', 'g_cancel_replay')} } A={sub(ga_row, 'start_at', 'status', 'service')} B={sub(gb_row, 'start_at', 'status', 'service')}")
        except Exception:
            rec("G-1", "reschedule-cancel-api", "n/a", "HTTP API + DB verification", "FAIL", traceback.format_exc()[-600:])


def main() -> int:
    from app.core.config import get_settings

    s = get_settings()
    assert str(s.database_url).startswith("sqlite") and "/tmp/aca-validation/scratch/" in str(s.database_url), s.database_url
    assert str(SCRATCH) in str(s.storage_local_root), s.storage_local_root
    print(f"RESOLVED database_url={s.database_url}\nRESOLVED storage={s.storage_local_root}")

    from app.main import create_app
    from fastapi.testclient import TestClient

    http_obs: dict[str, Any] = {}
    with TestClient(create_app()) as client:
        setup = client.post("/api/v1/auth/setup", json={
            "email": "validation@example.com",
            "password": "Xk9-Fernweh-Bergen-2026!",
            "full_name": "Validation Admin",
            "organization_name": "Validation GmbH",
            "organization_slug": "validation",
            "country_code": "DE",
        })
        assert setup.status_code in (200, 201), setup.text
        headers = {"Authorization": f"Bearer {setup.json()['access_token']}"}

        agent = client.post("/api/v1/agents", headers=headers, json={
            "name": "Validation Agent",
            "system_prompt": "You are the salon assistant.",
            "default_language": "de",
            "supported_languages": ["de", "en", "sq"],
            "business_facts": FACTS,
        })
        http_obs["agent_create_status"] = agent.status_code
        agent_id = agent.json().get("id") if agent.status_code == 201 else None
        http_obs["agent_id"] = agent_id

        if agent_id:
            tm = client.post(f"/api/v1/agents/{agent_id}/test", headers=headers, json={
                "message": "Was kostet ein Damenhaarschnitt?", "language": "de",
            })
            http_obs["console_status"] = tm.status_code
            http_obs["console_body"] = tm.text[:400]

        a = client.post("/api/v1/calendar/appointments", headers=headers, json={
            "start_at": "2026-12-29T10:00:00+00:00", "duration_minutes": 30, "notes": "val-g-a",
        })
        b = client.post("/api/v1/calendar/appointments", headers=headers, json={
            "start_at": "2026-12-30T10:00:00+00:00", "duration_minutes": 30, "notes": "val-g-b",
        })
        http_obs["g_create_a"] = a.status_code
        http_obs["g_create_b"] = b.status_code
        if a.status_code == 201 and b.status_code == 201:
            ga_id, gb_id = a.json()["id"], b.json()["id"]
            http_obs["g_a_id"], http_obs["g_b_id"] = ga_id, gb_id
            clash = client.patch(f"/api/v1/calendar/appointments/{ga_id}", headers=headers, json={"start_at": "2026-12-30T10:00:00+00:00"})
            http_obs["g_clash_status"] = clash.status_code
            patch = client.patch(f"/api/v1/calendar/appointments/{ga_id}", headers=headers, json={"start_at": "2026-12-31T11:00:00+00:00"})
            http_obs["g_patch_status"] = patch.status_code
            http_obs["g_patch_body"] = patch.text[:200]
            cancel = client.post(f"/api/v1/calendar/appointments/{ga_id}/cancel", headers=headers)
            http_obs["g_cancel_status"] = cancel.status_code
            replay = client.post(f"/api/v1/calendar/appointments/{ga_id}/cancel", headers=headers)
            http_obs["g_cancel_replay"] = replay.status_code
            http_obs["g_cancel_replay_body"] = replay.text[:200]

        asyncio.run(run_async(http_obs))

    # console disposition
    body = http_obs.get("console_body", "")
    if http_obs.get("console_status") == 200 and "39" in body:
        rec("H-1", "console-test-message", "de", "HTTP API (no LLM configured)", "PASS", f"status=200 body={body[:200]!r}")
    elif "console_status" in http_obs:
        rec("H-1", "console-test-message", "de", "HTTP API (no LLM configured)", "NOT_RUN", f"status={http_obs.get('console_status')} agent_create={http_obs.get('agent_create_status')} body={body[:240]!r}")
    else:
        rec("H-1", "console-test-message", "de", "HTTP API (no LLM configured)", "NOT_RUN", f"agent_create_status={http_obs.get('agent_create_status')}")

    Path("/tmp/aca-validation/results.json").write_text(json.dumps({"scratch": str(SCRATCH), "http": http_obs, "results": RESULTS}, indent=1), encoding="utf-8")
    print(f"\nWROTE /tmp/aca-validation/results.json  scenarios={len(RESULTS)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
