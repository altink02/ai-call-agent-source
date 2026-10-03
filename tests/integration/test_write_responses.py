"""Write endpoints must return a usable response, and the same shape as their read endpoint.

Why this file exists: `POST /api/v1/contacts` created the contact and then returned **HTTP 500**.
The row was committed; the response serialisation failed. A client that retried got a confusing
"already exists" instead of its new contact, and an operator saw an error for an operation that had
actually succeeded.

The cause is a class of bug worth testing for generally rather than fixing once:

    `Contact.tags` is a ``lazy="selectin"`` relationship. It is populated automatically when the
    object comes out of a query, but **not** when the object was built in Python and flushed.
    `ContactDetail.model_validate(contact)` then reads an unloaded relationship, the async lazy
    loader tries to emit SQL outside the greenlet context, and `MissingGreenlet` propagates out of
    response serialisation — after the commit.

`PATCH` had a second, quieter version of the same problem: it returned a `ContactDetail` with no
tags, no consents and no DNC flag, while `GET` returned all three. The same resource had two shapes
depending on how you asked for it.

So the properties asserted here are:

1. A create returns a 2xx, not a 500.
2. The created row is actually retrievable afterwards.
3. `POST` and `GET` return the **same field set** — a client can use the create response directly
   without a follow-up read.
"""

from __future__ import annotations

import uuid

import pytest


def _detail_fields(payload: dict) -> set[str]:
    return set(payload.keys())


@pytest.fixture
def a_contact(client, admin_session) -> dict:
    """Create one contact and return the create response body.

    Uses a fresh phone number each time: `(tenant_id, phone)` is unique, and a fixed number would
    make the second run of this file fail with a 409 that has nothing to do with the bug.
    """
    digits = f"{int(uuid.uuid4().hex[:8], 16):08d}"
    response = client.post(
        "/api/v1/contacts",
        headers=admin_session,
        json={
            "phone": f"+49 30 {digits}",
            "first_name": "Antwort",
            "last_name": "Form",
            "language": "de",
            "tags": ["regression"],
        },
    )
    assert response.status_code in (200, 201), (
        f"POST /contacts returned HTTP {response.status_code}: {response.text[:400]}"
    )
    return response.json()


def test_creating_a_contact_does_not_return_500(client, admin_session):
    """The original bug: 500 on a write that had already committed."""
    digits = f"{int(uuid.uuid4().hex[:8], 16):08d}"
    response = client.post(
        "/api/v1/contacts",
        headers=admin_session,
        json={"phone": f"+49 30 {digits}", "first_name": "Probe", "language": "de"},
    )
    assert response.status_code < 500, (
        f"creating a contact returned HTTP {response.status_code} — response serialisation must "
        f"not fail after the write: {response.text[:400]}"
    )


def test_the_created_contact_is_retrievable(a_contact, client, admin_session):
    """Guards against a fix that returns 200 while writing nothing."""
    response = client.get(f"/api/v1/contacts/{a_contact['id']}", headers=admin_session)
    assert response.status_code == 200, response.text
    assert response.json()["first_name"] == "Antwort"


def test_the_create_response_has_the_same_shape_as_the_read_response(
    a_contact, client, admin_session
):
    """A client must not need a follow-up GET to learn the tags.

    This is the assertion that catches the *quiet* half of the bug: `PATCH` returned a
    `ContactDetail` missing `tags`, `consents` and `is_on_dnc`, so the shape depended on the verb.
    """
    read = client.get(f"/api/v1/contacts/{a_contact['id']}", headers=admin_session)
    assert read.status_code == 200, read.text

    create_fields = _detail_fields(a_contact)
    read_fields = _detail_fields(read.json())

    missing = read_fields - create_fields
    assert missing == set(), (
        f"POST returned {sorted(create_fields)} but GET returns {sorted(read_fields)}; "
        f"POST is missing {sorted(missing)}. The same resource must not have two shapes."
    )


def test_the_create_response_includes_the_tags_that_were_sent(a_contact):
    """`tags` is the field that triggered the MissingGreenlet, so assert it is really populated."""
    assert "tags" in a_contact, "the create response has no `tags` key at all"
    assert [t["tag"] for t in a_contact["tags"]] == ["regression"], (
        f"tags were not reflected in the create response: {a_contact['tags']!r}"
    )


def test_updating_a_contact_returns_the_same_shape_as_reading_it(client, admin_session, a_contact):
    """PATCH must return the full detail, not a reduced one."""
    patched = client.patch(
        f"/api/v1/contacts/{a_contact['id']}",
        headers=admin_session,
        json={"first_name": "Geaendert"},
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["first_name"] == "Geaendert"

    read = client.get(f"/api/v1/contacts/{a_contact['id']}", headers=admin_session)
    assert _detail_fields(patched.json()) == _detail_fields(read.json()), (
        "PATCH and GET disagree about the shape of a contact"
    )
    assert patched.json()["tags"], "PATCH dropped the tags that GET returns"
