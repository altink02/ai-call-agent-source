"""Builds live provider instances from database configuration.

This is the bridge between the admin's Model & Provider Center and the runtime
:class:`~provider_sdk.ProviderRouter`. It is the only place where DB rows become provider objects,
so licence gating and health caching happen exactly once.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from provider_sdk import (
    HealthState,
    LicenseInfo,
    LicenseRisk,
    ProviderKind,
    ProviderRoute,
    ProviderRouter,
)
from provider_sdk.builtin import PROVIDER_TYPES, build_provider, canonical_type
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.crypto import decrypt_secret
from app.core.logging import get_logger
from app.models.provider import ProviderConfig, ProviderKindEnum

logger = get_logger(__name__)


#: Mapping between the persisted enum and the SDK enum.
KIND_MAP: dict[ProviderKindEnum, ProviderKind] = {
    ProviderKindEnum.LLM: ProviderKind.LLM,
    ProviderKindEnum.STT: ProviderKind.STT,
    ProviderKindEnum.TTS: ProviderKind.TTS,
    ProviderKindEnum.EMBEDDING: ProviderKind.EMBEDDING,
    ProviderKindEnum.RERANKER: ProviderKind.RERANKER,
    ProviderKindEnum.VAD: ProviderKind.VAD,
    ProviderKindEnum.TURN_DETECTOR: ProviderKind.TURN_DETECTOR,
    ProviderKindEnum.TELEPHONY: ProviderKind.TELEPHONY,
    ProviderKindEnum.STORAGE: ProviderKind.STORAGE,
    ProviderKindEnum.MESSAGING: ProviderKind.MESSAGING,
    ProviderKindEnum.CALENDAR: ProviderKind.CALENDAR,
    ProviderKindEnum.CRM: ProviderKind.CRM,
}


#: Kinds whose inference can run off-host — the surface the external-AI gate covers.
#: Storage, messaging, telephony, VAD and turn detection are infrastructure, not AI
#: inference, and are never gated by the ``external_ai`` flag.
AI_INFERENCE_KINDS: frozenset[ProviderKind] = frozenset(
    {
        ProviderKind.LLM,
        ProviderKind.STT,
        ProviderKind.TTS,
        ProviderKind.EMBEDDING,
        ProviderKind.RERANKER,
    }
)


def is_external_ai(provider_type: str, *, is_local: bool) -> bool:
    """True when a provider configuration would send AI inference off this host.

    Two ways in, both deliberate:

    * the type is one of the curated paid APIs (``external: True`` in the SDK catalogue —
      OpenAI, DeepSeek, Mistral), which is external regardless of what the row claims; or
    * the kind is AI inference and the operator declared the endpoint ``is_local=False``
      (an OpenAI-compatible URL that is not running on this machine).

    Local models, scripted stand-ins, hashing embeddings, VAD heuristics and every
    non-AI kind answer False — the flag must not block the zero-configuration path.
    """
    meta = PROVIDER_TYPES.get(canonical_type(provider_type))
    if meta is None:
        return False
    if meta.get("kind") not in AI_INFERENCE_KINDS:
        return False
    if meta.get("external"):
        return True
    return not is_local


@dataclass(slots=True)
class BuiltRouter:
    router: ProviderRouter
    routes: dict[ProviderKind, list[str]]
    failures: list[str]


def default_router(*, include_scripted: bool = True) -> ProviderRouter:
    """A router with sane defaults, used when a tenant has configured nothing.

    This is what makes "it works out of the box with zero paid APIs" true: on any machine, the
    platform has a working LLM (scripted stand-in), VAD (energy), embedding (hashing), storage
    (local) and messaging (console) without a single download.
    """
    router = ProviderRouter(
        commercial_mode=settings.commercial_mode,
        development_mode=settings.development_mode,
    )

    local_storage = build_provider(
        "local_storage",
        {"root": str(settings.storage_local_root), "signing_key": settings.secret_key},
    )
    router.register(local_storage)
    router.register_route(ProviderRoute("local-storage", ProviderKind.STORAGE, priority=10))

    router.register(build_provider("console_messaging", {}))
    router.register_route(ProviderRoute("console-messaging", ProviderKind.MESSAGING, priority=10))

    # VAD: Silero when the model is present, energy heuristic otherwise. Both are registered so
    # the router can fall through automatically.
    router.register(
        build_provider("silero_vad", {"model_path": str(settings.model_dir / "silero_vad.onnx")})
    )
    router.register(build_provider("energy_vad", {}))
    router.register_route(ProviderRoute("silero-vad", ProviderKind.VAD, priority=10))
    router.register_route(
        ProviderRoute("energy-vad", ProviderKind.VAD, priority=90, is_fallback=True)
    )

    # Embeddings: hashing works everywhere; a real model can be configured by the admin.
    router.register(build_provider("hashing_embedding", {"dimensions": 1024}))
    router.register_route(
        ProviderRoute("hashing-embedding", ProviderKind.EMBEDDING, priority=100, is_fallback=True)
    )

    if include_scripted:
        router.register(build_provider("scripted", {"latency_ms": 40.0, "token_delay_ms": 12.0}))
        router.register_route(
            ProviderRoute("scripted", ProviderKind.LLM, priority=1000, is_fallback=True)
        )

    return router


def apply_app_provider_defaults(provider_type: str, config: dict[str, Any]) -> None:
    """Inject app-level (settings/.env) provider defaults a row config may not carry.

    The persistent-Piper switch lives in Settings so one documented setting —
    ``PIPER_TTS_MODE`` in the environment or ``.env`` — governs every construction
    path (router rows, provider test, preview). An explicit value in the row's
    ``extra`` config still wins (setdefault semantics).
    """
    if provider_type == "faster_whisper":
        # V2.2 Phase B: deployment-level decoding knobs (Settings), injected
        # the same way as the Piper switches — an explicit row value wins.
        config.setdefault("beam_size", settings.stt_beam_size)
        config.setdefault("cpu_threads", settings.stt_cpu_threads)
        return
    if provider_type != "piper":
        return
    config.setdefault("mode", settings.piper_tts_mode)
    config.setdefault("worker_idle_s", settings.piper_worker_idle_s)
    if settings.piper_worker_temp_dir:
        config.setdefault("temp_dir", settings.piper_worker_temp_dir)


async def build_router_for_tenant(
    db: AsyncSession,
    tenant_id: uuid.UUID | None,
    *,
    include_scripted: bool = True,
) -> BuiltRouter:
    """Compose a router from the tenant's provider configs plus the built-in defaults.

    Tenant rows take priority; the built-in defaults remain as last-resort fallbacks so a
    misconfigured tenant degrades rather than breaking entirely.
    """
    router = default_router(include_scripted=include_scripted)
    routes: dict[ProviderKind, list[str]] = {}
    failures: list[str] = []

    # The external-AI gate is enforced here as well as at the write path: rows may exist
    # from before the flag was turned off (or seeded by a fixture), and none of them may
    # route a single token to a paid API while the flag is off.
    from app.services.feature_flags import is_enabled as flag_enabled

    external_ai_allowed = await flag_enabled(
        db, "external_ai", tenant_id=tenant_id, default=False
    )

    if tenant_id is not None:
        rows = (
            (
                await db.execute(
                    select(ProviderConfig).where(
                        ProviderConfig.tenant_id == tenant_id,
                        ProviderConfig.deleted_at.is_(None),
                    )
                )
            )
            .scalars()
            .all()
        )
    else:
        rows = (
            (
                await db.execute(
                    select(ProviderConfig).where(
                        ProviderConfig.tenant_id.is_(None),
                        ProviderConfig.deleted_at.is_(None),
                    )
                )
            )
            .scalars()
            .all()
        )

    for row in rows:
        if not row.enabled:
            continue
        provider_type = canonical_type(row.provider_type)
        meta = PROVIDER_TYPES.get(provider_type)
        if meta is None:
            failures.append(f"{row.display_name}: unknown provider type '{row.provider_type}'")
            continue

        if not external_ai_allowed and is_external_ai(
            provider_type, is_local=row.is_local
        ):
            failures.append(
                f"{row.display_name}: external AI is disabled (feature flag "
                "'external_ai' is off); provider not registered"
            )
            continue

        api_key: str | None = None
        if row.credential_id is not None:
            from app.models.provider import ProviderCredential

            credential = (
                await db.execute(
                    select(ProviderCredential).where(ProviderCredential.id == row.credential_id)
                )
            ).scalar_one_or_none()
            if credential is not None:
                try:
                    api_key = decrypt_secret(credential.encrypted_value)
                except Exception as exc:
                    failures.append(
                        f"{row.display_name}: credential could not be decrypted ({exc})"
                    )
                    continue

        config: dict[str, Any] = {
            "name": _unique_name(row),
            "base_url": row.base_url,
            "api_key": api_key,
            "model": row.default_model,
            "timeout_s": row.timeout_s,
            **({"model_path": row.model_path} if row.model_path else {}),
            **(row.extra or {}),
        }
        apply_app_provider_defaults(provider_type, config)

        try:
            provider = build_provider(provider_type, config)
        except Exception as exc:
            failures.append(f"{row.display_name}: {exc}")
            continue

        kind = KIND_MAP.get(row.kind)
        if kind is None:
            failures.append(f"{row.display_name}: unsupported kind '{row.kind}'")
            continue

        router.register(provider)
        router.register_route(
            ProviderRoute(
                name=provider.name,
                kind=kind,
                priority=row.priority,
                enabled=row.enabled,
                is_fallback=row.is_fallback,
                max_cost_usd=(
                    row.max_cost_cents_per_day / 100 if row.max_cost_cents_per_day else None
                ),
                tenant_id=str(tenant_id) if tenant_id else None,
            )
        )
        routes.setdefault(kind, []).append(provider.name)

        # The scripted stand-in must always stay last so a real provider always wins —
        # and it must not exist at all when the caller asked for a real-only router
        # (the owner playground; Phase 2: no silent scripted fallback).
        if kind is ProviderKind.LLM and include_scripted:
            router.register_route(
                ProviderRoute("scripted", kind, priority=10_000, is_fallback=True)
            )

    return BuiltRouter(router=router, routes=routes, failures=failures)


def _unique_name(row: ProviderConfig) -> str:
    """Provider instance name must be unique inside one router."""
    base = f"{canonical_type(row.provider_type)}:{row.display_name}"
    return base.replace(" ", "_")[:120]


def license_summary(router: ProviderRouter) -> list[dict[str, Any]]:
    """Licence posture of everything currently registered — powers the admin licence page."""
    rows: list[dict[str, Any]] = []
    for provider in router.all_providers():
        info = provider.info()
        allowed, reason = router.licence_ok(provider)
        rows.append(
            {
                "name": info.name,
                "kind": info.kind.value,
                "deployment": info.deployment.value,
                "code_license": info.license.code_license,
                "weights_license": info.license.weights_license,
                "commercial_allowed": info.license.commercial_allowed,
                "risk": info.license.risk.value,
                "attribution_required": info.license.attribution_required,
                "notes": info.license.notes,
                "allowed_here": allowed,
                "reason": reason,
            }
        )
    return sorted(rows, key=lambda r: (r["kind"], r["name"]))


async def health_report(router: ProviderRouter) -> dict[str, HealthState]:
    return await router.health_all()


def empty_license_info() -> LicenseInfo:
    return LicenseInfo(
        code_license="UNVERIFIED", commercial_allowed=False, risk=LicenseRisk.BLOCKER
    )
