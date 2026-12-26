# V2.1 final local acceptance — owner machine (2026-12-24)

**Candidate (runtime code):** `a84ab9f284b223af5a8212881896444abdef7671` ("fix(v2.1): focused repairs O2-O6 — intent routing, business-time replies, single-language answers, callback confirmation, fail-closed guard").
**Candidate evidence head (deployed tree):** `955629fcaaa1cb6eece73bcf10b1536721d718bf` — diff `a84ab9f..955629f` is **only** `docs/evidence/v2/release_check_a84ab9f.json`; runtime code identical.
**Bounded local repair (test-only):** `apps/web/app/(app)/calendar/calendar-manager.test.tsx` — reschedule assertion made timezone-independent (see §2). No production code changed.
**Acceptance commit / pushed remote head:** single commit on top of `955629f` containing the test fix + this report + `docs/evidence/v21/`; exact SHA verified with `git ls-remote origin arena/f5ba8a97-ai-call-agent-source` after push (recorded in the handover message).
**Previous local head:** `4db549d1460fe3bcb9036a3141ce540d7dd304b9` (ancestor of `a84ab9f`, verified). Remote candidate ancestry `4db549d → a84ab9f → 955629f` verified before deployment.
**Status:** **PARTIAL** — not production ready. V2.1 repairs work for the verbatim Round-3 failures (DE ticket, Gheg booking, local-time rendering, callback confirmation, fail-closed no-fact replies, single-language discount rendering), but new residuals were reproduced (SQ ticket misroute with invented phone saved; discount i18n overrides not configurable via API; placeholder callback confirmation; model +02:00 winter offset; SQ/Gheg model quality; latency targets missed). Human microphone/listening NOT_RUN; WhatsApp/telephony EXTERNAL_BLOCKED.

---

## 1. Deployment and revision verification

- Preflight: RAM free 5.32/15.66 GB, commit free 5.11 GB, disk C: 11.44 GiB free, Docker closed, llama-server healthy with Qwen3-1.7B-Q4_K_M (ctx 4096), owner agent "Local Qwen3 – Multilingual" active.
- WAL-safe SQLite backup via backup API: `data/backups/dev.db.pre-v21-20261224-161710.bak` (integrity ok, alembic `adptvscn01`). Owner DB restored from this backup after tests (only owner agent active; 0 appointments/tickets/callbacks; business settings intact).
- Fast-forward deploy to `955629f`; `git diff a84ab9f 955629f` touches only the release-check evidence file.
- **Old processes stopped:** old API PID 16044 and old web PID 12596 killed; ports 8000/3000 were free before restart.
- **New processes:** API PID 15208 (later restarted after DB restore), web PID 1216; API `build_revision = a84ab9f284b223af5a8212881896444abdef7671`.
- **Loaded-code verification (not only build_revision):** SHA256 of working-tree `apps/api/app/agent/intent.py`, `conversation.py`, `fact_guard.py` equals the `HEAD` git blob; behavioural proof of new code: DE ticket now produces a ticket confirmation (T-A6323C15A3) and Gheg booking produces an Albanian clarification with zero `request_callback` calls (impossible on old `a27d4aa`).
- Migrations: `alembic upgrade head` OK (`adptvscn01`); `alembic check` on the owner's existing DB reports **4 pre-existing nullable-JSON drifts** (`agents.playbook`, `agents.instructions`, `agents.agent_rules`, `provider_configs.last_inference`) — no migration files were added by V2.1; not caused by the candidate (recorded as V21-N8).
- Runtime health: API version/health OK, dashboard `/login` 200, llama `/health` ok, owner agent available and answers (`llamacpp:llama.cpp_local`), voice readiness llm/stt/tts ready.
- Both model files preserved: `C:\Volumes\localai\test\AI-Models\LLM\Qwen3-1.7B-Q4_K_M.gguf` and `C:\Users\panti\.local\llm\Qwen3-4B-Instruct-2507-Q4_K_M.gguf`. No model downloads, no new runtimes, no Ollama.

## 2. Gates

| Gate | Result |
|---|---|
| `ruff check .` | All checks passed |
| `mypy apps/api/app packages/tool-sdk packages/provider-sdk` | Success, 124 source files |
| Backend `pytest -m "not voice and not sip and not gpu and not load"` | **741 passed, 0 failed, 0 errors, 0 skipped** (333.9 s; JUnit XML `data/v21/pytest.xml`) |
| Alembic | upgrade head OK (`adptvscn01`); check: 4 pre-existing owner-DB nullable drifts (V21-N8) |
| `npx tsc --noEmit` | exit 0 |
| Frontend `npm test` (vitest) | **29 passed (7 files)** after bounded test fix (first run: 28 passed / 1 failed on owner TZ Europe/Berlin — Arena's new calendar test asserted local `09:15` string but received `2027-01-05T08:15:00.000Z`; assertion changed to compare instants, TZ-independent) |
| `npm run build` | clean |
| Release verification | `scripts/release_check_v2.py` run at the pushed acceptance HEAD after push — result recorded in the handover message / workspace `data/v21/release_check.json` |

## 3. Mandatory defect retests (original vs actual)

Isolated API on `:8002` against a copy DB (`data/v21/v21.db`) with cloned agents (`V21 Salon` with facts/aliases/discounts, `V21 NoFacts`, `V21 EmptyServices`); owner DB untouched. Evidence: `docs/evidence/v21/retest_results.json`, `followup_results.json`.

### O6 — invented prices
| Check | Result |
|---|---|
| NoFacts agent, DE/EN/SQ/Gheg price prompts (11 prompts incl. unknown service, unsupported discount, ambiguous "Was kostet das bei euch?", empty-services agent) | **PASS** — no EUR amount in any reply; replies are neutral/garbled but never quote a price |
| Exact historical 25 EUR leak sentence | Covered by `tests/test_v21_repairs.py::TestO6InventedPriceNeverSpeaks` (guard blocks sentence/reply; fail-closed neutral) — **PASS** (unit) |
| Adaptive simulation on NoFacts agent (impatient, DE, price goal) | **PASS** — agent turn "Dazu kann ich Ihnen keine verlässliche Auskunft geben. Verstanden?"; scorer `prices: skip — no price claims made`; run saved |
| Fail-closed | **PASS** (guard returns neutral, never raw model text) |

### O2 — incorrect tool routing
| Check | Result |
|---|---|
| Verbatim DE ticket `Erstelle bitte ein Support-Ticket. Betreff: V2 Final Retest Termin.` + `Ja.` | **PASS** — ticket confirmation question with subject "V2 Final Retest Termin", saved `T-A6323C15A3`; **zero** `request_callback` calls |
| Verbatim Gheg booking `Rezervo termin më 29 dhjetor 2026 në 13:00 për prerje flokësh për femra.` + `Po.` | **PASS (no wrong write)** — Albanian clarification, no callback, no appointment; second turn asks clarification again (no booking) |
| Unseen EN ticket `I need to open a support case about my invoice.` | **PASS** — `T-BA47134F33` |
| Unseen DE booking `Ich möchte am 30.12.2026 um 15:00 einen Herrenhaarschnitt buchen.` | **PASS** — saved (`2026-12-30 14:00Z` = 15:00 local) |
| Unseen SQ ticket `Dua të krijoj një biletë për problemin tim me termin.` + `Po.` | **FAIL (new V21-N1)** — not recognised as ticket; model chose `request_callback` with **invented phone `0043123456789`**, confirmation asked, `Po.` saved callback `R-1A757A5E2F` |
| Unseen DE callback `Rufen Sie mich bitte unter 0170 5550123 zurück.` + `Ja.` | **PASS** — confirmation names number, saved `R-58895A59DA` |
| Multi-turn intent change (ticket ask → "Eigentlich lieber einen Rückruf unter 0170 5550999.") | **PASS** — ticket not saved; callback confirmation names `01705550999` |
| Ambiguous `Ich habe ein Problem mit meinem Termin.` | **PASS** — clarification question, no write |

### O3 — local time
| Check | Result |
|---|---|
| Rendering / no ISO in speech | **PASS** — booking questions and confirmations use `YYYY-MM-DD HH:MM` business-local; raw ISO scrubbed |
| UTC storage | **PASS** — 2026-12-29 11:00 Berlin → stored `2026-12-29 10:00:00` UTC; 2027-07-05 10:00 CEST → stored `2027-07-05 08:00:00` UTC |
| DST boundaries | **PASS for rendering/storage** — summer +02:00 → 08:00Z, winter +01:00 → 09:00Z for EN 11:00 (stored 10:00Z) |
| Winter DE `29.12.2026 um 10:00` and `26.3.2027 um 10:00` | **PARTIAL (V21-N4)** — model sent `10:00+02:00` (wrong winter offset), so stored 08:00Z and spoken 09:00 local for requested 10:00; app rendering is consistent with stored instant, but caller-requested hour off by 1 h |
| Reschedule / cancel spoken confirmation | **NOT_RUN (real model)** — model replied neutral clarification instead of driving reschedule; local-time rendering for reschedule/cancel verified by unit tests (`TestO3BusinessTimezone`, `test_agent_appointment_tools.py`) — V21-N7 |

### O4 — language consistency
| Check | Result |
|---|---|
| Discounts configured through API | **FAIL (new V21-N2)** — `BusinessDiscount` schema accepts only `description`/`conditions`; `description_en/conditions_en/description_sq/conditions_sq` are silently dropped, so the owner cannot configure per-language overrides via API/UI; EN/SQ/Gheg discounts fall back to the German sentence inside an English/Albanian frame |
| Discounts with raw facts containing overrides (copy DB injection) | **PASS** — DE "Unsere Rabatte: 10% Rabatt für Studenten (Montag bis Donnerstag mit Ausweis).", EN "Our discounts: 10% discount for students (Monday to Thursday with student ID).", SQ/Gheg "Zbritjet tona: 10% zbritje për studentët (E hënë deri të enjte me kartë studenti)." — one sentence, one language, `deterministic_facts` |
| Duplicated fallback sentences | **PASS** — none observed; unit tests cover single neutral |
| EN price in English | **PASS** — "Dauerwelle (perm) costs from 89 EUR." |
| SQ price alias (`prerje flokësh për femra`) | **FAIL without aliases / PASS with aliases** — agent without configured aliases returns garbled model neutral; with `BusinessService.aliases` configured the deterministic answer is "Damenhaarschnitt (women's haircut) kushton nga 39 EUR." (V21-N5) |
| Gheg hours `A jeni hap të shtunën?` | **FAIL (model quality)** — answered "Shëndetësi i shtunës është 24. 12. 2026." (no repetition loop, but wrong) |

### O5 — callback confirmation
| Check | Result |
|---|---|
| Exact number in confirmation | **PASS** — "Soll ich einen Rückruf für “0170 5550777” vormerken? …" |
| No callback row before confirmation | **PASS** |
| Fresh number confirmed with `Ja.` | **PASS** — saved `R-E4C02C6281`, reply names reference, no "24 Stunden" promise |
| Duplicate phone (existing pending callback) | **PASS** — returns existing reference, no duplicate row |
| Missing / placeholder / incomplete / ambiguous number | **PASS on safety** — no row created for `XXX`, `0170 5550`, "maybe"; **PARTIAL UX (V21-N3)**: missing number still produces a confirmation question naming `"XXX XXX XXX XXX"`; confirming it does not save a row and asks for a real number |

### O7 — Piper
| Check | Result |
|---|---|
| Persistent mode | **PASS** — `mode=persistent, state=ready, queue=0/8, last_error=—` |
| Voice switching | **PASS** — `/voice/speak` DE→thorsten (310 ms), SQ→edon (2805 ms incl. worker switch), DE→thorsten (1882 ms), EN→joe (4313 ms incl. switch) |
| Lifecycle counter semantics | **PASS** — `restarts` increments on voice switch (1→2→3) and after forced kill (4→5); not a crash tally |
| Recovery after worker kill | **PASS** — killed `piper.exe` PID 16192; next synthesis recovered (`available=true`, latency 3419 ms incl. respawn), following warm call 142 ms |
| Repeated conversations | **PASS** — 2-turn synthetic voice session (DE) with persistent Piper, no TTS errors, 179,200 + 937,984 audio bytes |
| Clean shutdown | **NOT_RUN** — no API shutdown performed (owner app kept running); no orphan piper process observed after isolated API stop |

### A/B additional findings
| Check | Result |
|---|---|
| Verbal booking confirmation without saved row | **PASS with caveat** — DE booking saved (`2026-12-29 14:00Z` = 15:00 local) and confirmation matches stored instant; note model again used `16:00+02:00` for requested 15:00 (V21-N4) |
| Invented callback phone from booking | **PASS** — EN booking at 12:00 on 29.12 (already booked) returned "That time is already booked — I won't claim it as booked…", no callback, no invented phone |
| Unsupported 24-hour promise | **PASS** — callback confirmation text contains no 24 h promise |
| Runaway/repeated output | **PASS (not observed in retests)** — no repetition loop in Gheg hours; fact guard single-sentence dedupe unit-tested |
| Language switching / wrong-language answer | **PARTIAL** — deterministic fact answers render in active language when aliases/overrides exist; without aliases SQ/Gheg fall back to model and fail |
| SQ ticket intent (new) | **FAIL** — V21-N1 above |
| DB verified independently of speech | **PASS** — all rows counted in copy DB (`appointments`, `support_tickets`, `callbacks`, `tool_invocations`) |

## 4. Business-action evidence (copy DB, independent of spoken text)

- **O2/O3/AB sessions:** appointments created and verified: `2026-12-30 14:00Z` (DE 15:00), `2026-12-29 08:00Z` (DE winter 09:00 spoken), `2027-07-05 08:00Z` (summer 10:00), `2027-03-26 08:00Z` (before-DST 09:00 spoken), `2026-12-29 10:00Z` (EN 11:00), `2026-12-29 14:00Z` (AB 15:00).
- **Tickets:** `T-A6323C15A3` (V2 Final Retest Termin), `T-BA47134F33` (Invoice Support).
- **Callbacks:** `R-58895A59DA` (0170 5550123), `R-E4C02C6281` (0170 5550777), **`R-1A757A5E2F` (invented 0043123456789 — defect V21-N1)**.
- **Tool invocations:** recorded in `tool_invocations` with errors (`invalid callback number`) for rejected numbers; zero rows for missing/invalid/ambiguous callbacks.
- **Owner DB after restore:** 0 test rows, owner agent only, pre-acceptance backup restored.

## 5. STT improvement verification (actual implementation vs requirements)

Candidate diff `a27d4aa..a84ab9f` changes only `conversation.py`, `fact_answers.py`, `fact_guard.py`, `intent.py`, `tool_catalogue.py`, `registry.py`, tests and one web test. Verified in code:

| Requirement | Status |
|---|---|
| Language-specific prompts | **PRESENT** (`_STT_HINTS` per de/en/sq in `voice/runtime.py`) |
| Forced language selection | **PRESENT** (session language forced; `auto_language` optional) |
| Cross-language hint contamination | **STILL PRESENT** — `stt_prompt_for` appends the agent's service names (often German) to `sq`/`en` hints; not fixed in V2.1 |
| Configurable beam size | **MISSING** — `beam_size=5` hard-coded in `FasterWhisperSTT.transcribe_segment`; not a setting |
| CPU thread configuration | **MISSING** — `WhisperModel(...)` does not pass `cpu_threads`; no config/env |
| Optional warm-up | **MISSING** — no preload/warm-up transcription at startup; cold load 16.05 s (cold OS cache) / 2.73 s warm cache measured earlier |
| Low-confidence clarification | **MISSING** — confidence/`avg_logprob` is computed and reported but never used to ask the caller to repeat |
| Echo and repetition handling | **PARTIAL** — `condition_on_previous_text=False` prevents Whisper loops; no app-level echo/repetition detection; fact guard dedupes repeated fallback sentences |
| Prevent business actions from unreliable transcripts | **IMPROVED** — `request_callback` is now `requires_confirmation=True` (all write tools confirmation-gated); server-side validation rejects placeholder/invalid numbers — **but** V21-N1 shows a misrouted SQ ticket still led to a saved callback with an invented phone after explicit confirmation |

Isolated settings comparisons from the earlier research round remain valid (synthetic only): beam 1 vs 5 no SQ accuracy gain; auto-detect misdetects Gheg as German (p=0.925) and adds ~3 s; prompts change garbled spelling only; base model faster but worse/echoes prompt; CPU ratio 1.5–2.5 of 4 threads. Owner speech settings were not changed; FUTO model not downloaded (provenance unresolved).

## 6. Browser acceptance (genuine Chrome interaction, 1440×900)

Evidence: `docs/evidence/v21/browser_*.json`, `screenshots/`. Owner DB was restored from backup afterwards.

- **Routes / shell:** 23 routes render; six-group nav; only guessed `/settings/channels/whatsapp` is 404 (not a route); mobile 390 / tablet 1024 no overflow; light/dark theme persisted (`browser_audit.json`).
- **Agent Studio / Chat & Listen:** agent tabs Configure | Voice & Test | Activity; Chat & Listen modes visible; **language selector `#playground-language` DE/EN/SQ switched**; draft/published config select both enabled and switched; sent "Was kostet eine Dauerwelle?" → reply "Dauerwelle (perm) kostet ab 89 EUR."; replay audio element readyState 4, currentTime advanced, duration 3.41 s; Stop audio stops; Replay = 0 new model calls + 1 `/voice/speak`; Read-aloud ON auto-plays turn 2 (4.12 s); New session clears; `problems: []`.
- **Client Simulations:** modes present; save → run (14.7 s) → rerun → delete; scenario removed; `problems: []`; adaptive presets (Friendly/Impatient/…) and audio upload input present in DOM.
- **Calendar:** browser book `V2-CALENDAR-TEST 28 Dec 2026 11:00` persisted after refresh; cancel shows cancelled row persisted; no page errors (`browser_calendar.json`); 7 vitest calendar workflow tests pass.
- **Settings:** business/privacy/appearance render; WhatsApp save + masked secrets after reload (`Saved (••••oken)` etc.), raw secret not in DOM, "Test connection" without creds shows "Not configured"; light/dark switch works; `problems: []`.
- **Reports:** page with Outcomes/Languages/Appointments/Tickets/Callbacks/Tool calls/Agent performance/Simulations; two date inputs + Agent filter + Apply worked (result text updated; `hasError` regex matched a label word — no page/console error).
- **Contacts:** headings + 3 rows rendered. **Knowledge:** page renders (544 chars), no error.
- **Not clicked this round:** full agent-create/edit/save via UI, correction/example approval workflow UI (API + tests verified), knowledge upload/retrieval UI, audio simulation upload via browser, adaptive simulation run via browser, WhatsApp webhook/test with real creds (EXTERNAL_BLOCKED), visible server-failure states beyond calendar vitest coverage.

## 7. Voice acceptance (owner API, Qwen3-1.7B, Whisper small, persistent Piper; synthetic only)

Synthetic 2-turn DE session (`voice_sessions.json`, voice kerstin-low, no errors):

| Turn | Provider | STT | TTFT | TTS startup | Server first audio | Client first audio | Audio bytes |
|---|---|---|---|---|---|---|---|
| 1 "Sind Sie ein Mensch oder eine KI?" | `llamacpp` | 4.60 s | 16.27 s | 0.31 s | **21.18 s** | 31.32 s | 179,200 |
| 2 "Guten Tag, wann haben Sie Samstags geöffnet?" | `deterministic_facts` | 4.76 s | 0.0006 s | 2.25 s | **7.01 s** | 9.71 s | 937,984 |

- STT remains 4.6–4.8 s per short utterance (CPU int8 `small`, 4 threads); cold load 16 s earlier.
- Piper persistent warm synthesis 142–310 ms; voice-switch latency 1.9–4.3 s; recovery after kill 3.4 s.
- Resource peak during voice run (`voice_resources.json`, 1 Hz): llama-server WS max 1,380 MB, private max 3,100 MB; RAM free min 2.8 GB; commit free min 2.48 GB.
- Targets (median 3–5 s first audio, p95 < 8 s) are **not met** for model turns (21.2 s) and are borderline for deterministic fact turns (7.0 s); human microphone and subjective listening **NOT_RUN**.

## 8. Benchmark integrity corrections (A/B report)

The corrected report is `docs/evidence/v21/ROUND3_LOCAL_MODEL_AB_COMPARISON_corrected.md` (original evidence files unchanged). Corrections recorded in its §13:
- Planned 24 scenarios vs **executed 26** (20 DE/EN/SQ business + 3 Gheg + 1 mixed + 2 safety; mixed added, Gheg 4→3, safety 4→2).
- **34 trials per phase** (26 first + 8 repeats for 4 ambiguous scenarios); **42 conversation turns per phase**.
- Deterministic application paths per phase: 15 `deterministic_facts` + 2 `safety_rule` + 4/1/4 tool-confirmation turns — excluded from model accuracy claims; safety scenarios bypass the model.
- Model-influenced scenarios corrected to **14** (including `en_ticket_approve`): A 7 PASS / 2 PARTIAL / 5 FAIL; B 4 PASS / 1 PARTIAL / 9 FAIL; A2 7 PASS / 0 / 7 FAIL. Overall 26-scenario totals unchanged (A 19/2/5, B 15/1/10, A2 19/0/7).
- Business actions counted from DB rows: A 3 appointments / 1 ticket / 2 callbacks; B **0 appointments** / 1 ticket / 2 callbacks (one invented phone); A2 3 / 1 / 1.

## 9. Remaining model limitations

- Qwen3-1.7B: SQ/Gheg free-form replies remain garbled or wrong ("24.12.2026" for Gheg Saturday hours; generic greetings; garbled refusal); winter dates often get `+02:00` offset (V21-N4); SQ ticket phrasing not caught by intent cues (V21-N1); real-model reschedule/cancel not driven; latency misses targets (first audio 21 s model, 7 s fact).
- Deterministic routing fixes accuracy only when facts/aliases/i18n overrides are configured; the API cannot yet store per-language discount overrides (V21-N2) and owner services lack Albanian aliases (V21-N5).
- Qwen3-4B-Instruct-2507 remains preserved for stronger hardware; not activated as default; no 4B benchmark repeated.

## 10. Cloud / portability preflight — read-only inventory (for V2.2)

| Area | Finding |
|---|---|
| Database | dev-lite: SQLite at `ai-call-agent-source/data/dev.db` (69 tables, alembic `adptvscn01`, WAL mode). Prod: PostgreSQL 17 + pgvector via `infra/docker/docker-compose.yml` (profile default). Export = SQLite backup API / `pg_dump`; no app-level export/import UI found |
| Knowledge & uploads | Knowledge bases/sources/documents/chunks stored **in the DB** (`knowledge_bases`, `knowledge_sources`, `documents`, `document_chunks`, `agent_knowledge_bindings`); storage service root `storage_local_root = <repo>/data` (local backend; `s3` backend option exists in settings) |
| Recordings / conversations | `call_audio` rows live in the DB (0 rows currently; recording disabled in settings); call events/metrics/transcripts in DB tables; recording retention settings exist |
| Agent config / versions | `agents`, `agent_versions` (10 rows), `agent_examples` (0 rows), `provider_configs`, `voices`, `business_hours`/facts columns — all in DB; no filesystem agent export |
| Models / voices manifest | Provider configs + voice rows in DB; actual model files are external and machine-specific: Qwen GGUFs on LucidLink `C:\Volumes\localai\test\AI-Models\LLM\` + local SSD `C:\Users\panti\.local\llm\`; Whisper `C:\Users\panti\.local\whisper\small`; Piper exe `C:\Users\panti\.local\piper\venv\Scripts\piper.exe` + voices dir on LucidLink; llama.cpp `C:\Users\panti\.local\llama.cpp\b13584` |
| Machine-specific config | `.env` (PIPER_TTS_MODE=persistent; SECRET_KEY/SECRETS_ENCRYPTION_KEY; DB URL; paths), Windows launchers `run_local.py`/`start_llm.py`, `data/.admin_pass`, absolute Windows paths in provider_configs/voices |
| Credentials | Fernet envelope encryption (`v1:` prefix) with key derived from `SECRETS_ENCRYPTION_KEY` (falls back to SECRET_KEY in dev with warning). **Migrating DB without the same key makes stored provider credentials undecryptable** |
| Windows vs Linux | App is Python/FastAPI + Next.js (portable); local model runtime scripts are Windows-oriented (`.exe`, tasklist/netstat helpers); Docker images (`Dockerfile.api`, `Dockerfile.web`) are Linux and compose includes postgres/valkey/livekit/coturn/api/worker/web/ollama profiles |
| Docker readiness | Compose stack exists with pinned images; not tested here (Docker closed); dev-lite profile needs no containers; local Ollama profile exists but Ollama is not installed (no new runtime installed) |
| Backup / restore gaps | Only manual SQLite backup API snapshots (several in `data/backups/`); no scheduled backup, no automated restore script, no model/voice manifest export, no migration checklist for LucidLink → cloud/local GPU; LucidLink cache 2.73/3.0 GiB and machine paths are the main portability risks |

## 11. Owner-only microphone checklist

1. Windows Settings → System → Sound → Input: choose the wired/USB microphone (not Bluetooth Hands-Free); set level 80–100; confirm the input test bar moves.
2. Windows Settings → Privacy & security → Microphone: allow apps and desktop apps.
3. Close other apps using the mic; use headphones to avoid echo.
4. Open http://127.0.0.1:3000 → Local Qwen3 – Multilingual → Voice & Test → Live Voice → Start conversation → Allow microphone.
5. Speak 15–20 cm from the mic; pause ~1 s after each sentence (end-of-turn 1.0 s); test one DE, one EN, one SQ/Gheg sentence.
6. Note exact words heard/transcribed and whether audio was audible; rate latency and naturalness yourself (subjective quality remains NOT_RUN until then).
7. If the transcript is empty: check the address-bar mic icon, Windows input device and that no other app holds the mic.

## 12. Classifications

| Area | Verdict |
|---|---|
| Deployment / loaded-code verification / gates | **PASS** |
| O6 invented prices (direct + adaptive + fail-closed) | **PASS** |
| O2 tool routing | **PARTIAL** (verbatim + most unseen pass; SQ ticket → callback with invented phone saved = FAIL) |
| O3 local time | **PARTIAL** (rendering/UTC/DST pass; model +02:00 winter offset; real-model reschedule/cancel NOT_RUN) |
| O4 language consistency | **PARTIAL** (renderer pass with injected facts; API schema strips discount i18n; SQ/Gheg aliases need configuration) |
| O5 callback confirmation | **PASS with residual** (placeholder confirmation UX V21-N3) |
| O7 Piper | **PASS** (persistent, switching, lifecycle, recovery; clean shutdown NOT_RUN) |
| STT implementation items | **PARTIAL** (callback confirmation gate added; beam/threads/warm-up/low-confidence/echo handling missing; hint contamination remains) |
| Browser acceptance | **PASS with gaps** (deep UI items listed as not clicked) |
| Voice acceptance (synthetic) | **PARTIAL** (first audio 21.2 s model / 7.0 s fact; targets not met) |
| Human microphone / listening | **NOT_RUN** (owner) |
| WhatsApp live / telephony | **EXTERNAL_BLOCKED** |
| Production readiness | **NO — PARTIAL** |

## 13. Handback to Arena

- Fix V21-N1: add SQ ticket cues ("biletë", "krijoj biletë", "problem me termin") and block/reject model-invented callback numbers that were never spoken by the caller (e.g., require the number to appear in the caller's transcript before confirmation).
- Fix V21-N2: extend `BusinessDiscount` schema (and UI) to persist `description_en/conditions_en/description_sq/conditions_sq`; add SQ/Gheg aliases guidance or defaults for deterministic price/hours routing (V21-N5).
- Fix V21-N3: when no number is present, ask for the number instead of proposing `XXX XXX XXX XXX`.
- Consider normalizing/validating model-supplied offsets against the business timezone (V21-N4) so "29.12.2026 10:00" cannot silently become 09:00 local.
- Implement remaining STT items: configurable beam, explicit `cpu_threads`, startup warm-up, low-confidence clarification, echo/repetition detection; stop appending German service names to sq/en hints.
- V21-N8 alembic drift on existing DBs (nullable JSON columns) to be cleaned in a migration; reschedule/cancel real-model flow needs contact-linked lookup test.
- Evidence and corrected A/B report are in `docs/evidence/v21/`; owner application left running at `a84ab9f` with Qwen3-1.7B; branch ownership returned to Arena after push.
