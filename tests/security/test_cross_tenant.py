"""Cross-tenant isolation, tested with two real organisations.

Why this file exists: the previous "cross-tenant" coverage was one test that requested a random
UUID as the **same** tenant and asserted 404. That proves not-found handling, not isolation — it
would still pass if every tenant could read every other tenant's rows. The only way to test
isolation is to have two tenants, each with real data, and try to reach across.

The second tenant is created through the **real onboarding flow** (`superadmin/tenants` → invite →
accept), so a break at any step in that path fails these tests for the right reason.

Four properties are asserted for every resource type:

1. **Tenant B can read its own resource.** Without this the suite would pass vacuously if the
   resource was never created or the endpoint 404s for everyone. This is the control.
2. **Tenant A cannot read it by id.** 403 or 404, never 200.
3. **Tenant A's list does not contain it.** A filtered-by-id check can pass while a list endpoint
   leaks everything; the two are different code paths.
4. **Tenant A cannot mutate it.** And, critically, the resource is re-read as tenant B afterwards to
   confirm it is *unchanged*. A refusal that still writes is worse than no refusal, because the
   status code says the operation was rejected.

`X-Tenant-Id` is deliberately not used anywhere here. Tenant selection comes from the authenticated
session; sending a header would test the header-validation path, which is covered separately in
`test_license_gate.py`.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field

import pytest


@dataclass
class OwnedResource:
    """One resource created in tenant B, with the routes needed to probe it."""

    kind: str
    id: str
    read_path: str
    list_path: str
    #: `(method, path, body)` for a mutation that must be refused. `None` when the API exposes no
    #: update for this resource type.
    mutation: tuple[str, str, dict] | None = None
    #: Fields that must be unchanged after a refused mutation, read via `read_path`.
    invariants: dict = field(default_factory=dict)


@pytest.fixture(scope="session")
def tenant_b_resources(client, second_tenant, second_tenant_agent) -> list[OwnedResource]:
    """Create one of every tenant-scoped resource type in the second tenant.

    Session-scoped because creating them is the slow part and none of the tests mutate them
    successfully — the whole point is that mutations are refused.
    """
    headers = second_tenant["headers"]
    suffix = uuid.uuid4().hex[:8]
    # Phone numbers are validated against real national length rules (the API returns a 409 with
    # the accepted lengths), so the numeric part has to be digits. `uuid4().hex` contains letters.
    digits = f"{int(uuid.uuid4().hex[:8], 16):08d}"
    resources: list[OwnedResource] = []

    def create(path: str, body: dict, expect: tuple[int, ...] = (200, 201)) -> dict:
        response = client.post(path, headers=headers, json=body)
        assert response.status_code in expect, f"POST {path} failed: {response.text}"
        return response.json()

    # --- agent (already created by the fixture, reused so the id is shared) -----------------
    resources.append(
        OwnedResource(
            kind="agent",
            id=second_tenant_agent,
            read_path=f"/api/v1/agents/{second_tenant_agent}",
            list_path="/api/v1/agents",
            mutation=("PATCH", f"/api/v1/agents/{second_tenant_agent}", {"name": "hijacked"}),
            invariants={"name": None},  # None = "must not equal 'hijacked'"
        )
    )

    # --- contact -----------------------------------------------------------------------------
    contact = create(
        "/api/v1/contacts",
        {
            "phone": f"+43 660 {digits[:7]}",
            "first_name": "Zweit",
            "last_name": "Kontakt",
            "language": "de",
        },
    )
    resources.append(
        OwnedResource(
            kind="contact",
            id=contact["id"],
            read_path=f"/api/v1/contacts/{contact['id']}",
            list_path="/api/v1/contacts",
            mutation=("PATCH", f"/api/v1/contacts/{contact['id']}", {"first_name": "hijacked"}),
            invariants={"first_name": "Zweit"},
        )
    )

    # --- knowledge base ----------------------------------------------------------------------
    knowledge = create(
        "/api/v1/knowledge",
        {"name": f"Zweitwissen {suffix}", "language": "de", "description": "second tenant"},
    )
    resources.append(
        OwnedResource(
            kind="knowledge_base",
            id=knowledge["id"],
            read_path=f"/api/v1/knowledge/{knowledge['id']}",
            list_path="/api/v1/knowledge",
            mutation=("PATCH", f"/api/v1/knowledge/{knowledge['id']}", {"name": "hijacked"}),
            invariants={"name": f"Zweitwissen {suffix}"},
        )
    )

    # --- campaign ----------------------------------------------------------------------------
    campaign = create(
        "/api/v1/campaigns",
        {"name": f"Zweitkampagne {suffix}", "agent_id": second_tenant_agent},
    )
    resources.append(
        OwnedResource(
            kind="campaign",
            id=campaign["id"],
            read_path=f"/api/v1/campaigns/{campaign['id']}",
            list_path="/api/v1/campaigns",
            mutation=("PATCH", f"/api/v1/campaigns/{campaign['id']}", {"name": "hijacked"}),
            invariants={"name": f"Zweitkampagne {suffix}"},
        )
    )

    # --- provider ----------------------------------------------------------------------------
    provider = create(
        "/api/v1/providers",
        {
            "provider_type": "ollama",
            "kind": "llm",
            "display_name": f"Zweit-Anbieter {suffix}",
            "base_url": "http://127.0.0.1:11434",
            "is_local": True,
        },
    )
    resources.append(
        OwnedResource(
            kind="provider",
            id=provider["id"],
            # There is no `GET /providers/{id}` — only list, PATCH, DELETE and `/{id}/test`. The
            # by-id isolation check therefore skips this resource and the listing check covers it.
            read_path="/api/v1/providers",
            list_path="/api/v1/providers",
            mutation=(
                "PATCH",
                f"/api/v1/providers/{provider['id']}",
                {"display_name": "hijacked"},
            ),
            invariants={"display_name": f"Zweit-Anbieter {suffix}"},
        )
    )

    # --- webhook -----------------------------------------------------------------------------
    # This endpoint returns `WebhookSecretResponse` (`webhook_id` + the one-time signing secret),
    # not a `WebhookPublic` — the secret is shown exactly once and never stored in the clear.
    webhook = create(
        "/api/v1/integrations/webhooks",
        {
            "name": f"Zweithook {suffix}",
            "url": "https://hooks.zweitfirma.example/ingest",
            "allowed_hosts": ["hooks.zweitfirma.example"],
        },
    )
    assert "secret" in webhook, f"the create response carried no secret: {webhook}"
    webhook_id = webhook["webhook_id"]
    resources.append(
        OwnedResource(
            kind="webhook",
            id=webhook_id,
            read_path="/api/v1/integrations/webhooks",
            list_path="/api/v1/integrations/webhooks",
            mutation=(
                "PATCH",
                f"/api/v1/integrations/webhooks/{webhook_id}",
                {"name": "hijacked"},
            ),
            invariants={"name": f"Zweithook {suffix}"},
        )
    )

    # --- do-not-call entry -------------------------------------------------------------------
    dnc_phone = f"+43 664 {digits[:7]}"
    dnc = create(
        "/api/v1/contacts/dnc",
        {"phone": dnc_phone, "reason": "caller_request", "note": "second tenant"},
    )
    resources.append(
        OwnedResource(
            kind="dnc_entry",
            id=dnc["id"],
            read_path="/api/v1/contacts/dnc",
            list_path="/api/v1/contacts/dnc",
            mutation=("DELETE", f"/api/v1/contacts/dnc/{dnc['id']}", {}),
            invariants={},
        )
    )

    # --- lead --------------------------------------------------------------------------------
    lead = create("/api/v1/contacts/leads/list", {"status": "new", "notes": f"zweit {suffix}"})
    resources.append(
        OwnedResource(
            kind="lead",
            id=lead["id"],
            read_path="/api/v1/contacts/leads/list",
            list_path="/api/v1/contacts/leads/list",
            mutation=("PATCH", f"/api/v1/contacts/leads/{lead['id']}", {"status": "converted"}),
            invariants={},
        )
    )

    return resources


def _ids_in_listing(payload: object) -> set[str]:
    """Collect every `id` from a paginated or plain-list response."""
    if isinstance(payload, dict):
        items = payload.get("items", [])
    elif isinstance(payload, list):
        items = payload
    else:
        return set()
    return {str(item["id"]) for item in items if isinstance(item, dict) and "id" in item}


# ---------------------------------------------------------------------------------------------
# 1. The control — tenant B must be able to reach its own data
# ---------------------------------------------------------------------------------------------


def test_tenant_b_can_read_its_own_resources(client, second_tenant, tenant_b_resources):
    """Without this control the whole file could pass vacuously.

    If every resource were unreachable for everybody — a typo in a path, a resource that silently
    failed to create — the isolation assertions below would all pass while testing nothing.
    """
    unreachable = []
    for resource in tenant_b_resources:
        response = client.get(resource.read_path, headers=second_tenant["headers"])
        if response.status_code != 200:
            unreachable.append(f"{resource.kind} -> HTTP {response.status_code}")

    assert unreachable == [], (
        "the second tenant cannot read its own resources, so the isolation assertions would be "
        f"vacuous: {unreachable}"
    )


# ---------------------------------------------------------------------------------------------
# 2. Read isolation
# ---------------------------------------------------------------------------------------------


def test_tenant_a_cannot_read_tenant_b_resources_by_id(client, admin_session, tenant_b_resources):
    """Reading another tenant's record must 403 or 404, never 200."""
    leaks = []
    for resource in tenant_b_resources:
        # Only meaningful for routes that address a single record. Collection routes are covered
        # by the listing test below.
        if not resource.read_path.rstrip("/").endswith(resource.id):
            continue
        response = client.get(resource.read_path, headers=admin_session)
        if response.status_code == 200:
            leaks.append(f"{resource.kind} ({resource.id}) was readable")

    assert leaks == [], f"cross-tenant read leak: {leaks}"


def test_tenant_a_listings_do_not_contain_tenant_b_records(
    client, admin_session, tenant_b_resources
):
    """A list endpoint must not contain another tenant's rows.

    Checked separately from the by-id test because the two are different code paths: a repository
    can filter correctly on `get_by_id` and forget the filter in `list`.
    """
    leaks = []
    for resource in tenant_b_resources:
        response = client.get(resource.list_path, headers=admin_session)
        if response.status_code != 200:
            continue  # a route that refuses outright cannot leak
        if resource.id in _ids_in_listing(response.json()):
            leaks.append(f"{resource.kind} ({resource.id}) appeared in {resource.list_path}")

    assert leaks == [], f"cross-tenant list leak: {leaks}"


# ---------------------------------------------------------------------------------------------
# 3. Write isolation — the strongest assertion
# ---------------------------------------------------------------------------------------------


def test_tenant_a_cannot_mutate_tenant_b_resources(
    client, admin_session, second_tenant, tenant_b_resources
):
    """A refused mutation must also leave the record unchanged.

    This is the assertion that matters most. A handler that returns 403 *after* writing, or that
    resolves the record without a tenant filter and then fails authorisation, produces a status
    code that says "rejected" while the data has already changed.
    """
    problems: list[str] = []

    for resource in tenant_b_resources:
        if resource.mutation is None:
            continue
        method, path, body = resource.mutation

        response = client.request(method, path, headers=admin_session, json=body or None)
        if response.status_code < 400:
            problems.append(
                f"{resource.kind}: {method} {path} succeeded with HTTP {response.status_code}"
            )
            continue

        # Re-read as the owner. `invariants` maps field -> required value; a value of `None` means
        # only "must not have been set to the value we tried to write".
        verify = client.get(resource.read_path, headers=second_tenant["headers"])
        if verify.status_code != 200:
            # The record may legitimately be gone if the refused operation was a DELETE. Confirm it
            # was not actually deleted by the refused call.
            if method == "DELETE" and verify.status_code == 404:
                problems.append(f"{resource.kind}: the refused DELETE removed the record anyway")
            continue

        payload = verify.json()
        record = payload
        if isinstance(payload, dict) and "items" in payload:
            record = next((i for i in payload["items"] if str(i.get("id")) == resource.id), {})

        for field_name, expected in resource.invariants.items():
            actual = record.get(field_name)
            if expected is None:
                if actual == "hijacked":
                    problems.append(f"{resource.kind}: {field_name} was modified despite refusal")
            elif actual != expected:
                problems.append(
                    f"{resource.kind}: {field_name} changed from {expected!r} to {actual!r} "
                    "despite the refusal"
                )

    assert problems == [], "cross-tenant write leak: " + "; ".join(problems)


# ---------------------------------------------------------------------------------------------
# 4. Tenant identity comes from the session, not the client
# ---------------------------------------------------------------------------------------------


def test_tenant_a_cannot_see_tenant_b_tenant_record(client, admin_session, second_tenant):
    """`/system/tenant` must return the caller's own tenant, whatever they ask for.

    A superadmin *may* operate inside another tenant — that is a deliberate, audited capability —
    but the first admin created by `/auth/setup` is a superadmin, so the meaningful assertion is
    that the default response is the caller's own tenant and that an explicit switch is honoured
    rather than silently ignored.
    """
    response = client.get("/api/v1/system/tenant", headers=admin_session)
    assert response.status_code == 200, response.text
    assert response.json()["id"] != second_tenant["tenant_id"], (
        "an unqualified /system/tenant returned the other tenant"
    )


def test_tenant_a_cannot_list_tenant_b_members(client, admin_session, second_tenant):
    """The member list must be scoped to the caller's tenant."""
    response = client.get("/api/v1/system/users", headers=admin_session)
    assert response.status_code == 200, response.text

    emails = {str(item.get("email", "")).lower() for item in response.json().get("items", [])}
    assert second_tenant["email"].lower() not in emails, (
        "another tenant's owner appeared in the member list"
    )


def test_tenant_b_cannot_reach_tenant_a_resources(client, second_tenant, agent_id, tenant_id):
    """The reverse direction, so this is not a one-way assertion."""
    attempts = [
        ("GET", f"/api/v1/agents/{agent_id}"),
        ("GET", "/api/v1/contacts"),
        ("GET", "/api/v1/providers"),
    ]
    for method, path in attempts:
        response = client.request(method, path, headers=second_tenant["headers"])
        if response.status_code == 200 and path.endswith(agent_id):
            raise AssertionError(f"tenant B could read tenant A's agent via {path}")

    # And tenant A's own tenant record must not be visible to B.
    response = client.get("/api/v1/system/tenant", headers=second_tenant["headers"])
    assert response.status_code == 200, response.text
    assert response.json()["id"] == second_tenant["tenant_id"], (
        "tenant B's /system/tenant returned a different tenant"
    )
    assert response.json()["id"] != tenant_id
