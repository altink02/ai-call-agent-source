"""Provider-layer exception hierarchy.

The router distinguishes *retryable* from *fatal* failures: a timeout or a 5xx should move to the
next provider in the chain, whereas a licence refusal or an authentication error must not be
papered over by silently falling back to a different vendor.
"""

from __future__ import annotations


class ProviderError(Exception):
    """Base class for all provider failures."""

    #: If True the router will try the next provider in the chain.
    retryable: bool = True

    def __init__(self, message: str, *, provider: str | None = None, detail: object = None) -> None:
        super().__init__(message)
        self.provider = provider
        self.detail = detail

    def __str__(self) -> str:  # pragma: no cover - trivial
        base = super().__str__()
        return f"[{self.provider}] {base}" if self.provider else base


class ProviderUnavailable(ProviderError):
    """The provider is not installed, not running, or not reachable."""


class ProviderTimeout(ProviderError):
    """The provider did not answer in time. Retryable."""


class ProviderAuthError(ProviderError):
    """Bad or missing credentials. NOT retryable across providers by default — a misconfigured
    key should surface loudly rather than silently bill a different vendor."""

    retryable = False


class ProviderRateLimited(ProviderError):
    """429. Retryable, with backoff."""


class ProviderBadRequest(ProviderError):
    """The request was malformed / schema-invalid. Retryable (a different provider may accept it),
    but always logged because it usually means a bug in our prompt or tool schema."""


class ProviderLicenceRefused(ProviderError):
    """The provider is blocked because its licence forbids the current deployment mode.

    Deliberately NOT retryable: falling back would hide a compliance violation.
    """

    retryable = False


class ProviderCapabilityError(ProviderError):
    """The provider cannot do what was asked (e.g. tool calling on a model without it)."""

    retryable = False


class ProviderCancelled(ProviderError):
    """The caller barged in and the request was cancelled. Expected, not an error condition."""

    retryable = False
