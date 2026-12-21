"""Atomic capacity reservations.

The property under test: two placements racing for the last free slot must not both succeed.
The previous shape — count, then insert — passes the check twice under concurrency and
overshoots the tenant's ceiling. The reservation now runs count+insert inside one
``BEGIN IMMEDIATE`` transaction, and this test drives six genuinely concurrent reservations
(one per session, interleaved on separate aiosqlite connections) against a ceiling that has
exactly one free slot.
"""

from __future__ import annotations

import asyncio
import uuid

import pytest
from app.compliance.engine import BlockReason, ComplianceDecision, CompliancePolicy
from app.db.session import session_scope
from app.db.types import utcnow
from app.models.agent import Agent
from app.models.call import Call, CallDirection, CallState
from app.models.tenant import Tenant
from app.services.call_service import OutboundEvaluation, reserve_outbound_call
from sqlalchemy import delete, func, select

pytestmark = pytest.mark.integration

ACTIVE_STATES = [CallState.INITIALIZING, CallState.RINGING, CallState.ACTIVE]


def _evaluation(number: str) -> OutboundEvaluation:
    return OutboundEvaluation(
        decision=ComplianceDecision(True, BlockReason.NONE, "test placement"),
        e164=number,
        policy=CompliancePolicy(),
        context={"test": True},
    )


async def test_concurrent_reservations_take_exactly_one_free_slot(
    db_session, tenant_id, agent_id
) -> None:
    tenant = (
        (await db_session.execute(select(Tenant).where(Tenant.id == uuid.UUID(tenant_id))))
        .scalars()
        .one()
    )
    agent = (
        (await db_session.execute(select(Agent).where(Agent.id == uuid.UUID(agent_id))))
        .scalars()
        .one()
    )

    # Leave exactly one free slot above whatever earlier tests left behind, so the test is
    # order-independent: a stray ACTIVE call must not turn this into "zero placements".
    active_before = (
        await db_session.execute(
            select(func.count())
            .select_from(Call)
            .where(Call.tenant_id == tenant.id, Call.state.in_(ACTIVE_STATES))
        )
    ).scalar_one()
    original_limit = tenant.max_concurrent_calls
    tenant.max_concurrent_calls = active_before + 1
    await db_session.commit()

    reserved_numbers = [f"+4930999888{i:02d}" for i in range(6)]

    async def attempt(number: str):
        async with session_scope() as session:
            tenant_row = (
                (await session.execute(select(Tenant).where(Tenant.id == tenant.id)))
                .scalars()
                .one()
            )
            agent_row = (
                (await session.execute(select(Agent).where(Agent.id == agent.id))).scalars().one()
            )
            return await reserve_outbound_call(
                session,
                tenant=tenant_row,
                agent=agent_row,
                to_number=number,
                evaluation=_evaluation(number),
            )

    results = await asyncio.gather(*(attempt(number) for number in reserved_numbers))
    placed = [call for call in results if call is not None]

    assert len(placed) == 1, (
        f"exactly one reservation may win the single free slot; "
        f"{len(placed)} of {len(results)} succeeded"
    )

    # The database agrees with the return values: one row, not six.
    rows = (
        (
            await db_session.execute(
                select(Call).where(
                    Call.tenant_id == tenant.id,
                    Call.to_number.in_(reserved_numbers),
                )
            )
        )
        .scalars()
        .all()
    )
    assert len(rows) == 1, f"expected one call row, found {len(rows)}"
    assert str(rows[0].id) == str(placed[0].id)

    # Restore the tenant's ceiling and remove the test row (call events cascade with it).
    await db_session.execute(delete(Call).where(Call.id == rows[0].id))
    tenant.max_concurrent_calls = original_limit
    await db_session.commit()


async def test_reservation_refuses_cleanly_when_the_ceiling_is_full(
    db_session, tenant_id, agent_id
) -> None:
    """At capacity the reservation returns None — no exception, no row, no silent overshoot."""
    tenant = (
        (await db_session.execute(select(Tenant).where(Tenant.id == uuid.UUID(tenant_id))))
        .scalars()
        .one()
    )
    agent = (
        (await db_session.execute(select(Agent).where(Agent.id == uuid.UUID(agent_id))))
        .scalars()
        .one()
    )

    # Seed one live call so "full" is deterministic regardless of what earlier tests left
    # behind. The ceiling is set to 1 — the same ``or 1`` convention build_policy applies
    # to a zero/absent value — so seeded-active (1) >= limit (1) must refuse.
    seeded = Call(
        tenant_id=tenant.id,
        agent_id=agent.id,
        direction=CallDirection.OUTBOUND,
        state=CallState.ACTIVE,
        to_number="+493011122233",
        started_at=utcnow(),
    )
    db_session.add(seeded)
    original_limit = tenant.max_concurrent_calls
    tenant.max_concurrent_calls = 1
    await db_session.commit()

    try:
        async with session_scope() as session:
            tenant_row = (
                (await session.execute(select(Tenant).where(Tenant.id == tenant.id)))
                .scalars()
                .one()
            )
            agent_row = (
                (await session.execute(select(Agent).where(Agent.id == agent.id))).scalars().one()
            )
            result = await reserve_outbound_call(
                session,
                tenant=tenant_row,
                agent=agent_row,
                to_number="+493099977766",
                evaluation=_evaluation("+493099977766"),
            )
        assert result is None, "a full ceiling must refuse the reservation"

        # No row was written for the refused number.
        stray = (
            await db_session.execute(
                select(func.count())
                .select_from(Call)
                .where(Call.tenant_id == tenant.id, Call.to_number == "+493099977766")
            )
        ).scalar_one()
        assert stray == 0, "a refused reservation must not leave a call row behind"
    finally:
        await db_session.execute(delete(Call).where(Call.id == seeded.id))
        tenant.max_concurrent_calls = original_limit
        await db_session.commit()
