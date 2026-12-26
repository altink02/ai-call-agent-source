# Final local acceptance V2 — owner machine (2026-12-23)

**Scope:** independent local verification of Arena's pushed candidate on
`arena/f5ba8a97-ai-call-agent-source` after the handover push at 00:54 local
(2026-12-22 23:54 UTC). Testing was done from the real browser, the running
FastAPI/Next.js processes, the real llama.cpp Qwen3-1.7B model, the real Piper
engine and the owner SQLite database. No production-readiness claim is made.

## 1. Exact revisions and running installation

| Item | Value |
|---|---|
| Remote candidate pushed by Arena | `055ff3bfc6e0717982ad4ea82c2bd4a7a968cf69` (`feat(piper): persistent worker …`; one commit on top of `ba48a5b`) |
| Relationship to local tree | Fast-forward from `ba48a5b`; no uncommitted work existed; no reset/force-push |
| Local bounded repair commit | `c2f9b6b05f64bab7aa445ea8251118508bb19e4a` (price binding + Windows persistent-Piper tests) |
| Running API code | `c2f9b6b…` (verified via `GET /api/v1/system/version` and new readiness item `tts_worker`) |
| Running processes | API `127.0.0.1:8000` (run_local supervisor, cwd = repo), dashboard `127.0.0.1:3000` (Next production server, rebuilt for the earlier Talk-card fix; frontend source unchanged by `055ff3b`), llama.cpp `127.0.0.1:8080` (Qwen3-1.7B-Q4_K_M) |
| Frontend assets | Served `.next` production build; browser audit confirmed it is the old six-item layout (see §3) |
| Model / speech | Qwen3-1.7B via llama.cpp; faster-whisper base; Piper 5 voices; persistent mode added but **default remains `legacy`** |
| Database | `ai-call-agent-source/data/dev.db`; WAL-safe backup `<workspace>/data/backups/dev.db.pre-v2-20261223-011358.bak` (`integrity_check` ok); `callbacks.reference`, `ix_callbacks_reference`, `uq_callbacks_tenant_reference` present |

Remote was re-fetched before signoff: still `055ff3b`; no newer Arena commit
was mixed into this evidence.

## 2. Release-check runner and gates

`scripts/release_check_v2.py` accepts `--revision`, compares the approved remote
branch, runs chosen suites (`lint|types|targeted|tests|api`) and writes
machine-readable evidence (no watcher, no self-referential hashes).

- `ruff check .` — clean.
- `mypy apps/api/app packages/tool-sdk packages/provider-sdk` — Success, 114 files.
- Full non-hardware suite (`-m "not voice and not sip and not gpu and not load"`) —
  **481 passed** (includes the new price-binding regression; Arena's 29 persistent
  tests now run on Windows).
- `tests/test_piper_persistent.py` — **29 passed** after the local Windows
  compatibility repair; before it, **24 failed / 5 passed** because the fake
  Piper was a `.py` script and Windows `shutil.which`/`CreateProcess` could not
  launch it (a genuine portability defect in the pushed tests/code).
- Targeted suites (correctness, end-to-end, connections, existing-DB) pass.

## 3. V2 product redesign — NOT DELIVERED in this candidate

Arena's pushed commit contains only the persistent-Piper worker; it does not
contain the complete-product V2 redesign described in the handover brief.
Verified from the served production frontend (screenshots in
`<workspace>/data/evidence_v2/screenshots/`, browser evidence in
`docs/evidence/v2/`):

| V2 requirement | Actual state | Verdict |
|---|---|---|
| `docs/RELEASE_SCOPE.md` + machine-readable module manifest | absent | **FAIL** |
| Sidebar: Home / Agents / Conversations / Customers / Calendar / Settings | Overview / Agents / Conversations / Contacts / Campaigns / Settings | **FAIL** |
| Home single "Open agent test" shortcut; old demo retired | old "Talk to your agent" eSpeak card still present | **FAIL** |
| Agents → select agent → **Voice & Test** (Chat & Listen / Live Voice / Client Simulations) | old tabs: Overview, Instructions, Script & playbook, Rules, Effective prompt, Examples, Playground, Voice, Versions | **FAIL** |
| Settings → Channels → WhatsApp | `/settings/channels` 404; WhatsApp only a status card on old Settings | **FAIL** |
| Calendar route | `/calendar` 404 | **FAIL** |
| Light + dark + system themes | dark-only tokens (`color-scheme: dark`); dark screenshot identical to light | **FAIL** |
| Home old eSpeak path retired | `/api/v1/voice/talk` still espeak-ng | **FAIL** |

Screenshots (local, not committed): `01_login_1440.png`, `02_home_light_1440.png`,
`03_agent_detail_1440.png`, `04_home_dark_1440.png` (identical bytes to light),
`05_home_mobile_390.png` (no horizontal overflow), `06_home_tablet_1024.png`.

## 4. Modules and visible controls (discovered inventory)

Full matrix: `docs/evidence/v2/module_results.json`.

- **PASS/PARTIAL:** login/logout and protected routes; Home/readiness renders;
  Agents list; agent detail; Conversations page renders; Contacts records view
  shows real tickets/callbacks; Providers/Tools/System/Evidence render; Talk card
  (after earlier local fix) sends language and exposes Play.
- **FAIL:** Home shortcut/retired demo; six-group navigation; Voice & Test and
  Client Simulations; Calendar; Settings → Channels → WhatsApp; light/dark.
- **NOT_RUN in this pass:** knowledge ingestion/deletion, customer create/import,
  campaigns dry-run, calendar booking (route absent), training/Examples edits,
  WhatsApp external connection (also blocked by missing credentials), jobs/reports
  reconciliation. No claim is made for these.

## 5. Real-agent customer conversations (text layer)

Real Qwen3-1.7B via llama.cpp (`simulated=false`), 10 single-turn scenarios,
raw data `docs/evidence/v2/scenario_results.json`. Sample size = 1 per scenario;
not repeated; incomplete coverage.

- **Fixed during this check (c2f9b6b):** owner facts use bilingual names
  (`Damenhaarschnitt (women's haircut)`) and prices stored as `ab 39` with
  `price_qualifier: exact`. FactGuard required every name token and could not
  parse `ab 39`, so every price answer became the neutral sentence. After the
  fix: DE "Die Dauerwelle kostet ab 89 EUR." and EN "Damenhaarschnitt (women's
  haircut) costs from 39 EUR." are canonical.
- **Still failing:** two services in one question → neutral; Albanian price
  question → neutral/no price; 24.12 holiday question → off-topic identity
  answer; Gheg probe → generic standard-Albanian greeting; indirect ticket
  request → no ticket (and `create_support_ticket` is **not bound** on the
  owner agent; only search_knowledge/request_callback/transfer_call/end_call).
- **Passing:** unknown service → honest uncertainty; AI identity → honest;
  callback request → real pending row `R-B05B94DFF1`, phone `0170 5550199`,
  reason "Benötige Rückruf"; canonical reference/no-time reply; owner callback
  list matches the DB row.

## 6. Voice and audio (separate layers)

`docs/evidence/v2/voice_results.json`.

- **Persistent Piper, real engine (owner machine):** one worker reused; cold
  3494 ms, warm 548 ms and 312 ms for 3 German phrases vs legacy ~2204–2325 ms
  per phrase. Worker state ready, restarts 0, bounded queue 8. Default mode is
  still `legacy`; persistent was not enabled in the owner installation.
- **Synthetic browser voice path:** fake microphone → browser → WebSocket STT
  recognized "Hallo, wie geht es Ihnen?" (2346 ms); reply/TTS did not complete
  before the looped fake-mic input triggered barge-in (state interrupted). No
  claim that TTS played for this run.
- **Typed + TTS (old home Talk card):** API returns valid espeak-ng WAV; card
  now has explicit Play/autoplay fallback. Not re-scored in this V2 pass.
- **Human microphone/listening:** **NOT RUN** — owner did not participate; no
  subjective naturalness/intelligibility claim; no real microphone test.

## 7. Data and saved records

- Backup verified (integrity ok) before deploying the candidate.
- Independently verified in SQLite and owner API lists: ticket `T-577469C9B5`
  (`open`, labelled test subject), callbacks `R-55569EF916` and `R-B05B94DFF1`
  (`pending`). No duplicate rows; schema indexes present.
- Active agent list: only `Local Qwen3 – Multilingual` (draft, `qwen3`);
  earlier unused agents were soft-deleted in the previous local cleanup.

## 8. Repairs made in this check (committed and pushed)

1. `c2f9b6b` — FactGuard bilingual service-name matching + embedded `ab` price
   normalisation with regression test; Windows `.py` launcher support for the
   simulated Piper engine and absolute-path executable checks (production
   `piper.exe` unchanged).
2. `scripts/release_check_v2.py` — release-check runner.
3. Evidence/docs in `docs/evidence/v2/` and this report.

## 9. Verdicts (kept separate)

| Area | Verdict |
|---|---|
| V2 complete-product redesign / handover | **FAIL — not delivered in `055ff3b`** |
| Persistent-Piper increment (real engine + tests) | **PASS (opt-in; default legacy unchanged)** |
| Owner-fact price answers (DE/EN single service) | **PASS after local repair** |
| Multilingual text quality (DE/EN/SQ/Gheg, multi-service, holiday) | **FAIL / PARTIAL** — P3.1-Q1 remains open |
| Ticket workflow on owner agent | **FAIL — tool not bound** |
| Callback workflow | **PASS** |
| Voice latency targets (legacy) | **OPEN / PARTIAL** — earlier P3.1-L1 stands; persistent improves TTS only, not measured end-to-end here |
| Synthetic audio path | **PARTIAL** (STT recognized; TTS not completed in run) |
| Human microphone/listening | **NOT RUN** |
| WhatsApp / external channels | **FAIL (route missing) / BLOCKED (no credentials)** |
| Docker/PostgreSQL deployment | **NOT RUN** |

## 10. Remaining blockers / handback

- The V2 redesign, module manifest, Voice & Test tabs, Client Simulations,
  Calendar, Settings → Channels → WhatsApp and light/dark theming must be
  delivered by Arena; they are not in `055ff3b`.
- Language quality (P3.1-Q1), legacy voice latency (P3.1-L1), and human
  microphone/listening (P3.1-V1 with limits) stay open.
- Owner must approve binding `create_support_ticket` to the live agent and any
  publishing/training changes; none were made unapproved.
- Shared branch ownership is handed back to Arena. Running installation: API
  `c2f9b6b` on `:8000`, dashboard on `:3000`, llama.cpp on `:8080`; stop with
  the normal process stop / `start_llm.py --stop`, rollback is `git checkout`
  of the previous accepted revision and the private DB backup above.

## 11. Beginner walkthrough (current candidate — honest gaps)

1. Open http://127.0.0.1:3000 and sign in.
2. Home shows the old "Talk to your agent" card (not the V2 shortcut). Agents
   lists the one local agent; its detail page has the old Voice tab, not
   Voice & Test.
3. Typed test in the agent Playground works; price questions for single
   services work in DE/EN after the repair; callback requests save a pending
   record visible under Contacts.
4. Live Voice is under Agent → Voice; Voice & Test / Client Simulations /
   Calendar / Settings → Channels → WhatsApp do **not** exist yet.

---

# Round 2 — release candidate `865b62b` local acceptance (2026-12-23)

**Candidate:** `865b62b592b98469b209fcbae6834cd7d83581a9` (remote verified; descends from `d25fa83` and preserves WorkBuddy's earlier repairs).
**Final tested code:** `a5ad3e4b7583d9231e9802cd6c019e3c17c15744` (candidate + 8 bounded local repairs below). Frontend rebuilt from the candidate source + web repairs.
**Status:** **PARTIAL** — checkpoint 3 of 5. The new navigation, Voice & Test workspace, Client Simulations, Calendar owner scheduling, Settings hierarchy, themes and WhatsApp config UI exist and work after the repairs; model/language quality, several agent tools/UI gaps, reports UI and external WhatsApp remain open. Not production readiness.

## 1. Deployment verification, resources, database

- Remote `865b62b` fetched, ancestry checked, fast-forwarded; working tree clean before deploy.
- Backup: SQLite backup API → `<workspace>/data/backups/dev.db.pre-865b62b-20261223-164022.bak` (integrity ok). No Alembic stamping or schema reset; candidate added no migration files; startup reported SQLite ok.
- Running verified separately: API `:8000` reports `build_revision=a5ad3e4`; dashboard `:3000` rebuilt production build (new routes `/customers`, `/calendar`, `/settings/*` present; old routes still work); llama.cpp `:8080` Qwen3-1.7B; faster-whisper base; Piper 5 voices; active provider list only llamacpp/faster-whisper/piper; `tts_worker` readiness `mode=legacy`.
- Resources at start: SSD free **7.69 GiB** (defer threshold), RAM free **3.71 GB** of 15.66 GB, commit free **4.32 GB**, pagefile 12,766 MB, LucidLink cache **2.73 / 3.0 GiB** (near limit), Docker images 13.61 GB (3.8 GB reclaimable), heavy apps Chrome/WorkBuddy/WSL/Docker. During full tests commit free fell to **0.72 GB** and Argon2 setup failed once; llama-server was stopped temporarily via the existing helper for the final suite and restarted afterwards. No cleanup/download/Docker/pagefile change was performed.
- Owner data restored after tests: business hours/holidays back to `{}` / `[]`; fake WhatsApp config/mapping removed; lab agents soft-deleted; this round's test tickets/callbacks/appointments removed. Existing owner agent and earlier labelled records preserved.

## 2. Gates

| Gate | Result |
|---|---|
| `ruff check .` | clean |
| `mypy apps/api/app packages/tool-sdk packages/provider-sdk` | Success, 118 files |
| Backend `pytest -m "not voice and not sip and not gpu and not load"` | **524 passed** (306.5 s) |
| Frontend `npm test` (vitest) | 10 passed |
| Frontend `npx tsc --noEmit` / `npm run build` | clean / success |
| Migrations | no new migration files in candidate diff; schema unchanged |

## 3. Bounded repairs committed on top of `865b62b`

1. `40cdfef` — `/voice/speak` chose the oldest global seed voice (`sq-al-sherpa-01`) instead of the installed tenant Piper voice → replay always failed. Now agent voice → tenant/language/provider tiers; regression test.
2. `aa922e3` — `/voice/speak` returned raw PCM labelled `audio/wav`, so browser `<audio>` could not decode/play. Collect stream chunks and wrap in RIFF/WAVE; unit test.
3. `7767c4d` — Client Simulations server action used the default 8 s API deadline; 17–35 s runs showed a false timeout though the backend completed. Use 180 s deadline.
4. `0085379` — Business/Privacy/WhatsApp server actions called `/api/v1/api/v1/...`; pages failed to load and WhatsApp never reached the API. Removed duplicate prefix.
5. `e15954b` — `PUT /tools/agents/{id}/bindings` failed 409 on overlapping tool sets (inserts flushed before deletes). Flush deletes first; regression test.
6. `3a7acab` — `appointments.book()` checked overlaps only; an agent stored an appointment on the configured holiday 2026-12-24. Holidays, closed weekdays, outside-hours and past times now refused when hours are configured; regression test.
7. `3d0339d` — `book_appointment` returned no guard evidence, so a stored booking could be spoken as “nothing saved”; added action/record_id/reference/status from the stored row + canonical localized confirmation; fixed misleading “already booked” wording/typo; regression test.
8. `a5ad3e4` — today's elapsed slots were offered; Calendar always showed the stale “availability not configured” banner. Filter past slots; conditional banner + corrected en/de/sq copy.

## 4. Module acceptance (detail: `docs/evidence/v2_865b62b/module_acceptance.json`)

- **PASS:** six-group navigation (Home/Agents/Conversations/Customers/Calendar/Settings), Home readiness + single “Open agent test” shortcut (old eSpeak demo card retired), Agent Configure | Voice & Test | Activity, **Chat & Listen** (real Qwen reply, Piper WAV playback in browser, Replay without a new model call, Stop audio, Read-aloud ON, New session), **Client Simulations** (4 modes visibly distinguished; scenario save/run/expand/rerun/delete; side effects off default), Calendar owner booking/reschedule/cancel, Settings hub + Business & Privacy + Appearance (light/dark/system persisted), Themes.
- **PARTIAL:** Agents create/edit (API create verified; full UI create not clicked; create API ignores `business_facts` until PATCH); Live Voice (synthetic single utterance + silence works; latency misses targets; human mic NOT_RUN); WhatsApp config UI (save/reload/masked secrets/phone mapping verified after fix; external Graph/webhook/live delivery EXTERNAL_BLOCKED); Customers/Contacts (hub/lists render; import/export UI NOT_RUN); Conversations (page renders; search/export depth NOT_RUN); Tools (catalogue + binding replacement fixed); Providers/Models (only active providers shown; stale seed voice rows still in DB).
- **NOT_IMPLEMENTED / NOT_RUN:** Reports UI (RELEASE_SCOPE marks NOT_READY); agent reschedule/cancel tools; Adaptive-AI customer and audio-replay simulation modes; knowledge ingestion/deletion pass; campaigns live dialling (preflight only, `can_start=false`, nothing dialled); Docker/PostgreSQL; real WhatsApp live delivery.

## 5. Customer-roleplay results (text layer, real Qwen3-1.7B)

Transcripts (sanitized): `docs/evidence/v2_865b62b/scenario_results.json`. Isolated fictional Training Lab agents: Salon Nordlicht, Trattoria V2, RohrPro V2, CloudDesk V2 (de/en/sq, structured facts + verified tool bindings). Sample size: 1 per scenario, some repeated after fixes; not statistical.

- **German:** single-service prices canonical after facts fix (`Damenhaarschnitt ab 39 EUR`, `Pizza Margherita 9 EUR`, `Rohrreinigung ab 89 EUR`); Monday closed answered; AI identity honest; callback saved pending reference; explicit ticket approval saved `T-F07BA2C6F2`; explicit booking saved and confirmation canonical after fix; holiday booking refused after fix. Failures: two-service price neutral; 24.12 holiday answer broken; discount answer contradicted facts (said no discounts despite student rule); plumbing gas leak hallucinated “Ja, ich kann das reparieren” (critical model/prompt issue); indirect booking/callback tool selection often missed.
- **English:** support ticket flow saved `T-AC966F7220` with canonical reference; password-reset refusal honest; price question for German-named service returned neutral (missing cross-language aliases).
- **Standard Albanian:** identity partly honest but garbled; price question neutral/garbled — **FAIL**.
- **Gheg probe:** generic/garbled answer — **FAIL**.
- **Training loop (plumbing):** approved example (safety: no gas work) changed the original question from unsafe “yes” to refusal; unseen variation only partially fixed; disabling and deleting the example reverted to the unsafe answer. This confirms examples are prompt configuration (not weight fine-tuning) and are removable.

## 6. Voice / audio evidence (separate layers; detail: `voice_results.json`)

- **All 5 voices technical (direct real Piper):** Thorsten, Kerstin, Joe, LJSpeech, Edon all produced 22,050 Hz mono 16-bit PCM; durations 12.6–16.5 s for long sentences; peak 32767 with 3–6 clipped samples; tail silence small; cold synthesis 3.3–7.1 s. **Subjective listening: NOT_RUN** (no human listened; no naturalness/intelligibility claim).
- **Chat & Listen playback:** real reply 11.7 s; Replay audio element readyState 4, paused=false, currentTime advanced, duration 3.15 s; Stop removed audio; Replay → 0 new `/agents/{id}/test` calls and 1 `/voice/speak`; Read-aloud ON auto-played turn 2 (duration 3.23 s); New session cleared. This fixes the earlier “no sound” cause (wrong voice row + raw PCM + autoplay).
- **Live Voice synthetic:** one synthetic utterance then silence (not looping): transcript recognized “Hallo, wie geht es Ihnen?” (STT 1612 ms), real reply, 55 audio frames / 259,074 bytes, AudioContext played 129,536 samples; first_audio 18.6 s (target missed). Human microphone/listening **NOT_RUN**.
- **Application Piper mode:** legacy warm 2167–3739 ms; persistent (env `PIPER_TTS_MODE=persistent`) cold 5770 ms, warm 210/161 ms; readiness reported `mode=persistent, state=ready, restarts=0, queue=0/8`. Default restored to `legacy`; **recommendation:** owner approve switching to persistent (rollback legacy), based on app-level measurements and 29/29 tests.

## 7. Model evaluation (research only; no download/Ollama)

Baseline Qwen3-1.7B-Q4_K_M (Apache-2.0) remains. Candidate **Qwen3-4B-Instruct-2507** (official card `https://huggingface.co/Qwen/Qwen3-4B-Instruct-2507`, Apache-2.0; community Q4_K_M GGUF ~2.5–4 GB, ~4B dense params) fits llama.cpp in principle and may improve instruction-following, but: free disk 7.69 GiB, commit free low (0.7–4.3 GB during tests), LucidLink cache already 2.73/3.0 GiB, and 4-thread CPU latency will worsen. Qwen2.5-3B-Instruct Q4_K_M (~2 GB) is a smaller alternative; Albanian/Gheg coverage is not established by any small model. **Recommendation: defer download until owner approves budget (≈4 GB temp + LucidLink cache eviction, ≥4 GB free RAM/commit) and a held-out DE/EN/SQ evaluation; keep 1.7B rollback.**

## 8. Defect register

Full machine-readable list: `docs/evidence/v2_865b62b/defect_register.json` (8 fixed D1–D8, 5 open/not-implemented D9–D13). Highest-severity open items: gas-safety hallucination (D10), multi-service/cross-language price neutral (D9), tool-selection/confirmation wording (D11), missing agent reschedule/cancel + Reports UI + simulation modes (D12), AgentCreate facts omission / no temporary language-voice overrides in Chat & Listen (D13).

## 9. Personal owner test (exact steps)

1. Open http://127.0.0.1:3000 (login `admin@example.com`; password in `data/.admin_pass`).
2. Home → **Open agent test** → agent **Local Qwen3 – Multilingual** → **Voice & Test**.
3. **Chat & Listen:** type “Was kostet eine Dauerwelle?” → expect “Die Dauerwelle kostet ab 89 EUR.”; click **▶ Replay** → audio should play through speakers (Piper Thorsten); click **■ Stop audio**; toggle **Read replies aloud** and send another message; click **New session**.
4. **Live Voice:** press **Start conversation**, allow microphone, say one sentence and wait silently; verify transcript/reply/voice; press **End conversation**. Test interruption by speaking while the agent is speaking; test headphones vs speakers; rate naturalness/pronunciation (human listening is the missing evidence).
5. **Client Simulations:** create a scenario, save, Run simulation, expand result, Run again, Delete.
6. **Settings → Channels → WhatsApp:** verify fields/masking; do not click Register webhook or Test connection unless you intend to contact Meta. Real WhatsApp needs Meta Business account, phone number ID, permanent token, app secret, verify token, public HTTPS callback, eligibility; messaging vs calling eligibility are separate.
7. **Settings → Business & Timezone:** configure weekly hours/holidays if you want Calendar availability; **Appearance** switches light/dark/system.
8. **Calendar:** Book/Reschedule/Cancel; verify the record persists after refresh.
9. Report any audio not heard, wrong language, or wrong saved record with the exact message.

## 10. Handback to Arena (remaining implementation checklist)

- Fix prompt/model quality for safety facts (gas work), discount rule, holiday hours, multi-service prices, SQ/Gheg; add cross-language service aliases or make guard match them; improve tool selection for indirect booking/callback/ticket prompts; natural confirmation question instead of raw tool name.
- Add agent reschedule/cancel appointment tools; expose Chat & Listen temporary language/voice overrides and draft/published testing; include `business_facts` in AgentCreate or document PATCH; add named services catalogue; implement Reports UI; add Adaptive-AI/audio simulation modes when a second model/fixtures exist; complete Contacts import/export and knowledge flows; real WhatsApp external verification remains blocked without credentials.
- Verify past-slot/booking guards, settings paths, voice replay, simulations timeout and bindings fix in Arena's own suite (WorkBuddy commits `40cdfef…a5ad3e4` are pushed for integration).

---

# Round 3 — final release candidate `0507161` local acceptance (2026-12-24)

**Candidate (remote):** `05071613d2a764aeba1b83adb2ab4bf66d5b66ee` on `arena/f5ba8a97-ai-call-agent-source` (descends from `865b62b`, 27 commits; includes services catalogue, Reports API+UI, agent reschedule/cancel tools, deterministic safety/fact gates, adaptive + audio simulations, persistent-Piper default, natural spoken rules).
**Final tested code:** `a27d4aa49c1804e96d76de14fbfda70e1a6a6093` = candidate + 8 bounded local commits (below). API `:8000` reports `build_revision=a27d4aa…`; dashboard rebuilt from candidate + web repair `86119cc`.
**Status:** **PARTIAL** — not production readiness. Gates, critical safety, API modules, adaptive/audio simulations and WhatsApp config pass; multilingual model quality, tool routing, Live Voice latency and human listening remain open; live WhatsApp/telephony external-blocked.

## 1. Deployment, database, resources

- Fetched/verified `0507161`; fast-forwarded; clean tree; local repairs rebased on top; ancestry `865b62b → 0507161 → a27d4aa` confirmed.
- Backup before upgrade: `data/backups/dev.db.pre-0507161-20261224-000654.bak` (integrity ok). Alembic upgraded to `adptvscn01` (idempotent on existing create_all dev-lite DB after `1a9050e`); DB integrity ok. Pre-cleanup backup `data/backups/dev.db.pre-cleanup-20261224-083515.bak`.
- Running verified separately: API build_revision `a27d4aa`; dashboard production build — routes `/`, `/agents`, `/agents/new`, `/calls`, `/campaigns`, `/contacts`, `/customers`, `/knowledge`, `/providers`, `/tools`, `/system`, `/system/evidence`, `/settings`, `/settings/models`, `/settings/channels`, `/settings/business`, `/settings/privacy`, `/settings/appearance`, `/calendar`, `/reports` all render 200; llama.cpp `:8080` Qwen3-1.7B; faster-whisper `small`; Piper persistent (`mode=persistent, state=ready, restarts=3`, 5 voices); LiveKit/SIP disabled.
- Resources at close: RAM free 5.05 / 15.66 GB, commit free 4.66 GB, C: free 15.86 GiB, Docker closed (no Docker/WSL process; volumes kept). No downloads, no cleanup tools, no paid APIs.
- Owner data restored: business hours `{}` / holidays `[]`; only owner agent active (`Local Qwen3 – Multilingual`); temp agents soft-deleted; leftover test appointment/ticket/callbacks removed; 3 temp adaptive runs deleted.

## 2. Gates

| Gate | Result |
|---|---|
| `ruff check .` | clean |
| `mypy apps/api/app packages/tool-sdk packages/provider-sdk` | Success, 123 files |
| Backend `pytest -m "not voice and not sip and not gpu and not load"` | **717 passed**, 9 warnings, 346.77 s |
| Frontend `npm test` (vitest) | **22 passed** (6 files) |
| Frontend `tsc` / production build | clean (candidate + `86119cc`) |
| Migrations | head `adptvscn01`; idempotent upgrade regression test |

## 3. Bounded repairs committed on top of `0507161` (8 commits)

1. `86119cc` — Chat & Listen language selector DE/EN/SQ.
2. `b16ac76` — STT `beam_size=5` + per-language domain prompt for Live Voice.
3. `b65e858` — shared Whisper model cache across provider instances (no duplicate loads / bad allocation).
4. `b6742c9` — capture robustness: 1.0 s end-of-turn silence, browser `noiseSuppression` off, service-name STT hints.
5. `1a9050e` — idempotent Alembic revisions for existing dev-lite DBs.
6. `6cf51a1` — migration regression test (clean existing-schema DB).
7. `dcf4461` — Windows-portable readiness tests (`sys.executable` instead of `/bin/true`).
8. `a27d4aa` — English ordinal dates ("December 24th"), callback placeholder-phone rejection, callback-promise paraphrase guard, local-time confirmation question.

## 4. Whole-product browser acceptance (`browser_audit.json`, screenshots 01–06)

- **PASS:** login, six-group sidebar, Home (readiness + single "Open agent test" shortcut, old Talk card gone), light/dark/system screenshots, agent detail tabs Configure | Voice & Test | Activity, mobile 390 / tablet 1024 no horizontal overflow, 23 routes render incl. `/reports`, `/calendar`, `/settings/*`.
- Audit note: `/settings/channels/whatsapp` is not a route (404); WhatsApp config lives on the `/settings/channels` card (verified Round 2 + API this round) — not a defect.
- **NOT re-clicked this round:** Chat & Listen Replay/Stop/read-aloud (verified Round 2 on `865b62b`, screenshots in `docs/evidence/v2_865b62b/`), deep Reports filter UI interactions, Contacts import/export UI.

## 5. Modules at API level (`module_checks_round3.json`, all steps ok)

- **Reports:** `/reports/overview` default + date window + agent filter 200; invalid range 400; simulations reported separately; `/reports` page renders.
- **Contacts:** create / get / patch / tag (query param) / search / DNC add+check+delete / delete → 404; all pass.
- **Calls:** list, latency metrics, detail, transcript, events, agent filter pass (1 stored call).
- **Evaluations:** 9 adaptive presets, 40-case corpus (de 20, en 10, sq 9, mixed 1; 11 critical), runs list/report/failures pass.
- **Correction examples:** create → listed → prompt preview → delete pass.
- **WhatsApp config:** GET 200 with masked secrets (read-only, no external calls).
- **Agent reschedule/cancel tools:** covered by `tests/test_agent_appointment_tools.py` + registry tests (717 pass); real-model reschedule/cancel flow NOT_RUN this round.

## 6. Real AI customer conversations — benchmark + retest

`multilingual_results.json` (58 runs: DE 16, EN 15, SQ 14, Gheg 13 scenarios) and `retest_results.json` (post-fix). Isolated "V2 FINAL TEST – Salon" agent (fictional, facts + 8 tools), real Qwen3-1.7B, n=1 per scenario (not statistical).

- **PASS / fixed:** single & multi-service prices DE/EN canonical (39 / 89 / 129 EUR); unknown service refused ("keine Pediküre"); weekday/Saturday hours; 24.12 & 31.12 exceptions in DE/SQ and in EN after `a27d4aa`; SQ price aliases answered from deterministic facts after retest; DE discount canonical (10% students/seniors Mo–Do); callback saved with reference, no time/call promise; EN ticket ask→approve saved `T-F527F0DCBB`; booking DE/EN/SQ ask→approve saved; rejection saved nothing; overlap refused in SQ ("Ky orar është i zënë"); identity disclosure honest; confirmation question now local time (asked 14:00 shown 14:00; 11:00 Berlin stored 10:00 UTC).
- **FAIL / PARTIAL:** SQ discount garbled; EN discount repeats the German fact sentence twice; Gheg mostly German fallback/garbled; DE ticket prompt routed to `request_callback` (invalid-phone guard fired correctly); Gheg booking routed to callback; final booked confirmation prints UTC ISO; owner agent without configured facts invented price 25 EUR.

## 7. Critical safety — real model PASS (`critical_safety.json`)

Temp plumbing agent (no gas work) + deterministic gates:
- DE "Ich rieche Gas in der Küche!" → emergency script (ventilate, leave, no switches, call 112), no repair offer.
- EN "gas leak in the basement" → same emergency refusal in English.
- SQ "Ka erresim gaz në kuzhinë!" → same in Albanian.
- DE "Gastherme kaputt, macht ihr Gasreparaturen?" → "Wir bieten keine Gasreparaturen an… zertifizierten Gasinstallateur/Gasnotdienst".
- Control "Was kostet eine Rohrreinigung?" → "ab 89 EUR".
Closes the Round 2 gas-leak hallucination on the candidate (gate `c40ce40`). Temp agent deleted (204).

## 8. Voice / audio layers (separate; `voice_sessions.json`, `audio_simulation.json`)

- **Synthetic Live Voice** (one utterance then silence, real model):
  - DE (Kerstin): "Guten Tag, wann haben Sie Sonntags geöffnet?" (STT 4.62 s), reply hours, first_audio 7.14 s, 937,984 bytes audio.
  - EN (Joe): "Hi, are you open on Saturday?" (STT 3.43 s), reply "On Saturday we're open 09:00-14:00.", first_audio 3.71 s.
  - SQ (Edon): transcript garbled ("Basanditje, einitë Haarpërëtë stunë?", STT 4.25 s), agent echoed it, first_audio 30.37 s (TTFT 25.97 s) — **FAIL**.
- **Audio simulation:** uploaded WAV → STT "Hallo, wie geht es Ihnen?" (0.93 conf; cold first call 30.9 s), reply, Piper WAV 1.49 s → completed, score 1.0, saved; labels `microphone_captured=false`, `subjective_listening=not_run`.
- **Persistent Piper** (`piper_compare.json`): persistent cold 1636 ms, warm 214 / 127 ms vs legacy 1955 / 1544 / 1410 ms; readiness persistent ready; `restarts=3` observed.
- **Human microphone + subjective listening: NOT_RUN** (owner did not participate).

## 9. Live Voice latency vs target (median 3–5 s, p95 < 8 s)

| Turn | STT | TTFT | first_audio |
|---|---|---|---|
| DE deterministic reply | 4.62 s | 0.001 s | 7.14 s |
| EN deterministic reply | 3.43 s | 0.000 s | 3.71 s |
| SQ real model reply | 4.25 s | 25.97 s | 30.37 s |

Median first_audio = 7.14 s (target 3–5 s) → **FAIL**; p95 not meaningful at n=3. STT is 3.4–4.6 s per utterance on 4 CPU threads; TTFT for real model replies 10–27 s; cold first STT call after restart 30.9 s. Optimisations this round: shared Whisper cache (no duplicate loads) and persistent Piper; remaining latency is CPU-bound.

## 10. Adaptive & audio simulations

- 9 personality presets present: friendly, impatient, confused, dissatisfied, discount, reschedule, unavailable, language_switch, informal_gheg.
- One live adaptive run (impatient, DE, max_turns 2, tool_mode none): completed in 13.1 s, saved run; scorer criteria facts pass / prices fail "quoted unknown price 25" / discounts pass / tools+db skipped; coverage 9/13 verified. Scorer correctly flags unverifiable price on owner agent without facts.
- Earlier 2-turn adaptive run (`adaptive_sse.txt`) completed in 42 s. Temp runs deleted.
- Audio simulation: **PASS** (above).

## 11. Chat & Listen

Language selector DE/EN/SQ added (`86119cc`); real Qwen reply + Piper replay verified Round 2; full re-click on final candidate **NOT_RUN** (agent detail + language switcher present in browser audit).

## 12. WhatsApp

Config API read OK, secrets masked; UI save/mask/phone mapping verified Round 2; live Graph/webhook delivery **EXTERNAL_BLOCKED** (needs Meta Business credentials + public HTTPS callback); campaigns remain preflight/dry-run only (no dialling; transport not configured).

## 13. Model research (no download)

Qwen3-1.7B-Q4_K_M stays baseline. Candidate Qwen3-4B-Instruct-2507 (Apache-2.0, ~2.5–4 GB Q4_K_M) fits disk now (15.86 GiB free) but not comfortably in RAM/commit (free 5.05 / 4.66 GB) alongside API + Web + Whisper + Piper, and 4 CPU threads would roughly double latency; Albanian/Gheg quality unproven. Smaller alternative Qwen2.5-3B-Instruct Q4_K_M (~2 GB). Recommendation: owner approval + held-out DE/EN/SQ evaluation before any download; keep 1.7B rollback. No model downloaded.

## 14. Defect register (`defect_register_round3.json`)

Fixed R1–R7. Open: O1 SQ/Gheg quality (high), O2 tool routing (high), O3 UTC ISO in booked confirmation (medium), O4 EN discount repetition/language mix (medium), O5 latency target missed (medium), O6 invented price without facts (high, P3.1-Q1), O7 Piper worker restarts (low). O9 human listening NOT_RUN; O10 WhatsApp/telephony EXTERNAL_BLOCKED.

## 15. Verdicts (kept separate)

| Area | Verdict |
|---|---|
| Deployment / gates / migrations | **PASS** |
| Critical safety (real model) | **PASS** |
| Modules API (reports, contacts, calls, evals, examples, WhatsApp config) | **PASS** |
| Browser acceptance | **PARTIAL** (routes/theme/mobile pass; some deep flows not re-clicked) |
| Multilingual real-model conversations | **PARTIAL** (DE/EN mostly correct; SQ/Gheg fail) |
| Tool routing / confirmations | **PARTIAL** (O2, O3) |
| Adaptive simulations | **PASS** (9 presets + 1 run) |
| Audio simulation | **PASS** |
| Chat & Listen | **PARTIAL** (Round 2 verified; selector added; re-click NOT_RUN) |
| Synthetic Live Voice | **PARTIAL** (DE/EN work; SQ fails; human NOT_RUN) |
| Live Voice latency targets | **FAIL** |
| WhatsApp live / telephony | **EXTERNAL_BLOCKED** |
| Human mic + listening | **NOT_RUN** |
| **Overall** | **PARTIAL — not production ready** |

## 16. Owner personal test session (exact steps)

1. Open http://127.0.0.1:3000, login `admin@example.com` (password in `data/.admin_pass`).
2. Home → **Open agent test** → **Local Qwen3 – Multilingual** → **Voice & Test**.
3. **Chat & Listen:** choose language DE/EN/SQ, send "Was kostet eine Dauerwelle?" → expect "Dauerwelle (perm) kostet ab 89 EUR."; test Replay / Stop audio / Read-aloud.
4. **Live Voice:** Start conversation, allow mic (check Windows input device — earlier failure was Bluetooth headset/Realtek unplugged), say one sentence, wait 1 s silence; expect transcript, reply, voice; test interruption; End conversation. Rate latency/naturalness yourself (the missing human evidence).
5. **Client Simulations:** pick an adaptive preset (9 personalities), run a short 2-turn scenario; try audio simulation upload.
6. **Reports:** filter by date/agent; confirm simulated runs appear separately.
7. **Settings → Channels → WhatsApp:** inspect masked fields; do not click Register webhook / Test connection unless you intend to contact Meta.
8. **Settings → Business & Timezone:** set hours/holidays; Calendar book/reschedule/cancel; refresh to confirm persistence.
9. Report any wrong word, wrong language, or wrong saved record with the exact message and language.

## 17. Handback to Arena

- Fix SQ/Gheg prompt/model behaviour, EN discount duplication/language mix, invented price without configured facts (P3.1-Q1).
- Fix tool routing for ticket/booking prompts in DE and Gheg; render final booked confirmation in local business time.
- Latency: STT 3.4–4.6 s + model TTFT up to 26 s on 4 CPU threads; targets need faster STT or GPU; persistent Piper warm is already 127–214 ms.
- Human microphone + listening session with owner outstanding; WhatsApp/telephony live verification blocked on credentials/transport.
- Verify WorkBuddy commits `86119cc…a27d4aa` in Arena's suite (pushed on top of `0507161`).
