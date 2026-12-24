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

import asyncio
import hashlib
import uuid
from collections.abc import Awaitable, Callable
from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.core.logging import get_logger
from app.db.types import utcnow
from app.models.call import CallEvent
from app.models.contact import (
    Callback,
    CallbackStatus,
    DncReason,
    DoNotCallEntry,
    SupportTicket,
    TicketStatus,
)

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
        timezone: str | None = None,
    ) -> None:
        self.db = db
        self.tenant_id = tenant_id
        self.call_id = call_id
        self.actor_user_id = actor_user_id
        self.turn_index = turn_index
        #: The tenant's configured timezone — date-dependent tool decisions use this,
        #: never a hard-coded city (Phase 3.1 correctness round, D10).
        self.timezone = (timezone or "").strip() or "UTC"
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

    # -- calendar (V2 §10: one implementation shared with the owner Calendar API) --------

    async def list_slots(
        self, *, days: int = 7, duration_minutes: int = 30, day_from: date | None = None
    ) -> list[datetime]:
        from app.services.appointments import list_slots as _list_slots

        return await _list_slots(
            self.db,
            self.tenant_id,
            day_from=day_from,
            days=days,
            duration_minutes=duration_minutes,
        )

    async def book_appointment(
        self,
        *,
        start_at: datetime,
        duration_minutes: int = 30,
        service: str | None = None,
        notes: str = "",
        contact_id: uuid.UUID | None = None,
        external_id: str | None = None,
    ) -> dict[str, Any]:
        from app.services.appointments import book as _book

        return await _book(
            self.db,
            self.tenant_id,
            start_at=start_at,
            duration_minutes=duration_minutes,
            service=service,
            notes=notes,
            contact_id=contact_id,
            call_id=self.call_id,
            external_id=external_id,
        )

    async def load_appointment(self, appointment_id: uuid.UUID) -> dict[str, Any] | None:
        """Public payload of ONE appointment (ownership checks happen in the tool)."""
        from app.models.contact import Appointment
        from app.services.appointments import _public

        row = (
            (
                await self.db.execute(
                    select(Appointment).where(
                        Appointment.tenant_id == self.tenant_id,
                        Appointment.id == appointment_id,
                        Appointment.deleted_at.is_(None),
                    )
                )
            )
            .scalars()
            .first()
        )
        if row is None:
            return None
        return _public(row, replayed=False)

    async def reschedule_appointment(
        self, appointment_id: uuid.UUID, *, start_at: datetime, duration_minutes: int | None = None
    ) -> dict[str, Any]:
        from app.services.appointments import reschedule as _reschedule

        return await _reschedule(
            self.db,
            self.tenant_id,
            appointment_id,
            start_at=start_at,
            duration_minutes=duration_minutes,
        )

    async def cancel_appointment(self, appointment_id: uuid.UUID) -> dict[str, Any]:
        from app.services.appointments import cancel as _cancel

        return await _cancel(self.db, self.tenant_id, appointment_id)

    async def list_customer_appointments(
        self, *, contact_id: uuid.UUID, days: int = 30
    ) -> list[dict[str, Any]]:
        """Upcoming appointments for ONE customer record (verification anchor)."""
        from datetime import timedelta as _timedelta

        from app.models.contact import Appointment
        from app.services.appointments import _public

        horizon_from = datetime.now(ZoneInfo(self.timezone or "UTC")) - _timedelta(days=1)
        horizon_to = horizon_from + _timedelta(days=max(days, 1))
        rows = (
            (
                await self.db.execute(
                    select(Appointment).where(
                        Appointment.tenant_id == self.tenant_id,
                        Appointment.contact_id == contact_id,
                        Appointment.deleted_at.is_(None),
                        Appointment.start_at >= horizon_from,
                        Appointment.start_at < horizon_to,
                    )
                )
            )
            .scalars()
            .all()
        )
        return [_public(row, replayed=False) for row in rows]

    # -- the dict the tools read ---------------------------------------------------------

    # -- business-action persistence (Phase 3.1 correctness round) -----------------------

    @staticmethod
    def _coerce_uuid(value: Any) -> uuid.UUID | None:
        if value is None or value == "":
            return None
        if isinstance(value, uuid.UUID):
            return value
        try:
            return uuid.UUID(str(value))
        except (ValueError, AttributeError, TypeError):
            return None

    @staticmethod
    def _deterministic_reference(prefix: str, *parts: Any) -> str:
        """A stable reference for one submitted action.

        The same call + same payload derives the same reference, so a retry after a
        timeout or reconnect finds the stored row instead of creating a duplicate.
        """
        key = "|".join("" if part is None else str(part) for part in parts)
        return f"{prefix}-{hashlib.sha256(key.encode('utf-8')).hexdigest()[:10].upper()}"

    @staticmethod
    def _ticket_payload(row: SupportTicket, *, duplicate: bool) -> dict[str, Any]:
        status = row.status.value if hasattr(row.status, "value") else str(row.status)
        return {
            "action": "support_ticket_created",
            "record_id": str(row.id),
            "reference": row.reference,
            "status": status,
            "duplicate": duplicate,
        }

    @staticmethod
    def _callback_payload(row: Callback, *, duplicate: bool) -> dict[str, Any]:
        status = row.status.value if hasattr(row.status, "value") else str(row.status)
        return {
            "action": "callback_requested",
            "record_id": str(row.id),
            "reference": row.reference,
            "status": status,
            "duplicate": duplicate,
        }

    async def _reread_after_conflict(self, lookup: Callable[[], Awaitable[Any]]) -> Any:
        """After a rollback, look the row up again — the competing writer may still be
        committing, so poll briefly before giving up (the row then really is uncertain)."""
        for attempt in range(12):
            existing = await lookup()
            if existing is not None:
                return existing
            await asyncio.sleep(0.05 * (attempt + 1) / 2)
        return None

    async def _insert_idempotent(
        self,
        row: Any,
        lookup: Callable[[], Awaitable[Any]],
    ) -> tuple[Any, bool]:
        """Insert ``row``; on a concurrent duplicate, roll back and return the stored row.

        The lookup before insertion is an optimisation, not the guarantee: two sessions
        can both miss it. The unique index on (tenant_id, reference) decides the winner;
        the loser rolls back and re-reads the committed row so both callers obtain the
        SAME stored reference/status instead of one being told the save failed.
        Returns (stored_row, duplicate).
        """
        self.db.add(row)
        try:
            await self.db.commit()
        except IntegrityError:
            await self.db.rollback()
            existing = await self._reread_after_conflict(lookup)
            if existing is None:
                raise
            return existing, True
        except OperationalError as exc:
            # SQLite busy/locked: the transaction did not commit. Roll back and see
            # whether the competing transaction actually stored the row.
            await self.db.rollback()
            if "locked" not in str(exc).lower() and "busy" not in str(exc).lower():
                raise
            existing = await self._reread_after_conflict(lookup)
            if existing is None:
                raise
            return existing, True
        await self.db.refresh(row)
        return row, False

    async def create_ticket(
        self,
        *,
        subject: str,
        description: str = "",
        priority: str = "normal",
        category: str | None = None,
        contact_id: uuid.UUID | str | None = None,
        call_id: uuid.UUID | str | None = None,
    ) -> dict[str, Any]:
        """Persist a support ticket. Returns the STORED record — never a placeholder.

        Idempotent: the same session/action/arguments derive the same reference, a
        retry (even a simultaneous one from another DB session) finds the stored row
        and both callers get the same reference and stored status. Raises only when
        the row neither exists nor can be written (uncertain outcome), so the caller
        reports a failure rather than inventing success.
        """
        contact = self._coerce_uuid(contact_id)
        call = self._coerce_uuid(call_id) or self.call_id
        reference = self._deterministic_reference(
            "T",
            self.tenant_id,
            call,
            contact,
            subject,
            description[:200],
            priority or "normal",
            category or "",
        )

        async def lookup() -> SupportTicket | None:
            return (
                await self.db.execute(
                    select(SupportTicket).where(
                        SupportTicket.tenant_id == self.tenant_id,
                        SupportTicket.reference == reference,
                    )
                )
            ).scalar_one_or_none()

        existing = await lookup()
        if existing is not None:
            return self._ticket_payload(existing, duplicate=True)
        row = SupportTicket(
            tenant_id=self.tenant_id,
            contact_id=contact,
            call_id=call,
            reference=reference,
            subject=subject[:300],
            description=description[:4000],
            priority=priority,
            category=category,
            status=TicketStatus.OPEN,
        )
        stored, duplicate = await self._insert_idempotent(row, lookup)
        return self._ticket_payload(stored, duplicate=duplicate)

    async def queue_callback(
        self,
        *,
        phone: str,
        reason: str = "",
        preferred_language: str | None = None,
        contact_id: uuid.UUID | str | None = None,
        call_id: uuid.UUID | str | None = None,
    ) -> dict[str, Any]:
        """Persist a callback REQUEST (status pending). No call is placed here.

        Same idempotency contract as :meth:`create_ticket` (including concurrent
        retries from separate sessions). The returned status is always the stored
        one — a request that is saved is *pending*, never *scheduled*, *completed*
        or guaranteed at any particular time.
        """
        contact = self._coerce_uuid(contact_id)
        call = self._coerce_uuid(call_id) or self.call_id
        reference = self._deterministic_reference(
            "R", self.tenant_id, call, phone, reason[:120], preferred_language or ""
        )

        async def lookup() -> Callback | None:
            return (
                await self.db.execute(
                    select(Callback).where(
                        Callback.tenant_id == self.tenant_id,
                        Callback.reference == reference,
                    )
                )
            ).scalar_one_or_none()

        existing = await lookup()
        if existing is not None:
            return self._callback_payload(existing, duplicate=True)
        row = Callback(
            tenant_id=self.tenant_id,
            contact_id=contact,
            call_id=call,
            reference=reference,
            phone=phone,
            status=CallbackStatus.PENDING,
            reason=reason or None,
            preferred_language=preferred_language,
        )
        stored, duplicate = await self._insert_idempotent(row, lookup)
        return self._callback_payload(stored, duplicate=duplicate)

    async def contact_phones(
        self, contact_id: uuid.UUID | str | None
    ) -> list[str]:
        """Stored phone numbers of the linked contact (V2.2 A1 provenance).

        An explicitly authorized customer record: the model may reference a
        number the caller did not dictate only when it is THIS session's
        linked contact's stored phone/phone_alt.
        """
        contact = self._coerce_uuid(contact_id)
        if not contact:
            return []
        from app.models.contact import Contact

        row = (
            await self.db.execute(
                select(Contact).where(
                    Contact.tenant_id == self.tenant_id,
                    Contact.id == contact,
                )
            )
        ).scalar_one_or_none()
        if row is None:
            return []
        return [p for p in (row.phone, row.phone_alt) if p]

    def as_dict(self) -> dict[str, Any]:
        """Keyed by the names the tools already use, so no tool body had to change to use them."""
        return {
            "dnc_checker": self.is_on_do_not_call,
            "opt_out_writer": self.record_opt_out,
            "event_recorder": self.record_event,
            "ticket_creator": self.create_ticket,
            "slot_lister": self.list_slots,
            "appointment_booker": self.book_appointment,
            "appointment_rescheduler": self.reschedule_appointment,
            "appointment_canceller": self.cancel_appointment,
            "appointment_finder": self.list_customer_appointments,
            "appointment_loader": self.load_appointment,
            "callback_scheduler": self.queue_callback,
            "timezone": self.timezone,
            # V2.2 A1: the linked contact's stored numbers — an explicitly
            # authorized source for a callback/SMS destination (V21-N1).
            "contact_phones": self.contact_phones,
            # For the V2 §5 tool-invocation recorder only; no tool reads it.
            "db_session": self.db,
        }


def build_tool_services(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    *,
    call_id: uuid.UUID | None = None,
    actor_user_id: uuid.UUID | None = None,
    turn_index: int | None = None,
    timezone: str | None = None,
) -> dict[str, Any]:
    """Convenience factory: the dict to pass as `ToolContext(services=...)`."""
    return ToolServices(
        db=db,
        tenant_id=tenant_id,
        call_id=call_id,
        actor_user_id=actor_user_id,
        turn_index=turn_index,
        timezone=timezone,
    ).as_dict()
