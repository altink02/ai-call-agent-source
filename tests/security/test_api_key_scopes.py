"""API-key scopes must be enforced, not merely stored.

Phase-1 regression target "API-key scopes" (project contract): the ``api_keys``
table has a ``scopes`` column, ``POST /auth/api-keys`` accepts and persists it, and
the response echoes it back — but ``Principal.can()`` ignored it entirely, so a key
created with ``scopes: ["contact:read"]`` silently received the full ADMIN
permission set. The API was advertising restrictions it did not enforce.

Behaviour pinned here:

* a key WITH non-empty scopes may only exercise permissions those scopes grant;
* a key WITHOUT scopes (empty list — every key created before this fix) keeps the
  historical tenant-role behaviour, so existing installations do not break;
* scope wildcards follow the same ``prefix:*`` rule as role permissions.
"""

from __future__ import annotations

import uuid


def _create_key(client, admin_session, scopes: list[str] | None) -> str:
    payload: dict = {"name": f"scope-key-{uuid.uuid4().hex[:6]}"}
    if scopes is not None:
        payload["scopes"] = scopes
    created = client.post("/api/v1/auth/api-keys", headers=admin_session, json=payload)
    assert created.status_code in (200, 201), created.text
    body = created.json()
    raw = body.get("key") or body.get("api_key")
    assert raw, f"raw key must be returned once: {body}"
    return raw


def test_a_scoped_key_is_refused_outside_its_scopes(client, admin_session):
    """A key scoped to contact reads must not list agents (an ADMIN permission)."""
    raw = _create_key(client, admin_session, ["contact:read"])

    allowed = client.get("/api/v1/contacts", headers={"X-API-Key": raw})
    assert allowed.status_code == 200, (
        f"a contact:read-scoped key could not read contacts: {allowed.status_code} {allowed.text}"
    )

    refused = client.get("/api/v1/agents", headers={"X-API-Key": raw})
    assert refused.status_code in (401, 403), (
        "a contact:read-scoped key listed agents — scopes are not enforced "
        f"({refused.status_code})"
    )


def test_a_scoped_key_keeps_wildcard_scope_semantics(client, admin_session):
    """``contact:*`` grants every contact permission and nothing beyond it."""
    raw = _create_key(client, admin_session, ["contact:*"])

    assert client.get("/api/v1/contacts", headers={"X-API-Key": raw}).status_code == 200
    assert client.get("/api/v1/agents", headers={"X-API-Key": raw}).status_code in (401, 403)


def test_a_key_without_scopes_keeps_full_tenant_role_access(client, admin_session):
    """Backward compatibility: empty scopes = pre-enforcement behaviour (tenant role)."""
    raw = _create_key(client, admin_session, [])

    assert client.get("/api/v1/contacts", headers={"X-API-Key": raw}).status_code == 200
    assert client.get("/api/v1/agents", headers={"X-API-Key": raw}).status_code == 200
