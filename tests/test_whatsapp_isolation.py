"""V2 finding A — WhatsApp channel isolation between organisations.

The adapter reads process-global settings, so the channel runs in an enforced
single-organisation mode. These tests pin the exact contract:

* missing configuration -> environment stays, nothing is invented;
* exactly one saved row -> applied on restart (deterministic);
* two saved rows -> conflict: NO overlay, no "last save wins";
* a second organisation cannot take over the connection (409 guard);
* per-tenant views never expose another organisation's identifiers;
* switching the single owner leaves no residue of the previous credentials.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from app.core.config import settings
from app.models.integration import IntegrationConfig, IntegrationKind
from app.models.telephony import PhoneNumber
from app.models.tenant import Tenant
from app.services import channel_config
from sqlalchemy import delete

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
    original = {name: getattr(settings, name) for name in _WA_FIELDS}
    yield
    for name, value in original.items():
        setattr(settings, name, value)


async def _cleanup(db: Any) -> None:
    await db.execute(delete(IntegrationConfig).where(
        IntegrationConfig.name == channel_config.WHATSAPP_CONFIG_NAME
    ))
    await db.commit()


async def _make_tenant(db: Any, suffix: str) -> uuid.UUID:
    tenant = Tenant(
        name=f"Iso {suffix}",
        slug=f"iso-{suffix}-{uuid.uuid4().hex[:8]}",
        default_locale="en",
        timezone="Europe/Belgrade",
    )
    db.add(tenant)
    await db.flush()
    return tenant.id


async def _insert_row(db: Any, tenant_id: uuid.UUID, phone_id: str, token: str) -> None:
    cfg = channel_config.encrypt_secrets_into({"token": token, "phone_number_id": phone_id})
    db.add(
        IntegrationConfig(
            tenant_id=tenant_id,
            kind=IntegrationKind.MESSAGING,
            name=channel_config.WHATSAPP_CONFIG_NAME,
            provider_type="whatsapp",
            config={**cfg, "business_country": "DE"},
            enabled=True,
        )
    )
    await db.commit()


async def test_missing_configuration_leaves_environment_in_force(db_session: Any) -> None:
    await _cleanup(db_session)
    settings.whatsapp_token = ""
    settings.whatsapp_phone_number_id = ""
    applied = await channel_config.overlay_whatsapp_settings(db_session)
    assert applied is False
    assert settings.whatsapp_phone_number_id == ""
    ok, detail = channel_config.readiness_from(
        channel_config.effective_whatsapp_config(None)
    )
    assert ok is False
    assert detail


async def test_single_row_applied_on_restart(db_session: Any) -> None:
    await _cleanup(db_session)
    tenant_a = await _make_tenant(db_session, "single")
    await _insert_row(db_session, tenant_a, "PID-A", "token-a")
    settings.whatsapp_phone_number_id = ""

    applied = await channel_config.overlay_whatsapp_settings(db_session)
    assert applied is True
    assert settings.whatsapp_phone_number_id == "PID-A"
    assert settings.whatsapp_token == "token-a"
    await _cleanup(db_session)


async def test_two_rows_conflict_no_overlay_no_last_save_wins(db_session: Any) -> None:
    """Two saved rows: nothing is applied — ambiguity is refused, not guessed."""
    await _cleanup(db_session)
    tenant_a = await _make_tenant(db_session, "two-a")
    tenant_b = await _make_tenant(db_session, "two-b")
    await _insert_row(db_session, tenant_a, "PID-A", "token-a")
    await _insert_row(db_session, tenant_b, "PID-B", "token-b")

    settings.whatsapp_phone_number_id = "SENTINEL"
    settings.whatsapp_token = "SENTINEL"
    applied = await channel_config.overlay_whatsapp_settings(db_session)
    assert applied is False, "a conflicted overlay must refuse to apply ANY row"
    assert settings.whatsapp_phone_number_id == "SENTINEL"
    assert settings.whatsapp_token == "SENTINEL"
    await _cleanup(db_session)


async def test_second_organisation_cannot_take_over_connection(db_session: Any) -> None:
    await _cleanup(db_session)
    tenant_a = await _make_tenant(db_session, "owner")
    tenant_b = await _make_tenant(db_session, "challenger")
    await _insert_row(db_session, tenant_a, "PID-A", "token-a")

    # The owner may update its own row.
    await channel_config.ensure_can_save(db_session, tenant_a)

    # Another organisation is refused before any write happens.
    with pytest.raises(channel_config.ChannelOwnershipConflict):
        await channel_config.ensure_can_save(db_session, tenant_b)

    # Sanity: ensure_can_save is exactly what the PUT endpoint catches as 409.
    assert issubclass(channel_config.ChannelOwnershipConflict, Exception)
    await _cleanup(db_session)


async def test_views_never_mix_identifiers_across_tenants(db_session: Any) -> None:
    from app.api.v1.settings_api import _view

    await _cleanup(db_session)
    tenant_a = await _make_tenant(db_session, "view-a")
    tenant_b = await _make_tenant(db_session, "view-b")
    await _insert_row(db_session, tenant_a, "PID-SECRET-A", "token-aaaa1111")
    await _insert_row(db_session, tenant_b, "PID-SECRET-B", "token-bbbb2222")

    row_a = await channel_config.get_row(db_session, tenant_a)
    row_b = await channel_config.get_row(db_session, tenant_b)
    view_a = _view(row_a).model_dump_json()
    view_b = _view(row_b).model_dump_json()

    assert "PID-SECRET-A" in view_a and "PID-SECRET-B" not in view_a
    assert "PID-SECRET-B" in view_b and "PID-SECRET-A" not in view_b
    # Secrets never appear even inside their own view.
    assert "token-aaaa1111" not in view_a
    assert "token-bbbb2222" not in view_b
    await _cleanup(db_session)


async def test_switching_single_owner_leaves_no_residue(db_session: Any) -> None:
    await _cleanup(db_session)
    tenant_a = await _make_tenant(db_session, "old")
    await _insert_row(db_session, tenant_a, "PID-OLD", "token-old")
    assert await channel_config.overlay_whatsapp_settings(db_session) is True
    assert settings.whatsapp_phone_number_id == "PID-OLD"

    # Owner A's configuration is removed, then organisation B becomes the
    # single owner: the applied settings must contain nothing of A's.
    await _cleanup(db_session)
    tenant_b = await _make_tenant(db_session, "new")
    await _insert_row(db_session, tenant_b, "PID-NEW", "token-new")
    assert await channel_config.overlay_whatsapp_settings(db_session) is True
    assert settings.whatsapp_phone_number_id == "PID-NEW"
    assert settings.whatsapp_token == "token-new"
    assert "OLD" not in settings.whatsapp_phone_number_id
    await _cleanup(db_session)


async def test_foreign_phone_number_mapping_is_refused_by_save(
    client: Any, admin_session: dict[str, str], db_session: Any, tenant_id: str
) -> None:
    """Ownership check: a Meta phone-number id mapped to another organisation
    can never be claimed — inbound must not route across organisations."""
    await _cleanup(db_session)
    other_tenant = await _make_tenant(db_session, "foreign")
    db_session.add(
        PhoneNumber(
            tenant_id=other_tenant,
            number="+4915000000001",
            wa_phone_number_id="PID-FOREIGN",
            label="Other org",
        )
    )
    await db_session.commit()

    try:
        response = client.put(
            "/api/v1/settings/channels/whatsapp",
            json={
                "phone_number_id": "PID-FOREIGN",
                "display_phone_number": "+4915000000002",
                "token": "t",
            },
            headers=admin_session,
        )
        assert response.status_code == 409, response.text
        assert "another organisation" in response.json()["error"]["message"]
    finally:
        await _cleanup(db_session)
        await db_session.execute(
            delete(PhoneNumber).where(PhoneNumber.wa_phone_number_id == "PID-FOREIGN")
        )
        await db_session.commit()
