"""V2 findings B + C — the actual inbound flow and action-effect evidence.

save -> restart -> correctly signed synthetic event -> the correct
organisation / number / agent is resolved. No real message or call is sent:
the event is a locally signed synthetic payload and the only external call
anywhere in this file (webhook registration) is expected to fail honestly
from this sandbox's network.

Evidence rules pinned here:
* ``verified`` is set ONLY by a real verify-token challenge match;
* a failed registration does not stick — a later successful challenge
  overwrites it (not permanently stuck), and registration alone never
  marks verified (not prematurely verified);
* inbound gating is explicit (disabled -> acknowledged and ignored).
"""

from __future__ import annotations

import hashlib
import hmac
import json
import uuid
from typing import Any

import pytest
from app.core.config import settings
from app.models.agent import Agent
from app.models.integration import IntegrationConfig
from app.models.telephony import PhoneNumber
from app.services import channel_config
from sqlalchemy import delete, select

_WA_FIELDS = (
    "whatsapp_token",
    "whatsapp_phone_number_id",
    "whatsapp_app_secret",
    "whatsapp_verify_token",
    "whatsapp_graph_version",
    "whatsapp_business_country",
)

PID = "PID-FLOW-1"
APP_SECRET = "flow-app-secret-abc"
VERIFY_TOKEN = "flow-verify-token-xyz"


@pytest.fixture(autouse=True)
async def restore_whatsapp_settings():
    original = {name: getattr(settings, name) for name in _WA_FIELDS}
    yield
    for name, value in original.items():
        setattr(settings, name, value)


async def _cleanup(db: Any) -> None:
    await db.execute(
        delete(IntegrationConfig).where(
            IntegrationConfig.name == channel_config.WHATSAPP_CONFIG_NAME
        )
    )
    await db.execute(delete(PhoneNumber).where(PhoneNumber.wa_phone_number_id.in_([PID, "PID-X-OWNED"])))
    await db.commit()


def _sign(secret: str, raw: bytes) -> str:
    digest = hmac.new(secret.encode("utf-8"), raw, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def _event_payload(phone_id: str, event: str = "status", status: str = "RINGING") -> bytes:
    return json.dumps(
        {
            "entry": [
                {
                    "changes": [
                        {
                            "value": {
                                "messaging_product": "whatsapp",
                                "metadata": {"phone_number_id": phone_id},
                                "calls": [
                                    {
                                        "id": f"wcid-{uuid.uuid4().hex[:10]}",
                                        "event": event,
                                        "status": status,
                                        "biz_opaque_callback_data": str(uuid.uuid4()),
                                    }
                                ],
                            }
                        }
                    ]
                }
            ]
        }
    ).encode("utf-8")


async def test_save_restart_signed_event_resolves_correct_tenant(
    client: Any,
    admin_session: dict[str, str],
    db_session: Any,
    tenant_id: str,
    agent_id: str,
) -> None:
    await _cleanup(db_session)

    # ---------------------------------------------------------------- save (B)
    save = client.put(
        "/api/v1/settings/channels/whatsapp",
        json={
            "phone_number_id": PID,
            "display_phone_number": "+4915112345678",
            "token": "flow-token",
            "app_secret": APP_SECRET,
            "verify_token": VERIFY_TOKEN,
            "business_country": "DE",
            "graph_version": "v23.0",
            "assigned_agent_id": agent_id,
            "default_language": "de",
            "inbound_enabled": True,
        },
        headers=admin_session,
    )
    assert save.status_code == 200, save.text
    view = save.json()
    assert view["mapping_state"] == "mapped", view["mapping_hint"]
    assert view["assigned_agent_id"] == agent_id

    # The strict inbound mapping exists with ownership + agent binding.
    mapping = (
        (
            await db_session.execute(
                select(PhoneNumber).where(PhoneNumber.wa_phone_number_id == PID)
            )
        )
        .scalars()
        .first()
    )
    assert mapping is not None, "saving the channel must establish the inbound mapping"
    assert str(mapping.tenant_id) == str(tenant_id)
    assert str(mapping.default_agent_id) == str(agent_id)

    # ---------------------------------------------------------------- restart
    settings.whatsapp_phone_number_id = ""
    settings.whatsapp_app_secret = ""
    applied = await channel_config.overlay_whatsapp_settings(db_session)
    assert applied is True
    assert settings.whatsapp_phone_number_id == PID
    assert settings.whatsapp_app_secret == APP_SECRET

    # ------------------------------------- signed synthetic event (no real call)
    raw = _event_payload(PID)
    signed = client.post(
        "/api/v1/whatsapp/webhook",
        content=raw,
        headers={
            "content-type": "application/json",
            "x-hub-signature-256": _sign(APP_SECRET, raw),
        },
    )
    assert signed.status_code == 200, signed.text
    body = signed.json()
    assert body["ok"] is True
    assert body["unmapped"] == 0, "mapped phone id must resolve to its organisation"
    assert body["calls"] == 1, "the event was handled for the resolved tenant"

    # Wrong signature is refused before any handling.
    bad = client.post(
        "/api/v1/whatsapp/webhook",
        content=raw,
        headers={
            "content-type": "application/json",
            "x-hub-signature-256": _sign("not-the-secret", raw),
        },
    )
    assert bad.status_code == 401

    # Inbound disabled: acknowledged, ignored, never acted on (explicit gate).
    disable = client.put(
        "/api/v1/settings/channels/whatsapp",
        json={"inbound_enabled": False},
        headers=admin_session,
    )
    assert disable.status_code == 200, disable.text
    gated = client.post(
        "/api/v1/whatsapp/webhook",
        content=raw,
        headers={
            "content-type": "application/json",
            "x-hub-signature-256": _sign(APP_SECRET, raw),
        },
    )
    assert gated.status_code == 200
    gated_body = gated.json()
    assert gated_body["calls"] == 0
    assert gated_body["unmapped"] >= 1, "disabled inbound must not be handled"

    await _cleanup(db_session)


async def test_assigned_agent_must_belong_to_this_organisation(
    client: Any,
    admin_session: dict[str, str],
    db_session: Any,
) -> None:
    await _cleanup(db_session)
    foreign_agent = Agent(
        tenant_id=(await _foreign_tenant(db_session)),
        name="Foreign agent for channel test",
    )
    db_session.add(foreign_agent)
    await db_session.flush()
    foreign_agent_id = foreign_agent.id
    await db_session.commit()

    try:
        response = client.put(
            "/api/v1/settings/channels/whatsapp",
            json={
                "phone_number_id": PID,
                "display_phone_number": "+4915111111111",
                "assigned_agent_id": str(foreign_agent_id),
                "token": "t",
            },
            headers=admin_session,
        )
        assert response.status_code == 400, response.text
        assert "not found in this organisation" in response.json()["error"]["message"]
    finally:
        await db_session.execute(delete(Agent).where(Agent.id == foreign_agent_id))
        await db_session.commit()
        await _cleanup(db_session)


async def _foreign_tenant(db: Any) -> uuid.UUID:
    import uuid as _uuid

    from app.models.tenant import Tenant

    tenant = Tenant(
        name="Flow foreign",
        slug=f"flow-foreign-{_uuid.uuid4().hex[:8]}",
        default_locale="en",
        timezone="Europe/Belgrade",
    )
    db.add(tenant)
    await db.flush()
    return tenant.id


async def test_webhook_status_evidence_not_stuck_not_premature(
    client: Any,
    admin_session: dict[str, str],
    db_session: Any,
) -> None:
    await _cleanup(db_session)
    save = client.put(
        "/api/v1/settings/channels/whatsapp",
        json={
            "phone_number_id": PID,
            "display_phone_number": "+4915112345678",
            "token": "flow-token",
            "app_secret": APP_SECRET,
            "verify_token": VERIFY_TOKEN,
            "meta_app_id": "1234567890",
            "callback_url": "https://example.invalid/webhook",
        },
        headers=admin_session,
    )
    assert save.status_code == 200, save.text
    assert save.json()["webhook_state"] == "not_registered"

    # Registration is an EXTERNAL change; from this sandbox it must fail
    # honestly (network) — never silently "verified".
    reg = client.post("/api/v1/settings/channels/whatsapp/webhook", headers=admin_session)
    assert reg.status_code == 200, reg.text
    reg_body = reg.json()
    state_after_reg = reg_body["state"]
    assert state_after_reg in ("awaiting_verification", "failed"), reg_body
    if reg_body["ok"] is False:
        assert reg_body["detail"], "a failed registration must carry Meta's real reason"

    # A failed registration must not be permanently stuck: a real verify-token
    # challenge proves control and moves the state to verified with evidence.
    challenge = client.get(
        "/api/v1/whatsapp/webhook",
        params={
            "hub.mode": "subscribe",
            "hub.verify_token": VERIFY_TOKEN,
            "hub.challenge": "challenge-987",
        },
    )
    assert challenge.status_code == 200, challenge.text
    assert challenge.text == "challenge-987"

    row = await channel_config.get_row(
        db_session,
        uuid.UUID(
            str(
                
                    (await db_session.execute(select(IntegrationConfig).limit(1)))
                    .scalars()
                    .first()
                    .tenant_id
                
            )
        ),
    )
    assert row is not None
    cfg = row.config or {}
    assert cfg.get("webhook_state") == "verified", "a real challenge must record verified"
    assert "verify token" in str(cfg.get("webhook_detail", ""))

    # Registration alone NEVER sets verified (checked before the challenge):
    # if registration had returned awaiting/failed above, verified came only
    # from the challenge. A wrong token must not degrade or upgrade state.
    wrong = client.get(
        "/api/v1/whatsapp/webhook",
        params={
            "hub.mode": "subscribe",
            "hub.verify_token": "wrong-token",
            "hub.challenge": "x",
        },
    )
    assert wrong.status_code == 403
    await db_session.refresh(row)
    assert (row.config or {}).get("webhook_state") == "verified"

    await _cleanup(db_session)
