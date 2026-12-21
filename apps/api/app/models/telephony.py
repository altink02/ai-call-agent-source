"""Phone numbers, SIP trunks (currently disabled), business hours and routing rules."""

from __future__ import annotations

import enum
import uuid
from datetime import datetime

from sqlalchemy import Boolean, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, SoftDeleteMixin, TimestampMixin, UUIDPrimaryKeyMixin
from app.db.types import JSONType, StringEnum, TimestampType, UUIDType


class TrunkDirection(str, enum.Enum):
    INBOUND = "inbound"
    OUTBOUND = "outbound"
    BOTH = "both"


class RoutingRuleType(str, enum.Enum):
    PRIORITY = "priority"
    BY_LANGUAGE = "by_language"
    BY_COUNTRY = "by_country"
    BY_NUMBER = "by_number"
    BY_TIME = "by_time"
    FALLBACK = "fallback"


class SipTrunk(UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin, Base):
    """A SIP trunk. SIP is out of scope for the current release — rows may exist but the
    transport stays disabled."""

    __tablename__ = "sip_trunks"

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType,
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    direction: Mapped[TrunkDirection] = mapped_column(
        StringEnum(TrunkDirection), nullable=False, default=TrunkDirection.BOTH
    )
    host: Mapped[str] = mapped_column(String(255), nullable=False)
    port: Mapped[int] = mapped_column(Integer, nullable=False, default=5060)
    transport: Mapped[str] = mapped_column(String(8), nullable=False, default="udp")
    auth_username: Mapped[str | None] = mapped_column(String(160), nullable=True)
    auth_password_encrypted: Mapped[str | None] = mapped_column(Text, nullable=True)
    from_number: Mapped[str | None] = mapped_column(String(64), nullable=True)
    from_domain: Mapped[str | None] = mapped_column(String(255), nullable=True)
    caller_id_name: Mapped[str | None] = mapped_column(String(160), nullable=True)
    allowed_codecs: Mapped[list] = mapped_column(JSONType, nullable=False, default=list)
    allowed_ips: Mapped[list] = mapped_column(JSONType, nullable=False, default=list)
    max_concurrent_calls: Mapped[int] = mapped_column(Integer, nullable=False, default=10)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    last_registered_at: Mapped[datetime | None] = mapped_column(TimestampType, nullable=True)
    last_test_ok: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    last_test_detail: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (
        UniqueConstraint("tenant_id", "name", name="uq_trunk_tenant_name"),
    )


class PhoneNumber(UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin, Base):
    __tablename__ = "phone_numbers"

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType,
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    trunk_id: Mapped[uuid.UUID | None] = mapped_column(
        UUIDType,
        ForeignKey("sip_trunks.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    number: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    #: Meta Cloud API ``phone_number_id`` for this number — the strict mapping from
    #: an inbound webhook's ``metadata.phone_number_id`` to a tenant. Unmapped ids
    #: are rejected, never guessed.
    wa_phone_number_id: Mapped[str | None] = mapped_column(
        String(64), nullable=True, unique=True, index=True
    )
    label: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    country_code: Mapped[str | None] = mapped_column(String(2), nullable=True)
    is_test_number: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    default_agent_id: Mapped[uuid.UUID | None] = mapped_column(
        UUIDType,
        ForeignKey("agents.id", ondelete="SET NULL"),
        nullable=True,
    )
    default_language: Mapped[str | None] = mapped_column(String(10), nullable=True)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    __table_args__ = (
        UniqueConstraint("tenant_id", "number", name="uq_phone_tenant_number"),
    )


class BusinessHours(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "business_hours"

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType,
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    timezone: Mapped[str] = mapped_column(String(64), nullable=False, default="UTC")
    weekly: Mapped[dict] = mapped_column(JSONType, nullable=False, default=dict)
    holidays: Mapped[list] = mapped_column(JSONType, nullable=False, default=list)
    after_hours_action: Mapped[dict] = mapped_column(JSONType, nullable=False, default=dict)

    __table_args__ = (
        UniqueConstraint("tenant_id", "name", name="uq_business_hours_name"),
    )


class RoutingRule(UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin, Base):
    __tablename__ = "routing_rules"

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType,
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    rule_type: Mapped[RoutingRuleType] = mapped_column(
        StringEnum(RoutingRuleType), nullable=False, default=RoutingRuleType.PRIORITY
    )
    priority: Mapped[int] = mapped_column(Integer, nullable=False, default=100, index=True)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    conditions: Mapped[dict] = mapped_column(JSONType, nullable=False, default=dict)
    action: Mapped[dict] = mapped_column(JSONType, nullable=False, default=dict)

    __table_args__ = (
        Index("ix_routing_tenant_priority", "tenant_id", "priority", "enabled"),
    )


__all__ = [
    "BusinessHours",
    "PhoneNumber",
    "RoutingRule",
    "RoutingRuleType",
    "SipTrunk",
    "TrunkDirection",
]
