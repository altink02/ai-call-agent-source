"""WebRTC media for WhatsApp Graph calling: SDP offers, answers, session registry.

Meta's calling API is plain WebRTC: we POST an SDP **offer** (OPUS audio) with
the call, receive the **answer** on the Call Connect webhook, and media flows
between our peer connection and WhatsApp's infrastructure. This module owns that
exchange:

* ``AiortcSession`` — one peer connection per call (aiortc, BSD-3-Clause),
  with a silence audio track so the offer carries a real ``m=audio`` line.
* A process-local registry keyed by call id — the webhook (same process in dev)
  applies answers to the right peer connection; ``wait_for_answer`` also polls
  the durable ``CallEvent`` inbox so a webhook handled by another process still
  completes the handshake.
* ``register_conversation`` — the voice worker attaches the agent loop here.
  Placement refuses to run without it: a call that rings into silence is never
  placed (see ``wa_calling.transport_readiness``).

Process topology note (Phase C hosting): media sessions are in-memory. Offer
creation and answer application must happen in the process that owns the peer
connection; the DB inbox covers the cross-process answer hop, but a restart
mid-call still fails the call honestly ("media session lost") rather than
pretending audio flowed.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable, Callable

from app.core.logging import get_logger

logger = get_logger(__name__)

try:  # optional until installed — readiness reports honestly when absent
    from aiortc import RTCPeerConnection, RTCSessionDescription

    _AIORTC = True
except ImportError:  # pragma: no cover - exercised on machines without aiortc
    _AIORTC = False
    RTCPeerConnection = None  # type: ignore[assignment,misc]
    RTCSessionDescription = None  # type: ignore[assignment,misc]


def sdp_provider_available() -> bool:
    """True when aiortc (the SDP offer/answer stack) is importable."""
    return _AIORTC


# --------------------------------------------------------------------------------------
# Conversation hook — registered by the voice worker
# --------------------------------------------------------------------------------------

ConversationHandler = Callable[[uuid.UUID, "AiortcSession"], Awaitable[None]]
_conversation: ConversationHandler | None = None


def register_conversation(handler: ConversationHandler | None) -> None:
    """Attach (or detach, with None) the agent conversation loop."""
    global _conversation
    _conversation = handler


def conversation_handler() -> ConversationHandler | None:
    return _conversation


# --------------------------------------------------------------------------------------
# Silence track + session
# --------------------------------------------------------------------------------------

if _AIORTC:
    pass  # aiortc's AudioStreamTrack already reads silence (see recv)


else:  # pragma: no cover
    class _SilenceAudioTrack:  # type: ignore[no-redef]
        def __init__(self) -> None:
            raise RuntimeError("aiortc is not installed")


class MediaSessionLost(Exception):
    """The peer connection for a call is gone (restart, unknown call id)."""


class AiortcSession:
    """One WebRTC peer connection for one outbound WhatsApp call."""

    def __init__(self, call_id: uuid.UUID) -> None:
        if not _AIORTC:
            raise RuntimeError("aiortc is not installed")
        self.call_id = call_id
        self._pc = RTCPeerConnection()
        self._answer_event = asyncio.Event()
        self._answer_sdp: str | None = None
        self._closed = False
        # aiortc's AudioStreamTrack base class emits timed silence frames —
        # the voice worker swaps in TTS audio once the call is ACTIVE.
        from aiortc.mediastreams import AudioStreamTrack

        self._pc.addTrack(AudioStreamTrack())

    async def create_offer(self) -> str:
        offer = await self._pc.createOffer()
        await self._pc.setLocalDescription(offer)
        # localDescription is set once ICE gathering settles; return its SDP.
        assert self._pc.localDescription is not None
        return self._pc.localDescription.sdp

    def apply_answer(self, sdp: str) -> None:
        """Apply the SDP answer from the Call Connect webhook (idempotent)."""
        if self._closed:
            raise MediaSessionLost(f"session for call {self.call_id} is closed")
        if self._answer_event.is_set():
            return
        self._answer_sdp = sdp

        async def _apply() -> None:
            assert RTCSessionDescription is not None
            await self._pc.setRemoteDescription(
                RTCSessionDescription(sdp=sdp, type="answer")
            )
            self._answer_event.set()

        # setRemoteDescription must run on the event loop; schedule it and let
        # wait_for_answer surface any failure.
        self._apply_task = asyncio.get_running_loop().create_task(_apply())

    async def wait_for_answer(self, timeout: float) -> str:
        try:
            await asyncio.wait_for(self._answer_event.wait(), timeout=timeout)
        except TimeoutError as exc:
            raise TimeoutError(
                f"no SDP answer within {timeout:.0f}s for call {self.call_id}"
            ) from exc
        if hasattr(self, "_apply_task"):
            await self._apply_task  # surfaces setRemoteDescription errors
        assert self._answer_sdp is not None
        return self._answer_sdp

    @property
    def connection_state(self) -> str:
        return self._pc.connectionState or "new"

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            await self._pc.close()
        except Exception:
            logger.warning("peer connection close failed", extra={"call": str(self.call_id)})


# --------------------------------------------------------------------------------------
# Registry + durable answer inbox
# --------------------------------------------------------------------------------------

_sessions: dict[uuid.UUID, AiortcSession] = {}


def register_session(session: AiortcSession) -> None:
    _sessions[session.call_id] = session


def pop_session(call_id: uuid.UUID) -> AiortcSession | None:
    return _sessions.pop(call_id, None)


def get_session(call_id: uuid.UUID) -> AiortcSession | None:
    return _sessions.get(call_id)


async def deliver_answer(call_id: uuid.UUID, sdp: str) -> bool:
    """Webhook entry point: apply the answer locally if we own the session.

    Returns True when a local session consumed it; False means the session lives
    in another process (or none exists) — the caller then relies on the durable
    inbox path (``wait_for_answer`` polls ``CallEvent`` rows).
    """
    session = _sessions.get(call_id)
    if session is None:
        return False
    try:
        session.apply_answer(sdp)
        return True
    except MediaSessionLost:
        return False


async def wait_for_answer_from_db(
    call_id: uuid.UUID, *, timeout: float, poll: float = 0.5
) -> str:
    """Poll the durable inbox for the SDP answer (cross-process handshake).

    The webhook handler persists every connect event as a ``CallEvent`` with
    ``event_type='wa.sdp.answer'`` *before* trying the local registry, so a call
    placed by the worker can still be completed when the webhook lands in the
    API process — and vice versa.

    Each poll opens a **fresh session**: the placing transaction must not hold a
    SQLite read snapshot that predates the webhook's commit.
    """
    from sqlalchemy import select

    from app.db.session import session_scope
    from app.models.call import CallEvent

    deadline = asyncio.get_running_loop().time() + timeout
    while True:
        async with session_scope() as db:
            row = (
                (
                    await db.execute(
                        select(CallEvent)
                        .where(
                            CallEvent.call_id == call_id,
                            CallEvent.event_type == "wa.sdp.answer",
                        )
                        .order_by(CallEvent.created_at.desc())
                        .limit(1)
                    )
                )
                .scalars()
                .first()
            )
        if row is not None:
            sdp = str((row.payload or {}).get("sdp") or "")
            if sdp:
                return sdp
        if asyncio.get_running_loop().time() >= deadline:
            raise TimeoutError(f"no SDP answer recorded within {timeout:.0f}s")
        await asyncio.sleep(poll)


async def shutdown() -> None:
    """Close every local session (process shutdown)."""
    for call_id, session in list(_sessions.items()):
        await session.close()
        _sessions.pop(call_id, None)
