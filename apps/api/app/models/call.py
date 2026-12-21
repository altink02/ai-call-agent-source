"""Calls and everything attached to a single call: audio, events, metrics, transcripts."""

from __future__ import annotations

import enum
import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.db.types import JSONType, MoneyCents, StringEnum, TimestampType, UUIDType


class CallDirection(str, enum.Enum):
    INBOUND = "inbound"
    OUTBOUND = "outbound"


class CallState(str, enum.Enum):
    """Where a call is right now. Terminal states are COMPLETED / FAILED.

    The sub-states (LISTENING/SPEAKING/THINKING/...) describe the agent's turn pipeline inside
    ACTIVE and are what the conversation loop moves through turn by turn.
    """

    INITIALIZING = "initializing"
    RINGING = "ringing"
    ACTIVE = "active"
    LISTENING = "listening"
    SPEAKING = "speaking"
    THINKING = "thinking"
    TOOL_RUNNING = "tool_running"
    HOLDING = "holding"
    INTERRUPTED = "interrupted"
    TRANSFERRING = "transferring"
    ENDING = "ending"
    COMPLETED = "completed"
    FAILED = "failed"


class CallOutcomeEnum(str, enum.Enum):
    SUCCESS = "success"
    NO_ANSWER = "no_answer"
    BUSY = "busy"
    FAILED = "failed"
    VOICEMAIL = "voicemail"
    OPT_OUT = "opt_out"


class Speaker(str, enum.Enum):
    AGENT = "agent"
    CALLER = "caller"


class Call(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "calls"

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType,
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    agent_id: Mapped[uuid.UUID | None] = mapped_column(
        UUIDType,
        ForeignKey("agents.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    agent_version_id: Mapped[uuid.UUID | None] = mapped_column(UUIDType, nullable=True)
    contact_id: Mapped[uuid.UUID | None] = mapped_column(
        UUIDType,
        ForeignKey("contacts.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    campaign_id: Mapped[uuid.UUID | None] = mapped_column(
        UUIDType,
        ForeignKey("campaigns.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    phone_number_id: Mapped[uuid.UUID | None] = mapped_column(
        UUIDType,
        ForeignKey("phone_numbers.id", ondelete="SET NULL"),
        nullable=True,
    )
    direction: Mapped[CallDirection] = mapped_column(
        StringEnum(CallDirection), nullable=False, index=True
    )
    state: Mapped[CallState] = mapped_column(
        StringEnum(CallState), nullable=False, default=CallState.INITIALIZING, index=True
    )
    from_number: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    to_number: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    sip_call_id: Mapped[str | None] = mapped_column(String(200), nullable=True, index=True)
    #: WhatsApp Cloud API call id (``wacid.…``) for business-initiated calls; the
    #: webhook events correlate back to this row through it (and through the
    #: ``biz_opaque_callback_data`` echo, which carries this row's UUID).
    wa_call_id: Mapped[str | None] = mapped_column(String(200), nullable=True, index=True)
    livekit_room: Mapped[str | None] = mapped_column(String(200), nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(TimestampType, nullable=True, index=True)
    answered_at: Mapped[datetime | None] = mapped_column(TimestampType, nullable=True)
    ended_at: Mapped[datetime | None] = mapped_column(TimestampType, nullable=True, index=True)
    duration_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    talk_time_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    silence_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    language: Mapped[str | None] = mapped_column(String(10), nullable=True, index=True)
    languages_detected: Mapped[list] = mapped_column(JSONType, nullable=False, default=list)
    prompt_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    llm_model: Mapped[str | None] = mapped_column(String(160), nullable=True)
    stt_model: Mapped[str | None] = mapped_column(String(160), nullable=True)
    tts_model: Mapped[str | None] = mapped_column(String(160), nullable=True)
    voice_id: Mapped[str | None] = mapped_column(String(160), nullable=True)
    outcome: Mapped[CallOutcomeEnum | None] = mapped_column(
        StringEnum(CallOutcomeEnum), nullable=True, index=True
    )
    disposition: Mapped[str | None] = mapped_column(String(80), nullable=True, index=True)
    intent: Mapped[str | None] = mapped_column(String(120), nullable=True, index=True)
    failure_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    success: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    sentiment: Mapped[str | None] = mapped_column(String(24), nullable=True)
    sentiment_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    followup_required: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    followup_at: Mapped[datetime | None] = mapped_column(TimestampType, nullable=True)
    quality_score: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    quality_factors: Mapped[dict] = mapped_column(JSONType, nullable=False, default=dict)
    transfer_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    interruption_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    disclosure_played: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    recording_notice_played: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    consent_recorded: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    pii_redacted: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    compliance_flags: Mapped[list] = mapped_column(JSONType, nullable=False, default=list)
    llm_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    stt_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    tts_characters: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    external_cost_cents: Mapped[int] = mapped_column(MoneyCents, nullable=False, default=0)
    local_compute_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    metadata_json: Mapped[dict] = mapped_column("metadata", JSONType, nullable=False, default=dict)
    error_detail: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (
        Index("ix_call_tenant_agent_started", "tenant_id", "agent_id", "started_at"),
        Index("ix_call_tenant_campaign", "tenant_id", "campaign_id"),
        Index("ix_call_tenant_outcome", "tenant_id", "outcome"),
        Index("ix_call_tenant_started", "tenant_id", "started_at"),
    )

    transcript: Mapped[Transcript | None] = relationship(
        back_populates="call",
        uselist=False,
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    summary: Mapped[CallSummary | None] = relationship(
        back_populates="call",
        uselist=False,
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    metrics: Mapped[list[CallMetric]] = relationship(
        back_populates="call",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class CallAudio(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """One stored audio track for a call.

    ``deleted_at`` here is a manual column (not the shared mixin) because retention deletes the
    row *and* the stored bytes — the index set in the migration deliberately does not include it.
    """

    __tablename__ = "call_audio"

    call_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType,
        ForeignKey("calls.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType,
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    track: Mapped[str] = mapped_column(String(16), nullable=False, default="mixed")
    storage_key: Mapped[str] = mapped_column(String(600), nullable=False)
    content_type: Mapped[str] = mapped_column(String(64), nullable=False, default="audio/wav")
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    duration_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    checksum_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(TimestampType, nullable=True, index=True)
    deleted_at: Mapped[datetime | None] = mapped_column(TimestampType, nullable=True)

    __table_args__ = (
        UniqueConstraint("call_id", "track", name="uq_call_audio_track"),
    )


class CallEvent(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "call_events"

    call_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType,
        ForeignKey("calls.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType,
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    event_type: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    offset_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=0, index=True)
    payload: Mapped[dict] = mapped_column(JSONType, nullable=False, default=dict)
    turn_index: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)

    __table_args__ = (
        Index("ix_call_event_call_offset", "call_id", "offset_ms"),
    )


class CallMetric(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "call_metrics"

    call_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType,
        ForeignKey("calls.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType,
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    turn_index: Mapped[int] = mapped_column(Integer, nullable=False, default=0, index=True)
    stage: Mapped[str] = mapped_column(String(48), nullable=False, index=True)
    duration_ms: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    provider: Mapped[str | None] = mapped_column(String(120), nullable=True)
    model: Mapped[str | None] = mapped_column(String(160), nullable=True)
    extra: Mapped[dict] = mapped_column(JSONType, nullable=False, default=dict)

    __table_args__ = (
        Index("ix_metric_call_turn_stage", "call_id", "turn_index", "stage"),
    )

    call: Mapped[Call] = relationship(back_populates="metrics")


class CallParticipant(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "call_participants"

    call_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType,
        ForeignKey("calls.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType,
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    speaker: Mapped[Speaker] = mapped_column(StringEnum(Speaker), nullable=False)
    identity: Mapped[str | None] = mapped_column(String(200), nullable=True)
    display_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    joined_at: Mapped[datetime | None] = mapped_column(TimestampType, nullable=True)
    left_at: Mapped[datetime | None] = mapped_column(TimestampType, nullable=True)
    is_human: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)


class CallQualityScore(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "call_quality_scores"

    call_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType,
        ForeignKey("calls.id", ondelete="CASCADE"),
        nullable=False,
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType,
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    total: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    task_success: Mapped[float | None] = mapped_column(Float, nullable=True)
    latency: Mapped[float | None] = mapped_column(Float, nullable=True)
    interruptions: Mapped[float | None] = mapped_column(Float, nullable=True)
    dead_air: Mapped[float | None] = mapped_column(Float, nullable=True)
    tool_reliability: Mapped[float | None] = mapped_column(Float, nullable=True)
    stt_confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    compliance: Mapped[float | None] = mapped_column(Float, nullable=True)
    sentiment: Mapped[float | None] = mapped_column(Float, nullable=True)
    evaluator: Mapped[float | None] = mapped_column(Float, nullable=True)
    weights: Mapped[dict] = mapped_column(JSONType, nullable=False, default=dict)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (
        Index("ix_call_quality_scores_call_id", "call_id", unique=True),
    )


class CallSummary(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "call_summaries"

    call_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType,
        ForeignKey("calls.id", ondelete="CASCADE"),
        nullable=False,
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType,
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    template: Mapped[str] = mapped_column(String(32), nullable=False, default="generic")
    summary_text: Mapped[str] = mapped_column(Text, nullable=False, default="")
    extracted_fields: Mapped[dict] = mapped_column(JSONType, nullable=False, default=dict)
    next_action: Mapped[str | None] = mapped_column(Text, nullable=True)
    generated_by: Mapped[str | None] = mapped_column(String(160), nullable=True)
    generation_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    grounded: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    __table_args__ = (
        Index("ix_call_summaries_call_id", "call_id", unique=True),
    )

    call: Mapped[Call] = relationship(back_populates="summary")


class ToolInvocation(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "tool_invocations"

    call_id: Mapped[uuid.UUID | None] = mapped_column(
        UUIDType,
        ForeignKey("calls.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType,
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    agent_id: Mapped[uuid.UUID | None] = mapped_column(UUIDType, nullable=True, index=True)
    tool_name: Mapped[str] = mapped_column(String(120), nullable=False, index=True)
    arguments: Mapped[dict] = mapped_column(JSONType, nullable=False, default=dict)
    result: Mapped[dict | None] = mapped_column(JSONType, nullable=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending", index=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    duration_ms: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    attempt: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    side_effecting: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    confirmed_by_caller: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    turn_index: Mapped[int | None] = mapped_column(Integer, nullable=True)

    __table_args__ = (
        Index("ix_tool_invocation_call", "call_id", "created_at"),
        Index(
            "ix_tool_invocation_tenant_tool_created", "tenant_id", "tool_name", "created_at"
        ),
    )


class Transcript(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "transcripts"

    call_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType,
        ForeignKey("calls.id", ondelete="CASCADE"),
        nullable=False,
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType,
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    language: Mapped[str | None] = mapped_column(String(10), nullable=True)
    full_text: Mapped[str] = mapped_column(Text, nullable=False, default="")
    word_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    avg_confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    finalized_at: Mapped[datetime | None] = mapped_column(TimestampType, nullable=True)

    __table_args__ = (
        Index("ix_transcripts_call_id", "call_id", unique=True),
    )

    call: Mapped[Call] = relationship(back_populates="transcript")
    segments: Mapped[list[TranscriptSegment]] = relationship(
        back_populates="transcript",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="TranscriptSegment.start_ms",
    )


class TranscriptSegment(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "transcript_segments"

    transcript_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType,
        ForeignKey("transcripts.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType,
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    call_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType,
        ForeignKey("calls.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    speaker: Mapped[Speaker] = mapped_column(StringEnum(Speaker), nullable=False, index=True)
    text: Mapped[str] = mapped_column(Text, nullable=False, default="")
    text_raw: Mapped[str | None] = mapped_column(Text, nullable=True)
    start_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=0, index=True)
    end_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    language: Mapped[str | None] = mapped_column(String(10), nullable=True)
    is_partial: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    was_interrupted: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    turn_index: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    __table_args__ = (
        Index("ix_segment_call_start", "call_id", "start_ms"),
    )

    transcript: Mapped[Transcript] = relationship(back_populates="segments")


__all__ = [
    "Call",
    "CallAudio",
    "CallDirection",
    "CallEvent",
    "CallMetric",
    "CallOutcomeEnum",
    "CallParticipant",
    "CallQualityScore",
    "CallState",
    "CallSummary",
    "Speaker",
    "ToolInvocation",
    "Transcript",
    "TranscriptSegment",
]
