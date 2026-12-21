"""Feature-flag reads.

Flags are seeded as global rows (``tenant_id IS NULL``); a tenant row overrides the global
one for that tenant only. The reader resolves tenant → global → caller-supplied default, so
a flag that was never seeded still has a defined answer instead of raising.
"""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.tenant import FeatureFlag


async def is_enabled(
    db: AsyncSession,
    key: str,
    *,
    tenant_id: uuid.UUID | None = None,
    default: bool = False,
) -> bool:
    """Resolve ``key`` for a tenant: tenant row → global row → ``default``.

    ``rollout_percentage`` is deliberately not applied here. This reader exists for gates
    that control spending and data residency — a spend gate that is 30% open is not a
    rollout, it is an incident. Percentage-based delivery belongs with the feature that
    consumes it, not with the gate.
    """
    if tenant_id is not None:
        tenant_row = (
            (
                await db.execute(
                    select(FeatureFlag).where(
                        FeatureFlag.key == key, FeatureFlag.tenant_id == tenant_id
                    )
                )
            )
            .scalars()
            .one_or_none()
        )
        if tenant_row is not None:
            return bool(tenant_row.enabled)

    global_row = (
        (
            await db.execute(
                select(FeatureFlag).where(
                    FeatureFlag.key == key, FeatureFlag.tenant_id.is_(None)
                )
            )
        )
        .scalars()
        .one_or_none()
    )
    if global_row is not None:
        return bool(global_row.enabled)
    return default
