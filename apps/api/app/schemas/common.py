"""Shared schema helpers."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class ORMModel(BaseModel):
    """Base for response models read directly from SQLAlchemy rows."""

    model_config = ConfigDict(from_attributes=True)


class Page[T](BaseModel):
    """Standard list envelope so the UI's pagination is uniform everywhere.

    Uses PEP 695 type parameters rather than ``Generic[T]``; the runtime behaviour is identical and
    it removes the module-level ``TypeVar`` that existed only to be passed to ``Generic``.
    """

    items: list[T]
    total: int
    limit: int
    offset: int

    @property
    def has_more(self) -> bool:
        return self.offset + len(self.items) < self.total


class Message(BaseModel):
    message: str
    code: str = "ok"


class HealthComponent(BaseModel):
    name: str
    ok: bool
    detail: str = ""
    latency_ms: float | None = None


class HealthResponse(BaseModel):
    status: str  # ok | degraded | down
    version: str
    environment: str
    profile: str
    components: list[HealthComponent] = Field(default_factory=list)
    degraded_reasons: list[str] = Field(default_factory=list)
