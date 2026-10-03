"""Real service implementations injected into `ToolContext.services`.

**Why this module exists.** Tools receive a `ToolContext` whose `services` dict is how they reach
anything outside themselves. Both construction sites passed `services={}` — and one passed nothing at
all — so every tool that read a service got `None` and took its fallback path.

That was not a neutral absence. `save_opt_out` returned `{"opt_out_recorded": True}` and told the
caller *"Ich habe vermerkt, dass Sie nicht mehr kontaktiert werden möchten"* while writing nothing:
a false statement to a consumer about a legal right. `check_do_not_call` returned
`on_do_not_call: False` whenever its checker was missing, which is a fail-open compliance guard.

The lesson generalises: **an injection point that is never populated turns every guard behind it
into decoration.** The guards were written correctly and were unreachable.

This module is the missing half. `build_tool_services` returns a dict keyed by the names the tools
already read, backed by the tenant's own database, so the tools work as written rather than as
degraded.

Transaction note: compliance writes (a do-not-call entry, a disclosure log) are committed
immediately rather than joined to the caller's transaction. A caller who states they do not want to
be contacted again must have that recorded even if the surrounding request later fails — the
record of the request outliving the request is the point.
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.core.logging import get_logger
from app.db.types import utcnow
from app.models.call import CallEvent
from app.models.contact import DncReason, DoNotCallEntry

logger = get_logger(__name__)

#: A checker returns True when the number must not be dialled.
DncChecker = Callable[[str], Awaitable[bool]]
#: Writes a suppression entry. Returns the phone it recorded.
OptOutWriter = Callable[..., Awaitable[str]]
#: Appends an event to the call timeline.
EventRecorder = Callable[..., Awaitable[None]]


class ToolServices:
    """The services a tool may use, scoped to one tenant and (usually) one call.

    Built once per session and handed to `ToolContext.services` as a plain dict, because that is
    what the tool SDK expects and what the existing tools already read.
    """

    def __init__(
        self,
        *,
        db: AsyncSession,
        tenant_id: uuid.UUID,
        call_id: uuid.UUID | None = None,
        actor_user_id: uuid.UUID | None = None,
        turn_index: int | None = None,
    ) -> None:
        self.db = db
        self.tenant_id = tenant_id
        self.call_id = call_id
        self.actor_user_id = actor_user_id
        self.turn_index = turn_index
        self._started = utcnow()

    # -- do-not-call ---------------------------------------------------------------------

    async def is_on_do_not_call(self, phone: str) -> bool:
        """Whether `phone` is suppressed, matched on the last nine digits.

        Delegates to `call_service.check_dnc` so the tool and the outbound dialler cannot disagree
        about what "on the list" means. They previously did: the dialler queried properly while the
        tool answered `False` unconditionally.
        """
        from app.services.call_service import check_dnc

        return await check_dnc(self.db, self.tenant_id, phone) is not None

    async def record_opt_out(
        self, phone: str, *, scope: str = "all", note: str | None = None
    ) -> str:
        """Add `phone` to the suppression list. Idempotent.

        A repeat request is not an error — a caller who asks twice must not see a failure, and the
        second request must not create a duplicate row (the table has a unique constraint on
        `(tenant_id, phone)`).
        """
        from app.services import phone as phone_utils

        normalized = phone_utils.to_e164(phone) or phone.strip()
        existing = (
            await self.db.execute(
                select(DoNotCallEntry).where(
                    DoNotCallEntry.tenant_id == self.tenant_id,
                    DoNotCallEntry.phone == normalized,
                )
            )
        ).scalar_one_or_none()

        if existing is None:
            self.db.add(
                DoNotCallEntry(
                    tenant_id=self.tenant_id,
                    phone=normalized,
                    reason=DncReason.CALLER_REQUEST,
                    scope=scope,
                    note=note or "requested during a call",
                    added_by_id=self.actor_user_id,
                )
            )
            await self.db.commit()
            logger.info(
                "caller opted out during a call",
                extra={"tenant_id": str(self.tenant_id), "scope": scope},
            )
        else:
            # Keep the widest scope: "all" must not be narrowed by a later "marketing" request.
            if scope == "all" and existing.scope != "all":
                existing.scope = "all"
                await self.db.commit()

        return normalized

    # -- call timeline -------------------------------------------------------------------

    async def record_event(self, event_type: str, payload: dict[str, Any] | None = None) -> None:
        """Append an event to the call timeline.

        `call_events` is the table the UI timeline and analytics read, and nothing but the call
        lifecycle ever wrote to it — so a complaint, an objection or a recorded disclosure had
        nowhere to go and the tools that claimed to record them returned success without a write.
        """
        if self.call_id is None:
            raise AppError("no call in context — this event cannot be recorded")

        offset_ms = int((utcnow() - self._started).total_seconds() * 1000)
        self.db.add(
            CallEvent(
                call_id=self.call_id,
                tenant_id=self.tenant_id,
                event_type=event_type,
                offset_ms=max(offset_ms, 0),
                payload=payload or {},
                turn_index=self.turn_index,
            )
        )
        await self.db.commit()

    # -- the dict the tools read ---------------------------------------------------------

    def as_dict(self) -> dict[str, Any]:
        """Keyed by the names the tools already use, so no tool body had to change to use them."""
        return {
            "dnc_checker": self.is_on_do_not_call,
            "opt_out_writer": self.record_opt_out,
            "event_recorder": self.record_event,
            "timezone": "Europe/Berlin",
        }


def build_tool_services(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    *,
    call_id: uuid.UUID | None = None,
    actor_user_id: uuid.UUID | None = None,
    turn_index: int | None = None,
) -> dict[str, Any]:
    """Convenience factory: the dict to pass as `ToolContext(services=...)`."""
    return ToolServices(
        db=db,
        tenant_id=tenant_id,
        call_id=call_id,
        actor_user_id=actor_user_id,
        turn_index=turn_index,
    ).as_dict()
