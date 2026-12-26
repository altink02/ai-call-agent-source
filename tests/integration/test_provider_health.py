"""Provider health-check button must report a healthy provider as healthy.

Regression: ``POST /providers/{id}/test`` compared ``health.state.value`` against ``"up"``,
but ``HealthState`` only has ``healthy`` / ``degraded`` / ``down`` — so every healthy provider
(including the local llama.cpp server and the in-process scripted stand-in) came back as
``ok: false`` even though the probe had succeeded with HTTP 200.
"""

from __future__ import annotations

import uuid

import httpx
import pytest
from app.models.provider import ProviderConfig, ProviderKindEnum
from provider_sdk import HealthState
from provider_sdk.builtin import build_provider

pytestmark = pytest.mark.integration


async def test_healthy_provider_reports_ok_true(client, admin_session, db_session) -> None:
    tenant_id = uuid.UUID(client.get("/api/v1/system/tenant", headers=admin_session).json()["id"])
    row = ProviderConfig(
        tenant_id=tenant_id,
        provider_type="scripted",
        kind=ProviderKindEnum.LLM,
        display_name="health-check-scripted",
        enabled=True,
        is_local=True,
        priority=500,
    )
    db_session.add(row)
    await db_session.commit()
    try:
        response = client.post(f"/api/v1/providers/{row.id}/test", headers=admin_session)
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["ok"] is True, body
        assert "in-process" in body["detail"]
    finally:
        await db_session.delete(row)
        await db_session.commit()


async def test_openai_compatible_ping_maps_http_200_to_healthy() -> None:
    """The llama.cpp/Ollama adapter's probe must land on HealthState.HEALTHY."""

    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"data": []})

    provider = build_provider(
        "llamacpp", {"base_url": "http://127.0.0.1:1/v1", "model": "m", "timeout_s": 5}
    )
    provider._client = httpx.AsyncClient(
        base_url="http://127.0.0.1:1/v1", transport=httpx.MockTransport(handler)
    )
    try:
        health = await provider.health()
        assert health.state is HealthState.HEALTHY
        assert health.detail == "HTTP 200"
    finally:
        await provider.aclose()


async def test_provider_timeout_is_a_floor_for_requests() -> None:
    """A configured 120 s provider timeout must not be cut to LLMRequest's 20 s default.

    Regression: CPU-only llama.cpp prefilled the ~1,700-token agent prompt in ~27 s, the
    client aborted at 20 s and the router silently fell back to the scripted LLM.
    """
    from provider_sdk.llm import ChatMessage, ChatRole, LLMRequest

    seen: dict[str, float] = {}

    async def handler(request: httpx.Request) -> httpx.Response:
        seen.update(request.extensions.get("timeout", {}))
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}],
                "usage": {},
            },
        )

    provider = build_provider(
        "llamacpp", {"base_url": "http://127.0.0.1:1/v1", "model": "m", "timeout_s": 120}
    )
    provider._client = httpx.AsyncClient(
        base_url="http://127.0.0.1:1/v1", transport=httpx.MockTransport(handler)
    )
    try:
        request = LLMRequest(
            messages=[ChatMessage(role=ChatRole.USER, content="hi")],
            timeout_s=20.0,  # the SDK default
        )
        await provider.generate(request)
        assert seen.get("read") == 120.0, seen
    finally:
        await provider.aclose()
