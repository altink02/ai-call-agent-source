"""Database-backed knowledge retrieval for live conversations (Phase 3 §4, refined 3.1).

Wires :func:`app.services.knowledge.search` — the same search the Knowledge module
uses — into the agent session's ``Retriever`` interface, so console **and voice** turns
retrieve *real* ingested knowledge instead of an empty in-memory list. One shared
implementation for both transports (Phase 3.1, merge fix #1).

Session lifetime (Phase 3.1): a voice conversation holds its setup session for the
whole WebSocket, and a console session outlives the HTTP request that created it —
neither is a safe home for per-turn queries. When constructed with a **session
factory** (the app's ``get_sessionmaker``), the retriever opens a short-lived session
per ``retrieve()`` call, reads only committed state (deleted or re-ingested documents
are reflected immediately), and closes it. A directly-passed ``AsyncSession`` is still
accepted for request-scoped callers and tests, and is never closed by the retriever.

Bindings are re-resolved from ``agent_knowledge_bindings`` on every call when
``agent_id`` is set: the correct collection for this agent, tenant-scoped, enabled
only — unbinding a knowledge base or deleting a document takes effect on the next
turn. The backend honesty rules of ``knowledge.search`` apply verbatim: lexical
fallback on SQLite is labelled, never presented as semantic search.
"""

from __future__ import annotations

import contextlib
import uuid
from typing import Any

from app.agent.conversation import RetrievalHit, Retriever
from app.services import knowledge


class DbRetriever(Retriever):
    """Retrieves from the knowledge bases bound to one agent, scoped to one tenant."""

    name = "knowledge-db"

    def __init__(
        self,
        db: Any,
        tenant_id: uuid.UUID | str,
        knowledge_base_ids: list[uuid.UUID] | None = None,
        *,
        agent_id: uuid.UUID | str | None = None,
    ) -> None:
        """
        ``db`` is either an ``AsyncSession`` (request-scoped; used as-is, never closed)
        or a zero-argument callable returning an async context manager that yields a
        fresh ``AsyncSession`` (``get_sessionmaker()``) — the safe mode for long-running
        voice and console sessions.
        """
        self._factory = db if callable(db) else None
        self._db = None if callable(db) else db
        self._tenant_id = uuid.UUID(str(tenant_id))
        self._kb_ids = [uuid.UUID(str(k)) for k in (knowledge_base_ids or [])]
        self._agent_id = uuid.UUID(str(agent_id)) if agent_id is not None else None

    @contextlib.asynccontextmanager
    async def _session(self):
        if self._factory is not None:
            async with self._factory() as session:
                yield session
        else:
            yield self._db

    async def _bound_kb_ids(self, session: Any) -> list[uuid.UUID]:
        """Live, tenant-scoped, enabled-only binding lookup for this agent."""
        if session is None:
            return list(self._kb_ids)
        if self._agent_id is None:
            return list(self._kb_ids)
        from sqlalchemy import select

        from app.models.agent import AgentKnowledgeBinding

        rows = (
            (
                await session.execute(
                    select(AgentKnowledgeBinding.knowledge_base_id).where(
                        AgentKnowledgeBinding.agent_id == self._agent_id,
                        AgentKnowledgeBinding.tenant_id == self._tenant_id,
                        AgentKnowledgeBinding.enabled.is_(True),
                    )
                )
            )
            .scalars()
            .all()
        )
        return [uuid.UUID(str(k)) for k in rows]

    async def retrieve(
        self, query: str, *, tenant_id: str, agent_id: str | None, top_k: int = 5
    ) -> list[RetrievalHit]:
        if not query.strip():
            return []
        try:
            async with self._session() as session:
                if session is None:
                    return []
                kb_ids = await self._bound_kb_ids(session)
                if not kb_ids:
                    return []
                collected: list[RetrievalHit] = []
                seen: set[str] = set()
                for kb_id in kb_ids:
                    try:
                        outcome = await knowledge.search(
                            session,
                            tenant_id=self._tenant_id,
                            query=query,
                            knowledge_base_id=kb_id,
                            top_k=top_k,
                        )
                    except Exception:
                        # Retrieval must never break the turn; the model answers from
                        # company facts and says so when it does not know.
                        continue
                    for hit in outcome.hits:
                        text = str(hit.get("text") or "")
                        if not text or text in seen:
                            continue
                        seen.add(text)
                        collected.append(
                            RetrievalHit(
                                text=text,
                                source_name=hit.get("source_name"),
                                source_uri=hit.get("source_uri"),
                                score=float(hit.get("score") or 0.0),
                            )
                        )
                collected.sort(key=lambda h: h.score, reverse=True)
                return collected[:top_k]
        except Exception:
            # A broken session must degrade to "no knowledge", never to a failed turn.
            return []
