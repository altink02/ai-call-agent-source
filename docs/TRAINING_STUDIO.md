# Training Studio (V2.2 Phase G)

The owner-facing studio for **datasets, versions and objective evaluation
comparisons** — built on the existing Agent Studio / Knowledge / Examples /
Simulations surfaces, with the six top-level navigation groups untouched
(this page lives at `Agents → [agent] → Training Studio`).

**Evidence class:** backend + UI implemented and covered by
`tests/test_v22_training_studio.py` (22) and
`training-console.test.tsx` (6). No GPU training has been attempted
anywhere — none is authorized in V2.2. Nothing below is a
production-readiness claim.

---

## 1. What can actually be learned here (the honesty layer)

Every surface of the studio labels operations with exactly one of four
methods — the same taxonomy the API serves at `GET /training/taxonomy`:

| Method | Available in V2.2 | What it actually does |
| --- | --- | --- |
| **Prompt configuration** | ✅ | Instructions, playbook and rules in Agent Studio. Effective next conversation. |
| **Knowledge retrieval** | ✅ | Documents surfaced at answer time. *Adding knowledge is not training* — it changes what the agent can look up. |
| **Approved-example learning** | ✅ | Owner-approved `AgentExample` rows rendered into the system prompt. Drafts and disabled rows never reach it; nothing is learned automatically from unapproved customer conversations. Datasets/versions/splits in this studio operate on exactly this method. |
| **Weight fine-tuning (LoRA/QLoRA)** | ❌ **Not available** | No training runtime is bundled, no GPU training is authorized, no model downloads happen. The studio will not fake progress: there is no fake progress bar, no simulated fine-tuning, no "training" button that re-saves configuration. |

The UI renders the fourth method with a "Not available in V2.2" pill and
the canonical reason from the API (see
`tests/test_v22_training_studio.py::TestTaxonomyHonesty`). The
`training-console.test.tsx` suite pins the same claims on the frontend.

---

## 2. Datasets

A dataset is a named, versioned collection of approved items for **one
agent, one language variant**:

* **Variants are never mixed.** `de`, `en-US`, `sq-std`, `sq-gheg` —
  Standard Albanian and Kosovo/Gheg are kept in separate datasets by
  design (V2.2 multilingual brief). Creating a `sq-gheg` dataset selects
  only `language='gheg'` approved examples; a `sq` example cannot leak in
  (API test: `test_create_dataset_is_variant_confined_and_split`).
* **Language tags are canonicalized by ONE policy** (minor closeout N1,
  `normalize_language_tag` in `app/services/training_studio.py`, shared by
  example create/update, approved-example loading, validation/import and
  the example list filter): case/separator-insensitive only —
  `en-us`/`EN_US` → `en-US`, bare `en` stays `en` and belongs to the public
  `en-US` variant, `de`/`sq`/`gheg` unchanged. Legacy rows stored as
  `en-us` by the old lowercasing validator enter `en-US` datasets (and
  export as `en-US`) with no owner recreation; new writes store the
  canonical tag. Membership is never widened by normalization: `en-GB`
  belongs to no variant and is refused at import with a reason.
  Language is NOT part of item identity — `content_key` is the text pair,
  so identical text tagged `en` and `en-US` remains ONE duplicate and
  dataset creation still fails 409 writing nothing (checksums of existing
  datasets are unaffected).
* **Sources:**
  * *text* — built from the agent's **approved** examples
    (`status='approved'`), or appended by the owner as validated JSON;
  * *audio* — appended only with **explicit authorization** per item
    (`"authorized": true` + `recording_id`). Unauthorized audio is
    rejected with reason `audio item without explicit authorization` and
    counted in `audio_missing_authorization` — the API test pins
    `appended == 0` for a batch containing it.
* **Validation & dedup** (`POST /training/datasets/{id}/validate` is a
  dry run that writes nothing): required pair fields, known `kind`,
  variant/language fit, and a normalized content key
  (lowercased, punctuation-stripped, whitespace-collapsed → sha256).
  Duplicates against existing items or within the batch are flagged with
  the duplicated key, never silently dropped — every rejection carries a
  reason and an index.
* **Counts stay honest:** `item_count`/`eval_count` are refreshed from
  the database after an append (explicit flush, no autoflush guessing).

---

## 3. Train/eval split

```
bucket = sha256(f"{split_seed}:{content_key}")[:4] as uint32 % 1000
split  = "eval" if bucket < eval_ratio * 1000 else "train"
```

* **Deterministic:** the same seed always produces the identical
  partition — an evaluation whose held-out set changes shape between runs
  measures nothing.
* **Total:** every item lands in exactly one split; a different seed
  reshuffles (both properties tested).
* The seed is owner-set or generated once at creation and stored on the
  dataset; `eval_ratio` must be in (0, 1).

---

## 4. Versions and export

`POST /training/datasets/{id}/versions` snapshots the current items as
the next **immutable** version (monotonic per dataset, notes optional).
Each version stores:

* the full item snapshot (train + eval tags),
* split counts,
* `checksum_sha256` = sha256 over canonical JSON (sorted keys, compact
  separators) of the items — reproducible with
  `app.services.training_studio.canonical_checksum`,
* creator and timestamp.

**Export** (`GET …/versions/{n}/export`) returns
`format: "aca-training-dataset"`, `format_version: 1`, with:

* dataset metadata (variant, modality, seed, ratio),
* `method.used = "approved_example_learning"` and an explicit statement
  that this is *not* weight fine-tuning and contains no weights,
  `weight_fine_tuning_available: false`,
* items, plus the checksum.

**Audio items are referenced, never embedded:** each audio entry carries
`recording_id`, `recording_checksum`, `authorized: true`,
`embedded: false` and a note pointing at
`PORTABLE_BACKUP_AND_RESTORE.md` for moving the recording store
separately. The export file therefore contains no audio bytes and no
credentials.

The UI's export button downloads through a Server Action
(`exportVersionAction`) so the browser never holds an API token.

---

## 5. Objective model/config comparison

`GET /training/compare?left=<run>&right=<run>` compares two **completed
evaluation runs** per case (`case_key` → score):

* means for both sides, case count,
* `regressions` / `improvements` / `unchanged`,
* cases that appeared in or vanished from the right run,
* run metadata (status, passed/failed, `agent_version_id`, `simulated`,
  finished time).

The response carries the standing caveat: a regression is evidence about
the configuration that produced the right-hand run — **not a training
effect** (weight fine-tuning is unavailable). Runs are tenant-scoped;
cross-tenant ids404.

---

## 6. Prepared — but not built: weight fine-tuning architecture

V2.2 prepares the *shape* of a future opt-in fine-tuning path without
implementing or simulating any of it:

1. **Checkpoints / resume / eval / rollback** — a future trainer would
   emit numbered checkpoints (like dataset versions), be resumable from
   the last completed step, evaluate each checkpoint against a frozen
   eval split (the deterministic split above), and roll back by pointing
   "active" at a previous checkpoint. Nothing in the current codebase
   pretends these exist.
2. **Portable adapter/GGUF manifest** (schema, not code — nothing to
   misread as an implementation):

   ```json
   {
     "format": "aca-adapter-manifest",
     "format_version": 1,
     "base_model": {"name": "Qwen3-1.7B", "revision": "<git sha>", "quantization": "Q4_K_M", "sha256": "<gguf sha256>"},
     "method": "qlora",
     "rank": 16, "alpha": 32, "target_modules": ["q_proj", "v_proj"],
     "dataset": {"id": "<training_dataset id>", "version": 3, "checksum_sha256": "<…>"},
     "metrics": {"eval_split": "held-out", "pass_rate": null},
     "runtime": {"profile": "linux-cuda", "requires": "llama.cpp >= b…"},
     "license_notes": "base-model license + adapter license must both permit derivative distribution"
   }
   ```

   The `base_model` identity mirrors `MODEL_RUNTIME_PROFILES.md` §2
   (logical identity separate from machine paths), so a future adapter
   travels the same remapping rules.
3. **What would have to change first:** an explicitly authorized GPU
   training runtime, a licensed multilingual dataset with provenance
   (Phase H research), and an owner decision — none of which V2.2
   assumes. Until then the fourth taxonomy card stays "Not available".

---

## 7. Honest limits (read before showing this to anyone)

| Capability | Status |
| --- | --- |
| Datasets, splits, versions, export, comparison | **PASS** (automated tests, this repo) |
| UI honesty layer (fine-tuning unavailable) | **PASS** (vitest) |
| Actual weight fine-tuning (any) | **NOT_RUN and NOT AUTHORIZED** — no runtime, no GPU, no downloads |
| Audio datasets beyond authorized references | **PARTIAL** — items reference recordings; no audio preprocessing/augmentation pipeline exists |
| Multilingual *model quality* on DE/EN/SQ/Gheg datasets | **NOT_RUN** — no training happened, so no quality claims exist to make |
| Real customer data in datasets | **N/A by design** — only owner-approved examples and explicitly authorized recordings enter |

---

## 8. Where things live

| Thing | Path |
| --- | --- |
| Tables (dataset, items, versions) | migration `v22train01` |
| Service (taxonomy, validation, split, snapshot, compare) | `apps/api/app/services/training_studio.py` |
| API | `apps/api/app/api/v1/training.py` (`/api/v1/training/…`) |
| Server actions | `apps/web/app/actions/training.ts` |
| Page / console | `apps/web/app/(app)/agents/[id]/training/` |
| Entry link | Agent Studio header → "Training Studio" |
| Tests | `tests/test_v22_training_studio.py`, `training-console.test.tsx` |
| Related | `docs/RESEARCH_MATRIX.md` §9 + §12 (dataset/licence research, Phase H) |
