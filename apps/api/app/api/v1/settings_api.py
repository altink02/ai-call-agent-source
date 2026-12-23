"""Owner settings APIs: Business & Privacy, and Channels → WhatsApp (V2 §11).

WhatsApp endpoints are deliberately split into separate actions:

* ``PUT``  — save configuration (secrets encrypted, never echoed back);
* ``POST …/test`` — NON-MUTATING connection check (Graph ``GET`` of the phone
  number object; it never sends a message, never requests call permission and
  never enables billing);
* ``POST …/webhook`` — explicit webhook registration (separate, user-triggered);
* inbound behaviour is a stored flag the webhook receiver honours.

Live-test calling stays EXTERNAL_BLOCKED until the owner supplies eligible
credentials — no endpoint here can claim a call worked.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx
from fastapi import APIRouter
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.api.deps import DbSession, TenantPrincipal
from app.core.errors import BadRequest, Conflict, Forbidden, NotFound
from app.core.logging import get_logger
from app.models.agent import Agent, AgentStatus
from app.models.integration import IntegrationConfig, IntegrationKind
from app.models.telephony import PhoneNumber
from app.models.tenant import Tenant
from app.services import channel_config
from app.services.channel_config import ChannelOwnershipConflict

logger = get_logger(__name__)

router = APIRouter(prefix="/settings", tags=["settings"])


# --------------------------------------------------------------------------------------
# Business & Timezone + Privacy & Storage
# --------------------------------------------------------------------------------------


class BusinessSettings(BaseModel):
    tenant_id: uuid.UUID
    name: str
    timezone: str
    default_locale: str
    recording_enabled: bool
    recording_retention_days: int
    transcript_retention_days: int
    disclosure_required: bool
    pii_redaction_enabled: bool
    #: Availability configuration evaluated in the tenant timezone by
    #: app.services.appointments — keys mon..sun, open/close "HH:MM".
    business_hours: dict[str, Any] = Field(default_factory=dict)
    holidays: list[str] = Field(default_factory=list)


class BusinessPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    timezone: str | None = Field(default=None, max_length=64)
    default_locale: str | None = Field(default=None, pattern="^(en|de|sq)$")
    business_hours: dict[str, Any] | None = None
    holidays: list[str] | None = None
    recording_enabled: bool | None = None
    recording_retention_days: int | None = Field(default=None, ge=0, le=3650)
    transcript_retention_days: int | None = Field(default=None, ge=1, le=3650)
    disclosure_required: bool | None = None
    pii_redaction_enabled: bool | None = None


def _business(row: Tenant) -> BusinessSettings:
    return BusinessSettings(
        tenant_id=row.id,
        name=row.name,
        timezone=row.timezone,
        default_locale=row.default_locale,
        recording_enabled=row.recording_enabled,
        recording_retention_days=row.recording_retention_days,
        transcript_retention_days=row.transcript_retention_days,
        disclosure_required=row.disclosure_required,
        pii_redaction_enabled=row.pii_redaction_enabled,
        business_hours=dict((row.settings or {}).get("business_hours") or {}),
        holidays=[str(h) for h in ((row.settings or {}).get("holidays") or [])],
    )


@router.get("/business", response_model=BusinessSettings)
async def get_business(principal: TenantPrincipal, db: DbSession) -> BusinessSettings:
    if not principal.can("tenant:read"):
        raise Forbidden("missing permission tenant:read")
    row = (
        await db.execute(select(Tenant).where(Tenant.id == principal.tenant_id))
    ).scalar_one_or_none()
    if row is None:
        raise NotFound("tenant not found")
    return _business(row)


@router.patch("/business", response_model=BusinessSettings)
async def patch_business(
    payload: BusinessPatch,
    principal: TenantPrincipal,
    db: DbSession,
) -> BusinessSettings:
    if not principal.can("tenant:write"):
        raise Forbidden("missing permission tenant:write")
    row = (
        await db.execute(select(Tenant).where(Tenant.id == principal.tenant_id))
    ).scalar_one_or_none()
    if row is None:
        raise NotFound("tenant not found")

    data = payload.model_dump(exclude_unset=True)
    if "timezone" in data:
        try:
            ZoneInfo(str(data["timezone"]))
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise BadRequest(f"unknown timezone: {data['timezone']}") from exc
    # Availability config lives in the tenant's settings JSON (no migration):
    # validate the shape hard so a typo cannot silently disable booking.
    if "business_hours" in data and data["business_hours"] is not None:
        data["business_hours"] = _validate_business_hours(data["business_hours"])
    if "holidays" in data and data["holidays"] is not None:
        data["holidays"] = _validate_holidays(data["holidays"])
    if "recording_retention_days" in data and data["recording_retention_days"] == 0:
        # 0 would mean "keep forever" — refuse rather than silently invent a policy.
        raise BadRequest(
            "recording_retention_days must be between 1 and 3650 (0 is not a valid retention policy)"
        )
    settings_json_keys = {"business_hours", "holidays"}
    settings_json = dict(row.settings or {})
    for key, value in data.items():
        if key in settings_json_keys:
            settings_json[key] = value
        else:
            setattr(row, key, value)
    row.settings = settings_json
    await db.commit()
    await db.refresh(row)
    return _business(row)


_WEEKDAY_KEYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


def _validate_business_hours(value: Any) -> dict[str, Any]:
    from datetime import time as _time

    if not isinstance(value, dict):
        raise BadRequest("business_hours must be an object keyed by mon..sun")
    cleaned: dict[str, Any] = {}
    for key, window in value.items():
        if key not in _WEEKDAY_KEYS:
            raise BadRequest(f"unknown business_hours key {key!r} (use mon..sun)")
        if window is None:
            continue  # null = closed that day
        if not isinstance(window, dict):
            raise BadRequest(f"business_hours.{key} must be {{'open': 'HH:MM', 'close': 'HH:MM'}}")
        parsed: dict[str, str] = {}
        for edge in ("open", "close"):
            raw = window.get(edge)
            if not isinstance(raw, str) or ":" not in raw:
                raise BadRequest(f"business_hours.{key}.{edge} must be HH:MM")
            try:
                hh, mm = raw.split(":", 1)
                _time(int(hh), int(mm))
            except ValueError as exc:
                raise BadRequest(f"business_hours.{key}.{edge} must be HH:MM") from exc
            parsed[edge] = f"{int(hh):02d}:{int(mm):02d}"
        if parsed["close"] <= parsed["open"]:
            raise BadRequest(f"business_hours.{key}: close must be after open")
        cleaned[key] = parsed
    return cleaned


def _validate_holidays(value: Any) -> list[str]:
    from datetime import date as _date

    if not isinstance(value, list):
        raise BadRequest("holidays must be a list of ISO dates (YYYY-MM-DD)")
    out: list[str] = []
    for item in value:
        try:
            out.append(_date.fromisoformat(str(item)[:10]).isoformat())
        except ValueError as exc:
            raise BadRequest(f"holiday must be an ISO date (YYYY-MM-DD): {item!r}") from exc
    return out


# --------------------------------------------------------------------------------------
# Channels → WhatsApp
# --------------------------------------------------------------------------------------


class WhatsAppChannelView(BaseModel):
    """Masked projection — secret values never leave the server."""

    configured: bool
    source: Literal["database", "environment", "none"]
    readiness_ok: bool
    readiness_detail: str
    phone_number_id: str = ""
    display_phone_number: str = ""
    mapping_state: Literal["mapped", "missing_display_phone", "missing_phone_number_id"] = (
        "missing_phone_number_id"
    )
    mapping_hint: str = ""
    graph_version: str = ""
    business_country: str = ""
    meta_app_id: str = ""
    callback_url: str = ""
    inbound_enabled: bool = True
    assigned_agent_id: uuid.UUID | None = None
    default_language: str = ""
    features: dict[str, bool] = Field(default_factory=dict)
    token: dict[str, Any] = Field(default_factory=dict)
    app_secret: dict[str, Any] = Field(default_factory=dict)
    verify_token: dict[str, Any] = Field(default_factory=dict)
    last_test_ok: bool | None = None
    last_test_detail: str | None = None
    webhook_state: Literal["not_registered", "awaiting_verification", "verified", "failed"] = (
        "not_registered"
    )
    webhook_detail: str = ""
    #: External calling needs Meta eligibility + approved live test — never claimed here.
    live_test_state: Literal["not_run"] = "not_run"


class WhatsAppChannelSave(BaseModel):
    phone_number_id: str | None = Field(default=None, max_length=120)
    #: E.164 business number shown to Meta — required to create the inbound
    #: PhoneNumber mapping (the mapping is what resolves webhooks to a tenant).
    display_phone_number: str | None = Field(default=None, max_length=32)
    graph_version: str | None = Field(default=None, max_length=40)
    business_country: str | None = Field(default=None, max_length=2)
    meta_app_id: str | None = Field(default=None, max_length=60)
    callback_url: str | None = Field(default=None, max_length=400)
    inbound_enabled: bool | None = None
    assigned_agent_id: uuid.UUID | None = None
    default_language: str | None = Field(default=None, max_length=8)
    features: dict[str, bool] | None = None
    # Write-only secrets: omitted/empty = keep the stored value.
    token: str | None = Field(default=None, max_length=2000)
    app_secret: str | None = Field(default=None, max_length=200)
    verify_token: str | None = Field(default=None, max_length=200)


class WhatsAppTestResult(BaseModel):
    ok: bool
    detail: str
    checked_at: datetime
    #: What the check actually did — a read-only Graph GET, never a message.
    operation: str = "graph_get_phone_number"


class WhatsAppWebhookResult(BaseModel):
    ok: bool
    state: Literal["awaiting_verification", "verified", "failed"]
    detail: str


def _view(row: IntegrationConfig | None) -> WhatsAppChannelView:
    cfg = channel_config.effective_whatsapp_config(row)
    ok, detail = channel_config.readiness_from(cfg)
    row_cfg: dict[str, Any] = dict(row.config) if row is not None else {}
    webhook_state = row_cfg.get("webhook_state", "not_registered")
    if webhook_state not in ("awaiting_verification", "verified", "failed"):
        webhook_state = "not_registered"
    configured = bool(cfg["token"] and cfg["phone_number_id"])
    if row is not None:
        source: Literal["database", "environment", "none"] = "database"
    elif cfg["token"] or cfg["phone_number_id"]:
        source = "environment"
    else:
        source = "none"
    pid = str(cfg["phone_number_id"] or "")
    # display number lives only in the saved row config (not in the adapter's
    # effective overlay dict), so read it from row_cfg below.
    display = str(row_cfg.get("display_phone_number") or "")
    if not pid:
        mapping_state: Literal["mapped", "missing_display_phone", "missing_phone_number_id"] = (
            "missing_phone_number_id"
        )
        mapping_hint = "Enter the Meta phone-number ID so inbound webhooks can be mapped."
    elif not display:
        mapping_state = "missing_display_phone"
        mapping_hint = (
            "Enter the business phone number (e.g. +4930123456) and save to register "
            "the inbound webhook mapping for this organisation."
        )
    else:
        mapping_state = "mapped"
        mapping_hint = ""
    return WhatsAppChannelView(
        configured=configured,
        source=source,
        readiness_ok=ok,
        readiness_detail=detail,
        phone_number_id=pid,
        display_phone_number=display,
        mapping_state=mapping_state,
        mapping_hint=mapping_hint,
        graph_version=str(cfg["graph_version"] or ""),
        business_country=str(cfg["business_country"] or ""),
        meta_app_id=str(cfg["meta_app_id"] or ""),
        callback_url=str(cfg["callback_url"] or ""),
        inbound_enabled=bool(cfg["inbound_enabled"]),
        assigned_agent_id=(
            uuid.UUID(str(cfg["assigned_agent_id"])) if cfg.get("assigned_agent_id") else None
        ),
        default_language=str(cfg["default_language"] or ""),
        features={k: bool(v) for k, v in (cfg["features"] or {}).items()},
        token=channel_config.masked(cfg["token"]),
        app_secret=channel_config.masked(cfg["app_secret"]),
        verify_token=channel_config.masked(cfg["verify_token"]),
        last_test_ok=row.last_test_ok if row is not None else None,
        last_test_detail=row.last_test_detail if row is not None else None,
        webhook_state=webhook_state,  # type: ignore[arg-type]
        webhook_detail=str(row_cfg.get("webhook_detail", "")),
    )


async def _sync_phone_mapping(
    db: DbSession,
    tenant_id: uuid.UUID,
    cfg: dict[str, Any],
    agent_id: uuid.UUID | None,
) -> None:
    """Create/validate the inbound PhoneNumber mapping for this channel.

    Ownership rules:
    * a ``wa_phone_number_id`` already mapped to ANOTHER organisation is
      refused — inbound events must never resolve to the wrong tenant;
    * the same id owned by this organisation is updated in place;
    * a new id requires the business display number (the strict mapping is
      what ``GET /whatsapp/webhook`` events resolve through) — otherwise the
      caller gets a precise setup step via ``mapping_state`` instead of a
      silently broken inbound path.
    """
    pid = str(cfg.get("phone_number_id") or "").strip()
    if not pid:
        return
    existing = (
        (
            await db.execute(
                select(PhoneNumber).where(
                    PhoneNumber.wa_phone_number_id == pid,
                    PhoneNumber.deleted_at.is_(None),
                )
            )
        )
        .scalars()
        .first()
    )
    if existing is not None and existing.tenant_id != tenant_id:
        raise Conflict(
            "this Meta phone-number ID is already mapped to another organisation — "
            "inbound events must not be routed across organisations"
        )

    display = str(cfg.get("display_phone_number") or "").strip()
    if existing is not None:
        existing.default_agent_id = agent_id or existing.default_agent_id
        existing.default_language = str(cfg.get("default_language") or "") or None
        if display:
            existing.number = _e164_or_reject(display)
        return

    if not display:
        # No mapping row created — the view surfaces mapping_state + hint.
        return
    db.add(
        PhoneNumber(
            tenant_id=tenant_id,
            number=_e164_or_reject(display),
            wa_phone_number_id=pid,
            label="WhatsApp Cloud API",
            country_code=str(cfg.get("business_country") or "").upper() or None,
            default_agent_id=agent_id,
            default_language=str(cfg.get("default_language") or "") or None,
        )
    )


def _e164_or_reject(value: str) -> str:
    digits = "".join(ch for ch in value if ch.isdigit())
    if len(digits) < 6 or len(digits) > 15:
        raise BadRequest(
            f"display phone number must be an international number (6-15 digits): {value!r}"
        )
    if not value.strip().startswith("+"):
        raise BadRequest("display phone number must start with + (E.164, e.g. +4930123456)")
    return value.strip()


async def _require_row_for_write(
    db: DbSession, principal: TenantPrincipal
) -> IntegrationConfig:
    row = await channel_config.get_row(db, principal.tenant_id)
    if row is None:
        row = IntegrationConfig(
            tenant_id=principal.tenant_id,
            kind=IntegrationKind.MESSAGING,
            name=channel_config.WHATSAPP_CONFIG_NAME,
            provider_type="whatsapp",
            config={},
            enabled=True,
        )
        db.add(row)
        await db.flush()
    return row


@router.get("/channels/whatsapp", response_model=WhatsAppChannelView)
async def get_whatsapp_channel(
    principal: TenantPrincipal, db: DbSession
) -> WhatsAppChannelView:
    if not principal.can("integration:read"):
        raise Forbidden("missing permission integration:read")
    row = await channel_config.get_row(db, principal.tenant_id)
    return _view(row)


@router.put("/channels/whatsapp", response_model=WhatsAppChannelView)
@router.patch("/channels/whatsapp", response_model=WhatsAppChannelView)
async def save_whatsapp_channel(
    payload: WhatsAppChannelSave,
    principal: TenantPrincipal,
    db: DbSession,
) -> WhatsAppChannelView:
    """Save configuration. Writes only — sends nothing to Meta or anyone else."""
    if not principal.can("integration:write"):
        raise Forbidden("missing permission integration:write")

    # A. single-organisation gate BEFORE any write: another tenant's connection
    # can never be taken over or replaced by this save.
    try:
        await channel_config.ensure_can_save(db, principal.tenant_id)
    except ChannelOwnershipConflict as exc:
        raise Conflict(str(exc)) from exc

    data = payload.model_dump(exclude_unset=True)

    # B. assigned agent must exist, be owned by this organisation and be usable
    # (draft or published — archived agents are not available for inbound).
    agent_id = data.get("assigned_agent_id")
    if agent_id is not None:
        agent = (
            (
                await db.execute(
                    select(Agent).where(
                        Agent.id == agent_id,
                        Agent.tenant_id == principal.tenant_id,
                        Agent.deleted_at.is_(None),
                    )
                )
            )
            .scalars()
            .first()
        )
        if agent is None:
            raise BadRequest(
                "assigned agent not found in this organisation — pick an agent from "
                "this organisation's list"
            )
        if agent.status == AgentStatus.ARCHIVED:
            raise BadRequest("assigned agent is archived and not available for inbound calls")

    row = await _require_row_for_write(db, principal)
    cfg = dict(row.config or {})
    plain_secrets: dict[str, str] = {}
    for secret in ("token", "app_secret", "verify_token"):
        value = data.pop(secret, None)
        if isinstance(value, str) and value:
            plain_secrets[secret] = value
    for key, value in data.items():
        if value is None:
            continue
        # JSON column: UUIDs must be stored as strings, not uuid objects.
        cfg[key] = str(value) if isinstance(value, uuid.UUID) else value
    cfg.update(channel_config.encrypt_secrets_into(plain_secrets))
    row.config = cfg
    row.enabled = True
    await db.flush()

    # B. PhoneNumber mapping — the inbound receiver resolves tenants ONLY via
    # PhoneNumber.wa_phone_number_id, so saving the channel must establish (or
    # validate) that mapping with ownership checks.
    await _sync_phone_mapping(db, principal.tenant_id, cfg, agent_id)

    await db.commit()
    await db.refresh(row)

    # The adapter reads process settings — overlay immediately so Test connection
    # and the webhook receiver see exactly what was just saved.
    await channel_config.overlay_tenant(db, principal.tenant_id)
    return _view(row)


@router.post("/channels/whatsapp/test", response_model=WhatsAppTestResult)
async def test_whatsapp_channel(
    principal: TenantPrincipal,
    db: DbSession,
) -> WhatsAppTestResult:
    """Non-mutating connection check: Graph GET of the phone-number object.

    Never sends a message, never requests call permission, never places a call
    and never changes billing. The result records what was actually done.
    """
    if not principal.can("integration:write"):
        raise Forbidden("missing permission integration:write")

    row = await channel_config.get_row(db, principal.tenant_id)
    cfg = channel_config.effective_whatsapp_config(row)
    checked_at = datetime.now(UTC)

    if not cfg["token"] or not cfg["phone_number_id"]:
        detail = "not configured: access token and phone-number ID are both required"
        if row is not None:
            row.last_test_ok = False
            row.last_test_detail = detail
            await db.commit()
        return WhatsAppTestResult(ok=False, detail=detail, checked_at=checked_at)

    version = str(cfg["graph_version"] or "v23.0").strip().strip("/")
    url = f"https://graph.facebook.com/{version}/{cfg['phone_number_id']}"
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(
                url,
                params={"fields": "id,display_phone_number,verified_name"},
                headers={"Authorization": f"Bearer {cfg['token']}"},
            )
    except httpx.HTTPError as exc:
        detail = f"connection check could not reach graph.facebook.com: {exc}"
        if row is not None:
            row.last_test_ok = False
            row.last_test_detail = detail
            await db.commit()
        return WhatsAppTestResult(ok=False, detail=detail, checked_at=checked_at)

    if resp.status_code == 200:
        body = resp.json() if resp.headers.get("content-type", "").startswith("application/json") else {}
        detail = (
            f"verified phone number object id={body.get('id', '?')} "
            f"display={body.get('display_phone_number', '?')} "
            f"name={body.get('verified_name', '?')}"
        )
        ok = True
    else:
        try:
            err = resp.json().get("error", {})
            detail = f"Meta returned {resp.status_code}: {err.get('message', resp.text[:200])}"
        except Exception:
            detail = f"Meta returned {resp.status_code}: {resp.text[:200]}"
        ok = False

    if row is not None:
        row.last_test_ok = ok
        row.last_test_detail = detail
        await db.commit()
    return WhatsAppTestResult(ok=ok, detail=detail, checked_at=checked_at)


@router.post("/channels/whatsapp/webhook", response_model=WhatsAppWebhookResult)
async def register_whatsapp_webhook(
    principal: TenantPrincipal,
    db: DbSession,
) -> WhatsAppWebhookResult:
    """Explicit, user-triggered webhook subscription registration with Meta.

    Requires the saved app ID, verification token and callback URL. The phone
    app alone is NOT this setup — Meta's app-subscription API is called here and
    its real answer (success or error) is reported verbatim.
    """
    if not principal.can("integration:write"):
        raise Forbidden("missing permission integration:write")

    row = await channel_config.get_row(db, principal.tenant_id)
    cfg = channel_config.effective_whatsapp_config(row)
    missing = [
        name
        for name, value in (
            ("meta_app_id", cfg["meta_app_id"]),
            ("verify_token", cfg["verify_token"]),
            ("callback_url", cfg["callback_url"]),
            ("access token", cfg["token"]),
        )
        if not value
    ]
    if missing:
        return WhatsAppWebhookResult(
            ok=False,
            state="failed",
            detail=f"cannot register webhook — missing: {', '.join(missing)}",
        )

    version = str(cfg["graph_version"] or "v23.0").strip().strip("/")
    url = f"https://graph.facebook.com/{version}/{cfg['meta_app_id']}/subscriptions"
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(
                url,
                data={
                    "object": "whatsapp_business_account",
                    "callback_url": cfg["callback_url"],
                    "verify_token": cfg["verify_token"],
                    "fields": "calls,messages",
                },
                headers={"Authorization": f"Bearer {cfg['token']}"},
            )
    except httpx.HTTPError as exc:
        detail = f"webhook registration could not reach graph.facebook.com: {exc}"
        await _store_webhook_result(row, "failed", detail, db)
        return WhatsAppWebhookResult(ok=False, state="failed", detail=detail)

    if resp.status_code == 200:
        detail = (
            "Meta accepted the subscription — complete verification with the "
            "GET challenge from your callback URL (state: awaiting_verification)"
        )
        await _store_webhook_result(row, "awaiting_verification", detail, db)
        return WhatsAppWebhookResult(ok=True, state="awaiting_verification", detail=detail)

    try:
        err = resp.json().get("error", {})
        detail = f"Meta returned {resp.status_code}: {err.get('message', resp.text[:200])}"
    except Exception:
        detail = f"Meta returned {resp.status_code}: {resp.text[:200]}"
    await _store_webhook_result(row, "failed", detail, db)
    return WhatsAppWebhookResult(ok=False, state="failed", detail=detail)


async def _store_webhook_result(
    row: IntegrationConfig | None,
    state: str,
    detail: str,
    db: DbSession,
) -> None:
    if row is None:
        return
    cfg = dict(row.config or {})
    cfg["webhook_state"] = state
    cfg["webhook_detail"] = detail[:500]
    row.config = cfg
    await db.commit()


__all__ = ["router"]
