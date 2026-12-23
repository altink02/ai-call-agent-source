"""Integration, webhook, scheduled-job and evaluation schemas (spec §40, §41, §45, §74)."""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, Field

from app.models.eval import RunStatus, ScenarioLanguage
from app.models.integration import DeliveryStatus, IntegrationKind, JobStatus
from app.schemas.common import ORMModel

# --------------------------------------------------------------------------------------
# Integrations
# --------------------------------------------------------------------------------------


class IntegrationCreate(BaseModel):
    kind: IntegrationKind
    name: str = Field(min_length=1, max_length=160)
    provider_type: str = Field(min_length=1, max_length=64)
    base_url: str | None = Field(default=None, max_length=500)
    secret: str | None = Field(default=None, max_length=4000)
    config: dict = Field(default_factory=dict)
    enabled: bool = True


class IntegrationUpdate(BaseModel):
    name: str | None = None
    base_url: str | None = None
    secret: str | None = None
    config: dict | None = None
    enabled: bool | None = None


class IntegrationPublic(ORMModel):
    id: uuid.UUID
    kind: IntegrationKind
    name: str
    provider_type: str
    base_url: str | None = None
    config: dict = Field(default_factory=dict)
    enabled: bool
    has_secret: bool = False
    last_test_ok: bool | None = None
    last_test_detail: str | None = None
    created_at: datetime


# --------------------------------------------------------------------------------------
# Webhooks
# --------------------------------------------------------------------------------------


class WebhookCreate(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    url: str = Field(min_length=8, max_length=2000)
    events: list[str] = Field(default_factory=list)
    enabled: bool = True
    max_retries: int = Field(default=3, ge=0, le=10)
    timeout_s: float = Field(default=10.0, gt=0, le=120)
    headers: dict = Field(default_factory=dict)
    #: SSRF defence: an empty allowlist means outbound delivery is refused (spec §40).
    allowed_hosts: list[str] = Field(default_factory=list)


class WebhookUpdate(BaseModel):
    name: str | None = None
    url: str | None = None
    events: list[str] | None = None
    enabled: bool | None = None
    max_retries: int | None = Field(default=None, ge=0, le=10)
    timeout_s: float | None = Field(default=None, gt=0, le=120)
    headers: dict | None = None
    allowed_hosts: list[str] | None = None
    rotate_secret: bool = False


class WebhookPublic(ORMModel):
    id: uuid.UUID
    name: str
    url: str
    events: list[str] = Field(default_factory=list)
    enabled: bool
    max_retries: int
    timeout_s: float
    headers: dict = Field(default_factory=dict)
    allowed_hosts: list[str] = Field(default_factory=list)
    has_secret: bool = False
    created_at: datetime


class WebhookSecretResponse(BaseModel):
    """Returned exactly once, at creation or rotation."""

    webhook_id: uuid.UUID
    secret: str
    detail: str = "store this now; it is never shown again"


class WebhookDeliveryPublic(ORMModel):
    id: uuid.UUID
    webhook_id: uuid.UUID
    event_type: str
    payload: dict = Field(default_factory=dict)
    status: DeliveryStatus
    attempts: int
    response_status: int | None = None
    error: str | None = None
    delivered_at: datetime | None = None
    created_at: datetime


class WebhookTestResponse(BaseModel):
    ok: bool
    status_code: int | None = None
    latency_ms: float | None = None
    detail: str = ""
    blocked_reason: str | None = None
    simulated: bool = False


# --------------------------------------------------------------------------------------
# Scheduled jobs
# --------------------------------------------------------------------------------------


class ScheduledJobPublic(ORMModel):
    id: uuid.UUID
    job_type: str
    status: JobStatus
    payload: dict = Field(default_factory=dict)
    run_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None
    attempts: int
    max_attempts: int
    last_error: str | None = None
    created_at: datetime


# --------------------------------------------------------------------------------------
# Evaluation
# --------------------------------------------------------------------------------------


class EvaluationCasePublic(ORMModel):
    id: uuid.UUID
    suite_id: uuid.UUID | None = None
    key: str
    title: str
    language: ScenarioLanguage
    tags: list[str] = Field(default_factory=list)
    script: list = Field(default_factory=list)
    expectations: dict = Field(default_factory=dict)
    requires_hardware: bool
    created_at: datetime


class EvaluationSuitePublic(ORMModel):
    id: uuid.UUID
    agent_id: uuid.UUID | None = None
    name: str
    description: str
    mode: str
    tags: list[str] = Field(default_factory=list)
    thresholds: dict = Field(default_factory=dict)
    enabled: bool
    case_count: int = 0
    created_at: datetime


class EvaluationResultPublic(ORMModel):
    id: uuid.UUID
    case_key: str
    status: RunStatus
    score: float | None = None
    criteria: dict = Field(default_factory=dict)
    transcript: list = Field(default_factory=list)
    tool_calls: list = Field(default_factory=list)
    latency: dict = Field(default_factory=dict)
    failure_layer: str | None = None
    failure_reason: str | None = None
    skip_reason: str | None = None
    duration_ms: float


class EvaluationRunPublic(ORMModel):
    id: uuid.UUID
    suite_id: uuid.UUID | None = None
    agent_id: uuid.UUID | None = None
    status: RunStatus
    simulated: bool
    total_cases: int
    passed: int
    failed: int
    skipped: int
    score: float | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    environment: dict = Field(default_factory=dict)
    created_at: datetime


class EvaluationRunDetail(EvaluationRunPublic):
    results: list[EvaluationResultPublic] = Field(default_factory=list)


class EvaluationRunRequest(BaseModel):
    agent_id: uuid.UUID | None = None
    suite_id: uuid.UUID | None = None
    #: Restrict to a subset of languages, e.g. ["de"].
    languages: list[str] = Field(default_factory=list)
    #: Text-mode runs need no audio hardware and are always available.
    mode: str = Field(default="text", max_length=20)
    max_cases: int = Field(default=200, ge=1, le=2000)
    #: Side-effect policy for the run (V2 §6-C): "none" (default — the agent
    #: cannot execute any tool; cases expecting tools are skipped with the
    #: reason, never scored as a model failure) or "real" (agent's bound tools
    #: execute — owner explicitly accepts side effects for this batch).
    tool_mode: str = Field(default="none", pattern="^(none|real)$")


class AdaptiveSimulationRequest(BaseModel):
    """One adaptive customer-roleplay run (V2 §7).

    The customer role is played by SEQUENTIAL inference through the same local
    model the agent uses — never a second resident model, never a paid service.
    Only the customer's own scenario/goal is given to the customer prompt: no
    expected answers, no grading criteria, nothing the real caller would not
    know.
    """

    agent_id: uuid.UUID
    #: Optional persona key (friendly, impatient, …, custom) describing the
    #: caller's own demeanour — never grading instructions.
    persona: str = Field(default="custom", max_length=40)
    #: The customer's situation, in their own words (e.g. "my fringe is too long").
    scenario: str = Field(min_length=1, max_length=1000)
    #: What the customer wants from the call — again their words, not a rubric.
    goal: str = Field(default="", max_length=500)
    language: str = Field(default="de", pattern="^(de|en|sq)$")
    #: Hard bound on conversation length (agent replies counted).
    max_turns: int = Field(default=6, ge=1, le=12)
    #: Hard wall-clock bound for the whole run.
    deadline_seconds: int = Field(default=120, ge=5, le=300)
    #: Run against the published snapshot instead of the editable draft.
    use_published: bool = False
    #: Side-effect policy — "none" (default) keeps the agent read-only.
    tool_mode: str = Field(default="none", pattern="^(none|real)$")


class AdaptivePresetPublic(BaseModel):
    id: str
    name: str
    persona: str
    scenario: str
    goal: str
    language: str
    builtin: bool = False


class AdaptivePresetCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    persona: str = Field(default="custom", max_length=40)
    scenario: str = Field(min_length=1, max_length=1000)
    goal: str = Field(default="", max_length=500)
    language: str = Field(default="de", pattern="^(de|en|sq)$")


class EvaluationCaseCreate(BaseModel):
    """A saved client-simulation scenario (deterministic scripted customer)."""

    title: str = Field(min_length=1, max_length=300)
    key: str | None = Field(default=None, max_length=160)
    language: str = Field(default="de", pattern="^(de|sq|en|mixed)$")
    #: Customer turns in order — the bounded batch (<= 50 turns).
    script: list[str] = Field(min_length=1, max_length=50)
    expectations: dict = Field(default_factory=dict)
    tags: list[str] = Field(default_factory=list)
    suite_id: uuid.UUID | None = None
