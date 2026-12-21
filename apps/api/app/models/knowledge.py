"""Knowledge bases, sources, documents, chunks, embeddings and gaps."""

from __future__ import annotations

import enum
import uuid
from datetime import datetime

from sqlalchemy import Boolean, Float, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, SoftDeleteMixin, TimestampMixin, UUIDPrimaryKeyMixin
from app.db.types import JSONType, StringEnum, TimestampType, UUIDType, Vector


class SourceType(str, enum.Enum):
    TXT = "txt"
    PASTED_TEXT = "pasted_text"
    MARKDOWN = "markdown"
    PDF = "pdf"
    DOCX = "docx"
    XLSX = "xlsx"
    HTML = "html"
    WEBSITE = "website"
    SITEMAP = "sitemap"
    FAQ = "faq"
    API = "api"


class IngestionStatus(str, enum.Enum):
    PENDING = "pending"
    FETCHING = "fetching"
    CHUNKING = "chunking"
    EMBEDDING = "embedding"
    INDEXED = "indexed"
    FAILED = "failed"


class KnowledgeBase(UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin, Base):
    __tablename__ = "knowledge_bases"

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType,
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    language: Mapped[str] = mapped_column(String(10), nullable=False, default="de")
    embedding_model_key: Mapped[str] = mapped_column(
        String(120), nullable=False, default="bge-small-en-v1.5"
    )
    chunk_size: Mapped[int] = mapped_column(Integer, nullable=False, default=800)
    chunk_overlap: Mapped[int] = mapped_column(Integer, nullable=False, default=120)
    retrieval_mode: Mapped[str] = mapped_column(String(16), nullable=False, default="hybrid")
    top_k: Mapped[int] = mapped_column(Integer, nullable=False, default=6)
    rerank_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    __table_args__ = (
        UniqueConstraint("tenant_id", "name", name="uq_kb_tenant_name"),
    )


class KnowledgeSource(UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin, Base):
    __tablename__ = "knowledge_sources"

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
    source_type: Mapped[SourceType] = mapped_column(
        StringEnum(SourceType), nullable=False, default=SourceType.TXT
    )
    name: Mapped[str] = mapped_column(String(300), nullable=False)
    uri: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    status: Mapped[IngestionStatus] = mapped_column(
        StringEnum(IngestionStatus),
        nullable=False,
        default=IngestionStatus.PENDING,
        index=True,
    )
    crawl_depth: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    max_pages: Mapped[int] = mapped_column(Integer, nullable=False, default=20)
    respect_robots: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    include_patterns: Mapped[list] = mapped_column(JSONType, nullable=False, default=list)
    exclude_patterns: Mapped[list] = mapped_column(JSONType, nullable=False, default=list)
    refresh_interval_hours: Mapped[int | None] = mapped_column(Integer, nullable=True)
    document_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    chunk_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_indexed_at: Mapped[datetime | None] = mapped_column(TimestampType, nullable=True)
    last_checked_at: Mapped[datetime | None] = mapped_column(TimestampType, nullable=True)
    next_refresh_at: Mapped[datetime | None] = mapped_column(
        TimestampType, nullable=True, index=True
    )
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    content_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)


class Document(UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin, Base):
    __tablename__ = "documents"

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType,
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    source_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType,
        ForeignKey("knowledge_sources.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    uri: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    section: Mapped[str | None] = mapped_column(String(300), nullable=True)
    content: Mapped[str] = mapped_column(Text, nullable=False, default="")
    language: Mapped[str | None] = mapped_column(String(10), nullable=True)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    token_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    is_untrusted: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    meta: Mapped[dict] = mapped_column(JSONType, nullable=False, default=dict)


class DocumentChunk(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "document_chunks"

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType,
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    document_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType,
        ForeignKey("documents.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    knowledge_base_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType,
        ForeignKey("knowledge_bases.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    text: Mapped[str] = mapped_column(Text, nullable=False, default="")
    token_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    source_name: Mapped[str | None] = mapped_column(String(300), nullable=True)
    source_uri: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    meta: Mapped[dict] = mapped_column(JSONType, nullable=False, default=dict)

    __table_args__ = (
        Index("ix_chunk_kb_document", "knowledge_base_id", "document_id"),
    )


class Embedding(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "embeddings"

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType,
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    chunk_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType,
        ForeignKey("document_chunks.id", ondelete="CASCADE"),
        nullable=False,
    )
    model_key: Mapped[str] = mapped_column(String(120), nullable=False, index=True)
    dimensions: Mapped[int] = mapped_column(Integer, nullable=False, default=1024)
    vector: Mapped[list[float]] = mapped_column(Vector(1024), nullable=False)
    norm: Mapped[float | None] = mapped_column(Float, nullable=True)

    __table_args__ = (
        Index("ix_embeddings_chunk_id", "chunk_id", unique=True),
    )


class KnowledgeGap(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """A question the knowledge base could not answer, seen during a real conversation."""

    __tablename__ = "knowledge_gaps"

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType,
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    knowledge_base_id: Mapped[uuid.UUID | None] = mapped_column(
        UUIDType, nullable=True, index=True
    )
    call_id: Mapped[uuid.UUID | None] = mapped_column(UUIDType, nullable=True)
    question: Mapped[str] = mapped_column(Text, nullable=False)
    language: Mapped[str | None] = mapped_column(String(10), nullable=True)
    kind: Mapped[str] = mapped_column(String(16), nullable=False, default="missing", index=True)
    occurrences: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    reviewed_at: Mapped[datetime | None] = mapped_column(TimestampType, nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(TimestampType, nullable=True)

    __table_args__ = (
        Index("ix_gap_tenant_kind", "tenant_id", "kind", "resolved_at"),
    )


__all__ = [
    "Document",
    "DocumentChunk",
    "Embedding",
    "IngestionStatus",
    "KnowledgeBase",
    "KnowledgeGap",
    "KnowledgeSource",
    "SourceType",
]
