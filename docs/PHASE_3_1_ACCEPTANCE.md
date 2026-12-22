# Phase 3.1 Acceptance — quality, latency, fact-grounding, natural conversation

Status: implemented and locally verified 2026-12-22 (verify **341 tests** green,
`tsc` 0, `next build` 0). Latency/quality **targets are not claimed** — they are
measured on the owner's hardware by WorkBuddy with the metrics this phase added;
anything unmet is documented below with the exact bottleneck. This document is
the single acceptance procedure for Phase 3.1 (Phase 3.0 has its own §1–9 in
`PHASE_3_LOCAL_VERIFICATION.md`).

## 1. Merge problems fixed (commit `116bc17`)

1. **One shared knowledge path.** The voice path now uses the same DB-backed
   tenant-scoped retriever as the text path (`_build_retriever` +
   `DbRetriever(db, tenant_id, agent_id)`); the hardcoded empty retriever is gone.
   Knowledge changes affect the next retrieved call for both paths; deleting or
   deactivating content removes it from retrieval. Regression tests:
   `tests/test_phase31_voice_retrieval.py` (13) prove voice-side session config
   carries the knowledge bases and that text/voice build identical prompts.
2. **No silent first-installed-voice fallback.** `voice_language`, `voice_id`,
   `voice_style` are stored per agent (overlay), validated against installed
   voices × agent language × locale, and validated on the `/voice/stream-ticket`
   call; readiness reports per-language availability with the exact missing
   component and remedy (`VoiceNotReady.actionable`).
3. **Doc audit.** Removed `voice_ws/` (VoiceSession) and `voice_stream_http.py`
   (the removed HTTP endpoint), fixed stale cross-references (voice.py,
   Phase-1 checklist, docs README, VERIFICATION_MATRIX V-rows, HANDOVER
   verification steps), added the §15 conflicts addendum. The docs now describe
   **one** voice architecture (WorkBuddy's `app/voice/` + WS
   `/api/v1/voice/stream` with 60 s single-use tickets) and **one** acceptance
   procedure (this file + Phase 3 §1–9).

## 2. Latency investigation (commits `e568d75`, `c500e98` + warm-up)

### 2.1 Stage instrumentation (implemented, verified)

| Stage | Metric | Where it surfaces |
| --- | --- | --- |
| VAD speech end | `end_of_turn_ms` (silence window; frame-quantized 32 ms) | `turn_metrics` |
| STT wall time | `stt_ms` | `turn_metrics` |
| Retrieval | `retrieval_ms` | `turn_metrics` |
| Prompt build | `prompt_ms` | `turn_metrics` |
| Generation TTFT | `ttft_ms` | `turn_metrics` |
| Generation total | `generation_ms` | `turn_metrics` |
| Tools | `tool_ms` | `turn_metrics` |
| Prompt/completion tokens (estimated + actual API usage) | `usage_prompt_tokens`, `usage_completion_tokens` | `turn_metrics` |
| Full turn | `first_audio_ms`, `total_ms` | `turn_metrics` |
| First TTS phrase | `tts_startup_ms` | `turn_metrics` |
| Interruption | `interrupt_ms`, `interrupt_reason`, `audio_stop_ms` | `turn_metrics` + `interrupt_metrics` WS event |
| Client queue | `queue_ms` | `playback_metrics` WS event |

Every voice turn emits one `metrics.turn` line (JSON) on the API log; Prompt Lab
shows estimated/actual token diagnostics. **Prompt-eval vs generation split** is
not exposed by our SDK layer — it appears per request in the owner's
`llama-server` logs (`prompt_eval_time`); the acceptance procedure below says
how to read it.

### 2.2 Upstream evaluation (what we changed, what we deliberately did not)

* **llama.cpp prompt caching** — the system prompt is now a **stable prefix**:
  business facts, facts, style and compliance rules are part of the system
  message; the variable knowledge base lands on the current user message
  (`build_messages(turn_context=…)`). llama.cpp's server reuses the evaluated
  prefix per slot when it matches, so only the knowledge tail is re-evaluated
  each turn (verification = `prompt_eval` timing in the owner's server logs).
  Cross-request knowledge caching: none — retrieval is rebuilt per request,
  tenant-scoped; no conversation content is ever stored in a shared cache.
* **faster-whisper** — the model instance is cached per process (created once
  per session's engine, reused across turns; never reloaded per phrase).
* **Piper TTS — known structural cost, mitigated honestly:** the provider
  synthesizes per sentence via a subprocess (GPL licence isolation: no piper
  code inside the app venv — decision D-014 unchanged). Each phrase previously
  paid process + model load **inside the answer**; Phase 3.1 adds a **warm-up**
  at session start (one tiny synthesis + STT health trigger), so the cold cost
  is paid while the caller grants the microphone. Remaining options, in order of
  preference, all **pending a measurement on the owner's machine** (not
  implemented without one): (a) long-lived CLI process with a line protocol —
  needs a framing test against the installed `piper` binary; (b) third-party
  `piper-tts-server` as a separate local service (new dependency, licence
  audit); (c) in-process `PiperVoice` Python API — **rejected**: GPL code in the
  app venv contradicts the licence decision.
* **VAD/STT threading** — Silero ONNX runs in-process (no spawn); transcription
  runs in `asyncio.to_thread` with a bounded queue (no unbounded thread growth,
  no dropped-event flooding).
* **Queues** — bounded transcription queue, bounded audio chunk queue
  (`maxsize`), `anyio`/`asyncio` tasks cancelled on interruption; playback stop
  is awaited and timed (`audio_stop_ms`).

### 2.3 Targets — how they get measured (WorkBuddy, owner hardware)

Targets: median TTFA 3–5 s, p95 < 8 s, stop ≤ 500 ms. **Status: not claimed.**
Procedure: run `scripts/dev.py` Phase-2 API + web (native Windows, §16 of
`PHASE_3_LOCAL_VERIFICATION.md`), open the Voice Playground, run the benchmark
script in `docs/PHASE_3_1_BENCHMARK.md`, and for each turn collect the
`metrics.turn` log line. Report per-stage medians/p95 in the PR comment. If a
target is missed, name the stage from the same line (e.g. `tts_startup_ms` →
Piper spawn, `ttft_ms` → llama.cpp prompt eval) — never estimate.

## 3. Fact-grounding (commit `c500e98`)

* New `agents.business_facts` JSON (migration `p31a0bfacts01`): typed services
  (name/price/currency/notes), weekly opening hours, dated exceptions with a
  closed flag. Prices are strings end-to-end — never parsed, never rounded.
* Prompt section **“Business facts (authoritative)”** with hard rules: quote
  EXACTLY as written; never calculate/round/discount/invent; unknown → “I don't
  have that information for certain” + offer a callback; exception dates override
  weekly hours; never state an action was performed unless the tool reports it.
* Editable in Agent Studio → Overview → **Business facts** card (services rows,
  7-day hours, exception rows), saved through the normal agent PATCH — the owner
  never edits source. In prompt preview (draft and published) and in the voice
  session config (shared with text).
* No benchmark hard-code: a test asserts `prompt.py` contains no salon-specific
  content; the same layer serves any business shape.

## 4. Prompt optimization

* Compact style keeps: anti-loop, unknown→callback, interruption rules, short
  telephone answers — and (new) unexpected-question handling, memory of what the
  caller already said, calm objection handling. Both style variants tested.
* Tool selection: compliance/callback tools are always offered; other tools are
  only offered when the request's semantic query matches their description ≥
  0.2 (DE/EN synonym cues included) — fewer prompt tokens, same coverage.
* Token diagnostics: estimated (tiktoken) + actual API usage in Prompt Lab and
  `turn_metrics`.
* All owner instructions remain editable fields (custom prompt, playbook,
  objection handling, greeting, examples, business facts).

## 5. Model / voice selection

* Models: switchable per tenant in settings (provider key/URL/temperature/
  voice style), **no model name hard-coded as a limit** — any OpenAI-compatible
  endpoint or llama.cpp URL is accepted; readiness shows what is configured and
  whether it answers (`llama_health`).
* Voice Library (readiness section + voice select): installed voices with
  language, size, sample rate, dataset (from the voice sidecar JSON), per-voice
  licence pointer; unavailable languages listed with the exact remedy; no
  gender/emotion/speed/expressiveness claims are made (Piper voices do not
  carry them — showing them would be a fake control). Audio preview and
  listening tests are **owner-machine tasks** (no playback is simulated here).
* Lightweight neural voices (investigation result): piper1-gpl ships maintained
  DE/EN voices (e.g. `de_DE-thorsten`, `en_US-lessac` — check
  `docs/VOICES.md` of piper1-gpl for the current list and per-voice licence);
  an Albanian candidate (`sq_AL-edon-medium`) exists in the community list and
  is **pending an owner listening test**; **no Kosovo-Gheg neural voice exists**
  in the maintained lists — Gheg support is therefore an honesty-limited
  expectation (see benchmark doc), never a claim. No weights are downloaded
  automatically — the owner installs voices deliberately.

## 6. Natural conversation

Added to both prompt styles: unexpected questions answered briefly without
script restart; use what the caller already told you (never re-ask); objections
handled as acknowledge → fact → one clear next step. Existing: playbook-driven
sales flow with objection sections, follow-up memory via conversation history,
honest AI identification (disclosure once per session via `disclosures_played`),
callback offer on unknowns, interruption stops speech immediately.

## 7. Browser audio evaluation (AudioWorklet) — decision documented, not changed

The pipeline runs on `ScriptProcessorNode` (main thread, 2048-sample blocks,
16-bit PCM → Float32, `getUserMedia` with `echoCancellation`,
`noiseSuppression`, `autoGainControl`). Evaluation: it works on the owner's
browser (barge-in 0.54 s reported, no dropouts reported); `AudioWorklet` would
move rendering off the main thread but requires a separate module file, secure
context and a rewrite of the queueing logic — **replacing working code without
a measured reason is prohibited by the brief**, so the switch is deferred until
WorkBuddy records an actual glitch (dropouts under load, main-thread stalls).
Tested surface: permission denial shows a clear retryable message, device
selection enumerated, reconnect policy documented (tickets expire after 60 s →
new ticket; server restarts do not reuse stale tickets; cancelled turns emit
`interrupted` so no stale audio is played).

## 8. Hardware / operations constraints honoured

Windows, 16 GB RAM, CPU-only, ~10 GB free disk: model sizes are owner-chosen,
no torch/CUDA anywhere (ONNX Runtime + onnxruntime-silero only), no Pipecat,
no paid services, no cloud inference fallback, no automatic downloads, Docker
untouched, no public exposure (localhost binding, tickets on every connect).

## 9. Acceptance checklist (WorkBuddy executes on the owner machine)

1. `PATH=/tmp/uvboot/bin:$PATH UV_NATIVE_TLS=1 .venv/bin/python scripts/dev.py
   verify` → licence gate + lint + types + **341 tests** green (also run by CI).
2. `alembic upgrade head` (applies `p31a0bfacts01`), `alembic check` clean.
3. `apps/web: npx tsc --noEmit` and `npx next build` → 0 errors.
4. Create an agent → Overview → fill **Business facts** → save → Prompt Lab
   shows the exact section with verbatim prices; voice session preview matches
   the text prompt.
5. Set a voice for a language that has no installed voice → clear “not ready”
   message with remedy; no audio is produced in a foreign voice.
6. Run `docs/PHASE_3_1_BENCHMARK.md` (4 languages) in the playground and in
   the voice session; record `metrics.turn` medians/p95; report per the §2.3
   procedure — including misses.

## 10. Known limitations (unchanged honesty list)

* Latency targets pending measurement (§2.3); Piper per-phrase spawn still the
  main structural cost after warm-up.
* Prompt-eval vs generation split only in llama-server logs.
* Gheg: no neural voice, no standard written norm — comprehension expectation
  only, dialect claims prohibited.
* Multilingual quality from Phase 2 is **not accepted** until the §9.4 benchmark
  is re-run on the rebuilt prompt (BLOCKERS P3-Q1).
* Real-browser microphone capture (P3-V1) still not run in CI.
