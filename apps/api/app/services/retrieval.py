"""Database-backed knowledge retrieval for live conversations (Phase 3 §4).

Wires :func:`app.services.knowledge.search` — the same search the Knowledge
module uses — into the agent session's ``Retriever`` interface, so console and
voice turns retrieve *real* ingested knowledge instead of an empty in-memory
list. The backend honesty rules of ``knowledge.search`` apply verbatim:
lexical fallback on SQLite is labelled, never presented as semantic search.
"""

from __future__ import annotations

import uuid
from typing import Any

from app.agent.conversation import RetrievalHit, Retriever
from app.services import knowledge


class DbRetriever(Retriever):
    """Retrieves from one or more knowledge bases bound to the agent."""

    name = "knowledge-db"

    def __init__(self, db: Any, tenant_id: uuid.UUID | str, knowledge_base_ids: list[uuid.UUID]) -> None:
        self._db = db
        self._tenant_id = uuid.UUID(str(tenant_id))
        self._kb_ids = [uuid.UUID(str(k)) for k in knowledge_base_ids]

    async def retrieve(
        self, query: str, *, tenant_id: str, agent_id: str | None, top_k: int = 5
    ) -> list[RetrievalHit]:
        if not self._kb_ids or not query.strip():
            return []
        collected: list[RetrievalHit] = []
        seen: set[str] = set()
        for kb_id in self._kb_ids:
            try:
                outcome = await knowledge.search(
                    self._db,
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
