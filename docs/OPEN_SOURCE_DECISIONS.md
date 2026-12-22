# Open-source decisions (AvenCall)

Due-diligence record for the owner-operated multilingual WhatsApp call-center build.
Companion to `docs/RESEARCH_MATRIX.md` (the full license/weights audit verified
2026-09-18). This file pins **exact revisions evaluated on 2026-12-21** and records
the **§3 primary-runtime decision** required by the master prompt.

Evidence rules used here: every revision below was read from the GitHub API or a
`codeload` tarball on 2026-12-21; licenses are the SPDX ids reported by the same
API. No entry is marked verified from memory alone. Repositories that could not be
found are recorded as NOT FOUND — never silently dropped.

---

## 1. Candidate table — pinned revisions

| Candidate | Pinned revision (evaluated 2026-12-21) | Latest release at pin | Code license | Weights license | Status in this build |
|---|---|---|---|---|---|
| `pipecat-ai/pipecat` | `7984f8cddecd3d3827050fea1739a82c0d9439dc` (main) | `v1.19.0` (2026-12-18) | BSD-2-Clause | n/a | **ADOPTED — primary runtime (see §3)** |
| `livekit/agents` | `14f22c9bf4e2d02a7d96141126df797816d893f5` (main) | `livekit-agents@1.9.6` (2026-12-18) | Apache-2.0 | turn-detector weights: proprietary "LiveKit Model License" (only inside LiveKit Agents) | **NOT ADOPTED — documented fallback** |
| `ggml-org/llama.cpp` | `50283ac0e2d0eb3ff3b7b12cbf24cb46ffad9abb` (master) | `v1.2.0` (2026-12-16) | MIT | weights evaluated separately per model | **PLANNED — local LLM server (Phase B)**; not yet installed |
| `SYSTRAN/faster-whisper` | `619594221564e7928c830db85773aa407a047dcc` (master) | `v1.2.1` (2025-10-31) | MIT | Whisper weights MIT | **PLANNED — baseline STT (Phase B)**; not yet installed |
| `ggml-org/whisper.cpp` | `c331e9ca30b539cb5104150cabd654b6d6cd011c` (master) | `v1.9.6` (2026-11-23) | MIT | Whisper weights MIT | OPTIONAL — CPU STT alternative, only if benchmarks justify |
| `snakers4/silero-vad` | `446da2ad95fc90d67a3b12e12ea3f5410b9b3ec4` (master) | `v6.3` (2026-11-23) | MIT | MIT | **PLANNED — default VAD (Phase B)** |
| `k2-fsa/sherpa-onnx` | `1ed6d36b168008f1b3b4433040dee72aa0cf73bc` (master) | `v2.0.4` (2026-12-09) | Apache-2.0 | **per-model — audit each** | OPTIONAL — true-streaming STT path |
| `hexgrad/kokoro` | `dfb907a02bba8152ca444717ca5d78747ccb4bec` (main) | no GitHub release recorded at pin | Apache-2.0 | see model card — audit per checkpoint | OPTIONAL — US-English TTS candidate; **not** a universal-language solution |
| `llafazani/kokoro-shqip` | **NOT FOUND** at `github.com/llafazani/kokoro-shqip` (2026-12-21, API `Not Found`) | — | reported Apache-2.0 in the brief | — | **BLOCKED — repository not found; audit impossible** |
| `FunAudioLLM/CosyVoice` | moved → **`QwenAudio/CosyVoice`** (API `Moved Permanently`, 2026-12-21) | see successor repo | Apache-2.0 | per model | OPTIONAL — Albanian synthesis/authorized-voice experiments (Phase D) |
| `nardi/cosyvoice3-albanian-llm` | **NOT FOUND** at the path given in the brief (2026-12-21, API `Not Found`) | — | — | — | **BLOCKED — repository not found; audit impossible** |

Also pinned for the transport decision:

| Component | Pinned revision | License | Note |
|---|---|---|---|
| LiveKit WhatsApp Connector (packaged) | no self-hosted repository exists under the `livekit` org (org repo listing + code search, 2026-12-21). Protocol stubs exist (`livekit/protocol` `livekit_connector_whatsapp.proto`, `livekit/python-sdks` `connector_whatsapp.pyi`, `livekit/agents-js` example connector) | stubs Apache-2.0 | **Cloud-hosted offering only** — confirms brief refs [S8-S9]; no free self-hosted connector |

Re-evaluate pins before any Phase B/C dependency is added; re-run the GitHub API
queries and update the table rather than trusting this snapshot.

---

## 2. Runtime evaluation (§3) — what was measured

The master prompt requires evaluating "a small real vertical prototype using
Pipecat's WhatsApp/WebRTC transport against adapting the existing LiveKit-oriented
scaffold", inspecting **outbound behavior explicitly**, and choosing **one** primary
conversation runtime (no two competing dialogue engines).

### 2.1 What exists in this repository today

* `apps/voice-worker/` is a **scaffold only**: `pyproject.toml` plus **6 Python
  files, all 0 bytes** (`find apps/voice-worker -name '*.py' -size 0` → 6 of 6).
  The benchmark harness already guards against calling that "implemented"
  (`benchmarks/run_benchmark.py`, size>0 check with a documented false-positive
  history).
* There is **zero** LiveKit agent code to adapt. "Adapting the existing
  LiveKit-oriented scaffold" therefore costs the same as starting from the empty
  scaffold: writing the pipeline either way.
* Optional extras declared but not installed: `livekit` (`livekit>=0.17`,
  `livekit-agents>=1.0`) and `audio` (`numpy`, `soundfile`, `onnxruntime`,
  `faster-whisper`).

### 2.2 Pipecat v1.19.0 — vertical prototype slice (offline, executed)

Installed `pipecat-ai[webrtc]==1.19.0` in an evaluation venv (not the project
venv) and ran `scripts/runtime_evaluation_smoke.py`:

```
/tmp/rt/pvenv/bin/python scripts/runtime_evaluation_smoke.py   # exit 0 — 10/10 checks
```

Evidence: `docs/evidence/runtime_evaluation_smoke.json`. Checks proven:

1. WhatsApp transport imports (`WhatsAppClient`, `WhatsAppApi`).
2. Meta webhook verification challenge handled (`hub.mode`/`hub.challenge`,
   returns the challenge integer).
3. Wrong verification token rejected (HMAC `compare_digest`).
4. Valid `X-Hub-Signature-256` accepted over the raw body.
5. Forged signature rejected (`Invalid webhook signature`).
6. Inbound connect-call webhook parses into the typed model
   (`event=connect`, `direction=inbound`, nested `session.sdp`/`sdp_type`).
7. SDP filter used before answering runs on the offer.
8. Inbound lifecycle methods present: `answer_call_to_whatsapp`,
   `reject_call_to_whatsapp`, `terminate_call_to_whatsapp`.
9. **Outbound initiation absent**: no `create`/`initiate`/`outbound`/`start_call`
   method exists on `WhatsAppApi` or `WhatsAppClient` — the transport answers,
   rejects and terminates calls that **come in to the business number**; it does
   not place calls. This confirms the brief's warning that an incoming-call
   example does not supply outbound support.
10. Call-state map and ICE defaults ready for Phase C to build on
    (`_ongoing_calls_map`, default STUN).

**Deliberately NOT claimed:** live ringing/answer/media, real webhooks, or
outbound calling. Those need a WhatsApp Business Account, a Meta app with
calling enabled, and a public HTTPS webhook endpoint — see
`docs/BLOCKER_LOG.md` (B-01, B-02).

### 2.3 LiveKit path — inspection results

* `livekit/agents@1.9.6`, Apache-2.0 — mature orchestration, but the packaged
  **WhatsApp Connector has no self-hosted repository**; protocol stubs exist only
  (see §1). Using WhatsApp through LiveKit means either LiveKit Cloud (paid,
  external — outside this build's budget rules) or writing the Meta↔LiveKit
  media bridge ourselves.
* LiveKit turn-detector **weights** are proprietary ("LiveKit Model License",
  usable only inside LiveKit Agents) — a standing license trap recorded in
  `docs/RESEARCH_MATRIX.md`.
* Browser voice through LiveKit additionally requires running LiveKit Server
  (Apache-2.0, self-hostable, no Redis needed single-node) — extra moving parts
  for a 1:1 browser test.

### 2.4 Decision

> **Primary conversation runtime: Pipecat (`pipecat-ai`, BSD-2-Clause), pinned
> `v1.19.0`.** LiveKit Agents remains the documented fallback only; no second
> dialogue engine is introduced.

Rationale against the prompt's criteria:

| Criterion | Pipecat | LiveKit Agents | Winner |
|---|---|---|---|
| Measured effort | WhatsApp webhook+WebRTC transport already in-tree; empty scaffold means no switching cost; outbound initiation still to be built (Phase C, on the same `/calls` endpoint) | Entire WhatsApp bridge to be built, or Cloud connector (paid/external) | **Pipecat** |
| Compatibility | `smallwebrtc` covers 1:1 browser voice with no SFU; provider layer (`packages/provider-sdk`) stays framework-free | Best-in-class plugins but coupled to LiveKit transport | Pipecat (tie on provider layer) |
| Licensing | BSD-2-Clause, no weight-license traps in the transport | Apache-2.0; proprietary turn-detector weights trap | **Pipecat** |
| End-to-end media behavior | WebRTC answer path + SDP filter + signature checks proven offline (§2.2) | Not runnable here without LiveKit Server + bridge | **Pipecat** |
| Budget | No external services required | Server free, but WhatsApp path needs Cloud or custom bridge | **Pipecat** |
| Channel coverage | One engine for WhatsApp **and** browser WebRTC | WhatsApp needs separate bridge → risk of a second media stack | **Pipecat** |

Revisit only if Phase C's real WhatsApp media work proves Pipecat's transport
insufficient; a swap costs one adapter in `apps/voice-worker/` (the provider
abstraction was kept framework-free for exactly this reason) and must be
recorded here as a decision change.

---

## 3. Standing license rules (from the audit)

* No noncommercial model weights may be used for commercial calls — every weights
  license is checked in `docs/RESEARCH_MATRIX.md` before a model is added.
* LiveKit turn-detector weights: never used outside LiveKit Agents (not adopted).
* TEN Framework: rejected (additional conditions hostile to multi-tenant use).
* Noncommercial/unknown-provenance Albanian synthesis candidates
  (`kokoro-shqip`, `cosyvoice3-albanian-llm`) stay **BLOCKED until their
  repositories are found and audited** — absence of a repo is never PASS.
* Model weights are never committed to the repository (gitignore `/models/`).

## 4. Local TTS — espeak-ng 1.52.0 (Phase B voice slice)

**Decision: ADOPTED as the Phase B text-to-speech engine, invoked only as an
unmodified out-of-process CLI.**

| Item | Value |
|---|---|
| Project | [espeak-ng/espeak-ng](https://github.com/espeak-ng/espeak-ng) |
| Version | **1.52.0** (release tag; source via codeload — release *assets* are unreachable from this environment) |
| Licence | **GPL-3.0-or-later** |
| Invocation | `subprocess.run([binary, "-v", voice, "-w", tmp, "--stdin"], …)` — fixed argv, no shell, stdin text |
| Voices verified | `de`, `sq` (Albanian), `en-us` against `espeak-ng --voices` for the installed build |
| Build | CMake (bundled `CMakeLists.txt`; the release tarball ships autotools sources **without** a generated `configure`, and autoconf is unavailable here). `-DUSE_AUDIO=NONE`, install prefix `~/.local`. |

**Why out-of-process matters (licence rationale).** GPL code linked *into* the
product would make the combined work a derivative work — the same class of risk
that put `piper1-gpl` and `kokoro-shqip` on the denylist. A separate OS
process, running an unmodified upstream binary, is the established pattern for
shipping GPL services alongside permissive code (the same reasoning by which
GPL Asterisk/Kamailio can front a permissive application). The product
repository contains **no espeak source or binary**; the integration is a
subprocess contract with aRIFF/WAVE output gate, and the UI labels the engine
`GPL-3.0-or-later (out-of-process CLI, unmodified)`.

**Rejected alternative.** `espeakng_loader` (PyPI, ctypes wrapper exposing the
GPL library for in-process loading) — in-process linkage is exactly the
derivative-work trap above.

**Honesty labels.** espeak-ng formant speech is **robotic by design**: quality
`experimental` in the API response, and the UI says so next to every play
button. Higher-quality voices need model weights; Hugging Face and GitHub
release-asset hosts are unreachable from this environment (B-11), so no
quality upgrade is claimed.

## 5. WebRTC stack — aiortc 1.18 (WhatsApp media)

**Decision: ADOPTED as the SDP offer/answer peer for Graph calling.**

| Item | Value |
|---|---|
| Project | [aiortc/aiortc](https://github.com/aiortc/aiortc) |
| Version | 1.18.0 (PyPI wheel; declared `aiortc>=1.14` in `apps/api/pyproject.toml`) |
| Licence | **BSD-3-Clause** (dependencies: pylibsrtp BSD, aioice BSD, PyAV BSD) |
| Role | One `RTCPeerConnection` per outbound call: generates the OPUS audio offer posted to `POST /calls`, applies Meta's SDP answer from the Call Connect webhook |
| Verified | `test_aiortc_offer_carries_an_opus_audio_line` — offer contains `v=0`, `m=audio`, `opus` |

Why not something else: the alternative would be hand-rolling SDP/ICE/DTLS —
rejected as the highest-risk code in the calling path. Pipecat's WebRTC
transport remains the conversation-runtime choice (§2.4) and will drive the
audio tracks on top of this peer connection once the voice worker attaches.

---

## 6. Phase 2 runtime & tool research (fetched 2026-12-21 via GitHub API)

**Decision: patterns only — no upstream source was copied and no upstream
dependency stack was added.** The Phase-2 implementation reuses this repo's
own provider abstraction (`packages/provider-sdk`) for both runtimes. The
research informed design (OpenAI-compatible discovery dialect, honest
health-vs-inference distinction, labelled simulations, draft/publish version
snapshots, correction workflows) and nothing else.

| Project | Licence (GitHub API `license`) | Stars (2026-12-21) | Role in research | Reused code/deps? |
|---|---|---|---|---|
| [ggml-org/llama.cpp](https://github.com/ggml-org/llama.cpp) | **MIT** | 140,123 | llama.cpp `llama-server` OpenAI-compatible endpoint contract (`/v1/models`, `/v1/chat/completions`) | No |
| [ollama/ollama](https://github.com/ollama/ollama) | **MIT** | 190,967 | Ollama API shapes (`/v1/models`, `/api/tags` enrichment: size/family/quantization) | No |
| [pipecat-ai/pipecat](https://github.com/pipecat-ai/pipecat) | **BSD-2-Clause** | 18,046 | Phase-3 voice runtime choice (unchanged; not touched in Phase 2) | No |
| [Mintplex-Labs/anything-llm](https://github.com/Mintplex-Labs/anything-llm) | **MIT** | 69,475 | UX patterns: per-workspace model selection, labelled "agent mode" vs chat | No |
| [open-webui/open-webui](https://github.com/open-webui/open-webui) | NOASSERTION (open-core/mixed) | 161,674 | Patterns only: model connection states, parameter UI. Licence NOT cleared for reuse — treat as read-for-ideas | No |
| [langgenius/dify](https://github.com/langgenius/dify) | NOASSERTION (mixed) | 163,476 | Patterns only: prompt-variant draft/publish and annotation workflows | No |
| [FlowiseAI/Flowise](https://github.com/FlowiseAI/Flowise) | NOASSERTION (mixed) | 55,625 | Patterns only: visual flow building (not adopted — out of Phase-2 scope) | No |
| [langfuse/langfuse](https://github.com/langfuse/langfuse) | NOASSERTION (mixed) | 38,891 | Patterns only: trace/provenance ideas for per-response technical details | No |

Notes:
* "NOASSERTION" is what the GitHub API reports for these repositories'
  detected licence; their LICENSE files are mixed/open-core. **No file from
  any NOASSERTION project was copied.** If a future phase wants to vendor
  anything from them, read their LICENSE first and record the result here.
* Model weight licences (Qwen, Llama, etc.) are tracked per-model in the
  in-app catalogue (`/providers/models/licence-audit`), not here — the
  platform never downloads weights, so no weight licence is accepted by
  installing this repo.
* Candidate models discussed for the owner machine (owner-changeable, nothing
  hard-coded): **Qwen3 1.7B** (default suggestion, ~1.1 GB Q4, multilingual
  incl. German + Albanian) and **Qwen3 4B** (~2.5 GB Q4) for stronger answers
  on 16 GB RAM CPU-only. Small multilingual alternatives (e.g. Llama-3.2-3B,
  Gemma-2-2B Q4) remain owner choices via any model id the runtime serves —
  model names are never permanent hard-coded limits.

---

## 7. Phase 3 voice research (fetched 2026-12-22 via GitHub API and PyPI JSON)

**Decision: a transport-agnostic in-repo voice pipeline on a WebSocket PCM transport,
not Pipecat.** `pipecat-ai` (1.19.0 on PyPI) is **not installed**. The documented
technical blockers on the owner machine (Intel i3-9100, 4 threads, 16 GB RAM, no GPU,
~10 GB free SSD, zero budget) are:

* `pipecat-ai` 1.19.0 requires `torch>=2.5` (the PyPI wheel alone is ~534 MB compressed,
  multi-GB unpacked), `onnxruntime`, `transformers`, `kokoro-onnx` and `websockets`.
  Torch + its CUDA/native payload does not fit the remaining SSD budget together with the
  existing venv (457 MB) and Next.js build, and the CPU wheel still adds ~2 GB.
* This repo's `scripts/licence_gate.py` rejects copyleft distributions in the app venv;
  Piper (`piper-tts` 1.9.2) is **GPL-3.0-or-later** and therefore stays out-of-process in
  an isolated venv (`C:/Users/panti/.local/piper/venv`), invoked through the existing
  `PiperTTS` provider. Adding `pipecat-ai` would not remove that obligation.
* The voice pipeline written for Phase 3 (`apps/api/app/voice/`) implements the same
  concepts Pipecat popularised — energy/adaptive VAD with pre-roll, streaming sentence
  segmentation, LLM token streaming with cancellation, TTS streaming, barge-in that
  invalidates the current utterance id, and stale-audio rejection — directly on the
  existing FastAPI/WebSocket stack. It is transport-agnostic (`VoicePipeline` takes
  `send_json`/`send_audio` callbacks and `VoiceHooks`), so a future Twilio/WhatsApp or
  Pipecat transport can reuse it without changing the conversation engine.
* **What would change this decision:** if the owner frees ~8–10 GB SSD and accepts the
  torch dependency, Pipecat's transport/serialiser ecosystem could replace the WebSocket
  transport layer; the `VoiceHooks` boundary (STT → AgentSession → TTS) was kept small
  specifically to allow that.

| Project | Licence (GitHub API) | Stars (2026-12-22) | Role / evaluation | Adopted? |
|---|---|---|---|---|
| [pipecat-ai/pipecat](https://github.com/pipecat-ai/pipecat) | BSD-2-Clause | 18,072 | Real-time voice agent framework; would bring torch/onnxruntime/transformers | No — technical blocker above; concepts reimplemented in-repo |
| [livekit/agents](https://github.com/livekit/agents) | Apache-2.0 | 15,977 | WebRTC agent framework; needs LiveKit server/SFU + heavy plugins | No — LiveKit transport is disabled (`LIVEKIT_ENABLED=false`), too heavy |
| [SYSTRAN/faster-whisper](https://github.com/SYSTRAN/faster-whisper) | MIT | 27,696 | CTranslate2 Whisper; CPU int8; `base` model 141 MB | **Yes** — installed 1.2.1, provider `faster-whisper`, DE/SQ/EN capable |
| [ggml-org/whisper.cpp](https://github.com/ggml-org/whisper.cpp) | MIT | 56,360 | C/C++ Whisper, very small binary, no Python deps | Evaluated; not needed — faster-whisper already installed and smaller to operate than building a second runtime |
| [snakers4/silero-vad](https://github.com/snakers4/silero-vad) | MIT | 10,955 | Neural VAD (torch/onnx); best accuracy | Not installed (torch blocker); an energy VAD with adaptive noise floor is used for now, Silero remains the upgrade path |
| [OHF-Voice/piper1-gpl](https://github.com/OHF-Voice/piper1-gpl) | GPL-3.0 | 6,708 | Fast local neural TTS (VITS, ONNX) | **Yes** — `piper-tts` 1.9.2 in isolated venv, out-of-process provider; voice `de_DE-thorsten-medium` (MIT weights, 63 MB) |
| [hexgrad/kokoro](https://github.com/hexgrad/kokoro) | Apache-2.0 | 10,961 | 82M-parameter TTS; Apache-2.0; `kokoro-onnx` exists | Not installed — needs new weights (hundreds of MB) and has limited Albanian coverage |
| [resemble-ai/chatterbox](https://github.com/resemble-ai/chatterbox) | MIT | 29,113 | Expressive TTS, but heavy (torch, ~GB) | No — too heavy for 16 GB CPU-only |
| [QwenLM/Qwen3-TTS](https://github.com/QwenLM/Qwen3-TTS) | Apache-2.0 | 15,351 | Strong multilingual TTS, but GPU-oriented/large | No — no GPU, disk budget |
| [k2-fsa/sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx) | Apache-2.0 | 16,792 | Lightweight ONNX STT/TTS/VAD runtime; Albanian Piper voices usable | Not installed — Piper already covers TTS; candidate for Silero VAD replacement without torch |
| [rhasspy/piper](https://github.com/rhasspy/piper) | MIT | 11,346 | Original Piper archive (weights source) | Weights source only |

**Voice licensing note:** Piper's *engine* is GPL-3.0-or-later and is used out-of-process
via CLI (no linking into the app). The `de_DE-thorsten-medium` weights are MIT. Running
Piper as a separate program is a deliberate boundary, not a claim that GPL obligations
disappear — if Piper were ever vendored or linked, the distribution would need GPL
compliance review.

**Language coverage honesty:** only `de_DE-thorsten-medium` is installed on the owner
machine. English and Albanian voices are **not installed**; the Voice tab shows them as
missing and the runtime never substitutes eSpeak. Albanian (`sq_AL-*`) voices exist in the
Piper voices repository and can be added as `.onnx` + `.onnx.json` files without code
changes, but they have **not** been listening-tested here.
### 7a. Upstream inventory — nine repositories (fetched 2026-12-22 via GitHub API + source)

All nine upstreams named by the owner were inspected (repository metadata via
the GitHub API, code/docs where locally fetchable — not README-only claims).
**No licence gate was bypassed anywhere; patterns were studied, code was not
vendored.** Repo-level SPDX is reported as GitHub reports it; every dependency
that actually ships in this repo is still re-checked by the licence gate.

| Upstream | Licence (repo) | Stars / last push | Maintenance | Fit for this platform |
|---|---|---|---|---|
| `pipecat-ai/pipecat` | BSD-2-Clause | 18.1k / 2026-12-22 | Very active | Full voice-agent framework (transport+pipeline+metrics). **Evaluated §7a — not adopted as a dependency.** |
| `livekit/agents` | Apache-2.0 | 16.0k / 2026-12-22 | Very active | Framework built around LiveKit's SFU/media server; the server component is an extra runtime this platform does not run (existing `LIVEKIT_ENABLED=false` transport stays dormant). |
| `SYSTRAN/faster-whisper` | MIT | 27.7k / 2026-12-21 | Very active | **Already integrated** as `FasterWhisperSTT` (CTranslate2, CPU int8). Owner machine runs `base int8`. |
| `ggml-org/whisper.cpp` | MIT | 56.4k / 2026-12-11 | Very active | Alternative local STT engine (own model format `.ggml`). Not integrated — faster-whisper already covers CPU STT; adding a second engine doubles the model-dir surface (§13). |
| `snakers4/silero-vad` | MIT (code **and** weights) | 11.0k / 2026-11-26 | Active | **Already integrated** as `SileroVAD` (ONNX, no torch). Falls back to the labelled `energy-vad` heuristic when `models/silero_vad.onnx` is absent — the sandbox tests run the heuristic and say so. |
| `OHF-Voice/piper1-gpl` | **GPL-3.0** | 6.7k / 2026-12-21 | Active | **Already integrated** as `PiperTTS`, strictly out-of-process (subprocess; never imported/linked — D-014). Owner machine runs `piper.exe` from an isolated venv; the licence gate passes only in that isolation. GPL obligations for the *distribution* remain a shipping-time decision — isolation is not a blanket answer. |
| `hexgrad/kokoro` | Apache-2.0 | 11.0k / **2025-08-06** | Stale-ish (~16 months) | Attractive quality/size (82M) but ships via its own runtime + weight licences; no pip-less CPU path in this repo's constraints. **Rejected for now**: would add a heavy dependency (§13) and the maintenance signal is weak. |
| `resemble-ai/chatterbox` | MIT (repo) | 29.1k / 2026-11-04 | Active | PyTorch-based (GPU-leaning) TTS; MIT repo licence does not cover the bundled voice assets individually. **Rejected for now**: torch is exactly the heavyweight dependency the owner told us not to take on without justification (§13). |
| `QwenLM/Qwen3-TTS` | Apache-2.0 | 15.4k / **2026-03-17** | Low activity (~9 months) | Quality candidate, but inference needs its own (large) runtime stack and the project shows little maintenance traffic. **Rejected for now** on the same §13 grounds; revisit if CPU serving becomes first-class. |

### 7b. Pipecat evaluation (contract §6 — "evaluate, choose one primary orchestration")

**Decision: the platform's own orchestration on the provider SDK is the one
primary voice architecture; Pipecat is not added as a dependency.** Reasons,
all verifiable in this diff:

1. **The contracts already exist here.** `provider-sdk` ships the exact
   interfaces a pipeline needs — `VADProvider.process_frame`,
   `STTProvider.transcribe_segment` (chunked) / `.stream`,
   `TTSProvider.synthesize_stream`, `TurnDetector` — with the lazy-optional
   local adapters (faster-whisper, Silero, Piper, plus labelled stand-ins)
   already licence-audited (ADR-008). Pipecat would re-implement the provider
   layer we already run.
2. **Dependency mass.** Pipecat pulls its own transport/service stack; the
   owner's §13 rule is "lightweight dependencies, no duplicate runtimes". The
   integration is ~1.1k lines of orchestration (`app/voice/`) with zero new
   third-party packages — measured, not assumed.
3. **Native Windows first.** The pipeline runs inside the existing API
   process; no extra services to install next to llama.cpp + faster-whisper +
   Piper. Pipecat's deployment story assumes Python services we would have to
   supervise separately.
4. **What we took from the evaluation:** Pipecat's *shape* — VAD-segmented
   turns, barge-in, incremental sentence synthesis, per-stage latency metrics
   — is mirrored in `app/voice/pipeline.py` + `sentences.py` (state machine,
   metrics, barge-in, incremental synthesis), so if the project later adopts
   Pipecat, the provider
   adapters and the Wire protocol map over directly.
5. **WorkBuddy overlap:** WorkBuddy's local (unpushed) work covers the same
   ground — VAD, sentence chunking, session tickets, WebSocket pipeline. Per
   the owner's instruction this phase builds **one shared architecture**: their
   pieces should be reconciled onto `app/voice/` (session states, `start`
   ticket, chunker, provider contracts) rather than merged as a second
   pipeline. Nothing of theirs was overwritten or discarded — their pushed
   commits (docs, manifests, voice-state fix) are all in this branch.

**Licence position unchanged:** Piper stays GPL-3.0 out-of-process with the
per-voice audit; Silero MIT (code+weights); faster-whisper MIT; pipecat
BSD-2 / livekit Apache-2 studied but not shipped, so no obligations accrue
from them.

## 8. Phase 3.1 upstream latency evaluation (2026-12-22)

* **llama.cpp server** — prompt-prefix reuse per slot is leveraged by making
  the system prompt a stable prefix (variable knowledge on the user message).
  No fork, no dependency. Prompt-eval vs generation split is read from the
  owner's `llama-server` logs; never duplicated or estimated in our SDK.
* **Piper (piper1-gpl, GPL-3.0)** — stays a subprocess (decision D-014).
  Phase 3.1 adds session-start warm-up so process+model load happens before
  the first turn. Options evaluated and **not implemented without a
  measurement**: long-lived CLI process with a line protocol (needs a framing
  test against the installed binary), third-party `piper-tts-server` (new
  dependency + licence audit), in-process `PiperVoice` Python API (**rejected
  — GPL code inside the app venv**).
* **faster-whisper (MIT)** — one model instance per process (created at
  session warm-up, reused across turns; never reloaded per phrase).
* **Silero VAD via onnxruntime-silero (MIT)** — in-process, no spawn; still
  unverified by us (BLOCKERS P3-D2); no change.