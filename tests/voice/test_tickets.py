"""Single-use WebSocket tickets: ownership, expiry, replay protection."""

from __future__ import annotations

import time
import uuid

from app.voice.tickets import TicketStore

UID = uuid.uuid4()
TID = uuid.uuid4()
AID = uuid.uuid4()


def issue(store: TicketStore, **overrides):
    kwargs = {
        "user_id": UID,
        "tenant_id": TID,
        "permissions": frozenset({"agent:read"}),
        "agent_id": AID,
        "language": "DE",
        "voice_id": "de_DE-thorsten-medium",
    }
    kwargs.update(overrides)
    return store.issue(**kwargs)


def test_ticket_is_single_use_and_carries_ownership() -> None:
    store = TicketStore()
    ticket = issue(store)
    assert ticket.ticket not in ("", None)
    assert ticket.tenant_id == TID and ticket.agent_id == AID
    assert ticket.language == "de"
    consumed = store.consume(ticket.ticket)
    assert consumed is not None and consumed.agent_id == AID
    # replay fails
    assert store.consume(ticket.ticket) is None


def test_unknown_and_empty_tickets_are_rejected() -> None:
    store = TicketStore()
    assert store.consume("not-a-ticket") is None
    assert store.consume("") is None


def test_expired_ticket_is_rejected_and_purged() -> None:
    store = TicketStore(ttl_s=0.01)
    ticket = issue(store)
    time.sleep(0.03)
    assert ticket.expired()
    assert store.consume(ticket.ticket) is None
    assert store._items == {}


def test_store_is_bounded() -> None:
    store = TicketStore(max_outstanding=3)
    tickets = [issue(store) for _ in range(5)]
    assert len(store._items) == 3
    assert store.consume(tickets[0].ticket) is None  # oldest evicted
    assert store.consume(tickets[-1].ticket) is not None
