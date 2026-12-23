# V2 Release Scope

Single source of truth mapping every requirement of `01_ARENA_COMPLETE_PRODUCT_V2.md`
to implemented source, the actual workflow, tests/evidence, remaining work and any
external or hardware blocker.

**Status legend** (also used in `docs/module_manifest.json`):

| Tag | Meaning |
|---|---|
| `IMPLEMENTED` | Source exists and is reachable in the product UI/API. |
| `LOCALLY_VERIFIED` | `IMPLEMENTED` **plus** automated tests or a recorded local run prove the behaviour. |
| `EXTERNAL_BLOCKED` | Implemented, but genuine verification needs external credentials, hardware or networks this sandbox does not have. |
| `NOT_READY` | Requirement not (fully) implemented yet — remaining work named precisely. |

**Checkpoint completion ≠ whole-release completion.** Checkpoints:

| # | Scope | State |
|---|---|---|
| 1 | Six-group navigation, visual redesign foundations, Agents → Voice & Test (Chat & Listen, read-aloud, Replay, activity) | Done — `33b8d96`, `59d207d` |
| 2 | Six-group Settings, Channels → WhatsApp saved configuration, light/dark/system theme, business/privacy settings | Done — `5cc4f3e` |
| 3 | WhatsApp isolation/mapping/effects findings (this segment), Client Simulations | In progress |
| 4 | Calendar scheduling depth, business-module workflows, channel transport fixtures | Partially |
| 5 | Whole-product regression, evidence pack, final handover | Pending |

---

## 1. Navigation & information architecture (§3)

| Requirement | Implemented source | Workflow | Tests / evidence | Remaining | Blocker |
|---|---|---|---|---|---|
| Sidebar exactly six groups: Home, Agents, Conversations, Customers, Calendar, Settings | `apps/web/components/app-shell.tsx` | Left rail on every `(app)` page | `app-shell.test.tsx` (EXPECTED_HREFS incl. all six) | — | — |
| Home = readiness + activity + unresolved tasks + ONE "Open agent test" shortcut | `apps/web/app/(app)/page.tsx`, `components/open-agent-test.tsx` | Home → Open agent test (remembers `aca.lastAgentId`, deep-links `?section=voice_test`) | vitest suite; production build | Old `/demo` links redirect check in browser pass | — |
| Agents: list/create/playbooks/config + secondary Knowledge Library & Test Runs | `agents/page.tsx`, `agents/new/`, `agents/[id]/agent-studio.tsx` (Configure \| Voice & Test \| Activity), `knowledge/` | Agent → Configure tabs; Knowledge Library linked | tsc/build; studio section tests | Playbook depth beyond prompt/tools config | — |
| Customers = Contacts/Tickets/Callbacks/Campaigns secondary | `customers/page.tsx` (`?view=`), `contacts/`, `campaigns/` | Customers hub → per-view | tsc/build | — | — |
| Settings groups exactly six | `settings/page.tsx` | Six cards → real pages | tsc/build | — | — |
| Canonical targets: Agents → Voice & Test; Settings → Channels → WhatsApp | `agent-studio.tsx`, `settings/channels/page.tsx` | Deep links from Home & Settings | build | — | — |

## 2. Visual & accessibility (§4)

| Requirement | Implemented source | Evidence | Remaining | Blocker |
|---|---|---|---|---|
| Light/dark/system themes, neutral surfaces, one accent, semantic status | `globals.css` (dark `@theme` + `[data-theme="light"]` overrides), `layout.tsx` no-flash boot script, `components/theme-switcher.tsx` | WCAG contrast calculations documented in `globals.css`; switcher on Settings → Appearance | Real browser screenshots desktop/mobile both themes (attempt in evidence phase) | Headless browser binaries not preinstalled — being bootstrapped from npm-registry packages; falls back to `EXTERNAL_BLOCKED` if unavailable |
| 14–16px body, local fonts, status not colour-alone, reduced motion, focus rings, keyboard nav | existing token layer + semantic pill text everywhere | build; app-shell test | Full keyboard/zoom audit in browser pass | — |
| Human language labels (no flag-only) | `lang.*` dict keys, `languageLabel()` in studio | dict tests (existing locale tests) | — | — |

## 3. Agent workspace & test modes (§5–6)

| Requirement | Implemented source | Workflow | Tests | Remaining | Blocker |
|---|---|---|---|---|---|
| Configure \| Voice & Test \| Activity, compact header, test-config strip | `agent-studio.tsx` (`CONFIGURE_TABS`, `TestConfigStrip`) | Agent page sections; `?section=` deep link | tsc/build | Collapsed advanced prompt/tools panel polish | — |
| Mode A Chat & Listen: typed composer, read-aloud, Replay/Stop via `POST /voice/speak` (real TTS chain, no LLM re-run), action cards, failure notes | `studio-playground.tsx`, `voice.py` (`/voice/speak`), `actions/voice.ts` | Type → reply → Replay (synthesis only) | `test_voice_speak.py` (4), vitest | "Correct this answer"/"Save as test"/"View source" per-reply actions | — |
| Mode B Live Voice: start/end, mic select, mute, levels, transcript, interruption, truthful states | `studio-voice.tsx` | Live panel in Voice & Test | local unit coverage of state machine (reported by earlier phases) | Sandbox verification of real mic/audio | **Hardware**: no microphone/audio device in sandbox; owner mic test is the acceptance (prior phase: owner mic PASSED) |
| Mode C Client Simulations: saved scenarios, bounded batches, 4 visibly-distinguished modes, side effects OFF default, evidence per criterion | In progress this segment (`simulations` panel + API) | Voice & Test → Client Simulations | targeted tests this segment | Adaptive-AI customer mode, audio-replay mode, conversion of failures | Audio-replay mode needs recorded fixtures — synthetic only in sandbox |

## 4. Business workflows (§10–11)

| Requirement | Implemented source | Workflow | Tests | Remaining | Blocker |
|---|---|---|---|---|---|
| Contacts: create/archive/search/dedup/import-preview/export/consent/DNC/timeline | `contacts/page.tsx`, `contacts.py` API | Customers → Contacts | API tests (contacts suite) | import-preview/export UI depth | — |
| Tickets / Callbacks (server-owned pending actions, safe retries) | `customers/page.tsx` `?view=tickets/callbacks`, pending-action engine (earlier phases) | Customers hub | `test_*` pending suites from earlier phases | — | — |
| Calendar: services/hours/holidays/TZ slots, book/reschedule/cancel, idempotent anti-double-book | `calendar.py` (list) + booking endpoints this segment; `calendar/page.tsx` | Calendar page → book/reschedule/cancel | `test_calendar_api.py` (list) + booking tests this segment | Services/hours/holiday admin UI if absent from API | — |
| Conversations: persist test+live sessions, versions, tool outcomes, labels | `calls/page.tsx`, `TestTurn`/`Call` models | Conversations list/detail | cross-tenant & worker suites | — | — |
| Campaigns: drafts/dry-run/consent gates, live dialling blocked until gates pass | `campaigns/page.tsx`, `campaigns.py` | Campaigns page | campaign API tests | — | — |
| Reports: saved-record metrics, 20:00 Europe/Belgrade scheduler with idempotency, email/Telegram off until approved | `ScheduledJob`/`RetentionJob` models, system evidence page | System → Evidence | scheduler idempotency tests (earlier) | Full reports page = **NOT_READY** (metrics read endpoints exist under system; a dedicated Reports UI is remaining work) | Email/Telegram sending intentionally off (owner approval required) |

## 5. Channels → WhatsApp (§11)

| Requirement | Implemented source | Workflow | Tests | Remaining | Blocker |
|---|---|---|---|---|---|
| Real saved config: account/phone IDs, credential, webhook token, app secret, callback URL, API version, agent + default language, features, readiness | `settings_api.py`, `channel_config.py`, `whatsapp-config.tsx` | Settings → Channels → WhatsApp form | `test_settings_api.py` (8) | — | — |
| Write-only masked encrypted tokens | `core/crypto.py` Fernet in `IntegrationConfig.config` | Save → masked `••••` rows; secrets never in responses | `test_save_masks_secrets_and_never_echoes_them` | — | — |
| Separate actions: Save (local) / Test connection (read-only Graph GET) / Register webhook (EXTERNAL subscription change) / inbound enable (app behavior) / live test (owner-gated) | `settings_api.py` endpoints + distinct buttons in `whatsapp-config.tsx` | Each button maps to one endpoint | per-action tests incl. honest failures | — | — |
| **A. No cross-tenant credential inheritance; no "last save wins"** | single-organisation enforcement this segment (409 on second tenant; overlay applies only an unambiguous single row) | two-tenant isolation test | `test_whatsapp_isolation.py` this segment | — | — |
| **B. PhoneNumber inbound mapping created/validated on save, agent ownership+availability checked** | save-time upsert of `PhoneNumber.wa_phone_number_id` + assigned-agent tenant check | save → restart → signed synthetic webhook → correct tenant | `test_whatsapp_webhook_flow.py` this segment | — | — |
| **C. Effects labelled; webhook status evidence-based** | GET challenge marks `verified` only on real token match; UI wording per action | register → status reflects attempt; verify → verified w/ evidence | webhook flow test | — | — |
| Direct-Meta transport, signed webhooks, replay/dup/out-of-order handling, protocol fixtures | `whatsapp.py` (signature, bounded payload, state machine) | — | protocol fixture tests (earlier phase) | — | real Meta delivery needs credentials |
| Twilio separate, optional, disabled | `settings/channels/page.tsx` Twilio card | visibly Disabled | build | — | — |
| No real-call claims without credentials | `live_test_state: "not_run"` always | UI shows not-run | test asserts `not_run` | — | **EXTERNAL**: Meta calling eligibility + approved live test |

## 6. Persistent voice (§9)

| Requirement | Implemented source | Tests | Remaining | Blocker |
|---|---|---|---|---|
| Single piper worker, bounded queue, preview arbitration, framing-based completion, opaque private temps, no customer-text logs, generation-ID cancel, legacy default | `services/piper_worker.py`, `provider_manager` integration, `PIPER_TTS_MODE=legacy` default | `tests/test_piper_persistent.py` (29, SIMULATED fake piper — labelled) | Genuine local comparison run (measured cold/warm/RAM/disk, warm median ≤5s target) | **Hardware**: owner Windows box runs the real piper.exe; sandbox has no piper install — numbers must come from WorkBuddy/owner runs |

## 7. Release contract (§13)

| Requirement | State |
|---|---|
| `docs/RELEASE_SCOPE.md` (this file) + `docs/module_manifest.json` | Done this segment |
| Versioned manifest (source commit, build, lock hashes, migration expectations, module inventory, checks run, blockers) | Generated at handover (`docs/evidence/v2/release_manifest_<sha>.json`) |
| No self-referential hash; WorkBuddy fetch-and-compare entrypoint | `scripts/release_check_v2.py` (WorkBuddy's runner preserved) |
| No guard-skipping endpoint counts | all checks run through the standard gate commands |

## 8. Whole-product regression & evidence (§12)

| Requirement | State |
|---|---|
| Production frontend build | `npm run build` green (checkpoint gates) |
| Browser automation from Home through every visible primary action | Evidence phase this segment — headless Chromium bootstrap; if the binary cannot be obtained, recorded as `EXTERNAL_BLOCKED` with exact reason (no browser binary, browser CDN unreachable) |
| Before/after screenshots both themes, desktop + mobile | Evidence phase; sandbox screenshots explicitly labelled as sandbox |
| Simulated vs real-model vs synthetic-audio vs real-mic vs external-account evidence kept separate | Enforced in evidence JSON (`evidence_class` field) |
| Docker/PostgreSQL | `NOT_RUN` (never claimed) |

---

## Known gaps explicitly NOT claimed

- Microphone capture, subjective voice quality, real WhatsApp delivery/placement, Meta eligibility — all external/hardware; prior acceptance statuses (owner mic PASSED, multilingual accuracy FAILED, end-to-end latency FAILED) are preserved against their original revisions.
- Reports UI, adaptive-AI simulation customer and audio-replay simulation mode are `NOT_READY` with named remaining work (see §3/§4 tables).
- WorkBuddy's V2 failure report against `055ff3b`/`c2f9b6b` remains valid for that revision and is not erased by newer UI work.
