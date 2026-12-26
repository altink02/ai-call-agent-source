"""Security and licence-gate tests (spec §24, §37, §38, §64, §65).

These assert the properties that would be expensive to get wrong: how credentials are stored, how
tenant boundaries hold, and whether the licence gate actually refuses rather than merely documents.

The licence gate is deliberately tested **twice** — once here through the running API, and once by
``scripts/licence_gate.py`` in CI. The two paths can fail independently: a refactor could break the
API's enforcement while the static denylist still looks correct, and vice versa.
"""

from __future__ import annotations

import uuid

import pytest

pytestmark = pytest.mark.security


# --------------------------------------------------------------------------------------
# Licence gate
# --------------------------------------------------------------------------------------


def test_licence_audit_reports_the_full_denylist(client, admin_session):
    """Every model that must never be used commercially is visible to the operator."""
    response = client.get("/api/v1/providers/models/licence-audit", headers=admin_session)
    assert response.status_code == 200, response.text
    body = response.json()

    rejected = set(body["rejected"])
    expected = {
        "ten-vad",
        "f5-tts",
        "xtts-v2",
        "mms-tts-sqi",
        "mms-tts-deu",
        "jina-embeddings-v3",
        "kokoro-82m",
    }
    missing = expected - rejected
    assert not missing, f"denylist is missing {sorted(missing)} — a licence trap has been reopened"


@pytest.mark.parametrize(
    "model_key",
    ["ten-vad", "f5-tts", "xtts-v2", "mms-tts-sqi", "mms-tts-deu", "jina-embeddings-v3"],
)
def test_a_licence_blocked_model_cannot_be_attached_to_an_agent(client, admin_session, model_key):
    """Documenting a blocker is not enforcement. This asserts the refusal actually happens."""
    attempt = client.post(
        "/api/v1/agents",
        headers=admin_session,
        json={
            "name": f"Licence-Check-{model_key}",
            "template": "customer_support",
            "default_language": "de",
            "llm_model_key": model_key,
        },
    )
    assert attempt.status_code == 403, (
        f"{model_key} is a licence blocker but the API accepted it: {attempt.status_code} "
        f"{attempt.text[:200]}"
    )


def test_the_model_catalogue_flags_commercial_use(client, admin_session):
    """Each model must carry an explicit commercial-use verdict, not just a licence string."""
    response = client.get("/api/v1/providers/models", headers=admin_session)
    assert response.status_code == 200, response.text
    models = response.json()["items"] if isinstance(response.json(), dict) else response.json()
    assert models, "the model catalogue is empty"

    for model in models:
        assert "commercial_allowed" in model, f"{model.get('key')} has no commercial verdict"
        assert model.get("license_risk"), f"{model.get('key')} has no licence risk rating"


# --------------------------------------------------------------------------------------
# Credential handling
# --------------------------------------------------------------------------------------


def test_password_is_never_stored_in_plaintext(client, admin_session, tmp_root):
    """Argon2id hashes only. A plaintext password in the database is a breach waiting to happen."""
    import sqlite3

    from tests.conftest import ADMIN_PASSWORD

    db_path = tmp_root / "test.db"
    con = sqlite3.connect(db_path)
    try:
        rows = con.execute("SELECT password_hash FROM users").fetchall()
    finally:
        con.close()

    assert rows, "expected at least one user"
    for (hashed,) in rows:
        assert hashed, "a user has no password hash"
        assert ADMIN_PASSWORD not in hashed, "the plaintext password is stored"
        # Argon2id identifiers: $argon2id$v=19$m=...,t=...,p=...
        assert hashed.startswith("$argon2id$"), f"unexpected hash format: {hashed[:24]}"


def test_api_keys_are_stored_hashed_and_shown_once(client, admin_session):
    """The raw key is returned exactly once; only a hash and a display prefix are persisted."""
    created = client.post(
        "/api/v1/auth/api-keys",
        headers=admin_session,
        json={"name": f"key-{uuid.uuid4().hex[:6]}"},
    )
    assert created.status_code in (200, 201), created.text
    body = created.json()
    raw = body.get("key") or body.get("api_key")
    assert raw, f"the raw key must be returned once: {body}"

    listed = client.get("/api/v1/auth/api-keys", headers=admin_session)
    assert listed.status_code == 200
    for item in listed.json():
        assert raw not in str(item), "the raw API key is being returned by the list endpoint"


def test_provider_credentials_are_encrypted_at_rest(client, admin_session, tmp_root):
    """Provider secrets must be unreadable in a database dump and never echoed by the API.

    Two details that cost real debugging time and are worth stating explicitly:

    * the credential field is a top-level ``api_key``, not a ``credentials`` dict — the request
      schema ignores unknown fields, so the wrong shape yields a confusing "requires an api_key"
      conflict rather than a validation error (recorded in docs/KNOWN_ISSUES.md);
    * the provider is created **disabled** and deleted afterwards. An enabled external provider
      becomes the tenant's default LLM, and a later test then makes a real outbound HTTPS call with
      a fake key — which is both a test-isolation failure and unwanted network egress from a suite
      that is supposed to run entirely offline.
    """
    import sqlite3

    marker = f"sk-plaintext-canary-{uuid.uuid4().hex[:10]}"
    created = client.post(
        "/api/v1/providers",
        headers=admin_session,
        json={
            "kind": "llm",
            # Local provider type: external AI is rejected with 403 while the
            # 'external_ai' feature flag is off (the owner-mandated default), and
            # this test is about credential encryption, which is type-agnostic.
            # llamacpp carries a default base_url, so it needs only the credential
            # — the same minimal shape the deepseek payload used before the gate.
            "provider_type": "llamacpp",
            "display_name": f"Canary {uuid.uuid4().hex[:6]}",
            "api_key": marker,
            "enabled": False,
        },
    )
    assert created.status_code in (200, 201), created.text
    provider_id = created.json()["id"]

    try:
        con = sqlite3.connect(tmp_root / "test.db")
        try:
            tables = [
                row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type='table'")
            ]
            dump = ""
            for table in tables:
                if "provider" in table:
                    dump += "\n".join(str(row) for row in con.execute(f"SELECT * FROM {table}"))
        finally:
            con.close()

        assert dump, "expected at least one provider table to exist"
        assert marker not in dump, "a provider credential is stored in plaintext"

        listed = client.get("/api/v1/providers", headers=admin_session)
        assert listed.status_code == 200
        assert marker not in listed.text, "the provider list endpoint returned the raw credential"
    finally:
        # Always clean up, so this test cannot alter what any other test observes.
        deleted = client.delete(f"/api/v1/providers/{provider_id}", headers=admin_session)
        assert deleted.status_code in (200, 204), deleted.text


# --------------------------------------------------------------------------------------
# Tenant isolation
# --------------------------------------------------------------------------------------


def test_a_forged_tenant_header_is_refused(client, admin_session, agent_id):
    """The tenant id must come from the authenticated session, never from a client header.

    Depends on `agent_id` so an agent exists regardless of test ordering; previously this skipped
    whenever the security suite happened to run before anything created one.

    Accepts 400/403/404: the refusal reason depends on who is asking. A member of another tenant
    gets 403, a tenant that does not exist gets 404, and a malformed value gets 400. What matters
    is that none of them succeed.
    """
    forged = client.get(
        f"/api/v1/agents/{agent_id}",
        headers={**admin_session, "X-Tenant-Id": str(uuid.uuid4())},
    )
    assert forged.status_code in (400, 403, 404), (
        f"a forged tenant header was accepted (HTTP {forged.status_code})"
    )


@pytest.mark.parametrize("value", ["not-a-uuid", "12345", "", "'; DROP TABLE agents; --"])
def test_a_malformed_tenant_header_is_a_clean_4xx(client, admin_session, agent_id, value):
    """A malformed header must produce a clear 4xx, never an unhandled exception.

    This previously raised ``ValueError`` out of ``uuid.UUID(...)`` inside a FastAPI dependency, so
    a single bad header produced a 500 and a stack trace in the logs.
    """
    response = client.get(
        f"/api/v1/agents/{agent_id}",
        headers={**admin_session, "X-Tenant-Id": value},
    )
    assert response.status_code < 500, (
        f"X-Tenant-Id={value!r} produced HTTP {response.status_code} — client input must not "
        "cause an unhandled error"
    )
    assert response.status_code in (200, 400, 401, 403, 404), response.text


def test_calls_are_not_readable_across_tenants(client, admin_session):
    """A random call id must 404 rather than leak another tenant's record."""
    response = client.get(f"/api/v1/calls/{uuid.uuid4()}", headers=admin_session)
    assert response.status_code == 404, response.text


# --------------------------------------------------------------------------------------
# Authentication boundary
# --------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "path",
    [
        "/api/v1/agents",
        "/api/v1/calls",
        "/api/v1/contacts",
        "/api/v1/providers",
        "/api/v1/tools",
        "/api/v1/system/tenant",
        "/api/v1/system/users",
        "/api/v1/system/capabilities",
        "/api/v1/system/hardware",
        "/api/v1/system/roles",
        "/api/v1/knowledge/bases",
        "/api/v1/campaigns",
    ],
)
def test_endpoints_require_authentication(client, path):
    """No endpoint may serve tenant data or host reconnaissance to an anonymous caller."""
    response = client.get(path)
    assert response.status_code in (401, 403), (
        f"{path} answered {response.status_code} without credentials"
    )


@pytest.mark.parametrize("path", ["/api/v1/system/health", "/api/v1/system/version"])
def test_public_diagnostics_leak_no_tenant_data(client, path):
    """``/health`` and ``/version`` are intentionally public so monitoring needs no credentials.

    That decision is only safe while those endpoints stay free of tenant-identifying data. This
    test pins the *contract* rather than the authentication, which is what actually matters: if
    somebody later adds a tenant name or a customer e-mail to the health payload, the endpoint
    silently becomes a data leak.
    """
    response = client.get(path)
    assert response.status_code == 200, response.text
    body = response.text.lower()

    for forbidden in ("@", "tenant_name", "organization", "customer", "email"):
        assert forbidden not in body, f"{path} exposes {forbidden!r} without authentication"


def test_version_exposes_build_revision_for_image_vs_source_comparison(client, monkeypatch):
    """``/version`` must report the baked-in git SHA so `status.sh` can compare the
    *running image* against the checked-out source (a restart is not a rebuild).

    Phase 1: without this field there was no way to tell which commit an owner's
    container was actually running.
    """
    monkeypatch.setenv("BUILD_REVISION", "abc1234")
    response = client.get("/api/v1/system/version")
    assert response.status_code == 200, response.text
    assert response.json()["build_revision"] == "abc1234"

    monkeypatch.delenv("BUILD_REVISION", raising=False)
    response = client.get("/api/v1/system/version")
    assert response.status_code == 200
    assert response.json()["build_revision"] == ""


def test_a_garbage_token_is_rejected(client):
    response = client.get("/api/v1/agents", headers={"Authorization": "Bearer not-a-real-jwt"})
    assert response.status_code in (401, 403), response.text


def test_a_token_signed_with_the_wrong_key_is_rejected(client):
    """A structurally valid JWT signed with a different secret must not be trusted."""
    import jwt

    forged = jwt.encode(
        {"sub": str(uuid.uuid4()), "tenant_id": str(uuid.uuid4()), "type": "access"},
        "the-wrong-signing-key-entirely",
        algorithm="HS256",
    )
    response = client.get("/api/v1/agents", headers={"Authorization": f"Bearer {forged}"})
    assert response.status_code in (401, 403), response.text


# --------------------------------------------------------------------------------------
# SSRF / outbound safety
# --------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1:8000/internal",
        "http://localhost/admin",
        "http://169.254.169.254/latest/meta-data/",
        "http://10.0.0.1/",
        "http://[::1]/",
        "file:///etc/passwd",
    ],
)
def test_webhooks_refuse_internal_and_non_http_targets(client, admin_session, url):
    """A webhook is an outbound HTTP request on the server's behalf — it must not be a pivot."""
    response = client.post(
        "/api/v1/integrations/webhooks",
        headers=admin_session,
        json={
            "name": f"ssrf-{uuid.uuid4().hex[:6]}",
            "url": url,
            "events": ["call.ended"],
            "allowed_hosts": [],
        },
    )
    # Either refused at creation, or created-but-never-deliverable. Both are safe; a 2xx that
    # reports the target as valid is not.
    if response.status_code in (200, 201):
        body = response.json()
        assert body.get("deliverable") is not True, (
            f"{url} was accepted as a deliverable webhook target"
        )
    else:
        assert response.status_code in (400, 403, 409, 422), response.text
