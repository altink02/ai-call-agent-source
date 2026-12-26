# BLOCKERS.md — what is not working, and what unblocks it

**Updated:** 2026-12-22 (Phase 2 implementation). Short, owner-readable. Detailed logs live in
`docs/VERIFICATION_MATRIX.md` and `docs/BLOCKER_LOG.md` (historical WhatsApp /
capacity blockers keep their `B-xx` ids there; this file is the current
cross-phase view).

| ID | Blocker | Why it matters | What unblocks it | Owner action needed |
|---|---|---|---|---|
| **P1-D1** | Docker stack never executed in Arena | Arena has no Docker daemon, so image builds, container DNS, fresh-PostgreSQL migration, and the owner's exact HTTP 500 / React #441 page are **NOT RUN** | Local helper runs `scripts/docker/start.sh` + the probes in `docs/HANDOVER.md` §3 and pastes `status.sh`/`diagnose.sh` output back | Start Docker Desktop, run the commands |
| **P1-D2** | Owner's original HTTP 500 / React #441 exception not yet captured | Root cause can only be *correlated*, not confirmed, without the live log pair (web digest ↔ API exception). Five static defects were fixed; the exact originating exception may be one of them or something only the live stack shows | `scripts/docker/diagnose.sh` sections 6–7 after a reproduction | Send the redacted report |
| **P1-D3** | No model backend downloaded | Phase 2 needs an actual model; nothing in Phase 1 pulls weights | Helper: `docker compose --profile local up -d ollama-cpu` then an owner-confirmed pull (`ollama pull qwen3:4b` — Phase 2 flow) | Confirm download (~2.5 GB) |
| **P1-D4** | PostgreSQL-specific behaviour unverified | Reservation concurrency and pgvector path were only exercised on SQLite here | Run the suite against the compose PostgreSQL | none (helper) |
| **P1-D5** | PowerShell scripts unverified | No PowerShell in Arena | Helper runs `scripts\docker\start.ps1` on Windows | none (helper) |
| **P2-M1** | Phase 2 implemented but **real inference NOT RUN** | The code path, Model Manager, Studio, playground and honesty rules are implemented and mock-verified (226+35 tests), but no runtime/weights exist in the sandbox — green tests ≠ a working model, and scripted providers are **not** language models | Helper runs `docs/PHASE_2_LOCAL_VERIFICATION.md` §1–§7 (connect one runtime → discover → **Test model** → agent → DE/AL/EN playground) and updates `VERIFICATION_MATRIX.md` row 16 | approve the owner-confirmed `ollama pull` (never automatic) |
| **P3-V1** | Live microphone acceptance (Phase 3) | **Implemented + sandbox-verified, hardware NOT RUN**: one shared pipeline (`app/voice/`, ticketed WebSocket, 8-state machine, barge-in, incremental TTS, measured metrics) is covered by the merged 310-test suite (24 conversation-intelligence + WorkBuddy's 50 `tests/voice/`/unit tests) — but this sandbox has no microphone, no faster-whisper/Piper runtime and no speaker, so real speech was never captured here | Helper runs `docs/PHASE_3_LOCAL_VERIFICATION.md` §15 (mic test → live conversation → interrupt → language matrix) on the owner machine and fills matrix rows P3-19/P3-21/P3-22 | none — needs the owner's hardware |
| **P3-Q1** | Phase-2 multilingual quality still unaccepted | DE wrong price / ignored objection, SQ repetition, EN answered in German (25-turn suite). Phase 3 shipped the cheap mitigations (compact prompt, top-2 tool schemas, history budget, loop/unknown rules) but their effect is **not yet proven** — quality stays unaccepted until retested | Re-run the 25-turn suite with `AGENT_PROMPT_COMPACT=1` (default) and compare against HANDOVER §7; if still failing, approve a 3-4B quantised download (disk: 8 GB free, LucidLink cache unbounded — check both first) | owner-confirmed model download (never automatic) |
| **P3-D2** | Silero VAD model presence unverified | The pipeline prefers `models/silero_vad.onnx` (MIT) and falls back to the labelled energy heuristic when absent — the fallback is honest but weaker (noise sensitivity) | `ready.vad.provider` in the Voice Studio shows which one is live on the owner machine; drop the model file in if it says `energy-vad` | optional download of the MIT model (owner-confirmed) |
| **P3.1-L1** | Latency targets pending measurement | TTFA median 3–5 s / p95 < 8 s / stop ≤ 500 ms are **not claimed**: stage metrics are shipped (`metrics.turn`, WS `turn_metrics`), but only the owner machine can run llama.cpp + whisper + Piper together. Piper per-phrase subprocess spawn is the known structural cost after session warm-up | WorkBuddy runs `docs/PHASE_3_1_BENCHMARK.md` and reports per-stage medians/p95 from `metrics.turn`; decide on a persistent Piper process only after that measurement | none (measurement only) |
| **P3.1-Q1** | 4-language quality benchmark not run | The rebuilt prompt (grounding section, natural-conversation rules, stable prefix) has not been scored against the 35-item realistic suite; Phase-2 quality stays unaccepted (P3-Q1) until it is | WorkBuddy executes `docs/PHASE_3_1_BENCHMARK.md` (genuine runs count; simulated labelled) → ≥90 % target, 0 critical-fact failures → update this row and P3-Q1 | none |
| **P3.1-V1** | Voice Library listening tests pending | No per-voice pronunciation/expressiveness notes and no preview exist (Piper voices carry no gender/emotion metadata — showing controls would be fake). `sq_AL-edon-medium` is a community candidate; **no Gheg neural voice exists** | Owner auditions installed voices in the Voice Studio; record notes in this file; only then add preview if a real synthesis path is approved | none (owner listening) |
| **P4-W1** | WhatsApp live calls blocked | No WABA/token/payment/2000-limit/public webhook URL/country config (see `docs/WHATSAPP_OUTBOUND.md` §4 checklist) | Meta account prerequisites + owner budget approval | **explicit approval required — nothing is bought or enabled automatically** |
| **P4-W2** | Twilio | Not implemented as a verified connector; must stay off and labelled | Phase 5 | none yet |

Standing prohibitions (from the contract — not blockers, hard rules): no paid
services, no volume deletion, no secret exposure, no customer calls, no
destructive DB resets, no force-push, no merging to master without
authorization.

## Update 2026-12-22 — owner-machine local model

- **P1-D3 / P2-M1 are superseded for the dev-lite path:** a real CPU-only model now runs and
  answers through the app (llama.cpp b13584 + Qwen3-1.7B-Q4_K_M on LucidLink; see
  `docs/HANDOVER.md` §6). Still **NOT RUN** inside Docker Compose (P1-D1 stays open: the owner
  must create `infra/docker/.env` + `app.env` and free disk for image builds).
- **Disk reserve:** C: free ~6.1 GB vs the 10 GB target. Candidates needing owner approval:
  `docker_data.vhdx` 19.4 GB (hosts an unrelated running Supabase stack), `hiberfil.sys`
  6.7 GB, `pagefile.sys` ~9.7 GB, LucidLink cache 1.6 GB. Speech models stay deferred.
- **LucidLink trial:** weights live only on the mount `C:\Volumes\localai\test`. If the trial
  expires, `start_llm.py` refuses to start; re-download the same GGUF and verify the SHA256 in
  the manifest, or renew.
- **Model quality:** 1.7B Q4 answers DE/EN correctly, SQ in Albanian with imperfect wording,
  and can lapse to German on later mixed-language turns. Next: benchmark a 3-4B quantised model
  when disk/RAM allow, without changing the provider abstraction.

## Update 2026-12-22 (late) — speech providers + multilingual evidence

- **Speech is installed on the dev-lite path:** faster-whisper `base` (int8 CPU) and Piper
  `de_DE-thorsten-medium` weights on LucidLink, both registered as providers and health-tested.
  **Phase 3 update (2026-12-22):** the live microphone call path now exists in-app
  (`app/voice/` WebSocket pipeline) and is sandbox-verified with labelled stand-ins;
  `pipecat-ai` was evaluated and deliberately **not** adopted (decision in
  `OPEN_SOURCE_DECISIONS.md` §7a) — it is not needed and remains uninstalled.
  Real-hardware acceptance is P3-V1.
- **1.7B quality is the main open risk:** 25-turn multilingual suite (HANDOVER §7) shows
  correct DE opening/hours/context, but wrong DE price, ignored DE objection, failing SQ
  (repetition/echo) and EN answered in German. Verified not a prompt bug: the same system
  prompt without tool schemas answers EN correctly; the 4 bound tool schemas push the request
  to ~2,000 tokens and the 1.7B model loses the language directive.
  Cheap mitigations to try first (no new download): fewer tool bindings on the agent, shorter
  `company_facts`/instructions. Proper fix: 3-4B quantised model when disk/RAM allow.
- **Disk:** C: 8.0 GB free (target 10 GB). LucidLink cache (on C:) is 1.8 GB and has no size
  limit configured — every new model read grows the SSD footprint. Do not download another
  model without either limiting the LucidLink cache or freeing SSD space first.
- **Still NOT RUN:** Docker Compose `app + local` boot; restart / LucidLink reconnect.


## Update 2026-12-22 (round 3) — Phase 3 voice verified with synthetic mic; real mic still open

- **Real browser microphone NOT RUN (P3-V1 open):** the voice pipeline works end-to-end over
  the WebSocket with genuine faster-whisper + Qwen3-1.7B + Piper using Piper-synthesised
  input; the browser audio path (getUserMedia, AudioContext playback, local barge-in,
  echo cancellation) needs one owner session — procedure in `PHASE_3_LOCAL_VERIFICATION.md` §5.
- **Latency is not conversational:** 9–24 s speech-end → first audio on 4 CPU threads with the
  ~1,400-token production prompt. Needs a smaller prompt or stronger hardware/model.
- **Model quality (1.7B):** acceptance 23/30 (DE 9/12, SQ 4/6, KS 1/2, EN 9/10). Genuine
  failures: perm price (39/69 vs 89 EUR), ignored price objection, invented opening on an
  unknown date, missing/echoed Albanian answers, invented “open tomorrow”, EN booking without
  callback. No tool calls. A 4B model is assessed but **not downloaded**: C: 10.3 GiB free
  (threshold 10 GiB) and only ~1 GB physical RAM free while Docker/Chrome/WorkBuddy run.
- **Voices:** only `de_DE-thorsten-medium` installed; EN and SQ neural voices are missing and
  eSpeak is never substituted. EN/SQ voice quality is therefore unverified.
- **Pipecat not installed:** `pipecat-ai` 1.19.0 needs torch ≥ 2.5 (~2 GB unpacked) plus
  onnxruntime/transformers; does not fit the SSD budget. Documented decision in
  `OPEN_SOURCE_DECISIONS.md` §7.
- **Docker cleanup needs owner approval:** ~633 MB build cache and ~1.97 GB of stopped
  containers (old `2026_12_15_23-13-28-*` stack, two aloco containers, stopped
  `supabase_edge_runtime_workspace`) are reclaimable without touching the running Supabase
  stack or its volumes. Chrome caches ~3.08 GB can be cleared from Chrome settings.
- **LucidLink trial expiry** is not exposed by the CLI; check the desktop client. If the trial
  ends, re-download the three model artefacts using `docs/model-manifests/` or renew.
- **Still open from earlier rounds:** Docker Compose `app + local` boot not run; 1.7B prompt
  instruction-following; LucidLink cache on C: must be monitored (`scripts/storage_monitor.py`).

## Update 2026-12-22 (Phase 3.1 local round)

- **Human microphone test NOT RUN.** Automated headless-Chrome tests with WAV fake-mic
  input cover the browser path (DE 4 turns, interruption, EN, SQ) — see
  `PHASE_3_1_LOCAL_REPORT.md` §4–5. A person speaking into the laptop microphone is still
  required for acceptance.
- **Disk 9.9 GiB free** (target 15 GiB): ~3.2 GB was removed with owner approval, but
  Windows auto-expanded `pagefile.sys` to 13.83 GB during the RAM-pressure voice test and
  the pagefile must not be reduced to recover space. Next safe lever: Chrome "Cached images
  and files" (~1 GB) via Chrome settings.
- **RAM is the binding constraint for a 4B model:** 0.6–1.0 GiB free with Chrome, Docker,
  WorkBuddy and llama-server running; closing Chrome/Discord/Edge background frees ~4.5 GB.
  Qwen3-4B-Q4_K_M deferred (disk budget also fails). Keep 1.7B for now.
- **1.7B accuracy after fact grounding:** DE 10/12 (prices fixed), EN 9/10, SQ 2/6, KS 0/2
  = 21/30. Remaining: unknown-date invention, booking/troubleshooting callbacks, Albanian
  quality, Gheg unsupported. faster-whisper `base` mishears some words.
- **LucidLink cache 2.73 / 3 GiB:** raise the limit only after the disk budget allows.
- **Unused Docker images (≈3.8 GB reported reclaimable)** appeared after the old containers
  were removed; pruning them needs separate owner approval.

## Update 2026-12-22 (final local acceptance, revision a38b75a)

- **P3.1-L1 PARTIAL:** interruption passes (`audio_stop_ms` 5.3 ms, 0 stale audio); latency
  targets missed — 15-turn voice median first-audio 12.99 s, p95 19.54 s (warm DE 9.5–9.7 s,
  cold 15.9 s). Dominant costs: Piper per-phrase spawn ~3 s, 1.7B generation ~4.7 tok/s,
  prompt eval. Persistent-Piper measurements handed to Arena (0.36 s/phrase after warm-up).
- **P3.1-Q1 FAIL:** 35-item benchmark on Qwen3-1.7B = 14/33 scored (42 %): DE 4/10, EN 7/10,
  SQ 2/10, KS 1/5; 8 critical factual failures (Saturday hours, 24.12 closed, holiday list,
  invented card/walk-in policies, Albanian echo/repetition). 4B deferred: C: 9.6 GiB free
  (<15 target; pagefile 13.9 GB must not be reduced; Docker vhdx 18.17 GiB cannot be
  compacted because wsl.exe is blocked and the shell is not admin), RAM 2.0 GiB free
  (<4 target; Chrome not closed by owner choice).
- **P3.1-V1 PASS (with limits):** owner performed the real microphone test and reported it
  worked; API log shows 11 recognized real-mic utterances in one session plus a restart
  session, no errors, readiness verified. Five Piper voices installed and synthesized
  through the app; no Gheg voice exists; SQ STT with whisper-`base` is poor.
- **Machine state:** Supabase containers were temporarily stopped (names in
  `data/local_voice_mode_stopped.json`; restart with `scripts/local_voice_mode.py
  restore-supabase`); Discord and Edge windows closed; old WorkBuddy installer removed.
  Docker unused images (~3.8 GB inside vhdx) and Chrome cache (~1.1 GB) were offered but
  not approved.

## Update 2026-12-22 (correctness round)

- **P3.1 verdicts above are final** (L1 PARTIAL / Q1 FAIL / V1 PASS with limits). The
  correctness round adds no latency or quality claims of its own — deterministic tests
  are not multilingual or microphone evidence, and no performance gain is claimed.
- **Language switching is honestly unavailable** (`set_call_language` →
  `language_switch_unavailable`): a safe full switch (STT hint + prompt + session +
  voice as one coordinated transition) is out of scope; the action refuses truthfully
  instead of half-switching. Re-enabling it is a scoped follow-up.
- **Persistent Piper:** owner-machine measurements exist (final acceptance F-9:
  0.36 s/phrase with a long-lived process + `-d` WAV-per-line). The product still has
  NO runtime wiring; `scripts/piper_persist_probe.py` remains the documented opt-in
  probe (no downloads, no gain claimed) for reproducing the numbers.
- **Schema timezone default (`Europe/Berlin`) deferred** (correctness finding F21):
  tool layer honours configured timezones with UTC fallback; changing the schema
  default needs an owner decision because it touches prompt-stability expectations.
- **Merge still pending owner handover:** implementation pushed to
  `arena/f5ba8a97-ai-call-agent-source` (rebased onto `91738f1`); PR #1 not merged.
- Unchanged open items from earlier rounds still apply (disk 9.6–10.2 GiB, LucidLink
  cache, Docker cleanup approvals, 1.7B instruction-following).

## Update 2026-12-22 (correctness round 2 — end-to-end connections)

- **FIXED (deterministic, 27 new tests):** ticket confirmation is now server-owned (localized
  question, approval bound to session/customer/action/arguments, rejection cancels, changed
  arguments re-ask, repeated requests re-ask, old "yes" not reused, unbound tools refused,
  permissions still enforced on approval); ticket status "offen" is no longer read as opening
  hours; callbacks are not misclassified as tickets; structured confirmations preserve the
  stored reference/status and drop invented callback times; raw internal UUIDs are blocked.
- **FIXED (SQLite upgrade):** startup reconciliation creates missing model indexes
  (`ix_callbacks_reference`, `uq_callbacks_tenant_reference`) idempotently, reports pre-existing
  duplicate references without deleting rows, and `verify_schema` reports the degraded state.
  Owner `dev.db` upgraded at startup after a SQLite backup (`data/backups/…`, not committed).
- **FIXED (concurrency):** concurrent duplicate ticket/callback writes from separate sessions
  now roll back, re-read and both return the same stored reference/status; sessions stay usable.
- **Genuine 1.7B limitation:** the model selects `create_support_ticket` only for an explicit
  request ("Erstelle bitte ein Support-Ticket …"), not for an indirect one; callback wording
  can be poor. This is the existing P3.1-Q1 model-quality blocker, not a wiring defect.
- **NOT RUN this round:** human microphone re-test, latency, benchmarks, web build.
## Update 2026-12-23 — completion round integrated (connection findings)

Connection findings 1–5 are **REPRODUCED + FIXED** on the integrated branch:
round 2 (`0af4c14`) implemented the server-owned confirmation workflow,
structured confirmations, SQLite index reconciliation and race-safe inserts;
this session added the `tool_sdk` validation-before-gate hardening and two
regression suites (29 + 7 tests) verified against that implementation —
full suite **450 passed**. Full tables: `docs/PHASE_3_1_CORRECTNESS.md`
"Round 2" + §6. PostgreSQL/Docker schema paths **NOT RUN** (no PostgreSQL
here); genuine model selection / mic / latency remain owner-machine items —
**P3.1-L1 PARTIAL / Q1 FAIL / V1 PASS-with-limits unchanged**; round 2's
genuine 1.7B results are reported separately in the correctness report §2.7.
Benchmark rescoring, audible-interruption test, Albanian diagnosis and
persistent-Piper runtime remain separate, not-silent-dropped scope (see
HANDOVER §12).


## Update 2026-12-23 — combined-version local integration check

- **COMBINED CORRECTNESS CHECK: PASS** on tested code revision `e43a1df`
  (combined delivery `94eaad0` + local bounded repairs `a636a62` test isolation,
  `e43a1df` FactGuard callback paraphrase). Requested four files together:
  **105 passed**; full non-hardware suite: **450 passed, 1 skipped**; ruff/mypy clean.
- **Real 1.7B:** ticket `T-577469C9B5` (explicit request → question → approval →
  one row; spoken = stored; owner list match); rejection „Nein.“ → 0 rows;
  callback `R-55569EF916` pending, canonical reference/no-time wording; both
  records persisted across an API restart. Temporary test agents removed.
- **Fixed this check:** real-model callback wording „Callback … erhalten. Sie
  werden bald zurückgerufen.“ now renders the canonical pending confirmation
  (stored reference, no call/time promise) with a deterministic regression test.
- **NOT RUN:** short owner-assisted voice confirmation check (owner absent); no
  microphone, latency or benchmark claims added. PostgreSQL/Docker schema paths
  remain NOT RUN (no PostgreSQL here).
- **Open blockers unchanged:** P3.1-L1 PARTIAL, P3.1-Q1 FAIL, P3.1-V1 PASS with
  limits; persistent-Piper runtime not implemented; PR #1 unmerged.


## Update 2026-12-23 — V2 candidate `055ff3b` local check

- **V2 redesign NOT DELIVERED:** `055ff3b` contains only persistent Piper; sidebar,
  Home shortcut, Voice & Test tabs, Client Simulations, Calendar,
  Settings → Channels → WhatsApp and light/dark theming are absent (routes
  `/calendar`, `/settings/channels` return 404; dark screenshot identical to light).
- **Persistent Piper increment:** real engine warm 0.31–0.55 s/phrase vs legacy
  ~2.2 s/phrase; default remains `legacy`; simulated tests 29/29 pass on Windows
  after bounded fix `c2f9b6b`.
- **Fixed `c2f9b6b`:** bilingual owner service names + embedded `ab` prices now
  bind (DE/EN single-service price answers canonical instead of neutral).
- **Still failing/partial:** multi-service price question neutral; SQ price
  neutral; 24.12 holiday off-topic; Gheg probe generic; ticket tool not bound on
  owner agent; synthetic browser voice recognized STT but reply/TTS not completed;
  human microphone/listening NOT RUN.
- Full report `docs/FINAL_LOCAL_ACCEPTANCE_V2.md`, evidence `docs/evidence/v2/`.


## Update 2026-12-23 — V2 candidate `865b62b` (checkpoint 3/5)

- **PARTIAL acceptance** at final tested code `a5ad3e4` (candidate `865b62b` + 8 bounded repairs). Gates: 524 backend tests, 10 vitest, ruff/mypy clean, build ok.
- **Fixed this round:** /voice/speak wrong seed voice + raw PCM (Replay now audible/playable); settings `/api/v1` double prefix; Client Simulations 8 s timeout; tool bindings 409; booking holiday/hours/past guard; appointment guard evidence/canonical confirmation; elapsed slots + stale calendar banner.
- **Verified:** Chat & Listen real reply/Replay/Stop/read-aloud/new session; Client Simulations save/run/rerun/delete; Calendar owner book/reschedule/cancel; Settings WhatsApp save/mask/mapping; themes light/dark/system; campaign preflight only (no dial).
- **Open/FAIL:** gas-leak hallucination (critical model/prompt; approved example fixes original only, disable/delete reverts), multi-service/cross-language price neutral, SQ/Gheg quality, indirect tool selection, agent reschedule/cancel NOT_IMPLEMENTED, Reports UI NOT_READY, Adaptive/audio simulation unavailable, WhatsApp external EXTERNAL_BLOCKED, human listening NOT_RUN.
- **Piper:** persistent app mode warm 161–210 ms vs legacy 2.2–3.7 s; recommendation only, default legacy. Model download deferred (7.69 GiB free, Lucid cache 2.73/3.0, commit tight).


## Update 2026-12-24 — final release candidate `0507161`

- **PARTIAL acceptance** at final tested code `a27d4aa` (candidate + 8 bounded repairs). Gates: 717 backend tests, 22 vitest, ruff/mypy clean (123 files), production build, DB `adptvscn01` idempotent upgrade. Evidence `docs/evidence/v2_0507161/`.
- **Fixed this round:** Chat & Listen DE/EN/SQ selector; STT beam 5 + domain prompt + shared Whisper cache; capture 1.0 s silence/no browser NS/service-name hints; idempotent migrations; Windows-portable tests; English ordinal dates; callback placeholder phone rejection + promise guard; local-time confirmation question.
- **Verified PASS:** critical safety real model (gas leak/smell DE/EN/SQ emergency refusal; gas boiler work refused; control price 89 EUR); Reports API filters; Contacts CRUD/tags/DNC; Calls detail/transcript/events; 9 adaptive presets + 40-case corpus; correction examples; adaptive run (13.1 s, saved, scorer flags unverified price); audio simulation (score 1.0); persistent Piper warm 127–214 ms; WhatsApp config read (masked).
- **Open/FAIL:** SQ/Gheg quality (SQ discount garbled, Gheg German fallback, SQ synthetic STT garbled+echo); tool routing (DE ticket → request_callback, Gheg booking → callback); booked confirmation prints UTC ISO; EN discount repeats German fact twice; owner agent without facts invented 25 EUR (P3.1-Q1); Live Voice latency median first_audio 7.1 s vs 3–5 s target, SQ 30.4 s, STT 3.4–4.6 s, cold STT 30.9 s; Piper worker restarts=3.
- **NOT_RUN:** human microphone capture and subjective listening; Chat & Listen replay re-click on final candidate; deep Reports UI filter interactions; Contacts import/export UI; real-model reschedule/cancel flow.
- **EXTERNAL_BLOCKED:** WhatsApp live Graph/webhook delivery (Meta credentials + public HTTPS callback); live campaign dialling (telephony transport + voice-worker conversation loop).
- **Resources:** Docker closed; RAM free 5.05/15.66 GB, commit free 4.66 GB, disk C: 15.86 GiB free. Model download still deferred (Qwen3-4B-Instruct-2507 needs RAM/commit headroom + held-out DE/EN/SQ evaluation; 4 CPU threads would worsen latency).

## Update 2026-12-24 — V2.1 focused repairs (application level)

Repaired at application level with regressions (exact changes + tests:
`docs/HANDOVER.md` §17): O2 tool routing (intent validation), O3 UTC ISO in
confirmations (business-timezone rendering, storage unchanged), O4 multilingual
consistency (deterministic discount answers, single-language replies, gheg→sq
renderers), O6 invented price (repro showed the current guard blocks the exact
leak sentence; fail-open raw-text branch hardened + locked by tests), O5
transcript safety (`request_callback` now confirmation-gated — no business
action from an unreliable transcript alone).

Still blocking a production claim — unchanged or new details:

* **O1 / O4 residual — local model language quality.** Garbled SQ/Gheg
  free-form output and mixed-language model replies outside fact sentences
  remain a Qwen3-1.7B limit on this CPU. App layer now guarantees one language
  per reply (foreign non-fact sentences are dropped) and answers fact questions
  deterministically, but fluent SQ/Gheg conversation needs a stronger model or
  owner-approved hardware. Unblocked by: owner hardware decision.
* **O5 latency — hardware measurement required.** first_audio median 7.1 s
  (target 3–5 s), TTFT 10–27 s, cold STT 30.9 s — CPU-bound. App-level
  optimisations already in (beam5, domain prompt, shared Whisper cache, 1.0 s
  silence, persistent Piper 214 ms warm). No hardware performance claim is made
  without WorkBuddy's measurement on the target machine. Unblocked by:
  WorkBuddy retest with timing evidence.
* **O9 human microphone / subjective listening — NOT_RUN (owner).** Synthetic
  mic only so far. Unblocked by: owner participation.
* **O10 WhatsApp / telephony — EXTERNAL_BLOCKED.** Research-only plan now in
  `docs/WHATSAPP_CAPABILITIES.md` (Phase 0 needs Meta verification, Cloud API
  WABA number, tokens, public HTTPS). Nothing was registered, billed or sent.
  Unblocked by: owner credentials + written cost approval.
* **O6 root-cause caveat.** The exact historical emission could not be
  reproduced on the current tree (guard blocks it); a stale API process during
  Round 3 is the leading hypothesis — `build_revision` reports the checkout,
  not the loaded code. The fail-closed hardening + regressions stand regardless;
  WorkBuddy should restart the API at the candidate SHA before retesting.
* **O11 Reports deep UI filters — still NOT_RUN** (API-level verified earlier;
  deep calendar workflow now covered by vitest).

Candidate gates: ruff clean, typecheck 124 files, pytest 741, alembic clean,
tsc 0, vitest 29 (7 files), production build clean. NOT production ready —
WorkBuddy retest checklist in `docs/HANDOVER.md` §17.


## Update 2026-12-24 — V2.1 focused repairs local acceptance

- **PARTIAL** at candidate `a84ab9f` / evidence head `955629f`. Gates: ruff, mypy 124 files, pytest **741 passed**, tsc 0, vitest 29 (after bounded TZ test fix), build clean; alembic head `adptvscn01` (4 pre-existing nullable-JSON drifts on owner DB, V21-N8).
- **Verified fixed:** O6 invented prices (direct + adaptive, fail-closed), O2 verbatim DE ticket & Gheg booking & unseen EN ticket/DE booking/callback/intent-change/ambiguous, O3 local-time rendering/UTC storage/DST (+02 summer, +01 winter EN), O4 single-language discount rendering with raw i18n facts, O5 callback confirmation + no row before confirm + invalid rejected + no 24h promise, O7 persistent Piper switching/lifecycle/recovery (kill → 3.4 s respawn, warm 142 ms).
- **New open defects:** V21-N1 SQ ticket phrasing → callback with invented phone `0043123456789` saved (high); V21-N2 BusinessDiscount schema strips i18n override keys (medium); V21-N3 placeholder `XXX XXX XXX XXX` confirmation question (medium); V21-N4 1.7B +02:00 offset for winter Berlin dates (medium); V21-N5 SQ/Gheg deterministic routing needs aliases (medium); V21-N7 real-model reschedule/cancel NOT_RUN; V21-N8 alembic drift.
- **STT gaps:** configurable beam, explicit cpu_threads, startup warm-up, low-confidence clarification, echo/repetition detection NOT_IMPLEMENTED; German service names still appended to sq/en hints; only request_callback confirmation gate added.
- **Voice synthetic (owner API, 1.7B + Whisper small + persistent Piper):** STT 4.6–4.8 s, model TTFT 16.3 s, first audio 21.2 s (model) / 7.0 s (fact), Piper warm 142–310 ms, voice switch 1.9–4.3 s; targets not met. Human mic/listening NOT_RUN. WhatsApp/telephony EXTERNAL_BLOCKED.
- Owner DB restored from `dev.db.pre-v21-20261224-161710.bak`; app left running at `a84ab9f` with Qwen3-1.7B; both 1.7B and 4B model files preserved.

## Update 2026-12-24 — V2.2 candidate `3fe7930` (Phases A–I)

- **Gates:** ruff clean, mypy 131 files, pytest **872 passed**, alembic
  `v22train01` (upgrade+check), tsc 0, vitest 41 (10), production build
  clean, release_check all_ok. NOT production ready — automated tests
  only; WorkBuddy checklist in `docs/V22_RELEASE_MANIFEST.md` §5.
- **Closed since V2.1:** V21-N1..N5 and V21-N8 (Phases A1–A4); STT
  configuration/low-confidence/echo gaps (Phase B); backup/import/restore
  hardening + owner console (Phase C/D); model manifest + runtime
  profiles + disclosure (Phase E); deployment contracts + scheduled
  backup script (Phase F); Training Studio honesty layer (Phase G);
  isolated A→B migration acceptance (Phase I).
- **New defect found & fixed in V2.2:** `restore_backup` applied
  knowledge/recording files after the extraction temp directory was
  destroyed — every file-bearing restore failed. Fixed + regression
  test at `3fe7930`.
- **Still open / NOT_RUN (no new blockers introduced):**
  * Docker image build + stack start + in-container migrate — no daemon
    here; exact commands in `CLOUD_DEPLOYMENT.md` §13 (**WorkBuddy**).
  * GPU profile, TLS issuance, ufw, week-long cron — no GPU/host here.
  * Cross-engine (PostgreSQL) restore — **by design refused** (tested);
    documented `pg_dump/psql` path only.
  * Real-model SQ/Gheg quality, V21-N7 real-model reschedule/cancel,
    human mic/listening, latency targets (goal only) — **NOT_RUN**.
  * WhatsApp/telephony — **EXTERNAL_BLOCKED** (unchanged: O10).
  * FUTO models — **excluded** (not commercially cleared); Qwen3/Mistral
    defaults unaffected.
  * Free-GPU/account/billing paths — **prohibited by V2.2 rules**, not
    pursued (`RESEARCH_MATRIX.md` §12.5).

### Update 2026-12-25 — WorkBuddy audit conditions C1–C6 + F14: CLOSED (pending re-audit)

All conditions repaired on `arena/f5ba8a97-ai-call-agent-source` with
regression tests (see `docs/HANDOVER.md` §20 for the condition → fix →
test table). Open items that are NOT code defects:

* The audit file `V22_INDEPENDENT_ACCEPTANCE_AUDIT.md` was not present in
  the workspace, remote, or PR comments — repairs executed from the
  message text; "dead provenance code" could not be reproduced and every
  provenance symbol was verified live (pointer welcome).
* "Production readiness" is still not claimed — same residuals as the
  V2.2 release statement (§19 of HANDOVER): owner-DB restore rehearsal,
  real-model SQ/Gheg quality, latency goals, human-mic, WhatsApp/telephony
  external blocks.

### Update 2026-12-26 — second-audit minor closeout: N1–N4 + N11 CLOSED (pending re-audit); N5–N10, N12 DEFERRED

Executed on `arena/f5ba8a97-ai-call-agent-source` from the verified
starting point `16a96ca`; tested code SHA
`df8f28f3ad6bb3d668c7d5ce384c1583f5cf1a32` (release_check all_ok,
977 backend / 41 frontend). Mapping + WorkBuddy delta steps:
`docs/V22_MINOR_CLOSEOUT.md`, HANDOVER §21.

**Closed this round:** N1 canonical language-tag policy (legacy `en-us`
rows enter `en-US` datasets; duplicate contract unchanged) · N2
Windows-safe release-check launching + structured launch-failure
evidence · N3 empty restore-token rejection · N4 spaced-date provenance
masking · N11 documentation reconciliation (historical evidence
labelled vacuous, counts/checklist/pointers fixed). Incidental:
date-flaky calendar-booking test made deterministic.

**Explicitly NOT fixed — recorded unresolved/deferred, not waived:**

* **N5/N6/N7/N8/N9/N10/N12 (second-audit numbering as received):**
  * Archive **expansion limits are not implemented** — the compressed
    upload size cap is NOT an expansion bound; a small zip can still
    expand without limit. Do not claim bounded extraction.
  * The restore lock is **process-local** (threading lock) — it is NOT
    multi-process/multi-instance protection; two processes can still
    restore concurrently. Documented honestly, not solved.
  * Dashboard/console-supplied caller metadata is **not verified
    telephony metadata** — provenance for it rests on the same
    transcript/contact sources; no carrier/SIP-level verification exists.
  * STT regression tests use mocked/scripted hooks — they do **not**
    establish real-microphone calibration; human mic remains NOT_RUN.
  * No real-model SQ/Gheg quality evidence was produced and **no
    production-readiness claim** is authorized by this patch.
* **Native Windows execution of `release_check_v2.py`: NOT_RUN** —
  Linux execution + mocked-Windows resolution tests only; WorkBuddy to
  run the native-Windows steps in `V22_MINOR_CLOSEOUT.md`.
* Spaced-date provenance limit (by design, documented in code): purely
  space-separated 2-digit-year triples and day/month-swapped spaced
  dates are not conclusively dates and remain extractable numbers —
  the fix deliberately does not reject all spaced numbers.
* All earlier residuals stand (owner-DB restore rehearsal, Docker/GPU
  NOT_RUN rows, latency goals unmet, WhatsApp/telephony
  EXTERNAL_BLOCKED, FUTO excluded).

### Update 2026-12-26 — targeted follow-up (N4-R1, D-VAL-1, N11 completion); N2-R1 DEFERRED

Bounded patch on the audited candidate `05dbe2c` (freeze lifted only for
this patch; audited commits + historical evidence preserved). Mapping,
gates and WorkBuddy retest steps: `docs/V22_TARGETED_FOLLOWUP.md`.

* **N4-R1 CLOSED (pending re-audit)** — US-order dates (`12-25-2026`,
  `12 25 2026`, `12-31-2026`) leaked into phone provenance: the span mask
  validated DMY only, so MDY digits entered the authorized transcript set
  and reformatted date digits passed as `verified_input`. Masking is now
  DMY-or-MDY calendar-valid (provenance only — appointment-date
  interpretation unchanged). Documented limits remain: purely
  space-separated 2-digit-year triples and compact digit strings are not
  conclusively dates; this does not solve all number ambiguity.
* **D-VAL-1 CLOSED (pending re-audit)** — Standard-Albanian opening-hours
  questions (`Cilat/Kur janë oraret e punës?`) missed the deterministic
  facts path (`orari|orare` + `\b` vs `oraret`; no SQ weekday routing or
  resolution). Bounded lexical repair in `fact_answers.py`/`fact_guard.py`;
  date-specific questions still abstain without a configured exception.
  Lexical routing ≠ Gheg quality evidence.
* **N11 manifest completion** — §5 checklist rewritten (CURRENT candidate
  identification, build → tsc → tests, scratch-DB warning with resolved-path
  verification, acceptance/deployment separation) and the last nonexistent
  `VOICE_PROFILING.md` Piper pointer fixed (`DEPLOYMENT.md` §5).
* **N2-R1 EXPLICITLY DEFERRED — not fixed, not waived.** The spaced-path +
  spaced-argument limitation of the Windows command launcher remains, for
  broader helper use only. The fixed release-check commands themselves
  were verified by WorkBuddy on native Windows at `05dbe2c` (977/41, eight
  suites green). The helper was NOT expanded to new argument patterns.
  Native-Windows status for the NEW candidate: NOT_RUN (WorkBuddy to run).
* **Still open (unchanged):** N5–N10, N12 (archive expansion limits,
  multi-process restore lock, verified telephony caller metadata,
  real-microphone STT calibration, real-model SQ/Gheg quality) and all
  external/harness blockers (Docker/GPU NOT_RUN, latency goals, WhatsApp/
  telephony EXTERNAL_BLOCKED, FUTO excluded). No production-readiness claim.
