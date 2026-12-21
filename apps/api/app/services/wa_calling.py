"""WhatsApp Business Calling: the Graph client, readiness probes and permissions.

This module is the app's whole surface area against Meta's *official* outbound
calling API (``POST /<PHONE_NUMBER_ID>/calls`` with ``action: connect`` and an
SDP offer). The contract is documented in ``docs/WHATSAPP_OUTBOUND.md``; the
prerequisites that can fail are probed here rather than assumed:

* token + phone number id + app secret + verify token configured;
* the business number's country is on Meta's business-initiated list
  (US/CA/EG/VN/NG are excluded — an unset country blocks dispatch, because
  unknown policy must never be assumed callable);
* an SDP provider (WebRTC stack) is available for the media offer;
* the conversation loop is attached (the voice worker registers it) — a call
  that rings but cannot talk is never placed.

Nothing in this module invents a call: every placement goes to Graph, every
failure maps to a typed error, and permission state mirrors Meta's webhooks.
"""

from __future__ import annotations

import datetime as dt
import uuid
from dataclasses import dataclass
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.logging import get_logger
from app.db.types import utcnow
from app.models.contact import CallPermission, CallPermissionStatus

logger = get_logger(__name__)

#: Meta's documented exclusion list for business-initiated calling. The check is
#: against the *business* number's country; the callee may be anywhere Cloud API
#: is available. (Turkey appears in some older partner docs — verify at launch,
#: recorded in docs/WHATSAPP_OUTBOUND.md.)
BIC_EXCLUDED_COUNTRIES = frozenset({"US", "CA", "EG", "VN", "NG"})

#: Temporary grants last 7 calendar days (Meta: 168 hours).
TEMPORARY_GRANT_DAYS = 7

#: Request throttle: at most 1 in 24h and 2 in 7 rolling days per user.
REQUEST_WINDOW_HOURS = 24
REQUEST_WINDOW_DAYS = 7
REQUEST_MAX_24H = 1
REQUEST_MAX_7D = 2

#: ``biz_opaque_callback_data`` is capped at 512 chars by Meta; we send the call
#: UUID so webhooks can correlate without a lookup table.
CALLBACK_DATA_MAX = 512


class WaCallError(Exception):
    """Any Graph calling failure. ``code`` is Meta's error code when present."""

    def __init__(self, message: str, *, code: int | None = None, retryable: bool = False):
        super().__init__(message)
        self.code = code
        self.retryable = retryable


class NoCallPermission(WaCallError):
    """Meta 138006 — the user has not granted call permission."""

    def __init__(self, message: str = "Meta error 138006: no call permission"):
        super().__init__(message, code=138006)


class CountryNotSupported(WaCallError):
    """Meta 138013 — business-initiated calling unavailable for this number."""

    def __init__(self, message: str = "Meta error 138013: business-initiated calling unavailable"):
        super().__init__(message, code=138013)


# --------------------------------------------------------------------------------------
# Readiness
# --------------------------------------------------------------------------------------


def is_configured() -> bool:
    """Credentials present (does not prove they work — see ``readiness``)."""
    return bool(settings.whatsapp_token and settings.whatsapp_phone_number_id)


def account_readiness() -> tuple[bool, str]:
    """Ordered prerequisite probe: the *first* missing thing is the answer.

    Deliberately does not touch the network — a probe that needs the live Graph
    API would turn every dashboard render into an outbound request.
    """
    from app.services import wa_media

    missing: list[str] = []
    if not settings.whatsapp_token:
        missing.append("WHATSAPP_TOKEN")
    if not settings.whatsapp_phone_number_id:
        missing.append("WHATSAPP_PHONE_NUMBER_ID")
    if not settings.whatsapp_app_secret:
        missing.append("WHATSAPP_APP_SECRET (webhook signature verification)")
    if not settings.whatsapp_verify_token:
        missing.append("WHATSAPP_VERIFY_TOKEN (webhook challenge)")
    if missing:
        return False, (
            "WhatsApp Business Calling is not connected: set " + ", ".join(missing)
        )

    country = (settings.whatsapp_business_country or "").strip().upper()
    if not country:
        return False, (
            "WHATSAPP_BUSINESS_COUNTRY is not set — the business number's country "
            "decides whether Meta allows outbound calls; unknown policy is never "
            "assumed callable"
        )
    if country in BIC_EXCLUDED_COUNTRIES:
        return False, (
            f"Meta does not allow business-initiated calls from +{country} numbers "
            "(US/CA/EG/VN/NG excluded); inbound calls still work"
        )

    if not wa_media.sdp_provider_available():
        return False, (
            "WebRTC SDP provider unavailable — install aiortc (it provides the "
            "offer/answer media path for Graph calling)"
        )
    return True, "WhatsApp Business Calling account prerequisites are configured"


def conversation_ready() -> tuple[bool, str]:
    """The agent conversation loop must be attached before anything rings.

    The voice worker registers the handler (``wa_media.register_conversation``);
    without it a placed call would ring a real person into silence, which is
    exactly the kind of pretend-success this system must never produce.
    """
    from app.services import wa_media

    if wa_media.conversation_handler() is None:
        return False, (
            "voice worker conversation loop is not attached — a call would ring "
            "without an agent, so dispatch stays deferred (Phase B voice worker)"
        )
    return True, "conversation loop attached"


async def transport_readiness() -> tuple[bool, str]:
    """Full gate for placing a real WhatsApp call: account + media + loop."""
    ok, detail = account_readiness()
    if not ok:
        return False, detail
    ok, detail = conversation_ready()
    if not ok:
        return False, detail
    return True, "WhatsApp calling transport ready"


# --------------------------------------------------------------------------------------
# Graph client
# --------------------------------------------------------------------------------------


def _graph_base() -> str:
    version = (settings.whatsapp_graph_version or "v23.0").strip().strip("/")
    return f"https://graph.facebook.com/{version}"


def _digits(phone: str) -> str:
    """Meta wants the callee without ``+`` or formatting."""
    return "".join(ch for ch in phone if ch.isdigit())


@dataclass
class PlaceCallResult:
    call_id: str  # wacid.… from Meta
    raw: dict[str, Any]


async def _post(
    path: str,
    payload: dict[str, Any],
    *,
    client: httpx.AsyncClient | None = None,
    timeout: float = 15.0,
) -> dict[str, Any]:
    if not settings.whatsapp_token:
        raise WaCallError("WHATSAPP_TOKEN is not configured")
    url = f"{_graph_base()}/{path.lstrip('/')}"
    headers = {
        "Authorization": f"Bearer {settings.whatsapp_token}",
        "Content-Type": "application/json",
    }
    owns_client = client is None
    client = client or httpx.AsyncClient(timeout=timeout)
    try:
        resp = await client.post(url, json=payload, headers=headers, timeout=timeout)
    except httpx.HTTPError as exc:
        raise WaCallError(f"Graph API unreachable: {exc}", retryable=True) from exc
    finally:
        if owns_client:
            await client.aclose()

    if resp.status_code >= 400:
        _raise_graph_error(resp)
    data = resp.json()
    if isinstance(data, dict) and data.get("error"):
        err = data["error"] or {}
        raise WaCallError(
            str(err.get("message", "Graph API error")),
            code=err.get("code"),
            retryable=False,
        )
    return data


def _raise_graph_error(resp: httpx.Response) -> None:
    try:
        body = resp.json()
    except Exception:
        body = {}
    err = (body or {}).get("error") or {}
    code = err.get("code")
    message = str(err.get("message") or resp.text[:400])
    if code == 138006:
        raise NoCallPermission(message)
    if code == 138013:
        raise CountryNotSupported(message)
    raise WaCallError(
        f"Graph API {resp.status_code}: {message}",
        code=code if isinstance(code, int) else None,
        retryable=resp.status_code >= 500,
    )


async def place_outbound_call(
    *,
    to: str,
    sdp_offer: str,
    callback_data: str,
    client: httpx.AsyncClient | None = None,
) -> PlaceCallResult:
    """Business-initiated call: ``POST /<id>/calls`` with ``action: connect``.

    ``callback_data`` (≤512 chars) is echoed back on the connect/status/terminate
    webhooks — we always send the call row's UUID.
    """
    if len(callback_data) > CALLBACK_DATA_MAX:
        raise WaCallError("callback data exceeds Meta's 512-character limit")
    payload = {
        "messaging_product": "whatsapp",
        "to": _digits(to),
        "action": "connect",
        "session": {"sdp_type": "offer", "sdp": sdp_offer},
        "biz_opaque_callback_data": callback_data,
    }
    data = await _post(f"{settings.whatsapp_phone_number_id}/calls", payload, client=client)
    call_id = str(data.get("id") or "")
    if not call_id:
        raise WaCallError("Graph accepted the call but returned no id")
    return PlaceCallResult(call_id=call_id, raw=data)


async def terminate_outbound_call(
    *, call_id: str, client: httpx.AsyncClient | None = None
) -> dict[str, Any]:
    """Meta requires an explicit terminate for pricing accuracy even after RTCP BYE."""
    payload = {
        "messaging_product": "whatsapp",
        "call_id": call_id,
        "action": "terminate",
    }
    return await _post(f"{settings.whatsapp_phone_number_id}/calls", payload, client=client)


async def request_call_permission(
    *,
    to: str,
    body_text: str,
    client: httpx.AsyncClient | None = None,
) -> str:
    """Send the free-form interactive call-permission request (service window).

    Outside an open customer-service window Meta requires an approved template —
    the API error is surfaced verbatim so the operator knows to switch approach.
    Returns the sent message id (WAMID).
    """
    payload = {
        "messaging_product": "whatsapp",
        "recipient_type": "individual",
        "to": _digits(to),
        "type": "interactive",
        "interactive": {
            "type": "call_permission_request",
            "action": {"name": "call_permission_request"},
            "body": {"text": body_text[:1024]},
        },
    }
    data = await _post(f"{settings.whatsapp_phone_number_id}/messages", payload, client=client)
    return str(data.get("messages", [{}])[0].get("id") or "")


# --------------------------------------------------------------------------------------
# Permission state machine (mirrors Meta's call_permission_reply webhooks)
# --------------------------------------------------------------------------------------


async def get_permission(
    db: AsyncSession, *, tenant_id: uuid.UUID, contact_id: uuid.UUID
) -> CallPermission | None:
    return (
        (
            await db.execute(
                select(CallPermission).where(
                    CallPermission.tenant_id == tenant_id,
                    CallPermission.contact_id == contact_id,
                )
            )
        )
        .scalars()
        .one_or_none()
    )


async def get_or_create_permission(
    db: AsyncSession, *, tenant_id: uuid.UUID, contact_id: uuid.UUID
) -> CallPermission:
    existing = await get_permission(db, tenant_id=tenant_id, contact_id=contact_id)
    if existing is not None:
        return existing
    row = CallPermission(
        tenant_id=tenant_id,
        contact_id=contact_id,
        status=CallPermissionStatus.PENDING,
    )
    db.add(row)
    await db.flush()
    return row


def permission_is_valid(permission: CallPermission | None, *, now: dt.datetime | None = None) -> bool:
    """True when Meta would accept a call right now (138006 would not fire)."""
    if permission is None or permission.status is not CallPermissionStatus.GRANTED:
        return False
    if permission.permanent:
        return True
    if permission.expires_at is None:
        return False
    return (now or utcnow()) < permission.expires_at


def apply_permission_reply(
    permission: CallPermission,
    *,
    response: str,
    is_permanent: bool = False,
    expiration_timestamp: int | str | None = None,
    source: str = "user_action",
    now: dt.datetime | None = None,
) -> None:
    """Fold a ``call_permission_reply`` webhook into the row (idempotent)."""
    now = now or utcnow()
    if response == "accept":
        permission.status = CallPermissionStatus.GRANTED
        permission.granted_at = now
        permission.permanent = bool(is_permanent)
        permission.source = source
        permission.unanswered_count = 0
        permission.last_error = None
        if is_permanent:
            permission.expires_at = None
        else:
            expiry = _parse_expiration(expiration_timestamp)
            # Meta omits nothing on temporary accepts; if the field is missing we
            # fall back to the documented 7-day window rather than granting forever.
            permission.expires_at = expiry or (
                now + dt.timedelta(days=TEMPORARY_GRANT_DAYS)
            )
    elif response == "reject":
        # Auto-revocation after 4 unanswered calls arrives as reject/automatic —
        # distinguish it from a user's decline for reporting.
        permission.status = (
            CallPermissionStatus.REVOKED
            if source == "automatic"
            else CallPermissionStatus.REJECTED
        )
        permission.permanent = False
        permission.expires_at = None
        permission.source = source


def _parse_expiration(value: int | str | None) -> dt.datetime | None:
    if value in (None, ""):
        return None
    try:
        epoch = int(value)
    except (TypeError, ValueError):
        return None
    return dt.datetime.fromtimestamp(epoch, tz=dt.UTC)


def can_request_permission(
    permission: CallPermission | None, *, now: dt.datetime | None = None
) -> tuple[bool, str]:
    """Meta throttle: 1 request / 24h and 2 / 7 rolling days per user."""
    if permission is None:
        return True, ""
    now = now or utcnow()
    # Rolling 24h window uses the stored timestamp (calendar-day arithmetic
    # would let a 23:00 request be repeated at 01:00 — Meta's rule is rolling).
    if permission.request_sent_at is not None:
        sent = permission.request_sent_at
        if sent.tzinfo is None:
            sent = sent.replace(tzinfo=dt.UTC)
        if now - sent < dt.timedelta(hours=REQUEST_WINDOW_HOURS):
            return False, "a permission request was already sent in the last 24 hours"
    dates = [d for d in (permission.request_dates or []) if isinstance(d, str) and d]
    cutoff_day = (now - dt.timedelta(days=REQUEST_WINDOW_DAYS)).date().isoformat()
    recent = [d for d in dates if d >= cutoff_day]
    if len(recent) >= REQUEST_MAX_7D:
        return False, "the 2-requests-per-7-days limit has been reached"
    return True, ""


def record_request_sent(permission: CallPermission, *, now: dt.datetime | None = None) -> None:
    now = now or utcnow()
    dates = [d for d in (permission.request_dates or []) if isinstance(d, str)]
    dates.append(now.date().isoformat())
    permission.request_dates = sorted(set(dates))[-REQUEST_MAX_7D * 2 :]
    permission.request_sent_at = now
    permission.status = (
        CallPermissionStatus.PENDING
        if permission.status is CallPermissionStatus.REJECTED
        else permission.status
    )


def record_unanswered_call(permission: CallPermission) -> None:
    """Consecutive unanswered BIC calls: 2 ⇒ user prompted, 4 ⇒ Meta revokes.

    We count locally so dispatch can stop before Meta does; the authoritative
    auto-revocation still arrives as a reject/automatic webhook.
    """
    permission.unanswered_count = (permission.unanswered_count or 0) + 1
    if permission.unanswered_count >= 4:
        permission.status = CallPermissionStatus.REVOKED
        permission.permanent = False
        permission.expires_at = None
