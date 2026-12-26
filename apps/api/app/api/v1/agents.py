"""Agent CRUD, prompt versioning, templates and the test console (spec §17, §18, §68)."""

from __future__ import annotations

import enum
import hashlib
import uuid
from collections.abc import Sequence
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Query, Request, status
from sqlalchemy import delete, func, select

from app.agent.conversation import (
    AgentSession,
    AgentSessionConfig,
    InMemoryRetriever,
)
from app.agent.prompt import PromptInputs, build_system_prompt, prompt_diagnostics
from app.agent.templates import get_template, list_templates, render
from app.api.deps import DbSession, PaginationParams, TenantPrincipal
from app.core.config import get_settings
from app.core.errors import Conflict, Forbidden, NotFound
from app.core.hardware import check_model_fit, detect_hardware
from app.core.licensing import assert_commercial_ok, is_rejected
from app.core.logging import get_logger
from app.db.types import utcnow
from app.models.agent import (
    Agent,
    AgentExample,
    AgentKnowledgeBinding,
    AgentStatus,
    AgentToolBinding,
    AgentVersion,
)
from app.models.audit import AuditAction
from app.models.knowledge import KnowledgeBase
from app.schemas.agent import (
    AgentCreate,
    AgentDetail,
    AgentKnowledgeBasesPublic,
    AgentKnowledgeBasesUpdate,
    AgentPublic,
    AgentUpdate,
    AgentVersionDetail,
    AgentVersionPublic,
    ExampleCreate,
    ExamplePublic,
    ExampleUpdate,
    PublishRequest,
    RollbackRequest,
    TemplateInfo,
    TestMessageRequest,
    TestMessageResponse,
)
from app.schemas.common import Message, Page
from app.services import audit
from app.services.provider_manager import build_router_for_tenant
from app.services.tool_services import build_tool_services
from app.services.training_studio import normalize_language_tag

router = APIRouter(prefix="/agents", tags=["agents"])
logger = get_logger(__name__)

#: In-memory test-console sessions. Deliberately not persisted: the console is a scratchpad, and
#: keeping it in memory means a restart clears it rather than accumulating junk.
_console_sessions: dict[str, AgentSession] = {}
_MAX_CONSOLE_SESSIONS = 50


def _prompt_hash(agent: Agent) -> str:
    material = f"{agent.system_prompt}|{agent.greeting}|{agent.company_facts}|{agent.temperature}"
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def _json_safe(value: object) -> object:
    """Convert a model attribute into something a JSON column can store.

    The version snapshot is built by walking the public schema's fields, which includes
    ``datetime`` and ``UUID`` values. Those are not JSON-serialisable, and SQLite's JSON column
    raises on them at INSERT time — so the conversion has to happen here, explicitly.
    """
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_json_safe(item) for item in value]
    if isinstance(value, enum.Enum):
        return value.value
    return str(value)


async def _load_agent(db: DbSession, tenant_id: uuid.UUID, agent_id: uuid.UUID) -> Agent:
    agent = (
        await db.execute(
            select(Agent).where(
                Agent.id == agent_id,
                Agent.tenant_id == tenant_id,
                Agent.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if agent is None:
        raise NotFound("agent not found")
    return agent


async def _load_active_agent(db: DbSession, tenant_id: uuid.UUID, agent_id: uuid.UUID) -> Agent:
    """Runtime entry point: deleted AND archived (disabled) agents never serve.

    CRUD keeps using ``_load_agent`` so an owner can still view, edit or restore
    an archived agent — but the playground, voice and simulations refuse it, so
    disabling genuinely changes what the runtime will do.
    """
    agent = await _load_agent(db, tenant_id, agent_id)
    if agent.status == AgentStatus.ARCHIVED:
        raise Conflict("agent is disabled (archived) — restore it before testing or calling")
    return agent


# --------------------------------------------------------------------------------------
# Templates
# --------------------------------------------------------------------------------------


@router.get("/templates", response_model=list[TemplateInfo])
async def list_agent_templates() -> list[TemplateInfo]:
    """Public within a tenant — the onboarding wizard needs this before an agent exists."""
    return [
        TemplateInfo(
            key=template.key.value,
            name=template.name_de,
            description=template.description,
            direction=template.direction.value,
            default_language=template.default_language,
            suggested_tools=list(template.suggested_tools),
            greeting_de=template.greeting_de,
            greeting_sq=template.greeting_sq,
            greeting_en=template.greeting_en,
            system_prompt_de=template.system_prompt_de,
        )
        for template in list_templates()
    ]


# --------------------------------------------------------------------------------------
# CRUD
# --------------------------------------------------------------------------------------


@router.get("", response_model=Page[AgentPublic])
async def list_agents(
    principal: TenantPrincipal,
    db: DbSession,
    pagination: PaginationParams,
    status_filter: AgentStatus | None = Query(default=None, alias="status"),
    search: str | None = Query(default=None, max_length=200),
) -> Page[AgentPublic]:
    if not principal.can("agent:read"):
        raise Forbidden("missing permission agent:read")

    conditions = [Agent.tenant_id == principal.tenant_id, Agent.deleted_at.is_(None)]
    if status_filter is not None:
        conditions.append(Agent.status == status_filter)
    if search:
        conditions.append(Agent.name.ilike(f"%{search}%"))

    total = (
        await db.execute(select(func.count()).select_from(Agent).where(*conditions))
    ).scalar_one()
    rows = (
        (
            await db.execute(
                select(Agent)
                .where(*conditions)
                .order_by(Agent.created_at.desc())
                .limit(pagination.limit)
                .offset(pagination.offset)
            )
        )
        .scalars()
        .all()
    )

    return Page[AgentPublic](
        items=[AgentPublic.model_validate(row) for row in rows],
        total=total,
        limit=pagination.limit,
        offset=pagination.offset,
    )


@router.post("", response_model=AgentDetail, status_code=status.HTTP_201_CREATED)
async def create_agent(
    payload: AgentCreate, principal: TenantPrincipal, db: DbSession, request: Request
) -> AgentDetail:
    if not principal.can("agent:write"):
        raise Forbidden("missing permission agent:write")

    if is_rejected(payload.llm_model_key or ""):
        raise Forbidden(f"model '{payload.llm_model_key}' is blocked by the licence denylist")
    if payload.llm_model_key:
        assert_commercial_ok(payload.llm_model_key, commercial_mode=principal.tenant_id is not None)

    existing = (
        await db.execute(
            select(Agent).where(Agent.tenant_id == principal.tenant_id, Agent.name == payload.name)
        )
    ).scalar_one_or_none()
    if existing is not None:
        raise Conflict(f"an agent named '{payload.name}' already exists")

    template = get_template(payload.template)
    data = payload.model_dump()
    # Seed from the template where the caller did not supply their own text.
    if not data.get("greeting"):
        data["greeting"] = render(
            {
                "de": template.greeting_de,
                "sq": template.greeting_sq,
                "en": template.greeting_en,
            }.get(payload.default_language, template.greeting_de),
            {
                "company": principal.tenant.name if principal.tenant else "unserem Unternehmen",
                "date": "{date}",
                "time": "{time}",
                "offer": "{offer}",
            },
        )
    if not data.get("system_prompt"):
        data["system_prompt"] = template.system_prompt_de

    agent = Agent(tenant_id=principal.tenant_id, **data)
    db.add(agent)
    await db.flush()

    # Bind the template's suggested tools that actually exist.
    if principal.permissions:
        from app.services.tool_catalogue import get_tool_registry

        registry = get_tool_registry()
        for tool_name in template.suggested_tools:
            if tool_name in registry.names():
                db.add(
                    AgentToolBinding(
                        agent_id=agent.id,
                        tenant_id=principal.tenant_id,
                        tool_name=tool_name,
                        enabled=True,
                    )
                )

    await audit.record(
        db,
        action=AuditAction.CREATE,
        resource_type="agent",
        resource_id=agent.id,
        tenant_id=principal.tenant_id,
        actor_user_id=principal.user_id,
        actor_email=principal.user.email if principal.user else None,
        description=f"created agent '{agent.name}' from template '{template.key.value}'",
        ip_address=request.client.host if request.client else None,
    )
    await db.commit()
    return AgentDetail.model_validate(agent)


@router.get("/{agent_id}", response_model=AgentDetail)
async def get_agent(agent_id: uuid.UUID, principal: TenantPrincipal, db: DbSession) -> AgentDetail:
    if not principal.can("agent:read"):
        raise Forbidden("missing permission agent:read")
    agent = await _load_agent(db, principal.tenant_id, agent_id)
    return AgentDetail.model_validate(agent)


@router.patch("/{agent_id}", response_model=AgentDetail)
async def update_agent(
    agent_id: uuid.UUID,
    payload: AgentUpdate,
    principal: TenantPrincipal,
    db: DbSession,
    request: Request,
) -> AgentDetail:
    if not principal.can("agent:write"):
        raise Forbidden("missing permission agent:write")

    agent = await _load_agent(db, principal.tenant_id, agent_id)
    before = {k: getattr(agent, k) for k in payload.model_fields_set if hasattr(agent, k)}

    updates = payload.model_dump(exclude_unset=True)
    if updates.get("llm_model_key"):
        if is_rejected(updates["llm_model_key"]):
            raise Forbidden(
                f"model '{updates['llm_model_key']}' is blocked by the licence denylist"
            )
        assert_commercial_ok(
            updates["llm_model_key"], commercial_mode=principal.tenant_id is not None
        )

    # Warn (do not block) when the chosen model will not fit this machine.
    hardware_warnings: list[str] = []
    for key in ("llm_model_key", "stt_model_key", "tts_model_key"):
        model_key = updates.get(key)
        if not model_key:
            continue
        fit = check_model_fit(model_key=model_key)
        if not fit.fits:
            hardware_warnings.append(f"{key}: {fit.reason}")

    for field, value in updates.items():
        setattr(agent, field, value)

    after = {k: getattr(agent, k) for k in payload.model_fields_set if hasattr(agent, k)}

    await audit.record(
        db,
        action=AuditAction.UPDATE,
        resource_type="agent",
        resource_id=agent.id,
        tenant_id=principal.tenant_id,
        actor_user_id=principal.user_id,
        description=f"updated agent '{agent.name}'",
        changes=audit.diff(before, after),
        ip_address=request.client.host if request.client else None,
    )
    await db.commit()

    detail = AgentDetail.model_validate(agent)
    if hardware_warnings:
        logger.warning(
            "agent model does not fit hardware",
            extra={"agent_id": str(agent.id), "warnings": hardware_warnings},
        )
    return detail


@router.delete("/{agent_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_agent(agent_id: uuid.UUID, principal: TenantPrincipal, db: DbSession) -> None:
    if not principal.can("agent:write"):
        raise Forbidden("missing permission agent:write")
    agent = await _load_agent(db, principal.tenant_id, agent_id)
    agent.soft_delete()
    await audit.record(
        db,
        action=AuditAction.DELETE,
        resource_type="agent",
        resource_id=agent.id,
        tenant_id=principal.tenant_id,
        actor_user_id=principal.user_id,
        description=f"archived agent '{agent.name}'",
    )


@router.post("/{agent_id}/clone", response_model=AgentDetail, status_code=status.HTTP_201_CREATED)
async def clone_agent(
    agent_id: uuid.UUID, principal: TenantPrincipal, db: DbSession
) -> AgentDetail:
    if not principal.can("agent:write"):
        raise Forbidden("missing permission agent:write")
    source = await _load_agent(db, principal.tenant_id, agent_id)

    clone = Agent(
        tenant_id=principal.tenant_id,
        name=f"{source.name} (Kopie)",
        description=source.description,
        template=source.template,
        status=AgentStatus.DRAFT,
        direction=source.direction,
        default_language=source.default_language,
        supported_languages=list(source.supported_languages),
        language_priority=list(source.language_priority),
        language_switch_enabled=source.language_switch_enabled,
        albanian_variant=source.albanian_variant,
        address_form=source.address_form,
        llm_model_key=source.llm_model_key,
        stt_model_key=source.stt_model_key,
        tts_model_key=source.tts_model_key,
        embedding_model_key=source.embedding_model_key,
        voice_id=source.voice_id,
        fallback_provider_order=list(source.fallback_provider_order),
        system_prompt=source.system_prompt,
        company_facts=source.company_facts,
        greeting=source.greeting,
        ending=source.ending,
        temperature=source.temperature,
        max_tokens=source.max_tokens,
        speaking_speed=source.speaking_speed,
        response_style=source.response_style,
        sentiment_behavior=source.sentiment_behavior,
        interruption_sensitivity=source.interruption_sensitivity,
        backchannels_enabled=source.backchannels_enabled,
        adaptive_verbosity=source.adaptive_verbosity,
        max_call_seconds=source.max_call_seconds,
        silence_timeout_seconds=source.silence_timeout_seconds,
        max_retries=source.max_retries,
        disclosure_required=source.disclosure_required,
        disclosure_text=source.disclosure_text,
        recording_notice_text=source.recording_notice_text,
        recording_mode=source.recording_mode,
        transfer_rules=dict(source.transfer_rules),
        voicemail_rules=dict(source.voicemail_rules),
        business_hours=dict(source.business_hours),
        timezone=source.timezone,
        post_call_workflow=dict(source.post_call_workflow),
        summary_template=source.summary_template,
        custom_vocabulary=list(source.custom_vocabulary),
        pronunciation_lexicon=dict(source.pronunciation_lexicon),
    )
    db.add(clone)
    await db.flush()

    bindings = (
        (await db.execute(select(AgentToolBinding).where(AgentToolBinding.agent_id == source.id)))
        .scalars()
        .all()
    )
    for binding in bindings:
        db.add(
            AgentToolBinding(
                agent_id=clone.id,
                tenant_id=principal.tenant_id,
                tool_name=binding.tool_name,
                enabled=binding.enabled,
                config=dict(binding.config),
                requires_confirmation=binding.requires_confirmation,
            )
        )

    await audit.record(
        db,
        action=AuditAction.CREATE,
        resource_type="agent",
        resource_id=clone.id,
        tenant_id=principal.tenant_id,
        actor_user_id=principal.user_id,
        description=f"cloned agent '{source.name}' to '{clone.name}'",
    )
    await db.commit()
    return AgentDetail.model_validate(clone)


# --------------------------------------------------------------------------------------
# Prompt versioning
# --------------------------------------------------------------------------------------


@router.get("/{agent_id}/versions", response_model=list[AgentVersionPublic])
async def list_versions(
    agent_id: uuid.UUID, principal: TenantPrincipal, db: DbSession
) -> list[AgentVersionPublic]:
    if not principal.can("agent:read"):
        raise Forbidden("missing permission agent:read")
    await _load_agent(db, principal.tenant_id, agent_id)
    rows = (
        (
            await db.execute(
                select(AgentVersion)
                .where(AgentVersion.agent_id == agent_id)
                .order_by(AgentVersion.version_number.desc())
            )
        )
        .scalars()
        .all()
    )
    return [AgentVersionPublic.model_validate(row) for row in rows]


@router.get(
    "/{agent_id}/versions/{version_id}", response_model=AgentVersionDetail
)
async def get_version(
    agent_id: uuid.UUID, version_id: uuid.UUID, principal: TenantPrincipal, db: DbSession
) -> AgentVersionDetail:
    """One version WITH its configuration snapshot — what the draft-vs-published
    comparison UI reads. Scoped to the tenant's own agent."""
    if not principal.can("agent:read"):
        raise Forbidden("missing permission agent:read")
    await _load_agent(db, principal.tenant_id, agent_id)
    row = (
        (
            await db.execute(
                select(AgentVersion).where(
                    AgentVersion.id == version_id, AgentVersion.agent_id == agent_id
                )
            )
        )
        .scalars()
        .first()
    )
    if row is None:
        raise NotFound("version not found")
    detail = AgentVersionDetail.model_validate(row)
    detail.config = dict(row.config or {})
    return detail


@router.post("/{agent_id}/publish", response_model=AgentVersionPublic)
async def publish_agent(
    agent_id: uuid.UUID,
    payload: PublishRequest,
    principal: TenantPrincipal,
    db: DbSession,
) -> AgentVersionPublic:
    """Snapshot the current configuration and mark it live (spec §17)."""
    if not principal.can("agent:write"):
        raise Forbidden("missing permission agent:write")

    agent = await _load_agent(db, principal.tenant_id, agent_id)

    # Licence gate: a non-commercial model must never reach a published agent.
    for key in (agent.llm_model_key, agent.stt_model_key, agent.tts_model_key):
        if key:
            assert_commercial_ok(key, commercial_mode=principal.tenant_id is not None)
            if is_rejected(key):
                raise Forbidden(f"model '{key}' is blocked by the licence denylist")

    if not agent.system_prompt.strip():
        raise Conflict("cannot publish an agent with an empty system prompt")

    next_number = (
        await db.execute(
            select(func.coalesce(func.max(AgentVersion.version_number), 0)).where(
                AgentVersion.agent_id == agent_id
            )
        )
    ).scalar_one() + 1

    snapshot = {
        field: _json_safe(getattr(agent, field))
        for field in AgentDetail.model_fields
        if hasattr(agent, field)
    }

    version = AgentVersion(
        agent_id=agent.id,
        tenant_id=principal.tenant_id,
        version_number=next_number,
        label=payload.label or f"v{next_number}",
        changelog=payload.changelog,
        config=snapshot,
        prompt_hash=_prompt_hash(agent),
        is_published=True,
        published_at=utcnow(),
        created_by_id=principal.user_id,
    )
    db.add(version)
    await db.flush()

    agent.current_version_id = version.id
    agent.status = AgentStatus.PUBLISHED
    agent.published_at = utcnow()

    await audit.record(
        db,
        action=AuditAction.PUBLISH,
        resource_type="agent",
        resource_id=agent.id,
        tenant_id=principal.tenant_id,
        actor_user_id=principal.user_id,
        description=f"published agent '{agent.name}' as v{next_number}",
        changes={"version": next_number, "prompt_hash": version.prompt_hash},
    )
    await db.commit()
    return AgentVersionPublic.model_validate(version)


@router.post("/{agent_id}/rollback", response_model=AgentDetail)
async def rollback_agent(
    agent_id: uuid.UUID,
    payload: RollbackRequest,
    principal: TenantPrincipal,
    db: DbSession,
) -> AgentDetail:
    if not principal.can("agent:write"):
        raise Forbidden("missing permission agent:write")
    agent = await _load_agent(db, principal.tenant_id, agent_id)

    version = (
        await db.execute(
            select(AgentVersion).where(
                AgentVersion.id == payload.version_id, AgentVersion.agent_id == agent_id
            )
        )
    ).scalar_one_or_none()
    if version is None:
        raise NotFound("agent version not found")

    # The snapshot is JSON, so UUID and timestamp columns come back as strings. Restoring those
    # onto the ORM object raises on flush ('str' object has no attribute 'hex'). Identity and
    # lifecycle fields are owned by the server, never by a version snapshot.
    system_fields = {
        "id",
        "tenant_id",
        "status",
        "current_version_id",
        "published_at",
        "last_tested_at",
        "created_at",
        "updated_at",
    }
    for field, value in (version.config or {}).items():
        if field in system_fields:
            continue
        if field in AgentDetail.model_fields and hasattr(agent, field):
            setattr(agent, field, value)
    agent.status = AgentStatus.DRAFT

    await audit.record(
        db,
        action=AuditAction.ROLLBACK,
        resource_type="agent",
        resource_id=agent.id,
        tenant_id=principal.tenant_id,
        actor_user_id=principal.user_id,
        description=f"rolled agent '{agent.name}' back to v{version.version_number}",
    )
    await db.commit()
    return AgentDetail.model_validate(agent)


async def _load_approved_examples(
    db: DbSession, tenant_id: uuid.UUID, agent_id: uuid.UUID
) -> list[dict]:
    """Approved examples only — drafts and disabled rows never reach the prompt."""
    from app.models.agent import AgentExample

    rows = (
        (
            await db.execute(
                select(AgentExample)
                .where(
                    AgentExample.tenant_id == tenant_id,
                    AgentExample.agent_id == agent_id,
                    AgentExample.status == "approved",
                )
                .order_by(AgentExample.updated_at.desc())
                .limit(40)
            )
        )
        .scalars()
        .all()
    )
    return [
        {
            # N1: emit the canonical tag so a legacy "en-us" row reaches the
            # prompt/comparison layers as "en-US" (conversation matching
            # lowercases both sides, so this is behaviour-preserving there)
            "language": normalize_language_tag(r.language),
            "customer_says": r.customer_says,
            "assistant_should_say": r.assistant_should_say,
            "action_hint": r.action_hint,
            "why": r.why,
        }
        for r in rows
    ]


def _session_config(
    agent: Any,
    principal: TenantPrincipal,
    bindings: Sequence[Any],
    *,
    model_override: str | None = None,
    overlay: dict | None = None,
    caller_number: str | None = None,
) -> AgentSessionConfig:
    """Build the runtime config from the agent row, optionally overlaid with a
    published version snapshot (Phase 2: test draft vs published honestly)."""
    values: dict[str, Any] = {
        "agent_id": str(agent.id),
        "agent_name": agent.name,
        "tenant_id": str(principal.tenant_id),
        "system_prompt": agent.system_prompt,
        "company_facts": agent.company_facts,
        "business_facts": dict(agent.business_facts or {}),
        "greeting": agent.greeting,
        "ending": agent.ending,
        "default_language": agent.default_language,
        "supported_languages": list(agent.supported_languages),
        "address_form": agent.address_form,
        "albanian_variant": agent.albanian_variant,
        "response_style": agent.response_style,
        "temperature": agent.temperature,
        "max_tokens": agent.max_tokens,
        "max_call_seconds": agent.max_call_seconds,
        "silence_timeout_seconds": agent.silence_timeout_seconds,
        "disclosure_required": agent.disclosure_required,
        "disclosure_text": agent.disclosure_text,
        "recording_notice_text": agent.recording_notice_text,
        "is_recording": agent.recording_mode != "off",
        "custom_vocabulary": list(agent.custom_vocabulary),
        "pronunciation_lexicon": dict(agent.pronunciation_lexicon),
        "timezone": agent.timezone,
        "llm_model": model_override or agent.llm_model_key,
        "playbook": dict(agent.playbook or {}),
        "instructions": dict(agent.instructions or {}),
        "agent_rules": dict(agent.agent_rules or {}),
        "enabled_tools": [b.tool_name for b in bindings],
        "permissions": frozenset({f"tool:{b.tool_name}" for b in bindings})
        | principal.permissions,
        # Phase 3 conversation-intelligence defaults (owner contract 4/5):
        # compact prompts, relevance-limited tool schemas, history budget.
        "compact_prompt": get_settings().agent_prompt_compact,
        "tool_top_k": get_settings().agent_tool_top_k,
        "context_budget_tokens": get_settings().agent_context_budget_tokens,
        "caller_number": caller_number,
    }

    if overlay:
        # Published snapshots store AgentDetail field names; map the few whose
        # runtime names differ.
        alias = {
            "name": "agent_name",
            "recording_mode": "_recording_mode",
            "llm_model_key": "llm_model",
        }
        for field_name, value in overlay.items():
            key = alias.get(field_name, field_name)
            if key == "_recording_mode":
                values["is_recording"] = value != "off"
                continue
            if key in AgentSessionConfig.__dataclass_fields__:
                if key in {"supported_languages", "custom_vocabulary"} and isinstance(value, list):
                    values[key] = list(value)
                elif key in {
                    "playbook",
                    "instructions",
                    "agent_rules",
                    "pronunciation_lexicon",
                    "business_facts",
                } and isinstance(value, dict):
                    values[key] = dict(value)
                else:
                    values[key] = value

    return AgentSessionConfig(**values)


async def _build_retriever(db: Any, tenant_id: uuid.UUID, agent_id: uuid.UUID) -> Any:
    """Real knowledge retrieval when the agent has knowledge bases bound
    (Phase 3 §4); the empty in-memory stand-in otherwise — never a silent
    fake that pretends retrieval ran.

    Phase 3.1: the retriever runs on per-query sessions from the app session
    factory, because a console ``AgentSession`` outlives the HTTP request that
    created it — the request's ``db`` is closed (and its snapshot stale) by the
    time a later turn retrieves. Bindings are re-read every call, so unbinding
    or deleting a knowledge base takes effect on the next turn."""
    from app.db.session import get_sessionmaker
    from app.services.retrieval import DbRetriever

    rows = (
        await db.execute(
            select(AgentKnowledgeBinding.knowledge_base_id).where(
                AgentKnowledgeBinding.agent_id == agent_id,
                AgentKnowledgeBinding.tenant_id == tenant_id,
                AgentKnowledgeBinding.enabled.is_(True),
            )
        )
    ).scalars().all()
    if not rows:
        return InMemoryRetriever([])
    return DbRetriever(get_sessionmaker(), tenant_id, agent_id=agent_id)


@router.get("/{agent_id}/knowledge-bases")
async def get_agent_knowledge_bases(
    agent_id: uuid.UUID,
    principal: TenantPrincipal,
    db: DbSession,
) -> AgentKnowledgeBasesPublic:
    """Which knowledge collections this agent retrieves from (Phase 3.1).

    The same enabled, tenant-scoped bindings the retrieval layer re-reads on
    every turn for both text and voice."""
    if not principal.can("agent:read"):
        raise Forbidden("missing permission agent:read")
    await _load_agent(db, principal.tenant_id, agent_id)
    rows = (
        (
            await db.execute(
                select(AgentKnowledgeBinding.knowledge_base_id).where(
                    AgentKnowledgeBinding.agent_id == agent_id,
                    AgentKnowledgeBinding.tenant_id == principal.tenant_id,
                    AgentKnowledgeBinding.enabled.is_(True),
                )
            )
        )
        .scalars()
        .all()
    )
    return AgentKnowledgeBasesPublic(knowledge_base_ids=[uuid.UUID(str(k)) for k in rows])


@router.put("/{agent_id}/knowledge-bases", response_model=AgentKnowledgeBasesPublic)
async def put_agent_knowledge_bases(
    agent_id: uuid.UUID,
    payload: AgentKnowledgeBasesUpdate,
    principal: TenantPrincipal,
    db: DbSession,
) -> AgentKnowledgeBasesPublic:
    """Replace the agent's knowledge bindings (full set, deterministic).

    Every id must be a live knowledge base of this tenant — cross-tenant or
    deleted bases are rejected (tenant isolation), never silently skipped.
    """
    if not principal.can("agent:write"):
        raise Forbidden("missing permission agent:write")
    await _load_agent(db, principal.tenant_id, agent_id)

    wanted: list[uuid.UUID] = []
    seen: set[uuid.UUID] = set()
    for kb_id in payload.knowledge_base_ids:
        if kb_id in seen:
            continue
        seen.add(kb_id)
        row = (
            await db.execute(
                select(KnowledgeBase).where(
                    KnowledgeBase.id == kb_id,
                    KnowledgeBase.tenant_id == principal.tenant_id,
                    KnowledgeBase.deleted_at.is_(None),
                )
            )
        ).scalar_one_or_none()
        if row is None:
            raise NotFound(f"knowledge base {kb_id} not found in this tenant")
        wanted.append(kb_id)

    await db.execute(
        delete(AgentKnowledgeBinding).where(
            AgentKnowledgeBinding.agent_id == agent_id,
            AgentKnowledgeBinding.tenant_id == principal.tenant_id,
        )
    )
    for kb_id in wanted:
        db.add(
            AgentKnowledgeBinding(
                agent_id=agent_id,
                tenant_id=principal.tenant_id,
                knowledge_base_id=kb_id,
                enabled=True,
            )
        )
    await db.commit()
    return AgentKnowledgeBasesPublic(knowledge_base_ids=wanted)


@router.get("/{agent_id}/prompt-preview")
async def prompt_preview(
    agent_id: uuid.UUID,
    principal: TenantPrincipal,
    db: DbSession,
    source: str = Query(default="draft", pattern="^(draft|published)$"),
) -> dict[str, object]:
    """Show the exact system prompt that will be sent — Prompt Lab (spec §22).

    Phase 2: ``source=published`` renders the *published snapshot* instead of the
    draft, so the owner can compare them before promoting an edit. Approved
    examples and the structured playbook/instructions/rules are included exactly
    as the conversation path includes them.
    """
    if not principal.can("agent:read"):
        raise Forbidden("missing permission agent:read")
    agent = await _load_agent(db, principal.tenant_id, agent_id)

    version: AgentVersion | None = None
    if source == "published":
        if agent.current_version_id is None:
            raise Conflict("this agent has no published version yet")
        version = (
            await db.execute(
                select(AgentVersion).where(AgentVersion.id == agent.current_version_id)
            )
        ).scalar_one()

    examples = await _load_approved_examples(db, principal.tenant_id, agent_id)

    if version is not None:
        cfg = version.config or {}
        def pick(field: str, default: Any) -> Any:
            return cfg.get(field, default)

        inputs = PromptInputs(
            agent_name=str(pick("name", agent.name)),
            company_facts=str(pick("company_facts", "")),
            business_facts=dict(pick("business_facts", {}) or {}),
            custom_system_prompt=str(pick("system_prompt", "")),
            playbook=dict(pick("playbook", {}) or {}),
            instructions=dict(pick("instructions", {}) or {}),
            agent_rules=dict(pick("agent_rules", {}) or {}),
            default_language=str(pick("default_language", agent.default_language)),
            supported_languages=list(pick("supported_languages", []) or []),
            address_form=str(pick("address_form", agent.address_form)),
            albanian_variant=str(pick("albanian_variant", agent.albanian_variant)),
            response_style=str(pick("response_style", agent.response_style)),
            max_tokens=int(pick("max_tokens", agent.max_tokens)),
            disclosure_required=bool(pick("disclosure_required", agent.disclosure_required)),
            disclosure_text=str(pick("disclosure_text", "") or ""),
            recording_notice_text=str(pick("recording_notice_text", "") or ""),
            is_recording=pick("recording_mode", agent.recording_mode) != "off",
            custom_vocabulary=list(pick("custom_vocabulary", []) or []),
            timezone=str(pick("timezone", agent.timezone)),
            output_language=str(pick("default_language", agent.default_language)),
            approved_examples=_format_examples(examples, str(pick("default_language", agent.default_language))),
            compact=get_settings().agent_prompt_compact,
        )
        prompt_hash = version.prompt_hash
        version_number: int | None = version.version_number
    else:
        inputs = PromptInputs(
            agent_name=agent.name,
            company_facts=agent.company_facts,
            business_facts=dict(agent.business_facts or {}),
            custom_system_prompt=agent.system_prompt,
            playbook=dict(agent.playbook or {}),
            instructions=dict(agent.instructions or {}),
            agent_rules=dict(agent.agent_rules or {}),
            default_language=agent.default_language,
            supported_languages=list(agent.supported_languages),
            address_form=agent.address_form,
            albanian_variant=agent.albanian_variant,
            response_style=agent.response_style,
            max_tokens=agent.max_tokens,
            disclosure_required=agent.disclosure_required,
            disclosure_text=agent.disclosure_text,
            recording_notice_text=agent.recording_notice_text,
            is_recording=agent.recording_mode != "off",
            custom_vocabulary=list(agent.custom_vocabulary),
            timezone=agent.timezone,
            output_language=agent.default_language,
            approved_examples=_format_examples(examples, agent.default_language),
            compact=get_settings().agent_prompt_compact,
        )
        prompt_hash = _prompt_hash(agent)
        version_number = None

    prompt = build_system_prompt(inputs)
    # Phase 3 §4: advanced diagnostics — what the prompt costs and why.
    # Bound tool schemas (not selected ones) are measured, so the owner sees
    # the worst-case request size that a small model has to absorb.
    tool_specs = []
    if principal.can("agent:read"):
        from app.services.tool_catalogue import get_tool_registry

        registry = get_tool_registry()
        binding_names = list(
            (
                await db.execute(
                    select(AgentToolBinding.tool_name).where(
                        AgentToolBinding.agent_id == agent_id,
                        AgentToolBinding.tenant_id == principal.tenant_id,
                    )
                )
            ).scalars().all()
        )
        for name in binding_names:
            try:
                definition = registry.get(name)
            except Exception:
                continue
            if definition is not None and definition.callable:
                from app.agent.prompt import tool_specs_from_definitions

                tool_specs.extend(tool_specs_from_definitions([definition]))
    diagnostics = prompt_diagnostics(inputs, prompt, tool_specs=tool_specs, history=[])
    diagnostics["context_budget_tokens"] = get_settings().agent_context_budget_tokens
    diagnostics["tool_top_k"] = get_settings().agent_tool_top_k
    return {
        "system_prompt": prompt,
        "prompt_hash": prompt_hash,
        "estimated_tokens": str(len(prompt) // 4),
        "source": source,
        "config_version": version_number,
        "approved_examples": len(examples),
        "diagnostics": diagnostics,
    }


def _format_examples(examples: list[dict], language: str) -> list[str]:
    """Language-filtered, budgeted example texts (same rule as the live session)."""
    out: list[str] = []
    for ex in examples:
        if str(ex.get("language") or "").lower() not in {"all", language}:
            continue
        customer = str(ex.get("customer_says") or "").strip()[:400]
        assistant = str(ex.get("assistant_should_say") or "").strip()[:400]
        if not customer or not assistant:
            continue
        line = f"Customer: {customer}\nAssistant: {assistant}"
        if ex.get("action_hint"):
            line += f"\nAction: {str(ex['action_hint'])[:200]}"
        if ex.get("why"):
            line += f"\nWhy: {str(ex['why'])[:300]}"
        out.append(line)
        if len(out) >= 6:
            break
    return out


# --------------------------------------------------------------------------------------
# Test console (spec §68) — text mode
# --------------------------------------------------------------------------------------


@router.post("/{agent_id}/test", response_model=TestMessageResponse)
async def test_agent(
    agent_id: uuid.UUID,
    payload: TestMessageRequest,
    principal: TenantPrincipal,
    db: DbSession,
) -> TestMessageResponse:
    """Text-mode conversation against the real agent configuration.

    Phase 2 honesty rules:
    * the scripted stand-in is only reachable with the explicit ``allow_simulated``
      opt-in (automated tests, labelled developer simulations) — the owner's
      playground with no model connected gets ``blocked_reason=model_not_connected``;
    * ``use_published`` runs the published snapshot, not the editable draft;
    * the response names the provider, model and configuration version that
      actually produced the reply.
    """
    if not principal.can("agent:read"):
        raise Forbidden("missing permission agent:read")

    agent = await _load_active_agent(db, principal.tenant_id, agent_id)

    bindings = (
        (
            await db.execute(
                select(AgentToolBinding).where(
                    AgentToolBinding.agent_id == agent_id, AgentToolBinding.enabled.is_(True)
                )
            )
        )
        .scalars()
        .all()
    )

    from app.services.tool_catalogue import get_tool_registry

    registry = get_tool_registry()

    # Which configuration? Draft (default) or the published snapshot.
    config_source = "draft"
    config_version: int | None = None
    overlay: dict | None = None
    if payload.use_published:
        if agent.current_version_id is None:
            raise Conflict("this agent has no published version yet")
        version = (
            await db.execute(
                select(AgentVersion).where(AgentVersion.id == agent.current_version_id)
            )
        ).scalar_one()
        overlay = dict(version.config or {})
        config_source = "published"
        config_version = version.version_number

    examples = await _load_approved_examples(db, principal.tenant_id, agent_id)
    config = _session_config(
        agent,
        principal,
        bindings,
        model_override=payload.model,
        overlay=overlay,
        # session metadata from the authenticated console request — the
        # fallback line for request_callback; model output is never trusted
        caller_number=(payload.caller_number or "").strip() or None,
    )
    config.approved_examples = examples

    # No silent scripted fallback: only an explicit opt-in registers the stand-in.
    built = await build_router_for_tenant(
        db, principal.tenant_id, include_scripted=payload.allow_simulated
    )

    session_id = payload.session_id or str(uuid.uuid4())
    session = _console_sessions.get(session_id)
    if session is None:
        session = AgentSession(
            config,
            router=built.router,
            tools=registry,
            retriever=await _build_retriever(db, principal.tenant_id, agent.id),
            commercial_mode=principal.tenant_id is not None,
            # Without this every tool that needs to read or write outside itself takes its
            # degraded path — which is how an opt-out request came to be acknowledged without
            # being recorded. See app/services/tool_services.py.
            tool_services=build_tool_services(
                db,
                principal.tenant_id,
                actor_user_id=principal.user_id,
                timezone=agent.timezone,
            ),
        )
        session.start(language=payload.language)
        if len(_console_sessions) >= _MAX_CONSOLE_SESSIONS:
            _console_sessions.pop(next(iter(_console_sessions)))
        _console_sessions[session_id] = session

    result = await session.respond(payload.message, language=payload.language)

    return TestMessageResponse(
        session_id=session_id,
        reply=result.reply,
        language=result.language,
        tool_calls=[
            {
                "name": execution.name,
                "arguments": execution.arguments,
                "ok": execution.ok,
                "error": execution.error,
                "duration_ms": execution.duration_ms,
            }
            for execution in result.tool_executions
        ],
        retrieved=result.retrieved,
        latency={k: round(v, 2) for k, v in result.latency.items()},
        provider=result.provider,
        model=result.model,
        simulated=result.simulated,
        blocked_reason=result.blocked_reason,
        tokens=result.tokens,
        interrupted=result.interrupted,
        config_source=config_source,
        config_version=config_version,
    )


@router.delete("/test/sessions/{session_id}", response_model=Message)
async def reset_console_session(session_id: str, principal: TenantPrincipal) -> Message:
    _console_sessions.pop(session_id, None)
    return Message(message="session cleared")


# --------------------------------------------------------------------------------------
# Hardware-aware model guidance for the agent editor
# --------------------------------------------------------------------------------------


@router.get("/{agent_id}/model-recommendations")
async def model_recommendations(
    agent_id: uuid.UUID, principal: TenantPrincipal, db: DbSession
) -> dict[str, object]:
    """Tell the editor which models actually fit this machine (spec §4, ADR-008)."""
    if not principal.can("agent:read"):
        raise Forbidden("missing permission agent:read")
    await _load_agent(db, principal.tenant_id, agent_id)

    hardware = detect_hardware()
    candidates = {
        "llm": ["qwen3", "mistral-small-3", "phi-4", "tinyllama-1.1b"],
        "stt": ["whisper", "faster-whisper", "sherpa-onnx"],
        "tts": ["chatterbox", "piper1-gpl", "sherpa-onnx"],
        "embedding": ["bge-m3", "multilingual-e5"],
    }
    fits: dict[str, list[dict[str, object]]] = {}
    for kind, keys in candidates.items():
        fits[kind] = []
        for key in keys:
            fit = check_model_fit(model_key=key, report=hardware)
            fits[kind].append({"model_key": key, "fits": fit.fits, "reason": fit.reason})

    return {
        "profile": hardware.profile.value,
        "summary": f"{hardware.cpu_name}, {hardware.ram_total_gb:.1f} GB RAM, "
        f"{hardware.recommended_concurrent_calls} concurrent call(s)",
        "warnings": hardware.warnings,
        "recommendations": fits,
    }


# --------------------------------------------------------------------------------------
# Examples & Training (Phase 2) — owner-approved examples and draft corrections
# --------------------------------------------------------------------------------------


async def _load_example(
    db: DbSession, tenant_id: uuid.UUID, agent_id: uuid.UUID, example_id: uuid.UUID
) -> AgentExample:
    row = (
        await db.execute(
            select(AgentExample).where(
                AgentExample.id == example_id,
                AgentExample.agent_id == agent_id,
                AgentExample.tenant_id == tenant_id,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise NotFound("example not found")
    return row


@router.get("/{agent_id}/examples", response_model=list[ExamplePublic])
async def list_examples(
    agent_id: uuid.UUID,
    principal: TenantPrincipal,
    db: DbSession,
    status_filter: str | None = Query(default=None, alias="status", pattern="^(draft|approved|disabled)$"),
    language: str | None = Query(default=None, max_length=10),
) -> list[ExamplePublic]:
    if not principal.can("agent:read"):
        raise Forbidden("missing permission agent:read")
    await _load_agent(db, principal.tenant_id, agent_id)

    conditions = [
        AgentExample.agent_id == agent_id,
        AgentExample.tenant_id == principal.tenant_id,
    ]
    if status_filter:
        conditions.append(AgentExample.status == status_filter)

    rows = (
        (
            await db.execute(
                select(AgentExample)
                .where(*conditions)
                .order_by(AgentExample.updated_at.desc())
                .limit(500)
            )
        )
        .scalars()
        .all()
    )
    if language:
        # N1: canonical comparison — "?language=en-US" also finds legacy
        # rows stored as "en-us"/"EN_US"; bare "en" matches only "en" rows
        wanted = normalize_language_tag(language)
        rows = [r for r in rows if normalize_language_tag(r.language) == wanted]
    return [ExamplePublic.model_validate(r) for r in rows]


@router.post("/{agent_id}/examples", response_model=ExamplePublic, status_code=status.HTTP_201_CREATED)
async def create_example(
    agent_id: uuid.UUID,
    payload: ExampleCreate,
    principal: TenantPrincipal,
    db: DbSession,
    request: Request,
) -> ExamplePublic:
    """Create an example or save a playground correction.

    Corrections arrive as ``origin=correction`` with the original exchange kept
    for context; they start as ``draft`` unless the caller explicitly says
    otherwise, and only ``approved`` rows ever reach the prompt. Nothing here
    fine-tunes weights — examples are instructions, not training data.
    """
    if not principal.can("agent:write"):
        raise Forbidden("missing permission agent:write")
    await _load_agent(db, principal.tenant_id, agent_id)

    row = AgentExample(
        tenant_id=principal.tenant_id,
        agent_id=agent_id,
        customer_says=payload.customer_says,
        assistant_should_say=payload.assistant_should_say,
        action_hint=payload.action_hint,
        why=payload.why,
        language=payload.language,
        scenario=payload.scenario,
        status=payload.status,
        origin=payload.origin,
        source_message=payload.source_message,
        source_reply=payload.source_reply,
        created_by_id=principal.user_id,
    )
    db.add(row)
    await db.flush()

    await audit.record(
        db,
        action=AuditAction.CREATE,
        resource_type="agent_example",
        resource_id=row.id,
        tenant_id=principal.tenant_id,
        actor_user_id=principal.user_id,
        description=(
            f"{'corrected' if payload.origin == 'correction' else 'added'} example "
            f"for agent {agent_id} ({payload.language}, {payload.status})"
        ),
        ip_address=request.client.host if request.client else None,
    )
    await db.commit()
    return ExamplePublic.model_validate(row)


@router.patch("/{agent_id}/examples/{example_id}", response_model=ExamplePublic)
async def update_example(
    agent_id: uuid.UUID,
    example_id: uuid.UUID,
    payload: ExampleUpdate,
    principal: TenantPrincipal,
    db: DbSession,
) -> ExamplePublic:
    if not principal.can("agent:write"):
        raise Forbidden("missing permission agent:write")
    row = await _load_example(db, principal.tenant_id, agent_id, example_id)

    updates = payload.model_dump(exclude_unset=True)
    for key, value in updates.items():
        setattr(row, key, value)
    await db.commit()
    return ExamplePublic.model_validate(row)


@router.delete("/{agent_id}/examples/{example_id}", response_model=Message)
async def delete_example(
    agent_id: uuid.UUID,
    example_id: uuid.UUID,
    principal: TenantPrincipal,
    db: DbSession,
) -> Message:
    if not principal.can("agent:write"):
        raise Forbidden("missing permission agent:write")
    row = await _load_example(db, principal.tenant_id, agent_id, example_id)
    await db.delete(row)
    await db.commit()
    return Message(message="example deleted")
