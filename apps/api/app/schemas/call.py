"""Call, transcript, summary, metric and tool-invocation schemas (spec §14, §30, §53)."""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, Field

from app.models.call import CallDirection, CallOutcomeEnum, CallState, Speaker
from app.schemas.common import ORMModel


class CallPublic(ORMModel):
    id: uuid.UUID
    tenant_id: uuid.UUID
    agent_id: uuid.UUID | None = None
    contact_id: uuid.UUID | None = None
    campaign_id: uuid.UUID | None = None
    direction: CallDirection
    state: CallState
    from_number: str | None = None
    to_number: str | None = None
    started_at: datetime | None = None
    answered_at: datetime | None = None
    ended_at: datetime | None = None
    duration_seconds: int
    talk_time_seconds: int
    language: str | None = None
    languages_detected: list[str] = Field(default_factory=list)
    outcome: CallOutcomeEnum | None = None
    disposition: str | None = None
    intent: str | None = None
    success: bool | None = None
    sentiment: str | None = None
    sentiment_score: float | None = None
    quality_score: int | None = None
    transfer_count: int
    interruption_count: int
    disclosure_played: bool
    recording_notice_played: bool
    consent_recorded: bool
    pii_redacted: bool
    llm_model: str | None = None
    stt_model: str | None = None
    tts_model: str | None = None
    llm_tokens: int
    external_cost_cents: int
    local_compute_seconds: int
    created_at: datetime


class TranscriptSegmentPublic(ORMModel):
    id: uuid.UUID
    speaker: Speaker
    text: str
    start_ms: int
    end_ms: int
    confidence: float | None = None
    language: str | None = None
    is_partial: bool
    was_interrupted: bool
    turn_index: int


class TranscriptPublic(ORMModel):
    id: uuid.UUID
    language: str | None = None
    full_text: str
    word_count: int
    avg_confidence: float | None = None
    segments: list[TranscriptSegmentPublic] = Field(default_factory=list)


class CallSummaryPublic(ORMModel):
    id: uuid.UUID
    template: str
    summary_text: str
    extracted_fields: dict = Field(default_factory=dict)
    next_action: str | None = None
    generated_by: str | None = None
    grounded: bool


class CallMetricPublic(ORMModel):
    id: uuid.UUID
    turn_index: int
    stage: str
    duration_ms: float
    provider: str | None = None
    model: str | None = None


class CallQualityPublic(ORMModel):
    id: uuid.UUID
    total: int
    task_success: float | None = None
    latency: float | None = None
    interruptions: float | None = None
    dead_air: float | None = None
    tool_reliability: float | None = None
    stt_confidence: float | None = None
    compliance: float | None = None
    sentiment: float | None = None
    evaluator: float | None = None
    notes: str | None = None


class ToolInvocationPublic(ORMModel):
    id: uuid.UUID
    call_id: uuid.UUID | None = None
    tool_name: str
    arguments: dict = Field(default_factory=dict)
    result: dict | None = None
    status: str
    error: str | None = None
    duration_ms: float
    side_effecting: bool
    confirmed_by_caller: bool
    created_at: datetime


class CallDetail(CallPublic):
    transcript: TranscriptPublic | None = None
    summary: CallSummaryPublic | None = None
    quality: CallQualityPublic | None = None
    metrics: list[CallMetricPublic] = Field(default_factory=list)
    tool_invocations: list[ToolInvocationPublic] = Field(default_factory=list)


class CallEventPublic(ORMModel):
    id: uuid.UUID
    event_type: str
    offset_ms: int
    payload: dict = Field(default_factory=dict)
    turn_index: int | None = None
    created_at: datetime


class LatencyPercentiles(BaseModel):
    """Stage-by-stage latency. p50/p90/p95/p99 as required by spec §14."""

    stage: str
    samples: int
    p50: float
    p90: float
    p95: float
    p99: float
    mean: float
    max: float


class LatencyReport(BaseModel):
    call_id: uuid.UUID | None = None
    window_hours: int = 24
    samples: int = 0
    stages: list[LatencyPercentiles] = Field(default_factory=list)
    end_to_end: LatencyPercentiles | None = None
    notes: list[str] = Field(default_factory=list)


class OutboundCallRequest(BaseModel):
    """Start an outbound call. Compliance is checked before anything is dialled (spec §35)."""

    to_number: str = Field(min_length=3, max_length=32)
    agent_id: uuid.UUID
    phone_number_id: uuid.UUID | None = None
    trunk_id: uuid.UUID | None = None
    contact_id: uuid.UUID | None = None
    language: str | None = Field(default=None, max_length=8)
    variables: dict = Field(default_factory=dict)
    #: Explicit acknowledgement for test calls to arbitrary numbers.
    acknowledge_test_call: bool = False


class OutboundCallResponse(BaseModel):
    call_id: uuid.UUID | None = None
    accepted: bool
    state: str
    detail: str = ""
    blocked_reason: str | None = None
    compliance: dict = Field(default_factory=dict)
    simulated: bool = True


class LiveCallInfo(BaseModel):
    call_id: uuid.UUID
    state: str
    direction: str
    from_number: str | None = None
    to_number: str | None = None
    language: str | None = None
    started_at: datetime | None = None
    duration_seconds: int = 0
    livekit_room: str | None = None
    last_turn_index: int = 0


class WebRtcTokenRequest(BaseModel):
    agent_id: uuid.UUID
    #: Browser test calls do not need a phone number at all — this is the zero-cost dev path.
    room_name: str | None = Field(default=None, max_length=120)
    participant_name: str = Field(default="browser", max_length=80)
    language: str | None = Field(default=None, max_length=8)


class WebRtcTokenResponse(BaseModel):
    url: str
    token: str
    room_name: str
    identity: str
    expires_in: int
    simulated: bool = True
    detail: str = ""
