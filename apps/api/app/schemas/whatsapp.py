"""Pydantic models for Meta's WhatsApp calling/messaging webhook payloads.

Tolerant by design: webhooks evolve and carry many fields we do not use, so
extra keys are ignored and only the fields the state machine needs are typed.
The parsing boundary is still strict about *shape* — a body that does not look
like a WhatsApp webhook is rejected before any handler runs.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class _Base(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)


class WaCallObject(_Base):
    """One object inside ``value.calls[]``.

    ``event`` is ``connect`` | ``status`` | ``terminate`` (partner docs name the
    status webhook's envelope differently, but the inner object carries
    ``event`` or ``status`` — both are parsed here).
    """

    id: str | None = None
    event: str | None = None
    status: str | None = None  # RINGING | ACCEPTED | REJECTED (status webhook)
    direction: str | None = None
    to: str | None = None
    from_: str | None = Field(default=None, alias="from")
    timestamp: str | None = None
    #: Meta echoes this verbatim — our call-row UUID for correlation.
    biz_opaque_callback_data: str | None = None
    session: dict | None = None  # {sdp_type, sdp}
    start_time: str | None = None
    end_time: str | None = None
    status_list: list[str] | None = Field(default=None, alias="status_list")


class WaCallPermissionReply(_Base):
    response: str  # accept | reject
    is_permanent: bool | None = None
    expiration_timestamp: str | int | None = None
    response_source: str | None = None  # user_action | automatic


class WaInteractive(_Base):
    type: str | None = None
    call_permission_reply: WaCallPermissionReply | None = None


class WaMessage(_Base):
    id: str | None = None
    from_: str | None = Field(default=None, alias="from")
    timestamp: str | None = None
    type: str | None = None
    interactive: WaInteractive | None = None


class WaMetadata(_Base):
    display_phone_number: str | None = None
    phone_number_id: str | None = None


class WaValue(_Base):
    messaging_product: str | None = None
    metadata: WaMetadata | None = None
    calls: list[WaCallObject] = Field(default_factory=list)
    messages: list[WaMessage] = Field(default_factory=list)
    contacts: list[dict] = Field(default_factory=list)


class WaChange(_Base):
    field: str | None = None
    value: WaValue | None = None


class WaEntry(_Base):
    id: str | None = None
    changes: list[WaChange] = Field(default_factory=list)


class WaWebhookPayload(_Base):
    object: str | None = None
    entry: list[WaEntry] = Field(default_factory=list)


__all__ = [
    "WaCallObject",
    "WaCallPermissionReply",
    "WaChange",
    "WaEntry",
    "WaMessage",
    "WaMetadata",
    "WaValue",
    "WaWebhookPayload",
]
