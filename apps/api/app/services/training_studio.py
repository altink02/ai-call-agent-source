"""Training Studio foundation (V2.2 Phase G).

The honest taxonomy and the dataset mechanics behind the owner's Training
Studio:

* **Prompt configuration** — instructions/playbook/rules (agent config).
* **Knowledge retrieval** — documents surfaced at answer time.
* **Approved-example learning** — `AgentExample` rows rendered into the
  prompt; this is what datasets version and split. *Nothing is learned
  from unapproved conversations.*
* **Weight fine-tuning** — NOT AVAILABLE in V2.2. No training runtime is
  bundled, no GPU training is authorized, and no fake progress exists here.
  The architecture for a future LoRA/QLoRA path (checkpoints → eval →
  rollback, portable adapter/GGUF manifests) is specified in
  ``docs/TRAINING_STUDIO.md`` and prepared for — never simulated.

Everything in this module is deterministic (split, dedup, checksums) so
evaluation numbers stay comparable across runs and machines.
"""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from typing import Any, Literal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.agent import AgentExample
from app.models.training import (
    TrainingDataset,
    TrainingDatasetItem,
)

#: Language variants — Kosovo/Gheg is kept SEPARATE from Standard Albanian
#: by design (the V2.2 multilingual brief). Each variant maps to the
#: ``AgentExample.language`` values that may enter it.
VARIANT_LANGUAGES: dict[str, tuple[str, ...]] = {
    "de": ("de",),
    "en-US": ("en", "en-US"),
    "sq-std": ("sq",),
    "sq-gheg": ("gheg",),
}

Modality = Literal["text", "audio", "mixed"]
DatasetStatus = Literal["draft", "validated", "archived"]

#: The four learning methods, stated honestly everywhere they surface.
TAXONOMY: list[dict[str, Any]] = [
    {
        "key": "prompt_config",
        "label": "Prompt configuration",
        "available": True,
        "description": (
            "Instructions, playbook and rules in Agent Studio. Changes take "
            "effect on the next conversation — no data leaves the prompt path."
        ),
    },
    {
        "key": "knowledge_retrieval",
        "label": "Knowledge retrieval",
        "available": True,
        "description": (
            "Documents and knowledge bases surfaced at answer time. Adding "
            "knowledge is NOT training — it changes what the agent can look up."
        ),
    },
    {
        "key": "approved_example_learning",
        "label": "Approved-example learning",
        "available": True,
        "description": (
            "Owner-approved examples rendered into the system prompt. "
            "Datasets, splits and versions in this studio operate on exactly "
            "this method. Nothing is learned automatically from unapproved "
            "customer conversations."
        ),
    },
    {
        "key": "weight_fine_tuning",
        "label": "Weight fine-tuning (LoRA/QLoRA)",
        "available": False,
        "unavailable_reason": (
            "No training runtime is bundled and no GPU training is "
            "authorized in V2.2. This studio will not fake progress: no "
            "downloads, no simulated fine-tuning. The checkpoint/eval/"
            "rollback architecture and adapter/GGUF manifest schema are "
            "specified in docs/TRAINING_STUDIO.md for a future opt-in."
        ),
    },
]

_WS_RE = re.compile(r"\s+")
_PUNCT_RE = re.compile(r"[^\w\s]", re.UNICODE)


class TrainingStudioError(ValueError):
    """Domain error with a stable, user-facing code."""


def normalize_for_dedup(text: str) -> str:
    """Lowercase, strip punctuation, collapse whitespace — the dedup key basis."""
    return _WS_RE.sub(" ", _PUNCT_RE.sub("", text.lower())).strip()


def content_key(customer_says: str, assistant_should_say: str) -> str:
    """Stable identity for an item pair (order matters: input → expected)."""
    basis = f"{normalize_for_dedup(customer_says)}\u241f{normalize_for_dedup(assistant_should_say)}"
    return hashlib.sha256(basis.encode("utf-8")).hexdigest()


def deduplicate_by_content_key(
    items: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Split items into unique-first-occurrence and duplicates.

    The ONE canonical content_key dedup used by every path that admits
    items: dataset creation (approved examples), append/import (via
    ``validate_items``'s ``seen``/``existing_keys`` — same key function)
    and any future bulk loader. Order matters: the first occurrence wins.
    """
    seen: set[str] = set()
    unique: list[dict[str, Any]] = []
    duplicates: list[dict[str, Any]] = []
    for item in items:
        key = str(item.get("content_key") or "")
        if not key:
            key = content_key(
                str(item.get("customer_says", "")), str(item.get("assistant_should_say", ""))
            )
        if key in seen:
            duplicates.append(item)
            continue
        seen.add(key)
        unique.append(item)
    return unique, duplicates


def validate_items(
    items: list[dict[str, Any]],
    *,
    variant: str,
    modality: str,
    existing_keys: set[str] | None = None,
) -> dict[str, Any]:
    """Validate a batch of candidate items (import path).

    Returns ``{valid, invalid, duplicates, audio_missing_authorization}`` —
    a report the UI can render verbatim. Audio items REQUIRE
    ``authorized: true`` plus a resolvable ``recording_id``; text items
    require both sides of the pair. Nothing is silently dropped: every
    rejected index carries a reason.
    """
    if variant not in VARIANT_LANGUAGES:
        raise TrainingStudioError(f"unknown variant: {variant}")
    allowed_langs = set(VARIANT_LANGUAGES[variant])
    existing = set(existing_keys or ())
    valid: list[dict[str, Any]] = []
    invalid: list[dict[str, Any]] = []
    duplicates: list[dict[str, Any]] = []
    audio_missing: list[int] = []
    seen: set[str] = set()

    for idx, raw in enumerate(items):
        if not isinstance(raw, dict):
            invalid.append({"index": idx, "reason": "not_an_object"})
            continue
        kind = str(raw.get("kind", "text"))
        if kind not in ("text", "audio"):
            invalid.append({"index": idx, "reason": f"unknown kind: {kind}"})
            continue
        if kind == "audio" and raw.get("authorized") is not True:
            # authorization is the fundamental gate — report it before any
            # modality complaint so the owner sees WHY the item was refused
            audio_missing.append(idx)
            invalid.append(
                {"index": idx, "reason": "audio item without explicit authorization"}
            )
            continue
        if kind == "audio" and modality == "text":
            invalid.append({"index": idx, "reason": "audio item in a text-only dataset"})
            continue
        if kind == "audio" and not raw.get("recording_id"):
            invalid.append({"index": idx, "reason": "audio item without recording_id"})
            continue
        customer = str(raw.get("customer_says", "") or "").strip()
        assistant = str(raw.get("assistant_should_say", "") or "").strip()
        if kind == "text" and (not customer or not assistant):
            invalid.append({"index": idx, "reason": "empty customer_says/assistant_should_say"})
            continue
        language = str(raw.get("language", "") or "").strip()
        if language and language not in allowed_langs:
            invalid.append(
                {
                    "index": idx,
                    "reason": f"language '{language}' does not belong to variant '{variant}'",
                }
            )
            continue
        key = content_key(customer, assistant)
        if key in existing or key in seen:
            duplicates.append({"index": idx, "duplicate_of": key})
            continue
        seen.add(key)
        valid.append(
            {
                "kind": kind,
                "content_key": key,
                "customer_says": customer,
                "assistant_should_say": assistant,
                "language": language or next(iter(allowed_langs)),
                "scenario": str(raw.get("scenario", "general") or "general"),
                "origin": str(raw.get("origin", "manual") or "manual"),
                "audio_authorized": kind == "audio",
                "recording_id": str(raw.get("recording_id") or "") or None,
                "recording_checksum": str(raw.get("recording_checksum") or "") or None,
            }
        )

    return {
        "valid": valid,
        "invalid": invalid,
        "duplicates": duplicates,
        "audio_missing_authorization": audio_missing,
        "counts": {
            "submitted": len(items),
            "valid": len(valid),
            "invalid": len(invalid),
            "duplicates": len(duplicates),
        },
    }


def assign_splits(
    keyed_items: list[dict[str, Any]], *, seed: str, eval_ratio: float
) -> list[dict[str, Any]]:
    """Tag every item train/eval deterministically.

    Bucketing hashes ``seed:content_key`` into 1000 buckets; the first
    ``eval_ratio * 1000`` buckets are eval. Every item lands in exactly one
    split; the same seed always yields the identical partition.
    """
    if not 0.0 < eval_ratio < 1.0:
        raise TrainingStudioError("eval_ratio must be between 0 and 1 (exclusive)")
    cutoff = int(eval_ratio * 1000)
    out: list[dict[str, Any]] = []
    for item in keyed_items:
        digest = hashlib.sha256(
            f"{seed}:{item['content_key']}".encode()
        ).digest()
        bucket = int.from_bytes(digest[:4], "big") % 1000
        tagged = dict(item)
        tagged["split"] = "eval" if bucket < cutoff else "train"
        out.append(tagged)
    return out


async def load_approved_examples(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    agent_id: uuid.UUID,
    variant: str,
) -> list[AgentExample]:
    """Approved examples whose language belongs to the variant — no drafts,
    no disabled rows, no cross-variant leakage."""
    if variant not in VARIANT_LANGUAGES:
        raise TrainingStudioError(f"unknown variant: {variant}")
    langs = list(VARIANT_LANGUAGES[variant])
    rows = (
        (
            await db.execute(
                select(AgentExample).where(
                    AgentExample.tenant_id == tenant_id,
                    AgentExample.agent_id == agent_id,
                    AgentExample.status == "approved",
                    AgentExample.language.in_(langs),
                )
            )
        )
        .scalars()
        .all()
    )
    return list(rows)


def items_from_examples(examples: list[AgentExample]) -> list[dict[str, Any]]:
    """Text items from approved examples (the only source for auto-build)."""
    out: list[dict[str, Any]] = []
    for ex in examples:
        out.append(
            {
                "kind": "text",
                "content_key": content_key(ex.customer_says, ex.assistant_should_say),
                "customer_says": ex.customer_says,
                "assistant_should_say": ex.assistant_should_say,
                "language": ex.language,
                "scenario": ex.scenario,
                "origin": ex.origin,
                "audio_authorized": False,
                "recording_id": None,
                "recording_checksum": None,
                "source_example_id": str(ex.id),
            }
        )
    return out


def canonical_checksum(payload: Any) -> str:
    """sha256 over canonical JSON (sorted keys, no whitespace) — the export
    integrity anchor recorded in each version row."""
    blob = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def snapshot_payload(
    dataset: TrainingDataset,
    items: list[TrainingDatasetItem],
    *,
    version: int,
) -> dict[str, Any]:
    """Portable, honest export document for one dataset version."""
    split_counts = {"train": 0, "eval": 0}
    serial_items: list[dict[str, Any]] = []
    for it in items:
        split_counts[it.split] = split_counts.get(it.split, 0) + 1
        entry: dict[str, Any] = {
            "kind": it.kind,
            "split": it.split,
            "customer_says": it.customer_says,
            "assistant_should_say": it.assistant_should_say,
            "language": it.language,
            "scenario": it.scenario,
            "origin": it.origin,
        }
        if it.kind == "audio":
            entry["audio"] = {
                "recording_id": str(it.recording_id) if it.recording_id else None,
                "recording_checksum": it.recording_checksum,
                "authorized": it.audio_authorized,
                "embedded": False,
                "note": "Audio bytes are NOT part of this export — the "
                "recording store is transferred separately via "
                "PORTABLE_BACKUP_AND_RESTORE.md.",
            }
        serial_items.append(entry)
    document: dict[str, Any] = {
        "format": "aca-training-dataset",
        "format_version": 1,
        "version": version,
        "dataset": {
            "name": dataset.name,
            "description": dataset.description,
            "variant": dataset.variant,
            "modality": dataset.modality,
            "split_seed": dataset.split_seed,
            "eval_ratio": dataset.eval_ratio,
        },
        "split": split_counts,
        "method": {
            "used": "approved_example_learning",
            "statement": (
                "This dataset versions OWNER-APPROVED EXAMPLES for prompt "
                "configuration. It is not weight fine-tuning; no model "
                "weights are contained or implied by this file."
            ),
            "weight_fine_tuning_available": False,
        },
        "items": serial_items,
    }
    document["checksum_sha256"] = canonical_checksum(serial_items)
    return document


def compare_runs(
    left: list[dict[str, Any]], right: list[dict[str, Any]]
) -> dict[str, Any]:
    """Objective comparison of two evaluation runs' per-case results.

    ``left``/``right`` are ``{case_key, score}`` dicts (score may be None).
    Returns score summary plus per-case regressions/improvements — a model
    (or prompt, or knowledge) version comparison an owner can act on.
    """

    def _index(rows: list[dict[str, Any]]) -> dict[str, float | None]:
        return {str(r["case_key"]): (None if r.get("score") is None else float(r["score"])) for r in rows}

    lmap, rmap = _index(left), _index(right)
    cases = sorted(set(lmap) | set(rmap))
    regressions: list[str] = []
    improvements: list[str] = []
    unchanged: list[str] = []
    appeared: list[str] = []
    vanished: list[str] = []
    for case in cases:
        in_left, in_right = case in lmap, case in rmap
        if not in_left:
            appeared.append(case)  # new in right — neither win nor loss yet
            continue
        if not in_right:
            vanished.append(case)  # dropped from right — cannot be compared
            continue
        lv, rv = lmap[case], rmap[case]
        if lv is None or rv is None:
            if lv != rv:
                # one side scored, the other did not → surface, don't score
                (improvements if rv is not None else regressions).append(case)
            else:
                unchanged.append(case)
        elif rv < lv:
            regressions.append(case)
        elif rv > lv:
            improvements.append(case)
        else:
            unchanged.append(case)

    scored_l = [v for v in lmap.values() if isinstance(v, float)]
    scored_r = [v for v in rmap.values() if isinstance(v, float)]
    return {
        "left_mean": (sum(scored_l) / len(scored_l)) if scored_l else None,
        "right_mean": (sum(scored_r) / len(scored_r)) if scored_r else None,
        "case_count": len(cases),
        "regressions": regressions,
        "improvements": improvements,
        "unchanged": unchanged,
        "new_in_right": appeared,
        "missing_from_right": vanished,
    }
