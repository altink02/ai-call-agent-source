"""External AI is OFF by default — and the backend, not the UI, is what enforces it.

The owner decision is a spend gate: no paid AI unless the owner explicitly turns the
``external_ai`` feature flag on. These tests pin all four enforcement points:

1. ``POST /providers`` refuses to create an external AI provider while the flag is off.
2. The router refuses to *register* a pre-existing external row (rows from before the flag
   was turned off must not route a single token).
3. ``POST /providers/{id}/test`` refuses to call an external provider — the health-check
   button must not be a hole in the gate.
4. Local, scripted and zero-configuration providers keep working with the flag off; and
   flipping the flag on opens the gate, proving the refusal is the flag talking and not a
   hardcoded lockout.
"""

from __future__ import annotations

import uuid

import pytest
from app.models.provider import ProviderConfig, ProviderKindEnum
from app.models.tenant import FeatureFlag
from app.services.provider_manager import build_router_for_tenant
from sqlalchemy import select

pytestmark = pytest.mark.integration

FLAG_KEY = "external_ai"


async def _set_global_flag(db_session, enabled: bool) -> FeatureFlag:
    """Flip the seeded global flag row and return it (for restoration)."""
    flag = (
        (
            await db_session.execute(
                select(FeatureFlag).where(
                    FeatureFlag.key == FLAG_KEY, FeatureFlag.tenant_id.is_(None)
                )
            )
        )
        .scalars()
        .one()
    )
    flag.enabled = enabled
    await db_session.commit()
    return flag


def _external_payload(display_name: str) -> dict:
    return {
        "provider_type": "openai",
        "kind": "llm",
        "display_name": display_name,
        # openai has a default base_url; the key satisfies needs_api_key.
        "api_key": "sk-test-not-a-real-key",
    }


async def test_creating_external_ai_is_refused_while_the_flag_is_off(
    client, admin_session, db_session
) -> None:
    await _set_global_flag(db_session, False)
    try:
        response = client.post(
            "/api/v1/providers",
            headers=admin_session,
            json=_external_payload("gate-test-openai"),
        )
        assert response.status_code == 403, response.text
        body = response.json()
        detail = str(body)
        assert "external AI is disabled" in detail
        assert FLAG_KEY in detail

        # Nothing was written: no row, no half-created credential.
        rows = (
            (
                await db_session.execute(
                    select(ProviderConfig).where(
                        ProviderConfig.display_name == "gate-test-openai"
                    )
                )
            )
            .scalars()
            .all()
        )
        assert rows == [], "a refused creation must not leave a provider row"
    finally:
        await _set_global_flag(db_session, False)


async def test_local_provider_creation_still_works_with_the_flag_off(
    client, admin_session, db_session
) -> None:
    """The gate must not block the zero-configuration promise: local types stay available."""
    await _set_global_flag(db_session, False)
    created_id: str | None = None
    try:
        response = client.post(
            "/api/v1/providers",
            headers=admin_session,
            json={
                "provider_type": "llamacpp",
                "kind": "llm",
                "display_name": "gate-test-local",
                # llamacpp has default_base_url http://localhost:8080/v1
            },
        )
        assert response.status_code in (200, 201), response.text
        created_id = response.json()["id"]

        # The test endpoint may attempt the (local) health check; it must not be gated.
        # localhost:8080 is not listening in this sandbox, so ok may be False — what
        # matters is that the refusal reason above is NOT what comes back.
        test = client.post(
            f"/api/v1/providers/{created_id}/test",
            headers=admin_session,
        )
        assert test.status_code == 200, test.text
        assert "external AI is disabled" not in test.text
    finally:
        if created_id is not None:
            client.delete(f"/api/v1/providers/{created_id}", headers=admin_session)
        await _set_global_flag(db_session, False)


async def test_enabling_the_flag_opens_the_gate(
    client, admin_session, db_session
) -> None:
    """Prove the refusal is the flag talking: with the flag on, the same create succeeds."""
    await _set_global_flag(db_session, True)
    created_id: str | None = None
    try:
        response = client.post(
            "/api/v1/providers",
            headers=admin_session,
            json=_external_payload("gate-test-openai-enabled"),
        )
        assert response.status_code in (200, 201), response.text
        created_id = response.json()["id"]
        assert response.json()["provider_type"] == "openai"
    finally:
        if created_id is not None:
            client.delete(f"/api/v1/providers/{created_id}", headers=admin_session)
        await _set_global_flag(db_session, False)


async def test_router_never_registers_external_rows_while_the_flag_is_off(
    db_session, tenant_id
) -> None:
    """Rows that predate the flag (or arrive by any other path) must not route."""
    await _set_global_flag(db_session, False)
    row = ProviderConfig(
        tenant_id=uuid.UUID(tenant_id),
        provider_type="openai",
        kind=ProviderKindEnum.LLM,
        display_name="gate-test-stale-external",
        base_url="https://api.openai.com/v1",
        enabled=True,
        is_local=False,
        priority=10,
    )
    db_session.add(row)
    await db_session.commit()

    try:
        built = await build_router_for_tenant(db_session, uuid.UUID(tenant_id))
        names = [provider.info().name for provider in built.router.all_providers()]
        assert not any("gate-test-stale-external" in name for name in names), (
            f"an external provider must not be registered while the flag is off; got {names}"
        )
        assert any(
            "external AI is disabled" in failure for failure in built.failures
        ), f"the skip must be visible to the operator; failures={built.failures}"

        # The zero-configuration defaults are untouched by the gate.
        assert names, "the built-in local defaults must still register"
    finally:
        await db_session.delete(row)
        await db_session.commit()
        await _set_global_flag(db_session, False)


async def test_health_check_does_not_call_external_ai_while_flag_is_off(
    client, admin_session, db_session
) -> None:
    await _set_global_flag(db_session, False)
    row = ProviderConfig(
        tenant_id=uuid.UUID(
            client.get("/api/v1/system/tenant", headers=admin_session).json()["id"]
        ),
        provider_type="deepseek",
        kind=ProviderKindEnum.LLM,
        display_name="gate-test-deepseek",
        base_url="https://api.deepseek.com/v1",
        enabled=True,
        is_local=False,
        priority=10,
    )
    db_session.add(row)
    await db_session.commit()

    try:
        response = client.post(
            f"/api/v1/providers/{row.id}/test",
            headers=admin_session,
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["ok"] is False
        assert "external AI is disabled" in body["detail"]
        assert "was not called" in body["detail"]
    finally:
        await db_session.delete(row)
        await db_session.commit()
        await _set_global_flag(db_session, False)
