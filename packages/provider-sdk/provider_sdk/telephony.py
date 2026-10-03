"""Telephony contract (spec §15, §16).

The product must not depend on one proprietary dialer. The default implementation is
**generic SIP** via LiveKit SIP; carrier-specific behaviour goes in a thin adapter behind this
interface. Nothing here hard-codes a vendor.
"""

from __future__ import annotations

import abc
import enum
from collections.abc import AsyncIterator

from pydantic import BaseModel, Field

from .types import HealthReport, ProviderInfo


class CallDirection(str, enum.Enum):
    INBOUND = "inbound"
    OUTBOUND = "outbound"
    INTERNAL = "internal"


class CallState(str, enum.Enum):
    INITIALIZING = "initializing"
    RINGING = "ringing"
    ACTIVE = "active"
    HOLDING = "holding"
    TRANSFERRING = "transferring"
    ENDING = "ending"
    COMPLETED = "completed"
    FAILED = "failed"


class Codec(str, enum.Enum):
    OPUS = "opus"
    PCMU = "pcmu"  # G.711 mu-law
    PCMA = "pcma"  # G.711 A-law
    PCM = "pcm"
    G722 = "g722"


class SipTrunkConfig(BaseModel):
    name: str
    #: ``inbound`` | ``outbound`` | ``both``
    direction: str = "both"
    host: str
    port: int = 5060
    transport: str = "udp"  # udp | tcp | tls
    username: str | None = None
    #: Encrypted at rest; never returned to the client (spec §24, §66).
    password: str | None = None
    auth_username: str | None = None
    from_number: str | None = None
    from_domain: str | None = None
    allowed_codecs: list[Codec] = Field(
        default_factory=lambda: [Codec.OPUS, Codec.PCMU, Codec.PCMA]
    )
    #: CIDR allowlist for inbound INVITEs.
    allowed_ips: list[str] = Field(default_factory=list)
    max_concurrent_calls: int = 10
    enabled: bool = True


class DialRequest(BaseModel):
    to_number: str
    from_number: str | None = None
    trunk: str | None = None
    timeout_s: float = 45.0
    caller_id_name: str | None = None
    metadata: dict[str, str] = Field(default_factory=dict)
    #: Compliance gate result — a dial is refused if the policy engine says no (spec §36).
    compliance_cleared: bool = False
    campaign_id: str | None = None
    contact_id: str | None = None


class CallHandle(BaseModel):
    call_id: str
    provider_call_id: str | None = None
    state: CallState = CallState.INITIALIZING
    direction: CallDirection = CallDirection.OUTBOUND
    from_number: str | None = None
    to_number: str | None = None


class DtmfEvent(BaseModel):
    digit: str
    duration_ms: int = 100
    timestamp_ms: int = 0


class TransferRequest(BaseModel):
    call_id: str
    target: str  # number or SIP URI
    warm: bool = True
    #: Spoken to the human before the bridge, so they have context (spec §16).
    summary: str | None = None
    timeout_s: float = 30.0


class TelephonyProvider(abc.ABC):
    name: str = "unnamed-telephony"

    @abc.abstractmethod
    def info(self) -> ProviderInfo: ...

    @abc.abstractmethod
    async def list_trunks(self) -> list[SipTrunkConfig]: ...

    @abc.abstractmethod
    async def dial(self, request: DialRequest) -> CallHandle:
        """Place an outbound call. Must refuse when ``compliance_cleared`` is False."""

    @abc.abstractmethod
    async def hangup(self, call_id: str) -> None: ...

    @abc.abstractmethod
    async def transfer(self, request: TransferRequest) -> CallHandle:
        """Warm (attended) or blind (REFER) transfer."""

    async def hold(self, call_id: str) -> None:
        raise NotImplementedError

    async def resume(self, call_id: str) -> None:
        raise NotImplementedError

    async def send_dtmf(self, call_id: str, digits: str, *, duration_ms: int = 100) -> None:
        raise NotImplementedError

    def dtmf_events(self, call_id: str) -> AsyncIterator[DtmfEvent]:
        raise NotImplementedError

    @abc.abstractmethod
    async def health(self) -> HealthReport: ...

    async def aclose(self) -> None:
        return None
