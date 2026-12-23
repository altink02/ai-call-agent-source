"""WhatsApp Cloud API inbound webhook: verification, signatures, calling events.

This is the receiving half of outbound calling. Meta delivers three calling
events here (plus permission replies on the messaging channel):

* **connect** (business-initiated) — carries the SDP **answer** for a call we
  placed; persisted to the durable inbox, applied to the local peer connection
  when this process owns it.
* **status** — RINGING / ACCEPTED / REJECTED; advances the ``Call`` state
  machine and fires the conversation loop on ACCEPTED.
* **terminate** — final state + duration; idempotent, resets the permission's
  unanswered counter when the call was answered.

Safety rules (spec §12): raw-body HMAC signature verification, bounded bodies,
strict ``phone_number_id`` → tenant mapping (unmapped senders are rejected,
never guessed), forward-only state transitions so Meta's retries are harmless,
and prompt 200s — every response is acknowledged before any slow work (there is
none: handlers are DB-only).
"""

from __future__ import annotations

import hashlib
import hmac
import uuid

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, PlainTextResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import DbSession
from app.core.config import settings
from app.core.logging import get_logger
from app.db.types import utcnow
from app.models.call import Call, CallEvent, CallOutcomeEnum, CallState
from app.models.contact import CallPermission, Contact
from app.models.integration import IntegrationConfig
from app.models.telephony import PhoneNumber
from app.schemas.whatsapp import WaWebhookPayload
from app.services import channel_config, wa_calling, wa_media

logger = get_logger(__name__)

router = APIRouter(prefix="/whatsapp", tags=["whatsapp"])

#: Meta retries non-2xx; keep the bound generous but finite (spec: bounded payloads).
MAX_BODY_BYTES = 1_000_000


# --------------------------------------------------------------------------------------
# Verification challenge + signature
# --------------------------------------------------------------------------------------


@router.get("/webhook", response_model=None)
async def verify_webhook(request: Request, db: DbSession):
    """GET verification challenge from Meta's webhook configuration.

    Evidence rule (V2 finding C): ``webhook_state`` becomes ``verified`` ONLY
    here, and only when this challenge presented a token that matches the
    organisation's saved verify token — that match *is* Meta proving control
    of the callback URL. Registration alone leaves the state at
    ``awaiting_verification``; a failed attempt leaves ``failed`` until a
    later attempt or a successful challenge overwrites it. Nothing else can
    set ``verified``.
    """
    params = request.query_params
    mode = params.get("hub.mode")
    token = params.get("hub.verify_token")
    challenge = params.get("hub.challenge")
    if mode != "subscribe" or not challenge:
        return JSONResponse({"error": "invalid verification request"}, status_code=400)

    matched_row: IntegrationConfig | None = None
    if token:
        rows = (
            (
                await db.execute(
                    select(IntegrationConfig).where(
                        IntegrationConfig.name == channel_config.WHATSAPP_CONFIG_NAME,
                        IntegrationConfig.deleted_at.is_(None),
                    )
                )
            )
            .scalars()
            .all()
        )
        from app.core.crypto import decrypt_secret

        for row in rows:
            saved = decrypt_secret((row.config or {}).get("verify_token_enc"))
            if saved and saved == token:
                matched_row = row
                break

    if matched_row is None:
        expected = settings.whatsapp_verify_token
        if not expected or token != expected:
            logger.warning("webhook verify token mismatch")
            return JSONResponse({"error": "verify token mismatch"}, status_code=403)
    else:
        cfg = dict(matched_row.config or {})
        cfg["webhook_state"] = "verified"
        cfg["webhook_detail"] = (
            f"verify challenge answered for tenant {matched_row.tenant_id} "
            f"(token matched saved verify token)"
        )
        matched_row.config = cfg
        await db.commit()
        logger.info(
            "whatsapp webhook verified by Meta challenge",
            extra={"tenant_id": str(matched_row.tenant_id)},
        )
    return PlainTextResponse(challenge)


def _signature_valid(raw: bytes, header: str | None) -> bool:
    """X-Hub-Signature-256 = 'sha256=' + HMAC(app_secret, raw_body)."""
    secret = settings.whatsapp_app_secret
    if not secret or not header or not header.startswith("sha256="):
        return False
    expected = hmac.new(secret.encode("utf-8"), raw, hashlib.sha256).hexdigest()
    return hmac.compare_digest(f"sha256={expected}", header)


# --------------------------------------------------------------------------------------
# Tenant mapping + helpers
# --------------------------------------------------------------------------------------


async def _tenant_for(db: AsyncSession, phone_number_id: str | None) -> uuid.UUID | None:
    """Strict sender mapping: an unknown ``phone_number_id`` is never guessed."""
    if not phone_number_id:
        return None
    row = (
        (
            await db.execute(
                select(PhoneNumber).where(
                    PhoneNumber.wa_phone_number_id == phone_number_id,
                    PhoneNumber.deleted_at.is_(None),
                )
            )
        )
        .scalars()
        .first()
    )
    return row.tenant_id if row is not None else None


def _digits(phone: str | None) -> str:
    return "".join(ch for ch in (phone or "") if ch.isdigit())


async def _call_for_event(
    db: AsyncSession, tenant_id: uuid.UUID, call_obj
) -> Call | None:
    """Correlate a webhook call object to our ``Call`` row.

    Preference order: the echoed ``biz_opaque_callback_data`` (our UUID — exact),
    then the Meta ``wacid`` id stored at placement time.
    """
    callback = (call_obj.biz_opaque_callback_data or "").strip()
    if callback:
        try:
            call_uuid = uuid.UUID(callback)
        except ValueError:
            call_uuid = None
        if call_uuid is not None:
            row = (
                (
                    await db.execute(
                        select(Call).where(
                            Call.id == call_uuid, Call.tenant_id == tenant_id
                        )
                    )
                )
                .scalars()
                .one_or_none()
            )
            if row is not None:
                return row
    if call_obj.id:
        row = (
            (
                await db.execute(
                    select(Call).where(
                        Call.wa_call_id == call_obj.id, Call.tenant_id == tenant_id
                    )
                )
            )
            .scalars()
            .first()
        )
        if row is not None:
            return row
    return None


async def _record_event(
    db: AsyncSession, call: Call, event_type: str, payload: dict
) -> None:
    db.add(
        CallEvent(
            call_id=call.id,
            tenant_id=call.tenant_id,
            event_type=event_type,
            offset_ms=0,
            payload=payload,
        )
    )


# --------------------------------------------------------------------------------------
# Event handlers
# --------------------------------------------------------------------------------------


async def _handle_connect(db: AsyncSession, tenant_id: uuid.UUID, call_obj) -> None:
    """BIC connect = the SDP answer for a call we placed."""
    sdp = ((call_obj.session or {}).get("sdp") or "") if call_obj.session else ""
    call = await _call_for_event(db, tenant_id, call_obj)
    if call is None:
        # UIC (user-initiated) connects carry an offer and no callback data —
        # inbound call establishment is a separate path; acknowledge and log.
        logger.info(
            "whatsapp connect with no matching outbound call",
            extra={"wa_id": call_obj.id, "direction": call_obj.direction},
        )
        return
    if call.state in (CallState.COMPLETED, CallState.FAILED):
        return  # late connect after terminal — ignore
    await _record_event(
        db,
        call,
        "wa.sdp.answer",
        {"sdp": sdp, "wa_call_id": call_obj.id, "callback": call_obj.biz_opaque_callback_data},
    )
    if call.wa_call_id is None and call_obj.id:
        call.wa_call_id = call_obj.id
    delivered = await wa_media.deliver_answer(call.id, sdp)
    logger.info(
        "whatsapp call connect",
        extra={"call": str(call.id), "local_session": delivered, "sdp_bytes": len(sdp)},
    )


async def _handle_status(db: AsyncSession, tenant_id: uuid.UUID, call_obj) -> None:
    status = (call_obj.status or "").upper()
    call = await _call_for_event(db, tenant_id, call_obj)
    if call is None:
        logger.warning("status webhook for unknown call", extra={"wa_id": call_obj.id})
        return
    if call.state in (CallState.COMPLETED, CallState.FAILED):
        return  # forward-only
    await _record_event(db, call, f"wa.status.{status.lower()}", {"wa_call_id": call_obj.id})

    if status == "RINGING":
        call.state = CallState.RINGING
        if call.started_at is None:
            call.started_at = utcnow()
    elif status == "ACCEPTED":
        call.state = CallState.ACTIVE
        if call.answered_at is None:
            call.answered_at = utcnow()
        # Fire the agent conversation loop — only where the media session lives.
        handler = wa_media.conversation_handler()
        session = wa_media.get_session(call.id)
        if handler is not None and session is not None:
            import asyncio

            asyncio.get_running_loop().create_task(_run_conversation(handler, call.id, session))
        elif handler is None:
            logger.warning(
                "call accepted but no conversation handler attached",
                extra={"call": str(call.id)},
            )
        else:
            logger.info(
                "call accepted; session lives in another process",
                extra={"call": str(call.id)},
            )
    elif status == "REJECTED":
        call.state = CallState.FAILED
        call.outcome = CallOutcomeEnum.NO_ANSWER
        call.failure_reason = "user rejected the WhatsApp call"
        call.ended_at = utcnow()
        call.success = False
        if call.contact_id is not None:
            perm = (
                (
                    await db.execute(
                        select(CallPermission).where(
                            CallPermission.contact_id == call.contact_id,
                            CallPermission.tenant_id == tenant_id,
                        )
                    )
                )
                .scalars()
                .one_or_none()
            )
            if perm is not None:
                wa_calling.record_unanswered_call(perm)


async def _run_conversation(handler, call_id: uuid.UUID, session) -> None:
    try:
        await handler(call_id, session)
    except Exception:
        logger.exception("conversation loop failed", extra={"call": str(call_id)})


async def _handle_terminate(db: AsyncSession, tenant_id: uuid.UUID, call_obj) -> None:
    call = await _call_for_event(db, tenant_id, call_obj)
    if call is None:
        logger.warning("terminate webhook for unknown call", extra={"wa_id": call_obj.id})
        return
    if call.state in (CallState.COMPLETED, CallState.FAILED):
        return  # Meta retries; the first terminate already finalised
    await _record_event(
        db,
        call,
        "wa.terminate",
        {
            "wa_call_id": call_obj.id,
            "start_time": call_obj.start_time,
            "end_time": call_obj.end_time,
            "callback": call_obj.biz_opaque_callback_data,
        },
    )

    answered = call.answered_at is not None
    now = utcnow()
    call.ended_at = now
    duration = _duration_seconds(call_obj)
    if duration is not None:
        call.duration_seconds = duration
    elif answered and call.answered_at is not None:
        call.duration_seconds = max(0, int((now - call.answered_at).total_seconds()))

    if answered:
        call.state = CallState.COMPLETED
        # Outcome attribution belongs to the conversation loop; a connected call
        # without it stays outcome=None with a disposition — never a fake success.
        call.disposition = call.disposition or "connected"
        if call.contact_id is not None:
            perm = (
                (
                    await db.execute(
                        select(CallPermission).where(
                            CallPermission.contact_id == call.contact_id,
                            CallPermission.tenant_id == tenant_id,
                        )
                    )
                )
                .scalars()
                .one_or_none()
            )
            if perm is not None:
                # A connected call resets Meta's consecutive-unanswered counter.
                perm.unanswered_count = 0
    else:
        call.state = CallState.FAILED
        call.outcome = CallOutcomeEnum.NO_ANSWER
        call.failure_reason = call.failure_reason or "call ended before it was answered"
        call.success = False
        if call.contact_id is not None:
            perm = (
                (
                    await db.execute(
                        select(CallPermission).where(
                            CallPermission.contact_id == call.contact_id,
                            CallPermission.tenant_id == tenant_id,
                        )
                    )
                )
                .scalars()
                .one_or_none()
            )
            if perm is not None:
                wa_calling.record_unanswered_call(perm)

    # Campaign row bookkeeping: the durable queue must reflect the outcome.
    if call.campaign_id is not None and call.contact_id is not None:
        from app.models.campaign import CampaignContact, ContactState

        row = (
            (
                await db.execute(
                    select(CampaignContact).where(
                        CampaignContact.campaign_id == call.campaign_id,
                        CampaignContact.contact_id == call.contact_id,
                    )
                )
            )
            .scalars()
            .one_or_none()
        )
        if row is not None and row.state is ContactState.ATTEMPTING:
            row.state = ContactState.COMPLETED if answered else ContactState.FAILED
            row.skip_reason = None if answered else (call.failure_reason or "not answered")

    session = wa_media.pop_session(call.id)
    if session is not None:
        await session.close()


def _duration_seconds(call_obj) -> int | None:
    try:
        if call_obj.start_time and call_obj.end_time:
            return max(0, int(call_obj.end_time) - int(call_obj.start_time))
    except (TypeError, ValueError):
        return None
    return None


async def _handle_permission_reply(
    db: AsyncSession, tenant_id: uuid.UUID, message
) -> None:
    reply = message.interactive.call_permission_reply if message.interactive else None
    if reply is None:
        return
    phone = _digits(message.from_)
    if not phone:
        return
    contact = (
        (
            await db.execute(
                select(Contact).where(
                    Contact.tenant_id == tenant_id,
                    Contact.phone.like(f"%{phone[-9:]}"),
                    Contact.deleted_at.is_(None),
                )
            )
        )
        .scalars()
        .first()
    )
    if contact is None:
        logger.info("permission reply for unknown contact", extra={"phone_tail": phone[-9:]})
        return
    perm = await wa_calling.get_or_create_permission(
        db, tenant_id=tenant_id, contact_id=contact.id
    )
    wa_calling.apply_permission_reply(
        perm,
        response=(reply.response or "").lower(),
        is_permanent=bool(reply.is_permanent),
        expiration_timestamp=reply.expiration_timestamp,
        source=reply.response_source or "user_action",
    )
    logger.info(
        "call permission reply folded in",
        extra={
            "contact": str(contact.id),
            "status": perm.status.value,
            "permanent": perm.permanent,
            "source": perm.source,
        },
    )


# --------------------------------------------------------------------------------------
# POST entry point
# --------------------------------------------------------------------------------------


@router.post("/webhook")
async def receive_webhook(request: Request, db: DbSession) -> JSONResponse:
    raw = await request.body()
    if len(raw) > MAX_BODY_BYTES:
        return JSONResponse({"error": "payload too large"}, status_code=413)
    if not _signature_valid(raw, request.headers.get("x-hub-signature-256")):
        logger.warning("webhook signature rejected")
        return JSONResponse({"error": "invalid signature"}, status_code=401)

    try:
        payload = WaWebhookPayload.model_validate_json(raw)
    except Exception as exc:
        logger.warning("webhook body did not parse", extra={"error": str(exc)})
        return JSONResponse({"error": "invalid payload"}, status_code=400)

    handled = {"calls": 0, "permissions": 0, "unmapped": 0}
    for entry in payload.entry:
        for change in entry.changes:
            value = change.value
            if value is None:
                continue
            tenant_id = await _tenant_for(db, value.metadata.phone_number_id if value.metadata else None)
            if tenant_id is None:
                handled["unmapped"] += 1
                logger.warning(
                    "webhook from unregistered phone_number_id — rejected",
                    extra={"phone_number_id": value.metadata.phone_number_id if value.metadata else None},
                )
                continue
            # Explicit inbound gate (Settings → Channels → WhatsApp): a saved row's
            # flag decides; acknowledged and ignored when disabled (never a 5xx —
            # Meta would retry forever).
            from app.services.channel_config import inbound_allowed

            if not await inbound_allowed(db, tenant_id):
                handled["unmapped"] += 1
                logger.info(
                    "webhook acknowledged but inbound is disabled for this tenant",
                    extra={"tenant_id": str(tenant_id)},
                )
                continue
            for call_obj in value.calls:
                event = (call_obj.event or "").lower()
                if event == "connect":
                    await _handle_connect(db, tenant_id, call_obj)
                elif event == "status" or call_obj.status in (
                    "RINGING",
                    "ACCEPTED",
                    "REJECTED",
                ):
                    await _handle_status(db, tenant_id, call_obj)
                elif event == "terminate":
                    await _handle_terminate(db, tenant_id, call_obj)
                else:
                    logger.info("unhandled call event", extra={"event": event})
                handled["calls"] += 1
            for message in value.messages:
                if (
                    message.interactive is not None
                    and message.interactive.type == "call_permission_reply"
                ):
                    await _handle_permission_reply(db, tenant_id, message)
                    handled["permissions"] += 1

    await db.commit()
    return JSONResponse({"ok": True, **handled})


__all__ = ["router"]
