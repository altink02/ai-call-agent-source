"""Embedding + reranker contracts used by the RAG layer."""

from __future__ import annotations

import abc

from pydantic import BaseModel, Field

from .types import HealthReport, ProviderInfo


class EmbeddingResult(BaseModel):
    vectors: list[list[float]] = Field(default_factory=list)
    model: str | None = None
    dimensions: int = 0
    usage_tokens: int = 0
    latency_ms: float = 0.0


class EmbeddingProvider(abc.ABC):
    name: str = "unnamed-embedding"

    @abc.abstractmethod
    def info(self) -> ProviderInfo: ...

    @abc.abstractmethod
    async def embed(self, texts: list[str], *, kind: str = "document") -> EmbeddingResult:
        """Embed documents. ``kind`` is ``query`` or ``document`` for models that need prefixes."""

    @abc.abstractmethod
    async def health(self) -> HealthReport: ...

    async def embed_one(self, text: str, *, kind: str = "query") -> list[float]:
        result = await self.embed([text], kind=kind)
        return result.vectors[0] if result.vectors else []

    async def aclose(self) -> None:
        return None


class RerankHit(BaseModel):
    index: int
    score: float


class RerankerProvider(abc.ABC):
    name: str = "unnamed-reranker"

    @abc.abstractmethod
    def info(self) -> ProviderInfo: ...

    @abc.abstractmethod
    async def rerank(self, query: str, documents: list[str], *, top_k: int = 5) -> list[RerankHit]:
        """Return the ``top_k`` document indices ordered by relevance."""

    async def health(self) -> HealthReport:
        from .types import HealthState

        return HealthReport(state=HealthState.UNKNOWN, detail="no health probe implemented")

    async def aclose(self) -> None:
        return None
