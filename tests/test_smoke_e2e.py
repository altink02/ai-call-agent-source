"""End-to-end smoke test: boot the real application and walk the real user journey.

This is the test that answers "does it actually work". It goes setup -> login -> create agent ->
publish -> text conversation -> knowledge ingest -> retrieval -> simulated call -> evaluation,
against a real database, with no mocks.
"""

from __future__ import annotations


def test_root_and_probes(client):
    root = client.get("/")
    assert root.status_code == 200
    body = root.json()
    assert body["name"]
    assert body["health"] == "/api/v1/system/health"

    assert client.get("/healthz").json()["status"] == "ok"

    ready = client.get("/readyz")
    assert ready.status_code == 200
    assert ready.json()["status"] == "ready"


def test_health_reports_degraded_honestly(client):
    """With no LiveKit and no SIP the platform must say so, not claim to be healthy."""
    response = client.get("/api/v1/system/health")
    assert response.status_code == 200
    body = response.json()

    assert body["status"] in ("ok", "degraded")
    names = {component["name"] for component in body["components"]}
    assert {"database", "tool_registry", "livekit", "sip"} <= names

    assert body["status"] == "degraded", "a machine with no voice transport is not 'ok'"
    joined = " ".join(body["degraded_reasons"]).lower()
    assert "livekit" in joined
    assert "sip" in joined


def test_hardware_endpoint_is_specific(client, admin_session):
    response = client.get("/api/v1/system/hardware", headers=admin_session)
    assert response.status_code == 200
    body = response.json()
    assert body["cpu_name"]
    assert body["cpu_cores"] >= 1
    assert body["profile"]
    assert isinstance(body["gpus"], list)


def test_core_count_is_never_overstated(client, admin_session):
    """The hardware endpoint must report cores consistently and never overstate them.

    Companion to ``tests/unit/test_hardware.py::test_detected_core_count_is_propagated``, which is
    the test that actually catches the original bug by injecting a known probe result. This one
    works end-to-end and therefore can only check the invariants that hold regardless of what the
    host reports:

    * physical cores can never exceed logical threads, because SMT only multiplies threads;
    * an inexact count must be flagged *and* explained, never presented as exact;
    * the endpoint must not drift from the detector.

    That last check matters because a response model with a hand-written field list silently drops
    any field it does not name — so a value can be computed, never exposed, and nothing complains.
    """
    response = client.get("/api/v1/system/hardware", headers=admin_session)
    assert response.status_code == 200
    body = response.json()

    cores, threads = body["cpu_cores"], body["cpu_threads"]
    assert cores >= 1 and threads >= 1
    assert cores <= threads, f"reported {cores} physical cores but only {threads} threads exist"

    exact = body["cpu_cores_exact"]
    assert isinstance(exact, bool)

    if not exact:
        # An inexact figure must be visible, not silent. The API carries the flag AND a warning
        # that explains it, so no consumer can present the number as exact by accident.
        assert cores == threads, "an inexact count must fall back to the logical count"
        assert any("core count could not be determined" in w for w in body["warnings"]), (
            f"an inexact core count must be explained in warnings; got {body['warnings']}"
        )

    # The endpoint must not drift from the detector: a response model with a hand-written field
    # list silently drops anything it does not name, so a new field can be computed and never
    # exposed. Comparing the two proves the API is actually reporting what was probed.
    from app.core.hardware import detect_hardware

    report = detect_hardware()
    assert body["cpu_cores"] == report.cpu_cores
    assert body["cpu_threads"] == report.cpu_threads
    assert body["cpu_cores_exact"] == report.cpu_cores_exact

    # Known limitation: this cannot catch someone reintroducing `cpu_cores = os.cpu_count()`
    # while *also* setting `cpu_cores_exact=True`. That combination satisfies every invariant
    # above (4 <= 4) and is only detectable by lying about the flag, which no assertion can
    # prevent. The flag plus the warning is the mitigation.


def test_capabilities_disable_what_cannot_work(client, admin_session):
    response = client.get("/api/v1/system/capabilities", headers=admin_session)
    assert response.status_code == 200
    body = response.json()

    assert body["livekit_enabled"] is False
    assert body["sip_enabled"] is False
    assert body["features"]["text_agent_console"] is True
    assert body["features"]["outbound_pstn_calls"] is False
    assert body["features"]["webrtc_browser_calls"] is False
    assert body["degraded"] is True
    assert body["providers"], "the zero-configuration provider set should always be present"


def test_authentication_is_required(client):
    for path in (
        "/api/v1/system/tenant",
        "/api/v1/agents",
        "/api/v1/calls",
        "/api/v1/contacts",
        "/api/v1/knowledge",
    ):
        response = client.get(path)
        assert response.status_code == 401, f"{path} should require authentication"


def test_tenant_and_roles(client, admin_session):
    tenant = client.get("/api/v1/system/tenant", headers=admin_session)
    assert tenant.status_code == 200
    assert tenant.json()["country_code"] == "DE"

    roles = client.get("/api/v1/system/roles", headers=admin_session)
    assert roles.status_code == 200
    role_names = {row["role"] for row in roles.json()}
    assert {"owner", "admin", "manager", "analyst", "viewer", "superadmin"} <= role_names


def test_plans_were_seeded(client):
    response = client.get("/api/v1/system/plans")
    assert response.status_code == 200
    keys = {plan["key"] for plan in response.json()}
    assert {"local", "starter", "business", "enterprise"} <= keys


def test_templates_cover_three_languages(client, admin_session):
    response = client.get("/api/v1/agents/templates", headers=admin_session)
    assert response.status_code == 200
    templates = response.json()

    # Phase 2 (owner decision): the catalogue was trimmed to five outbound
    # playbooks. Voice gender is not a template axis.
    keys = {t["key"] for t in templates}
    assert keys == {
        "custom_blank",
        "lead_qualification",
        "technical_support_intake",
        "appointment_booking",
        "post_purchase_followup",
    }, f"unexpected template set: {keys}"
    assert len(templates) == 5

    for template in templates:
        assert template["greeting_de"], f"{template['key']} has no German greeting"
        assert template["greeting_sq"], f"{template['key']} has no Albanian greeting"
        assert template["greeting_en"], f"{template['key']} has no English greeting"


def test_agent_lifecycle(client, admin_session):
    created = client.post(
        "/api/v1/agents",
        headers=admin_session,
        json={
            "name": "Lebenszyklus-Test",
            "template": "customer_support",
            "default_language": "de",
        },
    )
    assert created.status_code in (200, 201), created.text
    agent = created.json()
    identifier = agent["id"]
    assert agent["status"] in ("draft", "DRAFT")

    preview = client.get(f"/api/v1/agents/{identifier}/prompt-preview", headers=admin_session)
    assert preview.status_code == 200
    assert preview.json()["system_prompt"]
    assert preview.json()["prompt_hash"]

    published = client.post(
        f"/api/v1/agents/{identifier}/publish",
        headers=admin_session,
        json={"label": "v1", "changelog": "first"},
    )
    assert published.status_code == 200, published.text
    assert published.json()["version_number"] == 1

    versions = client.get(f"/api/v1/agents/{identifier}/versions", headers=admin_session)
    assert versions.status_code == 200
    assert len(versions.json()) == 1

    recommendations = client.get(
        f"/api/v1/agents/{identifier}/model-recommendations", headers=admin_session
    )
    assert recommendations.status_code == 200
    assert "recommendations" in recommendations.json()


def test_text_conversation_through_the_real_agent_loop(client, admin_session, agent_id):
    """The test console drives the real prompt, router, tool registry and state machine.

    Phase 2: the scripted stand-in is opt-in only (``allow_simulated``) and the
    response names the configuration source that produced it.
    """
    response = client.post(
        f"/api/v1/agents/{agent_id}/test",
        headers=admin_session,
        json={
            "message": "Guten Tag, ich möchte einen Termin vereinbaren.",
            "allow_simulated": True,  # labelled developer simulation
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()

    assert body["reply"], "the agent produced no reply"
    assert body["language"] in ("de", "sq", "en")
    assert body["simulated"] is True, "the scripted stand-in must declare itself"
    assert body["config_source"] == "draft"
    assert "latency" in body
    assert isinstance(body["tool_calls"], list)


def test_owner_console_never_falls_back_to_the_scripted_stand_in(
    client, admin_session, agent_id
):
    """Phase 2: no silent scripted fallback on the owner's real console.

    Without an explicit allow_simulated opt-in and without a connected model,
    the console must refuse honestly (empty reply + model_not_connected) rather
    than answer with the canned stand-in — or a fake apology.
    """
    response = client.post(
        f"/api/v1/agents/{agent_id}/test",
        headers=admin_session,
        json={"message": "Ist da jemand?"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["reply"] == "", "an empty reply is honest; a scripted one is not"
    # Either no model is configured, or the configured runtime is unreachable —
    # both are honest refusals. What must never happen is the canned stand-in.
    assert body["blocked_reason"] in {"model_not_connected"} or str(
        body["blocked_reason"]
    ).startswith("llm_unavailable")
    # The stand-in did not run: nothing was produced, nothing was faked.
    assert body["reply"] != "Hallo! Sie sprechen mit einem Testsystem."


def test_knowledge_ingest_and_retrieve(client, admin_session):
    created = client.post(
        "/api/v1/knowledge",
        headers=admin_session,
        json={
            "name": "Öffnungszeiten",
            "description": "Test knowledge base",
            "language": "de",
            "chunk_size": 400,
            "chunk_overlap": 60,
        },
    )
    assert created.status_code in (200, 201), created.text
    base_id = created.json()["id"]

    text = (
        "Unsere Öffnungszeiten sind Montag bis Freitag von 9 bis 17 Uhr. "
        "Am Wochenende sind wir geschlossen. "
        "Der Kundendienst ist unter der Nummer 030 123456 erreichbar. "
        "Wir bieten Beratungstermine vor Ort und per Video an."
    )
    ingested = client.post(
        f"/api/v1/knowledge/{base_id}/sources",
        headers=admin_session,
        json={"source_type": "pasted_text", "name": "FAQ", "inline_text": text},
    )
    assert ingested.status_code in (200, 201), ingested.text
    result = ingested.json()
    assert result["chunks"] > 0, f"no chunks produced: {result}"
    assert result["status"] == "indexed"

    search = client.post(
        "/api/v1/knowledge/search",
        headers=admin_session,
        json={"query": "Wann sind Sie geöffnet?", "top_k": 3},
    )
    assert search.status_code == 200, search.text
    body = search.json()
    assert body["backend"] in ("vector", "lexical", "empty")
    assert body["hits"], f"retrieval found nothing: {body}"

    stats = client.get("/api/v1/knowledge/stats", headers=admin_session)
    assert stats.status_code == 200
    assert stats.json()["chunks"] > 0


def test_chunk_preview_matches_ingestion(client, admin_session):
    """The preview endpoint must describe the chunker that ingestion actually uses."""
    payload = {
        "text": "Satz eins. Satz zwei. Satz drei. " * 20,
        "chunk_size": 200,
        "overlap": 40,
    }
    response = client.post(
        "/api/v1/knowledge/chunk-preview",
        params={"text": payload["text"], "chunk_size": 200, "overlap": 40},
        headers=admin_session,
    )
    assert response.status_code == 200
    body = response.json()
    assert body["count"] >= 1
    for chunk in body["chunks"]:
        assert len(chunk["text"]) <= 240, "chunks must respect the requested size"


def test_simulated_call_writes_a_real_call_record(client, admin_session, agent_id):
    """The simulator must produce genuine rows, flagged as simulated."""
    response = client.post(
        "/api/v1/calls/simulate",
        params={"agent_id": agent_id},
        headers=admin_session,
    )
    assert response.status_code == 200, response.text
    body = response.json()

    assert body["simulated"] is True
    assert body["turns"] > 0
    assert "AGENT:" in body["transcript"]
    assert "CALLER:" in body["transcript"]

    detail = client.get(f"/api/v1/calls/{body['call_id']}", headers=admin_session)
    assert detail.status_code == 200, detail.text
    call = detail.json()
    assert call["state"] in ("completed", "COMPLETED")
    assert call["outcome"] in ("success", "SUCCESS")
    assert call["transcript"]["segments"], "the transcript must have segments"

    events = client.get(f"/api/v1/calls/{body['call_id']}/events", headers=admin_session)
    assert events.status_code == 200
    assert any(event["event_type"] == "ended" for event in events.json())


def test_outbound_call_is_refused_and_says_why(client, admin_session, agent_id):
    """An outbound dial must be refused when it cannot legally or physically happen.

    Two refusals are possible here and **compliance is evaluated first**, deliberately:

    * outside the jurisdiction's calling window (this suite often runs at night),
    * no transport (SIP/LiveKit not configured), or
    * the tenant is already at its concurrent-call ceiling.

    Any of these is a correct refusal. What must never happen is a queued call with no way to place
    it, or a silent success. The assertion is deliberately on the *shape* of the refusal rather
    than on one specific reason, because which gate fires first depends on the environment — and
    pinning it to one reason made this test fail whenever an earlier test left a call open.
    """
    response = client.post(
        "/api/v1/calls/outbound",
        headers=admin_session,
        json={"to_number": "+493012345678", "agent_id": agent_id},
    )
    assert response.status_code in (200, 202), response.text
    body = response.json()

    assert body["accepted"] is False
    assert body["blocked_reason"] in (
        "transport_unavailable",
        "outside_calling_hours",
        "concurrency_limit",
    ), body
    assert body["detail"], "a refusal must explain itself"
    assert body["call_id"] is None, "a refused call must not create a Call row"

    if body["blocked_reason"] == "outside_calling_hours":
        # The compliance engine ran and stopped the dial before the transport was even consulted.
        assert body["compliance"], "a compliance refusal must carry its context"
        assert body["compliance"]["jurisdiction"] == "DE"


def test_compliance_is_evaluated_before_transport(client, admin_session):
    """Ordering test: a do-not-call number must be refused for DNC, not for missing transport.

    If the transport check ran first, every refusal would be reported as "no transport" and an
    operator would never learn that their list is full of suppressed numbers.
    """
    phone = "+493055544433"
    client.post(
        "/api/v1/contacts/dnc",
        headers=admin_session,
        json={"phone": phone, "reason": "regulatory", "scope": "tenant"},
    )

    agents = client.get("/api/v1/agents", headers=admin_session).json()["items"]
    dialable = next((a for a in agents if a["status"] in ("published", "PUBLISHED")), None)
    assert dialable is not None, "expected a published agent"

    response = client.post(
        "/api/v1/calls/outbound",
        headers=admin_session,
        json={"to_number": phone, "agent_id": dialable["id"]},
    )
    assert response.status_code in (200, 202), response.text
    body = response.json()
    assert body["accepted"] is False
    assert body["blocked_reason"] == "do_not_call", body


def test_latency_report_admits_when_it_has_no_data(client, admin_session):
    response = client.get(
        "/api/v1/calls/metrics/latency",
        params={"window_hours": 1},
        headers=admin_session,
    )
    assert response.status_code == 200
    body = response.json()
    assert body["samples"] >= 0
    if body["samples"] == 0:
        assert body["notes"], "an empty latency report must explain itself"


def test_compliance_blocks_calls_to_do_not_call_numbers(client, admin_session):
    phone = "+493099988877"
    added = client.post(
        "/api/v1/contacts/dnc",
        headers=admin_session,
        json={"phone": phone, "reason": "caller_request", "scope": "tenant"},
    )
    assert added.status_code in (200, 201), added.text

    check = client.post("/api/v1/contacts/dnc/check", headers=admin_session, json={"phone": phone})
    assert check.status_code == 200
    assert check.json()["blocked"] is True

    # The same number must now be refused by the compliance engine, before any transport check.
    agent_list = client.get("/api/v1/agents", headers=admin_session).json()
    agent = agent_list["items"][0]
    client.post(
        f"/api/v1/agents/{agent['id']}/publish",
        headers=admin_session,
        json={"label": "for dnc test"},
    )
    dial = client.post(
        "/api/v1/calls/outbound",
        headers=admin_session,
        json={"to_number": phone, "agent_id": agent["id"]},
    )
    assert dial.status_code in (200, 202)
    assert dial.json()["accepted"] is False
    assert dial.json()["blocked_reason"] == "do_not_call"


def test_contacts_import_is_dry_run_by_default(client, admin_session):
    csv_text = (
        "first_name,last_name,phone\nAnna,Muster,+4930111222333\nBen,Beispiel,+4930111222444\n"
    )
    response = client.post(
        "/api/v1/contacts/import",
        headers=admin_session,
        json={"csv_text": csv_text, "has_header": True},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["dry_run"] is True
    assert body["imported"] == 2
    assert len(body["preview"]) == 2
    assert "*" in body["preview"][0]["phone"], "preview must mask phone numbers"


def test_evaluation_suite_runs_and_scores(client, admin_session, agent_id):
    ensured = client.post("/api/v1/evaluations/suites/ensure", headers=admin_session)
    assert ensured.status_code == 200, ensured.text
    assert ensured.json()["case_count"] == 40, "20 DE + 10 SQ + 10 EN scenarios"

    scenarios = client.get("/api/v1/evaluations/scenarios", headers=admin_session)
    assert scenarios.status_code == 200
    summary = scenarios.json()["summary"]
    assert summary["total"] == 40
    assert summary["by_language"]["de"] == 20
    # Nine monolingual Albanian cases plus one deliberately code-switching case, which is
    # classified MIXED because its second turn switches to German. Both are Albanian-corpus cases.
    assert summary["by_language"]["sq"] == 9
    assert summary["by_language"]["mixed"] == 1
    assert summary["by_language"]["sq"] + summary["by_language"]["mixed"] == 10
    assert summary["by_language"]["en"] == 10

    run = client.post(
        "/api/v1/evaluations/runs",
        headers=admin_session,
        json={"agent_id": agent_id, "languages": ["de"], "max_cases": 5},
    )
    assert run.status_code in (200, 201), run.text
    body = run.json()
    assert body["total_cases"] > 0
    assert body["status"] in ("passed", "failed")
    assert body["simulated"] is True

    report = client.get(f"/api/v1/evaluations/runs/{body['id']}/report", headers=admin_session)
    assert report.status_code == 200
    assert "caveat" in report.json()


def test_tool_catalogue_is_fully_declared(client, admin_session):
    response = client.get("/api/v1/tools", headers=admin_session)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["stats"]["total"] == 215, "spec §19 requires exactly 215 callable tools"
    assert body["stats"]["implemented"] > 0
    assert body["note"]

    categories = client.get("/api/v1/tools/categories", headers=admin_session)
    assert categories.status_code == 200
    assert len(categories.json()) >= 5


def test_licence_denylist_is_enforced(client, admin_session):
    audit = client.get("/api/v1/providers/models/licence-audit", headers=admin_session)
    assert audit.status_code == 200
    rejected = audit.json()["rejected"]
    assert "ten-vad" in rejected
    assert "f5-tts" in rejected
    assert "xtts-v2" in rejected

    # A rejected model must not be attachable to an agent.
    attempt = client.post(
        "/api/v1/agents",
        headers=admin_session,
        json={
            "name": "Licence-Verstoß",
            "template": "customer_support",
            "default_language": "de",
            "llm_model_key": "f5-tts",
        },
    )
    assert attempt.status_code == 403, attempt.text


def test_provider_types_and_defaults(client, admin_session):
    types = client.get("/api/v1/providers/types", headers=admin_session)
    assert types.status_code == 200
    assert len(types.json()) >= 20

    kinds = client.get("/api/v1/providers/kinds", headers=admin_session)
    assert kinds.status_code == 200
    assert len(kinds.json()) >= 12, "spec §57 requires 12+ provider interface types"

    defaults = client.get("/api/v1/providers/defaults", headers=admin_session)
    assert defaults.status_code == 200
    assert defaults.json()["providers"], "the zero-configuration provider set must exist"


def test_webhook_target_validation_refuses_ssrf(client, admin_session):
    """An empty allowlist means outbound delivery is off, by design."""
    created = client.post(
        "/api/v1/integrations/webhooks",
        headers=admin_session,
        json={
            "name": "Test webhook",
            "url": "https://example.com/hook",
            "events": ["call.ended"],
            "enabled": False,
        },
    )
    assert created.status_code in (200, 201), created.text
    webhook_id = created.json()["webhook_id"]
    assert created.json()["secret"]

    test = client.post(f"/api/v1/integrations/webhooks/{webhook_id}/test", headers=admin_session)
    assert test.status_code == 200
    body = test.json()
    assert body["ok"] is False
    assert body["blocked_reason"] == "target_not_allowed"

    # Enabling a webhook without an allowlist must be rejected outright.
    enable = client.post(
        "/api/v1/integrations/webhooks",
        headers=admin_session,
        json={
            "name": "Bad webhook",
            "url": "https://example.com/hook",
            "events": ["call.ended"],
            "enabled": True,
        },
    )
    assert enable.status_code == 409


def test_audit_log_records_actions(client, admin_session):
    response = client.get("/api/v1/system/audit", headers=admin_session)
    assert response.status_code == 200
    body = response.json()
    assert body["total"] > 0, "actions taken in this suite should be audited"
    actions = {row["action"] for row in body["items"]}
    assert actions & {"create", "publish", "update"}


def test_tenant_isolation_between_two_tenants(client, admin_session):
    """A second, genuinely separate tenant must not see the first tenant's data (spec §24).

    This previously used the invite endpoint, which only ever adds a user to the *same* tenant —
    so it never actually tested isolation and quietly skipped when the invite was refused. Now it
    onboards a real second organisation through the platform-operator endpoint and signs in as
    that organisation's owner, which is the only way to make the multi-tenancy claim meaningful.
    """
    import uuid as _uuid

    suffix = _uuid.uuid4().hex[:8]
    owner_email = f"owner-{suffix}@zweitefirma.example"

    created = client.post(
        "/api/v1/system/superadmin/tenants",
        headers=admin_session,
        json={
            "name": f"Zweite Firma {suffix}",
            "owner_email": owner_email,
            "owner_full_name": "Zweite Inhaberin",
            "country_code": "DE",
            "timezone": "Europe/Berlin",
            "default_locale": "de",
        },
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["tenant"]["slug"], "onboarding must assign a slug"
    assert "token=" in body["accept_url"]

    token = body["accept_url"].split("token=", 1)[1]
    accepted = client.post(
        "/api/v1/auth/invites/accept",
        json={
            "token": token,
            "password": "Zweite-Firma-Bergen-2026!",
            "full_name": "Zweite Inhaberin",
        },
    )
    assert accepted.status_code == 200, accepted.text
    other_token = accepted.json()["access_token"]
    other_session = {"Authorization": f"Bearer {other_token}"}

    # Tenant A's agents must be invisible to tenant B, by list and by direct id.
    agents_a = client.get("/api/v1/agents", headers=admin_session).json()["items"]
    assert agents_a, "expected at least one agent in the first tenant"
    target = agents_a[0]["id"]

    agents_b = client.get("/api/v1/agents", headers=other_session)
    assert agents_b.status_code == 200
    assert agents_b.json()["items"] == [], "tenant B must not see tenant A's agents"

    direct = client.get(f"/api/v1/agents/{target}", headers=other_session)
    assert direct.status_code == 404, (
        f"a cross-tenant read must 404 rather than leak; got {direct.status_code}"
    )

    # Forging a tenant header for an organisation the caller is not a member of must be refused.
    forged = client.get(
        f"/api/v1/agents/{target}",
        headers={**other_session, "X-Tenant-Id": str(_uuid.uuid4())},
    )
    assert forged.status_code in (403, 404), (
        "a tenant header for a tenant the user is not a member of must be refused"
    )

    # The original tenant must still work — isolation cuts both ways, not just one.
    still_ok = client.get(f"/api/v1/agents/{target}", headers=admin_session)
    assert still_ok.status_code == 200


def test_tenant_onboarding_rejects_duplicate_slug(client, admin_session):
    """Onboarding must refuse a colliding slug rather than creating an ambiguous tenant."""
    import uuid as _uuid

    suffix = _uuid.uuid4().hex[:8]
    payload = {
        "name": f"Dritte Firma {suffix}",
        "owner_email": f"dup-{suffix}@drittefirma.example",
    }
    first = client.post("/api/v1/system/superadmin/tenants", headers=admin_session, json=payload)
    assert first.status_code == 201, first.text

    again = client.post("/api/v1/system/superadmin/tenants", headers=admin_session, json=payload)
    assert again.status_code == 409, again.text


def test_an_existing_user_can_be_invited_to_a_second_organisation(client, admin_session):
    """Users are global, membership is per-tenant — multi-organisation membership is intentional.

    This is asserted explicitly because the opposite behaviour (treating a known e-mail as a
    conflict) looks reasonable but would make the platform unable to serve one person in two
    organisations, which is a normal agency/consultant situation.
    """
    import uuid as _uuid

    suffix = _uuid.uuid4().hex[:8]
    shared_email = f"shared-{suffix}@agenturfirma.example"

    first = client.post(
        "/api/v1/system/superadmin/tenants",
        headers=admin_session,
        json={"name": f"Kunde Eins {suffix}", "owner_email": shared_email},
    )
    assert first.status_code == 201, first.text

    # Accept, creating the global user account.
    token_one = first.json()["accept_url"].split("token=", 1)[1]
    accepted = client.post(
        "/api/v1/auth/invites/accept",
        json={
            "token": token_one,
            "password": "Agentur-Bergen-Quelle-2026!",
            "full_name": "S. Teil",
        },
    )
    assert accepted.status_code == 200, accepted.text

    # A second organisation may invite the very same person.
    second = client.post(
        "/api/v1/system/superadmin/tenants",
        headers=admin_session,
        json={"name": f"Kunde Zwei {suffix}", "owner_email": shared_email},
    )
    assert second.status_code == 201, (
        f"an existing user must be invitable to another organisation: {second.text}"
    )

    token_two = second.json()["accept_url"].split("token=", 1)[1]
    second_accept = client.post(
        "/api/v1/auth/invites/accept",
        json={
            "token": token_two,
            "password": "Agentur-Bergen-Quelle-2026!",
            "full_name": "S. Teil",
        },
    )
    assert second_accept.status_code == 200, second_accept.text

    # The account is the same person, now a member of two tenants.
    me = client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {second_accept.json()['access_token']}"},
    )
    assert me.status_code == 200
    assert me.json()["user"]["email"] == shared_email


def test_capabilities_report_readiness_per_channel(client, admin_session):
    """Each channel answers for itself: text is ready even when every voice transport is off.

    Readiness used to be one global verdict driven by LiveKit and SIP, which made the text
    console, knowledge search, campaigns and evaluations look unavailable whenever audio
    transport was missing. The per-channel view is what lets the UI disable exactly the
    channel that cannot work — and nothing else.
    """
    response = client.get("/api/v1/system/capabilities", headers=admin_session)
    assert response.status_code == 200
    body = response.json()

    channels = body["channels"]
    assert channels, "capabilities must expose per-channel readiness"

    # The text channel never depends on LiveKit or SIP.
    assert channels["text"]["ready"] is True

    # Voice channels report their own state with an actionable reason.
    assert channels["browser_voice"]["ready"] is False
    assert "LiveKit" in channels["browser_voice"]["detail"]
    assert channels["pstn_voice"]["ready"] is False
    assert "SIP" in channels["pstn_voice"]["detail"]

    # WhatsApp is honest about not being connected yet — never claimed as ready.
    assert channels["whatsapp"]["ready"] is False
    assert channels["whatsapp"]["detail"]

    # The global verdict stays honest too: this machine has no voice transport.
    assert body["degraded"] is True
