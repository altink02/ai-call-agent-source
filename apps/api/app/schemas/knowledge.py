"""Knowledge base, source, document, chunk and gap schemas (spec §31, §32, §63)."""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, Field

from app.models.knowledge import IngestionStatus, SourceType
from app.schemas.common import ORMModel


class KnowledgeBaseCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=2000)
    language: str = Field(default="de", max_length=8)
    embedding_model_key: str = Field(default="bge-m3", max_length=80)
    chunk_size: int = Field(default=800, ge=100, le=4000)
    chunk_overlap: int = Field(default=120, ge=0, le=1000)
    retrieval_mode: str = Field(default="hybrid", max_length=20)
    top_k: int = Field(default=5, ge=1, le=50)
    rerank_enabled: bool = False
    enabled: bool = True


class KnowledgeBaseUpdate(BaseModel):
    name: str | None = None
    description: str | None = None
    language: str | None = None
    embedding_model_key: str | None = None
    chunk_size: int | None = Field(default=None, ge=100, le=4000)
    chunk_overlap: int | None = Field(default=None, ge=0, le=1000)
    retrieval_mode: str | None = None
    top_k: int | None = Field(default=None, ge=1, le=50)
    rerank_enabled: bool | None = None
    enabled: bool | None = None


class KnowledgeBasePublic(ORMModel):
    id: uuid.UUID
    name: str
    description: str
    language: str
    embedding_model_key: str
    chunk_size: int
    chunk_overlap: int
    retrieval_mode: str
    top_k: int
    rerank_enabled: bool
    enabled: bool
    created_at: datetime


class KnowledgeSourceCreate(BaseModel):
    source_type: SourceType
    name: str = Field(min_length=1, max_length=200)
    uri: str | None = Field(default=None, max_length=2000)
    #: Inline text for a pasted FAQ or policy — the zero-infrastructure path.
    inline_text: str | None = Field(default=None, max_length=2_000_000)
    crawl_depth: int = Field(default=0, ge=0, le=5)
    max_pages: int = Field(default=50, ge=1, le=2000)
    respect_robots: bool = True
    include_patterns: list[str] = Field(default_factory=list)
    exclude_patterns: list[str] = Field(default_factory=list)
    refresh_interval_hours: int | None = Field(default=None, ge=1, le=8760)


class KnowledgeSourcePublic(ORMModel):
    id: uuid.UUID
    knowledge_base_id: uuid.UUID
    source_type: SourceType
    name: str
    uri: str | None = None
    status: IngestionStatus
    document_count: int
    chunk_count: int
    last_indexed_at: datetime | None = None
    next_refresh_at: datetime | None = None
    error: str | None = None
    created_at: datetime


class DocumentPublic(ORMModel):
    id: uuid.UUID
    source_id: uuid.UUID
    title: str
    uri: str | None = None
    section: str | None = None
    language: str | None = None
    content_hash: str
    token_count: int
    is_untrusted: bool
    created_at: datetime


class ChunkPublic(ORMModel):
    id: uuid.UUID
    document_id: uuid.UUID
    knowledge_base_id: uuid.UUID
    ordinal: int
    text: str
    token_count: int
    source_name: str | None = None
    source_uri: str | None = None


class RetrievalHit(BaseModel):
    chunk_id: uuid.UUID
    document_id: uuid.UUID
    text: str
    score: float
    source_name: str | None = None
    source_uri: str | None = None
    language: str | None = None
    retrieval_method: str = "vector"


class KnowledgeSearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=2000)
    knowledge_base_id: uuid.UUID | None = None
    top_k: int = Field(default=5, ge=1, le=50)
    language: str | None = None
    mode: str = Field(default="auto", max_length=20)


class KnowledgeSearchResponse(BaseModel):
    query: str
    hits: list[RetrievalHit] = Field(default_factory=list)
    #: Honest retrieval reporting: which backend actually served this query.
    backend: str = "unavailable"
    simulated: bool = False
    embedding_model: str | None = None
    took_ms: float = 0.0
    notes: list[str] = Field(default_factory=list)


class KnowledgeGapPublic(ORMModel):
    id: uuid.UUID
    knowledge_base_id: uuid.UUID | None = None
    call_id: uuid.UUID | None = None
    question: str
    language: str | None = None
    kind: str
    occurrences: int
    reviewed_at: datetime | None = None
    resolved_at: datetime | None = None
    created_at: datetime


class IngestResult(BaseModel):
    source_id: uuid.UUID
    status: str
    documents: int = 0
    chunks: int = 0
    embedded: int = 0
    skipped: int = 0
    error: str | None = None
    simulated: bool = False
    detail: str = ""
