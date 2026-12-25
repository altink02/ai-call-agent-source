"""Single-use, short-lived tickets for the voice WebSocket.

The browser holds an httpOnly session cookie for the dashboard origin, not a Bearer
token. The dashboard route handler mints a ticket server-side (authenticated by that
cookie) and the browser opens the WebSocket with ``?ticket=...``. A ticket:

* is bound to one user, one tenant, one agent and the requested language/voice;
* is valid for :data:`TICKET_TTL_SECONDS` and can be consumed exactly once;
* is never logged (only a prefix is stored for diagnostics).

That keeps the WebSocket endpoint free of long-lived credentials and gives a clean
"session ownership" boundary: the ticket's tenant is the only tenant the session may
touch.
"""

from __future__ import annotations

import secrets
import threading
import time
import uuid
from dataclasses import dataclass, field

TICKET_TTL_SECONDS = 60.0
_MAX_OUTSTANDING = 200


@dataclass(slots=True)
class VoiceTicket:
    ticket: str
    user_id: uuid.UUID
    tenant_id: uuid.UUID
    permissions: frozenset[str]
    agent_id: uuid.UUID
    language: str | None = None
    voice_id: str | None = None
    use_published: bool = False
    model: str | None = None
    auto_language: bool = False
    #: Session-provided calling line (authenticated request metadata; see
    #: app/agent/provenance.py for the trusted-source rules).
    caller_number: str | None = None
    created_at: float = field(default_factory=time.monotonic)
    expires_at: float = 0.0
    used: bool = False

    def expired(self, now: float | None = None) -> bool:
        return (now if now is not None else time.monotonic()) >= self.expires_at


class TicketStore:
    def __init__(self, *, ttl_s: float = TICKET_TTL_SECONDS, max_outstanding: int = _MAX_OUTSTANDING) -> None:
        self.ttl_s = ttl_s
        self.max_outstanding = max_outstanding
        self._items: dict[str, VoiceTicket] = {}
        self._lock = threading.Lock()

    def issue(
        self,
        *,
        user_id: uuid.UUID,
        tenant_id: uuid.UUID,
        permissions: frozenset[str],
        agent_id: uuid.UUID,
        language: str | None = None,
        voice_id: str | None = None,
        use_published: bool = False,
        model: str | None = None,
        auto_language: bool = False,
        caller_number: str | None = None,
    ) -> VoiceTicket:
        now = time.monotonic()
        ticket = VoiceTicket(
            ticket=secrets.token_urlsafe(32),
            user_id=user_id,
            tenant_id=tenant_id,
            permissions=permissions,
            agent_id=agent_id,
            language=(language or "").strip().lower() or None,
            voice_id=(voice_id or "").strip() or None,
            use_published=use_published,
            model=(model or "").strip() or None,
            auto_language=auto_language,
            caller_number=(caller_number or "").strip() or None,
            created_at=now,
            expires_at=now + self.ttl_s,
        )
        with self._lock:
            self._purge_locked(now)
            # Never let an unbounded number of unused tickets pile up.
            while len(self._items) >= self.max_outstanding:
                oldest = min(self._items.values(), key=lambda t: t.created_at)
                self._items.pop(oldest.ticket, None)
            self._items[ticket.ticket] = ticket
        return ticket

    def consume(self, ticket: str) -> VoiceTicket | None:
        """Return the ticket once; a second use, an unknown id or an expired ticket is None."""
        if not ticket:
            return None
        now = time.monotonic()
        with self._lock:
            self._purge_locked(now)
            item = self._items.get(ticket)
            if item is None or item.used or item.expired(now):
                return None
            item.used = True
            return item

    def _purge_locked(self, now: float) -> None:
        for key in [k for k, v in self._items.items() if v.expired(now)]:
            self._items.pop(key, None)

    def clear(self) -> None:
        with self._lock:
            self._items.clear()


#: Process-wide store used by the API routes. Tests create their own instance.
tickets = TicketStore()
