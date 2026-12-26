"""Ephemeral record of a live voice test session.

Phase 4 owns the searchable Conversations module. Phase 3 only has to *prepare* the
shared structures: every real session records structured events — transcript turns,
model/voice identifiers, configuration source and version, timestamps, latency
waterfalls and errors — so the future module can persist the same shape without
re-instrumenting the pipeline.

Privacy defaults: no audio is stored, recording is off, and the registry is bounded
and in-memory (lost on restart). Only the owner's own test session transcript is
readable, through an authenticated endpoint.
"""

from __future__ import annotations

import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

_MAX_SESSIONS = 40


@dataclass(slots=True)
class VoiceSessionRecorder:
    session_id: str
    agent_id: str
    tenant_id: str
    language: str = ""
    voice_id: str = ""
    provider: str | None = None
    model: str | None = None
    config_source: str = "draft"
    config_version: int | None = None
    started_at: float = field(default_factory=time.time)
    events: list[dict[str, Any]] = field(default_factory=list)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def add(self, kind: str, **data: Any) -> dict[str, Any]:
        event: dict[str, Any] = {
            "kind": kind,
            "at": time.time(),
            "elapsed_ms": round((time.time() - self.started_at) * 1000, 1),
            **data,
        }
        with self._lock:
            self.events.append(event)
        return event

    def to_dict(self) -> dict[str, Any]:
        with self._lock:
            events = list(self.events)
        return {
            "session_id": self.session_id,
            "agent_id": self.agent_id,
            "language": self.language,
            "voice_id": self.voice_id,
            "provider": self.provider,
            "model": self.model,
            "config_source": self.config_source,
            "config_version": self.config_version,
            "started_at": self.started_at,
            "recording": False,
            "audio_stored": False,
            "events": events,
        }


class SessionRegistry:
    def __init__(self, max_sessions: int = _MAX_SESSIONS) -> None:
        self.max_sessions = max_sessions
        self._items: dict[str, VoiceSessionRecorder] = {}
        self._lock = threading.Lock()

    def create(
        self,
        *,
        agent_id: str,
        tenant_id: str,
        language: str,
        voice_id: str,
        config_source: str,
        config_version: int | None,
        session_id: str | None = None,
    ) -> VoiceSessionRecorder:
        recorder = VoiceSessionRecorder(
            session_id=session_id or str(uuid.uuid4()),
            agent_id=agent_id,
            tenant_id=tenant_id,
            language=language,
            voice_id=voice_id,
            config_source=config_source,
            config_version=config_version,
        )
        with self._lock:
            while len(self._items) >= self.max_sessions:
                oldest = min(self._items.values(), key=lambda r: r.started_at)
                self._items.pop(oldest.session_id, None)
            self._items[recorder.session_id] = recorder
        return recorder

    def get(self, session_id: str, *, tenant_id: str) -> VoiceSessionRecorder | None:
        with self._lock:
            rec = self._items.get(session_id)
        if rec is None or rec.tenant_id != tenant_id:
            return None
        return rec

    def remove(self, session_id: str) -> None:
        with self._lock:
            self._items.pop(session_id, None)

    def clear(self) -> None:
        with self._lock:
            self._items.clear()


sessions = SessionRegistry()
