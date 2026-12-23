"""Model & Provider Center and Voice Lab (spec §12, §51, §57, §66).

The design rule here: the platform never hides the licence posture of a component. Every model
and voice row carries its code licence, its *weights* licence, a risk class and a plain-language
note, and the API refuses to enable anything the licence gate rejects.
"""

from __future__ import annotations

import contextlib
import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Query, Request, status
from provider_sdk import HealthState, LicenseRisk, ProviderKind
from provider_sdk.builtin import PROVIDER_TYPES, canonical_type
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from app.api.deps import DbSession, PaginationParams, TenantPrincipal
from app.core.config import settings
from app.core.crypto import encrypt_secret
from app.core.errors import Conflict, Forbidden, NotFound
from app.core.hardware import check_model_fit, detect_hardware
from app.core.licensing import KNOWN_MODELS, as_str_list, audit_report, is_rejected, lookup
from app.core.local_endpoints import validate_local_endpoint
from app.core.logging import get_logger
from app.core.security import mask_secret
from app.db.types import utcnow
from app.models.audit import AuditAction
from app.models.provider import (
    ModelConfig,
    ProviderConfig,
    ProviderCredential,
    ProviderKindEnum,
    Voice,
    VoiceConsent,
)
from app.schemas.common import Message, Page
from app.schemas.provider import (
    DiscoveredModel,
    InferenceTestRequest,
    InferenceTestResult,
    LicenseAuditResponse,
    ModelPublic,
    ModelWithFit,
    ProviderConfigCreate,
    ProviderConfigPublic,
    ProviderConfigUpdate,
    ProviderModelsResult,
    ProviderTestResult,
    VoiceConsentCreate,
    VoiceCreate,
    VoicePublic,
)
from app.services import audit
from app.services.feature_flags import is_enabled as flag_enabled
from app.services.provider_manager import (
    build_router_for_tenant,
    default_router,
    is_external_ai,
    license_summary,
)

router = APIRouter(prefix="/providers", tags=["providers"])


def _extra_hosts() -> tuple[str, ...]:
    """Owner-approved extra local hostnames from LOCAL_PROVIDER_EXTRA_HOSTS."""
    raw = getattr(settings, "local_provider_extra_hosts", "") or ""
    return tuple(part.strip() for part in raw.split(",") if part.strip())


def _row_is_local(meta: dict, row_is_local: bool) -> bool:
    return bool(meta.get("local", False)) or row_is_local


async def _decrypt_credential(db: AsyncSession, row: ProviderConfig) -> str | None:
    if row.credential_id is None:
        return None
    from app.models.provider import ProviderCredential

    credential = (
        await db.execute(select(ProviderCredential).where(ProviderCredential.id == row.credential_id))
    ).scalar_one_or_none()
    if credential is None:
        return None
    from app.core.crypto import decrypt_secret

    return decrypt_secret(credential.encrypted_value)


def _endpoint_reason(row: ProviderConfig) -> str | None:
    """Reject non-local targets for rows that claim to be local (write + call paths)."""
    if not row.is_local or not row.base_url:
        return None
    meta = PROVIDER_TYPES.get(canonical_type(row.provider_type), {})
    if meta.get("external"):
        return None  # governed by the external_ai flag, not the local policy
    return validate_local_endpoint(row.base_url, extra_hosts=_extra_hosts())

logger = get_logger(__name__)


# --------------------------------------------------------------------------------------
# Provider type catalogue — what the platform can be configured with
# --------------------------------------------------------------------------------------


@router.get("/types")
async def list_provider_types() -> list[dict[str, Any]]:
    """Every provider type the build supports, with its licence posture."""
    rows: list[dict[str, Any]] = []
    for key, meta in sorted(PROVIDER_TYPES.items()):
        rows.append(
            {
                "provider_type": key,
                "kind": meta["kind"].value,
                "label": meta.get("label", key),
                "local": bool(meta.get("local", False)),
                "needs_base_url": bool(meta.get("needs_base_url", False)),
                "needs_api_key": bool(meta.get("needs_api_key", False)),
                "default_base_url": meta.get("default_base_url"),
                "simulated": bool(meta.get("simulated", False)),
                "notes": meta.get("notes", ""),
            }
        )
    return rows


@router.get("/kinds")
async def list_kinds() -> list[dict[str, str]]:
    """The 12+ provider interface types required by spec §57."""
    return [
        {"kind": kind.value, "label": kind.value.replace("_", " ").title()} for kind in ProviderKind
    ]


# --------------------------------------------------------------------------------------
# Configured providers
# --------------------------------------------------------------------------------------


def _to_public(row: ProviderConfig, credential: ProviderCredential | None) -> ProviderConfigPublic:
    public = ProviderConfigPublic.model_validate(row)
    if credential is not None:
        public.has_credential = True
        public.credential_hint = credential.key_hint
    return public


@router.get("", response_model=Page[ProviderConfigPublic])
async def list_providers(
    principal: TenantPrincipal,
    db: DbSession,
    pagination: PaginationParams,
    kind: ProviderKindEnum | None = Query(default=None),
) -> Page[ProviderConfigPublic]:
    if not principal.can("provider:read"):
        raise Forbidden("missing permission provider:read")

    conditions = [
        ProviderConfig.tenant_id == principal.tenant_id,
        ProviderConfig.deleted_at.is_(None),
    ]
    if kind is not None:
        conditions.append(ProviderConfig.kind == kind)

    total = (
        await db.execute(select(func.count()).select_from(ProviderConfig).where(*conditions))
    ).scalar_one()
    rows = (
        (
            await db.execute(
                select(ProviderConfig)
                .where(*conditions)
                .order_by(ProviderConfig.kind, ProviderConfig.priority)
                .limit(pagination.limit)
                .offset(pagination.offset)
            )
        )
        .scalars()
        .all()
    )

    items: list[ProviderConfigPublic] = []
    for row in rows:
        credential: ProviderCredential | None = None
        if row.credential_id is not None:
            credential = (
                await db.execute(
                    select(ProviderCredential).where(ProviderCredential.id == row.credential_id)
                )
            ).scalar_one_or_none()
        items.append(_to_public(row, credential))

    return Page[ProviderConfigPublic](
        items=items, total=total, limit=pagination.limit, offset=pagination.offset
    )


@router.post("", response_model=ProviderConfigPublic, status_code=status.HTTP_201_CREATED)
async def create_provider(
    payload: ProviderConfigCreate,
    principal: TenantPrincipal,
    db: DbSession,
    request: Request,
) -> ProviderConfigPublic:
    if not principal.can("provider:write"):
        raise Forbidden("missing permission provider:write")

    if payload.provider_type not in PROVIDER_TYPES:
        raise Conflict(
            f"unknown provider type '{payload.provider_type}'; "
            f"see GET /providers/types for the supported list"
        )

    meta = PROVIDER_TYPES[payload.provider_type]
    expected_kind: ProviderKind = meta["kind"]
    if expected_kind.value != payload.kind.value:
        raise Conflict(
            f"provider type '{payload.provider_type}' is a {expected_kind.value} provider, "
            f"not {payload.kind.value}"
        )

    if meta.get("needs_base_url") and not (payload.base_url or meta.get("default_base_url")):
        raise Conflict(f"provider type '{payload.provider_type}' requires a base_url")
    if meta.get("needs_api_key") and not payload.api_key:
        raise Conflict(f"provider type '{payload.provider_type}' requires an api_key")

    # External AI is OFF by default and enforced here, not just in the UI: the flag is the
    # owner's spend gate, so the write path itself must refuse while it is off.
    row_is_local = payload.is_local or bool(meta.get("local", False))
    external_ai_allowed = await flag_enabled(
        db, "external_ai", tenant_id=principal.tenant_id, default=False
    )
    if not external_ai_allowed and is_external_ai(
        payload.provider_type, is_local=row_is_local
    ):
        raise Forbidden(
            "external AI is disabled: the 'external_ai' feature flag is off for this "
            "organisation. Local and scripted providers remain available."
        )

    credential_id = None
    if payload.api_key:
        # Named `new_credential`, not `credential`: the response below re-reads the credential from
        # the database into a variable of that name, and one name cannot hold both types.
        new_credential = ProviderCredential(
            tenant_id=principal.tenant_id,
            name=f"{payload.display_name} credential",
            provider_kind=payload.kind,
            encrypted_value=encrypt_secret(payload.api_key),
            key_hint=mask_secret(payload.api_key),
            created_by_id=principal.user_id,
        )
        db.add(new_credential)
        await db.flush()
        credential_id = new_credential.id

    base_url = payload.base_url or meta.get("default_base_url")

    # Local endpoints must stay local (Phase 2): a "local" row is not a licence to
    # point the server at arbitrary public URLs.
    if row_is_local and base_url and not meta.get("external"):
        reason = validate_local_endpoint(base_url, extra_hosts=_extra_hosts())
        if reason:
            raise Conflict(f"base_url rejected for a local provider: {reason}")

    row = ProviderConfig(
        tenant_id=principal.tenant_id,
        provider_type=payload.provider_type,
        kind=payload.kind,
        display_name=payload.display_name,
        base_url=base_url,
        credential_id=credential_id,
        default_model=payload.default_model,
        enabled=payload.enabled,
        priority=payload.priority,
        is_fallback=payload.is_fallback,
        fallback_order=payload.fallback_order,
        timeout_s=payload.timeout_s,
        max_concurrency=payload.max_concurrency,
        max_cost_cents_per_day=payload.max_cost_cents_per_day,
        is_local=row_is_local,
        model_path=payload.model_path,
        extra=payload.extra,
    )
    db.add(row)
    await db.flush()

    # Never persist a secret in the audit trail (spec §44).
    await audit.record(
        db,
        action=AuditAction.CREATE,
        resource_type="provider_config",
        resource_id=row.id,
        tenant_id=principal.tenant_id,
        actor_user_id=principal.user_id,
        description=f"added provider '{row.display_name}' ({row.provider_type})",
        changes=audit.scrub(
            {
                "provider_type": row.provider_type,
                "base_url": row.base_url,
                "api_key": "***" if credential_id else None,
            }
        ),
        ip_address=request.client.host if request.client else None,
    )
    await db.commit()

    credential = None
    if credential_id is not None:
        credential = (
            await db.execute(
                select(ProviderCredential).where(ProviderCredential.id == credential_id)
            )
        ).scalar_one_or_none()
    return _to_public(row, credential)


async def _load_provider(
    db: DbSession, tenant_id: uuid.UUID, provider_id: uuid.UUID
) -> ProviderConfig:
    row = (
        await db.execute(
            select(ProviderConfig).where(
                ProviderConfig.id == provider_id,
                ProviderConfig.tenant_id == tenant_id,
                ProviderConfig.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise NotFound("provider configuration not found")
    return row


@router.patch("/{provider_id}", response_model=ProviderConfigPublic)
async def update_provider(
    provider_id: uuid.UUID,
    payload: ProviderConfigUpdate,
    principal: TenantPrincipal,
    db: DbSession,
    request: Request,
) -> ProviderConfigPublic:
    if not principal.can("provider:write"):
        raise Forbidden("missing permission provider:write")

    row = await _load_provider(db, principal.tenant_id, provider_id)
    updates = payload.model_dump(exclude_unset=True)

    if "base_url" in updates and row.is_local and updates["base_url"]:
        row_meta = PROVIDER_TYPES.get(canonical_type(row.provider_type), {})
        if not row_meta.get("external"):
            reason = validate_local_endpoint(updates["base_url"], extra_hosts=_extra_hosts())
            if reason:
                raise Conflict(f"base_url rejected for a local provider: {reason}")

    if "api_key" in updates:
        api_key = updates.pop("api_key")
        if api_key:
            new_credential = ProviderCredential(
                tenant_id=principal.tenant_id,
                name=f"{row.display_name} credential",
                provider_kind=row.kind,
                encrypted_value=encrypt_secret(api_key),
                key_hint=mask_secret(api_key),
                created_by_id=principal.user_id,
            )
            db.add(new_credential)
            await db.flush()
            # Retire the old credential rather than deleting it, so the audit trail survives.
            if row.credential_id:
                old = (
                    await db.execute(
                        select(ProviderCredential).where(ProviderCredential.id == row.credential_id)
                    )
                ).scalar_one_or_none()
                if old is not None:
                    old.rotated_at = utcnow()
                    old.soft_delete()
            row.credential_id = new_credential.id

    for key, value in updates.items():
        setattr(row, key, value)

    await audit.record(
        db,
        action=AuditAction.UPDATE,
        resource_type="provider_config",
        resource_id=row.id,
        tenant_id=principal.tenant_id,
        actor_user_id=principal.user_id,
        description=f"updated provider '{row.display_name}'",
        changes=audit.scrub(updates),
        ip_address=request.client.host if request.client else None,
    )
    await db.commit()

    credential = None
    if row.credential_id is not None:
        credential = (
            await db.execute(
                select(ProviderCredential).where(ProviderCredential.id == row.credential_id)
            )
        ).scalar_one_or_none()
    return _to_public(row, credential)


@router.delete("/{provider_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_provider(
    provider_id: uuid.UUID, principal: TenantPrincipal, db: DbSession
) -> None:
    if not principal.can("provider:write"):
        raise Forbidden("missing permission provider:write")
    row = await _load_provider(db, principal.tenant_id, provider_id)
    row.soft_delete()
    await audit.record(
        db,
        action=AuditAction.DELETE,
        resource_type="provider_config",
        resource_id=row.id,
        tenant_id=principal.tenant_id,
        actor_user_id=principal.user_id,
        description=f"removed provider '{row.display_name}'",
    )


@router.post("/{provider_id}/test", response_model=ProviderTestResult)
async def test_provider(
    provider_id: uuid.UUID, principal: TenantPrincipal, db: DbSession
) -> ProviderTestResult:
    """Actually call the provider and report what happened.

    If the provider is a simulated stand-in, the result says so — it never pretends to have
    reached a real model.
    """
    if not principal.can("provider:read"):
        raise Forbidden("missing permission provider:read")

    row = await _load_provider(db, principal.tenant_id, provider_id)

    # Testing an external provider is a real call to a real API — with the flag off it must
    # not happen, or the spend gate would leak through the health-check button.
    external_ai_allowed = await flag_enabled(
        db, "external_ai", tenant_id=principal.tenant_id, default=False
    )
    if not external_ai_allowed and is_external_ai(
        row.provider_type, is_local=row.is_local
    ):
        return ProviderTestResult(
            ok=False,
            provider=row.display_name,
            detail=(
                "external AI is disabled (feature flag 'external_ai' is off); "
                "the provider was not called"
            ),
        )

    from app.core.crypto import decrypt_secret

    api_key = None
    if row.credential_id is not None:
        credential = (
            await db.execute(
                select(ProviderCredential).where(ProviderCredential.id == row.credential_id)
            )
        ).scalar_one_or_none()
        if credential is not None:
            try:
                api_key = decrypt_secret(credential.encrypted_value)
            except Exception as exc:
                return ProviderTestResult(
                    ok=False,
                    provider=row.display_name,
                    detail=f"credential could not be decrypted: {exc}",
                )

    from provider_sdk.builtin import build_provider, canonical_type

    from app.services.provider_manager import apply_app_provider_defaults

    try:
        test_config: dict[str, Any] = {
            "name": row.display_name,
            "base_url": row.base_url,
            "api_key": api_key,
            "model": row.default_model,
            "timeout_s": row.timeout_s,
            **({"model_path": row.model_path} if row.model_path else {}),
            **(row.extra or {}),
        }
        apply_app_provider_defaults(canonical_type(row.provider_type), test_config)
        provider = build_provider(canonical_type(row.provider_type), test_config)
    except Exception as exc:
        return ProviderTestResult(ok=False, provider=row.display_name, detail=str(exc))

    import time

    started = time.perf_counter()
    try:
        health = await provider.health()
        latency_ms = (time.perf_counter() - started) * 1000
        row.last_health_state = health.state.value
        row.last_health_detail = health.detail
        row.last_health_at = utcnow()
        row.last_latency_ms = latency_ms
        await db.commit()

        info = provider.info()
        detail = health.detail
        if info.simulated:
            detail = f"{detail} [SIMULATED STAND-IN — not a real model]"
        return ProviderTestResult(
            ok=health.state == HealthState.HEALTHY,
            provider=row.display_name,
            latency_ms=round(latency_ms, 2),
            detail=detail,
            model=row.default_model,
            requested_model=row.default_model,
        )
    except Exception as exc:
        latency_ms = (time.perf_counter() - started) * 1000
        row.last_health_state = "down"
        row.last_health_detail = str(exc)
        row.last_health_at = utcnow()
        row.last_latency_ms = latency_ms
        await db.commit()
        return ProviderTestResult(
            ok=False,
            provider=row.display_name,
            latency_ms=round(latency_ms, 2),
            detail=str(exc),
        )


# --------------------------------------------------------------------------------------
# Phase 2 — runtime model discovery and genuine inference testing
# --------------------------------------------------------------------------------------


async def _runtime_client(row: ProviderConfig, db: AsyncSession):
    """Build the provider for a runtime call, with endpoint policy + external gate.

    Returns ``(provider, error_detail)`` — exactly one of them is None.
    """
    reason = _endpoint_reason(row)
    if reason:
        return None, f"endpoint rejected: {reason}"

    api_key = await _decrypt_credential(db, row)
    from provider_sdk.builtin import build_provider, canonical_type

    from app.services.provider_manager import apply_app_provider_defaults

    try:
        build_config: dict[str, Any] = {
            "name": row.display_name,
            "base_url": row.base_url,
            "api_key": api_key,
            "model": row.default_model,
            "timeout_s": row.timeout_s,
            **({"model_path": row.model_path} if row.model_path else {}),
            **(row.extra or {}),
        }
        apply_app_provider_defaults(canonical_type(row.provider_type), build_config)
        provider = build_provider(canonical_type(row.provider_type), build_config)
    except Exception as exc:
        return None, str(exc)
    return provider, None


@router.get("/{provider_id}/models", response_model=ProviderModelsResult)
async def discover_provider_models(
    provider_id: uuid.UUID, principal: TenantPrincipal, db: DbSession
) -> ProviderModelsResult:
    """List the models a local runtime actually serves (Phase 2 model discovery).

    Uses the OpenAI-compatible ``GET {base}/models`` dialect — shared by Ollama
    (``/v1/models``) and llama.cpp server — and enriches Ollama results with the
    native ``/api/tags`` payload (size, family, quantization) when reachable.
    Never returns credentials; ``endpoint`` is the owner's own base_url.
    """
    if not principal.can("provider:read"):
        raise Forbidden("missing permission provider:read")

    row = await _load_provider(db, principal.tenant_id, provider_id)

    from app.services.feature_flags import is_enabled as flag_enabled

    external_ai_allowed = await flag_enabled(
        db, "external_ai", tenant_id=principal.tenant_id, default=False
    )
    if not external_ai_allowed and is_external_ai(row.provider_type, is_local=row.is_local):
        return ProviderModelsResult(
            discovery="failed",
            provider=row.display_name,
            endpoint=row.base_url or "",
            detail="external AI is disabled (feature flag 'external_ai' is off)",
        )

    reason = _endpoint_reason(row)
    if reason:
        return ProviderModelsResult(
            discovery="failed",
            provider=row.display_name,
            endpoint=row.base_url or "",
            detail=f"endpoint rejected: {reason}",
            manual_entry_required=True,
        )

    base = (row.base_url or "").rstrip("/")
    if not base:
        return ProviderModelsResult(
            discovery="failed",
            provider=row.display_name,
            endpoint="",
            detail="no base_url configured",
            manual_entry_required=True,
        )

    import httpx

    models: list[DiscoveredModel] = []
    detail = ""
    discovery = "failed"

    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(10.0, connect=5.0)) as client:
            resp = await client.get(f"{base}/models")
            if resp.status_code == 404 or resp.status_code == 405:
                discovery = "unsupported"
                detail = (
                    "this server does not expose GET /models — enter the exact model "
                    "id manually in the provider configuration"
                )
            elif resp.status_code >= 400:
                detail = f"GET /models -> HTTP {resp.status_code}"
            else:
                payload = resp.json()
                discovery = "ok"
                for entry in payload.get("data") or payload.get("models") or []:
                    mid = str(entry.get("id") or entry.get("name") or "").strip()
                    if not mid:
                        continue
                    details = entry.get("details") or {}
                    models.append(
                        DiscoveredModel(
                            id=mid,
                            name=str(entry.get("name") or mid),
                            size_bytes=entry.get("size") or details.get("size"),
                            family=details.get("family") or entry.get("family"),
                            quantization=details.get("quantization") or entry.get("quantization"),
                            source="openai_models",
                        )
                    )

            # Ollama enrichment via the native tags endpoint (root minus /v1).
            if canonical_type_safe(row.provider_type) == "ollama":
                root = base[:-3] if base.endswith("/v1") else base
                try:
                    tags = await client.get(f"{root}/api/tags")
                    if tags.status_code < 400:
                        native = {
                            str(m.get("name") or ""): m
                            for m in tags.json().get("models") or []
                        }
                        for model in models:
                            info = native.get(model.id) or native.get(model.name) or {}
                            if info:
                                model.size_bytes = model.size_bytes or info.get("size")
                                det = info.get("details") or {}
                                model.family = model.family or det.get("family")
                                model.quantization = (
                                    model.quantization or det.get("quantization")
                                )
                                model.source = "ollama_tags"
                        # Models present in tags but missing from /v1/models.
                        known = {m.id for m in models}
                        for name, info in native.items():
                            if name and name not in known:
                                det = info.get("details") or {}
                                models.append(
                                    DiscoveredModel(
                                        id=name,
                                        name=name,
                                        size_bytes=info.get("size"),
                                        family=det.get("family"),
                                        quantization=det.get("quantization"),
                                        source="ollama_tags",
                                    )
                                )
                except httpx.HTTPError:
                    pass
    except httpx.HTTPError as exc:
        detail = f"cannot reach {base}/models ({type(exc).__name__})"
        discovery = "failed"

    if discovery == "ok" and not models:
        detail = "the server answered but reported no models"
        discovery = "ok"
    elif discovery == "ok":
        detail = f"{len(models)} model(s) found"

    return ProviderModelsResult(
        discovery=discovery,
        provider=row.display_name,
        endpoint=base,
        detail=detail,
        models=models,
        manual_entry_required=discovery != "ok",
    )


def canonical_type_safe(provider_type: str) -> str:
    from provider_sdk.builtin import canonical_type

    return canonical_type(provider_type)


@router.post("/{provider_id}/inference-test", response_model=InferenceTestResult)
async def inference_test_provider(
    provider_id: uuid.UUID,
    payload: InferenceTestRequest,
    principal: TenantPrincipal,
    db: DbSession,
) -> InferenceTestResult:
    """A genuine generation request — the only honest proof a model works.

    Distinct from POST /{id}/test (an HTTP health ping). The result is persisted
    to ``provider_configs.last_inference`` so the Model Manager can show
    "real inference verified" vs "connected, inference not yet tested".
    """
    if not principal.can("provider:read"):
        raise Forbidden("missing permission provider:read")

    row = await _load_provider(db, principal.tenant_id, provider_id)

    from app.services.feature_flags import is_enabled as flag_enabled

    external_ai_allowed = await flag_enabled(
        db, "external_ai", tenant_id=principal.tenant_id, default=False
    )
    if not external_ai_allowed and is_external_ai(row.provider_type, is_local=row.is_local):
        return InferenceTestResult(
            ok=False,
            provider=row.display_name,
            detail=(
                "external AI is disabled (feature flag 'external_ai' is off); "
                "the provider was not called"
            ),
        )

    if row.kind.value != "llm":
        return InferenceTestResult(
            ok=False,
            provider=row.display_name,
            detail=f"inference testing applies to LLM providers, not {row.kind.value}",
        )

    provider, build_error = await _runtime_client(row, db)
    if provider is None:
        return InferenceTestResult(ok=False, provider=row.display_name, detail=build_error or "")

    from provider_sdk import ChatMessage, LLMRequest

    model = payload.model or row.default_model
    request = LLMRequest(
        messages=[ChatMessage.user(payload.prompt)],
        model=model,
        temperature=0.2,
        max_tokens=64,
        timeout_s=min(float(row.timeout_s or 20.0), 30.0),
    )

    import time as _time

    started = _time.perf_counter()
    try:
        response = await provider.generate(request)
        latency_ms = (_time.perf_counter() - started) * 1000
        reply = ((response.message.content or "") if response.message else "").strip()
        info = provider.info()
        usage = getattr(response, "usage", None)
        result = InferenceTestResult(
            ok=bool(reply),
            provider=row.display_name,
            model=response.model or model,
            reply_preview=reply[:200],
            latency_ms=round(latency_ms, 2),
            prompt_tokens=getattr(usage, "prompt_tokens", None),
            completion_tokens=getattr(usage, "completion_tokens", None),
            simulated=bool(getattr(info, "simulated", False)),
            detail="genuine inference succeeded" if reply else "the model returned no text",
            recorded=True,
        )
    except Exception as exc:  # ProviderError and transport errors both land here
        latency_ms = (_time.perf_counter() - started) * 1000
        result = InferenceTestResult(
            ok=False,
            provider=row.display_name,
            model=model,
            latency_ms=round(latency_ms, 2),
            detail=str(exc)[:500],
            recorded=True,
        )

    row.last_inference_at = utcnow()
    row.last_inference = {
        "ok": result.ok,
        "model": result.model,
        "latency_ms": result.latency_ms,
        "completion_tokens": result.completion_tokens,
        "simulated": result.simulated,
        "detail": result.detail[:300],
    }
    await db.commit()
    with contextlib.suppress(Exception):  # closing a client must never fail the response
        await provider.aclose()
    return result


# --------------------------------------------------------------------------------------
# Model catalogue
# --------------------------------------------------------------------------------------


@router.get("/models", response_model=Page[ModelWithFit])
async def list_models(
    principal: TenantPrincipal,
    db: DbSession,
    pagination: PaginationParams,
    kind: ProviderKindEnum | None = Query(default=None),
    only_fitting: bool = Query(default=False),
) -> Page[ModelWithFit]:
    """Models with a hardware-fit verdict and a commercial-licence verdict attached.

    Both verdicts are computed here rather than in the UI so a client cannot accidentally offer
    a model that cannot run or cannot legally be sold (ADR-008, D-015).
    """
    if not principal.can("provider:read"):
        raise Forbidden("missing permission provider:read")

    # Annotated explicitly: `a | b` is an OperatorExpression while `a == b` is a ColumnElement,
    # so inferring the list type from its first element rejects every later `append`.
    conditions: list[ColumnElement[bool]] = [
        (ModelConfig.tenant_id == principal.tenant_id) | (ModelConfig.tenant_id.is_(None)),
        ModelConfig.deleted_at.is_(None),
    ]
    if kind is not None:
        conditions.append(ModelConfig.kind == kind)

    rows = (
        (
            await db.execute(
                select(ModelConfig)
                .where(*conditions)
                .order_by(ModelConfig.kind, ModelConfig.model_key)
            )
        )
        .scalars()
        .all()
    )

    hardware = detect_hardware()
    items: list[ModelWithFit] = []
    for row in rows:
        fit = check_model_fit(
            model_key=row.model_key,
            min_ram_gb=row.min_ram_gb,
            min_vram_gb=row.min_vram_gb,
            report=hardware,
        )
        blocked = is_rejected(row.model_key) or not row.commercial_allowed
        blocked_commercially = blocked and settings.commercial_mode

        # Build the response in one step. Validating `ModelWithFit` from the ORM row and *then*
        # assigning `fits_hardware` / `fit_reason` cannot work: both are required fields, so
        # validation fails before the assignment is reached. That was a 500 on this endpoint.
        item = ModelWithFit(
            **ModelPublic.model_validate(row).model_dump(),
            fits_hardware=fit.fits,
            fit_reason=fit.reason,
            blocked_commercially=blocked_commercially,
            blocked_reason=(
                f"licence class {row.license_risk}: "
                f"{row.license_notes or 'not cleared for commercial use'}"
                if blocked_commercially
                else None
            ),
        )
        if only_fitting and not fit.fits:
            continue
        items.append(item)

    total = len(items)
    return Page[ModelWithFit](
        items=items[pagination.offset : pagination.offset + pagination.limit],
        total=total,
        limit=pagination.limit,
        offset=pagination.offset,
    )


@router.get("/models/licence-audit", response_model=LicenseAuditResponse)
async def model_licence_audit(principal: TenantPrincipal, db: DbSession) -> LicenseAuditResponse:
    """The licence gate's own view of the world (spec §6, §64).

    Note the two sources, which are deliberately different and were previously indistinguishable
    in the response:

    * ``rejected``, ``known_models`` and ``warnings`` describe the **registry** — what the platform
      knows about, whether or not anyone has wired it up.
    * ``high_risk`` and ``attribution_required`` describe the **providers this tenant has
      configured**. They are the actionable set: a HIGH-risk model nobody has attached cannot
      affect this deployment today.

    On a fresh install with no providers configured the second pair is legitimately empty, which
    used to read as "your licence posture is clean" when the registry in fact contains four
    HIGH/BLOCKER models and seven attribution obligations. ``warnings`` now carries that registry
    view, so the empty lists are no longer the whole story.
    """
    report = audit_report(commercial_mode=settings.commercial_mode)
    built = await build_router_for_tenant(db, principal.tenant_id)

    high_risk = [
        entry["name"]
        for entry in license_summary(built.router)
        if entry["risk"] in (LicenseRisk.HIGH.value, LicenseRisk.BLOCKER.value)
    ]
    attribution = [
        entry["name"] for entry in license_summary(built.router) if entry["attribution_required"]
    ]

    return LicenseAuditResponse(
        commercial_mode=settings.commercial_mode,
        development_mode=settings.development_mode,
        rejected=as_str_list(report.get("rejected")),
        high_risk=high_risk,
        attribution_required=attribution,
        known_models=len(KNOWN_MODELS),
        warnings=as_str_list(report.get("warnings")),
    )


@router.get("/models/{model_key}")
async def get_model(model_key: str, principal: TenantPrincipal) -> dict[str, Any]:
    """Explain a single model key: licence, provenance and fit."""
    if not principal.can("provider:read"):
        raise Forbidden("missing permission provider:read")

    licence = lookup(model_key)
    fit = check_model_fit(model_key=model_key)
    if licence is None:
        raise NotFound(f"model '{model_key}' is not in the known-model registry")

    return {
        "model_key": model_key,
        "code_license": licence.code_license,
        "weights_license": licence.weights_license,
        "commercial_allowed": licence.commercial_allowed,
        # `RiskLevel` is a `Literal["LOW", "MEDIUM", "HIGH", "BLOCKER"]`, i.e. already a plain
        # string. This read `licence.risk.value`, which raised AttributeError and made the whole
        # endpoint return 500 for every model key.
        "risk": licence.risk,
        "attribution_required": licence.attribution_required,
        # The dataclass field is `note`, singular. `notes` (plural) is the name on the *schema*
        # `LicenseInfo`, which is what made the mistake easy to write and hard to see — the
        # endpoint 500'd either way.
        "notes": licence.note,
        "rejected": is_rejected(model_key),
        "fits_hardware": fit.fits,
        "fit_reason": fit.reason,
        "recommended_quantisation": fit.recommended_quantisation,
    }


# --------------------------------------------------------------------------------------
# Voices — Voice Lab
# --------------------------------------------------------------------------------------


@router.get("/voices", response_model=Page[VoicePublic])
async def list_voices(
    principal: TenantPrincipal,
    db: DbSession,
    pagination: PaginationParams,
    language: str | None = Query(default=None, max_length=8),
    commercial_only: bool = Query(default=False),
) -> Page[VoicePublic]:
    if not principal.can("voice:read"):
        raise Forbidden("missing permission voice:read")

    conditions: list[ColumnElement[bool]] = [
        (Voice.tenant_id == principal.tenant_id) | (Voice.tenant_id.is_(None)),
        Voice.deleted_at.is_(None),
    ]
    if language:
        conditions.append(Voice.language == language)
    if commercial_only:
        conditions.append(Voice.commercial_allowed.is_(True))

    total = (
        await db.execute(select(func.count()).select_from(Voice).where(*conditions))
    ).scalar_one()
    rows = (
        (
            await db.execute(
                select(Voice)
                .where(*conditions)
                .order_by(Voice.language, Voice.name)
                .limit(pagination.limit)
                .offset(pagination.offset)
            )
        )
        .scalars()
        .all()
    )

    return Page[VoicePublic](
        items=[VoicePublic.model_validate(row) for row in rows],
        total=total,
        limit=pagination.limit,
        offset=pagination.offset,
    )


@router.post("/voices", response_model=VoicePublic, status_code=status.HTTP_201_CREATED)
async def create_voice(
    payload: VoiceCreate, principal: TenantPrincipal, db: DbSession, request: Request
) -> VoicePublic:
    if not principal.can("voice:write"):
        raise Forbidden("missing permission voice:write")

    if payload.commercial_allowed and payload.license_risk == "BLOCKER":
        raise Conflict(
            "a voice cannot be marked commercial_allowed while its risk class is BLOCKER"
        )
    if payload.commercial_allowed and payload.code_license == "UNVERIFIED":
        raise Conflict("verify the code licence before marking a voice as commercially usable")

    existing = (
        await db.execute(
            select(Voice).where(
                Voice.tenant_id == principal.tenant_id, Voice.voice_id == payload.voice_id
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        raise Conflict(f"voice '{payload.voice_id}' already exists")

    voice = Voice(tenant_id=principal.tenant_id, **payload.model_dump())
    db.add(voice)
    await db.flush()

    await audit.record(
        db,
        action=AuditAction.CREATE,
        resource_type="voice",
        resource_id=voice.id,
        tenant_id=principal.tenant_id,
        actor_user_id=principal.user_id,
        description=f"registered voice '{voice.name}' ({voice.language})",
        changes={"code_license": voice.code_license, "risk": voice.license_risk},
        ip_address=request.client.host if request.client else None,
    )
    await db.commit()
    return VoicePublic.model_validate(voice)


@router.post("/voices/{voice_id}/preview")
async def preview_voice(
    voice_id: uuid.UUID,
    principal: TenantPrincipal,
    db: DbSession,
    text: Annotated[
        str, Query(min_length=1, max_length=500)
    ] = "Guten Tag, wie kann ich Ihnen helfen?",
    language: Annotated[str, Query(max_length=8)] = "de",
) -> dict[str, Any]:
    """Synthesise a short sample through the configured TTS provider.

    Returns base64 audio when a real engine is configured. When only the stand-in tone generator
    is available, it says so and returns no audio rather than a misleading silent file.
    """
    if not principal.can("voice:read"):
        raise Forbidden("missing permission voice:read")

    voice = (
        await db.execute(
            select(Voice).where(
                Voice.id == voice_id,
                (Voice.tenant_id == principal.tenant_id) | (Voice.tenant_id.is_(None)),
            )
        )
    ).scalar_one_or_none()
    if voice is None:
        raise NotFound("voice not found")

    built = await build_router_for_tenant(db, principal.tenant_id)
    try:
        tts = built.router.chain(ProviderKind.TTS)
    except Exception:
        tts = []

    if not tts:
        return {
            "voice_id": voice.voice_id,
            "audio_base64": None,
            "content_type": None,
            "simulated": True,
            "detail": (
                "no TTS provider is configured; the built-in stand-in produces no speech audio. "
                "Install sherpa-onnx (Apache-2.0) or configure an external TTS provider."
            ),
        }

    provider = tts[0]
    info = provider.info()
    try:
        import base64
        import time

        from provider_sdk import SynthesisRequest

        request_obj = SynthesisRequest(
            text=text,
            voice_id=voice.voice_id,
            language=language,
            speed=voice.default_speed,
        )
        started = time.perf_counter()
        audio = await provider.synthesize(request_obj)
        elapsed_ms = (time.perf_counter() - started) * 1000

        return {
            "voice_id": voice.voice_id,
            "audio_base64": base64.b64encode(audio).decode("ascii") if audio else None,
            "content_type": "audio/pcm",
            "bytes": len(audio),
            "latency_ms": round(elapsed_ms, 2),
            "simulated": info.simulated,
            "provider": info.name,
            "detail": (
                "simulated stand-in output — this is not intelligible speech"
                if info.simulated
                else f"rendered by {info.name}"
            ),
        }
    except Exception as exc:
        from provider_sdk.builtin.piper_worker import WorkerBusy

        busy = isinstance(exc, WorkerBusy)
        return {
            "voice_id": voice.voice_id,
            "audio_base64": None,
            "content_type": None,
            "simulated": info.simulated,
            "provider": info.name,
            **({"code": "tts_busy"} if busy else {}),
            "detail": (
                f"speech worker busy: {exc}" if busy else f"synthesis failed: {exc}"
            ),
        }
    finally:
        # Releases a persistent-worker lease taken for this preview (no-op in legacy
        # mode); the active conversation's worker is never held by a preview.
        with contextlib.suppress(Exception):
            await provider.aclose()


# --------------------------------------------------------------------------------------
# Voice cloning consent (spec §36)
# --------------------------------------------------------------------------------------


@router.get("/voice-consents")
async def list_voice_consents(principal: TenantPrincipal, db: DbSession) -> list[dict[str, Any]]:
    if not principal.can("voice:read"):
        raise Forbidden("missing permission voice:read")
    rows = (
        (
            await db.execute(
                select(VoiceConsent)
                .where(VoiceConsent.tenant_id == principal.tenant_id)
                .order_by(VoiceConsent.created_at.desc())
            )
        )
        .scalars()
        .all()
    )
    return [
        {
            "id": str(row.id),
            "voice_owner_name": row.voice_owner_name,
            "voice_owner_email": row.voice_owner_email,
            "consent_scope": row.consent_scope,
            "evidence_url": row.evidence_url,
            "signed_at": row.signed_at.isoformat() if row.signed_at else None,
            "expires_at": row.expires_at.isoformat() if row.expires_at else None,
            "revoked_at": row.revoked_at.isoformat() if row.revoked_at else None,
            "is_valid": row.revoked_at is None,
        }
        for row in rows
    ]


@router.post("/voice-consents", status_code=status.HTTP_201_CREATED)
async def create_voice_consent(
    payload: VoiceConsentCreate,
    principal: TenantPrincipal,
    db: DbSession,
    request: Request,
) -> dict[str, Any]:
    """Record consent before any cloned voice may be used. Cloning without this is refused."""
    if not principal.can("voice:write"):
        raise Forbidden("missing permission voice:write")

    consent = VoiceConsent(
        tenant_id=principal.tenant_id,
        voice_owner_name=payload.voice_owner_name,
        voice_owner_email=payload.voice_owner_email,
        consent_scope=payload.consent_scope,
        consent_text=payload.consent_text,
        evidence_url=payload.evidence_url,
        signed_at=utcnow(),
        expires_at=payload.expires_at,
        recorded_by_id=principal.user_id,
    )
    db.add(consent)
    await db.flush()

    await audit.record(
        db,
        action=AuditAction.CREATE,
        resource_type="voice_consent",
        resource_id=consent.id,
        tenant_id=principal.tenant_id,
        actor_user_id=principal.user_id,
        description=f"recorded voice consent for {consent.voice_owner_name}",
        ip_address=request.client.host if request.client else None,
    )
    await db.commit()
    return {
        "id": str(consent.id),
        "signed_at": consent.signed_at.isoformat() if consent.signed_at else None,
    }


@router.delete("/voice-consents/{consent_id}", response_model=Message)
async def revoke_voice_consent(
    consent_id: uuid.UUID, principal: TenantPrincipal, db: DbSession
) -> Message:
    """Revoke consent and disable any voice that depended on it."""
    if not principal.can("voice:write"):
        raise Forbidden("missing permission voice:write")

    consent = (
        await db.execute(
            select(VoiceConsent).where(
                VoiceConsent.id == consent_id, VoiceConsent.tenant_id == principal.tenant_id
            )
        )
    ).scalar_one_or_none()
    if consent is None:
        raise NotFound("consent record not found")

    consent.revoked_at = utcnow()

    dependents = (
        (await db.execute(select(Voice).where(Voice.consent_id == consent_id))).scalars().all()
    )
    for voice in dependents:
        voice.enabled = False

    await audit.record(
        db,
        action=AuditAction.UPDATE,
        resource_type="voice_consent",
        resource_id=consent.id,
        tenant_id=principal.tenant_id,
        actor_user_id=principal.user_id,
        description=f"revoked voice consent for {consent.voice_owner_name}",
        changes={"disabled_voices": [v.voice_id for v in dependents]},
    )
    await db.commit()
    return Message(message=f"consent revoked; {len(dependents)} dependent voice(s) disabled")


# --------------------------------------------------------------------------------------
# Live licence view of the running router
# --------------------------------------------------------------------------------------


@router.get("/live")
async def live_providers(principal: TenantPrincipal, db: DbSession) -> dict[str, Any]:
    """What the router actually has registered right now, and why each one is or is not usable."""
    if not principal.can("provider:read"):
        raise Forbidden("missing permission provider:read")

    built = await build_router_for_tenant(db, principal.tenant_id)
    health = await built.router.health_all()
    return {
        "commercial_mode": settings.commercial_mode,
        "providers": license_summary(built.router),
        "health": {name: state.value for name, state in health.items()},
        "routes": {kind.value: names for kind, names in built.routes.items()},
        "config_failures": built.failures,
    }


@router.get("/defaults")
async def built_in_defaults() -> dict[str, Any]:
    """The zero-configuration provider set — what works with no admin input at all."""
    router_ = default_router()
    return {
        "providers": [
            {
                "name": provider.info().name,
                "kind": provider.info().kind.value,
                "simulated": provider.info().simulated,
                "is_local": provider.info().is_local,
                "notes": provider.info().license.notes,
            }
            for provider in router_.all_providers()
        ],
        "explanation": (
            "These stand-ins make the platform fully exercisable with zero downloads and zero "
            "paid APIs. Every one of them reports simulated=True so no result is ever mistaken "
            "for real model output."
        ),
    }
