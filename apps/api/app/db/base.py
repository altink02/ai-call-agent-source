"""Declarative base and shared mixins."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import ForeignKey, Index, String, func
from sqlalchemy.orm import DeclarativeBase, Mapped, declared_attr, mapped_column

from app.db.types import TimestampType, UUIDType, utcnow


class Base(DeclarativeBase):
    """Declarative base with a predictable table-naming convention."""

    @declared_attr.directive
    def __tablename__(cls) -> str:
        name = cls.__name__
        out: list[str] = []
        for i, ch in enumerate(name):
            if ch.isupper() and i > 0:
                out.append("_")
            out.append(ch.lower())
        table = "".join(out)
        # Naive pluralisation is enough here and keeps the schema readable.
        if table.endswith("y") and not table.endswith(("ay", "ey", "oy", "uy")):
            return table[:-1] + "ies"
        if table.endswith(("s", "x", "z", "ch", "sh")):
            return table + "es"
        return table + "s"

    def to_dict(self) -> dict[str, Any]:
        return {c.name: getattr(self, c.name) for c in self.__table__.columns}

    def __repr__(self) -> str:  # pragma: no cover - debug aid
        pk = getattr(self, "id", None)
        return f"<{type(self).__name__} id={pk}>"


class UUIDPrimaryKeyMixin:
    """UUID v4 primary key generated in Python (D-004).

    Generated in Python rather than by the database so the same model layer works on both
    PostgreSQL (``uuid``) and SQLite (``CHAR(36)``) — see ``app.db.types.UUIDType``.
    UUIDv4 is deliberately not time-sortable; anything needing ordering uses ``created_at``.
    """

    id: Mapped[uuid.UUID] = mapped_column(UUIDType, primary_key=True, default=uuid.uuid4)


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(
        TimestampType, default=utcnow, server_default=func.now(), nullable=False, index=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        TimestampType,
        default=utcnow,
        onupdate=utcnow,
        server_default=func.now(),
        nullable=False,
    )


class SoftDeleteMixin:
    """Soft delete for tenant-owned business entities (D-006).

    Retention jobs hard-delete later; until then rows stay queryable for audit and GDPR
    "right of access" responses.
    """

    deleted_at: Mapped[datetime | None] = mapped_column(TimestampType, nullable=True, index=True)

    @property
    def is_deleted(self) -> bool:
        return self.deleted_at is not None

    def soft_delete(self) -> None:
        self.deleted_at = utcnow()

    def restore(self) -> None:
        self.deleted_at = None


class TenantScopedMixin:
    """Every tenant-owned table carries ``tenant_id`` **and** is always filtered on it (D-008).

    The repository layer is the enforcement point; PostgreSQL additionally gets RLS as
    defence in depth. ``tests/security/test_tenant_isolation.py`` proves it.
    """

    @declared_attr
    def tenant_id(cls) -> Mapped[uuid.UUID]:
        return mapped_column(
            UUIDType,
            ForeignKey("tenants.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        )


class AuditFieldsMixin:
    """Who created / last touched a row. Used by the audit log and the UI."""

    @declared_attr
    def created_by_id(cls) -> Mapped[uuid.UUID | None]:
        return mapped_column(UUIDType, nullable=True)

    @declared_attr
    def updated_by_id(cls) -> Mapped[uuid.UUID | None]:
        return mapped_column(UUIDType, nullable=True)


class VersionMixin:
    """Optimistic-concurrency counter for records edited from a UI."""

    version: Mapped[int] = mapped_column(default=1, nullable=False)


def tenant_index(table: str, *columns: str, name: str | None = None) -> Index:
    """Helper producing consistently named composite indexes that lead with ``tenant_id``."""
    idx_name = name or f"ix_{table}_{'_'.join(columns)}"
    return Index(idx_name, *columns)


__all__ = [
    "AuditFieldsMixin",
    "Base",
    "SoftDeleteMixin",
    "String",
    "TenantScopedMixin",
    "TimestampMixin",
    "UUIDPrimaryKeyMixin",
    "VersionMixin",
    "tenant_index",
]
