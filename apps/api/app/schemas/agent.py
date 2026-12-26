"""Agent CRUD, versioning and template schemas (spec §17, §18)."""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, Field, field_validator, model_validator

from app.models.agent import AgentDirection, UseCaseTemplate
from app.schemas.common import ORMModel
from app.services.training_studio import normalize_language_tag


class AgentBase(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=4000)
    template: UseCaseTemplate = UseCaseTemplate.CUSTOM_BLANK
    direction: AgentDirection = AgentDirection.INBOUND

    default_language: str = Field(default="de", max_length=10)
    supported_languages: list[str] = Field(default_factory=lambda: ["de"])
    language_priority: list[str] = Field(default_factory=lambda: ["de"])
    language_switch_enabled: bool = True
    albanian_variant: str = Field(default="auto", pattern="^(auto|standard|kosovo)$")
    address_form: str = Field(default="Sie", pattern="^(Sie|Du)$")

    llm_model_key: str | None = None
    stt_model_key: str | None = None
    tts_model_key: str | None = None
    embedding_model_key: str | None = None
    voice_id: str | None = None
    fallback_provider_order: list[str] = Field(default_factory=list)

    system_prompt: str = Field(default="", max_length=40000)
    company_facts: str = Field(default="", max_length=40000)
    greeting: str = Field(default="", max_length=4000)
    ending: str = Field(default="", max_length=4000)
    temperature: float = Field(default=0.4, ge=0.0, le=2.0)
    max_tokens: int = Field(default=220, ge=16, le=4096)
    speaking_speed: float = Field(default=1.0, ge=0.5, le=2.0)
    response_style: str = Field(default="concise", max_length=32)
    sentiment_behavior: str = Field(default="adaptive", max_length=32)
    interruption_sensitivity: float = Field(default=0.5, ge=0.0, le=1.0)
    backchannels_enabled: bool = True
    adaptive_verbosity: bool = True
    max_call_seconds: int = Field(default=600, ge=30, le=7200)
    silence_timeout_seconds: int = Field(default=12, ge=3, le=120)
    max_retries: int = Field(default=1, ge=0, le=5)

    disclosure_required: bool = True
    disclosure_text: str = Field(default="", max_length=4000)
    recording_notice_text: str = Field(default="", max_length=4000)
    recording_mode: str = Field(default="off", pattern="^(off|mixed|separate)$")

    transfer_rules: dict = Field(default_factory=dict)
    voicemail_rules: dict = Field(default_factory=dict)
    business_hours: dict = Field(default_factory=dict)
    timezone: str = Field(default="Europe/Berlin", max_length=64)

    post_call_workflow: dict = Field(default_factory=dict)
    summary_template: str = Field(default="generic", max_length=32)
    webhook_ids: list[uuid.UUID] = Field(default_factory=list)

    custom_vocabulary: list[str] = Field(default_factory=list, max_length=500)
    pronunciation_lexicon: dict[str, str] = Field(default_factory=dict)

    #: Structured playbook sections (Phase 2) — keys are free-form English snake ids
    #: mapped to labels by the prompt builder; values are owner-written text.
    playbook: dict = Field(default_factory=dict)
    #: Plain-language instructions (personality, tone, objective, approaches…).
    instructions: dict = Field(default_factory=dict)
    #: {"required_behaviors": [str], "forbidden_actions": [str]} — owner business rules.
    agent_rules: dict = Field(default_factory=dict)

    @field_validator("supported_languages", "language_priority")
    @classmethod
    def _non_empty_langs(cls, v: list[str]) -> list[str]:
        cleaned = [lang.strip().lower() for lang in v if lang and lang.strip()]
        return cleaned or ["de"]

    @field_validator("default_language")
    @classmethod
    def _normalise_lang(cls, v: str) -> str:
        return v.strip().lower()


class AgentCreate(AgentBase):
    # Round-2 defect D13: AgentCreate silently DROPPED business_facts because
    # the field only existed on AgentUpdate — a create-with-facts call lost the
    # owner's accuracy foundation. It now round-trips like every other field.
    business_facts: BusinessFacts | None = None


class AgentUpdate(BaseModel):
    """Partial update — every field optional so the editor can PATCH one tab at a time."""

    model_config = {"extra": "forbid"}

    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = None
    direction: AgentDirection | None = None
    default_language: str | None = None
    supported_languages: list[str] | None = None
    language_priority: list[str] | None = None
    language_switch_enabled: bool | None = None
    albanian_variant: str | None = Field(default=None, pattern="^(auto|standard|kosovo)$")
    address_form: str | None = Field(default=None, pattern="^(Sie|Du)$")
    llm_model_key: str | None = None
    stt_model_key: str | None = None
    tts_model_key: str | None = None
    embedding_model_key: str | None = None
    voice_id: str | None = None
    fallback_provider_order: list[str] | None = None
    system_prompt: str | None = None
    company_facts: str | None = None
    business_facts: BusinessFacts | None = None
    greeting: str | None = None
    ending: str | None = None
    temperature: float | None = Field(default=None, ge=0.0, le=2.0)
    max_tokens: int | None = Field(default=None, ge=16, le=4096)
    speaking_speed: float | None = Field(default=None, ge=0.5, le=2.0)
    response_style: str | None = None
    sentiment_behavior: str | None = None
    interruption_sensitivity: float | None = Field(default=None, ge=0.0, le=1.0)
    backchannels_enabled: bool | None = None
    adaptive_verbosity: bool | None = None
    max_call_seconds: int | None = Field(default=None, ge=30, le=7200)
    silence_timeout_seconds: int | None = Field(default=None, ge=3, le=120)
    max_retries: int | None = Field(default=None, ge=0, le=5)
    disclosure_required: bool | None = None
    disclosure_text: str | None = None
    recording_notice_text: str | None = None
    recording_mode: str | None = Field(default=None, pattern="^(off|mixed|separate)$")
    transfer_rules: dict | None = None
    voicemail_rules: dict | None = None
    business_hours: dict | None = None
    timezone: str | None = None
    post_call_workflow: dict | None = None
    summary_template: str | None = None
    webhook_ids: list[uuid.UUID] | None = None
    custom_vocabulary: list[str] | None = None
    pronunciation_lexicon: dict[str, str] | None = None
    playbook: dict | None = None
    instructions: dict | None = None
    agent_rules: dict | None = None


class AgentPublic(ORMModel):
    id: uuid.UUID
    tenant_id: uuid.UUID
    name: str
    description: str
    template: str
    status: str
    direction: str
    default_language: str
    supported_languages: list[str]
    voice_id: str | None = None
    llm_model_key: str | None = None
    stt_model_key: str | None = None
    tts_model_key: str | None = None
    greeting: str
    disclosure_required: bool
    recording_mode: str
    max_call_seconds: int
    timezone: str
    current_version_id: uuid.UUID | None = None
    published_at: datetime | None = None
    last_tested_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class AgentDetail(AgentPublic):
    """Full editable representation — everything the editor tabs need."""

    language_priority: list[str]
    language_switch_enabled: bool
    albanian_variant: str
    address_form: str
    embedding_model_key: str | None = None
    fallback_provider_order: list[str]
    system_prompt: str
    company_facts: str
    business_facts: BusinessFacts | None = None
    ending: str
    temperature: float
    max_tokens: int
    speaking_speed: float
    response_style: str
    sentiment_behavior: str
    interruption_sensitivity: float
    backchannels_enabled: bool
    adaptive_verbosity: bool
    silence_timeout_seconds: int
    max_retries: int
    disclosure_text: str
    recording_notice_text: str
    transfer_rules: dict
    voicemail_rules: dict
    business_hours: dict
    post_call_workflow: dict
    summary_template: str
    webhook_ids: list[uuid.UUID]
    custom_vocabulary: list[str]
    pronunciation_lexicon: dict[str, str]
    playbook: dict
    instructions: dict
    agent_rules: dict


class AgentVersionPublic(ORMModel):
    id: uuid.UUID
    agent_id: uuid.UUID
    version_number: int
    label: str
    changelog: str
    prompt_hash: str
    is_published: bool
    published_at: datetime | None = None
    created_at: datetime


class AgentVersionDetail(AgentVersionPublic):
    """One version INCLUDING its stored configuration snapshot — the data the
    UI needs to show what actually differs between draft and published."""

    config: dict = Field(default_factory=dict)


class PublishRequest(BaseModel):
    label: str = Field(default="", max_length=80)
    changelog: str = Field(default="", max_length=4000)


class RollbackRequest(BaseModel):
    version_id: uuid.UUID


class ExamplePublic(ORMModel):
    """One owner-approved example or draft correction."""

    id: uuid.UUID
    agent_id: uuid.UUID
    customer_says: str
    assistant_should_say: str
    action_hint: str
    why: str
    language: str
    scenario: str
    status: str  # draft | approved | disabled
    origin: str  # manual | correction
    source_message: str
    source_reply: str
    created_at: datetime
    updated_at: datetime


class ExampleCreate(BaseModel):
    customer_says: str = Field(default="", max_length=4000)
    assistant_should_say: str = Field(default="", max_length=4000)
    action_hint: str = Field(default="", max_length=400)
    why: str = Field(default="", max_length=2000)
    language: str = Field(default="de", max_length=10)
    scenario: str = Field(default="general", max_length=80)
    status: str = Field(default="draft", pattern="^(draft|approved|disabled)$")
    origin: str = Field(default="manual", pattern="^(manual|correction)$")
    source_message: str = Field(default="", max_length=8000)
    source_reply: str = Field(default="", max_length=8000)

    @field_validator("language")
    @classmethod
    def _lang(cls, v: str) -> str:
        # N1: store the CANONICAL tag ("en-us"/"EN_US" → "en-US", bare "en"
        # stays "en") — the old lower() stored "en-us", which the Training
        # Studio en-US variant tuple then silently excluded.
        return normalize_language_tag(v)


class ExampleUpdate(BaseModel):
    """Partial edit plus status transitions (draft → approved → disabled)."""

    model_config = {"extra": "forbid"}

    customer_says: str | None = Field(default=None, max_length=4000)
    assistant_should_say: str | None = Field(default=None, max_length=4000)
    action_hint: str | None = Field(default=None, max_length=400)
    why: str | None = Field(default=None, max_length=2000)
    language: str | None = Field(default=None, max_length=10)
    scenario: str | None = Field(default=None, max_length=80)
    status: str | None = Field(default=None, pattern="^(draft|approved|disabled)$")

    @field_validator("language")
    @classmethod
    def _lang(cls, v: str | None) -> str | None:
        # N1: updates canonicalize exactly like creation — a PATCH can no
        # longer reintroduce a non-canonical tag ("en-us", "EN_US", …).
        return normalize_language_tag(v) if v is not None else None


class TemplateInfo(BaseModel):
    key: str
    name: str
    description: str
    direction: str
    default_language: str
    suggested_tools: list[str] = Field(default_factory=list)
    greeting_de: str = ""
    greeting_sq: str = ""
    greeting_en: str = ""
    system_prompt_de: str = ""


class TestMessageRequest(BaseModel):
    """Text-mode agent console (spec §68)."""

    message: str = Field(min_length=1, max_length=8000)
    language: str | None = None
    #: Continue an existing console session; omit to start a new one.
    session_id: str | None = None
    #: Explicit opt-in to the scripted stand-in. Automated tests and labelled
    #: developer simulations set this; the owner's playground never does — with no
    #: model connected the reply comes back blocked, not scripted (Phase 2).
    allow_simulated: bool = False
    #: One-off model override for this test turn (exact runtime model id).
    model: str | None = Field(default=None, max_length=160)
    #: Test the *published* version snapshot instead of the current draft.
    use_published: bool = False
    #: Calling line for this console session — authenticated request
    #: metadata from the owner's browser, never model-generated text.
    caller_number: str | None = Field(default=None, max_length=40)


class TestMessageResponse(BaseModel):
    session_id: str
    reply: str
    language: str
    tool_calls: list[dict] = Field(default_factory=list)
    retrieved: list[dict] = Field(default_factory=list)
    latency: dict = Field(default_factory=dict)
    provider: str | None = None
    model: str | None = None
    simulated: bool = False
    blocked_reason: str | None = None
    #: Total tokens for this turn when the provider reported usage (0 = not reported).
    tokens: int = 0
    #: Phase 3: true when the caller barged in mid-generation (kept partial reply).
    interrupted: bool = False
    #: Which configuration produced this reply: the editable draft or a published
    #: snapshot, plus that snapshot's version number (None while still draft).
    config_source: str = "draft"
    config_version: int | None = None
class AgentKnowledgeBasesUpdate(BaseModel):
    """Replace the agent's enabled knowledge-base bindings (Phase 3.1)."""

    knowledge_base_ids: list[uuid.UUID] = Field(default_factory=list)


class AgentKnowledgeBasesPublic(BaseModel):
    knowledge_base_ids: list[uuid.UUID] = Field(default_factory=list)
class BusinessService(BaseModel):
    """One sellable thing with an exact price the owner maintains."""

    name: str = Field(min_length=1, max_length=200)
    price: str | None = Field(default=None, max_length=64)
    currency: str = Field(default="EUR", max_length=8)
    #: "exact" = the price IS the price; "from" = starting-from price ("ab …");
    #: "estimate" = the owner's rough figure, never presented as fixed.
    #: The FactGuard refuses a from-price stated as an exact price and vice versa.
    price_qualifier: str = Field(default="exact", max_length=16, pattern="^(exact|from|estimate)$")
    #: Typical duration in minutes — shown to the agent and used as the default
    #: booking duration for this service (scheduling integration).
    duration_minutes: int | None = Field(default=None, ge=5, le=600)
    #: Active status: an inactive service is never quoted and never bookable.
    active: bool = True
    #: Booking eligibility: inactive services may exist for reference but are not
    #: bookable; bookable=False blocks the agent's book tool server-side.
    bookable: bool = True
    #: Optional unit as the owner phrases it ("pro Person", "per cut"). Spoken
    #: verbatim next to the price when set — never derived or recomputed.
    unit: str = Field(default="", max_length=64)
    notes: str = Field(default="", max_length=500)
    #: Alternative names in any language ("women's haircut", "Prisja e grave").
    #: FactGuard binds questions in ANY of these to this service, and the
    #: prompt shows them so a small model can identify the service across
    #: languages instead of answering "neutral".
    #: V2.2 A3 (V21-N5): aliases are how Standard-Albanian / Gheg price
    #: requests reach the RIGHT service deterministically — the owner adds
    #: them (no app-invented translations); the validator rejects an alias
    #: that would match two services (ambiguous matches stay impossible).
    aliases: list[str] = Field(default_factory=list, max_length=20)


class BusinessDiscount(BaseModel):
    """One owner-approved discount rule, quoted verbatim (never computed)."""

    #: What the discount is, as the owner phrases it ("10% for students").
    description: str = Field(min_length=1, max_length=200)
    #: When it applies ("Mon-Thu", "with student ID") — spoken next to it.
    conditions: str = Field(default="", max_length=200)
    #: V2.2 A3 (V21-N2): owner-authored per-language renderings. They are
    #: verbatim translations the owner provides — the app NEVER invents or
    #: machine-translates them. Empty = fall back to the base field.
    #: Persisted end-to-end: schema validation → API write → the
    #: agents.business_facts JSON column → FactGuard's description_{lang}
    #: renderer → the business-facts editor UI.
    description_de: str = Field(default="", max_length=200)
    conditions_de: str = Field(default="", max_length=200)
    description_en: str = Field(default="", max_length=200)
    conditions_en: str = Field(default="", max_length=200)
    description_sq: str = Field(default="", max_length=200)
    conditions_sq: str = Field(default="", max_length=200)


class BusinessException(BaseModel):
    """A dated override of the weekly hours (holiday, renovation, event)."""

    date: str = Field(min_length=4, max_length=32)
    label: str = Field(default="", max_length=200)
    closed: bool = True
    hours: str = Field(default="", max_length=120)


class BusinessFacts(BaseModel):
    """Structured, owner-maintained facts for arbitrary businesses (Phase 3.1 §3).

    Prompt-facts only — this is the accuracy foundation, not the Phase-4
    booking/CRM platform. Prices and hours are stored as the owner typed them
    and quoted verbatim; nothing here is ever derived or rounded by the app.
    """

    services: list[BusinessService] = Field(default_factory=list, max_length=200)
    #: weekday key (mon..sun) -> "09:00-18:00" | "closed" | free text
    opening_hours: dict[str, str] = Field(default_factory=dict)
    exceptions: list[BusinessException] = Field(default_factory=list, max_length=200)
    #: Owner-approved discount rules. FactGuard refuses invented discounts AND
    #: false "we have no discounts" denials while records exist.
    discounts: list[BusinessDiscount] = Field(default_factory=list, max_length=50)

    @model_validator(mode="after")
    def _no_contradictory_services(self) -> BusinessFacts:
        """Two services with the same name, or an alias that points at two
        different services, are contradictory facts: entity matching would have
        to guess which record a price belongs to. Reject them at save time."""
        def norm(value: str) -> str:
            return " ".join(value.casefold().split())

        names: dict[str, str] = {}
        for service in self.services:
            key = norm(service.name)
            if not key:
                continue
            if key in names:
                raise ValueError(
                    f"duplicate service name '{service.name}' — remove one before saving"
                )
            names[key] = service.name
        aliases: dict[str, str] = {}
        for service in self.services:
            owner = norm(service.name)
            for alias in service.aliases:
                key = norm(alias)
                if not key or key == owner:
                    continue
                if key in names and names[key] != service.name:
                    raise ValueError(
                        f"alias '{alias}' of '{service.name}' is already the name of "
                        f"another service — it would be ambiguous"
                    )
                if key in aliases and aliases[key] != service.name:
                    raise ValueError(
                        f"alias '{alias}' is used by both '{aliases[key]}' and "
                        f"'{service.name}' — it would be ambiguous"
                    )
                aliases[key] = service.name
        return self
