"""Idempotent seed data: plans, model catalogue, voices and the default tenant.

Run at startup in development and via ``make seed``. Every function here is safe to call
repeatedly — it inserts what is missing and never overwrites what an administrator has changed.

The model catalogue is populated from ``app.core.licensing.KNOWN_MODELS`` so the licence audit and
the Model & Provider Center can never disagree about what a model's terms are.
"""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.hardware import MODEL_REQUIREMENTS, detect_hardware
from app.core.licensing import KNOWN_MODELS
from app.core.logging import get_logger
from app.models.provider import ModelConfig, ProviderKindEnum, Voice

logger = get_logger(__name__)


PLANS: tuple[dict, ...] = (
    {
        "key": "local",
        "name": "Local (self-hosted)",
        "description": "Everything on your own hardware. No external API costs.",
        "price_cents": 0,
        "max_agents": 5,
        "max_concurrent_calls": 1,
        "monthly_minutes": 500,
        "storage_mb": 5120,
        "features": {"byo_keys": True, "local_models": True, "sso": False},
    },
    {
        "key": "starter",
        "name": "Starter",
        "description": "Small teams, a handful of concurrent calls.",
        "price_cents": 4900,
        "max_agents": 15,
        "max_concurrent_calls": 5,
        "monthly_minutes": 3000,
        "storage_mb": 20480,
        "features": {"byo_keys": True, "local_models": True, "sso": False},
    },
    {
        "key": "business",
        "name": "Business",
        "description": "Campaigns, evaluations, integrations and higher concurrency.",
        "price_cents": 19900,
        "max_agents": 100,
        "max_concurrent_calls": 25,
        "monthly_minutes": 20000,
        "storage_mb": 102400,
        "features": {"byo_keys": True, "local_models": True, "sso": True, "priority_support": True},
    },
    {
        "key": "enterprise",
        "name": "Enterprise (on-premise)",
        "description": "Air-gapped, unlimited seats, custom SLA.",
        "price_cents": 0,
        "max_agents": 10000,
        "max_concurrent_calls": 500,
        "monthly_minutes": 1000000,
        "storage_mb": 1048576,
        "features": {"byo_keys": True, "local_models": True, "sso": True, "airgap": True},
    },
)


def _kind_for(task: str) -> ProviderKindEnum:
    """Map the licence registry's ``task`` string onto a provider kind."""
    mapping = {
        "llm": ProviderKindEnum.LLM,
        "stt": ProviderKindEnum.STT,
        "asr": ProviderKindEnum.STT,
        "tts": ProviderKindEnum.TTS,
        "embedding": ProviderKindEnum.EMBEDDING,
        "vad": ProviderKindEnum.VAD,
        "turn_detector": ProviderKindEnum.TURN_DETECTOR,
        "reranker": ProviderKindEnum.RERANKER,
    }
    return mapping.get(task, ProviderKindEnum.LLM)


#: Languages a model family is expected to handle, keyed by task. The licence registry does not
#: carry a language list, so this is declared here rather than invented per row.
_DEFAULT_LANGUAGES: dict[str, list[str]] = {
    "llm": ["de", "sq", "en"],
    "stt": ["de", "sq", "en"],
    "tts": ["de", "en"],
    "embedding": ["de", "sq", "en"],
    "vad": ["mul"],
    "turn_detector": ["de", "sq", "en"],
    "reranker": ["de", "sq", "en"],
    "runtime": ["mul"],
}


async def seed_plans(db: AsyncSession) -> int:
    from app.models.tenant import Plan

    created = 0
    for definition in PLANS:
        existing = (
            await db.execute(select(Plan).where(Plan.key == definition["key"]))
        ).scalar_one_or_none()
        if existing is None:
            db.add(Plan(**definition))
            created += 1
    await db.flush()
    return created


async def seed_models(db: AsyncSession) -> int:
    """Populate the global model catalogue from the licence registry and the hardware table."""
    created = 0
    backfilled = 0
    for key, licence in KNOWN_MODELS.items():
        existing = (
            await db.execute(
                select(ModelConfig).where(
                    ModelConfig.model_key == key, ModelConfig.tenant_id.is_(None)
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            # Backfill rows created before MODEL_REQUIREMENTS existed. A stored 0.0 means "never
            # populated" — it is not a meaningful administrator choice, and leaving it would make
            # the catalogue report a 70B model as needing 0 GB of RAM.
            requirement = MODEL_REQUIREMENTS.get(key)
            if requirement is not None and existing.min_ram_gb == 0.0:
                existing.min_ram_gb = requirement.ram_gb
                existing.min_vram_gb = requirement.vram_gb
                if existing.size_mb is None:
                    existing.size_mb = round(requirement.ram_gb * 1024)
                backfilled += 1
            continue

        # Memory figures come from ``MODEL_REQUIREMENTS`` in app.core.hardware. This used to write
        # 0.0 with a comment claiming that module "owns that knowledge" — but it did not, and a
        # zero threshold made ``check_model_fit`` report every model as fitting. The table is now
        # the single source of truth and is copied in here, so the stored row and the runtime
        # verdict cannot disagree.
        requirement = MODEL_REQUIREMENTS.get(key)

        db.add(
            ModelConfig(
                tenant_id=None,
                model_key=key,
                display_name=key.replace("-", " ").replace("_", " ").title(),
                kind=_kind_for(licence.task),
                provider_type=None,
                languages=_DEFAULT_LANGUAGES.get(licence.task, ["mul"]),
                size_mb=round(requirement.ram_gb * 1024) if requirement else None,
                min_ram_gb=requirement.ram_gb if requirement else 0.0,
                min_vram_gb=requirement.vram_gb if requirement else 0.0,
                context_length=None,
                code_license=licence.code_license,
                weights_license=licence.weights_license,
                commercial_allowed=licence.commercial_allowed,
                # ``RiskLevel`` is a Literal, so ``licence.risk`` is already the plain string.
                license_risk=licence.risk,
                attribution_required=licence.attribution_required,
                license_notes=licence.note,
                is_installed=False,
                download_url=None,
                is_default=False,
                enabled=licence.commercial_allowed or settings.development_mode,
            )
        )
        created += 1
    await db.flush()
    if backfilled:
        logger.info("backfilled model memory requirements", extra={"rows": backfilled})
    return created


#: Voices with a verified commercial licence. Each entry names the licence explicitly so the Voice
#: Lab can show it, and so nothing here depends on an unchecked assumption.
VOICES: tuple[dict, ...] = (
    {
        "voice_id": "sq-al-sherpa-01",
        "name": "Albanian (Kosovo) — female",
        "provider_type": "sherpa_onnx",
        "engine": "sherpa-onnx",
        "language": "sq",
        "language_variant": "XK",
        "gender": "female",
        "code_license": "Apache-2.0",
        "weights_license": "CC-BY-4.0",
        "commercial_allowed": True,
        "license_risk": "LOW",
        "license_notes": "Requires the sherpa-onnx Albanian voice model to be downloaded.",
    },
    {
        "voice_id": "de-chatterbox-01",
        "name": "German — neutral",
        "provider_type": "chatterbox",
        "engine": "chatterbox",
        "language": "de",
        "language_variant": "DE",
        "gender": "neutral",
        "code_license": "MIT",
        "weights_license": "MIT",
        "commercial_allowed": True,
        "license_risk": "LOW",
        "license_notes": "Chatterbox multilingual. MIT weights verified.",
    },
    {
        "voice_id": "en-chatterbox-01",
        "name": "English — neutral",
        "provider_type": "chatterbox",
        "engine": "chatterbox",
        "language": "en",
        "language_variant": "GB",
        "gender": "neutral",
        "code_license": "MIT",
        "weights_license": "MIT",
        "commercial_allowed": True,
        "license_risk": "LOW",
        "license_notes": "Chatterbox multilingual. MIT weights verified.",
    },
    {
        "voice_id": "de-piper-gpl-01",
        "name": "German (Piper) — GPL, development only",
        "provider_type": "piper",
        "engine": "piper-subprocess",
        "language": "de",
        "language_variant": "DE",
        "gender": "neutral",
        "code_license": "GPL-3.0",
        "weights_license": "see model card",
        "commercial_allowed": False,
        "license_risk": "HIGH",
        "license_notes": (
            "piper1-gpl is GPL-3.0. It is invoked strictly as a separate process and never linked. "
            "Not usable in COMMERCIAL_MODE. Use sherpa-onnx instead for on-premise German."
        ),
    },
    {
        "voice_id": "dev-tone-01",
        "name": "Development tone generator",
        "provider_type": "offline",
        "engine": "tone",
        "language": "mul",
        "gender": "unknown",
        "code_license": "MIT",
        "weights_license": None,
        "commercial_allowed": True,
        "license_risk": "LOW",
        "license_notes": (
            "Built-in stand-in. Produces a tone, not speech. Exists so the audio pipeline can be "
            "exercised with zero downloads."
        ),
    },
)


async def seed_voices(db: AsyncSession) -> int:
    created = 0
    for definition in VOICES:
        existing = (
            await db.execute(
                select(Voice).where(
                    Voice.voice_id == definition["voice_id"], Voice.tenant_id.is_(None)
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            continue
        db.add(
            Voice(
                tenant_id=None,
                is_default=False,
                enabled=definition["commercial_allowed"] or settings.development_mode,
                supports_speed=True,
                supports_emotion=False,
                is_clone=False,
                **definition,
            )
        )
        created += 1
    await db.flush()
    return created


async def seed_feature_flags(db: AsyncSession) -> int:
    from app.models.tenant import FeatureFlag

    flags = (
        ("evaluations", True, "Text-mode regression suite"),
        ("campaigns", True, "Outbound campaign engine"),
        ("knowledge_rag", True, "Knowledge base retrieval"),
        ("voice_cloning", False, "Voice cloning — requires a recorded consent per voice"),
        ("recording", False, "Call recording and storage"),
        ("external_ai", False, "Allow external AI providers (costs money)"),
        ("sip_telephony", False, "PSTN calling over SIP"),
    )
    created = 0
    for key, enabled, description in flags:
        existing = (
            await db.execute(
                select(FeatureFlag).where(FeatureFlag.key == key, FeatureFlag.tenant_id.is_(None))
            )
        ).scalar_one_or_none()
        if existing is not None:
            continue
        db.add(
            FeatureFlag(
                key=key,
                enabled=enabled,
                tenant_id=None,
                description=description,
                rollout_percentage=100,
            )
        )
        created += 1
    await db.flush()
    return created


async def seed_all(db: AsyncSession) -> dict[str, int]:
    """Seed everything. Returns what was created, so the caller can log it honestly."""
    result = {
        "plans": await seed_plans(db),
        "models": await seed_models(db),
        "voices": await seed_voices(db),
        "feature_flags": await seed_feature_flags(db),
    }
    await db.commit()

    hardware = detect_hardware()
    logger.info(
        "seed complete",
        extra={**result, "profile": hardware.profile.value},
    )
    return result


async def ensure_first_tenant_quota(db: AsyncSession, tenant_id: uuid.UUID) -> None:
    """Align a tenant's concurrency limit with what the machine can actually sustain."""
    from app.models.tenant import Tenant

    tenant = (await db.execute(select(Tenant).where(Tenant.id == tenant_id))).scalar_one_or_none()
    if tenant is None:
        return

    hardware = detect_hardware()
    if tenant.max_concurrent_calls > hardware.recommended_concurrent_calls:
        tenant.max_concurrent_calls = max(1, hardware.recommended_concurrent_calls)
        await db.commit()
        logger.info(
            "reduced tenant concurrency to match hardware",
            extra={
                "tenant_id": str(tenant_id),
                "max_concurrent_calls": tenant.max_concurrent_calls,
                "cpu": hardware.cpu_name,
            },
        )
