"""When every provider fails, the router must raise ProviderUnavailable with attempt details.

Regression: ``AttemptLog`` is a slotted dataclass, so ``a.__dict__`` raised AttributeError while
building the failure detail. A 400 from the model server (e.g. prompt exceeded the context size)
therefore surfaced as an unhandled HTTP 500 instead of a readable ProviderUnavailable.
"""

from __future__ import annotations

import pytest
from provider_sdk import (
    LicenseInfo,
    ProviderInfo,
    ProviderKind,
    ProviderUnavailable,
)
from provider_sdk.errors import ProviderBadRequest
from provider_sdk.router import ProviderRoute, ProviderRouter


class _FailingProvider:
    name = "failing-llm"

    def info(self) -> ProviderInfo:
        return ProviderInfo(
            name=self.name,
            kind=ProviderKind.LLM,
            license=LicenseInfo(
                code_license="MIT",
                weights_license="MIT",
                commercial_allowed=True,
                risk="LOW",
            ),
        )


async def test_all_providers_failed_returns_attempt_details() -> None:
    router = ProviderRouter(commercial_mode=False, development_mode=True)
    router.register(_FailingProvider())
    router.register_route(ProviderRoute(name="failing-llm", kind=ProviderKind.LLM, priority=10))

    async def operation(_provider):
        raise ProviderBadRequest("HTTP 400: request exceeds the available context size")

    with pytest.raises(ProviderUnavailable) as excinfo:
        await router.execute(ProviderKind.LLM, operation)

    detail = excinfo.value.detail
    assert isinstance(detail, list) and detail, detail
    assert detail[0]["provider"] == "failing-llm"
    assert detail[0]["ok"] is False
    assert "context size" in detail[0]["error"]
