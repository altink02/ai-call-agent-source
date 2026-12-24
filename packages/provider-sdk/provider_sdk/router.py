"""Provider router: ordered fallback chains + licence gating.

This is the mechanism that makes "zero paid AI by default, paid APIs optional" real (spec §3):

    preferred local model  ->  secondary local model  ->  optional configured external provider

Two behaviours are deliberately *not* silently swallowed:

* ``ProviderLicenceRefused`` — a provider blocked by licence must fail loudly. Falling back to
  another vendor would hide a compliance problem.
* ``ProviderAuthError`` — a misconfigured key should surface, not quietly bill someone else.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass, field
from typing import Any, TypeVar

from .errors import (
    ProviderAuthError,
    ProviderError,
    ProviderLicenceRefused,
    ProviderUnavailable,
)
from .types import HealthState, ProviderInfo, ProviderKind

logger = logging.getLogger(__name__)

T = TypeVar("T")


class ProviderNotConfigured(ProviderError):
    """No provider of the requested kind is registered/enabled for this tenant."""

    retryable = False


@dataclass(slots=True)
class ProviderRoute:
    """One entry in a fallback chain."""

    name: str
    kind: ProviderKind
    priority: int = 100  # lower runs first
    enabled: bool = True
    #: A fallback route is only attempted after all primary routes failed.
    is_fallback: bool = False
    max_cost_usd: float | None = None
    tenant_id: str | None = None

    def sort_key(self) -> tuple[int, int, str]:
        return (1 if self.is_fallback else 0, self.priority, self.name)


@dataclass(slots=True)
class AttemptLog:
    provider: str
    ok: bool
    elapsed_ms: float
    error: str | None = None


@dataclass(slots=True)
class RoutingOutcome:
    value: Any
    provider: str
    attempts: list[AttemptLog] = field(default_factory=list)

    @property
    def fallback_used(self) -> bool:
        return any(not a.ok for a in self.attempts[:-1])


class ProviderRouter:
    """Holds every registered provider and resolves per-kind chains."""

    def __init__(self, *, commercial_mode: bool = False, development_mode: bool = True) -> None:
        self.commercial_mode = commercial_mode
        self.development_mode = development_mode
        self._providers: dict[str, Any] = {}
        self._routes: dict[ProviderKind, list[ProviderRoute]] = {}
        self._health_cache: dict[str, tuple[float, HealthState]] = {}
        self._health_ttl_s = 30.0

    # -- registration -------------------------------------------------------------------

    def register(self, provider: Any) -> None:
        """Register by ``provider.name``. Re-registering replaces (hot-swap, spec §57)."""
        self._providers[provider.name] = provider

    def register_route(self, route: ProviderRoute) -> None:
        self._routes.setdefault(route.kind, []).append(route)

    def set_routes(self, kind: ProviderKind, routes: list[ProviderRoute]) -> None:
        self._routes[kind] = routes

    def get(self, name: str) -> Any:
        try:
            return self._providers[name]
        except KeyError as exc:  # pragma: no cover - defensive
            raise ProviderNotConfigured(f"provider {name!r} is not registered") from exc

    def all_providers(self) -> list[Any]:
        return list(self._providers.values())

    def info_table(self) -> list[ProviderInfo]:
        return [p.info() for p in self._providers.values()]

    # -- licence gate -------------------------------------------------------------------

    def licence_ok(self, provider: Any) -> tuple[bool, str]:
        """Return ``(allowed, reason)`` for the current deployment mode."""
        info: ProviderInfo = provider.info()
        lic = info.license
        if self.commercial_mode:
            if not lic.commercial_allowed:
                return False, (
                    f"{info.name}: commercial_allowed=false "
                    f"(code={lic.code_license}, weights={lic.weights_license})"
                )
            if lic.code_license.upper() == "UNVERIFIED":
                return False, f"{info.name}: licence UNVERIFIED — blocked in COMMERCIAL_MODE"
            if not lic.safe_for_commercial:
                return (
                    False,
                    f"{info.name}: licence risk={lic.risk.value} — blocked in COMMERCIAL_MODE",
                )
        elif not self.development_mode and not lic.commercial_allowed:
            return False, f"{info.name}: non-commercial provider requires DEVELOPMENT_MODE"
        return True, "ok"

    # -- chain resolution ---------------------------------------------------------------

    def routes_for(self, kind: ProviderKind) -> list[ProviderRoute]:
        """Enabled routes for ``kind`` in execution order (public since V2.2).

        Primary routes first (priority ascending), ``is_fallback`` routes
        last — the same order :meth:`chain` executes. Exposed so the model
        manifest and admin surfaces can show the real fallback chain instead
        of guessing at it.
        """
        return sorted(
            (r for r in self._routes.get(kind, []) if r.enabled), key=lambda r: r.sort_key()
        )

    def chain(self, kind: ProviderKind) -> list[Any]:
        """Ordered, licence-filtered list of providers to try for ``kind``."""
        routes = self.routes_for(kind)
        chain: list[Any] = []
        for route in routes:
            provider = self._providers.get(route.name)
            if provider is None:
                logger.warning("route references unknown provider %s (%s)", route.name, kind)
                continue
            allowed, reason = self.licence_ok(provider)
            if not allowed:
                if self.commercial_mode:
                    logger.error("licence gate refused %s", reason)
                else:
                    logger.info("licence gate (dev) note: %s", reason)
                continue
            if self._is_known_down(provider.name):
                continue
            chain.append(provider)
        return chain

    def _is_known_down(self, name: str) -> bool:
        cached = self._health_cache.get(name)
        if not cached:
            return False
        ts, state = cached
        if time.monotonic() - ts > self._health_ttl_s:
            return False
        return state is HealthState.DOWN

    def mark_health(self, name: str, state: HealthState) -> None:
        self._health_cache[name] = (time.monotonic(), state)

    # -- execution ----------------------------------------------------------------------

    async def execute(
        self,
        kind: ProviderKind,
        operation: Callable[[Any], Awaitable[T]],
        *,
        call_id: str | None = None,
        tenant_id: str | None = None,
        allow_fallback: bool = True,
    ) -> RoutingOutcome:
        """Run ``operation`` against the first healthy provider that succeeds.

        ``operation`` receives the provider and must return an awaitable.
        """
        chain = self.chain(kind)
        if not chain:
            raise ProviderNotConfigured(
                f"no usable {kind.value} provider for tenant={tenant_id or '-'}"
            )
        if not allow_fallback:
            chain = chain[:1]

        attempts: list[AttemptLog] = []
        last_error: Exception | None = None

        for provider in chain:
            started = time.perf_counter()
            try:
                value = await operation(provider)
            except (ProviderAuthError, ProviderLicenceRefused) as exc:
                # Loud failure by design — do not hide a config or compliance problem.
                attempts.append(
                    AttemptLog(provider.name, False, _ms(started), f"{type(exc).__name__}: {exc}")
                )
                self.mark_health(provider.name, HealthState.DOWN)
                logger.error("provider %s refused (fatal): %s", provider.name, exc)
                raise
            except ProviderError as exc:
                attempts.append(
                    AttemptLog(provider.name, False, _ms(started), f"{type(exc).__name__}: {exc}")
                )
                last_error = exc
                self.mark_health(provider.name, HealthState.DEGRADED)
                logger.warning(
                    "provider %s failed for %s (call=%s): %s",
                    provider.name,
                    kind.value,
                    call_id or "-",
                    exc,
                )
                if not exc.retryable:
                    raise
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                attempts.append(
                    AttemptLog(provider.name, False, _ms(started), f"{type(exc).__name__}: {exc}")
                )
                last_error = exc
                self.mark_health(provider.name, HealthState.DEGRADED)
                logger.exception("provider %s raised unexpectedly", provider.name)
            else:
                attempts.append(AttemptLog(provider.name, True, _ms(started)))
                self.mark_health(provider.name, HealthState.HEALTHY)
                return RoutingOutcome(value=value, provider=provider.name, attempts=attempts)

        raise ProviderUnavailable(
            f"every {kind.value} provider failed for tenant={tenant_id or '-'}",
            detail=[asdict(a) for a in attempts],
        ) from last_error

    async def health_all(self) -> dict[str, HealthState]:
        """Probe every registered provider concurrently (dashboard 'provider health')."""
        results: dict[str, HealthState] = {}

        async def probe(name: str, provider: Any) -> None:
            try:
                report = await asyncio.wait_for(provider.health(), timeout=10.0)
                results[name] = report.state
            except Exception:
                results[name] = HealthState.DOWN
            self.mark_health(name, results[name])

        await asyncio.gather(*(probe(n, p) for n, p in self._providers.items()))
        return results


def _ms(started: float) -> float:
    return round((time.perf_counter() - started) * 1000, 3)
