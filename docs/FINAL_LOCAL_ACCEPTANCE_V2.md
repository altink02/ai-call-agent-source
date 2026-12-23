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
