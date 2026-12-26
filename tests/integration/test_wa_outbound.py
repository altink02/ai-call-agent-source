"""WhatsApp outbound calling: Graph contract, permissions, webhooks, dispatch gates.

The suite pins the four things that make outbound calling real rather than
aspirational:

1. **Request shapes** against Meta's documented contract (``POST /calls``
   connect/terminate, permission-request message) using a mocked transport —
   no network, no credentials.
2. **Permission state machine** — temporary expiry, permanent grants,
   user-vs-automatic rejection, request throttling, the 4-unanswered revoke.
3. **Webhook handling** — verification challenge, raw-body signatures, strict
   tenant mapping, forward-only state transitions, idempotent terminates.
4. **Dispatch gates** — a campaign row or manual dial without a valid grant
   never reaches Graph (and the failure path marks calls honestly).

Async tests run in auto mode (``asyncio_mode = "auto"``); HTTP goes through the
shared ``client`` fixture (its own portal loop) while seeding uses
``db_session`` — the same pattern as ``test_external_ai_gate``.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import uuid
from datetime import timedelta

import httpx
import pytest
from app.core.config import settings
from app.db.types import utcnow
from app.models.call import Call, CallDirection, CallEvent, CallOutcomeEnum, CallState
from app.models.contact import CallPermission, CallPermissionStatus, Contact
from app.models.telephony import PhoneNumber
from app.services import call_service, wa_calling, wa_media
from sqlalchemy import select

FAKE_WA_TOKEN = "test-token"
FAKE_PHONE_ID = "1234567890"
FAKE_APP_SECRET = "app-secret-for-tests"
FAKE_VERIFY_TOKEN = "verify-me"


# --------------------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------------------


def _configure_settings(monkeypatch: pytest.MonkeyPatch, **overrides) -> None:
    monkeypatch.setattr(settings, "whatsapp_token", FAKE_WA_TOKEN)
    monkeypatch.setattr(settings, "whatsapp_phone_number_id", FAKE_PHONE_ID)
    monkeypatch.setattr(settings, "whatsapp_app_secret", FAKE_APP_SECRET)
    monkeypatch.setattr(settings, "whatsapp_verify_token", FAKE_VERIFY_TOKEN)
    monkeypatch.setattr(settings, "whatsapp_business_country", "DE")
    for key, value in overrides.items():
        monkeypatch.setattr(settings, key, value)


def _graph_client(handler) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def _sign(body: bytes, secret: str = FAKE_APP_SECRET) -> str:
    digest = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def _signed_post(client, payload: dict, secret: str = FAKE_APP_SECRET):
    body = json.dumps(payload).encode()
    return client.post(
        "/api/v1/whatsapp/webhook",
        content=body,
        headers={
            "Content-Type": "application/json",
            "X-Hub-Signature-256": _sign(body, secret),
        },
    )


async def _seed_line_and_call(
    db, tenant_id, *, call_id: uuid.UUID, wa_call_id: str, state: CallState
) -> None:
    await _register_test_line(db, tenant_id)
    db.add(
        Call(
            id=call_id,
            tenant_id=uuid.UUID(str(tenant_id)),
            direction=CallDirection.OUTBOUND,
            state=state,
            to_number="+491701234567",
            wa_call_id=wa_call_id,
        )
    )
    await db.flush()


async def _register_test_line(db, tenant_id) -> None:
    existing = (
        (
            await db.execute(
                select(PhoneNumber).where(PhoneNumber.wa_phone_number_id == FAKE_PHONE_ID)
            )
        )
        .scalars()
        .first()
    )
    if existing is None:
        db.add(
            PhoneNumber(
                tenant_id=uuid.UUID(str(tenant_id)),
                number="+4999000111",
                wa_phone_number_id=FAKE_PHONE_ID,
                label="wa test line",
            )
        )
        await db.flush()


def _calls_webhook(call_obj: dict) -> dict:
    return {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "id": "waba-1",
                "changes": [
                    {
                        "field": "calls",
                        "value": {
                            "messaging_product": "whatsapp",
                            "metadata": {
                                "display_phone_number": "4999000111",
                                "phone_number_id": FAKE_PHONE_ID,
                            },
                            "calls": [call_obj],
                        },
                    }
                ],
            }
        ],
    }


# --------------------------------------------------------------------------------------
# 1. Graph request shapes (documented contract)
# --------------------------------------------------------------------------------------


async def test_place_call_posts_the_documented_connect_body(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _configure_settings(monkeypatch)
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["auth"] = request.headers.get("authorization")
        captured["body"] = json.loads(request.content)
        return httpx.Response(200, json={"id": "wacid.TEST123"})

    client = _graph_client(handler)
    try:
        result = await wa_calling.place_outbound_call(
            to="+49 170 1234567",
            sdp_offer="v=0\r\no=- 0 0 IN IP4 127.0.0.1\r\n",
            callback_data=str(uuid.uuid4()),
            client=client,
        )
    finally:
        await client.aclose()

    assert result.call_id == "wacid.TEST123"
    assert captured["url"].endswith(f"/{FAKE_PHONE_ID}/calls")
    assert captured["auth"] == f"Bearer {FAKE_WA_TOKEN}"
    body = captured["body"]
    assert body["messaging_product"] == "whatsapp"
    assert body["action"] == "connect"
    assert body["to"] == "491701234567", "Meta wants digits without + or spaces"
    assert body["session"]["sdp_type"] == "offer"
    assert body["session"]["sdp"].startswith("v=0")
    assert len(body["biz_opaque_callback_data"]) <= 512


async def test_place_call_maps_meta_error_codes(monkeypatch: pytest.MonkeyPatch) -> None:
    _configure_settings(monkeypatch)

    def no_permission(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            400, json={"error": {"code": 138006, "message": "no permission"}}
        )

    graph = _graph_client(no_permission)
    try:
        with pytest.raises(wa_calling.NoCallPermission):
            await wa_calling.place_outbound_call(
                to="+491701234567", sdp_offer="v=0", callback_data="x", client=graph
            )
    finally:
        await graph.aclose()

    def bad_country(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            400, json={"error": {"code": 138013, "message": "not available"}}
        )

    graph = _graph_client(bad_country)
    try:
        with pytest.raises(wa_calling.CountryNotSupported):
            await wa_calling.place_outbound_call(
                to="+491701234567", sdp_offer="v=0", callback_data="x", client=graph
            )
    finally:
        await graph.aclose()


async def test_terminate_and_permission_request_shapes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _configure_settings(monkeypatch)
    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        if request.url.path.endswith("/messages"):
            return httpx.Response(200, json={"messages": [{"id": "wamid.PERM1"}]})
        return httpx.Response(200, json={"id": "wacid.X", "success": True})

    graph = _graph_client(handler)
    try:
        await wa_calling.terminate_outbound_call(call_id="wacid.X", client=graph)
        message_id = await wa_calling.request_call_permission(
            to="+491701234567", body_text="May we call you?", client=graph
        )
    finally:
        await graph.aclose()

    assert message_id == "wamid.PERM1"
    terminate, request = seen
    assert terminate["action"] == "terminate" and terminate["call_id"] == "wacid.X"
    assert request["type"] == "interactive"
    assert request["interactive"]["type"] == "call_permission_request"
    assert request["interactive"]["action"]["name"] == "call_permission_request"
    assert request["interactive"]["body"]["text"] == "May we call you?"


async def test_callback_data_length_is_enforced(monkeypatch: pytest.MonkeyPatch) -> None:
    _configure_settings(monkeypatch)
    with pytest.raises(wa_calling.WaCallError, match="512"):
        await wa_calling.place_outbound_call(
            to="+491701234567", sdp_offer="v=0", callback_data="x" * 513
        )


# --------------------------------------------------------------------------------------
# 2. Readiness probes
# --------------------------------------------------------------------------------------


def test_readiness_reports_missing_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "whatsapp_token", "")
    monkeypatch.setattr(settings, "whatsapp_phone_number_id", "")
    ok, detail = wa_calling.account_readiness()
    assert not ok
    assert "WHATSAPP_TOKEN" in detail and "WHATSAPP_PHONE_NUMBER_ID" in detail


def test_readiness_blocks_excluded_business_country(monkeypatch: pytest.MonkeyPatch) -> None:
    _configure_settings(monkeypatch, whatsapp_business_country="US")
    ok, detail = wa_calling.account_readiness()
    assert not ok
    assert "US" in detail and "business-initiated" in detail


def test_readiness_requires_sdp_provider(monkeypatch: pytest.MonkeyPatch) -> None:
    _configure_settings(monkeypatch)
    monkeypatch.setattr(wa_media, "sdp_provider_available", lambda: False)
    ok, detail = wa_calling.account_readiness()
    assert not ok
    assert "WebRTC" in detail or "aiortc" in detail


async def test_transport_readiness_requires_conversation_loop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _configure_settings(monkeypatch)
    monkeypatch.setattr(wa_media, "sdp_provider_available", lambda: True)
    # aiortc is installed here; the unattached conversation loop is the gate —
    # a call that would ring into silence must not be placed.
    ok, detail = await wa_calling.transport_readiness()
    assert not ok
    assert "conversation" in detail


async def test_transport_ready_leads_with_whatsapp_and_keeps_sip_detail(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Both channels down ⇒ the WhatsApp reason leads, SIP detail appended."""
    monkeypatch.setattr(settings, "whatsapp_token", "")
    ok, detail = await call_service.transport_ready()
    assert not ok
    assert "WHATSAPP_TOKEN" in detail
    assert "SIP is not configured" in detail  # existing operators/tests rely on this


# --------------------------------------------------------------------------------------
# 3. Permission state machine
# --------------------------------------------------------------------------------------


def test_temporary_accept_expires_after_seven_days() -> None:
    perm = CallPermission(
        tenant_id=uuid.uuid4(), contact_id=uuid.uuid4(), status=CallPermissionStatus.PENDING
    )
    now = utcnow()
    wa_calling.apply_permission_reply(
        perm,
        response="accept",
        is_permanent=False,
        expiration_timestamp=str(int((now + timedelta(days=7)).timestamp())),
        source="user_action",
        now=now,
    )
    assert perm.status is CallPermissionStatus.GRANTED
    assert not perm.permanent
    assert wa_calling.permission_is_valid(perm, now=now)
    assert not wa_calling.permission_is_valid(perm, now=now + timedelta(days=8))


def test_permanent_grant_has_no_expiry() -> None:
    perm = CallPermission(tenant_id=uuid.uuid4(), contact_id=uuid.uuid4())
    now = utcnow()
    wa_calling.apply_permission_reply(
        perm, response="accept", is_permanent=True, source="user_action", now=now
    )
    assert perm.permanent and perm.expires_at is None
    assert wa_calling.permission_is_valid(perm, now=now + timedelta(days=365))


def test_reject_distinguishes_user_from_automatic_revocation() -> None:
    perm = CallPermission(tenant_id=uuid.uuid4(), contact_id=uuid.uuid4())
    wa_calling.apply_permission_reply(perm, response="reject", source="user_action")
    assert perm.status is CallPermissionStatus.REJECTED

    wa_calling.apply_permission_reply(perm, response="reject", source="automatic")
    assert perm.status is CallPermissionStatus.REVOKED, (
        "Meta's 4-unanswered auto-revoke must be distinguishable from a user decline"
    )


def test_request_throttle_enforces_24h_and_7d_windows() -> None:
    perm = CallPermission(
        tenant_id=uuid.uuid4(), contact_id=uuid.uuid4(), status=CallPermissionStatus.PENDING
    )
    now = utcnow()
    wa_calling.record_request_sent(perm, now=now)
    ok, _ = wa_calling.can_request_permission(perm, now=now + timedelta(hours=2))
    assert not ok, "second request inside 24h must be blocked"

    ok, _ = wa_calling.can_request_permission(perm, now=now + timedelta(days=2))
    assert ok, "a new day may send again (still within 2/7d)"

    wa_calling.record_request_sent(perm, now=now + timedelta(days=2))
    ok, _ = wa_calling.can_request_permission(perm, now=now + timedelta(days=3))
    assert not ok, "third request inside 7 days must be blocked"

    ok, _ = wa_calling.can_request_permission(perm, now=now + timedelta(days=8))
    assert ok, "the 7-day window rolls forward"


def test_four_unanswered_calls_auto_revoke() -> None:
    perm = CallPermission(
        tenant_id=uuid.uuid4(),
        contact_id=uuid.uuid4(),
        status=CallPermissionStatus.GRANTED,
        permanent=True,
    )
    for _ in range(3):
        wa_calling.record_unanswered_call(perm)
        assert perm.status is CallPermissionStatus.GRANTED, "revoked too early"
    wa_calling.record_unanswered_call(perm)
    assert perm.status is CallPermissionStatus.REVOKED
    assert not wa_calling.permission_is_valid(perm)


# --------------------------------------------------------------------------------------
# 4. Webhook HTTP surface
# --------------------------------------------------------------------------------------


def test_verify_challenge_accepts_the_right_token(
    client, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_settings(monkeypatch)
    good = client.get(
        "/api/v1/whatsapp/webhook",
        params={
            "hub.mode": "subscribe",
            "hub.verify_token": FAKE_VERIFY_TOKEN,
            "hub.challenge": "4242",
        },
    )
    assert good.status_code == 200
    assert good.text == "4242"

    bad = client.get(
        "/api/v1/whatsapp/webhook",
        params={"hub.mode": "subscribe", "hub.verify_token": "wrong", "hub.challenge": "4242"},
    )
    assert bad.status_code == 403


def test_webhook_rejects_missing_and_wrong_signatures(
    client, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_settings(monkeypatch)
    body = json.dumps({"object": "whatsapp_business_account", "entry": []}).encode()
    unsigned = client.post(
        "/api/v1/whatsapp/webhook", content=body, headers={"Content-Type": "application/json"}
    )
    assert unsigned.status_code == 401

    forged = client.post(
        "/api/v1/whatsapp/webhook",
        content=body,
        headers={
            "Content-Type": "application/json",
            "X-Hub-Signature-256": "sha256=" + "0" * 64,
        },
    )
    assert forged.status_code == 401


async def test_status_webhooks_advance_the_call_state(
    client, db_session, tenant_id, admin_session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RINGING → ACCEPTED → terminate drives the documented state machine."""
    _configure_settings(monkeypatch)
    call_id = uuid.uuid4()
    wa_id = "wacid.WEBHOOK1"
    await _seed_line_and_call(
        db_session, tenant_id, call_id=call_id, wa_call_id=wa_id, state=CallState.INITIALIZING
    )
    await db_session.commit()

    ringing = _calls_webhook(
        {
            "id": wa_id,
            "event": "status",
            "status": "RINGING",
            "biz_opaque_callback_data": str(call_id),
        }
    )
    resp = _signed_post(client, ringing)
    assert resp.status_code == 200, resp.text
    assert resp.json()["calls"] == 1

    accepted = _calls_webhook(
        {
            "id": wa_id,
            "event": "status",
            "status": "ACCEPTED",
            "biz_opaque_callback_data": str(call_id),
        }
    )
    assert _signed_post(client, accepted).status_code == 200

    terminated = _calls_webhook(
        {
            "id": wa_id,
            "event": "terminate",
            "status_list": ["Completed"],
            "start_time": "1700000000",
            "end_time": "1700000042",
            "biz_opaque_callback_data": str(call_id),
        }
    )
    assert _signed_post(client, terminated).status_code == 200

    row = (await db_session.execute(select(Call).where(Call.id == call_id))).scalar_one()
    db_session.expire(row)
    row = (await db_session.execute(select(Call).where(Call.id == call_id))).scalar_one()
    assert row.state is CallState.COMPLETED
    assert row.answered_at is not None
    assert row.duration_seconds == 42, "terminate start/end must become the call duration"

    # Idempotency: Meta retries; a second terminate must not resurrect or change the row.
    assert _signed_post(client, terminated).status_code == 200
    db_session.expire_all()
    again = (await db_session.execute(select(Call).where(Call.id == call_id))).scalar_one()
    assert again.state is CallState.COMPLETED and again.duration_seconds == 42


async def test_rejected_status_fails_the_call_and_counts_unanswered(
    client, db_session, tenant_id, admin_session, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_settings(monkeypatch)
    call_id = uuid.uuid4()
    wa_id = "wacid.REJECTED1"
    contact = Contact(
        tenant_id=uuid.UUID(str(tenant_id)), phone="+491708888888", last_name="RejectTest"
    )
    db_session.add(contact)
    await db_session.flush()
    contact_id = contact.id  # plain value: expired ORM attributes cannot lazy-load async
    await _seed_line_and_call(
        db_session, tenant_id, call_id=call_id, wa_call_id=wa_id, state=CallState.RINGING
    )
    call_row = (
        (await db_session.execute(select(Call).where(Call.id == call_id))).scalar_one()
    )
    call_row.contact_id = contact_id
    perm = CallPermission(
        tenant_id=uuid.UUID(str(tenant_id)),
        contact_id=contact_id,
        status=CallPermissionStatus.GRANTED,
        permanent=True,
    )
    db_session.add(perm)
    await db_session.commit()

    rejected = _calls_webhook(
        {
            "id": wa_id,
            "event": "status",
            "status": "REJECTED",
            "biz_opaque_callback_data": str(call_id),
        }
    )
    resp = _signed_post(client, rejected)
    assert resp.status_code == 200, resp.text

    db_session.expire_all()
    row = (await db_session.execute(select(Call).where(Call.id == call_id))).scalar_one()
    assert row.state is CallState.FAILED
    assert row.outcome == CallOutcomeEnum.NO_ANSWER
    perm_row = (
        (
            await db_session.execute(
                select(CallPermission).where(CallPermission.contact_id == contact_id)
            )
        )
        .scalars()
        .one()
    )
    assert perm_row.unanswered_count == 1, "a rejection feeds Meta's unanswered counter"


def test_unmapped_sender_is_rejected_not_guessed(
    client, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_settings(monkeypatch)
    payload = _calls_webhook({"id": "wacid.X", "event": "status", "status": "RINGING"})
    payload["entry"][0]["changes"][0]["value"]["metadata"]["phone_number_id"] = "not-registered"
    resp = _signed_post(client, payload)
    assert resp.status_code == 200
    assert resp.json()["unmapped"] == 1
    assert resp.json()["calls"] == 0


async def test_permission_reply_webhook_grants_the_contact(
    client, db_session, tenant_id, admin_session, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_settings(monkeypatch)
    contact = Contact(
        tenant_id=uuid.UUID(str(tenant_id)), phone="+491709999999", last_name="ReplyTest"
    )
    db_session.add(contact)
    await _register_test_line(db_session, tenant_id)
    await db_session.commit()
    contact_id = contact.id

    payload = {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "id": "waba-1",
                "changes": [
                    {
                        "field": "messages",
                        "value": {
                            "messaging_product": "whatsapp",
                            "metadata": {
                                "display_phone_number": "4999000111",
                                "phone_number_id": FAKE_PHONE_ID,
                            },
                            "messages": [
                                {
                                    "id": "wamid.PERM",
                                    "from": "491709999999",
                                    "type": "interactive",
                                    "interactive": {
                                        "type": "call_permission_reply",
                                        "call_permission_reply": {
                                            "response": "accept",
                                            "is_permanent": False,
                                            "expiration_timestamp": str(
                                                int((utcnow() + timedelta(days=7)).timestamp())
                                            ),
                                            "response_source": "user_action",
                                        },
                                    },
                                }
                            ],
                        },
                    }
                ],
            }
        ],
    }
    resp = _signed_post(client, payload)
    assert resp.status_code == 200, resp.text
    assert resp.json()["permissions"] == 1

    db_session.expire_all()
    row = (
        (
            await db_session.execute(
                select(CallPermission).where(CallPermission.contact_id == contact_id)
            )
        )
        .scalars()
        .one()
    )
    assert row.status is CallPermissionStatus.GRANTED
    assert not row.permanent
    assert wa_calling.permission_is_valid(row)


async def test_connect_webhook_persists_the_sdp_answer(
    client, db_session, tenant_id, admin_session, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_settings(monkeypatch)
    call_id = uuid.uuid4()
    wa_id = "wacid.ANSWER1"
    await _seed_line_and_call(
        db_session, tenant_id, call_id=call_id, wa_call_id=wa_id, state=CallState.RINGING
    )
    await db_session.commit()

    payload = _calls_webhook(
        {
            "id": wa_id,
            "event": "connect",
            "direction": "business_initiated",
            "session": {"sdp_type": "answer", "sdp": "v=0\r\no=- 1 1 IN IP4 1.2.3.4\r\n"},
            "biz_opaque_callback_data": str(call_id),
        }
    )
    resp = _signed_post(client, payload)
    assert resp.status_code == 200, resp.text

    db_session.expire_all()
    events = (
        (
            await db_session.execute(
                select(CallEvent).where(
                    CallEvent.call_id == call_id, CallEvent.event_type == "wa.sdp.answer"
                )
            )
        )
        .scalars()
        .all()
    )
    assert len(events) == 1, "the answer must land in the durable inbox"
    assert "v=0" in events[0].payload["sdp"]


# --------------------------------------------------------------------------------------
# 5. Dispatch gates
# --------------------------------------------------------------------------------------


async def _force_whatsapp_transport(monkeypatch: pytest.MonkeyPatch) -> None:
    async def whatsapp_kind() -> str:
        return "whatsapp"

    async def ready() -> tuple[bool, str]:
        return True, "WhatsApp calling transport ready"

    monkeypatch.setattr(call_service, "active_transport_kind", whatsapp_kind)
    monkeypatch.setattr(call_service, "transport_ready", ready)


async def test_permission_gate_blocks_without_a_grant(
    db_session, tenant_id, monkeypatch: pytest.MonkeyPatch
) -> None:
    contact = Contact(tenant_id=uuid.UUID(str(tenant_id)), phone="+491701111111")
    db_session.add(contact)
    await db_session.commit()
    await _force_whatsapp_transport(monkeypatch)

    ok, detail = await call_service.wa_permission_gate(
        db_session, uuid.UUID(str(tenant_id)), contact.id
    )
    assert not ok
    assert "permission" in detail


async def test_permission_gate_allows_a_valid_grant(
    db_session, tenant_id, monkeypatch: pytest.MonkeyPatch
) -> None:
    contact = Contact(tenant_id=uuid.UUID(str(tenant_id)), phone="+491702222222")
    db_session.add(contact)
    await db_session.flush()
    db_session.add(
        CallPermission(
            tenant_id=uuid.UUID(str(tenant_id)),
            contact_id=contact.id,
            status=CallPermissionStatus.GRANTED,
            permanent=True,
        )
    )
    await db_session.commit()
    await _force_whatsapp_transport(monkeypatch)

    ok, detail = await call_service.wa_permission_gate(
        db_session, uuid.UUID(str(tenant_id)), contact.id
    )
    assert ok, detail


async def test_manual_dial_is_refused_without_permission(
    client, admin_session, agent_id, monkeypatch: pytest.MonkeyPatch
) -> None:
    """POST /calls/outbound with WhatsApp active and no grant ⇒ no_permission."""
    from app.compliance.engine import BlockReason, ComplianceDecision
    from app.services.call_service import OutboundEvaluation, build_policy

    await _force_whatsapp_transport(monkeypatch)

    # Compliance runs before the permission gate; this test targets the gate, so
    # the (time-of-day dependent) hours check is answered with an allowed verdict.
    async def always_allowed(*_args, **_kwargs):
        return OutboundEvaluation(
            decision=ComplianceDecision(True, BlockReason.NONE, "test allows"),
            e164="+491705555555",
            policy=build_policy(None),
            context={"test": True},
        )

    monkeypatch.setattr(call_service, "evaluate_outbound", always_allowed)

    resp = client.post(
        "/api/v1/calls/outbound",
        headers=admin_session,
        json={
            "to_number": "+491705555555",
            "agent_id": agent_id,
            "acknowledge_test_call": True,
        },
    )
    assert resp.status_code == 202, resp.text
    body = resp.json()
    assert body["accepted"] is False
    assert body["state"] == "no_permission"
    assert body["blocked_reason"] == "wa_call_permission"


async def test_place_whatsapp_call_completes_the_handshake(
    db_session, tenant_id, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Placement: offer → Graph accept → answer inbox → RINGING with a wacid."""
    _configure_settings(monkeypatch)
    posted: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        posted["body"] = json.loads(request.content)
        return httpx.Response(200, json={"id": "wacid.PLACED1"})

    graph = _graph_client(handler)

    call = Call(
        tenant_id=uuid.UUID(str(tenant_id)),
        direction=CallDirection.OUTBOUND,
        state=CallState.INITIALIZING,
        to_number="+491701234567",
    )
    db_session.add(call)
    await db_session.commit()

    async def instant_answer(call_id: uuid.UUID, *, timeout: float, poll: float = 0.5) -> str:
        return "v=0\r\no=- 2 2 IN IP4 5.6.7.8\r\n"

    applied: list[str] = []

    async def fake_deliver(call_id: uuid.UUID, sdp: str) -> bool:
        applied.append(sdp)
        return True

    monkeypatch.setattr(wa_media, "wait_for_answer_from_db", instant_answer)
    monkeypatch.setattr(wa_media, "deliver_answer", fake_deliver)

    try:
        await call_service.place_whatsapp_call(db_session, call, graph_client=graph)
    finally:
        await graph.aclose()
        wa_media.pop_session(call.id)

    assert posted["body"]["action"] == "connect"
    assert call.wa_call_id == "wacid.PLACED1"
    assert call.state is CallState.RINGING, "Graph acceptance means the device is ringing"
    assert applied and applied[0].startswith("v=0"), "the answer must reach the peer connection"


async def test_place_whatsapp_call_fails_honestly_without_an_answer(
    db_session, tenant_id, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No SDP answer in time ⇒ terminate + FAILED, never a fake 'placed' state."""
    _configure_settings(monkeypatch)
    terminated: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if body.get("action") == "terminate":
            terminated.append(body["call_id"])
            return httpx.Response(200, json={"success": True})
        return httpx.Response(200, json={"id": "wacid.TIMEOUT1"})

    graph = _graph_client(handler)

    call = Call(
        tenant_id=uuid.UUID(str(tenant_id)),
        direction=CallDirection.OUTBOUND,
        state=CallState.INITIALIZING,
        to_number="+491701234567",
    )
    db_session.add(call)
    await db_session.commit()

    async def never(call_id: uuid.UUID, *, timeout: float, poll: float = 0.5) -> str:
        raise TimeoutError("no SDP answer recorded within 0.01s")

    monkeypatch.setattr(wa_media, "wait_for_answer_from_db", never)

    try:
        with pytest.raises(wa_calling.WaCallError, match="SDP answer"):
            await call_service.place_whatsapp_call(
                db_session, call, graph_client=graph, answer_timeout=0.01
            )
    finally:
        await graph.aclose()
        wa_media.pop_session(call.id)

    assert terminated == ["wacid.TIMEOUT1"], "an unanswered placement must be terminated"
    assert call.state is CallState.FAILED
    assert "SDP answer" in (call.failure_reason or "")


# --------------------------------------------------------------------------------------
# 6. Media (aiortc) — the offer that starts the whole handshake
# --------------------------------------------------------------------------------------


async def test_aiortc_offer_carries_an_opus_audio_line() -> None:
    if not wa_media.sdp_provider_available():
        pytest.skip("aiortc not installed")
    session = wa_media.AiortcSession(uuid.uuid4())
    try:
        offer = await session.create_offer()
    finally:
        await session.close()
    assert offer.startswith("v=0")
    assert "m=audio" in offer
    assert "opus" in offer, "Meta requires OPUS media"
