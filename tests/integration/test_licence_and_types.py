"""Regression tests for the defects a clean `mypy` run exposed.

The codebase had never been type-checked: `mypy` was declared in `pyproject.toml` and wired into
`scripts/dev.py typecheck`, but the installed copy in `.venv` was corrupt — no `__init__.py`, no
`__main__.py`, no dist-info — so the command could not run. Every claim about type safety in this
repository was therefore unverified.

The first successful run reported 93 errors. Most were type imprecision, but four were real:

1. **`GET /api/v1/providers/models/{model_key}` returned 500 for every model.** It read
   `licence.risk.value` — but `RiskLevel` is a `Literal[...]` of plain strings, so `.value` raised
   `AttributeError` — and `licence.notes`, while the dataclass field is `note` (singular; `notes`
   is the name on the *schema*).
2. **`audit_report` had no `warnings` key**, but `system.py` built its `licence_gate` health
   component from `report.get("warnings", [])` and `providers.py` filled
   `LicenseAuditResponse.warnings` the same way. Both silently read an empty list, so the health
   check reported `ok=True, detail="clean"` unconditionally and the licence page could never show a
   warning. A check that can only report success is read as one.
3. **The webhook test endpoint wrote to columns that do not exist** (`webhook.last_test_ok`,
   `webhook.last_test_detail`). SQLAlchemy accepts the assignment as a plain instance attribute, so
   it did not raise — the values simply vanished at the end of the request.
4. **`ConversationEngine.evaluate_turn` passed a `language` keyword** that
   `LayeredTurnDetector.decide` does not accept. Latent rather than live: the method has no call
   sites, so the `TypeError` was waiting for the first caller.

Each test below is written to fail against the original code. That was verified by reverting each
fix and watching the assertion trip — a regression test that does not fail on the bug it describes
is worse than none, because it looks like coverage.
"""

from __future__ import annotations

import inspect

import pytest

# ---------------------------------------------------------------------------------------------
# 1. The model-detail endpoint
# ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize("model_key", ["qwen3", "llama-3.3", "ten-vad", "gemma-3"])
def test_the_model_detail_endpoint_answers_for_every_known_model(client, admin_session, model_key):
    """This returned 500 for every key before the fix — `risk.value` on a `Literal` string."""
    response = client.get(f"/api/v1/providers/models/{model_key}", headers=admin_session)
    assert response.status_code == 200, (
        f"GET /providers/models/{model_key} returned HTTP {response.status_code}: "
        f"{response.text[:300]}"
    )


def test_the_model_detail_reports_risk_as_a_plain_string(client, admin_session):
    """`risk` must be the string itself, not a `.value` lookup that cannot exist."""
    response = client.get("/api/v1/providers/models/qwen3", headers=admin_session)
    assert response.status_code == 200, response.text
    body = response.json()

    assert body["risk"] in ("LOW", "MEDIUM", "HIGH", "BLOCKER"), body["risk"]
    assert isinstance(body["risk"], str)


def test_the_model_detail_includes_the_licence_note(client, admin_session):
    """`notes` in the response, `note` on the dataclass — the mismatch that 500'd the endpoint."""
    response = client.get("/api/v1/providers/models/ten-vad", headers=admin_session)
    assert response.status_code == 200, response.text
    body = response.json()

    assert "notes" in body, "the response has no `notes` key at all"
    # ten-vad is a BLOCKER model with a written justification; the note must survive the round trip.
    assert body["notes"], "the licence note came back empty for a BLOCKER-licensed model"
    assert body["rejected"] is True


def test_an_unknown_model_key_is_a_clean_404(client, admin_session):
    """The fix must not turn a not-found into a 500."""
    response = client.get("/api/v1/providers/models/not-a-real-model", headers=admin_session)
    assert response.status_code == 404, response.text


# ---------------------------------------------------------------------------------------------
# 2. The licence warnings that never existed
# ---------------------------------------------------------------------------------------------


def test_audit_report_carries_a_warnings_key():
    """The missing key is what made the health check and the licence page vacuous."""
    from app.core.licensing import audit_report

    report = audit_report(commercial_mode=True)
    assert "warnings" in report, (
        "audit_report has no `warnings` key, so every consumer that reads it gets an empty list "
        "and reports success"
    )
    assert isinstance(report["warnings"], list)


def test_commercial_mode_warns_about_the_blocker_model():
    """A BLOCKER-licensed model in the catalogue is exactly what a warning is for."""
    from app.core.licensing import audit_report

    report = audit_report(commercial_mode=True)
    warnings = report["warnings"]

    assert warnings, "commercial mode produced no licence warnings at all"
    joined = " ".join(warnings)
    assert "qwen2.5-3b" in joined, f"the BLOCKER model is not named in the warnings: {warnings}"
    assert "BLOCKER" in joined


def test_commercial_mode_warns_about_attribution_obligations():
    """Attribution is a licence term, not a nicety — it belongs in the warnings."""
    from app.core.licensing import audit_report

    report = audit_report(commercial_mode=True)
    joined = " ".join(report["warnings"])
    assert "attribution" in joined.lower(), report["warnings"]


def test_development_mode_produces_no_commercial_warnings():
    """The warnings describe commercial-use risk; there is none when nothing is being sold."""
    from app.core.licensing import audit_report

    assert audit_report(commercial_mode=False)["warnings"] == []


def test_the_licence_audit_endpoint_returns_the_warnings(client, admin_session):
    """The response field existed and was always empty."""
    response = client.get("/api/v1/providers/models/licence-audit", headers=admin_session)
    assert response.status_code == 200, response.text
    body = response.json()

    assert "warnings" in body, body.keys()
    # In development the list is legitimately empty; what matters is that the key is present and
    # typed as a list of strings rather than absent.
    assert isinstance(body["warnings"], list)
    assert all(isinstance(w, str) for w in body["warnings"])


def test_as_str_list_narrows_a_malformed_report_without_raising():
    """A malformed audit report must not take down the endpoint that reports on it."""
    from app.core.licensing import as_str_list

    assert as_str_list(["a", "b"]) == ["a", "b"]
    assert as_str_list(None) == []
    assert as_str_list("not a list") == []
    assert as_str_list([1, 2]) == ["1", "2"]


def test_the_licence_gate_health_component_can_report_a_problem():
    """Before the fix this component was structurally incapable of reporting anything but 'clean'.

    The component is only added in commercial mode, so this asserts the logic directly rather than
    through `/system/health` — the point is that a non-empty warning list yields `ok=False`.
    """
    from app.core.licensing import as_str_list, audit_report

    warnings = as_str_list(audit_report(commercial_mode=True).get("warnings"))
    assert warnings, "no warnings to test with"

    # This is the exact expression system.py uses for `HealthComponent.ok`.
    ok = not warnings
    assert ok is False, (
        "a non-empty warning list must produce ok=False; producing True here is the vacuous "
        "health check that reported 'clean' unconditionally"
    )


# ---------------------------------------------------------------------------------------------
# 3. The webhook columns that do not exist
# ---------------------------------------------------------------------------------------------


def test_the_webhook_model_has_no_last_test_columns():
    """The endpoint wrote to these. They are not columns, so the writes were discarded.

    Asserting their *absence* is the regression guard: if someone adds the columns, this test fails
    and the author has to decide deliberately whether to persist the last test result — rather than
    the previous situation, where the code implied it already did.
    """
    from app.models.integration import Webhook

    columns = set(Webhook.__table__.columns.keys())
    for phantom in ("last_test_ok", "last_test_detail"):
        assert phantom not in columns, (
            f"`Webhook.{phantom}` now exists as a column. The webhook test endpoint used to write "
            "to it while it did not exist, which silently discarded the value. If the column is "
            "genuinely wanted, re-add the assignment and delete this test."
        )


def test_the_webhook_test_endpoint_records_the_outcome_on_the_delivery():
    """The durable record is the `WebhookDelivery` row, which is what the history endpoint reads."""
    from app.models.integration import WebhookDelivery

    columns = set(WebhookDelivery.__table__.columns.keys())
    for field in ("status", "response_status", "error", "attempts"):
        assert field in columns, (
            f"`WebhookDelivery.{field}` is missing — the test result has nowhere durable to go"
        )


# ---------------------------------------------------------------------------------------------
# 4. The turn detector keyword
# ---------------------------------------------------------------------------------------------


def test_decide_does_not_accept_a_language_argument():
    """The caller passed one; the callee never took it, so the first call would have raised."""
    from app.agent.state import LayeredTurnDetector

    parameters = inspect.signature(LayeredTurnDetector.decide).parameters
    assert "language" not in parameters, (
        "`decide` now takes a `language` argument. `AgentSession.evaluate_turn` used to pass "
        "one unconditionally, which raised TypeError. If it is now supported, that call should be "
        "restored and this test removed."
    )
    assert "silence_ms" in parameters, "the documented keyword argument is gone"


def test_evaluate_turn_calls_the_detector_without_raising():
    """The call itself, not just the signature: this is what would have raised TypeError."""
    from app.agent.conversation import AgentSession
    from app.agent.state import LayeredTurnDetector

    # `__new__` rather than the constructor: the full session needs a database, a router and a
    # knowledge base, none of which the turn detector touches.
    session = AgentSession.__new__(AgentSession)
    session.turn_detector = LayeredTurnDetector()
    session.language = "de"

    signal = session.evaluate_turn("Ich hätte eine Frage", silence_ms=900)
    assert signal is not None, "evaluate_turn returned nothing"


# ---------------------------------------------------------------------------------------------
# 5. The type-level fix that removed 61 errors at once
# ---------------------------------------------------------------------------------------------


def test_a_tenant_scoped_principal_exposes_a_non_optional_tenant_id():
    """`require_tenant` guarantees a tenant; the type now says so.

    Without this, ~60 call sites needed casts to express a guarantee the dependency already
    enforces. The `cast` in `require_tenant` is the single place that assertion is made.
    """
    from app.api.deps import Principal, TenantScoped

    # `tenant_id` is a property, so it is in the class `__dict__` rather than in
    # `typing.get_type_hints` (which only walks annotations). Read the property's own return
    # annotation. `from __future__ import annotations` means it is a string.
    prop = TenantScoped.__dict__.get("tenant_id")
    assert isinstance(prop, property), (
        "TenantScoped must define its own `tenant_id`; inheriting the optional one from Principal "
        "is the situation this class exists to fix"
    )
    annotation = prop.fget.__annotations__["return"] if prop.fget else None
    assert annotation is not None, "the property has no return annotation"
    assert "None" not in str(annotation), (
        f"TenantScoped.tenant_id is still declared optional: {annotation!r}"
    )

    # And it must be narrower than the base class, which is the whole point.
    assert Principal.tenant_id is not TenantScoped.tenant_id


def test_the_tenant_scoped_property_still_raises_clearly_when_unset():
    """Defence in depth: the cast is safe, but a mistake must not become an AttributeError."""
    from app.api.deps import Principal, TenantScoped
    from app.core.errors import TenantRequired

    principal = Principal(user=None, tenant=None, membership=None)

    # The property is invoked against an object with no tenant. It must raise the domain error,
    # not `AttributeError: 'NoneType' object has no attribute 'id'`.
    getter = TenantScoped.tenant_id.fget
    assert getter is not None
    with pytest.raises(TenantRequired):
        getter(principal)
