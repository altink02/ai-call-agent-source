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
from app.core.errors import BadRequest, Forbidden, NotFound
from app.core.logging import get_logger
from app.models.integration import IntegrationConfig, IntegrationKind
from app.models.tenant import Tenant
from app.services import channel_config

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


class BusinessPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    timezone: str | None = Field(default=None, max_length=64)
    default_locale: str | None = Field(default=None, pattern="^(en|de|sq)$")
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
    if "recording_retention_days" in data and data["recording_retention_days"] == 0:
        # 0 would mean "keep forever" — refuse rather than silently invent a policy.
        raise BadRequest(
            "recording_retention_days must be between 1 and 3650 (0 is not a valid retention policy)"
        )
    for key, value in data.items():
        setattr(row, key, value)
    await db.commit()
    await db.refresh(row)
    return _business(row)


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
    return WhatsAppChannelView(
        configured=configured,
        source=source,
        readiness_ok=ok,
        readiness_detail=detail,
        phone_number_id=str(cfg["phone_number_id"] or ""),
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

    row = await _require_row_for_write(db, principal)
    cfg = dict(row.config or {})
    plain_secrets: dict[str, str] = {}
    data = payload.model_dump(exclude_unset=True)
    for secret in ("token", "app_secret", "verify_token"):
        value = data.pop(secret, None)
        if isinstance(value, str) and value:
            plain_secrets[secret] = value
    for key, value in data.items():
        if value is not None:
            cfg[key] = value
    cfg.update(channel_config.encrypt_secrets_into(plain_secrets))
    row.config = cfg
    row.enabled = True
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
