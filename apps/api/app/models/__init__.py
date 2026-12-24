"""ORM models.

Importing this package registers every table on ``Base.metadata`` — that is what makes
``alembic revision --autogenerate`` and ``alembic check`` see the full schema, and it is why
``app.models`` must import the submodules below rather than being a bare namespace.

The 65 tables live in thirteen modules, grouped by the bounded context they belong to.
"""

from __future__ import annotations

from app.db.base import (
    AuditFieldsMixin,
    Base,
    SoftDeleteMixin,
    TenantScopedMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    VersionMixin,
    tenant_index,
)
from app.models import (  # noqa: F401  (side effect: register tables)
    agent,
    audit,
    call,
    campaign,
    contact,
    eval,
    integration,
    knowledge,
    provider,
    telephony,
    tenant,
    training,
    user,
)

__all__ = [
    "AuditFieldsMixin",
    "Base",
    "SoftDeleteMixin",
    "TenantScopedMixin",
    "TimestampMixin",
    "UUIDPrimaryKeyMixin",
    "VersionMixin",
    "tenant_index",
]
