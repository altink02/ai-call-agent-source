"""LiveKit access-token minting and reachability probing (spec §10, §29, §68).

LiveKit access tokens are ordinary HS256 JWTs with a ``video`` grant claim. Minting them here
with PyJWT rather than pulling in ``livekit-api`` keeps the dependency surface small and means the
browser test console works on a machine where nothing else about the voice stack is installed.

Nothing in this module pretends a transport exists. If LiveKit is not configured, every function
returns an explicit "not available" answer and the caller reports that to the user.
"""

from __future__ import annotations

import json
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

import jwt

from app.core.config import settings
from app.core.logging import get_logger

logger = get_logger(__name__)

#: LiveKit tokens are short-lived by design; the browser rejoins rather than holding a long token.
DEFAULT_TTL_SECONDS = 3600


@dataclass(slots=True)
class TokenBundle:
    url: str
    token: str
    room_name: str
    identity: str
    expires_in: int
    simulated: bool = False
    detail: str = ""


@dataclass(slots=True)
class TransportStatus:
    livekit_configured: bool = False
    livekit_reachable: bool | None = None
    livekit_detail: str = ""
    sip_configured: bool = False
    reasons: list[str] = field(default_factory=list)

    @property
    def can_do_webrtc(self) -> bool:
        return self.livekit_configured and self.livekit_reachable is not False


def is_configured() -> bool:
    return bool(
        settings.livekit_enabled and settings.livekit_api_key and settings.livekit_api_secret
    )


def mint_token(
    *,
    room_name: str,
    identity: str,
    name: str | None = None,
    ttl_seconds: int = DEFAULT_TTL_SECONDS,
    can_publish: bool = True,
    can_subscribe: bool = True,
    metadata: dict[str, Any] | None = None,
) -> TokenBundle:
    """Mint a LiveKit join token for one participant.

    When LiveKit is not configured the function still returns a *structurally valid* JWT so the
    browser console can be exercised and the payload inspected, but it is flagged ``simulated``
    and carries a detail string explaining that no server will accept it.
    """
    now = int(time.time())
    grants: dict[str, Any] = {
        "roomJoin": True,
        "room": room_name,
        "canPublish": can_publish,
        "canSubscribe": can_subscribe,
        "canPublishData": True,
    }
    payload: dict[str, Any] = {
        "exp": now + ttl_seconds,
        "nbf": now - 10,
        "iss": settings.livekit_api_key or "devkey",
        "sub": identity,
        "jti": identity,
        "video": grants,
    }
    if name:
        payload["name"] = name
    if metadata:
        payload["metadata"] = json.dumps(metadata, ensure_ascii=False)

    secret = settings.livekit_api_secret or settings.secret_key or "devsecret"
    token = jwt.encode(payload, secret, algorithm="HS256")

    if is_configured():
        return TokenBundle(
            url=settings.livekit_url,
            token=token,
            room_name=room_name,
            identity=identity,
            expires_in=ttl_seconds,
            simulated=False,
            detail="token minted for the configured LiveKit server",
        )

    return TokenBundle(
        url=settings.livekit_url,
        token=token,
        room_name=room_name,
        identity=identity,
        expires_in=ttl_seconds,
        simulated=True,
        detail=(
            "LiveKit is not configured (LIVEKIT_ENABLED / LIVEKIT_API_KEY / LIVEKIT_API_SECRET). "
            "This token is structurally valid but no server will accept it. Text-mode testing is "
            "available and is the supported path on this machine."
        ),
    )


def room_name_for_call(call_id: uuid.UUID | str, *, prefix: str = "call") -> str:
    """Deterministic room naming so a worker can rejoin a room after a restart."""
    return f"{prefix}-{str(call_id).replace('-', '')[:24]}"


async def probe_transport() -> TransportStatus:
    """Check whether LiveKit is actually reachable, not merely configured.

    Uses the HTTP health endpoint derived from the WebSocket URL. A failure here is reported,
    never swallowed: the capability endpoint depends on this answer being truthful.
    """
    status = TransportStatus(
        livekit_configured=is_configured(), sip_configured=settings.sip_enabled
    )

    if not status.livekit_configured:
        status.reasons.append(
            "LiveKit is not configured: real-time WebRTC and SIP audio are unavailable. "
            "Text-mode agent testing remains available."
        )
        status.livekit_reachable = None
        return status

    base = settings.livekit_url
    for prefix in ("ws://", "wss://"):
        if base.startswith(prefix):
            base = base[len(prefix) :]
            break
    scheme = "https" if settings.livekit_url.startswith("wss://") else "http"
    health_url = f"{scheme}://{base}/"

    try:
        import httpx

        async with httpx.AsyncClient(timeout=3.0) as client:
            response = await client.get(health_url)
        status.livekit_reachable = response.status_code < 500
        status.livekit_detail = f"HTTP {response.status_code} from {health_url}"
    except Exception as exc:
        status.livekit_reachable = False
        status.livekit_detail = f"{type(exc).__name__}: {exc}"
        status.reasons.append(f"LiveKit is configured but not reachable: {status.livekit_detail}")

    if not settings.sip_enabled:
        status.reasons.append(
            "SIP is not configured: PSTN inbound/outbound calling is unavailable "
            "(browser-to-agent WebRTC still works when LiveKit is reachable)."
        )
    return status
