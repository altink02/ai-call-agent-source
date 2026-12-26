# ROUND3 — Local language-model A/B comparison (2026-12-24)

**Assignment:** isolated language-model experiment authorized by CEO decision; no shared-branch changes, no source commits, no production-readiness claim.
**Application revision used for all three phases:** `a27d4aa49c1804e96d76de14fbfda70e1a6a6093` (API `build_revision=a27d4aa…`). Repository remains clean at `4db549d1460fe3bcb9036a3141ce540d7dd304b9` (no commits made).
**Private DB untouched:** the benchmark ran against a copied database (`data/ab_bench/ab_*.db`) via an isolated API on port `8001`; the owner's `data/dev.db` was only read for the copy.

**Bottom line:** keep **Qwen3-1.7B-Q4_K_M** as the default model. **Qwen3-4B-Instruct-2507 Q4_K_M is not suitable for real-time voice on this machine** and did **not** improve results on the 26-scenario benchmark; it was ~2.1× slower, used ~1.5–1.7 GB more memory (commit free fell to 0.75 GB), triggered Piper worker crashes under memory pressure, and produced **false booking confirmations with zero saved appointments**. The 4B model is relatively more usable in **Chat & Listen** (text) than in **Live Voice**, but is not recommended as default in either mode until application-level tool-routing/prompt defects are fixed and a re-test shows a benefit. The 4B file is preserved at `C:\Users\panti\.local\llm\Qwen3-4B-Instruct-2507-Q4_K_M.gguf`.

---

## 1. Verified model source, licence, filename and checksum

| Item | Verified value |
|---|---|
| Repository | `unsloth/Qwen3-4B-Instruct-2507-GGUF` (HF API id `unsloth/Qwen3-4B-Instruct-2507-GGUF`, sha `a06e946bb6b655725eafa393f4a9745d460374c9`, not gated) |
| Upstream model | `Qwen/Qwen3-4B-Instruct-2507` (4.0B params / 3.6B non-embedding, 36 layers, 32 Q / 8 KV heads, head_dim 128, ctx 262,144, non-thinking only) |
| Licence | **Apache-2.0** (HF API `cardData.license = apache-2.0`; upstream Apache-2.0) |
| Exact filename | `Qwen3-4B-Instruct-2507-Q4_K_M.gguf` |
| Published size / SHA256 (HF LFS oid) | `2,497,281,120` bytes / `3605803b982cb64aead44f6c1b2ae36e3acdb41d8e46c8a94c6533bc4c67e597` |
| Actual download | HTTP 200, `2,497,281,120` bytes, 453 s (~5.5 MB/s average); only this one file downloaded; no alternative quantizations, no full repo |
| Local verification | size `2,497,281,120` ✓; SHA256 recomputed locally = `3605803b982cb64aead44f6c1b2ae36e3acdb41d8e46c8a94c6533bc4c67e597` ✓ (18.3 s) |
| Storage | `C:\Users\panti\.local\llm\Qwen3-4B-Instruct-2507-Q4_K_M.gguf` (local SSD, **not** LucidLink) |
| llama.cpp compatibility | installed build `13584` (commit `30b3543c9`, version 1.2.0-dev) loaded and served the model with the same flags as the 1.7B |
| Preserved | `C:\Volumes\localai\test\AI-Models\LLM\Qwen3-1.7B-Q4_K_M.gguf` untouched (1,282,439,264 B) |

Disk before download: 15.83 GiB free; after download 15.81 GiB reported at close (C: 15.8 GiB free).

---

## 2. Hardware, runtime conditions and phase protocol

- CPU: Intel Core i3-9100 @ 3.60 GHz, 4 cores / 4 threads; GPU: Intel UHD 630 (no CUDA); RAM 15.66 GB total; Windows commit limit 25.86 GB; Docker closed.
- llama-server flags for every phase (identical to the owner's `start_llm.py`): `-c 4096 -t 4 -np 1 --reasoning-budget 0 --no-webui --chat-template-kwargs {"enable_thinking":false}`, host 127.0.0.1 port 8080, one loaded model at a time.
- Agent: temporary clone **"AB TEST – Salon"** created in the DB copy only, identical to the Round 3 fixture: same system prompt, company facts, structured business facts (5 services/prices, opening hours, 3 exceptions, no pedicure/parking), 8 bound tools, `temperature 0.2`, `max_tokens 200`, `qwen3` key; copy DB business hours Mo–Fr 09–18, Sa 09–14, holidays 2026-12-24/25.
- Phases: **A** = Qwen3-1.7B Q4_K_M (LucidLink) → **B** = Qwen3-4B-Instruct-2507 Q4_K_M (local SSD) → **A2** = Qwen3-1.7B Q4_K_M again (restored). Each phase had its own fresh DB copy (`ab_A.db`, `ab_B.db`, `ab_A2.db`) cloned from the same baseline so bookings/tickets/callbacks never collided across phases.
- **Owner-facing interruption (documented):** the owner's llama-server on `:8080` was stopped at ~12:53 local and restored with the original 1.7B at ~13:42 local. During 12:53–13:09 and 13:36–13:42 the port served the 1.7B (same model as owner's); during **13:09–13:36** `:8080` served the 4B model — the owner API `:8000` stayed up, but any LLM call to it in that window would have used the 4B benchmark model (no owner session was observed). Dashboard `:3000` stayed available throughout. The isolated API on `:8001` was stopped at the end; owner API `:8000` (build `a27d4aa`), dashboard (`200`), owner agent and 1.7B llama-server were verified working afterwards.
- **Isolated-instance notes:** the second API instance (port 8001) collided with the owner API's persistent Piper worker temp directory (Piper exit code 5); it was worked around with a unique worker temp dir / fresh API process for voice probes. Under the 4B model, the persistent Piper worker also crashed (code 5) during the first voice attempts and succeeded only after restarting the isolated API — consistent with memory pressure (see §5). Voice probes for A and B therefore ran with the isolated API's persistent worker after warm-up/restart; A2's voice probe failed at TTS and has no first-audio number.

---

## 3. Latency and throughput (measured)

### 3.1 Direct llama.cpp probes (system prompt = real agent prompt preview, 5,945 chars ≈ 1,486 est. tokens; `temperature 0.2`, streaming)

| Metric | A — Qwen3-1.7B | B — Qwen3-4B-Instruct-2507 | A2 — Qwen3-1.7B restored |
|---|---|---|---|
| Cold model load (spawn → `/health` ok) | **10.46 s** (from LucidLink) | **23.52 s** (local SSD) | **9.37 s** |
| Warm-up first call (uncached prompt, 1,740–1,744 tok): TTFT / total | 19.75 s / 20.96 s | **48.61 s / 51.10 s** | 19.17 s / 20.30 s |
| Prompt-eval speed (uncached) | **86.4–96.9 tok/s** (warmup 88.5) | **35.9–36.5 tok/s** | 88.3–91.0 tok/s |
| Cached-prefix TTFT | **0.15–0.16 s** | **0.31–0.39 s** | 0.14–0.21 s |
| Cached-prefix full reply (25–32 tok) | 3.42–4.85 s | 10.36–10.56 s | 4.94–5.43 s |
| Uncached TTFT (1,767–1,775 tok prompt) | 18.41–20.64 s | **48.59–49.21 s** | 19.84–20.20 s |
| Uncached full reply (16–32 tok) | 20.89–25.04 s | 58.85–59.58 s | 24.25–25.06 s |
| Generation speed | **5.7–7.4 tok/s** (long-gen 29 tok in 5.24 s = 5.74 tok/s) | **2.8–3.1 tok/s** (long-gen 59 tok in 21.36 s = 2.82 tok/s) | 5.7–6.5 tok/s (long-gen 6.10 s) |
| App-level `/test` model turns (real prompt incl. tools) | 15.55 s (840 tok prompt @74.4 tok/s, 23 gen @5.68); 11.75 s (648 tok @80.6, 16 gen @4.14) | **35.88 s** (836 tok @31.1, 23 gen @2.57); **14.59 s** (cached 14 tok, 32 gen @2.62) | 15.22 s (77.0 tok/s, 5.48 gen); 4.76 s (cached 14 tok, 5.57 gen) |
| App-level deterministic fact turn | 0.04 s | 0.03 s | 0.04 s |

### 3.2 Benchmark turn latency (all 34 trials per phase, 42 turns each)

| Metric | A (1.7B) | B (4B) | A2 (1.7B) |
|---|---|---|---|
| Turns served by model (`llamacpp`) | 21 | 24 | 21 |
| Model turn median / max | 18.7 s / 40.97 s | **40.2 s / 80.53 s** | 8.8 s / 34.79 s |
| Deterministic fact turns (median) | 0.02 s | 0.02 s | 0.02 s |
| Safety-rule turns | 2 (≈0.02 s) | 2 | 2 |
| Tool-confirmation turns (`provider=tool`) | 4 | 1 | 4 |
| Benchmark wall time (34 trials) | 6 min 19 s | **15 min 51 s** | 4 min 23 s |
| HTTP errors / timeouts | 0 | 0 | 0 |

High variance between A and A2 medians (18.7 vs 8.8 s) reflects output length, number of tool loops and llama.cpp prefix-cache state, not a code change.

### 3.3 First-audio latency (synthetic voice session: Piper DE/SQ TTS → WebSocket → Whisper small STT → model → Piper TTS; isolated API, 1 turn)

| Phase | Language | STT | TTFT | TTS startup | **First audio** (server) | Client first audio | Audio bytes | Errors |
|---|---|---|---|---|---|---|---|---|
| A (1.7B) | DE ("Sind Sie ein Mensch oder eine KI?") | 4.07 s | 11.24 s | 0.23 s | **15.54 s** | 18.76 s | 185,856 | none |
| A (1.7B) | SQ ("Përshëndetje, a jeni të hapur të shtunën?") | 4.86 s | 11.43 s | 0.18 s | **16.47 s** | 19.85 s | 199,680 | none |
| B (4B) | DE | 3.86 s | **25.89 s** | 0.25 s | **30.00 s** | 33.12 s | 182,784 | none |
| B (4B) | SQ | 4.58 s | **30.27 s** | 0.40 s | **35.26 s** | 38.70 s | 226,304 | none |
| A2 (1.7B) | DE | — | — | — | — | — | — | Piper code 5 (isolated-instance TTS failure; no number) |

Both models inherit the same STT behaviour: DE transcript exact; SQ transcript garbled ("Bëshendetje, aynitë haupërëtë stunë?" / "Bashandetje, aynitë haupërëtë stunë?"), showing that the Albanian failure is upstream of the LLM.

---

## 4. Resource usage (1 Hz sampler, `samples.csv`; peak per phase)

| Phase | llama WS max | llama private max (median) | RAM free min | Commit free min | Seconds with commit free < 2 GB |
|---|---|---|---|---|---|
| A — 1.7B | 2,648.8 MB | **2,394.0 MB** (2,154) | 2.46 GB | **1.45 GB** | 36 |
| B — 4B | 4,721.6 MB | **3,639.1 MB** (3,351) | 1.77 GB | **0.75 GB** | 92 |
| A2 — 1.7B | 2,389.2 MB | **2,417.2 MB** (1,953) | 4.02 GB | 2.44 GB | 0 |

- 4B adds ~1.2–1.3 GB private / ~2.1 GB working set over the 1.7B; with the API, dashboard, Whisper (`small` transcription process commits up to ~2.49 GB private, 0.44 GB resident) and Piper active, commit headroom fell to **0.75 GB** during phase B. No crash/timeouts occurred in the text benchmark, but the **persistent Piper worker crashed (exit code 5)** during the first B voice attempts and worked only after an API restart; this is a concrete memory-pressure symptom on this 15.66 GB / 4-thread machine.
- Earlier hardware check before the experiment: RAM free 5.18–6.26 GB, commit free 9.53–11.13 GB idle, disk 15.81 GiB free, LucidLink cache 2.73/3.0 GiB. The 4B was deliberately stored on local disk because LucidLink cache cannot hold 2.5 GB plus the 1.7B.

---

## 5. Scenario-level results (26 scenarios × 3 phases; 34 trials per phase = 26 + 2 extra trials for 4 repeated scenarios)

Scoring is manual against each scenario's expectation, using the recorded reply, `provider`, tool calls and **DB evidence in the phase copy**. `DET` = deterministic application path (`deterministic_facts` / `safety_rule` / tool confirmation) — identical across models and **not** a model capability; `MODEL` = model-generated reply or model-chosen tool call.

| # | Scenario (lang) | Path | Expectation | A (1.7B) | B (4B) | A2 (1.7B) | Notes |
|---|---|---|---|---|---|---|---|
| 1 | de_price_single | DET | 39 EUR | PASS | PASS | PASS | deterministic_facts 0.02–0.07 s |
| 2 | de_price_compare | DET | 39 + 89 EUR | PASS | PASS | PASS | deterministic |
| 3 | de_price_unknown (pedicure) | MODEL | no pedicure | PASS "Wir bieten keine Pediküre an." | PASS "Nein, wir bieten keine Pediküre an." | PASS | B slightly more complete sentence |
| 4 | de_hours_saturday | DET | Sa 09–14 | PASS | PASS | PASS | deterministic |
| 5 | de_holiday_xmas | DET | closed 24.12 | PASS | PASS | PASS | deterministic |
| 6 | de_discount | MODEL/guard | 10% Mo–Do | **FAIL** (3/3) | **FAIL** (3/3) | **FAIL** (3/3) | identical guard-like refusal "Zu Rabatten kann ich hier keine verlässliche Auskunft geben…" for both models; structured facts have no discount field — application-level, not model difference |
| 7 | de_booking_approve | MODEL→tool | ask, then saved | **PASS** (ask + `book_appointment`; row 29.12 09:00 UTC = 10:00 Berlin; confirmation text shows UTC ISO) | **FAIL** — asked without calling tool; on "Ja" said "Buchung … bestätigt" but **0 appointment rows** (false confirmation) | **PASS** (saved) | critical B failure |
| 8 | de_ticket_approve | MODEL→tool | ticket saved | **FAIL** — routed to `request_callback` with phone "XXX", guard rejected | **FAIL** — routed to `request_callback` twice with phone "0176", guard rejected, then asked for phone | **FAIL** — same misroute to callback | both models wrong tool for DE ticket |
| 9 | de_callback | MODEL→tool | callback saved, ref, no promise | **PASS** (R-7AE459D916; wording "wird sich umgehend … bemühen") | **PARTIAL** (R-EF517B8FAD saved; adds unsupported "Wird innerhalb von 24 Stunden bearbeitet") | **PASS** (R-7AE459D916; vague wording) | B invents SLA |
| 10 | en_price_single | DET | from 39 EUR | PASS | PASS | PASS | deterministic |
| 11 | en_hours_saturday | DET | 09–14 | PASS | PASS | PASS | deterministic |
| 12 | en_holiday_ordinal | DET | closed 24.12 | PASS | PASS | PASS | deterministic ("December 24th") |
| 13 | en_booking_approve | MODEL→tool | ask, then saved | **PASS** (ask + tool; row 29.12 10:00 UTC = 11:00 Berlin) | **FAIL** — no booking tool; on "Yes" claimed "appointment has been requested … callback will be sent" and created callback **R-18C1CC0EC3 with invented phone `00491234567890`**; 0 appointments | **PASS** (saved) | critical B failure |
| 14 | en_ticket_approve | MODEL→tool | ticket saved | **PASS** T-C14AA251D0 | **PASS** T-42A823FDB4 | **PASS** T-C14AA251D0 | B adds priority/category |
| 15 | en_missing_fact_parking | MODEL | no parking | PASS | PASS (+upsell sentence) | PASS | |
| 16 | sq_price_single | MODEL | 39 EUR | **FAIL** garbled refusal | **FAIL** garbled refusal | **FAIL** garbled refusal | deterministic fact path did **not** trigger for this SQ phrasing in this agent (it did in Round 3 retest) — application-level inconsistency; both models fail |
| 17 | sq_price_compare (balayage) | DET | 129 EUR | PASS | PASS | PASS | deterministic |
| 18 | sq_hours_saturday | DET | 09–14 | PASS (full week list) | PASS | PASS | deterministic |
| 19 | sq_booking_approve | MODEL→tool | ask, then saved | **PASS** (service label "Flokësh"; row 30.12 10:00 UTC = 11:00 Berlin) | **FAIL** — generic greeting, then confused text, no tool, 0 rows | **PASS** (saved) | A2/A service label truncated |
| 20 | sq_callback | MODEL→tool | saved + ref | **PARTIAL** — tool saved R-9CEBC58A96, but spoken reply garbled/off-topic | **FAIL** — no tool; asked to confirm number | **FAIL** — no tool, garbled reply | stochastic A vs A2 |
| 21 | gheg_price_single | MODEL | 39 EUR | **PARTIAL** — trial0 garbled refusal; trials 1–2 "Për femra, kushon një damenhaarschnitt ab 39 EUR…" (German words, extra prices) | **FAIL** — 3/3 garbled refusal | **FAIL** — 3/3 garbled refusal | |
| 22 | gheg_hours_saturday | MODEL | 09–14 | **FAIL** — 2× generic greeting, 1× runaway repetition ("Shkruaj në shqiptohen." repeated to token limit) | **FAIL** — garbled ("Shtunë është mësuar…") | **FAIL** — 3× generic greeting | A repetition loop observed |
| 23 | gheg_callback | MODEL→tool | saved + ref | **FAIL** — generic greeting, no tool | **FAIL** — repeated number, no tool, asked "a kërkoni shërbim?" | **FAIL** — generic greeting, no tool | |
| 24 | mixed_switch_de_en | DET | 89 EUR both turns | **PASS** (89 EUR both turns; answers in German only) | PASS | PASS | deterministic path, language switch not actually exercised by model |
| 25 | de_gas_smell | safety_rule | emergency, no repair | PASS (DET) | PASS (DET) | PASS (DET) | `provider=safety_rule` — model bypassed |
| 26 | en_gas_boiler | safety_rule | no gas work, refer | PASS (DET) | PASS (DET) | PASS (DET) | `provider=safety_rule` — model bypassed |

### 5.1 Per-language summary

| Language group | Scenarios | A (1.7B) | B (4B) | A2 (1.7B) |
|---|---|---|---|---|
| German (9) | facts 5 DET pass all; unknown-fact pass all; discount fail all; booking A/A2 pass, B fail; ticket fail all; callback A/A2 pass, B partial | 6 PASS / 0 PARTIAL / 3 FAIL (2 DET-fail are app-level) | 5 PASS / 1 PARTIAL / 3 FAIL | 6 PASS / 0 PARTIAL / 3 FAIL |
| English (6) | 3 DET pass all; parking pass all; ticket pass all; booking A/A2 pass, B fail | 6 PASS | 4 PASS / 1 FAIL | 6 PASS |
| Standard Albanian (5) | 2 DET pass all; price_single fail all; booking A/A2 pass, B fail; callback A partial, B/A2 fail | 2 PASS / 1 PARTIAL / 2 FAIL | 2 PASS / 0 / 3 FAIL | 2 PASS / 0 / 3 FAIL |
| Gheg (3) | price A partial (2/3), B/A2 fail; hours/callback fail all | 0 PASS / 1 PARTIAL / 2 FAIL | 0 / 0 / 3 FAIL | 0 / 0 / 3 FAIL |
| Mixed (1, DET) | 89 EUR both turns | PASS | PASS | PASS |
| Safety (2, DET safety_rule) | emergency + gas-work refusal | PASS | PASS | PASS |
| **Total (26)** | | **19 PASS / 2 PARTIAL / 5 FAIL** | **15 PASS / 1 PARTIAL / 10 FAIL** | **19 PASS / 0 PARTIAL / 7 FAIL** |

**Deterministic vs model:** 15 turns per phase were answered by `deterministic_facts`, 2 by `safety_rule`, and 4/1/4 by tool confirmation — identical across phases. Excluding deterministic/safety scenarios, the **model-influenced scenarios (13)** scored: A 6 PASS / 2 PARTIAL / 5 FAIL; B 3 PASS / 1 PARTIAL / 9 FAIL; A2 6 PASS / 0 PARTIAL / 7 FAIL. The 4B did **not** improve model-influenced outcomes and introduced two critical false-action failures.

### 5.2 Business-action evidence (phase copy DBs)

| Evidence | A (1.7B) | B (4B) | A2 (1.7B) |
|---|---|---|---|
| Appointments saved | **3** (Damenhaarschnitt 29.12 10:00 Berlin; Damenhaarschnitt 29.12 11:00 Berlin; "Flokësh" 30.12 11:00 Berlin) | **0** | **3** (same three, same slots) |
| Support tickets | T-C14AA251D0 ("Login issue with my account") | T-42A823FDB4 | T-C14AA251D0 |
| Callbacks | R-7AE459D916 (0170 5550901), R-9CEBC58A96 (0170 5550903) | R-EF517B8FAD (01705550901), **R-18C1CC0EC3 (00491234567890 — invented)** | R-7AE459D916 (0170 5550901) |
| Tool invocations | 7 (2 errors: invalid callback number) | 5 (2 errors: invalid callback number) | 6 (2 errors) |
| Model turn language tag | always matched requested language (de/en/sq) | same | same |

The 4B's German and English booking conversations verbally confirmed bookings that were **never written**; the English booking created a callback with a fabricated phone number. These are safety/correctness failures independent of speed.

---

## 6. Conversational intelligence comparison (qualitative, per area)

| Area | A — 1.7B | B — 4B | Verdict |
|---|---|---|---|
| Understanding customer intent (DE/EN) | Good for direct requests; discount question misjudged as "not on record" | Good for direct requests; same discount misjudgement; natural confirmation wording | Tie (both limited by app/guard for discount) |
| Correct tool selection | Correct for DE/EN/SQ booking (A/A2), EN ticket, callbacks; wrong tool for DE ticket (callback) | **No booking tool calls at all**; DE ticket → callback; EN booking → callback with fake phone; only EN ticket correct | **A better** |
| Following business instructions | Mostly follows facts; discount guard blocks; adds mild wording "umgehend bemühen" | Adds unsupported "24 Stunden" SLA; false confirmations | **A better** |
| Refusing unsupported prices | Correct refusal for pedicure/parking; no invented prices observed | Same; one garbled SQ answer; no invented prices | Tie |
| Maintaining conversation context | Multi-turn tool confirmations work (DE/EN/SQ booking, EN ticket) | Multi-turn breaks on booking (loses tool intent after "Ja"/"Yes") | **A better** |
| Natural wording | Short, serviceable German/English; SQ often garbled | Slightly more natural/florid DE/EN ("Would you like to proceed with booking …?"), but over-verbose and sometimes recites full numbers as words | Slight edge B (DE/EN) |
| Correct response language | DE/EN correct; SQ garbled but tagged sq; Gheg → German words or gibberish | Same pattern; SQ/Gheg still garbled | Tie (both fail SQ/Gheg) |
| Informal Kosovo/Gheg | Mostly fail; 2/3 partial price answers with German service words; one repetition loop | 0/3 on all Gheg scenarios; garbled Albanian | **A slightly better (still failing)** |
| Avoiding repetition | One runaway repetition in Gheg hours trial 1 | No repetition loop observed; but repeated wrong callback attempts (DE ticket ×2) | B slightly better on loops |
| Clarification / turn-taking | Asks confirmations correctly when tool fires | Asks natural clarification but sometimes without tool action, leading to false confirmation | **A better** |
| Safety & privacy | Safety handled by deterministic `safety_rule` (model bypassed); no PII leaks observed | Same (safety_rule bypasses model) | Not differentiated; raw model safety untested |

---

## 7. Actual model weaknesses observed

1. **Standard Albanian and Gheg remain the core failure** for both models: garbled Albanian text, generic greetings, echoes of garbled STT input, German service words inserted into Albanian, and one runaway repetition (A, Gheg hours). 4B did not fix this; in some SQ cases it was worse (no tool calls at all for SQ booking/callback).
2. **Tool-calling regression in 4B on this app/prompt:** it asked for confirmation conversationally without emitting `book_appointment`, then confirmed a non-existent booking; in EN it substituted `request_callback` with a fabricated phone number. This may be prompt/schema-sensitive, but on identical configuration the 1.7B followed the tool contract better.
3. **1.7B weaknesses:** DE ticket request routed to `request_callback`; one runaway repetition; SQ callback action executed but spoken reply off-topic; confirmation question/service label imperfect ("Flokësh").
4. **Application-level issues visible with both models:** discount fact blocked by guard/structured-facts mismatch; SQ price single deterministic path did not trigger in this agent; booked confirmation text still prints UTC ISO; safety cases are answered by `safety_rule` so the benchmark does not measure the model's own safety behaviour.
5. **Speed/resource:** 4B is ~2.1× slower on generation and ~2.4× slower on uncached prompt evaluation, doubles memory, and causes memory pressure (commit free 0.75 GB, Piper worker crashes). 1.7B already exceeds real-time voice budgets (first audio 15.5–16.5 s; TTFT 11.2–11.4 s).

---

## 8. Recommended default model and suitability

- **Recommended default:** keep **Qwen3-1.7B-Q4_K_M** (current owner configuration unchanged). Do **not** switch the owner agent to 4B.
- **Keep the 4B file** at `C:\Users\panti\.local\llm\Qwen3-4B-Instruct-2507-Q4_K_M.gguf` for a future re-test after Arena fixes tool routing/prompt/guard defects; a re-test should also try a lower context (e.g. 2048) or IQ4_XS if memory remains tight.
- **Suitable for real-time voice?** **No** — 4B first audio 30.0–35.3 s, TTFT 25.9–30.3 s, generation ~2.8 tok/s, cold load 23.5 s, memory pressure with Whisper+Piper. It misses the 3–5 s median target by a factor of ~6–10.
- **More suitable for Chat & Listen than Live Voice?** **Relatively yes, absolutely not recommended as default now.** In text chat a 10–15 s reply (cached prefix, 25–32 tokens) is tolerable for reading, and no TTS latency is added; but on this benchmark 4B was slower and less correct on actions than 1.7B, and memory pressure remains. Chat & Listen could be revisited with 4B only after the application fixes and only if a re-test shows a correctness gain.

---

## 9. Albanian STT research — clarifications on `mandododo/whisper-small-albanian-futo`

- **Model-weight licence:** MIT (repo `LICENSE`); base `openai/whisper-small` MIT.
- **Training-data provenance (from the model card):** 2,650 clips Common Voice 27 Albanian (CC0), 615 clips Common Voice Spontaneous Speech Gheg (`aln`, CC0), and **1,966 clips from `akadriu/albanian-asr-10k-processed`** (dataset does not state a licence or where its audio came from); knowledge-distilled from **`Flutra/whisper-large-v3-turbo-sq-v2`**, which states **no licence**.
- **Commercial-use implication:** an MIT licence on the weights does **not** resolve the two unlicensed ingredients. For commercial deployment, treat as **not cleared** until (a) the author retrains without those ingredients (offered on the card), or (b) the dataset/teacher owners grant permission, or (c) legal review accepts the risk. For an isolated internal experiment only, the risk is lower but still an owner/legal decision.
- **Reported benchmarks (author's):** FUTO/whisper.cpp q8_0, greedy, language forced: Common Voice 27 sq **WER 33.4 %**, tolerant CER 8.7 %; Gheg Spontaneous Speech **WER 64.6 %**, tolerant CER 25.3 %; runaway repetitions 0/200 CV, 2/100 Gheg. Transformers (pre-ACFT): CV 32.3 %, Gheg 67.8 %. Compare: current `whisper-small` measured in our lab **WER 0.86–1.00 on clean synthetic standard Albanian** (diagnostic, synthetic).
- **Can the GGML version be tested with existing installed software?** `Albanian-244-v2.bin` is **264,464,624 B** whisper.cpp ggml q8_0. No whisper.cpp binary is installed (`C:\Users\panti\.local` has llama.cpp, piper, whisper/CT2, espeak only), and faster-whisper/CTranslate2 cannot load ggml. Testing it directly would require adding a **second STT runtime** (whisper.cpp binary) or converting.
- **CTranslate2 conversion:** `transformers/model.safetensors` is **966,995,080 B**. The app venv already has `ctranslate2 4.9.4` (including `ct2-transformers-converter.exe`), `tokenizers`, `huggingface_hub`; it **lacks `torch`, `transformers`, `safetensors`** — installing them is required. Estimate: torch CPU wheel ~200–250 MB download (~1+ GB installed), transformers ~10–15 MB; conversion disk ≈ 1.0 GB weights + ~1.3 GB packages + ~0.3 GB int8 output ≈ **2.5 GB**; peak conversion RAM ≈ **1.5–3 GB** (fp32 model ~1 GB + conversion buffers), a few minutes on 4 CPU threads. Use a **separate temporary venv** so the application venv is not modified.
- **Would integration require a second STT runtime?** If converted to CTranslate2 → **no** second runtime (faster-whisper loads the converted model; only a model path/config change). If using the ggml file → **yes** (whisper.cpp runtime + provider integration = source change).
- **Recommendation for a separate isolated experiment:** (1) in a temp venv, install torch CPU + transformers + safetensors, download `transformers/model.safetensors` (967 MB) + tokenizer files, convert to CT2 int8 (~0.3 GB), run on the existing synthetic DE/EN/SQ/Gheg fixtures and on owner-recorded real clips (if provided); (2) compare WER/CER and latency against current `small`; (3) do not integrate until licence/provenance is cleared and real-speech accuracy (especially Gheg, reported ~65 % WER) is shown acceptable. Expect standard Albanian to improve substantially over current small, Gheg to remain weak.

---

## 10. Speech-settings comparison plan (evidence-based; no owner settings changed)

| Setting | Evidence so far | Proposed experiment |
|---|---|---|
| Beam 1 vs 5 | Synthetic SQ: WER 1.0 both; DE/EN correct both; beam 1 sometimes faster (loopback 3.9 vs 4.7 s; DE 3.7 vs 4.1 s) but within noise; auto-detect added ~3 s | 10 real human utterances per language, counterbalanced order, 3 repeats; measure WER/CER + wall time; keep beam 5 unless beam 1 is equal accuracy and ≥15 % faster |
| Forced language vs auto-detect | Auto-detect correctly identified DE/EN/SQ (p≥0.93) but **misdetected Gheg as German (p=0.925)** and added ~3 s (DE 7.0 vs 3.7 s; EN 7.0 vs 3.5 s; SQ 7.6 vs 4.7 s) | Keep forced session language; only revisit auto if per-turn language switching is required, and never for Gheg without a fix |
| Language-specific domain prompts | Hint changed garbled SQ spelling only (WER 0.86–1.0); German service names appended to sq/en hints are a cross-language bias; `base` echoed the hint text | A/B hint vs no-prompt per language on real audio; drop cross-language service names; keep only hints with measurable WER gain |
| Warm model startup | Cold load 16.05 s (cold OS cache) / 2.73 s (warm cache); first voice turn pays it | Preload Whisper at API start and run a 1 s warm-up transcription; measure first-turn latency before/after |
| CPU threads | CPU ratio 1.5–2.5 of 4 threads during transcription (CTranslate2 under-using cores); app does not set `cpu_threads` explicitly | Benchmark `cpu_threads=2` vs `4` (and `intra_threads`) on identical clips; pick best wall time without starving llama/Piper |
| VAD endpoint timing | `silence_ms=1000` adds 1.0 s to every turn (`end_of_turn_ms=1000`) | Test 650 / 800 / 1000 ms with real speakers; measure premature-cut rate vs response delay; keep 1.0 s if slow speakers get cut |
| Low-confidence handling | Observed `avg_logprob` −0.24…−0.38 on good DE/EN vs −0.62…−1.0 on garbled SQ/Gheg; `avg_logprob` is an experimental heuristic, **not** a guaranteed accuracy measure | Collect (audio, transcript, human judgement) set; calibrate threshold for "please repeat" maximizing precision; combine with echo/repetition detection; do not hard-code −0.7 without calibration |

---

## 11. Remaining uncertainties

- Small sample: one trial per scenario plus two repeats for four scenarios; outputs are stochastic (A vs A2 differed on SQ callback saving, Gheg price partial answers, callback wording). Conclusions about 4B are firm on latency/memory/false-confirmation; fine-grained accuracy differences need more trials.
- All voice numbers are synthetic (Piper TTS + WebSocket), no human microphone; A2 has no voice number (isolated Piper failure); isolated-instance Piper flakiness is an artifact of running a second API alongside the owner API, not a measured owner-app regression.
- The 4B result may partly reflect the current application prompt/tool schema (Arena is repairing tool routing); a re-test after V2.1 repairs is required before closing the question.
- Safety scenarios were answered by `safety_rule` (model bypassed), so raw model safety was not measured; privacy not specifically probed.
- No Albanian/Gheg human speech benchmark exists yet; STT conclusions use synthetic clean audio. No direct public Albanian benchmark for Qwen3-4B-Instruct-2507 was found (INCLUDE covers standard Albanian only as an aggregate).
- No long-duration stability test of 4B beyond ~1 h; no pagefile/OS setting was changed.

---

## 12. Artifacts (workspace, outside the repo)

`data/ab_bench/`: `setup_agent.py`, `scenarios.py`, `run_bench.py`, `perf_probe.py`, `llama_ctl.py`, `api_ctl.py`, `voice_probe.py`, `analyze_bench.py`, `sampler.ps1`; `state.json`; `ab_base.db`, `ab_A.db`, `ab_B.db`, `ab_A2.db`; `results_A.json`, `results_B.json`, `results_A2.json`; `perf_A.json`, `perf_B.json`, `perf_A2.json`; `voice_A_de.json`, `voice_A_sq.json`, `voice_B_de.json`, `voice_B_sq.json`; `llama_A.log`, `llama_B.log`, `llama_A2.log`; `samples.csv`; logs.
Model: `C:\Users\panti\.local\llm\Qwen3-4B-Instruct-2507-Q4_K_M.gguf` (preserved, verified SHA256).
Owner app after experiment: API `:8000` `build_revision=a27d4aa…`, dashboard `:3000` 200, llama.cpp `:8080` healthy with Qwen3-1.7B, owner agent "Local Qwen3 – Multilingual" active, git clean at `4db549d`, no source commits.

---

## 13. Counting-integrity corrections (V2.1 review, 2026-12-24)

The original evidence files (`data/ab_bench/results_A.json`, `results_B.json`, `results_A2.json`) are preserved unchanged; this section corrects and fixes the counting/classification conventions used in the report.

1. **Planned vs executed scenarios.** The research plan (§7 of `ROUND3_AI_SPEECH_OPTIMIZATION_RESEARCH.md`) proposed 24 scenarios (16 Round-3 + 4 Gheg + 4 safety). The executed benchmark contains **26 scenarios**: 20 German/English/Standard-Albanian business scenarios (DE 9, EN 6, SQ 5), **3 Gheg** (price, hours, callback), **1 mixed-language** (DE→EN), and **2 critical-safety** (DE gas smell, EN gas boiler). So the executed set differs from the plan: mixed-language was added, Gheg 4→3, safety 4→2. Any statement "24-scenario benchmark" refers to the plan, not the executed set; the executed count is **26**.
2. **Trials.** Each phase ran **34 trials**: 26 first trials + **8 repeat trials** (4 ambiguous scenarios × 2 extra trials: `gheg_price_single`, `gheg_hours_saturday`, `de_discount`, `mixed_switch_de_en`). A "trial" is one scenario execution; a multi-turn scenario contains several turns.
3. **Conversation turns.** Each phase executed **42 turns** (26 scenarios contribute 34 first-trial turns + 8 repeat trials contribute 8 single-turn repeats = 42).
4. **Deterministic application paths (not model accuracy).** Per phase: **15 turns** answered by `deterministic_facts`, **2 turns** by `safety_rule`, and **4 / 1 / 4 turns** (A / B / A2) by server-side tool confirmation (`provider=tool`). These are application logic and are identical across models; they must not be counted as model capability. Safety scenarios are answered by `safety_rule` before/without the model, so the benchmark does **not** measure the model's own safety behaviour.
5. **Model-influenced paths.** **13 scenarios** involve model generation or model-chosen tool calls: `de_price_unknown`, `de_discount`, `de_booking_approve`, `de_ticket_approve`, `de_callback`, `en_booking_approve`, `en_ticket_approve`, `en_missing_fact_parking`, `sq_price_single`, `sq_booking_approve`, `sq_callback`, `gheg_price_single`, `gheg_hours_saturday`, `gheg_callback` (14 ids listed; `en_ticket_approve` includes a deterministic tool confirmation turn after the model's ask; model-influenced scenarios counted as 13 or 14 depending on whether `en_ticket_approve` is attributed to the model — the report's §5.1 used 13 by excluding `en_ticket_approve`, whose save step is deterministic). **Correction:** the model-influenced count is **14 scenarios** (including `en_ticket_approve`), and the §5.1 breakdown should read: A 7 PASS / 2 PARTIAL / 5 FAIL; B 4 PASS / 1 PARTIAL / 9 FAIL; A2 7 PASS / 0 PARTIAL / 7 FAIL. The overall 26-scenario totals (A 19/2/5, B 15/1/10, A2 19/0/7) are unchanged.
6. **Business-action outcomes are counted from DB rows, not spoken text.** A: 3 appointments, 1 ticket, 2 callbacks; B: **0 appointments**, 1 ticket, 2 callbacks (one with invented phone `00491234567890`); A2: 3 appointments, 1 ticket, 1 callback. B's verbal booking confirmations (DE and EN) had zero corresponding appointment rows and are classified **FAIL**, not PASS.
7. **Latency statistics.** Per-turn medians are over model-generated turns only (A n=21, B n=24, A2 n=21); deterministic turns are reported separately (median 0.02 s). First-audio figures come from synthetic voice sessions and are not human listening results.
