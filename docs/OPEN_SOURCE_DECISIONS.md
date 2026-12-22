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
