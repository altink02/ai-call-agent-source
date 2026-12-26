"""V2.2 minor closeout N1 — ONE canonical language-tag policy.

The defect: ``ExampleCreate`` lowercased tags (``en-US`` stored as
``en-us``) while the Training Studio en-US variant admitted exactly
``("en", "en-US")`` — owner-approved English examples silently vanished
from datasets. ``ExampleUpdate`` had no validator at all and could
reintroduce any casing.

Policy under test (``normalize_language_tag``): case/separator-insensitive
canonicalization only (``en-us``/``EN_US`` → ``en-US``; bare ``en`` stays
``en`` and belongs to the en-US variant). Membership is NEVER widened:
``en-GB`` belongs to no variant; de / sq-std / sq-gheg stay separated.
Legacy stored rows match without recreation. The content_key duplicate
contract is untouched: identical text under en + en-US is ONE duplicate
(409, nothing written) — inclusion tests therefore use DISTINCT texts.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from app.models.agent import AgentExample
from app.services.training_studio import (
    language_belongs_to_variant,
    normalize_language_tag,
    validate_items,
)
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession


async def _make_agent(
    client: Any, admin_session: dict[str, str], db_session: AsyncSession
) -> tuple[uuid.UUID, uuid.UUID]:
    created = client.post(
        "/api/v1/agents",
        headers=admin_session,
        json={
            "name": f"N1Lang {uuid.uuid4().hex[:8]}",
            "system_prompt": "clean",
            "default_language": "de",
        },
    )
    assert created.status_code == 201, created.text
    from app.models.agent import Agent

    aid = uuid.UUID(created.json()["id"])
    agent = (
        await db_session.execute(select(Agent).where(Agent.id == aid))
    ).scalar_one()
    return aid, agent.tenant_id


async def _seed_example(
    db_session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    agent_id: uuid.UUID,
    customer: str,
    assistant: str,
    language: str,
    status: str = "approved",
) -> AgentExample:
    """Direct ORM row — bypasses the schema canonicalizer, which is exactly
    how legacy non-canonical tags (``en-us``) exist in owner databases."""
    row = AgentExample(
        tenant_id=tenant_id,
        agent_id=agent_id,
        customer_says=customer,
        assistant_should_say=assistant,
        language=language,
        status=status,
    )
    db_session.add(row)
    await db_session.commit()
    await db_session.refresh(row)
    return row


def _dataset_name(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:8]}"


class TestCanonicalPolicyUnits:
    def test_normalize_language_tag_table(self) -> None:
        table = {
            "en": "en",
            "EN": "en",
            "en-US": "en-US",
            "en-us": "en-US",
            "EN-US": "en-US",
            "en_US": "en-US",
            " en-us ": "en-US",
            "de": "de",
            "DE": "de",
            "sq": "sq",
            "gheg": "gheg",
            "Gheg": "gheg",
            "en-GB": "en-GB",  # canonicalizes to itself — membership unchanged
            "": "",
        }
        for raw, expected in table.items():
            assert normalize_language_tag(raw) == expected, raw
        assert normalize_language_tag(None) == ""

    def test_membership_is_never_widened(self) -> None:
        assert language_belongs_to_variant("en-us", "en-US") is True
        assert language_belongs_to_variant("en", "en-US") is True
        assert language_belongs_to_variant("EN_US", "en-US") is True
        assert language_belongs_to_variant("en-GB", "en-US") is False
        assert language_belongs_to_variant("de", "en-US") is False
        assert language_belongs_to_variant("DE", "de") is True
        assert language_belongs_to_variant("sq", "sq-std") is True
        assert language_belongs_to_variant("gheg", "sq-std") is False
        assert language_belongs_to_variant("sq", "sq-gheg") is False
        assert language_belongs_to_variant("gheg", "sq-gheg") is True

    def test_validate_items_canonicalizes_and_refuses_non_members(self) -> None:
        report = validate_items(
            [
                {"kind": "text", "customer_says": "a one", "assistant_should_say": "b one", "language": "en-us"},
                {"kind": "text", "customer_says": "a two", "assistant_should_say": "b two", "language": "EN_US"},
                {"kind": "text", "customer_says": "a three", "assistant_should_say": "b three", "language": "en"},
                {"kind": "text", "customer_says": "a four", "assistant_should_say": "b four", "language": "en-GB"},
                {"kind": "text", "customer_says": "a five", "assistant_should_say": "b five"},
            ],
            variant="en-US",
            modality="text",
        )
        langs = [v["language"] for v in report["valid"]]
        # en-us + EN_US canonicalize to en-US; bare en stays en; missing
        # language gets the variant's deterministic first tag ("en")
        assert langs == ["en-US", "en-US", "en", "en"]
        assert len(report["invalid"]) == 1
        assert "does not belong to variant 'en-US'" in report["invalid"][0]["reason"]
        assert report["counts"] == {"submitted": 5, "valid": 4, "invalid": 1, "duplicates": 0}


class TestCreateUpdateCanonicalization:
    @pytest.mark.asyncio
    async def test_create_and_update_store_canonical_tags(
        self, client: Any, admin_session: dict[str, str], db_session: AsyncSession
    ) -> None:
        aid, _tenant = await _make_agent(client, admin_session, db_session)
        created = client.post(
            f"/api/v1/agents/{aid}/examples",
            headers=admin_session,
            json={
                "customer_says": "What are your opening hours?",
                "assistant_should_say": "We open at nine.",
                "language": "EN_US",
                "status": "approved",
            },
        )
        assert created.status_code == 201, created.text
        assert created.json()["language"] == "en-US"
        example_id = created.json()["id"]

        row = (
            await db_session.execute(
                select(AgentExample).where(AgentExample.id == uuid.UUID(example_id))
            )
        ).scalar_one()
        assert row.language == "en-US", "stored tag must be canonical, not lowercased"

        patched = client.patch(
            f"/api/v1/agents/{aid}/examples/{example_id}",
            headers=admin_session,
            json={"language": "en"},
        )
        assert patched.status_code == 200, patched.text
        assert patched.json()["language"] == "en"

        patched = client.patch(
            f"/api/v1/agents/{aid}/examples/{example_id}",
            headers=admin_session,
            json={"language": "En-Us"},
        )
        assert patched.status_code == 200, patched.text
        assert patched.json()["language"] == "en-US", "update path must canonicalize too"


class TestVariantLoadingAcceptance:
    @pytest.mark.asyncio
    async def test_legacy_and_canonical_en_tags_included_with_distinct_texts(
        self, client: Any, admin_session: dict[str, str], db_session: AsyncSession
    ) -> None:
        """en + en-US + legacy en-us/en_US rows (DISTINCT texts) all enter
        the public en-US variant; counts and exported items reflect that."""
        aid, tenant = await _make_agent(client, admin_session, db_session)
        await _seed_example(db_session, tenant_id=tenant, agent_id=aid,
                            customer="When do you close?", assistant="At six.", language="en")
        await _seed_example(db_session, tenant_id=tenant, agent_id=aid,
                            customer="Do you take cards?", assistant="Yes, all major cards.", language="en-US")
        await _seed_example(db_session, tenant_id=tenant, agent_id=aid,
                            customer="Can I park nearby?", assistant="Parking is behind the shop.", language="en-us")
        await _seed_example(db_session, tenant_id=tenant, agent_id=aid,
                            customer="Do you deliver?", assistant="Delivery within the city.", language="en_US")

        name = _dataset_name("N1EnUS")
        created = client.post(
            "/api/v1/training/datasets",
            headers=admin_session,
            json={"agent_id": str(aid), "name": name, "variant": "en-US"},
        )
        assert created.status_code == 201, created.text
        assert created.json()["item_count"] == 4, created.text
        did = created.json()["id"]

        version = client.post(
            f"/api/v1/training/datasets/{did}/versions",
            headers=admin_session,
            json={"notes": "n1"},
        )
        assert version.status_code == 201, version.text
        export = client.get(
            f"/api/v1/training/datasets/{did}/versions/1/export",
            headers=admin_session,
        )
        assert export.status_code == 200, export.text
        langs = sorted(i["language"] for i in export.json()["items"])
        assert langs == ["en", "en-US", "en-US", "en-US"], (
            "legacy en-us/en_US rows export under the canonical en-US tag"
        )

    @pytest.mark.asyncio
    async def test_exclusions_draft_disabled_wrong_agent_wrong_tenant(
        self, client: Any, admin_session: dict[str, str], db_session: AsyncSession
    ) -> None:
        from app.models.tenant import Tenant

        aid, tenant = await _make_agent(client, admin_session, db_session)
        other_aid, _ = await _make_agent(client, admin_session, db_session)
        other_tenant = Tenant(
            name=f"Other {uuid.uuid4().hex[:6]}", slug=f"other-{uuid.uuid4().hex[:10]}"
        )
        db_session.add(other_tenant)
        await db_session.commit()
        await db_session.refresh(other_tenant)

        await _seed_example(db_session, tenant_id=tenant, agent_id=aid,
                            customer="Kept customer text", assistant="Kept assistant text",
                            language="en-us")
        await _seed_example(db_session, tenant_id=tenant, agent_id=aid,
                            customer="Draft normally excluded text", assistant="Draft reply",
                            language="en", status="draft")
        await _seed_example(db_session, tenant_id=tenant, agent_id=aid,
                            customer="Disabled normally excluded", assistant="Disabled reply",
                            language="en-US", status="disabled")
        await _seed_example(db_session, tenant_id=tenant, agent_id=other_aid,
                            customer="Wrong agent normally excluded", assistant="Wrong agent reply",
                            language="en")
        await _seed_example(db_session, tenant_id=other_tenant.id, agent_id=aid,
                            customer="Wrong tenant normally excluded", assistant="Wrong tenant reply",
                            language="en")

        created = client.post(
            "/api/v1/training/datasets",
            headers=admin_session,
            json={"agent_id": str(aid), "name": _dataset_name("N1Excl"), "variant": "en-US"},
        )
        assert created.status_code == 201, created.text
        assert created.json()["item_count"] == 1, (
            f"only the approved same-agent same-tenant en row counts: {created.text}"
        )
        detail = client.get(
            f"/api/v1/training/datasets/{created.json()['id']}", headers=admin_session
        ).json()
        customers = {i["customer_says"] for i in detail["items"]}
        assert customers == {"Kept customer text"}

    @pytest.mark.asyncio
    async def test_de_sq_gheg_remain_separated(
        self, client: Any, admin_session: dict[str, str], db_session: AsyncSession
    ) -> None:
        aid, tenant = await _make_agent(client, admin_session, db_session)
        await _seed_example(db_session, tenant_id=tenant, agent_id=aid,
                            customer="Wann öffnen Sie?", assistant="Um neun Uhr.", language="de")
        await _seed_example(db_session, tenant_id=tenant, agent_id=aid,
                            customer="Kur e hapni?", assistant="Në nëntë.", language="sq")
        await _seed_example(db_session, tenant_id=tenant, agent_id=aid,
                            customer="Kur e hapni ju?", assistant="Nën nëntë.", language="gheg")
        await _seed_example(db_session, tenant_id=tenant, agent_id=aid,
                            customer="What time open?", assistant="At nine.", language="en-US")

        expectations = {
            "de": {"de"},
            "sq-std": {"sq"},
            "sq-gheg": {"gheg"},
            "en-US": {"en-US"},
        }
        for variant, expected_langs in expectations.items():
            created = client.post(
                "/api/v1/training/datasets",
                headers=admin_session,
                json={
                    "agent_id": str(aid),
                    "name": _dataset_name(f"N1-{variant}"),
                    "variant": variant,
                },
            )
            assert created.status_code == 201, (variant, created.text)
            assert created.json()["item_count"] == 1, (variant, created.text)
            detail = client.get(
                f"/api/v1/training/datasets/{created.json()['id']}",
                headers=admin_session,
            ).json()
            assert {i["language"] for i in detail["items"]} == expected_langs, variant

    @pytest.mark.asyncio
    async def test_identical_text_under_en_and_enus_is_still_one_duplicate_409(
        self, client: Any, admin_session: dict[str, str], db_session: AsyncSession
    ) -> None:
        """The duplicate contract is UNCHANGED: content_key is text-based,
        so the same pair tagged en + en-US is a duplicate → 409 with NO
        dataset written. Language canonicalization must not silently drop
        one to dodge the error, nor change content-key identity."""
        aid, tenant = await _make_agent(client, admin_session, db_session)
        await _seed_example(db_session, tenant_id=tenant, agent_id=aid,
                            customer="Same customer text", assistant="Same assistant text",
                            language="en")
        await _seed_example(db_session, tenant_id=tenant, agent_id=aid,
                            customer="Same customer text", assistant="Same assistant text",
                            language="en-US")

        before = client.get(
            "/api/v1/training/datasets", headers=admin_session, params={"agent_id": str(aid)}
        ).json()
        resp = client.post(
            "/api/v1/training/datasets",
            headers=admin_session,
            json={"agent_id": str(aid), "name": _dataset_name("N1Dup"), "variant": "en-US"},
        )
        assert resp.status_code == 409, resp.text
        assert "duplicate" in str(resp.json()["error"]["message"]).lower()
        after = client.get(
            "/api/v1/training/datasets", headers=admin_session, params={"agent_id": str(aid)}
        ).json()
        assert {d["name"] for d in before} == {d["name"] for d in after}, (
            "a duplicate-conflicted creation must write no dataset row"
        )

    @pytest.mark.asyncio
    async def test_example_list_filter_matches_canonically(
        self, client: Any, admin_session: dict[str, str], db_session: AsyncSession
    ) -> None:
        aid, tenant = await _make_agent(client, admin_session, db_session)
        await _seed_example(db_session, tenant_id=tenant, agent_id=aid,
                            customer="Legacy filter text one", assistant="Reply one", language="en-us")
        await _seed_example(db_session, tenant_id=tenant, agent_id=aid,
                            customer="Bare en filter text", assistant="Reply two", language="en")

        us = client.get(
            f"/api/v1/agents/{aid}/examples",
            headers=admin_session,
            params={"language": "EN-US"},
        )
        assert us.status_code == 200, us.text
        assert {r["customer_says"] for r in us.json()} == {"Legacy filter text one"}

        bare = client.get(
            f"/api/v1/agents/{aid}/examples",
            headers=admin_session,
            params={"language": "en"},
        )
        assert bare.status_code == 200, bare.text
        assert {r["customer_says"] for r in bare.json()} == {"Bare en filter text"}
