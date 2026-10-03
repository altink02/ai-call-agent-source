"""Shared pytest fixtures.

The suite runs against a **real** SQLite database in a temporary directory and a **real** FastAPI
application. Nothing is mocked at the HTTP layer, because the failures worth catching live in the
seams between the router, the dependency layer and the ORM — and a mocked client would hide them.

Environment is set before ``app.main`` is imported, so the settings object picks up the test
database rather than the developer's ``.env``.
"""

from __future__ import annotations

import os
import tempfile
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

# --------------------------------------------------------------------------------------
# Environment must be configured before any app import.
# --------------------------------------------------------------------------------------

_TMP_DIR = Path(tempfile.mkdtemp(prefix="aca-tests-"))
_DB_PATH = _TMP_DIR / "test.db"

os.environ.update(
    {
        "DATABASE_URL": f"sqlite+aiosqlite:///{_DB_PATH.as_posix()}",
        "SECRET_KEY": "test-secret-key-0123456789abcdef0123456789abcdef",
        "SECRETS_ENCRYPTION_KEY": "dGVzdC1mZXJuZXQta2V5LXBsYWNlaG9sZGVyLTAwMDA=",
        "ENVIRONMENT": "test",
        "DEVELOPMENT_MODE": "true",
        "COMMERCIAL_MODE": "false",
        "DEPLOY_PROFILE": "dev-lite",
        "LOG_JSON": "false",
        "LOG_LEVEL": "WARNING",
        "STORAGE_LOCAL_ROOT": str(_TMP_DIR / "storage"),
        "MODEL_DIR": str(_TMP_DIR / "models"),
        "LIVEKIT_ENABLED": "false",
        "SIP_ENABLED": "false",
    }
)


@pytest.fixture(scope="session")
def tmp_root() -> Path:
    return _TMP_DIR


@pytest.fixture(scope="session")
def app():
    from app.main import create_app

    return create_app()


@pytest.fixture(scope="session")
def client(app) -> Iterator[Any]:
    """A TestClient with the lifespan run once for the whole session."""
    from fastapi.testclient import TestClient

    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
async def db_session(client):
    """A direct database session against the same test database the API uses.

    Needed by tests that exercise the background worker and the queue mechanics, which have no HTTP
    surface. Uses the application's own session factory so the tests see exactly what production
    sees — including the ``UTCDateTime`` coercion that a hand-rolled connection would bypass.

    Depends on ``client`` deliberately: the schema is created by the application's lifespan, so
    without that dependency these tests would run against an empty database and fail with
    "no such table" rather than testing anything.
    """
    from app.db.session import session_scope

    async with session_scope() as session:
        yield session


# --------------------------------------------------------------------------------------
# Authentication
# --------------------------------------------------------------------------------------

# .local is a reserved TLD and email-validator rejects it; use a real-looking test domain.
ADMIN_EMAIL = "admin@testfirma.example"
# Must not contain the email local-part; the strength check rejects that.
ADMIN_PASSWORD = "Xk9-Fernweh-Bergen-2026!"
TENANT_NAME = "Testfirma GmbH"
TENANT_SLUG = "testfirma"


@pytest.fixture(scope="session")
def admin_session(client) -> dict[str, str]:
    """Create the first administrator and return auth headers for the tenant."""
    status = client.get("/api/v1/auth/setup-status")
    assert status.status_code == 200, status.text
    if status.json().get("needs_setup", True):
        response = client.post(
            "/api/v1/auth/setup",
            json={
                "email": ADMIN_EMAIL,
                "password": ADMIN_PASSWORD,
                "full_name": "Test Admin",
                "organization_name": TENANT_NAME,
                "organization_slug": TENANT_SLUG,
                "country_code": "DE",
            },
        )
        assert response.status_code in (200, 201), response.text
        payload = response.json()
        token = payload["access_token"]
    else:
        response = client.post(
            "/api/v1/auth/login", json={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD}
        )
        assert response.status_code == 200, response.text
        payload = response.json()
        token = payload["access_token"]

    assert token, f"no access token in {payload}"
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture(scope="session")
def tenant_id(client, admin_session) -> str:
    response = client.get("/api/v1/system/tenant", headers=admin_session)
    assert response.status_code == 200, response.text
    return response.json()["id"]


@pytest.fixture(scope="session")
def agent_id(client, admin_session) -> str:
    """A published agent, usable by call, evaluation and tool tests."""
    created = client.post(
        "/api/v1/agents",
        headers=admin_session,
        json={
            "name": f"Testagent {uuid.uuid4().hex[:6]}",
            "template": "customer_support",
            "default_language": "de",
            "supported_languages": ["de", "sq", "en"],
        },
    )
    assert created.status_code in (200, 201), created.text
    identifier = created.json()["id"]

    published = client.post(
        f"/api/v1/agents/{identifier}/publish",
        headers=admin_session,
        json={"label": "test", "changelog": "created by the test suite"},
    )
    assert published.status_code == 200, published.text
    return identifier


# --------------------------------------------------------------------------------------
# A second tenant, for isolation testing
# --------------------------------------------------------------------------------------

SECOND_TENANT_PASSWORD = "Qw7-Marmorklippe-Sonnen-2026!"
SECOND_TENANT_EMAIL = "owner@zweitfirma.example"


@pytest.fixture(scope="session")
def second_tenant(client, admin_session) -> dict[str, Any]:
    """A second organisation with its own owner session.

    Built through the **real onboarding flow** rather than by inserting rows: the platform operator
    creates the tenant, the owner accepts the invite, and the session comes back from the accept
    call. That is the path a second customer actually takes, so if multi-tenancy is broken at the
    invite step these tests fail for the right reason.

    Inserting the rows directly would also have worked and would have been faster, but it would
    test a code path that does not exist in production.
    """
    slug = f"zweitfirma-{uuid.uuid4().hex[:6]}"

    created = client.post(
        "/api/v1/system/superadmin/tenants",
        headers=admin_session,
        json={
            "name": "Zweitfirma GmbH",
            "slug": slug,
            "owner_email": SECOND_TENANT_EMAIL,
            "owner_full_name": "Zweit Owner",
            "country_code": "AT",
        },
    )
    assert created.status_code == 201, f"tenant onboarding failed: {created.text}"
    body = created.json()

    # `accept_url` is `/accept-invite?token=<raw>`. The raw token is returned exactly once and is
    # never stored (only its hash is), so it has to be captured here.
    accept_url = body["accept_url"]
    assert "token=" in accept_url, accept_url
    invite_token = accept_url.split("token=", 1)[1]

    accepted = client.post(
        "/api/v1/auth/invites/accept",
        json={
            "token": invite_token,
            "password": SECOND_TENANT_PASSWORD,
            "full_name": "Zweit Owner",
        },
    )
    assert accepted.status_code == 200, f"invite acceptance failed: {accepted.text}"
    token = accepted.json()["access_token"]
    tenant_id_value = accepted.json()["tenant_id"]

    return {
        "headers": {"Authorization": f"Bearer {token}"},
        "tenant_id": tenant_id_value,
        "email": SECOND_TENANT_EMAIL,
        "slug": slug,
    }


@pytest.fixture(scope="session")
def second_tenant_agent(client, second_tenant) -> str:
    """A published agent owned by the second tenant."""
    created = client.post(
        "/api/v1/agents",
        headers=second_tenant["headers"],
        json={
            "name": f"Zweitagent {uuid.uuid4().hex[:6]}",
            "template": "customer_support",
            "default_language": "de",
        },
    )
    assert created.status_code in (200, 201), created.text
    identifier = created.json()["id"]

    published = client.post(
        f"/api/v1/agents/{identifier}/publish",
        headers=second_tenant["headers"],
        json={"label": "test", "changelog": "second tenant"},
    )
    assert published.status_code == 200, published.text
    return identifier
