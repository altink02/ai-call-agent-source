"""Evaluation suites, cases, runs and per-case results."""

from __future__ import annotations

import enum
import uuid
from datetime import datetime

from sqlalchemy import Boolean, Float, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, SoftDeleteMixin, TimestampMixin, UUIDPrimaryKeyMixin
from app.db.types import JSONType, StringEnum, TimestampType, UUIDType


class RunStatus(str, enum.Enum):
    RUNNING = "running"
    PASSED = "passed"
    FAILED = "failed"
    SKIPPED = "skipped"
    ERROR = "error"


class ScenarioLanguage(str, enum.Enum):
    DE = "de"
    SQ = "sq"
    EN = "en"
    MIXED = "mixed"


class EvaluationSuite(UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin, Base):
    __tablename__ = "evaluation_suites"

    tenant_id: Mapped[uuid.UUID | None] = mapped_column(
        UUIDType,
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    agent_id: Mapped[uuid.UUID | None] = mapped_column(UUIDType, nullable=True, index=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    mode: Mapped[str] = mapped_column(String(16), nullable=False, default="text")
    tags: Mapped[list] = mapped_column(JSONType, nullable=False, default=list)
    thresholds: Mapped[dict] = mapped_column(JSONType, nullable=False, default=dict)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    __table_args__ = (
        UniqueConstraint("tenant_id", "name", name="uq_eval_suite_tenant_name"),
    )


class EvaluationCase(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "evaluation_cases"

    tenant_id: Mapped[uuid.UUID | None] = mapped_column(UUIDType, nullable=True, index=True)
    suite_id: Mapped[uuid.UUID | None] = mapped_column(
        UUIDType,
        ForeignKey("evaluation_suites.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    key: Mapped[str] = mapped_column(String(160), nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    language: Mapped[ScenarioLanguage] = mapped_column(
        StringEnum(ScenarioLanguage), nullable=False, default=ScenarioLanguage.DE, index=True
    )
    tags: Mapped[list] = mapped_column(JSONType, nullable=False, default=list)
    script: Mapped[list] = mapped_column(JSONType, nullable=False, default=list)
    expectations: Mapped[dict] = mapped_column(JSONType, nullable=False, default=dict)
    audio_fixture: Mapped[str | None] = mapped_column(String(400), nullable=True)
    requires_hardware: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    __table_args__ = (
        UniqueConstraint("key", name="uq_eval_case_key"),
    )


class EvaluationRun(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "evaluation_runs"

    tenant_id: Mapped[uuid.UUID | None] = mapped_column(UUIDType, nullable=True, index=True)
    suite_id: Mapped[uuid.UUID | None] = mapped_column(UUIDType, nullable=True, index=True)
    agent_id: Mapped[uuid.UUID | None] = mapped_column(UUIDType, nullable=True, index=True)
    agent_version_id: Mapped[uuid.UUID | None] = mapped_column(UUIDType, nullable=True)
    status: Mapped[RunStatus] = mapped_column(
        StringEnum(RunStatus), nullable=False, default=RunStatus.RUNNING, index=True
    )
    simulated: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    total_cases: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    passed: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    failed: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    skipped: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    score: Mapped[float | None] = mapped_column(Float, nullable=True)
    report_path: Mapped[str | None] = mapped_column(String(600), nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(TimestampType, nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(TimestampType, nullable=True)
    environment: Mapped[dict] = mapped_column(JSONType, nullable=False, default=dict)

    __table_args__ = (
        Index("ix_eval_run_tenant_created", "tenant_id", "created_at"),
    )

    results: Mapped[list[EvaluationResult]] = relationship(
        back_populates="run",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class AdaptivePreset(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Owner-saved customer scenario for the adaptive roleplay runner (V2 §7).

    Built-in presets live in code and are merged at read time; only
    owner-created presets are persisted here, scoped to the tenant.
    """

    __tablename__ = "adaptive_presets"

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType,
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    #: One of the known personas (friendly, impatient, …) or "custom".
    persona: Mapped[str] = mapped_column(String(40), nullable=False, default="custom")
    scenario: Mapped[str] = mapped_column(Text, nullable=False)
    goal: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    language: Mapped[str] = mapped_column(String(8), nullable=False, default="de")

    __table_args__ = (
        UniqueConstraint("tenant_id", "name", name="uq_adaptive_preset_name"),
    )


class EvaluationResult(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "evaluation_results"

    run_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType,
        ForeignKey("evaluation_runs.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    case_key: Mapped[str] = mapped_column(String(160), nullable=False, index=True)
    status: Mapped[RunStatus] = mapped_column(
        StringEnum(RunStatus), nullable=False, default=RunStatus.RUNNING, index=True
    )
    score: Mapped[float | None] = mapped_column(Float, nullable=True)
    criteria: Mapped[dict] = mapped_column(JSONType, nullable=False, default=dict)
    transcript: Mapped[list] = mapped_column(JSONType, nullable=False, default=list)
    tool_calls: Mapped[list] = mapped_column(JSONType, nullable=False, default=list)
    latency: Mapped[dict] = mapped_column(JSONType, nullable=False, default=dict)
    failure_layer: Mapped[str | None] = mapped_column(String(40), nullable=True, index=True)
    failure_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    skip_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    duration_ms: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)

    __table_args__ = (
        Index("ix_eval_result_run_status", "run_id", "status"),
    )

    run: Mapped[EvaluationRun] = relationship(back_populates="results")


__all__ = [
    "EvaluationCase",
    "EvaluationResult",
    "EvaluationRun",
    "EvaluationSuite",
    "RunStatus",
    "ScenarioLanguage",
]
