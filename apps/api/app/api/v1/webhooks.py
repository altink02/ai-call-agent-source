"""Webhook configuration, signed delivery and delivery history (spec §40).

Security posture, stated plainly:

* Every payload is signed with HMAC-SHA256 over ``"{timestamp}.{body}"``. The timestamp is part of
  the signed material so a receiver can reject a replay.
* An **empty** ``allowed_hosts`` list means delivery is refused. Opting into outbound HTTP is
  explicit, never a default — otherwise a webhook becomes an SSRF primitive.
* Private, loopback and link-local targets are refused even when allowlisted, unless the tenant has
  explicitly opted into internal delivery.
"""

from __future__ import annotations

import json
import secrets
import time
import uuid
from typing import Any

from fastapi import APIRouter, Query, Request, status
from sqlalchemy import func, select

from app.api.deps import DbSession, PaginationParams, TenantPrincipal
from app.core.crypto import decrypt_secret, encrypt_secret
from app.core.errors import Conflict, Forbidden, NotFound
from app.core.logging import get_logger
from app.db.types import utcnow
from app.models.audit import AuditAction
from app.models.integration import (
    DeliveryStatus,
    IntegrationConfig,
    IntegrationKind,
    ScheduledJob,
    Webhook,
    WebhookDelivery,
)
from app.schemas.common import Page
from app.schemas.integration import (
    IntegrationCreate,
    IntegrationPublic,
    IntegrationUpdate,
    ScheduledJobPublic,
    WebhookCreate,
    WebhookDeliveryPublic,
    WebhookPublic,
    WebhookSecretResponse,
    WebhookTestResponse,
    WebhookUpdate,
)
from app.services import audit
from app.services.webhook_delivery import (
    sign_payload as _sign_payload,
)
from app.services.webhook_delivery import (
    validate_target,
)
from app.services.webhook_delivery import (
    verify_signature as _verify_signature,
)

router = APIRouter(prefix="/integrations", tags=["integrations"])
logger = get_logger(__name__)

#: Events a webhook may subscribe to. Kept explicit so a typo is rejected at configuration time
#: rather than discovered when an event never arrives.
WEBHOOK_EVENTS = (
    "call.started",
    "call.ended",
    "call.failed",
    "call.transferred",
    "call.summary_ready",
    "campaign.started",
    "campaign.completed",
    "campaign.contact_skipped",
    "lead.created",
    "lead.qualified",
    "ticket.created",
    "appointment.booked",
    "consent.recorded",
    "opt_out.recorded",
    "knowledge.ingested",
    "knowledge.gap_recorded",
    "evaluation.completed",
)


def _validate_target(url: str, allowed_hosts: list[str]) -> tuple[bool, str]:
    """Delegate to the shared service so the API and the worker agree on what is sendable."""
    return validate_target(url, allowed_hosts)


def sign_payload(secret: str, body: bytes, timestamp: int | None = None) -> tuple[str, int]:
    """HMAC-SHA256 over ``"{timestamp}.{body}"``. The timestamp is signed, not just sent.

    Delegates to the shared service so the API, the worker and the test suite cannot drift apart on
    what a valid signature is.
    """
    return _sign_payload(secret, body, timestamp)


def verify_signature(
    secret: str, body: bytes, signature: str, timestamp: int, tolerance_s: int = 300
) -> bool:
    """Receiver-side verification helper — also used by the test suite."""
    return _verify_signature(secret, body, signature, timestamp, tolerance_s)


# ======================================================================================
# Static paths first
# ======================================================================================


@router.get("/events")
async def list_events(principal: TenantPrincipal) -> dict[str, Any]:
    if not principal.can("webhook:read"):
        raise Forbidden("missing permission webhook:read")
    return {"events": list(WEBHOOK_EVENTS), "count": len(WEBHOOK_EVENTS)}


@router.get("/jobs", response_model=Page[ScheduledJobPublic])
async def list_jobs(
    principal: TenantPrincipal, db: DbSession, pagination: PaginationParams
) -> Page[ScheduledJobPublic]:
    if not principal.can("webhook:read"):
        raise Forbidden("missing permission webhook:read")
    conditions = [ScheduledJob.tenant_id == principal.tenant_id]
    total = (
        await db.execute(select(func.count()).select_from(ScheduledJob).where(*conditions))
    ).scalar_one()
    rows = (
        (
            await db.execute(
                select(ScheduledJob)
                .where(*conditions)
                .order_by(ScheduledJob.run_at.desc())
                .limit(pagination.limit)
                .offset(pagination.offset)
            )
        )
        .scalars()
        .all()
    )
    return Page[ScheduledJobPublic](
        items=[ScheduledJobPublic.model_validate(row) for row in rows],
        total=total,
        limit=pagination.limit,
        offset=pagination.offset,
    )


@router.get("/webhooks", response_model=Page[WebhookPublic])
async def list_webhooks(
    principal: TenantPrincipal, db: DbSession, pagination: PaginationParams
) -> Page[WebhookPublic]:
    if not principal.can("webhook:read"):
        raise Forbidden("missing permission webhook:read")

    conditions = [Webhook.tenant_id == principal.tenant_id, Webhook.deleted_at.is_(None)]
    total = (
        await db.execute(select(func.count()).select_from(Webhook).where(*conditions))
    ).scalar_one()
    rows = (
        (
            await db.execute(
                select(Webhook)
                .where(*conditions)
                .order_by(Webhook.created_at.desc())
                .limit(pagination.limit)
                .offset(pagination.offset)
            )
        )
        .scalars()
        .all()
    )

    items = []
    for row in rows:
        public = WebhookPublic.model_validate(row)
        public.has_secret = bool(row.secret_encrypted)
        items.append(public)
    return Page[WebhookPublic](
        items=items, total=total, limit=pagination.limit, offset=pagination.offset
    )


@router.post("/webhooks", response_model=WebhookSecretResponse, status_code=status.HTTP_201_CREATED)
async def create_webhook(
    payload: WebhookCreate, principal: TenantPrincipal, db: DbSession, request: Request
) -> WebhookSecretResponse:
    if not principal.can("webhook:write"):
        raise Forbidden("missing permission webhook:write")

    unknown = [event for event in payload.events if event not in WEBHOOK_EVENTS]
    if unknown:
        raise Conflict(f"unknown events: {unknown}. Valid events: {list(WEBHOOK_EVENTS)}")

    ok, detail = _validate_target(payload.url, payload.allowed_hosts)
    if not ok and payload.enabled:
        raise Conflict(f"cannot enable this webhook: {detail}")

    secret = secrets.token_urlsafe(32)
    webhook = Webhook(
        tenant_id=principal.tenant_id,
        name=payload.name,
        url=payload.url,
        events=payload.events,
        enabled=payload.enabled,
        max_retries=payload.max_retries,
        timeout_s=payload.timeout_s,
        headers=payload.headers,
        allowed_hosts=payload.allowed_hosts,
        secret_encrypted=encrypt_secret(secret),
    )
    db.add(webhook)
    await db.flush()

    await audit.record(
        db,
        action=AuditAction.CREATE,
        resource_type="webhook",
        resource_id=webhook.id,
        tenant_id=principal.tenant_id,
        actor_user_id=principal.user_id,
        description=f"created webhook '{webhook.name}'",
        changes={"url": webhook.url, "events": webhook.events, "enabled": webhook.enabled},
        ip_address=request.client.host if request.client else None,
    )
    await db.commit()

    return WebhookSecretResponse(
        webhook_id=webhook.id,
        secret=secret,
        detail=(
            "Store this signing secret now — it is shown once. Verify deliveries with "
            "HMAC-SHA256 over '{timestamp}.{body}'."
        ),
    )


@router.get("/deliveries", response_model=Page[WebhookDeliveryPublic])
async def list_deliveries(
    principal: TenantPrincipal,
    db: DbSession,
    pagination: PaginationParams,
    webhook_id: uuid.UUID | None = Query(default=None),
    delivery_status: DeliveryStatus | None = Query(default=None, alias="status"),
) -> Page[WebhookDeliveryPublic]:
    if not principal.can("webhook:read"):
        raise Forbidden("missing permission webhook:read")

    conditions = [WebhookDelivery.tenant_id == principal.tenant_id]
    if webhook_id is not None:
        conditions.append(WebhookDelivery.webhook_id == webhook_id)
    if delivery_status is not None:
        conditions.append(WebhookDelivery.status == delivery_status)

    total = (
        await db.execute(select(func.count()).select_from(WebhookDelivery).where(*conditions))
    ).scalar_one()
    rows = (
        (
            await db.execute(
                select(WebhookDelivery)
                .where(*conditions)
                .order_by(WebhookDelivery.created_at.desc())
                .limit(pagination.limit)
                .offset(pagination.offset)
            )
        )
        .scalars()
        .all()
    )
    return Page[WebhookDeliveryPublic](
        items=[WebhookDeliveryPublic.model_validate(row) for row in rows],
        total=total,
        limit=pagination.limit,
        offset=pagination.offset,
    )


# ======================================================================================
# Integrations
# ======================================================================================


@router.get("", response_model=Page[IntegrationPublic])
async def list_integrations(
    principal: TenantPrincipal,
    db: DbSession,
    pagination: PaginationParams,
    kind: IntegrationKind | None = Query(default=None),
) -> Page[IntegrationPublic]:
    if not principal.can("integration:read"):
        raise Forbidden("missing permission integration:read")

    conditions = [
        IntegrationConfig.tenant_id == principal.tenant_id,
        IntegrationConfig.deleted_at.is_(None),
    ]
    if kind is not None:
        conditions.append(IntegrationConfig.kind == kind)

    total = (
        await db.execute(select(func.count()).select_from(IntegrationConfig).where(*conditions))
    ).scalar_one()
    rows = (
        (
            await db.execute(
                select(IntegrationConfig)
                .where(*conditions)
                .order_by(IntegrationConfig.created_at.desc())
                .limit(pagination.limit)
                .offset(pagination.offset)
            )
        )
        .scalars()
        .all()
    )

    items = []
    for row in rows:
        public = IntegrationPublic.model_validate(row)
        public.has_secret = bool(row.credential_id)
        items.append(public)
    return Page[IntegrationPublic](
        items=items, total=total, limit=pagination.limit, offset=pagination.offset
    )


@router.post("", response_model=IntegrationPublic, status_code=status.HTTP_201_CREATED)
async def create_integration(
    payload: IntegrationCreate, principal: TenantPrincipal, db: DbSession, request: Request
) -> IntegrationPublic:
    if not principal.can("integration:write"):
        raise Forbidden("missing permission integration:write")

    credential_id = None
    if payload.secret:
        from app.models.provider import ProviderCredential, ProviderKindEnum

        credential = ProviderCredential(
            tenant_id=principal.tenant_id,
            name=f"{payload.name} secret",
            provider_kind=ProviderKindEnum.CRM
            if payload.kind is IntegrationKind.CRM
            else ProviderKindEnum.MESSAGING,
            encrypted_value=encrypt_secret(payload.secret),
            key_hint=f"***{payload.secret[-4:]}" if len(payload.secret) >= 4 else "***",
            created_by_id=principal.user_id,
        )
        db.add(credential)
        await db.flush()
        credential_id = credential.id

    row = IntegrationConfig(
        tenant_id=principal.tenant_id,
        kind=payload.kind,
        name=payload.name,
        provider_type=payload.provider_type,
        base_url=payload.base_url,
        credential_id=credential_id,
        config=payload.config,
        enabled=payload.enabled,
    )
    db.add(row)
    await db.flush()

    await audit.record(
        db,
        action=AuditAction.CREATE,
        resource_type="integration",
        resource_id=row.id,
        tenant_id=principal.tenant_id,
        actor_user_id=principal.user_id,
        description=f"created {row.kind.value} integration '{row.name}'",
        changes=audit.scrub(
            {"provider_type": row.provider_type, "secret": "***" if credential_id else None}
        ),
        ip_address=request.client.host if request.client else None,
    )
    await db.commit()

    public = IntegrationPublic.model_validate(row)
    public.has_secret = credential_id is not None
    return public


@router.patch("/{integration_id}", response_model=IntegrationPublic)
async def update_integration(
    integration_id: uuid.UUID,
    payload: IntegrationUpdate,
    principal: TenantPrincipal,
    db: DbSession,
) -> IntegrationPublic:
    if not principal.can("integration:write"):
        raise Forbidden("missing permission integration:write")

    row = (
        await db.execute(
            select(IntegrationConfig).where(
                IntegrationConfig.id == integration_id,
                IntegrationConfig.tenant_id == principal.tenant_id,
                IntegrationConfig.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise NotFound("integration not found")

    updates = payload.model_dump(exclude_unset=True)
    secret = updates.pop("secret", None)
    if secret:
        from app.models.provider import ProviderCredential, ProviderKindEnum

        credential = ProviderCredential(
            tenant_id=principal.tenant_id,
            name=f"{row.name} secret",
            provider_kind=ProviderKindEnum.CRM,
            encrypted_value=encrypt_secret(secret),
            key_hint=f"***{secret[-4:]}" if len(secret) >= 4 else "***",
            created_by_id=principal.user_id,
        )
        db.add(credential)
        await db.flush()
        row.credential_id = credential.id

    for key, value in updates.items():
        setattr(row, key, value)

    await db.commit()
    public = IntegrationPublic.model_validate(row)
    public.has_secret = bool(row.credential_id)
    return public


@router.delete("/{integration_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_integration(
    integration_id: uuid.UUID, principal: TenantPrincipal, db: DbSession
) -> None:
    if not principal.can("integration:write"):
        raise Forbidden("missing permission integration:write")
    row = (
        await db.execute(
            select(IntegrationConfig).where(
                IntegrationConfig.id == integration_id,
                IntegrationConfig.tenant_id == principal.tenant_id,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise NotFound("integration not found")
    row.soft_delete()
    await audit.record(
        db,
        action=AuditAction.DELETE,
        resource_type="integration",
        resource_id=row.id,
        tenant_id=principal.tenant_id,
        actor_user_id=principal.user_id,
        description=f"deleted integration '{row.name}'",
    )


# ======================================================================================
# Parameterised webhook paths
# ======================================================================================


@router.patch("/webhooks/{webhook_id}", response_model=WebhookPublic)
async def update_webhook(
    webhook_id: uuid.UUID,
    payload: WebhookUpdate,
    principal: TenantPrincipal,
    db: DbSession,
) -> WebhookPublic:
    if not principal.can("webhook:write"):
        raise Forbidden("missing permission webhook:write")

    webhook = (
        await db.execute(
            select(Webhook).where(
                Webhook.id == webhook_id,
                Webhook.tenant_id == principal.tenant_id,
                Webhook.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if webhook is None:
        raise NotFound("webhook not found")

    updates = payload.model_dump(exclude_unset=True)
    rotate = updates.pop("rotate_secret", False)

    if "events" in updates:
        unknown = [event for event in updates["events"] if event not in WEBHOOK_EVENTS]
        if unknown:
            raise Conflict(f"unknown events: {unknown}")

    if "url" in updates or "allowed_hosts" in updates:
        url = updates.get("url", webhook.url)
        hosts = updates.get("allowed_hosts", webhook.allowed_hosts)
        ok, detail = _validate_target(url, hosts)
        if not ok and (updates.get("enabled", webhook.enabled)):
            raise Conflict(f"cannot enable this webhook: {detail}")

    for key, value in updates.items():
        setattr(webhook, key, value)

    if rotate:
        webhook.secret_encrypted = encrypt_secret(secrets.token_urlsafe(32))

    await db.commit()
    public = WebhookPublic.model_validate(webhook)
    public.has_secret = bool(webhook.secret_encrypted)
    return public


@router.post("/webhooks/{webhook_id}/rotate", response_model=WebhookSecretResponse)
async def rotate_secret(
    webhook_id: uuid.UUID, principal: TenantPrincipal, db: DbSession
) -> WebhookSecretResponse:
    """Issue a new signing secret. The old one stops verifying immediately."""
    if not principal.can("webhook:write"):
        raise Forbidden("missing permission webhook:write")

    webhook = (
        await db.execute(
            select(Webhook).where(
                Webhook.id == webhook_id, Webhook.tenant_id == principal.tenant_id
            )
        )
    ).scalar_one_or_none()
    if webhook is None:
        raise NotFound("webhook not found")

    secret = secrets.token_urlsafe(32)
    webhook.secret_encrypted = encrypt_secret(secret)

    await audit.record(
        db,
        action=AuditAction.SECRET_READ,
        resource_type="webhook",
        resource_id=webhook.id,
        tenant_id=principal.tenant_id,
        actor_user_id=principal.user_id,
        description=f"rotated signing secret for webhook '{webhook.name}'",
    )
    await db.commit()
    return WebhookSecretResponse(webhook_id=webhook.id, secret=secret)


@router.delete("/webhooks/{webhook_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_webhook(webhook_id: uuid.UUID, principal: TenantPrincipal, db: DbSession) -> None:
    if not principal.can("webhook:write"):
        raise Forbidden("missing permission webhook:write")
    webhook = (
        await db.execute(
            select(Webhook).where(
                Webhook.id == webhook_id, Webhook.tenant_id == principal.tenant_id
            )
        )
    ).scalar_one_or_none()
    if webhook is None:
        raise NotFound("webhook not found")
    webhook.soft_delete()
    await audit.record(
        db,
        action=AuditAction.DELETE,
        resource_type="webhook",
        resource_id=webhook.id,
        tenant_id=principal.tenant_id,
        actor_user_id=principal.user_id,
        description=f"deleted webhook '{webhook.name}'",
    )


@router.post("/webhooks/{webhook_id}/test", response_model=WebhookTestResponse)
async def test_webhook(
    webhook_id: uuid.UUID,
    principal: TenantPrincipal,
    db: DbSession,
    payload: dict[str, Any] | None = None,
) -> WebhookTestResponse:
    """Send one signed delivery and report the result verbatim.

    Nothing is stored as a delivery row unless the attempt actually happened, so the delivery
    history stays an accurate record of real traffic.
    """
    if not principal.can("webhook:write"):
        raise Forbidden("missing permission webhook:write")

    webhook = (
        await db.execute(
            select(Webhook).where(
                Webhook.id == webhook_id, Webhook.tenant_id == principal.tenant_id
            )
        )
    ).scalar_one_or_none()
    if webhook is None:
        raise NotFound("webhook not found")

    ok, detail = _validate_target(webhook.url, webhook.allowed_hosts)
    if not ok:
        return WebhookTestResponse(ok=False, detail=detail, blocked_reason="target_not_allowed")

    if not webhook.secret_encrypted:
        return WebhookTestResponse(ok=False, detail="this webhook has no signing secret")

    try:
        secret = decrypt_secret(webhook.secret_encrypted)
    except Exception as exc:
        return WebhookTestResponse(ok=False, detail=f"secret could not be decrypted: {exc}")
    if secret is None:
        # `decrypt_secret` returns None for an empty input; `secret_encrypted` is checked above, so
        # this is unreachable today — but it makes the signature of `sign_payload` provable.
        return WebhookTestResponse(ok=False, detail="this webhook has no usable signing secret")

    body_dict = {
        "event": "webhook.test",
        "webhook_id": str(webhook.id),
        "tenant_id": str(principal.tenant_id),
        "sent_at": utcnow().isoformat(),
        "payload": payload or {"message": "test delivery from the agent platform"},
    }
    body = json.dumps(body_dict, ensure_ascii=False).encode("utf-8")
    signature, timestamp = sign_payload(secret, body)

    headers = {
        "Content-Type": "application/json",
        "User-Agent": "agent-platform-webhook/0.1",
        "X-Webhook-Event": "webhook.test",
        "X-Webhook-Signature": signature,
        "X-Webhook-Timestamp": str(timestamp),
        "X-Webhook-Id": str(uuid.uuid4()),
        **(webhook.headers or {}),
    }

    delivery = WebhookDelivery(
        tenant_id=principal.tenant_id,
        webhook_id=webhook.id,
        event_type="webhook.test",
        payload=body_dict,
        status=DeliveryStatus.DELIVERING,
        attempts=1,
        signature=signature,
    )
    db.add(delivery)
    await db.flush()

    started = time.perf_counter()
    try:
        import httpx

        async with httpx.AsyncClient(timeout=webhook.timeout_s, follow_redirects=False) as client:
            response = await client.post(webhook.url, content=body, headers=headers)
        latency_ms = (time.perf_counter() - started) * 1000
        success = 200 <= response.status_code < 300

        delivery.status = DeliveryStatus.SUCCEEDED if success else DeliveryStatus.FAILED
        delivery.response_status = response.status_code
        delivery.response_body = response.text[:2000]
        delivery.delivered_at = utcnow() if success else None
        # NOTE: this used to also assign `webhook.last_test_ok` / `webhook.last_test_detail`.
        # Neither is a column on `Webhook`, so those writes set unmapped instance attributes and
        # vanished at the end of the request — they looked like persistence and were not. The
        # outcome is already recorded durably on the `WebhookDelivery` row above, which is what
        # the delivery history endpoint reads. Removed rather than backed by two new columns,
        # because a denormalised copy of the last test result is not needed to answer "did the
        # last test work" — ordering the deliveries answers it.
        await db.commit()

        return WebhookTestResponse(
            ok=success,
            status_code=response.status_code,
            latency_ms=round(latency_ms, 2),
            detail=(
                "delivery accepted"
                if success
                else f"target responded HTTP {response.status_code}: {response.text[:300]}"
            ),
        )
    except Exception as exc:
        latency_ms = (time.perf_counter() - started) * 1000
        delivery.status = DeliveryStatus.FAILED
        delivery.error = f"{type(exc).__name__}: {exc}"
        await db.commit()
        return WebhookTestResponse(ok=False, latency_ms=round(latency_ms, 2), detail=delivery.error)
