# PHASE_3_1_FINAL_LOCAL_ACCEPTANCE.md — final local optimization and acceptance

**Tested revision:** `a38b75acc6c40f21c16e01053aea341cd4be7f89` on
`arena/f5ba8a97-ai-call-agent-source` (Arena Phase 3.1d `15161e3` + local KV-cache repair).
The running API reported `build_revision=a38b75a…` via `GET /api/v1/system/version`.

**Environment:** Windows 11, Intel i3-9100 (4 threads), 15.66 GB RAM, no GPU, native
dev-lite install (no Ollama, no new Docker images, no Docker Compose boot), llama.cpp
b13584 + Qwen3-1.7B-Q4_K_M on LucidLink, faster-whisper `base` int8, piper-tts 1.9.2 in
its isolated venv, five Piper voices on LucidLink.

**Database migration status:** SQLite dev DB (`data/dev.db`) is reconciled at startup by
the app's reconciler; `agents.business_facts` exists and is populated for the local agent
(7 services, 7-day hours, 3 exceptions). `alembic current` = `13d90e59be31` while the head
is `p31a0bfacts01` (the Phase-3.1 migration is a Postgres/Docker-path migration; running
`alembic upgrade head` on this SQLite DB would try to add an existing column, so it was
deliberately not run — the dev-lite path uses the reconciler).

---

## 1. Local Voice Test Mode (new tool)

`scripts/local_voice_mode.py` (repo, unit tests `tests/unit/test_local_voice_mode.py`):

* `status` — read-only report: RAM/commit/pagefile, C: free, LucidLink cache, heavy
  background apps, services up/down, Supabase containers, voice readiness + installed voices.
* `prepare` — interactive; asks before each action (or `--yes`): offers to close Chrome,
  Discord and standalone Edge windows (never `WorkBuddyAI-app`, never `msedgewebview2`),
  offers to stop only the `supabase_*` containers (`docker stop`, volumes preserved, names
  saved to `data/local_voice_mode_stopped.json`), starts only missing services (llama.cpp
  :8080, API :8000, web :3000 — no duplicates), warms llama.cpp with a tiny completion and
  warms STT/TTS through the provider test endpoints, prints readiness, opens the Voice
  Playground.
* `restore-supabase` — restarts exactly the containers this mode stopped.
* Never deletes files, never touches the pagefile, never moves Docker's disk, never removes
  volumes.

Owner-approved actions executed this round: removed old WorkBuddy installer
(`AppData\Local\@genieworkbuddy-desktop-updater\installer.exe`, 490 MB); stopped the 11
Supabase containers; closed Discord (6 procs) and standalone Edge (7 procs). Chrome cache
cleanup, Docker image pruning, Temp leftovers and closing Chrome were offered but **not**
approved and not performed.

---

## 2. Storage and RAM

| Metric | Before | After approved actions | Note |
|---|---|---|---|
| C: free | 10.1 GiB | **9.6–10.2 GiB** (9.61 GiB measured after tests) | removed 490 MB, but `pagefile.sys` auto-grew to **13.9 GB** (allocated 13.0 GB, peak usage 2.6 GB); pagefile not reduced per instruction |
| RAM free (idle, full stack) | 1.06 GiB | **2.00–2.24 GiB** | after stopping Supabase, Discord, Edge |
| Commit charge | 25.19 / 28.63 GiB | 23.83–23.97 / 28.63 GiB | |
| Chrome | 26 procs, 3.76 GB | 26 procs, 3.5–3.9 GB | not closed (owner did not approve) |
| LucidLink cache | 2.73 / 3 GiB | 2.73 / 3 GiB | upload 0 B; `.lucid` untouched |

**Why 15 GiB is not reachable here:** `pagefile.sys` 13.9 GB (must not be reduced) and
Docker's `docker_data.vhdx` 18.17 GiB (compaction needs `wsl --shutdown` + admin diskpart;
`wsl.exe` is blocked by this environment's program policy and the shell is not elevated;
Docker Desktop's own disk cannot shrink otherwise). Chrome's ordinary cache (~1.1 GB) and
Docker's unused images (~3.8 GB inside the vhdx, no host gain) were offered; only the
installer removal was approved. Even with Chrome cache cleared the host would be ~10.8 GiB,
still below 15 GiB.

---

## 3. Stronger model (Qwen3-4B-Q4_K_M) — deferred

Candidate verified earlier from Hugging Face API: `Qwen3-4B-Q4_K_M.gguf` 2,497,280,256 B
(2.33 GiB), SHA-256 `7485fe6f11af29433bc51cab58009521f205840f5b4ae3a32fa7f92e8534fdf5`,
Apache-2.0. **Not downloaded** — both budget gates fail:

* Disk: 9.6–10.2 GiB free vs 15 GiB target; downloading 2.33 GiB to LucidLink would need
  the cache limit raised above 3 GiB (currently 2.73 GiB used) and would leave C: below the
  10 GiB safety floor.
* RAM: 2.0–2.2 GiB free vs ~4 GiB target; a 4B Q4 model needs ~3.5–4 GB RSS and commit is
  already 23.8 / 28.6 GiB. (Closing Chrome would free ~3.5 GB, but the disk gate still
  fails and closing Chrome was not approved.)
* Exact unblock conditions: C: ≥ 15 GiB free (requires pagefile at its normal size after a
  reboot and/or admin Docker vhdx compaction and/or Chrome cache cleanup), RAM ≥ 4 GiB free
  (close Chrome), LucidLink cache limit ≥ 5 GiB, then download to `AI-Models/LLM/`, verify
  SHA-256, run `start_llm.py` with the 4B file and repeat the same 35-item benchmark and
  voice subset. Qwen3-1.7B stays the working baseline.

---

## 4. Full 35-item Phase 3.1 benchmark (Qwen3-1.7B, text path)

`scripts/phase31_benchmark.py` → `docs/evidence/phase3_1_final/benchmark_phase31_17b.json`.
Rubric is rule-based and derives expected prices/hours/exceptions from the agent's
configured `business_facts` (Damenhaarschnitt ab 39, Herren ab 25, Färbung ab 69, Strähnen
ab 79, Dauerwelle ab 89, Bart 15, Balayage ab 129 EUR; Sat 09:00–14:00, Sun closed;
exceptions 24.12 closed, 25.12 closed, 31.12 09:00–12:00). Real provider on every turn
(`llamacpp:llama.cpp_local`, `simulated=false`), no tool calls.

| Language | Items | Scored | Passed | Result |
|---|---|---|---|---|
| German | 10 | 10 (incl. DE9 voice interruption PASS) | **4** | DE1 price ✓, DE8 cancel ✓, DE9 interrupt ✓, DE10 AI-ID ✓ |
| US English | 10 | 9 (EN9 interruption not run separately) | **7** | EN1 balayage ✓, EN2 Sunday ✓, EN4 memory clarification ✓, EN5 objection ✓, EN7 plumber ✓, EN8 cancel ✓, EN10 AI-ID ✓ |
| Standard Albanian | 10 | 9 (SQ9 not run separately) | **2** | SQ5 objection (weak) ✓, SQ7 time ✓ |
| Kosovo-Gheg | 5 | 5 | **1** | KS5 switch to Standard Albanian ✓; KS1/KS2/KS4 echoed the caller, KS3 wrong hours |
| **Total** | **35** | **33** | **14 (42 %)** | target ≥ 90 % not met |

Category counts: repetition 1 (SQ10 degenerate), invented information/actions 1
(SQ6 invented “nuk pranoni pagesë me kartë”), language errors 0 (language check passed on
scored items), text median 7.4 s per turn (max ~27 s).

**Critical factual failures (8):**
* DE2 „Seid ihr samstags geöffnet…“ → „Samstag ist die Werkstatt geschlossen.“ (wrong hours)
* DE3 „Gibt es am 24.12. geöffnet?“ → „… am 24.12.2026 geöffnet.“ (facts say closed)
* EN3 „Are you closed on any upcoming holidays?“ → „… not closed on any upcoming holidays.“ (false)
* SQ1 „Sa kushton një balayage?“ → echoed the question, no price
* SQ2 „A jeni hapur të shtunën…“ → „… 09:00-18:00“ (weekday hours for Saturday)
* SQ3 holiday list claims 2026-12-31 closed (facts: open 09:00–12:00)
* SQ6 „A pranoni pagesë me kartë?“ → „… nuk pranoni pagesë me kartë“ (invented policy)
* KS3 Gheg Saturday hours → „09:00-18:00“ (wrong)

**Voice subset (same rubric, synthetic microphone over the real WebSocket, 5 items per
language; `voice_benchmark_subset.json`):** DE **3/5** (DE1 price ✓, DE3 exception ✓, DE5
objection ✓; DE2 wrong hours, DE6 invented card acceptance), EN **2/5** (EN2 Sunday ✓,
EN10 AI-ID ✓; EN1 “balayage” misheard as “bell age”, EN3 listed 31.12 as closed, EN6
invented “we do not take walk-ins”), SQ **0/5** (whisper-`base` transcripts of Albanian
speech are largely garbled → generic replies). Voice subset total 5/15.

---

## 5. Voice latency and interruption (genuine models, 4 CPU threads)

Same DE 3-turn test before vs after reducing background resource consumption
(`voice_ws_de_3turns_fix.json` on a0029bc+fix with full stack vs
`voice_ws_de_3turns_ramopt.json` on a38b75a with Supabase/Discord/Edge stopped):

| Turn | stt_ms before → after | ttft_ms before → after | tts_startup_ms | first_audio_ms before → after |
|---|---|---|---|---|
| 1 | 2,792 → 1,325 | 12,272 → 9,024 | 3,054 | 26,793 → **15,931** |
| 2 | 1,373 → 1,030 | 1,819 → 3,152 | 3,059 | 15,571 → **9,502** |
| 3 | 1,303 → 1,059 | 1,090 → 3,558 | 3,143 | 9,574 → **9,743** |

(`end_of_turn_ms` 640; prompt tokens 1,919–2,007 incl. structured facts and tools;
llama prompt eval: turn 1 588 tokens / 8.9 s, turns 2–3 only 47–49 new tokens but ~3.1–3.5 s
overhead; generation ~4.7 tok/s for 20–23 tokens = 4.0–4.7 s.)

Voice benchmark subset (15 turns across DE/EN/SQ): first-audio **median 12.99 s, p95
19.54 s, max 21.76 s**; STT 1.0–1.9 s (DE/EN) and 1.2–11.4 s (SQ); TTS startup 1.9–4.1 s.

**Targets:** median speech-end → first audio 3–5 s **FAIL** (median 13.0 s); p95 < 8 s
**FAIL** (19.5 s). Interruption: `interrupt_metrics.audio_stop_ms = 5.3 ms`, stale audio
chunks after stop = 0, next utterance answered → **PASS** (client-observed stop 0.64 s
including 100 ms VAD window + 20 ms framing, ≈ target).

**Stage breakdown (warm DE turn, ~9.5 s first audio):** STT ~1.0 s · prompt eval/first
token ~3.2 s · rest of first sentence ~2–3 s (4.7 tok/s) · Piper first phrase **~3.0 s**
(per-phrase subprocess start + model load) · playback start.

**Persistent Piper synthesis — measured, for Arena to implement:** separate per-phrase
`piper.exe` calls took 2.58 / 1.89 / 1.62 s (sum 6.09 s for 3 phrases). One long-lived
process fed 3 lines on stdin produced all audio in 2.18 s total; with `-d <dir>` (one WAV
per input line) lines 2 and 3 appeared **0.36 s** after the previous one (line 1 1.69 s).
`piper_tts.http_server` exists but needs `flask`, which is not installed. Recommended
change (Arena): keep one piper process per voice in the provider (GPL isolation unchanged)
and frame phrases via `-d` temp-WAV files or a silence-delimited raw stream; expected
`tts_startup_ms` drop ~3.0 s → ~0.4 s and warm first-audio ~9.5 s → ~6.5–7 s. Not
implemented here (provider architecture is Arena's).

---

## 6. Voices verified through the app (all 5)

`POST /api/v1/providers/voices/{id}/preview` on a38b75a (real piper, `simulated=false`):
`de_DE-thorsten-medium` 88,064 B / 1.69 s · `de_DE-kerstin-low` 79,872 B / 2.10 s ·
`en_US-joe-medium` 120,320 B / 2.26 s · `en_US-ljspeech-medium` 102,400 B / 2.46 s ·
`sq_AL-edon-medium` 89,600 B / 2.39 s. Listening previews: workspace
`voice_samples/index.html` (WAVs beside it). No German voice is substituted for EN/SQ:
session voice ids matched the language in every voice test. Kosovo-Gheg speech generation
is **not verified** (no Gheg voice exists; Piper `sq_AL-edon-medium` is Standard Albanian).

---

## 7. Real human microphone test — PASS (owner-performed)

The owner performed the live browser test in Chrome against the running stack (revision
a38b75a, `de_DE-thorsten-medium`, then English `en_US-joe-medium` and Albanian
`sq_AL-edon-medium`) and reported **"Tested — worked"** for the nine checks (greeting,
unexpected question, consecutive turns, price, hours, interruption, instruction change,
English, Albanian).

Server-side evidence from `data/api.log`: a voice WebSocket session was accepted and
processed **11 recognized utterances** from the real microphone (1.56, 1.54, 1.76, 2.32,
4.16, 2.40, 2.00, 4.10, 1.84, 2.46, 3.58 s), followed by a second session (restart test);
no `voice stream failed` or pipeline errors; readiness `verified=true`. The agent's stored
prompt after the test is the original text (the temporary instruction edit was reverted).

---

## 8. Blocker status

| Blocker | Status | Evidence |
|---|---|---|
| **P3.1-L1** latency and interruption | **PARTIAL** | interruption PASS (`audio_stop_ms` 5.3 ms, 0 stale chunks); latency targets FAIL (median 13.0 s, p95 19.5 s; warm DE 9.5 s). Dominant stages: Piper per-phrase spawn ~3 s, 1.7B generation 4.7 tok/s, prompt eval. |
| **P3.1-Q1** multilingual intelligence | **FAIL** | 35-item benchmark: 14/33 scored (42 %) on Qwen3-1.7B; 8 critical factual failures; DE 4/10, EN 7/10, SQ 2/10, KS 1/5. 4B evaluation deferred (disk/RAM gates not met). |
| **P3.1-V1** voice quality and listening acceptance | **PASS (with limits)** | owner-performed live microphone test PASS (DE/EN/SQ); 5 voices synthesized through the app; Gheg voice does not exist; EN/SQ audio quality not subjectively rated. |

---

## 9. Exact startup instructions (beginner-friendly)

```bat
cd C:\Users\panti\WorkBuddy AI\spaces\2026_12_21_14-29-12
python start_llm.py                      :: llama.cpp on :8080 (Qwen3-1.7B from LucidLink)
python run_local.py --no-browser         :: API :8000 + dashboard :3000
```

Optional one-command preparation (asks before closing apps / stopping Supabase, warms the
models, opens the Playground): `ai-call-agent-source\.venv\Scripts\python.exe scripts\local_voice_mode.py prepare`
(read-only check: `... local_voice_mode.py status`; restart Supabase:
`... local_voice_mode.py restore-supabase`).

Then open <http://127.0.0.1:3000>, sign in `admin@example.com` (password in workspace
`data\.admin_pass`), **Agents → Local Qwen3 – Multilingual → Voice**, choose language and
an explicit voice (not “Automatic”), **Start conversation**, allow the microphone, wait
for “Listening”. Instructions live in the **Instructions / Rules / Business facts** tabs.

---

## 10. Notes for Phase 4 (Arena)

1. **Persistent Piper process** (see §5 numbers) is the largest single latency win left on
   this hardware (~2.5–3 s per turn) without changing the model or licence boundary.
2. **1.7B is not reliable for customer facts**: 8 critical factual failures in 33 scored
   items even with structured facts (weekday hours confused with Saturday, holiday
   exceptions, invented card/walk-in policies, Albanian echo/repetition). A 4B-class model
   needs the storage/RAM budget above; alternatively hard tool-based lookup for price/hours
   questions (tool-confirmed answers) would remove the most damaging failure class.
3. **Albanian STT**: faster-whisper `base` transcripts of Albanian speech are unusable for
   voice QA (1.2–11.4 s, garbled) — a `small`/multilingual model or a Piper-specific test
   harness is needed; do not judge SQ voice quality with `base`.
4. Keep the KV-cache-stable prompt (fixed call timestamp) — verified 742/802 → 73/64
   re-evaluated tokens on minute-crossing turns.
5. Docker vhdx compaction / pagefile sizing are machine-admin tasks outside the app.
