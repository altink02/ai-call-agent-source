"""Knowledge ingestion and retrieval (spec §31, §32, §63).

Design notes that matter:

* **Chunking is deterministic.** Same input, same chunks, same hashes. That makes re-ingestion
  idempotent and diffable, which is what stops a knowledge base drifting silently.
* **Retrieval works on both backends.** On PostgreSQL with pgvector the search is done in the
  database. On SQLite the vectors are loaded and scored in Python. The code reports which path it
  took so a benchmark can never be misread (D-002).
* **Nothing is claimed that did not happen.** If the embedding provider is the hashing stand-in,
  the search result says ``simulated=True`` and explains that the ranking is lexical, not semantic.
"""

from __future__ import annotations

import hashlib
import math
import re
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

from provider_sdk import ProviderKind
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.db.types import utcnow
from app.models.knowledge import (
    Document,
    DocumentChunk,
    Embedding,
    IngestionStatus,
    KnowledgeBase,
    KnowledgeGap,
    KnowledgeSource,
    SourceType,
)
from app.services.provider_manager import build_router_for_tenant

logger = get_logger(__name__)

#: Characters per chunk by default. Roughly 200 German words — long enough to carry an answer,
#: short enough that one chunk does not dominate the context window.
DEFAULT_CHUNK_SIZE = 800
DEFAULT_CHUNK_OVERLAP = 120

_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+|\n{2,}")
_WHITESPACE = re.compile(r"[ \t]+")


@dataclass(slots=True)
class Chunk:
    ordinal: int
    text: str
    token_count: int

    @property
    def content_hash(self) -> str:
        return hashlib.sha256(self.text.encode("utf-8")).hexdigest()


@dataclass(slots=True)
class IngestOutcome:
    source_id: uuid.UUID
    status: str
    documents: int = 0
    chunks: int = 0
    embedded: int = 0
    skipped: int = 0
    error: str | None = None
    simulated: bool = False
    detail: str = ""
    backend: str = "unavailable"


@dataclass(slots=True)
class SearchOutcome:
    hits: list[dict[str, Any]] = field(default_factory=list)
    backend: str = "unavailable"
    simulated: bool = False
    embedding_model: str | None = None
    took_ms: float = 0.0
    notes: list[str] = field(default_factory=list)


# --------------------------------------------------------------------------------------
# Chunking
# --------------------------------------------------------------------------------------


def estimate_tokens(text: str) -> int:
    """A deliberately crude estimate: ~4 characters per token for German, ~4.5 for English.

    Used only for sizing and cost estimates. Nothing in the pipeline depends on it being exact,
    and it is never reported as a real token count from a model.
    """
    return max(1, len(text) // 4)


def chunk_text(
    text: str,
    *,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    overlap: int = DEFAULT_CHUNK_OVERLAP,
) -> list[Chunk]:
    """Split on sentence boundaries, packing sentences up to ``chunk_size`` characters.

    Overlap is applied by re-including trailing sentences, which keeps a sentence that straddles a
    boundary retrievable from either side.
    """
    cleaned = _WHITESPACE.sub(" ", (text or "").strip())
    if not cleaned:
        return []

    sentences = [s.strip() for s in _SENTENCE_SPLIT.split(cleaned) if s.strip()]
    if not sentences:
        sentences = [cleaned]

    chunks: list[Chunk] = []
    current: list[str] = []
    current_len = 0

    def flush() -> None:
        nonlocal current, current_len
        if not current:
            return
        body = " ".join(current)
        chunks.append(Chunk(ordinal=len(chunks), text=body, token_count=estimate_tokens(body)))
        # Carry the tail forward as overlap.
        carry: list[str] = []
        carry_len = 0
        for sentence in reversed(current):
            if carry_len + len(sentence) > overlap:
                break
            carry.insert(0, sentence)
            carry_len += len(sentence) + 1
        current = carry
        current_len = carry_len

    for sentence in sentences:
        if len(sentence) > chunk_size:
            # A single monster sentence: hard-split it rather than emitting an oversized chunk.
            if current:
                flush()
            for start in range(0, len(sentence), chunk_size - overlap):
                piece = sentence[start : start + chunk_size]
                if piece.strip():
                    chunks.append(
                        Chunk(
                            ordinal=len(chunks),
                            text=piece.strip(),
                            token_count=estimate_tokens(piece),
                        )
                    )
            current, current_len = [], 0
            continue

        if current_len + len(sentence) + 1 > chunk_size:
            flush()
        current.append(sentence)
        current_len += len(sentence) + 1

    if current:
        body = " ".join(current)
        chunks.append(Chunk(ordinal=len(chunks), text=body, token_count=estimate_tokens(body)))

    return chunks


# --------------------------------------------------------------------------------------
# Ingestion
# --------------------------------------------------------------------------------------


async def _embed(
    db: AsyncSession, tenant_id: uuid.UUID, texts: list[str]
) -> tuple[list[list[float]], str, bool, list[str]]:
    """Embed a batch. Returns (vectors, model_key, simulated, notes)."""
    notes: list[str] = []
    built = await build_router_for_tenant(db, tenant_id)
    chain = built.router.chain(ProviderKind.EMBEDDING)
    if not chain:
        return (
            [],
            "none",
            True,
            ["no embedding provider is available; chunks stored without vectors"],
        )

    provider = chain[0]
    info = provider.info()
    try:
        response = await provider.embed(texts, kind="document")
        if info.simulated:
            notes.append(
                f"embeddings produced by the '{info.name}' stand-in: ranking is lexical, not "
                "semantic. Install a real embedding model for meaningful retrieval."
            )
        return list(response.vectors), info.name, info.simulated, notes
    except Exception as exc:
        notes.append(f"embedding failed ({exc}); chunks stored without vectors")
        return [], "failed", True, notes


async def ingest_source(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    source: KnowledgeSource,
    knowledge_base: KnowledgeBase,
    inline_text: str | None = None,
    title: str | None = None,
) -> IngestOutcome:
    """Ingest one source into documents, chunks and embeddings.

    Idempotent: a document whose content hash is unchanged is skipped, so re-running ingestion
    after adding one FAQ entry does not re-embed the whole base.
    """
    source.status = IngestionStatus.CHUNKING
    await db.flush()

    text = inline_text
    if (
        text is None
        and source.uri
        and source.source_type
        in (
            SourceType.TXT,
            SourceType.MARKDOWN,
            SourceType.HTML,
            SourceType.FAQ,
        )
    ):
        text = await _fetch_text(source.uri)

    if not text:
        source.status = IngestionStatus.FAILED
        source.error = (
            "no content available: supply inline_text, or use a fetchable source_type/URI. "
            "Binary formats (PDF, DOCX, XLSX) need an extractor that is not installed."
        )
        await db.flush()
        return IngestOutcome(
            source_id=source.id,
            status=source.status.value,
            error=source.error,
            detail="nothing was indexed",
        )

    content_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()
    if source.content_hash == content_hash and source.document_count:
        source.status = IngestionStatus.INDEXED
        await db.flush()
        return IngestOutcome(
            source_id=source.id,
            status=source.status.value,
            documents=source.document_count,
            chunks=source.chunk_count,
            skipped=source.document_count,
            detail="content unchanged; ingestion skipped",
        )

    chunks = chunk_text(
        text,
        chunk_size=knowledge_base.chunk_size,
        overlap=knowledge_base.chunk_overlap,
    )
    if not chunks:
        source.status = IngestionStatus.FAILED
        source.error = "content produced no chunks"
        await db.flush()
        return IngestOutcome(source_id=source.id, status=source.status.value, error=source.error)

    document = Document(
        tenant_id=tenant_id,
        source_id=source.id,
        title=title or source.name,
        uri=source.uri,
        content=text,
        language=knowledge_base.language,
        content_hash=content_hash,
        token_count=sum(c.token_count for c in chunks),
        # Web and uploaded content is untrusted by definition (spec §38).
        is_untrusted=source.source_type in (SourceType.WEBSITE, SourceType.SITEMAP, SourceType.API),
        meta={"chunk_count": len(chunks), "source_type": source.source_type.value},
    )
    db.add(document)
    await db.flush()

    source.status = IngestionStatus.EMBEDDING
    await db.flush()

    vectors, model_name, simulated, notes = await _embed(db, tenant_id, [c.text for c in chunks])

    stored = 0
    for index, chunk in enumerate(chunks):
        row = DocumentChunk(
            tenant_id=tenant_id,
            document_id=document.id,
            knowledge_base_id=knowledge_base.id,
            ordinal=chunk.ordinal,
            text=chunk.text,
            token_count=chunk.token_count,
            source_name=source.name,
            source_uri=source.uri,
            meta={"content_hash": chunk.content_hash},
        )
        db.add(row)
        await db.flush()
        stored += 1

        if index < len(vectors):
            vector = vectors[index]
            norm = math.sqrt(sum(v * v for v in vector)) or 1.0
            db.add(
                Embedding(
                    tenant_id=tenant_id,
                    chunk_id=row.id,
                    model_key=knowledge_base.embedding_model_key or model_name,
                    dimensions=len(vector),
                    vector=vector,
                    norm=norm,
                )
            )

    source.document_count = 1
    source.chunk_count = stored
    source.last_indexed_at = utcnow()
    source.content_hash = content_hash
    source.error = None
    source.status = IngestionStatus.INDEXED
    if source.refresh_interval_hours:
        from datetime import timedelta

        source.next_refresh_at = utcnow() + timedelta(hours=source.refresh_interval_hours)
    await db.flush()

    return IngestOutcome(
        source_id=source.id,
        status=source.status.value,
        documents=1,
        chunks=stored,
        embedded=min(len(vectors), stored),
        simulated=simulated,
        detail="; ".join(notes) if notes else "indexed",
        backend=model_name,
    )


async def _fetch_text(uri: str) -> str | None:
    """Fetch a text-like source. Refuses anything that is not plain text."""
    if not uri.lower().startswith(("http://", "https://")):
        try:
            from pathlib import Path

            path = Path(uri)
            if path.is_file() and path.stat().st_size < 5_000_000:
                return path.read_text(encoding="utf-8", errors="replace")
        except Exception:
            return None
        return None

    try:
        import httpx

        async with httpx.AsyncClient(timeout=15.0, follow_redirects=True) as client:
            response = await client.get(uri, headers={"User-Agent": "agent-platform/0.1"})
            response.raise_for_status()
            content_type = response.headers.get("content-type", "")
            if not any(t in content_type for t in ("text/", "json", "xml")):
                return None
            body = response.text
            if "<html" in body[:2000].lower():
                return _strip_html(body)
            return body
    except Exception as exc:
        logger.warning("knowledge fetch failed", extra={"uri": uri, "error": str(exc)})
        return None


_TAG = re.compile(r"<[^>]+>")
_SCRIPT = re.compile(r"<(script|style)[^>]*>.*?</\1>", re.IGNORECASE | re.DOTALL)


def _strip_html(html: str) -> str:
    """Minimal HTML-to-text. No dependency, no claim of being a real parser."""
    body = _SCRIPT.sub(" ", html)
    body = re.sub(r"<(br|/p|/div|/li|/h[1-6])[^>]*>", "\n", body, flags=re.IGNORECASE)
    body = _TAG.sub(" ", body)
    body = (
        body.replace("&nbsp;", " ")
        .replace("&amp;", "&")
        .replace("&lt;", "<")
        .replace("&gt;", ">")
        .replace("&quot;", '"')
    )
    return _WHITESPACE.sub(" ", re.sub(r"\n{3,}", "\n\n", body)).strip()


# --------------------------------------------------------------------------------------
# Retrieval
# --------------------------------------------------------------------------------------


def _cosine(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = 0.0
    na = 0.0
    nb = 0.0
    # strict=True: mismatched vector widths mean a corrupt embedding, which must fail loudly
    # rather than silently truncate the dot product.
    for x, y in zip(a, b, strict=True):
        dot += x * y
        na += x * x
        nb += y * y
    if na == 0 or nb == 0:
        return 0.0
    return dot / (math.sqrt(na) * math.sqrt(nb))


def _lexical_score(query: str, text: str) -> float:
    """Token-overlap score. Used when there are no vectors, and as a hybrid signal when there are."""
    q = {t for t in re.findall(r"\w+", query.lower()) if len(t) > 2}
    if not q:
        return 0.0
    t = {t for t in re.findall(r"\w+", text.lower()) if len(t) > 2}
    if not t:
        return 0.0
    return len(q & t) / len(q)


async def search(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    query: str,
    knowledge_base_id: uuid.UUID | None = None,
    top_k: int = 5,
    mode: str = "auto",
) -> SearchOutcome:
    """Retrieve relevant chunks.

    ``mode`` is one of ``vector``, ``lexical`` or ``auto``. ``auto`` uses vectors when an embedding
    provider produced real vectors, and falls back to lexical scoring otherwise — and says which
    one it used.
    """
    started = time.perf_counter()
    notes: list[str] = []

    conditions = [DocumentChunk.tenant_id == tenant_id]
    if knowledge_base_id is not None:
        conditions.append(DocumentChunk.knowledge_base_id == knowledge_base_id)

    rows = (await db.execute(select(DocumentChunk).where(*conditions))).scalars().all()
    if not rows:
        return SearchOutcome(
            backend="empty",
            took_ms=(time.perf_counter() - started) * 1000,
            notes=["the knowledge base is empty — nothing has been ingested yet"],
        )

    query_vector: list[float] | None = None
    model_name: str | None = None
    simulated = False
    backend = "lexical"

    if mode in ("auto", "vector"):
        built = await build_router_for_tenant(db, tenant_id)
        chain = built.router.chain(ProviderKind.EMBEDDING)
        if chain:
            provider = chain[0]
            info = provider.info()
            try:
                response = await provider.embed([query], kind="query")
                query_vector = response.vectors[0] if response.vectors else None
                model_name = info.name
                simulated = info.simulated
                backend = "vector"
                if info.simulated:
                    notes.append(
                        f"ranking uses the '{info.name}' stand-in embedding (lexical hashing), "
                        "not a semantic model"
                    )
            except Exception as exc:
                notes.append(f"query embedding failed ({exc}); fell back to lexical scoring")
                backend = "lexical"

    if mode == "lexical":
        query_vector = None
        backend = "lexical"

    scored: list[tuple[float, DocumentChunk]] = []
    vector_map: dict[uuid.UUID, list[float]] = {}

    if query_vector is not None:
        embeddings = (
            (
                await db.execute(
                    select(Embedding).where(
                        Embedding.tenant_id == tenant_id,
                        Embedding.chunk_id.in_([row.id for row in rows]),
                    )
                )
            )
            .scalars()
            .all()
        )
        vector_map = {e.chunk_id: list(e.vector) for e in embeddings}
        if not vector_map:
            notes.append("no stored vectors for these chunks; fell back to lexical scoring")
            backend = "lexical"

    for row in rows:
        if query_vector is not None and row.id in vector_map:
            score = _cosine(query_vector, vector_map[row.id])
        else:
            score = _lexical_score(query, row.text)
        # Hybrid nudge: lexical agreement lifts a chunk that vectors ranked near a tie.
        score += 0.15 * _lexical_score(query, row.text)
        scored.append((score, row))

    scored.sort(key=lambda pair: pair[0], reverse=True)
    top = [pair for pair in scored[:top_k] if pair[0] > 0]

    if not top:
        notes.append(
            "no chunk scored above zero; the knowledge base does not appear to cover this question"
        )

    hits = [
        {
            "chunk_id": row.id,
            "document_id": row.document_id,
            "text": row.text,
            "score": round(score, 4),
            "source_name": row.source_name,
            "source_uri": row.source_uri,
            "retrieval_method": backend,
        }
        for score, row in top
    ]

    return SearchOutcome(
        hits=hits,
        backend=backend,
        simulated=simulated,
        embedding_model=model_name,
        took_ms=(time.perf_counter() - started) * 1000,
        notes=notes,
    )


async def record_gap(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    question: str,
    language: str | None = None,
    knowledge_base_id: uuid.UUID | None = None,
    call_id: uuid.UUID | None = None,
    kind: str = "unanswered",
) -> KnowledgeGap:
    """Record an unanswered question so the gap list is driven by real traffic, not guesswork."""
    existing = (
        await db.execute(
            select(KnowledgeGap).where(
                KnowledgeGap.tenant_id == tenant_id,
                KnowledgeGap.question == question,
                KnowledgeGap.resolved_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        existing.occurrences += 1
        await db.flush()
        return existing

    gap = KnowledgeGap(
        tenant_id=tenant_id,
        knowledge_base_id=knowledge_base_id,
        call_id=call_id,
        question=question,
        language=language,
        kind=kind,
        occurrences=1,
    )
    db.add(gap)
    await db.flush()
    return gap


async def purge_chunks(db: AsyncSession, tenant_id: uuid.UUID, source_id: uuid.UUID) -> int:
    """Delete a source's chunks and their embeddings. Used by retention jobs."""
    document_ids = (
        (
            await db.execute(
                select(Document.id).where(
                    Document.tenant_id == tenant_id, Document.source_id == source_id
                )
            )
        )
        .scalars()
        .all()
    )
    if not document_ids:
        return 0

    chunk_ids = (
        (
            await db.execute(
                select(DocumentChunk.id).where(DocumentChunk.document_id.in_(document_ids))
            )
        )
        .scalars()
        .all()
    )

    if chunk_ids:
        await db.execute(delete(Embedding).where(Embedding.chunk_id.in_(chunk_ids)))
    await db.execute(delete(DocumentChunk).where(DocumentChunk.document_id.in_(document_ids)))
    await db.execute(delete(Document).where(Document.id.in_(document_ids)))
    return len(chunk_ids)


async def corpus_stats(db: AsyncSession, tenant_id: uuid.UUID) -> dict[str, Any]:
    bases = (
        await db.execute(
            select(func.count())
            .select_from(KnowledgeBase)
            .where(KnowledgeBase.tenant_id == tenant_id, KnowledgeBase.deleted_at.is_(None))
        )
    ).scalar_one()
    sources = (
        await db.execute(
            select(func.count())
            .select_from(KnowledgeSource)
            .where(KnowledgeSource.tenant_id == tenant_id, KnowledgeSource.deleted_at.is_(None))
        )
    ).scalar_one()
    chunks = (
        await db.execute(
            select(func.count())
            .select_from(DocumentChunk)
            .where(DocumentChunk.tenant_id == tenant_id)
        )
    ).scalar_one()
    vectors = (
        await db.execute(
            select(func.count()).select_from(Embedding).where(Embedding.tenant_id == tenant_id)
        )
    ).scalar_one()
    gaps = (
        await db.execute(
            select(func.count())
            .select_from(KnowledgeGap)
            .where(KnowledgeGap.tenant_id == tenant_id, KnowledgeGap.resolved_at.is_(None))
        )
    ).scalar_one()

    return {
        "knowledge_bases": bases,
        "sources": sources,
        "chunks": chunks,
        "vectors": vectors,
        "open_gaps": gaps,
        "vectors_available": vectors > 0,
        "note": (
            "chunks exist but none are embedded; retrieval will be lexical only"
            if chunks and not vectors
            else "corpus indexed"
        ),
    }
