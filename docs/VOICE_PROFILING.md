# Voice latency profiling (V2 §8)

Reproducible procedure for measuring and improving time-to-first-audio on the
owner's machine. **Targets:** median first audio 3–5 s, p95 < 8 s
(WorkBuddy's last measured baseline: **18.6 s**).

Server spans use `time.perf_counter()`; browser spans use `performance.now()`
on the same clock as their own events. The two clocks are never mixed: server
and client spans are reported side by side, never summed across the boundary.

**Measured vs estimated.** Every server span and every browser span is a real
timestamp of the thing it names — but the browser can only observe its OWN
timeline. `playback_audible_ms` is the browser's *scheduled* AudioContext
start: an **estimate** of when sound began, not a measurement of it. Physical
speaker output (DAC, OS mixer, Bluetooth latency, the room) is measured by
nothing in this system — see "What none of this measures" below.

## Span dictionary

| What you want to know | Key | Where it is measured | Where it shows up |
| --- | --- | --- | --- |
| Voice activity detection (first loud frame → speech start confirmed) | `onset_to_start_ms` | `EnergyVad` (vad.py) | recorder `speech_start` event |
| End-of-speech detection (silence run that closed the turn) | `end_of_turn_ms` | VAD config (`silence_ms`, default 650 ms) | `turn_metrics` |
| Detection span (first loud frame → utterance end) | `vad_onset_to_end_ms` | `EnergyVad._finish_utterance` | `turn_metrics` |
| STT processing | `stt_ms` | pipeline, around `hooks.transcribe` | `turn_metrics`, transcript event |
| Knowledge retrieval | `retrieval_ms` | `AgentSession.respond` | `turn_metrics` |
| Prompt construction | `prompt_ms` | `AgentSession.respond` | `turn_metrics` |
| Prompt token count | `usage_prompt_tokens` | provider usage chunk | `turn_metrics` |
| Model prompt evaluation + generation → first token | `ttft_ms` | pipeline, first `on_delta` | `turn_metrics` |
| Model generation (full) | `generation_ms` | `AgentSession.respond` | `turn_metrics` |
| Fact & safety validation (guard.feed + flush) | `validation_ms` | `TurnGuard` call sites | `turn_metrics` |
| Tool execution | `tool_ms`, `tool_<name>_ms` | tool loop | `turn_metrics` |
| TTS startup (first phrase queued → first chunk produced) | `tts_startup_ms` | pipeline `_speak` | `turn_metrics` |
| First generated audio (speech end → first chunk ready) | `first_audio_ms` | pipeline `_on_first_audio` | `turn_metrics` |
| Audio transmission (server write of the first frame) | `first_audio_send_ms` | pipeline `_speak` | final `turn_metrics` |
| First received audio (arrival → scheduled in the browser) | `playback_arrival_ms` | studio-voice `performance.now()` | echoed `playback_metrics`, metrics panel |
| Browser buffering ahead of playback | `playback_queue_ms` | AudioContext `startAt - now` | echoed `playback_metrics`, metrics panel |
| First audible playback (arrival → scheduled audible start) — **estimated** | `playback_audible_ms` | studio-voice timer at `startAt` | echoed `playback_started`, metrics panel |
| Whole turn (speech end → first audio ready) | `first_audio_ms` / `total_ms` | pipeline | `turn_metrics` |
| Interruption stop latency | `interrupt_ms`, `audio_stop_ms` | pipeline `interrupt()` | `interrupt_metrics` |

Distinct milestones, kept distinct on purpose: **ttft** (first token) →
**first generated audio** (first synthesized chunk) → **first transmitted**
(server write) → **first received audio** (browser arrival) → **first
scheduled playback** (AudioContext start chosen) → **estimated audible
playback** (the scheduled start fired). The last step is an estimate: a
browser timer proves the schedule was kept, not that a speaker moved air.

## What none of this measures

No span in this system observes physical sound. A browser timestamp is never
proof of what a listener heard: buffer hardware, OS audio paths, Bluetooth
and loudspeakers all sit outside the clock. **WorkBuddy's owner-machine
acceptance decides audible quality**: run a profile capture while listening
(or record the speaker output with a phone and compare against the span
timeline). Treat `playback_audible_ms` as schedule truth only.

## Procedure

1. Start the stack (`python scripts/dev.py` or the usual dev servers) with a
   local model configured in **AI Models** and Piper installed
   (**Settings → Providers**). Piper runs in **persistent mode by default**
   (warm synthesis 161–210 ms measured vs 2167–3739 ms legacy); roll back with
   `PIPER_TTS_MODE=legacy` if a machine misbehaves.
2. Open **Voice & Listen → studio voice**, choose the agent, press start, and
   speak 10–20 short natural turns (mixed languages if testing multilingual).
   Let each turn finish; do not barge in unless testing interruption.
3. After each turn the metrics panel shows the live spans. For a capture,
   read the in-memory session transcript:
   `GET /api/v1/voice/sessions/{session_id}/transcript` (Bearer session) —
   it contains every `first_audio` / `turn_metrics` / `playback_metrics` /
   `playback_started` recorder event.
4. Save the JSON (or just the array of `turn_metrics` payloads) to a file and
   run:

   ```bash
   python scripts/voice_profile.py captures/voice-run-01.json
   ```

   The script prints count / p50 / p95 / max per span, then a bottleneck
   ranking by p50. Compare runs before/after any change with the same script.

5. Record the environment with the numbers: CPU model, RAM, whether the
   screen is locked, browser + OS, Piper voice, model name and context size.
   Numbers without an environment note are not comparable.

## Interpreting the result (WorkBuddy checklist)

- `stt_ms` large → STT model size / `stt_device` (CPU int8 is the default);
- `retrieval_ms` large → too much knowledge in context, trim the base;
- `prompt_ms` large → prompt construction (facts + examples) grew — check the
  Agent Studio prompt preview token count (`usage_prompt_tokens`);
- `ttft_ms` large → model prompt evaluation: smaller model/context, prompt
  caching where the provider supports it (llama.cpp reuses prefix slots when
  the prompt prefix is stable — keep the system prompt order fixed);
- `tts_startup_ms` large in legacy mode → switch to persistent Piper
  (now the default); warm worker should be 161–210 ms;
- `end_of_turn_ms` large → the caller experiences dead air before the turn
  even starts: `VadConfig.silence_ms` (650 ms default) is the knob, lower it
  carefully (risk: cutting off slow speakers);
- `playback_queue_ms` large → the browser buffered a lot before playing —
  transport jitter or chunk sizes;
- `first_audio_ms` ≈ `ttft_ms + generation-to-first-sentence +
  tts_startup_ms` — the pipeline already streams sentences
  (`SentenceChunker`), so the first sentence should start synthesizing while
  the model keeps writing.

## Safe improvement levers (already implemented / available)

- **Persistent Piper worker** — default since this revision; one long-lived
  process per (voice, speed), idle-stopped after `piper_worker_idle_s`.
- **Sentence-level streaming** — `SentenceChunker` synthesizes each completed
  sentence while the model continues (`streaming_allowed` gates it).
- **Deterministic answers for verified facts** — price/hours questions never
  call the model at all (`answer_from_facts`); measure the win by comparing
  `total_ms` on fact vs non-fact turns.
- **Smaller relevant knowledge context** — retrieval `top_k=5` with score
  filtering; trim knowledge bases rather than growing the prompt.
- **Avoid unnecessary model calls** — the deterministic fact path and the
  tool-confirmation path already skip generation.
- **Interruption/cancellation** — barge-in cancels generation + synthesis in
  ≤ 350 ms (`interrupt_ms`), stale audio is dropped server- and client-side.

Rules that stay non-negotiable while optimizing: never stream unvalidated
factual claims (the guard runs before any consumer sees text), never fall
back to a simulated reply in voice, never buy a hosted service for speed.

## Speech runtime settings (V2.2 Phase B)

Deployment knobs for the local speech path. Every value below is a
**heuristic** tuned for CPU telephony on modest hardware — none of them is
an accuracy guarantee, and none is validated against real microphone input
in this repository (human mic/listening evidence stays NOT_RUN until
WorkBuddy measures it).

| Setting (Settings/.env) | Default | What it does |
| --- | --- | --- |
| `STT_BEAM_SIZE` | `5` | faster-whisper decoding beam (1 = greedy). Higher often helps non-native speech, costs latency. |
| `STT_CPU_THREADS` | `0` (library default) | CTranslate2 threads for Whisper. Raise on machines with spare cores; lower to leave headroom for the LLM. |
| `STT_WARMUP_ENABLED` | `true` | Optional preload of STT+TTS at session start so the first caller doesn't pay the model-load cost. |
| `STT_LOW_CONFIDENCE_THRESHOLD` | `0.55` | Transcript confidence (from `avg_logprob`, a heuristic — NOT a calibrated probability) below this triggers a localized clarification instead of driving the agent. Unknown confidence (`None`) never blocks. |
| `VAD_ENDPOINT_SILENCE_MS` | `1000` | End-of-turn silence for the energy VAD. Higher = fewer interruptions, slower turns. |
| `STT_ECHO_GUARD_ENABLED` | `true` | The same transcript twice in a row **or the assistant's own last reply returning through the mic** (speaker echo) gets a localized echo clarification instead of being executed again; the marker clears so the next identical utterance is heard once. Short affirmatives (≤ 4 normalized characters: "ja", "ok", "po"…) are exempt — legitimate repeats of tiny confirmations are never interrogated. |
| `STT_LOW_CONFIDENCE_THRESHOLD` | `0.55` | Gate on the **composite** STT confidence (Round-3-calibrated `avg_logprob` window × `no_speech_prob` × `compression_ratio` × repetition; language-mismatch scales the result by 0.75) — not the old `1 + avg_logprob/5`, which scored garbled SQ/Gheg output 0.80–0.876 and let it through. Below the threshold the pipeline asks a localized clarification before anything consequential runs. |

Behaviour the settings govern:

* **Hints are per-language.** German service names are appended to the
  decoding prompt for German sessions only — EN/SQ/Gheg hints carry the
  target-language vocabulary alone (V2.1 acceptance: German names in en/sq
  hints steered Whisper toward German spellings).
* **The session language is forced** into transcription; the prompt is a
  spelling hint, never a language switch.
* **Refused transcripts never reach the agent.** A `transcript_clarification`
  WS event (reason + confidence) plus a localized spoken repeat-request are
  emitted instead; the raw transcript is still shown in the UI.
* **Diagnostics.** `GET /api/v1/voice/readiness` carries the active runtime
  settings (`stt_runtime` item); every `transcript` event carries `confidence`
  and `stt_ms`.
* **No downloads.** Warm-up loads an already-installed model file only; a
  missing model fails exactly like the first transcription would.

## Honesty labels

- Panel numbers on a live call with a local model = **real-model evidence**.
- pytest voice tests (`tests/voice/`) = **mocked-model tests** (scripted hooks).
- No audio hardware in CI = **synthetic audio** only.
- Subjective naturalness = **owner listening only** (NOT_RUN until done).
