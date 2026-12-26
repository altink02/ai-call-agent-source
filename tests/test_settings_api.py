"""Settings APIs: Business/Privacy and Channels → WhatsApp (V2 §11).

Honesty contracts under test:
* secrets are write-only — the API never returns a stored token/secret/verify
  value, only a masked projection;
* Save writes configuration only — no message, call or billing side effect is
  even attempted by PUT;
* Test connection is non-mutating and never reports success it did not get from
  Meta (unconfigured → honest failure; unreachable network → honest failure);
* webhook registration reports the real missing prerequisites instead of a fake
  green state;
* the inbound gate is explicit and defaults to legacy-on only when no row exists.
"""

from __future__ import annotations

from typing import Any

import pytest
from app.core.config import settings
from app.models.integration import IntegrationConfig, IntegrationKind
from app.models.tenant import Tenant
from app.services import channel_config
from sqlalchemy import select

_WA_FIELDS = (
    "whatsapp_token",
    "whatsapp_phone_number_id",
    "whatsapp_app_secret",
    "whatsapp_verify_token",
    "whatsapp_graph_version",
    "whatsapp_business_country",
)


@pytest.fixture(autouse=True)
async def restore_whatsapp_settings():
    """The save endpoint overlays process settings — tests must leave them as found."""
    original = {name: getattr(settings, name) for name in _WA_FIELDS}
    yield
    for name, value in original.items():
        setattr(settings, name, value)


async def _cleanup_rows(db: Any) -> None:
    rows = (
        (await db.execute(select(IntegrationConfig).where(
            IntegrationConfig.name == channel_config.WHATSAPP_CONFIG_NAME
        ))).scalars().all()
    )
    for row in rows:
        await db.delete(row)
    await db.commit()


# --------------------------------------------------------------------------------------
# Business & privacy
# --------------------------------------------------------------------------------------


async def test_business_settings_round_trip(
    client: Any, admin_session: dict[str, str], db_session: Any
) -> None:
    response = client.get("/api/v1/settings/business", headers=admin_session)
    assert response.status_code == 200, response.text
    data = response.json()
    assert set(data) >= {
        "timezone",
        "default_locale",
        "recording_enabled",
        "recording_retention_days",
        "transcript_retention_days",
    }
    original_tz = data["timezone"]

    try:
        patched = client.patch(
            "/api/v1/settings/business",
            json={"timezone": "Europe/Berlin"},
            headers=admin_session,
        )
        assert patched.status_code == 200, patched.text
        assert patched.json()["timezone"] == "Europe/Berlin"
    finally:
        client.patch(
            "/api/v1/settings/business",
            json={"timezone": original_tz},
            headers=admin_session,
        )


async def test_business_rejects_unknown_timezone(
    client: Any, admin_session: dict[str, str]
) -> None:
    response = client.patch(
        "/api/v1/settings/business",
        json={"timezone": "Mars/Olympus_Mons"},
        headers=admin_session,
    )
    assert response.status_code == 400, response.text


async def test_recording_retention_zero_is_refused(
    client: Any, admin_session: dict[str, str]
) -> None:
    """0 days would mean 'keep forever' — refused rather than silently invented."""
    response = client.patch(
        "/api/v1/settings/business",
        json={"recording_retention_days": 0},
        headers=admin_session,
    )
    assert response.status_code == 400, response.text


# --------------------------------------------------------------------------------------
# Channels → WhatsApp
# --------------------------------------------------------------------------------------


async def test_whatsapp_channel_reports_unconfigured_honestly(
    client: Any, admin_session: dict[str, str], db_session: Any
) -> None:
    await _cleanup_rows(db_session)
    response = client.get("/api/v1/settings/channels/whatsapp", headers=admin_session)
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["configured"] is False
    assert data["readiness_ok"] is False
    assert data["readiness_detail"], "an unconfigured channel must say what is missing"
    assert data["live_test_state"] == "not_run"
    assert "token" in data and data["token"]["set"] is False


async def test_save_masks_secrets_and_never_echoes_them(
    client: Any, admin_session: dict[str, str], db_session: Any
) -> None:
    await _cleanup_rows(db_session)
    secret_token = "EAAG-not-a-real-token-XYZ12345"
    response = client.put(
        "/api/v1/settings/channels/whatsapp",
        json={
            "phone_number_id": "1234567890",
            "business_country": "DE",
            "graph_version": "v23.0",
            "token": secret_token,
            "app_secret": "topsecret-app-secret-value",
            "verify_token": "my-verify-token",
            "inbound_enabled": False,
            "default_language": "de",
        },
        headers=admin_session,
    )
    assert response.status_code == 200, response.text
    body = response.text
    # Write-only: no secret value may appear anywhere in the response.
    assert secret_token not in body
    assert "topsecret-app-secret-value" not in body
    assert "my-verify-token" not in body

    data = response.json()
    assert data["configured"] is True
    assert data["source"] == "database"
    assert data["token"]["set"] is True and data["token"]["masked"].startswith("••••")
    assert data["inbound_enabled"] is False
    assert data["default_language"] == "de"

    # Still masked on a fresh GET, and readiness reflects the saved row.
    again = client.get("/api/v1/settings/channels/whatsapp", headers=admin_session)
    assert again.status_code == 200
    assert secret_token not in again.text
    assert again.json()["token"]["set"] is True

    # Saving again WITHOUT the secret keeps the stored value (empty = keep).
    keep = client.put(
        "/api/v1/settings/channels/whatsapp",
        json={"phone_number_id": "1234567890"},
        headers=admin_session,
    )
    assert keep.status_code == 200
    assert keep.json()["token"]["set"] is True
    assert secret_token not in keep.text

    await _cleanup_rows(db_session)


async def test_connection_test_never_fakes_success(
    client: Any, admin_session: dict[str, str], db_session: Any
) -> None:
    await _cleanup_rows(db_session)
    # Unconfigured: honest failure with the exact reason.
    response = client.post(
        "/api/v1/settings/channels/whatsapp/test", headers=admin_session
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["ok"] is False
    assert "not configured" in data["detail"]
    assert data["operation"] == "graph_get_phone_number"

    # Configured with dummy credentials: the check must attempt the real Graph GET
    # and report Meta's (or the network's) real answer — never ok=True locally.
    client.put(
        "/api/v1/settings/channels/whatsapp",
        json={"phone_number_id": "999", "business_country": "DE", "token": "dummy"},
        headers=admin_session,
    )
    response = client.post(
        "/api/v1/settings/channels/whatsapp/test", headers=admin_session
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["ok"] is False, "no local condition can verify a Meta account"
    assert data["detail"], "failure must carry the real reason"
    await _cleanup_rows(db_session)


async def test_webhook_registration_reports_missing_prerequisites(
    client: Any, admin_session: dict[str, str], db_session: Any
) -> None:
    await _cleanup_rows(db_session)
    response = client.post(
        "/api/v1/settings/channels/whatsapp/webhook", headers=admin_session
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["ok"] is False
    assert data["state"] == "failed"
    assert "missing" in data["detail"]
    await _cleanup_rows(db_session)


async def test_inbound_gate_defaults_on_without_row_and_honours_flag(
    db_session: Any,
) -> None:
    tenant = (await db_session.execute(select(Tenant).limit(1))).scalars().first()
    assert tenant is not None
    await _cleanup_rows(db_session)
    # No row → legacy behaviour (environment-configured deployments keep working).
    assert await channel_config.inbound_allowed(db_session, tenant.id) is True

    row = IntegrationConfig(
        tenant_id=tenant.id,
        kind=IntegrationKind.MESSAGING,
        name=channel_config.WHATSAPP_CONFIG_NAME,
        provider_type="whatsapp",
        config={"inbound_enabled": False},
        enabled=True,
    )
    db_session.add(row)
    await db_session.commit()
    try:
        assert await channel_config.inbound_allowed(db_session, tenant.id) is False
        row.config = {"inbound_enabled": True}
        await db_session.commit()
        assert await channel_config.inbound_allowed(db_session, tenant.id) is True
    finally:
        await _cleanup_rows(db_session)
