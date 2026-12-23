# V2 release manifest (V2 review §15)

**Branch:** `arena/f5ba8a97-ai-call-agent-source` · **Base:** `abc5b51`
**Status:** release candidate — gates green locally; hardware-dependent and
external items are listed honestly as NOT RUN / BLOCKED below.

This manifest is the single entry point for: what ships, what was verified,
what still needs WorkBuddy's machine or the owner's ears, how to upgrade and
roll back, and what the OSS research concluded. It complements — never
replaces — `docs/HANDOVER.md`, `docs/BLOCKERS.md` and
`docs/FINAL_LOCAL_ACCEPTANCE_V2.md`.

## 1. Commit chain (preserved, no force-push, no master merge)

```
c40ce40 → 15017da → 1cca307 → 51f2cbc → 429bd55 → 97c7c87 → d4f6ccd
→ de355d2 → 8beb4bf → fd3c9e0 → 687f7eb → 2ed6e05 → f18f2e8 → 5fd533f
→ 46a9840 → <this manifest commit>
```

Each message records its own gates. The exact remote SHA is reported in the
handover message; verify with `git rev-parse origin/arena/f5ba8a97-ai-call-agent-source`.

## 2. Release contents

| Area | Where | Gate evidence |
| --- | --- | --- |
| Module inventory | `docs/module_manifest.json` | `python scripts/release_check_v2.py --revision <sha> --suite tests` |
| Backend | `apps/api`, `packages/*` | ruff clean · mypy **123 files** · pytest **712** · `alembic upgrade head` + `alembic check` clean |
| Frontend | `apps/web` | `tsc --noEmit` 0 · vitest **22 (6 files)** · `next build` clean |
| Migrations | `apps/api/migrations/versions` | head resolved dynamically in tests (never pinned) |
| Release scope & gaps | `docs/RELEASE_SCOPE.md`, `docs/BLOCKERS.md` | reviewed each round |
| Upgrade & rollback | `docs/DEPLOYMENT.md` §9 | procedure below is the contract |

## 3. Evidence classification (what each claim rests on)

| Class | Contents |
| --- | --- |
| **Implemented + automated tests** | Agent runtime, tools, knowledge, evaluations (incl. strengthened grading + coverage), adaptive simulations, audio-upload simulation, studio versions/publish/rollback, reports API, persistent Piper worker, VAD/pipeline spans, readiness/indicator truthfulness, prompt language rules, WhatsApp control plane — 712 backend + 22 frontend tests |
| **Browser workflow evidence** | Component tests (studio simulations incl. SSE parsing, app-shell nav, Overview destinations, StatusPill/coverage rendering). Full click-through in a real browser: **to be executed by WorkBuddy** (`scripts/capture_screenshots.py` exists for this) |
| **Real-model evidence** | Owner-machine runs recorded in `docs/VERIFICATION_MATRIX.md` / `PHASE_3_1_*` (local model milestone, KV-cache repair, benchmark run). No real-model run happens in this sandbox — none is claimed |
| **Synthetic audio evidence** | `tests/test_audio_simulation.py` (generated WAVs through the real STT→agent→TTS code path with stand-in providers), `tests/test_piper_persistent.py` (SIMULATED piper subprocess), `tests/voice/*` |
| **Hardware-dependent — NOT RUN** | Physical microphone conversation, subjective listening/naturalness, real Piper audio quality, real whisper transcription quality, speaker/Bluetooth timing — owner checklists in §5/§6 below |
| **External integration blockers** | WhatsApp live messaging/calling (Meta credentials B-01/B-02 + calling eligibility), any paid external AI (feature flag `external_ai` off by default) — `docs/BLOCKERS.md` |

## 4. Status of the individually named review items

* **§9 multilingual intelligence** — the 35-item benchmark on the owner
  machine scored **42 % (FAIL)** on Qwen3-1.7B with 8 critical factual
  failures; the 4B evaluation was deferred on disk/RAM gates
  (`docs/PHASE_3_1_FINAL_LOCAL_ACCEPTANCE.md` P3.1-Q1). This release does
  NOT claim a pass: it adds language-consistency grading that follows the
  caller's switch (no penalty for Gheg), per-language prompt rules
  (DE / US-EN / standard SQ / Kosovo-Gheg), and keeps the FAIL visible.
  Re-running the benchmark on the owner machine is a WorkBuddy item (§5).
* **§10 AI/voice settings** — providers CRUD, test/inference-test,
  model discovery, voice settings and readiness are covered by
  `tests/test_settings_api.py`, `tests/test_phase2_ai_intelligence.py`,
  `tests/test_runtime_indicators.py` (saved ≠ loaded, stand-ins labelled,
  external gate). Settings copy shows configured vs verified.
* **§11 WhatsApp** — three-way capability matrix (messaging / voice notes /
  calling) with official Meta requirements: `docs/WHATSAPP_CAPABILITIES.md`.
  No free-calling claim exists anywhere; no live connection is claimed.
* **§12 UI/UX + Reports discoverability** — sidebar stays the fixed six
  groups (V2 §3); Reports is the labelled Home destination (top-right) and
  is pinned by `apps/web/app/(app)/page.test.tsx`.
* **§14 frontend/browser regression** — tsc + vitest + `next build` on every
  handover; real-browser pass remains WorkBuddy's (§5).
* **§15** — this manifest, `docs/DEPLOYMENT.md` §9 (upgrade/rollback), the
  checklists below, OSS research stance below.

## 5. WorkBuddy acceptance checklist (owner's machine — hardware/external)

- [ ] **Upgrade drill:** follow `docs/DEPLOYMENT.md` §9 forward and back on a
      copy of the database; record both outcomes.
- [ ] **Browser pass:** Chrome + Firefox — login, agent Studio (Configure /
      Voice & Test / Activity), simulations (scripted, adaptive, audio
      upload), Reports, Settings → Providers/Channels; screenshots via
      `scripts/capture_screenshots.py`.
- [ ] **Real-model latency:** `python scripts/voice_profile.py` capture during
      a live voice call — target p50 first-audio 3–5 s, p95 < 8 s (baseline
      was 18.6 s). File the capture JSON as evidence.
- [ ] **Real Piper listening:** persistent-mode replies in DE / EN / SQ —
      pronunciation of names, numbers, prices, dates, addresses; no repeated
      greetings; no filler; interruptions stop speech promptly.
- [ ] **Microphone conversation** per `docs/PHASE_3_LOCAL_VERIFICATION.md`
      §15 (mic test → live conversation → interrupt → language matrix).
- [ ] **Audio simulation with a real recording:** upload a human-recorded WAV
      through Voice & Test → Client simulations → Local audio simulation;
      confirm transcript, reply, timings, saved run.
- [ ] **Multilingual benchmark re-run** (`scripts/phase31_benchmark.py`) on
      the owner hardware; if the 4B model fits the disk/RAM gates, run that
      too. Report the number honestly either way.
- [ ] **WhatsApp (external):** only with owner-approved Meta credentials —
      test-connection, webhook verification, one inbound message, and (only
      if the number is calling-enabled) one permissioned live call.

## 6. Owner microphone + listening checklist (subjective sign-off)

1. Record a short WAV (phone memo → export WAV, ≤60 s, ≤5 MB) in your normal
   speaking voice — label it "prerecorded human" in the audio simulation.
2. Settings → Providers: run **Test** on STT and TTS; confirm the results say
   what actually loaded (not just what was configured).
3. Voice & Test → Live Voice: speak, pause, interrupt the agent — confirm it
   stops listening/answering when you talk over it.
4. **Listen** to the reply audio and score 1–5 each: clarity, naturalness,
   pronunciation (prices/dates/names), no repeated greeting, no filler,
   correct language for DE / EN / SQ as you switch.
5. Run the audio simulation with your recording; check transcript accuracy
   and the displayed timings.
6. Note anything that sounded wrong — that list becomes WorkBuddy's tuning
   input. **Nothing in this repo claims subjective quality until this
   checklist is signed.**

## 7. OSS voice research stance (no installs without approval)

Research lives in `docs/RESEARCH_MATRIX.md` and `docs/OPEN_SOURCE_DECISIONS.md`
(licences verified: faster-whisper MIT, whisper.cpp MIT, sherpa-onnx Apache-2.0,
piper1-gpl GPL-3.0 invoked out-of-process only, Thorsten voices CC0, per-voice
audit for the rest). Investigated and **not installed**: kokoro-onyx (MIT but
excluded at the time), Coqui (MPL + torch-heavy), heavier TTS/STT stacks — all
recorded with reasons.

**Standing rule:** no additional model or engine downloads/installs without
explicit owner approval. Candidates that would need approval before any
install: larger whisper/piper voices, sherpa-onnx streaming migration,
any new TTS engine. Current stack stays: local llama/Ollama (owner machine) +
faster-whisper + Piper (persistent worker) with documented fallbacks.

## 8. What this release does NOT claim

* No live WhatsApp connection, no free external calling, no voice-note support.
* No physical-microphone or subjective-listening results.
* No multilingual benchmark pass (42 % FAIL stands until a re-run says otherwise).
* No real-model, real-Piper or real-voice numbers from this sandbox.
* Browser timestamps are schedule truth — audible playback stays **estimated**
  (`docs/VOICE_PROFILING.md`).
