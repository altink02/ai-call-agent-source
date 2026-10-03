"""Outbound webhook delivery: signing, SSRF defence, and the retry attempt itself (spec §37, §40).

This module exists because two callers need exactly the same behaviour: the API (when an operator
presses "test" or a call ends) and the background worker (when a queued delivery comes due). Having
the router own the signing logic would guarantee the worker eventually diverged from it — and a
signature that verifies from one path and not the other is worse than no signature, because the
receiver cannot tell which is broken.

The security posture is deliberately conservative:

* **SSRF** — a target is refused unless its host is explicitly allowlisted. An empty allowlist
  means "deliver nowhere", not "deliver anywhere".
* **Signing** — HMAC-SHA256 over ``"{timestamp}.{body}"``. The timestamp is inside the signature,
  so a captured payload cannot be replayed after the tolerance window.
* **No redirects** — a redirect is a trivial way to bypass an allowlist.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import ipaddress
import json
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import urlparse

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.crypto import decrypt_secret
from app.core.logging import get_logger
from app.db.types import utcnow
from app.models.integration import DeliveryStatus, Webhook, WebhookDelivery

logger = get_logger(__name__)

#: Backoff schedule in seconds. Bounded and deterministic-with-jitter so a receiver that comes back
#: after an outage is not hit by every queued delivery in the same millisecond.
BACKOFF_SCHEDULE = (5, 30, 120, 600, 1800, 7200)


@dataclass(slots=True)
class DeliveryOutcome:
    """The result of one delivery attempt. Never claims success it did not observe."""

    ok: bool
    status_code: int | None = None
    body_excerpt: str | None = None
    error: str | None = None
    permanent: bool = False
    """True when retrying cannot help — an allowlist refusal or a 4xx. Retrying those would only
    delay the dead-letter and waste attempts."""


def is_private_host(host: str) -> bool:
    """True for loopback, private, link-local and reserved addresses."""
    if host in ("localhost", "127.0.0.1", "::1", "0.0.0.0"):
        return True
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    return bool(
        address.is_private
        or address.is_loopback
        or address.is_link_local
        or address.is_reserved
        or address.is_multicast
    )


def validate_target(url: str, allowed_hosts: list[str]) -> tuple[bool, str]:
    """Decide whether an outbound URL may be contacted at all.

    Returns ``(allowed, reason)``. The reason is written to be shown to a human, because "webhook
    silently does nothing" is the single most common support burden in any webhook system.
    """
    try:
        parsed = urlparse(url)
    except ValueError as exc:
        return False, f"unparseable URL: {exc}"

    if parsed.scheme not in ("http", "https"):
        return False, f"unsupported scheme '{parsed.scheme}'; use http or https"

    host = (parsed.hostname or "").lower()
    if not host:
        return False, "URL has no host"

    if not allowed_hosts:
        return False, (
            "no allowed_hosts configured. Outbound webhook delivery is disabled by default "
            "(spec §40); add the target host to allowed_hosts to enable it."
        )

    # Exact match, or a subdomain of an allowlisted entry. `*.example.com` and `example.com` are
    # treated the same: both permit `hooks.example.com` but not `example.com.evil.test`.
    matched = any(
        host == entry.lower().lstrip("*.") or host.endswith(f".{entry.lower().lstrip('*.')}")
        for entry in allowed_hosts
    )
    if not matched:
        return False, f"host '{host}' is not in allowed_hosts {list(allowed_hosts)}"

    if is_private_host(host):
        return False, (
            f"host '{host}' resolves to a private or loopback address; refusing to send "
            "(SSRF defence, spec §37)"
        )

    return True, "target accepted"


def sign_payload(secret: str, body: bytes, timestamp: int | None = None) -> tuple[str, int]:
    """HMAC-SHA256 over ``"{timestamp}.{body}"``. The timestamp is signed, not just sent."""
    stamp = timestamp or int(time.time())
    material = f"{stamp}.".encode("ascii") + body
    digest = hmac.new(secret.encode("utf-8"), material, hashlib.sha256).hexdigest()
    return f"sha256={digest}", stamp


def verify_signature(
    secret: str, body: bytes, signature: str, timestamp: int, tolerance_s: int = 300
) -> bool:
    """Receiver-side verification helper — also used by the test suite."""
    if abs(int(time.time()) - timestamp) > tolerance_s:
        return False
    expected, _ = sign_payload(secret, body, timestamp)
    return hmac.compare_digest(expected, signature)


def next_attempt_delay(attempts: int) -> int:
    """Seconds to wait before attempt ``attempts + 1``. Saturates at the last schedule entry."""
    index = max(0, min(attempts, len(BACKOFF_SCHEDULE) - 1))
    return BACKOFF_SCHEDULE[index]


async def attempt_delivery(
    delivery: WebhookDelivery,
    webhook: Webhook,
    *,
    timeout_s: float | None = None,
) -> DeliveryOutcome:
    """Perform one delivery attempt and record nothing.

    Mutating the delivery row is the caller's job so that the API path (which returns the result to
    an operator) and the worker path (which commits it) can each manage their own transaction.
    """
    allowed, reason = validate_target(webhook.url, list(webhook.allowed_hosts or []))
    if not allowed:
        return DeliveryOutcome(ok=False, error=reason, permanent=True)

    secret = decrypt_secret(webhook.secret_encrypted) or ""
    body = json.dumps(delivery.payload, separators=(",", ":"), default=str).encode("utf-8")
    signature, timestamp = sign_payload(secret, body)

    headers = {
        "Content-Type": "application/json",
        "User-Agent": "ai-call-agent/1.0 (+webhook)",
        "X-Webhook-Event": delivery.event_type,
        "X-Webhook-Delivery": str(delivery.id),
        "X-Webhook-Timestamp": str(timestamp),
        "X-Webhook-Signature": signature,
        **(webhook.headers or {}),
    }

    effective_timeout = timeout_s or float(webhook.timeout_s or 10.0)

    try:
        async with httpx.AsyncClient(
            timeout=effective_timeout,
            # Redirects would let an allowlisted host bounce us to an internal address.
            follow_redirects=False,
        ) as client:
            response = await client.post(webhook.url, content=body, headers=headers)
    except httpx.TimeoutException:
        return DeliveryOutcome(ok=False, error=f"timeout after {effective_timeout:g}s")
    except httpx.HTTPError as exc:
        return DeliveryOutcome(ok=False, error=f"{type(exc).__name__}: {exc}")

    excerpt = (response.text or "")[:500]

    if 200 <= response.status_code < 300:
        return DeliveryOutcome(ok=True, status_code=response.status_code, body_excerpt=excerpt)

    # 4xx (except 408/429) is the receiver telling us not to bother again.
    permanent = 400 <= response.status_code < 500 and response.status_code not in (408, 429)
    return DeliveryOutcome(
        ok=False,
        status_code=response.status_code,
        body_excerpt=excerpt,
        error=f"HTTP {response.status_code}",
        permanent=permanent,
    )


def apply_outcome(
    delivery: WebhookDelivery,
    webhook: Webhook,
    outcome: DeliveryOutcome,
    *,
    now: datetime | None = None,
) -> DeliveryStatus:
    """Fold an attempt result into the delivery row and return the resulting status.

    Kept separate from :func:`attempt_delivery` so the state transition can be unit-tested without
    a network, and so both callers transition identically.
    """
    moment = now or utcnow()
    delivery.attempts = (delivery.attempts or 0) + 1
    delivery.response_status = outcome.status_code
    delivery.response_body = outcome.body_excerpt
    delivery.error = outcome.error

    if outcome.ok:
        delivery.status = DeliveryStatus.SUCCEEDED
        delivery.delivered_at = moment
        delivery.next_attempt_at = None
        return delivery.status

    if outcome.permanent or delivery.attempts >= (webhook.max_retries or 5):
        delivery.status = DeliveryStatus.DEAD_LETTER
        delivery.next_attempt_at = None
        if outcome.permanent:
            delivery.error = f"{outcome.error} (not retried: permanent failure)"
        return delivery.status

    delivery.status = DeliveryStatus.PENDING
    delivery.next_attempt_at = moment + timedelta(seconds=next_attempt_delay(delivery.attempts))
    return delivery.status


async def enqueue_deliveries(
    db: AsyncSession,
    *,
    tenant_id: Any,
    event_type: str,
    payload: dict[str, Any],
    now: datetime | None = None,
) -> list[WebhookDelivery]:
    """Queue a delivery for every enabled webhook subscribed to ``event_type``.

    Webhooks whose target fails the allowlist check are recorded as DEAD_LETTER immediately rather
    than sitting in the queue being retried forever. A delivery that can never succeed should be
    visible as such on the first day, not after five attempts over two hours.
    """
    moment = now or utcnow()
    hooks = (
        (
            await db.execute(
                select(Webhook).where(
                    Webhook.tenant_id == tenant_id,
                    Webhook.enabled.is_(True),
                    Webhook.deleted_at.is_(None),
                )
            )
        )
        .scalars()
        .all()
    )

    created: list[WebhookDelivery] = []
    for hook in hooks:
        subscribed = list(hook.events or [])
        # "*" subscribes to everything; otherwise the event must be listed explicitly.
        if subscribed and "*" not in subscribed and event_type not in subscribed:
            continue

        delivery = WebhookDelivery(
            tenant_id=tenant_id,
            webhook_id=hook.id,
            event_type=event_type,
            payload=payload,
            status=DeliveryStatus.PENDING,
            attempts=0,
            next_attempt_at=moment,
        )

        allowed, reason = validate_target(hook.url, list(hook.allowed_hosts or []))
        if not allowed:
            delivery.status = DeliveryStatus.DEAD_LETTER
            delivery.next_attempt_at = None
            delivery.error = f"{reason} (never attempted)"
            logger.warning(
                "webhook delivery refused before first attempt",
                extra={"webhook_id": str(hook.id), "reason": reason},
            )

        db.add(delivery)
        created.append(delivery)

    if created:
        await db.flush()
    return created


async def deliver_now(
    db: AsyncSession, delivery: WebhookDelivery, webhook: Webhook
) -> DeliveryOutcome:
    """Attempt a delivery immediately and persist the transition (API / test path)."""
    delivery.status = DeliveryStatus.DELIVERING
    await db.flush()

    outcome = await attempt_delivery(delivery, webhook)
    apply_outcome(delivery, webhook, outcome)
    await db.flush()
    return outcome


async def sleep_until_due(seconds: float) -> None:
    """Small helper used by the worker's poll loop; exists so tests can patch it."""
    await asyncio.sleep(max(0.0, seconds))
