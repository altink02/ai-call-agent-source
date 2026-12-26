"""V2.2 Checkpoint 6 — Training Studio foundation (Phase G).

Honest taxonomy (no fake fine-tuning), deterministic splits, dedup and
validation, immutable versions with checksums, portable exports, and the
objective evaluation-run comparison. No training is executed anywhere in
this file — by design.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from app.models.agent import AgentExample
from app.models.eval import EvaluationResult, EvaluationRun, RunStatus
from app.services.training_studio import (
    TAXONOMY,
    VARIANT_LANGUAGES,
    assign_splits,
    canonical_checksum,
    content_key,
    items_from_examples,
    snapshot_payload,
    validate_items,
)
from sqlalchemy.ext.asyncio import AsyncSession


@pytest.fixture
def sample_items() -> list[dict[str, Any]]:
    return [
        {"kind": "text", "customer_says": "Hallo!", "assistant_should_say": "Guten Tag."},
        {"kind": "text", "customer_says": "what are your hours", "assistant_should_say": "We open at 9."},
    ]


class TestTaxonomyHonesty:
    """The four methods must be labelled truthfully — especially the fourth."""

    def test_fine_tuning_is_declared_unavailable_with_a_reason(self) -> None:
        fine = next(m for m in TAXONOMY if m["key"] == "weight_fine_tuning")
        assert fine["available"] is False
        reason = fine["unavailable_reason"].lower()
        assert "not" in reason or "no training" in reason
        assert "fake" in reason or "simulated" in reason

    def test_the_three_available_methods_are_marked_available(self) -> None:
        for key in ("prompt_config", "knowledge_retrieval", "approved_example_learning"):
            method = next(m for m in TAXONOMY if m["key"] == key)
            assert method["available"] is True, key
            assert method["description"], key

    def test_knowledge_is_not_described_as_training(self) -> None:
        knowledge = next(m for m in TAXONOMY if m["key"] == "knowledge_retrieval")
        assert "not training" in knowledge["description"].lower()

    def test_variants_keep_standard_and_gheg_albanian_separate(self) -> None:
        assert set(VARIANT_LANGUAGES) == {"de", "en-US", "sq-std", "sq-gheg"}
        std = set(VARIANT_LANGUAGES["sq-std"])
        gheg = set(VARIANT_LANGUAGES["sq-gheg"])
        assert std.isdisjoint(gheg), "Standard and Kosovo/Gheg must never share a variant"

    def test_american_english_variant_exists(self) -> None:
        assert "en" in VARIANT_LANGUAGES["en-US"]


class TestServiceUnits:
    def test_content_key_ignores_case_punctuation_and_spacing(self) -> None:
        assert content_key("Hallo, Welt!", "hallo  welt.") == content_key(
            "hallo welt", "HALLO WELT"
        )
        assert content_key("a", "b") != content_key("b", "a"), "order matters"

    def test_validate_rejects_empty_and_wrong_variant(
        self, sample_items: list[dict[str, Any]]
    ) -> None:
        items = [
            *sample_items,
            {"kind": "text", "customer_says": "", "assistant_should_say": "x"},
            {"kind": "text", "customer_says": "përshëndetje",
             "assistant_should_say": "tung", "language": "sq"},
        ]
        report = validate_items(items, variant="de", modality="text")
        assert report["counts"]["valid"] == 2
        reasons = {i["reason"] for i in report["invalid"]}
        assert any("empty" in r for r in reasons)
        assert any("does not belong to variant" in r for r in reasons)

    def test_audio_requires_explicit_authorization(self) -> None:
        rec = str(uuid.uuid4())
        report = validate_items(
            [
                {"kind": "audio", "customer_says": "hi", "assistant_should_say": "hello",
                 "recording_id": rec},
                {"kind": "audio", "customer_says": "hi", "assistant_should_say": "hello",
                 "recording_id": rec, "authorized": True},
            ],
            variant="de",
            modality="audio",
        )
        assert report["counts"]["valid"] == 1
        assert report["audio_missing_authorization"] == [0]
        assert any("authorization" in i["reason"] for i in report["invalid"])

    def test_duplicates_against_existing_keys_are_flagged(
        self, sample_items: list[dict[str, Any]]
    ) -> None:
        key = content_key(sample_items[0]["customer_says"], sample_items[0]["assistant_should_say"])
        report = validate_items(sample_items, variant="de", modality="text", existing_keys={key})
        assert report["counts"]["duplicates"] == 1
        assert report["counts"]["valid"] == 1

    def test_split_is_deterministic_and_covers_every_item(self) -> None:
        items = [
            {"content_key": f"k{i}", "customer_says": str(i), "assistant_should_say": str(i)}
            for i in range(40)
        ]
        a = assign_splits(items, seed="seed-1", eval_ratio=0.25)
        b = assign_splits(items, seed="seed-1", eval_ratio=0.25)
        assert [x["split"] for x in a] == [x["split"] for x in b]
        assert len(a) == 40
        assert all(x["split"] in ("train", "eval") for x in a)
        # different seed must actually reshuffle something
        c = assign_splits(items, seed="seed-2", eval_ratio=0.25)
        assert [x["split"] for x in c] != [x["split"] for x in a]

    def test_split_rejects_impossible_ratios(self) -> None:
        with pytest.raises(Exception, match="eval_ratio"):
            assign_splits([], seed="s", eval_ratio=0.0)
        with pytest.raises(Exception, match="eval_ratio"):
            assign_splits([], seed="s", eval_ratio=1.0)

    def test_snapshot_payload_is_honest_and_checksummed(self) -> None:
        from app.models.training import TrainingDataset, TrainingDatasetItem

        ds = TrainingDataset(
            tenant_id=uuid.uuid4(),
            agent_id=uuid.uuid4(),
            name="Demo",
            description="",
            variant="sq-gheg",
            modality="text",
            split_seed="s",
            eval_ratio=0.2,
        )
        item = TrainingDatasetItem(
            dataset_id=ds.id,
            tenant_id=ds.tenant_id,
            kind="text",
            content_key="abc",
            split="train",
            customer_says="tungjatjeta",
            assistant_should_say="mirëdita",
            language="gheg",
        )
        doc = snapshot_payload(ds, [item], version=1)
        assert doc["format"] == "aca-training-dataset"
        assert doc["method"]["weight_fine_tuning_available"] is False
        assert "not weight fine-tuning" in doc["method"]["statement"]
        assert doc["checksum_sha256"] == canonical_checksum(doc["items"])
        assert doc["split"] == {"train": 1, "eval": 0}

    def test_audio_items_export_reference_not_embed(self) -> None:
        from app.models.training import TrainingDataset, TrainingDatasetItem

        ds = TrainingDataset(
            tenant_id=uuid.uuid4(),
            agent_id=uuid.uuid4(),
            name="A",
            description="",
            variant="de",
            modality="audio",
            split_seed="s",
            eval_ratio=0.2,
        )
        item = TrainingDatasetItem(
            dataset_id=ds.id,
            tenant_id=ds.tenant_id,
            kind="audio",
            content_key="x",
            split="eval",
            customer_says="",
            assistant_should_say="",
            language="de",
            audio_authorized=True,
            recording_id=uuid.uuid4(),
            recording_checksum="deadbeef",
        )
        doc = snapshot_payload(ds, [item], version=1)
        audio = doc["items"][0]["audio"]
        assert audio["authorized"] is True
        assert audio["embedded"] is False
        assert "NOT part of this export" in audio["note"]

    def test_items_from_examples_carries_source_ids(self) -> None:
        ex = AgentExample(
            tenant_id=uuid.uuid4(),
            agent_id=uuid.uuid4(),
            customer_says="hi",
            assistant_should_say="hello",
            language="gheg",
            status="approved",
        )
        items = items_from_examples([ex])
        assert items[0]["kind"] == "text"
        assert items[0]["language"] == "gheg"
        assert items[0]["audio_authorized"] is False


class TestDatasetApi:
    @pytest.fixture
    async def agent_id(self, client: Any, admin_session: dict[str, str], db_session: AsyncSession):
        created = client.post(
            "/api/v1/agents",
            headers=admin_session,
            json={
                # unique per test — agent names are unique per tenant and the
                # tenant is shared across the module
                "name": f"Training Studio Probe {uuid.uuid4().hex[:8]}",
                "system_prompt": "clean",
                "default_language": "de",
            },
        )
        assert created.status_code == 201, created.text
        aid = uuid.UUID(created.json()["id"])

        rows = [
            # variant sq-gheg members
            ("Tungjatjeta, si jeni?", "Mirëdita, jam mirë.", "gheg", "approved"),
            ("A po vini nesër?", "Po, vij nesër.", "gheg", "approved"),
            # sq-std member — must NOT leak into the gheg dataset
            ("Mirëdita, a keni orar?", "Hëna deri të premten 9-17.", "sq", "approved"),
            # draft gheg — excluded by status
            ("Draft", "Draft", "gheg", "draft"),
            # de member
            ("Guten Tag", "Wie kann ich helfen?", "de", "approved"),
        ]
        from app.models.agent import Agent
        from sqlalchemy import select

        agent = (
            await db_session.execute(select(Agent).where(Agent.id == aid))
        ).scalar_one()
        for says, should, lang, status in rows:
            db_session.add(
                AgentExample(
                    tenant_id=agent.tenant_id,
                    agent_id=aid,
                    customer_says=says,
                    assistant_should_say=should,
                    language=lang,
                    status=status,
                )
            )
        await db_session.commit()
        return aid, agent.tenant_id

    def test_taxonomy_endpoint(
        self, client: Any, admin_session: dict[str, str]
    ) -> None:
        resp = client.get("/api/v1/training/taxonomy", headers=admin_session)
        assert resp.status_code == 200, resp.text
        body = resp.json()
        methods = {m["key"]: m for m in body["methods"]}
        assert methods["weight_fine_tuning"]["available"] is False
        assert body["no_training_execution"]
        variants = {v["key"] for v in body["variants"]}
        assert {"de", "en-US", "sq-std", "sq-gheg"} <= variants

    def test_create_dataset_is_variant_confined_and_split(
        self, client: Any, admin_session: dict[str, str], agent_id
    ) -> None:
        aid, _ = agent_id
        resp = client.post(
            "/api/v1/training/datasets",
            headers=admin_session,
            json={
                "agent_id": str(aid),
                "name": "Gheg set",
                "variant": "sq-gheg",
                "eval_ratio": 0.5,
                "split_seed": "fixed-seed",
            },
        )
        assert resp.status_code == 201, resp.text
        body = resp.json()
        assert body["variant"] == "sq-gheg"
        # only the two approved gheg examples qualify (sq/draft/de excluded)
        assert body["item_count"] == 2
        assert body["eval_count"] in (0, 1, 2)

        detail = client.get(
            f"/api/v1/training/datasets/{body['id']}", headers=admin_session
        ).json()
        langs = {i["language"] for i in detail["items"]}
        assert langs == {"gheg"}, f"squ-std/de leaked into gheg dataset: {langs}"
        assert all(i["split"] in ("train", "eval") for i in detail["items"])

    def test_duplicate_dataset_name_conflicts(
        self, client: Any, admin_session: dict[str, str], agent_id
    ) -> None:
        aid, _ = agent_id
        payload = {"agent_id": str(aid), "name": "Dup", "variant": "sq-gheg"}
        first = client.post("/api/v1/training/datasets", headers=admin_session, json=payload)
        assert first.status_code == 201, first.text
        second = client.post("/api/v1/training/datasets", headers=admin_session, json=payload)
        assert second.status_code == 409, second.text

    def test_unknown_variant_is_rejected(
        self, client: Any, admin_session: dict[str, str], agent_id
    ) -> None:
        aid, _ = agent_id
        resp = client.post(
            "/api/v1/training/datasets",
            headers=admin_session,
            json={"agent_id": str(aid), "name": "X", "variant": "fr"},
        )
        assert resp.status_code == 400, resp.text

    def test_validate_endpoint_is_a_dry_run(
        self, client: Any, admin_session: dict[str, str], agent_id
    ) -> None:
        aid, _ = agent_id
        created = client.post(
            "/api/v1/training/datasets",
            headers=admin_session,
            json={"agent_id": str(aid), "name": "DryRun", "variant": "sq-gheg"},
        ).json()
        report = client.post(
            f"/api/v1/training/datasets/{created['id']}/validate",
            headers=admin_session,
            json={
                "items": [
                    {"kind": "text", "customer_says": "re", "assistant_should_say": "ply"},
                    {"kind": "text", "customer_says": "", "assistant_should_say": "x"},
                ]
            },
        ).json()
        assert report["counts"]["valid"] == 1
        assert report["counts"]["invalid"] == 1
        detail = client.get(
            f"/api/v1/training/datasets/{created['id']}", headers=admin_session
        ).json()
        assert detail["item_count"] == 2  # unchanged — validate wrote nothing

    def test_append_items_updates_counts_and_rejects_unauthorized_audio(
        self, client: Any, admin_session: dict[str, str], agent_id
    ) -> None:
        aid, _ = agent_id
        created = client.post(
            "/api/v1/training/datasets",
            headers=admin_session,
            json={"agent_id": str(aid), "name": "Append", "variant": "sq-gheg",
                  "modality": "mixed"},
        ).json()
        did = created["id"]

        # unauthorized audio must be refused outright (appended == 0)
        bad = client.post(
            f"/api/v1/training/datasets/{did}/items",
            headers=admin_session,
            json={
                "items": [
                    {"kind": "audio", "customer_says": "hej", "assistant_should_say": "hej",
                     "recording_id": str(uuid.uuid4())}
                ]
            },
        ).json()
        assert bad["appended"] == 0
        assert bad["report"]["audio_missing_authorization"] == [0]

        # authorized audio + a text item append fine
        good = client.post(
            f"/api/v1/training/datasets/{did}/items",
            headers=admin_session,
            json={
                "items": [
                    {"kind": "audio", "customer_says": "hej", "assistant_should_say": "hej",
                     "recording_id": str(uuid.uuid4()), "authorized": True,
                     "recording_checksum": "cafe"},
                    {"kind": "text", "customer_says": "si je", "assistant_should_say": "jam mire"},
                ]
            },
        ).json()
        assert good["appended"] == 2, good
        detail = client.get(f"/api/v1/training/datasets/{did}", headers=admin_session).json()
        assert detail["item_count"] == created["item_count"] + 2
        audio_rows = [i for i in detail["items"] if i["kind"] == "audio"]
        assert audio_rows and audio_rows[0]["audio_authorized"] is True

    def test_versions_snapshot_and_export_are_checksummed(
        self, client: Any, admin_session: dict[str, str], agent_id
    ) -> None:
        aid, _ = agent_id
        created = client.post(
            "/api/v1/training/datasets",
            headers=admin_session,
            json={"agent_id": str(aid), "name": "Versioned", "variant": "sq-gheg"},
        ).json()
        did = created["id"]

        v1 = client.post(
            f"/api/v1/training/datasets/{did}/versions",
            headers=admin_session,
            json={"notes": "first"},
        )
        assert v1.status_code == 201, v1.text
        assert v1.json()["version"] == 1

        v2 = client.post(
            f"/api/v1/training/datasets/{did}/versions",
            headers=admin_session,
            json={},
        ).json()
        assert v2["version"] == 2

        export = client.get(
            f"/api/v1/training/datasets/{did}/versions/1/export",
            headers=admin_session,
        )
        assert export.status_code == 200, export.text
        assert "attachment" in export.headers.get("content-disposition", "")
        doc = export.json()
        assert doc["format"] == "aca-training-dataset"
        assert doc["method"]["used"] == "approved_example_learning"
        assert doc["method"]["weight_fine_tuning_available"] is False
        assert doc["checksum_sha256"] == canonical_checksum(doc["items"])
        assert doc["checksum_sha256"] == v1.json()["checksum_sha256"]

        missing = client.get(
            f"/api/v1/training/datasets/{did}/versions/99/export",
            headers=admin_session,
        )
        assert missing.status_code == 404

    @pytest.mark.asyncio
    async def test_compare_endpoint(
        self, client: Any, admin_session: dict[str, str], db_session: AsyncSession, agent_id
    ) -> None:
        aid, tenant = agent_id
        left = EvaluationRun(
            tenant_id=tenant, agent_id=aid, status=RunStatus.PASSED, score=0.8,
            total_cases=2, passed=2, failed=0,
        )
        right = EvaluationRun(
            tenant_id=tenant, agent_id=aid, status=RunStatus.FAILED, score=0.5,
            total_cases=2, passed=1, failed=1,
        )
        db_session.add_all([left, right])
        await db_session.commit()
        for run, scores in ((left, [0.9, 0.7]), (right, [0.9, 0.1])):
            for idx, score in enumerate(scores):
                db_session.add(
                    EvaluationResult(
                        run_id=run.id,
                        case_key=f"case-{idx}",
                        status=RunStatus.PASSED if score > 0.5 else RunStatus.FAILED,
                        score=score,
                    )
                )
        await db_session.commit()

        resp = client.get(
            "/api/v1/training/compare",
            params={"left": str(left.id), "right": str(right.id)},
            headers=admin_session,
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        comp = body["comparison"]
        assert body["left"]["run_id"] == str(left.id)
        assert comp["regressions"] == ["case-1"]
        assert comp["unchanged"] == ["case-0"]
        assert comp["right_mean"] < comp["left_mean"]
        assert "not a training effect" in body["note"]


class TestCreateDeduplication:
    """Audit C5 — duplicates must fail AT creation (409), never slip into a
    dataset to be discovered later by validation. Append/import share the
    same canonical content_key dedup and skip (with a report) instead."""

    async def _make_agent(
        self, client: Any, admin_session: dict[str, str], db_session: AsyncSession
    ) -> tuple[uuid.UUID, uuid.UUID]:
        created = client.post(
            "/api/v1/agents",
            headers=admin_session,
            json={
                "name": f"CreateDedup {uuid.uuid4().hex[:8]}",
                "system_prompt": "clean",
                "default_language": "de",
            },
        )
        assert created.status_code == 201, created.text
        aid = uuid.UUID(created.json()["id"])
        from app.models.agent import Agent
        from sqlalchemy import select

        agent = (
            await db_session.execute(select(Agent).where(Agent.id == aid))
        ).scalar_one()
        return aid, agent.tenant_id

    async def _approve(
        self,
        db_session: AsyncSession,
        tenant_id: uuid.UUID,
        agent_id: uuid.UUID,
        says: str,
        should: str,
        language: str = "gheg",
    ) -> None:
        db_session.add(
            AgentExample(
                tenant_id=tenant_id,
                agent_id=agent_id,
                customer_says=says,
                assistant_should_say=should,
                language=language,
                status="approved",
            )
        )
        await db_session.commit()

    async def test_duplicate_approved_examples_conflict_and_write_nothing(
        self, client: Any, admin_session: dict[str, str], db_session: AsyncSession
    ) -> None:
        """Two identical approved pairs →409 and NO dataset row — a failed
        creation must not commit anything."""
        aid, tenant = await self._make_agent(client, admin_session, db_session)
        await self._approve(db_session, tenant, aid, "A po vini nesër?", "Po, vij nesër.")
        await self._approve(db_session, tenant, aid, "A po vini nesër?", "Po, vij nesër.")

        before = client.get("/api/v1/training/datasets", headers=admin_session).json()
        names_before = {d["name"] for d in before}

        resp = client.post(
            "/api/v1/training/datasets",
            headers=admin_session,
            json={
                "agent_id": str(aid),
                "name": "DupApproved",
                "variant": "sq-gheg",
            },
        )
        assert resp.status_code == 409, resp.text
        assert "duplicate" in str(resp.json()["error"]["message"]).lower()

        after = client.get("/api/v1/training/datasets", headers=admin_session).json()
        assert "DupApproved" not in {d["name"] for d in after}
        assert names_before == {d["name"] for d in after}, (
            "failed creation must not leave a dataset row behind"
        )

    async def test_unique_examples_create_with_exact_content_keys(
        self, client: Any, admin_session: dict[str, str], db_session: AsyncSession
    ) -> None:
        """Integrity: item_count/eval_count match the stored rows and every
        stored content_key equals content_key(customer, assistant)."""
        aid, tenant = await self._make_agent(client, admin_session, db_session)
        await self._approve(db_session, tenant, aid, "Tungjatjeta!", "Mirëdita.")
        await self._approve(db_session, tenant, aid, "Sa kushton?", "Paqso.")

        resp = client.post(
            "/api/v1/training/datasets",
            headers=admin_session,
            json={"agent_id": str(aid), "name": "UniqueKeys", "variant": "sq-gheg"},
        )
        assert resp.status_code == 201, resp.text
        body = resp.json()
        assert body["item_count"] == 2

        detail = client.get(
            f"/api/v1/training/datasets/{body['id']}", headers=admin_session
        ).json()
        assert len(detail["items"]) == body["item_count"]
        for item in detail["items"]:
            assert item["content_key"] == content_key(
                item["customer_says"], item["assistant_should_say"]
            )
        # eval_count in the payload matches the actual split rows
        eval_rows = sum(1 for i in detail["items"] if i["split"] == "eval")
        assert body["eval_count"] == eval_rows

    async def test_append_skips_and_reports_duplicate_imports(
        self, client: Any, admin_session: dict[str, str], db_session: AsyncSession
    ) -> None:
        """Import path: duplicates against the dataset AND within the batch
        are reported, never appended (same content_key dedup)."""
        aid, tenant = await self._make_agent(client, admin_session, db_session)
        await self._approve(
            db_session, tenant, aid, "Hello there.", "Hi, how can I help?", language="en"
        )
        created = client.post(
            "/api/v1/training/datasets",
            headers=admin_session,
            json={"agent_id": str(aid), "name": "ImportDups", "variant": "en-US"},
        )
        assert created.status_code == 201, created.text
        ds = created.json()
        assert ds["item_count"] == 1

        pair_a = {
            "kind": "text",
            "customer_says": "Hello there.",
            "assistant_should_say": "Hi, how can I help?",
            "language": "en",
        }
        pair_b = {
            "kind": "text",
            "customer_says": "What are your hours?",
            "assistant_should_say": "We are open nine to five.",
            "language": "en",
        }
        # pair_a duplicates the created item; the second pair_a duplicates
        # pair_a inside this very batch
        resp = client.post(
            f"/api/v1/training/datasets/{ds['id']}/items",
            headers=admin_session,
            json={"items": [pair_a, dict(pair_a), pair_b]},
        )
        assert resp.status_code == 201, resp.text
        body = resp.json()
        assert body["appended"] == 1, body  # only pair_b is new
        assert len(body["report"]["duplicates"]) == 2, body["report"]

        detail = client.get(
            f"/api/v1/training/datasets/{ds['id']}", headers=admin_session
        ).json()
        assert len(detail["items"]) == 2  # 1 created + 1 appended, no dupes
        keys = [i["content_key"] for i in detail["items"]]
        assert len(keys) == len(set(keys)), "duplicate content_key stored"

    async def test_multilingual_pairs_are_not_duplicates(
        self, client: Any, admin_session: dict[str, str], db_session: AsyncSession
    ) -> None:
        """Different text in different languages of the same variant is NOT
        a duplicate — only identical normalized pairs are."""
        aid, _tenant = await self._make_agent(client, admin_session, db_session)
        created = client.post(
            "/api/v1/training/datasets",
            headers=admin_session,
            json={"agent_id": str(aid), "name": "Multilingual", "variant": "en-US"},
        )
        assert created.status_code == 201, created.text
        ds = created.json()
        assert ds["item_count"] == 0  # no approved examples seeded

        resp = client.post(
            f"/api/v1/training/datasets/{ds['id']}/items",
            headers=admin_session,
            json={
                "items": [
                    {
                        "kind": "text",
                        "customer_says": "Do you deliver?",
                        "assistant_should_say": "Yes, within the city.",
                        "language": "en",
                    },
                    {
                        "kind": "text",
                        "customer_says": "What are your opening hours?",
                        "assistant_should_say": "Monday to Friday, nine to five.",
                        "language": "en-US",
                    },
                ]
            },
        )
        assert resp.status_code == 201, resp.text
        assert resp.json()["appended"] == 2, resp.json()
        assert resp.json()["report"]["duplicates"] == []

    async def test_failed_creation_does_not_commit(
        self,
        client: Any,
        admin_session: dict[str, str],
        db_session: AsyncSession,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A crash AFTER the dataset row was added but BEFORE commit must
        roll back — no half-created dataset survives."""
        import app.api.v1.training as training_module

        aid, _tenant = await self._make_agent(client, admin_session, db_session)
        await self._approve(db_session, _tenant, aid, "Hi.", "Hello.")

        def boom(*args: Any, **kwargs: Any) -> Any:
            raise RuntimeError("item insert failed (injected)")

        monkeypatch.setattr(training_module, "TrainingDatasetItem", boom)
        with pytest.raises(RuntimeError, match="injected"):
            client.post(
                "/api/v1/training/datasets",
                headers=admin_session,
                json={"agent_id": str(aid), "name": "CrashRow", "variant": "sq-gheg"},
            )
        monkeypatch.undo()

        after = client.get("/api/v1/training/datasets", headers=admin_session).json()
        assert "CrashRow" not in {d["name"] for d in after}, (
            "rolled-back creation left a dataset row behind"
        )

    async def test_cross_tenant_dataset_creation_is_refused(
        self, client: Any, admin_session: dict[str, str], second_tenant: dict[str, Any]
    ) -> None:
        """Authorization: another organisation's owner cannot build a
        dataset from this tenant's agent."""
        listed = client.get("/api/v1/agents", headers=admin_session).json()
        agents = listed.get("items") or listed.get("agents") or []
        assert agents, "need an existing agent for the cross-tenant probe"
        foreign_agent = agents[0]["id"]

        resp = client.post(
            "/api/v1/training/datasets",
            headers=second_tenant["headers"],
            json={"agent_id": foreign_agent, "name": "Sneaky", "variant": "de"},
        )
        assert resp.status_code in (403, 404), resp.text


class TestExportFilenameSafety:
    """Audit F14 — the export filename travels in a header; user-controlled
    dataset names must never inject quotes or CR/LF into Content-Disposition."""

    async def test_hostile_dataset_name_cannot_break_the_header(
        self, client: Any, admin_session: dict[str, str], db_session: AsyncSession
    ) -> None:
        import re as _re
        import uuid as _uuid

        from app.models.agent import Agent
        from sqlalchemy import select

        created = client.post(
            "/api/v1/agents",
            headers=admin_session,
            json={
                "name": f"FilenameSafety {_uuid.uuid4().hex[:8]}",
                "system_prompt": "clean",
                "default_language": "de",
            },
        )
        assert created.status_code == 201, created.text
        aid = _uuid.UUID(created.json()["id"])
        agent = (await db_session.execute(select(Agent).where(Agent.id == aid))).scalar_one()
        # a dataset needs at least one item to snapshot a version from
        db_session.add(
            AgentExample(
                tenant_id=agent.tenant_id,
                agent_id=aid,
                customer_says="Guten Tag",
                assistant_should_say="Wie kann ich helfen?",
                language="de",
                status="approved",
            )
        )
        await db_session.commit()

        hostile = 'evil"\r\nX-Injected: yes\r\n Name'
        ds = client.post(
            "/api/v1/training/datasets",
            headers=admin_session,
            json={"agent_id": str(aid), "name": hostile, "variant": "de"},
        )
        # the name is accepted as DATA (stored verbatim) …
        assert ds.status_code == 201, ds.text
        dataset_id = ds.json()["id"]

        # … but the export header must be stripped of every metacharacter
        version_resp = client.post(
            f"/api/v1/training/datasets/{dataset_id}/versions",
            headers=admin_session,
            json={"notes": "filename safety"},
        )
        assert version_resp.status_code == 201, version_resp.text
        version = version_resp.json()["version"]
        export = client.get(
            f"/api/v1/training/datasets/{dataset_id}/versions/{version}/export",
            headers=admin_session,
        )
        assert export.status_code == 200, export.text
        disposition = export.headers.get("content-disposition", "")
        # CR/LF never survive into the header (the injection vector); the
        # words themselves may remain as inert filename text
        assert "\r" not in disposition and "\n" not in disposition, disposition
        assert disposition.count('"') == 2, disposition
        # filename component only contains the safe charset
        match = _re.search(r'filename="([^"]+)"', disposition)
        assert match, disposition
        assert _re.fullmatch(r"[A-Za-z0-9._-]+\.json", match.group(1)), match.group(1)
        # the hostile name survived as DATA (nothing was silently rewritten)
        detail = client.get(
            f"/api/v1/training/datasets/{dataset_id}", headers=admin_session
        ).json()
        assert detail["name"] == hostile
