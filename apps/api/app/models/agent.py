"""Agents, their immutable versions, and their tool/knowledge bindings."""

from __future__ import annotations

import enum
import uuid
from datetime import datetime

from sqlalchemy import Boolean, Float, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, SoftDeleteMixin, TimestampMixin, UUIDPrimaryKeyMixin
from app.db.types import JSONType, StringEnum, TimestampType, UUIDType


class AgentStatus(str, enum.Enum):
    DRAFT = "draft"
    PUBLISHED = "published"
    ARCHIVED = "archived"


class AgentDirection(str, enum.Enum):
    INBOUND = "inbound"
    OUTBOUND = "outbound"
    BOTH = "both"


class UseCaseTemplate(str, enum.Enum):
    """Built-in agent templates. Values are the API-facing keys (lowercase snake)."""

    CUSTOM_BLANK = "custom_blank"
    INBOUND_RECEPTIONIST = "inbound_receptionist"
    INBOUND_SALES = "inbound_sales"
    OUTBOUND_SALES = "outbound_sales"
    LEAD_QUALIFICATION = "lead_qualification"
    CUSTOMER_SUPPORT = "customer_support"
    TECHNICAL_SUPPORT_INTAKE = "technical_support_intake"
    APPOINTMENT_BOOKING = "appointment_booking"
    APPOINTMENT_REMINDER = "appointment_reminder"
    RESTAURANT_RESERVATION = "restaurant_reservation"
    ORDER_STATUS = "order_status"
    QUOTE_REQUEST = "quote_request"
    PRODUCT_INFORMATION = "product_information"
    COMPLAINT_RESOLUTION = "complaint_resolution"
    RETURNS_EXCHANGES = "returns_exchanges"
    CUSTOMER_ONBOARDING = "customer_onboarding"
    RENEWAL_RETENTION = "renewal_retention"
    POST_PURCHASE_FOLLOWUP = "post_purchase_followup"
    SURVEY = "survey"
    CALLBACK_QUEUE = "callback_queue"
    SERVICE_DISPATCH = "service_dispatch"
    AUTOMOTIVE_SERVICE = "automotive_service"
    REAL_ESTATE_LEAD = "real_estate_lead"
    RECRUITING_SCREENING = "recruiting_screening"
    MULTILINGUAL_RECEPTIONIST = "multilingual_receptionist"


class Agent(UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin, Base):
    __tablename__ = "agents"

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType,
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    template: Mapped[str] = mapped_column(
        StringEnum(UseCaseTemplate), nullable=False, default=UseCaseTemplate.CUSTOM_BLANK
    )
    status: Mapped[AgentStatus] = mapped_column(
        StringEnum(AgentStatus), nullable=False, default=AgentStatus.DRAFT, index=True
    )
    direction: Mapped[AgentDirection] = mapped_column(
        StringEnum(AgentDirection), nullable=False, default=AgentDirection.INBOUND
    )
    default_language: Mapped[str] = mapped_column(String(10), nullable=False, default="de")
    supported_languages: Mapped[list] = mapped_column(JSONType, nullable=False, default=list)
    language_priority: Mapped[list] = mapped_column(JSONType, nullable=False, default=list)
    language_switch_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    albanian_variant: Mapped[str] = mapped_column(String(24), nullable=False, default="standard")
    address_form: Mapped[str] = mapped_column(String(8), nullable=False, default="du")
    llm_model_key: Mapped[str | None] = mapped_column(String(120), nullable=True)
    stt_model_key: Mapped[str | None] = mapped_column(String(120), nullable=True)
    tts_model_key: Mapped[str | None] = mapped_column(String(120), nullable=True)
    embedding_model_key: Mapped[str | None] = mapped_column(String(120), nullable=True)
    voice_id: Mapped[str | None] = mapped_column(String(160), nullable=True)
    fallback_provider_order: Mapped[list] = mapped_column(JSONType, nullable=False, default=list)
    system_prompt: Mapped[str] = mapped_column(Text, nullable=False, default="")
    company_facts: Mapped[str] = mapped_column(Text, nullable=False, default="")
    #: Phase 3.1 structured business facts (services/prices, opening hours,
    #: dated exceptions) — arbitrary businesses, never hard-coded benchmarks.
    business_facts: Mapped[dict | None] = mapped_column(JSONType, nullable=True, default=None)
    greeting: Mapped[str] = mapped_column(Text, nullable=False, default="")
    ending: Mapped[str] = mapped_column(Text, nullable=False, default="")
    temperature: Mapped[float] = mapped_column(Float, nullable=False, default=0.4)
    max_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=800)
    speaking_speed: Mapped[float] = mapped_column(Float, nullable=False, default=1.0)
    response_style: Mapped[str] = mapped_column(String(32), nullable=False, default="balanced")
    sentiment_behavior: Mapped[str] = mapped_column(String(32), nullable=False, default="neutral")
    interruption_sensitivity: Mapped[float] = mapped_column(Float, nullable=False, default=0.5)
    backchannels_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    adaptive_verbosity: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    max_call_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=900)
    silence_timeout_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=20)
    max_retries: Mapped[int] = mapped_column(Integer, nullable=False, default=2)
    disclosure_required: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    disclosure_text: Mapped[str] = mapped_column(Text, nullable=False, default="")
    recording_notice_text: Mapped[str] = mapped_column(Text, nullable=False, default="")
    recording_mode: Mapped[str] = mapped_column(String(16), nullable=False, default="off")
    transfer_rules: Mapped[dict] = mapped_column(JSONType, nullable=False, default=dict)
    voicemail_rules: Mapped[dict] = mapped_column(JSONType, nullable=False, default=dict)
    business_hours: Mapped[dict] = mapped_column(JSONType, nullable=False, default=dict)
    timezone: Mapped[str] = mapped_column(String(64), nullable=False, default="Europe/Belgrade")
    post_call_workflow: Mapped[dict] = mapped_column(JSONType, nullable=False, default=dict)
    summary_template: Mapped[str] = mapped_column(String(32), nullable=False, default="generic")
    webhook_ids: Mapped[list] = mapped_column(JSONType, nullable=False, default=list)
    custom_vocabulary: Mapped[list] = mapped_column(JSONType, nullable=False, default=list)
    pronunciation_lexicon: Mapped[dict] = mapped_column(JSONType, nullable=False, default=dict)
    #: Structured conversation playbook (Phase 2): opening, required questions,
    #: qualification, objections, troubleshooting, follow-up, closing, callback
    #: conditions, required confirmations — owner-editable, no code changes.
    playbook: Mapped[dict] = mapped_column(JSONType, nullable=False, default=dict, server_default="{}")
    #: Plain-language owner instructions: personality, tone, objective, sales and
    #: support approach, closing behaviour. Rendered into the effective prompt.
    instructions: Mapped[dict] = mapped_column(JSONType, nullable=False, default=dict, server_default="{}")
    #: Owner-configurable required behaviours and forbidden actions. These are
    #: *business* rules enforced through the prompt; platform security rules stay
    #: in app/agent/prompt.py and cannot be edited away from here.
    agent_rules: Mapped[dict] = mapped_column(JSONType, nullable=False, default=dict, server_default="{}")
    current_version_id: Mapped[uuid.UUID | None] = mapped_column(UUIDType, nullable=True)
    published_at: Mapped[datetime | None] = mapped_column(TimestampType, nullable=True)
    last_tested_at: Mapped[datetime | None] = mapped_column(TimestampType, nullable=True)

    __table_args__ = (
        UniqueConstraint("tenant_id", "name", name="uq_agent_tenant_name"),
        Index("ix_agent_tenant_direction", "tenant_id", "direction"),
        Index("ix_agent_tenant_status", "tenant_id", "status"),
    )


class AgentVersion(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """An immutable snapshot of an agent's configuration at publish time."""

    __tablename__ = "agent_versions"

    agent_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType,
        ForeignKey("agents.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType,
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    version_number: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    label: Mapped[str] = mapped_column(String(80), nullable=False, default="")
    changelog: Mapped[str] = mapped_column(Text, nullable=False, default="")
    config: Mapped[dict] = mapped_column(JSONType, nullable=False, default=dict)
    prompt_hash: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    is_published: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, index=True)
    published_at: Mapped[datetime | None] = mapped_column(TimestampType, nullable=True)
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(UUIDType, nullable=True)

    __table_args__ = (
        UniqueConstraint("agent_id", "version_number", name="uq_agent_version_number"),
    )


class AgentExample(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """An owner-approved conversation example or correction (Phase 2).

    Examples are *instructions*, not training data: they are rendered into the
    system prompt for subsequent conversations. Nothing here fine-tunes weights,
    and nothing is learned automatically from unapproved customer conversations —
    a correction lands as ``status=draft`` until the owner approves it.
    """

    __tablename__ = "agent_examples"

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True
    )
    agent_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType, ForeignKey("agents.id", ondelete="CASCADE"), nullable=False, index=True
    )
    customer_says: Mapped[str] = mapped_column(Text, nullable=False, default="")
    assistant_should_say: Mapped[str] = mapped_column(Text, nullable=False, default="")
    action_hint: Mapped[str] = mapped_column(Text, nullable=False, default="")
    why: Mapped[str] = mapped_column(Text, nullable=False, default="")
    language: Mapped[str] = mapped_column(String(10), nullable=False, default="de")
    scenario: Mapped[str] = mapped_column(String(80), nullable=False, default="general")
    #: draft | approved | disabled — only ``approved`` reaches the prompt.
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="draft")
    #: manual | correction — corrections keep the original exchange for context.
    origin: Mapped[str] = mapped_column(String(16), nullable=False, default="manual")
    source_message: Mapped[str] = mapped_column(Text, nullable=False, default="")
    source_reply: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(UUIDType, nullable=True)

    __table_args__ = (Index("ix_agent_examples_status", "agent_id", "status"),)


class AgentToolBinding(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "agent_tool_bindings"

    agent_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType,
        ForeignKey("agents.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType,
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    tool_name: Mapped[str] = mapped_column(String(120), nullable=False, index=True)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    config: Mapped[dict] = mapped_column(JSONType, nullable=False, default=dict)
    requires_confirmation: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    timeout_s: Mapped[float | None] = mapped_column(Float, nullable=True)
    max_retries: Mapped[int | None] = mapped_column(Integer, nullable=True)

    __table_args__ = (
        UniqueConstraint("agent_id", "tool_name", name="uq_agent_tool"),
    )


class AgentKnowledgeBinding(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "agent_knowledge_bindings"

    agent_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType,
        ForeignKey("agents.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType,
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    knowledge_base_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType,
        ForeignKey("knowledge_bases.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    priority: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    __table_args__ = (
        UniqueConstraint("agent_id", "knowledge_base_id", name="uq_agent_kb"),
    )


class PromptExperiment(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "prompt_experiments"

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType,
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    agent_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType,
        ForeignKey("agents.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    variant_a_version_id: Mapped[uuid.UUID] = mapped_column(UUIDType, nullable=False)
    variant_b_version_id: Mapped[uuid.UUID] = mapped_column(UUIDType, nullable=False)
    traffic_split: Mapped[float] = mapped_column(Float, nullable=False, default=0.5)
    status: Mapped[str] = mapped_column(
        StringEnum(length=64), nullable=False, default="draft"
    )
    metric: Mapped[str] = mapped_column(String(64), nullable=False, default="success_rate")
    results: Mapped[dict] = mapped_column(JSONType, nullable=False, default=dict)
    started_at: Mapped[datetime | None] = mapped_column(TimestampType, nullable=True)
    ended_at: Mapped[datetime | None] = mapped_column(TimestampType, nullable=True)


__all__ = [
    "Agent",
    "AgentDirection",
    "AgentKnowledgeBinding",
    "AgentStatus",
    "AgentToolBinding",
    "AgentVersion",
    "PromptExperiment",
    "UseCaseTemplate",
]
