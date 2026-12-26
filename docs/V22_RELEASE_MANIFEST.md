# V2.2 Release Manifest

**Candidate:** branch `arena/f5ba8a97-ai-call-agent-source` — one focused
V2.2 release candidate, delivered as seven checkpoint commits, each pushed
only after its own gates were green, followed by the WorkBuddy
independent-audit repairs (C1–C6 + F14) and the second-audit minor
closeout (N1–N4 + N11). Current-vs-historical state is labelled
explicitly below (closeout N11): only the CURRENT block is gate proof
for the current candidate.

**CURRENT candidate (targeted follow-up N4-R1 + D-VAL-1 + N11
completion, 2026-12-26), tested & pushed:**
`47ed32a3f0ba1153d3c83b56e7a749c8387147cd` —
`release_check_v2.py --all_ok: true` (runner-executed against a verified
SCRATCH database: lint/types/tests/alembic ×2/web build→tsc→vitest;
test counts `tests: 1029`, `web_tests: 41`; head == expected == remote;
evidence: `docs/evidence/v2/release_check_47ed32a.json`, JUnit:
`junit_followup.xml`). Any commit after it is the documentation/evidence
addendum only. The previous candidate (`df8f28f`, docs HEAD `05dbe2c`)
was **accepted by WorkBuddy including native Windows** (977/41, eight
suites) — that PASS applies to `05dbe2c` and is NOT transferred to this
candidate, which is NOT_RUN on Windows until WorkBuddy runs it.
Finding → fix → test mapping: `docs/V22_TARGETED_FOLLOWUP.md`.
**N2-R1 remains explicitly deferred** (spaced-path/spaced-argument
launcher limitation; not fixed, not waived — see BLOCKERS).

**Previous candidate (minor closeout N1–N4 + N11, 2026-12-26; accepted by
WorkBuddy incl. native Windows at docs HEAD `05dbe2c`), tested &
pushed:** `df8f28f3ad6bb3d668c7d5ce384c1583f5cf1a32` —
`release_check_v2.py --all_ok: true` (the runner executed every suite
itself against a SCRATCH database — lint/types/tests/alembic ×2/web
build→tsc→vitest; test counts `tests: 977`, `web_tests: 41`;
head == expected == remote; evidence:
`docs/evidence/v2/release_check_df8f28f.json`, JUnit ×2:
`junit_closeout_run{1,2}.xml`). Any commit after it is the
documentation/evidence addendum only (this file's commit). Finding →
fix → regression-test mapping: `docs/V22_MINOR_CLOSEOUT.md`.

**HISTORICAL — original V2.2 candidate (superseded; kept for the
record):** code `3fe7930d4d949a942ac2d8423e223dc631943045`, docs HEAD
`4e57e84ffc538aa15c3f54317a0f90fac4d3a02c`. ⚠️ Its
`release_check_3fe7930.json` / `release_check_4e57e84.json` evidence was
produced by the PRE-C6 runner with an EMPTY suites list and a vacuously
true `all_ok` — retained intact under `docs/evidence/v2/` for history,
**not** gate proof for any candidate. Executable gate proof begins with
`release_check_fa02667.json` (8 runner-executed suites).

**Previous candidate — audit-repair (C1–C6 + F14, 2026-12-25; independently
audited and accepted in substance), tested & pushed:**
`fa026676f5554cd3cd91ec4a082e1ce87131ad95` —
`release_check_v2.py --all_ok: true` (the runner executed every suite
itself: lint/types/tests/alembic/web build→tsc→vitest; test counts
`tests: 925`, `web_tests: 41`; head == expected == remote; evidence:
`docs/evidence/v2/release_check_fa02667.json`). Any commit after it is
the evidence-copy addendum only. Original audit note: the independent
acceptance audit returned ACCEPT WITH CONDITIONS; all conditions were
repaired with regression tests on the same branch (condition → fix → test
table: `docs/HANDOVER.md` §20). Gates at the repair candidate: ruff 0 ·
mypy **131 files** · pytest **925 passed ×2** (JUnit:
`docs/evidence/v2/junit_audit_run{1,2}.xml`) · both C1 module orders
**38 passed** · alembic `v22train01` check ✓ · tsc **0** · vitest **41
(10)** · build ✓ · `release_check_v2.py` rewritten to run the suites
itself (evidence JSON below). The audit file itself was not present in
the workspace/remote/PR — see BLOCKERS for the one un-reproducible item.

**Evidence class statement:** everything marked PASS below is backed by
automated tests executed in this build environment on the SHAs listed in
§1. **Automated tests are not a production-readiness claim** — hardware
behaviour, human speech quality, Docker/GPU stacks and telephone traffic
are classified separately (§2) and several remain NOT_RUN or
EXTERNAL_BLOCKED by design or by environment. No capability is marked
PASS from documentation alone.

---

## 1. Checkpoints (in order, each pushed after its gates)

| # | Phase | Commit | Gates at push |
|---|---|---|---|
| 1 | **A** — app defects (V21-N1/N2/N3/N4/N5/N8) | `c96240b` | ruff · mypy 125 · pytest 773 · alembic `v22jsonnn01` · tsc 0 · vitest 30 (7) · build ✓ |
| 2 | **B** — speech runtime | `6444e11` | pytest 797 · mypy 125 · tsc 0 · vitest 30 · build ✓ |
| 3 | **C+D** — portable state, secure backup/import/restore | `050e023` | pytest 818 · mypy 127 · alembic ✓ · tsc 0 · vitest 33 (8) · build ✓ |
| 4 | **E** — model manager / runtime profiles | `7c8f32a` | pytest 831 · mypy 128 · vitest 35 (9) · build ✓ |
| 5 | **F** — Linux/cloud deployment | `734747b` | pytest 843 · mypy 128 · vitest 35 · build ✓ |
| 6 | **G+H** — Training Studio, open-source research | `6f9cdbc` | pytest 865 · mypy 131 · alembic `v22train01` ✓ · vitest 41 (10) · build ✓ |
| 7a | **I** — migration acceptance + restore bug fix | `3fe7930` | **pytest 872** · ruff ✓ · mypy **131** · alembic check ✓ · tsc **0** · vitest **41 (10)** · build ✓ · release_check evidence HISTORICAL/vacuous (empty suites — see §0) |
| 8 | **Audit repairs C1–C6 + F14** | `fa02667` | **pytest 925 ×2 (JUnit)** · both C1 orders 38 ✓ · ruff 0 · mypy 131 · alembic check ✓ · tsc 0 · vitest 41 (10) · build ✓ · **release_check all_ok** (runner executes suites itself) |
| 9 | **Minor closeout N1–N4 + N11** (2nd audit) | `df8f28f` | **pytest 977 ×2 (JUnit)** · ruff 0 · mypy 131 · alembic `v22train01` upgrade+check on a FRESH SCRATCH db ✓ · tsc 0 · vitest 41 (10) · build ✓ · **release_check all_ok** (runner-executed, scratch env; native Windows subsequently accepted at `05dbe2c` by WorkBuddy) |
| 10 | **Targeted follow-up N4-R1 + D-VAL-1 + N11 completion** | `47ed32a` | **pytest 1029 (JUnit)** · ruff 0 · mypy 131 · alembic `v22train01` upgrade+check on a FRESH SCRATCH db ✓ · tsc 0 · vitest 41 (10) · build ✓ · **release_check all_ok** (runner-executed, scratch env; native Windows NOT_RUN for THIS candidate — previous PASS was at `05dbe2c`) |

**Current gate numbers (at `47ed32a`, the CURRENT candidate):** ruff clean ·
mypy **Success, 131 files** · pytest **1029 passed** · alembic
upgrade+check at **`v22train01`** (fresh scratch database) · `tsc --noEmit`
**0** · vitest **41 passed (10 files)** · `next build` clean ·
release_check **all_ok**. Standalone probe rerun (scripted evidence):
**25/25 scenarios PASS** (bundle: `tests/test_v22_standalone_validation.py`).
(Historical: at `df8f28f` pytest was **977**, at `3fe7930` **872**.)

---

## 2. Capability classification

Legend: **PASS** = implemented and covered by automated tests in this
environment · **PARTIAL** = core covered, a named slice is not ·
**FAIL** = does not work · **NOT_RUN** = not executed here (reason) ·
**EXTERNAL_BLOCKED** = requires an external party/authorization.

### Phase A — remaining app defects
| Capability | Status | Evidence |
|---|---|---|
| A1 business-action authorization (V21-N1/N3): Albanian ticket intent → callback only via provenance; Standard Albanian + Kosovo/Gheg intent; server-side provenance for phone/consequential args (invented/placeholder/missing/ambiguous rejected); generic confirmation never authorizes fabricated args; completion only after real tool success. **Closeout N4:** space-separated dates (`am 29 12 2026`) no longer become phone provenance — date spans are masked from transcript extraction and rejected as candidates, while real spaced numbers still verify | **PASS** | `test_v22_phase_a.py` (31) + `test_v22_provenance_dates.py` (22) + pre-existing intent/booking suites |
| A2 timezone (V21-N4): model offsets never authoritative; business-tz server-side rules; inconsistent-offset validation; DST ambiguous/nonexistent handling; UTC storage; natural local rendering | **PASS** | `resolve_business_instant` tests (A2 block) |
| A3 multilingual facts (V21-N2/N5): 6-field i18n discount chain schema→API→DB→agent config→UI; service aliases without ambiguous matches; SQ/Gheg price routing; canonical amount/currency/duration/booking eligibility preserved; no invented translations | **PASS** | A3 tests + `business-facts.tsx` tests (3) |
| A4 DB consistency (V21-N8): 4 nullable-JSON drifts corrected, safe idempotent migration, records preserved, no reset | **PASS** | `v22jsonnn01` + `test_migrations.py` drift test; owner DB migration path unchanged |

### Phase B — speech runtime
| Capability | Status | Evidence |
|---|---|---|
| Language-specific hints (German-only service names removed from EN/SQ hints; gheg→sq mapping), explicit session language, beam size, CPU threads, optional warm-up, VAD endpoint timing, low-confidence localized clarification (agent never called on refused transcripts), echo/repetition guard, configurable+documented thresholds, diagnostics (`stt_runtime`), faster-whisper preserved, no model downloads | **PASS** | `test_v22_phase_b.py` (24); `VOICE_PROFILING.md` §Speech runtime settings |
| Real-microphone accuracy / listening claims | **NOT_RUN** | no human evidence — explicitly not claimed |
| Piper unique temp-dir collision investigation | **PASS** (documented) | `DEPLOYMENT.md` §5 (`PIPER_WORKER_TEMP_DIR`) + persistent-worker notes in `VOICE_PROFILING.md` §Safe improvement levers and `config.py` (closeout N11 pointer corrected; a former `VOICE_PROFILING.md` Piper-section reference never existed) |

### Phase C — portable state
| Capability | Status | Evidence |
|---|---|---|
| Acceptance inventory verified vs source; versioned documented portable format (agents/personalities, draft+published versions, facts/services, knowledge+retrieval config, examples+corrections, customers, appointments/tickets/callbacks, conversations, recordings, simulations, settings, model+voice manifests, schema versions, checksums); full-instance backups + scoped agent-intelligence exports; sensitive records excludable; knowledge indexes rebuildable | **PASS** | `test_v22_backup.py` (21); `PORTABLE_BACKUP_AND_RESTORE.md` |

### Phase D — secure backup/import/restore
| Capability | Status | Evidence |
|---|---|---|
| Owner workflow under Settings (create, download, validate, manifest inspect, compatibility, restore preview, exact-token confirmation, progress/errors, verification, rollback-on-failure); WAL-safe SQLite snapshots; no unsafe live-DB copy; credentials never in ordinary exports (secret-leak scan aborts creation); traversal/corrupt/incomplete/malicious/undeclared/duplicate/symlink archives rejected; superadmin-only restore/preview/validate (real non-superadmin session tests); isolated temp targets for restore tests | **PASS** | `test_v22_backup.py` (21) + `test_v22_migration_acceptance.py` (7) + `test_v22_restore_integrity.py` (18) |
| PostgreSQL native mechanisms (cross-engine) | **PARTIAL** | SQLite↔SQLite verified end-to-end; cross-engine restore **explicitly refused** (tested) — PostgreSQL path is documented `pg_dump/psql` (`CLOUD_DEPLOYMENT.md` §10), NOT_RUN here |
| Restore of archives containing files | **PASS (bug fixed in 7a)** | Phase I found `restore_backup` copying files after temp-dir cleanup (always `FileNotFoundError`) — fixed + covered |

### Phase E — model manager
| Capability | Status | Evidence |
|---|---|---|
| Qwen3-1.7B/llama.cpp/Whisper/Piper preserved; no mandatory model; manifest (name/provider, upstream identity+revision, quantization, checksum, license, role, runtime compat, hardware reqs, configured location, actual readiness); logical ids ≠ machine paths + path remapping; five runtime profiles (Windows CPU, Linux CPU, local CUDA, remote server, full cloud) with auto-derivation; secure remote endpoint config; local inference fully supported; configured vs actual availability; explicit fallback policies; no silent remote sends; owner authorization + data-flow disclosure for remote | **PASS** | `test_v22_model_manifest.py` (13) + card tests (2); `MODEL_RUNTIME_PROFILES.md` |
| Live probe of a real external endpoint | **EXTERNAL_BLOCKED** | no accounts/billing in V2.2 — probe logic covered against closed-port/401/misdeclared fixtures |

### Phase F — Linux/cloud deployment
| Capability | Status | Evidence |
|---|---|---|
| Provider-neutral workflow (Ubuntu install, profile-based Compose bring-up, CPU/optional-GPU profiles, persistent DB+file+model volumes, env/secrets rules, HTTPS/reverse-proxy configs, auth, firewall rules + never-expose table, private inference endpoints, healthchecks, resource limits, backup scheduling with cron, upgrade/rollback cross-ref, Windows↔Linux migration); local-only/hybrid/full-cloud modes; internals never publicly exposed (loopback default enforced) | **PASS (design + contracts)** | `test_v22_deploy_contract.py` (12); `CLOUD_DEPLOYMENT.md`; `DEPLOYMENT.md` |
| Docker image build / stack start / in-container migrate | **NOT_RUN** | no Docker daemon in this environment — byte-for-byte WorkBuddy commands in `CLOUD_DEPLOYMENT.md` §13 |
| GPU profile, TLS issuance, ufw activation, week-long cron | **NOT_RUN** | no GPU/host here; documented + contract-tested only |
| External cloud activation | **N/A — prohibited** | none exists anywhere in the workflow |

### Phase G — Training Studio
| Capability | Status | Evidence |
|---|---|---|
| Datasets over approved examples with variant confinement (de, en-US, sq-std, sq-gheg separated); validation+dedup with per-index reasons; deterministic train/eval split; immutable versions with canonical checksums; portable export (audio referenced, never embedded); objective two-run comparison; four-method honesty taxonomy (knowledge never called training; weight fine-tuning **available:false** with canonical reason, no fake progress); UI entry from Agent Studio, six nav groups untouched. **Closeout N1:** one canonical language-tag policy — legacy `en-us` rows enter the `en-US` variant (exported canonically), bare `en` admitted, `en-GB` refused, de/sq/gheg separation and the text-pair duplicate contract (409, no write) unchanged | **PASS** | `test_v22_training_studio.py` (29) + `test_v22_language_tags.py` (9) + `training-console.test.tsx` (6); `TRAINING_STUDIO.md` |
| Weight fine-tuning / LoRA / QLoRA execution | **NOT_RUN — not authorized** | no runtime bundled, no GPU, no downloads; architecture + adapter/GGUF manifest schema prepared in `TRAINING_STUDIO.md` §6 |
| Model-version comparison quality claims | **PARTIAL** | comparison machinery PASS (objective per-case deltas); no trained versions exist to compare |

### Phase H — open-source research
| Capability | Status | Evidence |
|---|---|---|
| Licences/provenance/hardware/portability research: Unsloth (core Apache-2.0 vs Studio/CLI AGPL-3.0), HF PEFT/TRL/Transformers (Apache-2.0 + licence-inheritance trap), llama.cpp conversion (MIT/GGUF), Whisper fine-tuning option (MIT+CC0), CTranslate2 (MIT, inference-only), CUDA EULA vs container toolkit, multilingual datasets incl. Albanian/Gheg, alternatives | **PASS (research deliverable)** | `RESEARCH_MATRIX.md` §12 |
| FUTO models | **EXCLUDED** | not commercially cleared — not downloaded, not integrated; Qwen3/Mistral defaults cover the slot |
| Any install, download, training job, account, billing, external deployment | **NOT_RUN — prohibited by V2.2 rules** | §12.6 matrix |

### Phase I — migration acceptance
| Capability | Status | Evidence |
|---|---|---|
| Isolated A→B workflow: real state in A → export → fresh B (file + `alembic upgrade head`) → restore with A verified untouched → row-by-row record/knowledge/version/file-checksum verification → equivalent business scenarios re-run on B's rows → model-manifest travel for path remap; pre-write failures (corrupt/incompatible/unauthorized/engine-mismatch) leave the target byte-identical; a genuine mid-transaction file failure rolls the DB back and compensates files to pre-restore content (`test_v22_restore_integrity.py`); PostgreSQL target refused explicitly; same-machine vs cross-machine distinction documented | **PASS** | `test_v22_migration_acceptance.py` (7) |
| Migration on the owner's private DB | **N/A — prohibited** | conftest temp DB + scratch files only; owner checklist in §7 |
| Cross-machine (Windows↔Linux) two-physical-machine run | **NOT_RUN** | single environment here — exact steps in §7 |

### Cross-cutting residuals (carried from V2.1, unchanged)
| Item | Status |
|---|---|
| SQ/Gheg **model output quality** (real-model conversations) | **NOT_RUN** — needs owner hardware + human review |
| Latency targets (3–5 s median / p95 < 8 s) | **goal only — NOT met/claimed**; no measurements here |
| Human microphone/listening sessions | **NOT_RUN** |
| WhatsApp / telephony (SIP trunk, webhooks, real customers) | **EXTERNAL_BLOCKED** — research-only, never activated |
| Real WhatsApp activation, customer contact | **prohibited — not done** |

**FAIL count: zero.** Every PARTIAL/NOT_RUN/EXTERNAL_BLOCKED entry above
names its reason and, where possible, the exact command to close it.

---

## 3. Defect closure (V21 register)

| Defect | Resolution | Commit |
|---|---|---|
| N1 SQ ticket→callback + invented phone | provenance gate before confirmation + 3 phone tools + ToolContext phones; gheg→sq reply | `c96240b` |
| N2 `BusinessDiscount` 2→6 i18n fields | schema→API→DB→config→UI chain + FactGuard renderer | `c96240b` |
| N3 placeholder phone reached confirmation | pre-question provenance reject (invented/placeholder/missing/ambiguous) | `c96240b` |
| N4 `10:00+02:00` mis-localized | `resolve_business_instant` → business-local wall time, model offset discarded | `c96240b` |
| N5 SQ/Gheg price via aliases | service aliases + variant routing tests | `c96240b` |
| N6 calendar/TZ test (WorkBuddy) | already applied upstream — not redone | — |
| N7 real-model reschedule/cancel | **NOT_RUN** (real-model requirement) | carried |
| N8 4 nullable-JSON drifts | `v22jsonnn01` + drift test, idempotent, no reset | `c96240b` |
| **New:** restore of file-bearing archives always failed | file copy moved inside extraction scope | `3fe7930` |

---

## 4. Deliverables index

| Document | Status |
|---|---|
| `docs/V22_RELEASE_MANIFEST.md` (this file) | ✅ |
| `docs/PORTABLE_BACKUP_AND_RESTORE.md` | ✅ CP3 |
| `docs/CLOUD_DEPLOYMENT.md` | ✅ CP5 |
| `docs/TRAINING_STUDIO.md` | ✅ CP6 |
| `docs/MODEL_RUNTIME_PROFILES.md` | ✅ CP4 |
| `docs/VOICE_PROFILING.md` (§Speech runtime settings; Piper temp-dir env is documented in `DEPLOYMENT.md` §5 — N11 pointer corrected) | ✅ CP2 + closeout |
| `docs/RESEARCH_MATRIX.md` (§12 Phase H) | ✅ CP6 |
| `docs/HANDOVER.md` (§19 V2.2, §20 audit repairs, §21 minor closeout, §22 targeted follow-up) | ✅ this candidate |
| `docs/V22_TARGETED_FOLLOWUP.md` (N4-R1 + D-VAL-1 + N11 completion + retest steps) | ✅ follow-up |
| `docs/BLOCKERS.md` (V2.2 + audit + closeout updates; N5–N10/N12 deferred) | ✅ this candidate |
| `docs/V22_MINOR_CLOSEOUT.md` (N1–N4/N11 finding→fix→test + WorkBuddy delta instructions) | ✅ closeout |
| Evidence CURRENT: `release_check_47ed32a.json` (8 runner-executed suites, all_ok), `junit_followup.xml` (1029), standalone bundle (`docs/evidence/v2/standalone-validation/`: probe + results 25/25 + handover) | ✅ |
| Evidence previous candidate: `release_check_df8f28f.json`, `junit_closeout_run{1,2}.xml` (977 ×2, accepted incl. native Windows at `05dbe2c`), `release_check_fa02667.json` (925) | ✅ |
| Evidence HISTORICAL (not gate proof): `release_check_3fe7930.json`, `release_check_4e57e84.json` — pre-C6 runner, EMPTY suites list | ⚠️ labelled |

---

## 5. WorkBuddy deployment & acceptance checklist

Steps 1–3 are the isolated acceptance re-run (scratch database +
storage — **separate from owner deployment**, steps 4–10). Nothing in
steps 1–3 touches the owner's `.env`, live database or storage.

1. **Pull the candidate:** `git fetch && git checkout 47ed32a3f0ba1153d3c83b56e7a749c8387147cd`
   — the SHA labelled CURRENT in §0 above (this manifest
   ships in the docs/evidence addendum immediately after it, so `HEAD`
   may be that addendum: verify `git merge-base --is-ancestor
   <CURRENT SHA> HEAD`, `git status` clean, and that the addendum diff
   is documentation/evidence only).
2. **Gates (fresh-clone order — build BEFORE the TypeScript check,
   generated Next.js types are required):**
   `.venv/bin/ruff check apps/api tests packages` ·
   `python scripts/dev.py typecheck` ·
   `.venv/bin/python -m pytest tests/ -q -o addopts= -p no:randomly`
   (expect **1029 passed** at the CURRENT candidate) ·
   `cd apps/web && npm run build` · `npx tsc --noEmit` (0) · `npm test` (41).
   ⚠️ **`scripts/release_check_v2.py` EXECUTES MIGRATIONS**
   (`alembic upgrade head` suite) against the configured
   `DATABASE_URL`. Run it ONLY with a scratch database + scratch
   storage, and VERIFY the resolved paths first
   (`DATABASE_URL=sqlite+aiosqlite:////tmp/<scratch>/scratch.sqlite
   STORAGE_LOCAL_ROOT=/tmp/<scratch>/storage`, then print
   `get_settings().database_url` / `.storage_local_root` and confirm
   the scratch paths) — never against the owner's `.env`, live DB or
   storage directory. Isolated acceptance (this step) stays separate
   from owner deployment (steps 4–10).
3. **Migrations:** acceptance = the scratch DB from step 2
   (`alembic upgrade head && alembic check`, head `v22train01`) —
   never the owner DB. On the OWNER DB only after a backup
   (`docs/PORTABLE_BACKUP_AND_RESTORE.md` §5); the migration is
   idempotent and additive (A4/Phase I tested).
4. **Stack (containers):** `./scripts/docker/start.sh` →
   `./scripts/docker/status.sh` — close every `NOT_RUN` row of
   `CLOUD_DEPLOYMENT.md` §13 by running its exact command; record
   outcomes (image build, postgres migrate in-container, healthchecks).
5. **Backup → restore round-trip on real hardware:** System → Backups →
   Create → Validate → Preview → restore into a scratch copy first
   (never the live DB) — confirm row deltas and a login afterwards.
6. **Cross-machine migration (if moving Windows→Linux):** follow
   `CLOUD_DEPLOYMENT.md` §12; verify model manifest shows
   `files_present/reachable: true` after path remap; run the Phase I
   scenario list (price/discount answers, gheg example, contact phone,
   appointment, knowledge query) on the target — compare against source.
7. **Business-action spot checks (real model):** Albanian ticket →
   callback path requires a real phone; placeholder must be refused;
   SQ/Gheg price question must hit the right service; a `10:00+02:00`
   request must be re-asked/normalized in business-local time.
   **Targeted follow-up spot-checks:** a date-only utterance
   (`12-25-2026`) followed by a callback proposal using those digits
   must be refused (caller asked for a real number; no callback row);
   `Cilat janë oraret e punës?` must answer deterministically in
   Standard Albanian without a model call.
8. **Speech runtime:** exercise the six Settings knobs live; confirm a
   low-confidence transcript produces the localized clarification and
   the agent is NOT called (WS `transcript_clarification`).
9. **Training Studio:** create a `sq-gheg` dataset — confirm it contains
   only gheg examples; validate-import rejects an unauthorized audio
   item; export checksum matches the version row; the fine-tuning card
   reads **Not available in V2.2**. **Closeout N1 spot-check:** an
   approved example stored as `en-us` (legacy) and one as `en` both enter
   an `en-US` dataset (exported as `en-US`/`en`); identical text under
   both tags still fails creation with 409 and writes nothing.
10. **Honesty audit:** no screen may claim fine-tuning, production
    readiness, latency numbers, or WhatsApp availability.

## 6. Owner migration checklist (same machine vs cross machine)

- **Same machine (disaster recovery):** backup → reinstall/repair →
  validate → preview → type exact token → restore → login + smoke.
  `SECRET_KEY`/`SECRETS_ENCRYPTION_KEY` unchanged → credentials keep
  decrypting.
- **Cross machine:** (1) backup on A (download zip + note manifest
  checksums); (2) install + `alembic upgrade head` on B; (3) set the
  SAME `SECRETS_ENCRYPTION_KEY` (and `SECRET_KEY` for sessions) on B
  BEFORE restore; (4) restore via console; (5) copy model weights into
  B's `MODEL_DIR`/`PIPER_VOICES_DIR` and remap endpoints per
  `MODEL_RUNTIME_PROFILES.md` §3; (6) verify manifest
  readiness + row counts + one login per role; (7) run the §5.7–5.9
  scenario spot checks. Never restore an archive onto a live DB you have
  not backed up first.

## 7. Owner cloud setup checklist (local-only → hybrid → full-cloud)

1. Ubuntu host + Docker (or dev-lite) — `CLOUD_DEPLOYMENT.md` §2.
2. Generate `SECRET_KEY` + `SECRETS_ENCRYPTION_KEY`; fill
   `infra/docker/.env` (`POSTGRES_PASSWORD` required) and `app.env`
   (`COOKIE_SECURE` only after TLS, `ALLOWED_ORIGINS` never `*`).
3. `./scripts/docker/start.sh` with the CPU profile (GPU only if the
   host has NVIDIA + toolkit); run migrations explicitly.
4. Firewall per `CLOUD_DEPLOYMENT.md` §7 — **never** publish 5432/6379/
   8000/11434/8080; HTTPS via Caddy/nginx; keep BIND_ADDRESS loopback
   unless a deliberate exposure is intended.
5. Schedule backups (cron lines in §10: SQLite archive keeper or
   `pg_dump`); copy archives OFF the host; test-restore one per month.
6. Optional remote inference: configure the provider row + flip the
   `external_ai` flag = your authorization; read the model manifest's
   disclosure statement before saving.
7. Upgrade/rollback: `DEPLOYMENT.md` §9 contract — backup first, never
   mix API/web revisions, `down -v` is never part of an upgrade.

---

## 8. Release statement

V2.2 delivers Phases A–I as specified, on one branch, as seven
checkpoint pushes plus the C1–C6+F14 audit repairs and the N1–N4/N11
minor closeout (`df8f28f`, release-checked) and the targeted follow-up (`47ed32a`, release-checked; **N2-R1 explicitly deferred** — spaced-path/spaced-argument launcher limitation, see BLOCKERS). Zero FAILs; every gap is
named with its reason and reproduction command. Second-audit findings
N5–N10 and N12 remain **unresolved/deferred** (see BLOCKERS 2026-12-26)
— archive-expansion limits, a multi-process restore lock, verified
telephony caller metadata, real-microphone STT calibration and
real-model SQ/Gheg quality are NOT claimed. Native-Windows execution of
the release checker is likewise **NOT_RUN** (mocked/kernel logic only).
**This manifest does not claim production readiness** — it claims tested
behaviour in this environment, honest classification everywhere else,
and a reproducible path for WorkBuddy and the owner to close the
NOT_RUN rows on real hardware. Branch ownership returns to the project
with this candidate; no intermediate deployments were performed.
