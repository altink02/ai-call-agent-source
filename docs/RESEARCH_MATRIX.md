# RESEARCH_MATRIX.md

> Open-source due-diligence for a **self-hosted, multi-tenant, German-first (DE / SQ / EN)
> AI call-agent platform that will be sold commercially**.
> Verified **2026-09-18** against GitHub LICENSE files, HuggingFace model cards and official docs.
> `UNVERIFIED` = could not confirm from a primary source. Never select a library on stars alone.

Decision vocabulary: **USE** (ship it) · **OPTIONAL** (available, not default) · **DEV-ONLY** (research/dev only, blocked in commercial mode) · **REJECT**.

---

## 1. Realtime voice / agent orchestration

| Project | Status | Code license | Weights license | Comm. use | Strengths | Weaknesses | Compute | Streaming | Latency | Integration effort | Decision |
|---|---|---|---|---|---|---|---|---|---|---|---|
| **LiveKit Agents** | Active (1.6.x, Jun 2026) | Apache-2.0 | n/a | Yes | Best-in-class realtime orchestration; 70+ plugins; process-pool worker isolation; built-in turn detector, noise cancellation, telephony via LiveKit SIP | Python-centric; coupled to LiveKit transport | 1 vCPU / agent + model hosts | Native WebRTC | sub-300 ms achievable | Low | **USE — primary runtime** |
| **Pipecat** | Active | **BSD-2-Clause** | n/a | Yes | Transport-agnostic; frame-level pipeline control; largest provider catalogue; SmartTurn (BSD-2) end-of-turn model | Docs churn; telephony via third parties | as above | Native | sub-300 ms | Low | **USE — documented alternative + SmartTurn used for turn detection** |
| **TEN Framework** | Active (Agora) | Apache-2.0 **+ additional conditions** | n/a | **Conditional** | Fast cross-language runtime, good VAD ecosystem | ⚠️ Additional conditions forbid deployment that competes with Agora **or that enables any third party to develop or deploy Applications** — hostile to a multi-tenant SaaS | Moderate | Native | Low | Medium | **REJECT** |
| **Bolna** | Active (v0.10.x) | MIT | n/a | Yes | Full orchestration incl. call scheduling, LID | Twilio/Plivo-centric; smaller community | Moderate | Yes | Moderate | Medium | **OPTIONAL** |
| **Vocode** | **Unmaintained** (last release Aug 2024) | MIT | n/a | Yes | Historical reference only | Superseded by LiveKit Agents / Pipecat | — | — | — | — | **REJECT** |

**Conclusion:** LiveKit Agents is the primary voice-agent session runtime; Pipecat is the documented fallback and is *also* used as the source of the BSD-2 `SmartTurn` semantic end-of-turn model. We do **not** combine two orchestration frameworks — the provider layer (`packages/provider-sdk`) keeps business logic framework-free so a swap is a single adapter.

---

## 2. Telephony / realtime media

| Project | License | Comm. SaaS | On-prem redistribution | Note | Decision |
|---|---|---|---|---|---|
| **LiveKit Server** | Apache-2.0 | Yes | Yes | SFU + signalling. **Redis is only required for multi-node/distributed mode.** | **USE** |
| **LiveKit SIP** | Apache-2.0 | Yes | Yes | SIP↔WebRTC bridge (built on PJSIP internally — we consume it indirectly, which is fine) | **USE** |
| **FreeSWITCH** | MPL-1.1 | Yes | Yes (file-level copyleft) | Best license posture of the classic softswitches; only if a B2BUA is needed | **OPTIONAL** |
| **Asterisk** | GPLv2 (+ linking exceptions) | Yes | ⚠️ copyleft on distribution | Safe as unmodified out-of-process service | **OPTIONAL** |
| **Kamailio** | GPLv2+ | Yes | ⚠️ copyleft | SIP proxy/registrar/LB | **OPTIONAL** |
| **PJSIP** | GPLv2 **or** commercial dual | only if not distributed | ⚠️ | Direct embedding in proprietary code needs the paid license. We only use it via LiveKit SIP. | **OPTIONAL (indirect only)** |
| **baresip** | BSD-3-Clause | Yes | Yes | Lightweight SIP UA | **OPTIONAL** |
| **coturn** | BSD-3-Clause | Yes | Yes | TURN/STUN for hostile NAT | **USE** |
| **SIPp** | GPLv2 | Yes (internal testing) | ⚠️ | Load/conformance testing. **Never shipped.** | **USE — test-only** |

---

## 3. Speech-to-text

| Engine / model | Code license | Weights license | Comm. | DE | SQ | Streaming | CPU/GPU | TTFP | Decision |
|---|---|---|---|---|---|---|---|---|---|
| **faster-whisper** | MIT | Whisper weights **MIT** | Yes | Good | Poor–fair | chunked (pseudo) | CPU ok (small/medium), GPU preferred | 300–800 ms | **USE — baseline** |
| **whisper.cpp** | MIT | MIT | Yes | Good | Poor–fair | Yes | CPU-first GGML, strong on CPU | 0.5–1 s | **USE — CPU-only tier** |
| **sherpa-onnx** | Apache-2.0 (runtime) | **per-model — audit each** | Yes* | Yes (zipformer/paraformer) | no first-party SQ model found | **True streaming** | CPU excellent (ONNX) | <200 ms | **USE — streaming path** |
| **NVIDIA Parakeet-TDT-0.6B-v3** | CC-BY-4.0 | CC-BY-4.0 | Yes | Yes | **No** | chunked | GPU preferred | very low | **USE for DE, REJECT for SQ** |
| **Whisper large-v3-turbo** | MIT | MIT | Yes | Yes | weak | chunked | GPU 6–10 GB | 200–400 ms | **USE — GPU tier** |

**Albanian STT reality:** no high-quality open Albanian streaming ASR exists. Whisper large-v3-turbo is the only broadly usable path; expect high WER. The documented improvement path is fine-tuning Whisper on Mozilla Common Voice `sq` + Gheg `aln` (**CC0** ⇒ commercial derivative models permitted). **Not executed** in this build (needs GPU + data pipeline).

---

## 4. VAD / turn detection

| Project | License | Comm. | Note | Decision |
|---|---|---|---|---|
| **Silero VAD** | **MIT** (code + weights) | Yes | Industry default, ONNX, ~1 MB, <1 ms/frame on CPU | **USE — default frame-level VAD** |
| **Pipecat SmartTurn** | **BSD-2-Clause** | Yes | Weights + training script released. Semantic end-of-turn. | **USE — semantic EOU layer** |
| **LiveKit turn-detector** | plugin Apache-2.0, **weights under proprietary "LIVEKIT MODEL LICENSE"** | **Conditional** | Weights may only be used **together with LiveKit Agents**; standalone use or use with any other framework prohibited; outputs may not train non-LiveKit models. | **DEV-ONLY / USE only inside LiveKit Agents** |
| **TEN VAD** | Apache-2.0 + additional conditions | Conditional | Same Agora clauses as TEN Framework | **REJECT** |
| **WebRTC VAD** | BSD-3-Clause | Yes | Legacy, poor in noise | **OPTIONAL** |

⚠️ **Trap flagged:** LiveKit turn-detector is the most commonly overlooked weight-license trap in this stack — permissive-looking repo, proprietary weight terms. We therefore default to **Silero VAD + SmartTurn**, both fully permissive.

### Layered end-of-turn design (implemented)
1. **Frame-level VAD** — Silero, 32 ms frames.
2. **Pause timing** — adaptive, learned from the caller's own speech rate (never a fixed 2 s).
3. **Semantic EOU** — SmartTurn-style model over the partial transcript (pluggable; falls back to a heuristic scorer when the model is absent).
4. **Contextual override** — a trailing "und…"/"also…"/"wait" or an unfinished clause suppresses end-of-turn; a terminal question mark or imperative accelerates it.

---

## 5. Text-to-speech

| Model | Code license | **Weights license** | Differ? | Comm. | DE | SQ | Note | Decision |
|---|---|---|---|---|---|---|---|---|
| **Chatterbox / Multilingual / Turbo** | MIT | **MIT** | No | Yes | **Yes** (23 langs) | No | 500M multilingual / 350M Turbo (1-step decoder, lowest latency). Built-in **PerTh watermark** — a disclosure obligation in practice. | **USE — DE/EN** |
| **Piper — `rhasspy/piper`** (legacy) | MIT | per-voice | — | Yes | Yes | Yes | Frozen/superseded but MIT | OPTIONAL (legacy) |
| **Piper — `OHF-Voice/piper1-gpl`** (current) | **GPL-3.0** | per-voice | **Yes** | Conditional | Yes | Yes | v1.3.0 | **USE with GPL hygiene** (see below) |
| **F5-TTS** | MIT | **CC-BY-NC-4.0** | **YES** | **No** | weak | No | NC weights trained on Emilia | **REJECT** |
| **OpenVoice v1/v2** | MIT | MIT | No | Yes | weak | No | Tone-colour cloning; below current SOTA | OPTIONAL |
| **Kokoro-82M** | Apache-2.0 | Apache-2.0 | No | Yes | **No** | **No** | 82M, extremely fast — but language set is EN/ES/FR/HI/IT/JA/PT/ZH only | **REJECT for DE/SQ** |
| **MMS-TTS `sqi` / `deu`** | (Meta) | **CC-BY-NC-4.0** | — | **No** | Yes | Yes | Confirmed non-commercial on the model card | **REJECT** |
| **XTTS-v2 (Coqui)** | Coqui CPML | CPML | — | **No** | Yes | Yes | Non-commercial | **REJECT** |
| **Thorsten-Voice (DE)** | CC0 | CC0 | No | Yes | Yes (high quality) | No | Runs through Piper/sherpa-onnx | **USE — DE** |

### Piper GPL-3.0 — exact distribution implications (this drives real code)

- `rhasspy/piper` = **MIT** (legacy). `OHF-Voice/piper1-gpl` = **GPL-3.0** (verified `COPYING` is unmodified GPLv3).
- **SaaS (we host, users access over the network):** GPL-3.0 is *not* AGPL — network use alone triggers no source-disclosure duty. Running Piper as a **separate process** (CLI or HTTP) and talking over a socket is the standard aggregation boundary and is **safe**.
- **On-prem / appliance distribution (we ship a binary or Docker image):** GPL-3.0 **does** trigger — we must convey corresponding source of Piper, license the combined work GPL-3.0 *if we link `libpiper` into proprietary code*, and provide Installation Information.
- **Safe pattern adopted in this codebase:** Piper is only ever invoked **out-of-process** through `PiperHTTPTTS` / subprocess adapters in `apps/voice-worker/providers/tts/`. We never import or link `libpiper`/`piper-jni`. For on-prem shipping the recommended path is running the **same `.onnx` voices through sherpa-onnx (Apache-2.0)** — the voice weights are independent of the engine.
- **Voice weights:** Piper imposes no additional restriction itself, but each voice inherits restrictions from its training data ⇒ **per-voice audit required**. Only Thorsten-Voice (CC0) is confirmed clean here. `sq_AL` voices exist under `rhasspy/piper-voices/sq/` (e.g. `sq_AL-edon-medium`) and are mirrored for sherpa-onnx.

**Albanian TTS decision:** Piper `sq_AL` voices driven by **sherpa-onnx (Apache-2.0)**. MMS-TTS `sqi` and XTTS-v2 are **non-commercial — never shipped**. Higher quality path = fine-tune a permissive VITS/Piper base on CC0 Common Voice `sq` + `aln`.

---

## 6. Local LLM inference

| Engine | License | Comm. | Note | Decision |
|---|---|---|---|---|
| **llama.cpp** | MIT | Yes | Best CPU-only + GGUF quantisation; runs in 8 GB RAM | **USE — CPU tier** |
| **Ollama** | MIT | Yes | Wraps llama.cpp, easy ops; weaker multi-tenant isolation | **USE — convenience** |
| **vLLM** | Apache-2.0 | Yes | Best GPU throughput; realistically needs 12 GB+ VRAM | **USE — GPU tier** |
| **SGLang** | Apache-2.0 | Yes | Competitive with vLLM, strong structured output | OPTIONAL |

### Model licences

| Family | License | Comm. | Conditions / risks |
|---|---|---|---|
| **Qwen3** (0.6B–235B-A22B) | **Apache-2.0** | Yes | Cleanest licence. **Default choice.** |
| **Qwen2.5** | Apache-2.0 **except 3B and 72B** (Qwen Research Licence = non-commercial) | Mostly | Per-repo check mandatory |
| **Llama 3.3** | Llama 3.3 Community Licence | Yes if <700M MAU | Requires "Built with Llama" display, a Notice file, derivative names beginning with "Llama", Meta AUP compliance; California law, exclusive CA jurisdiction |
| **Gemma 2/3** | Google Gemma Terms (not OSI) | Yes | ⚠️ Google **reserves the right to restrict usage remotely**; Prohibited Use Policy applies. Avoid as a core dependency of a sold product. |
| **Mistral 7B / Nemo / Small 3.x** | Apache-2.0 | Yes | Clean. (Large/Codestral/Pixtral = Mistral Research Licence, non-commercial.) |
| **Phi-3/3.5/4** | MIT | Yes | Clean; multilingual quality below Qwen |
| **TinyLlama-1.1B** | Apache-2.0 | Yes | Weak German; last-resort fallback only |

**Selected defaults**
- **CPU-only / 8 GB RAM:** `qwen3:0.6b` and `qwen3:1.7b` Q4_K_M via llama.cpp — Apache-2.0. (`qwen3:4b` Q4 ≈ 3 GB if RAM allows.)
- **12–16 GB GPU:** `Qwen3-8B` (AWQ/GPTQ) via vLLM — Apache-2.0, strong DE/EN, acceptable SQ. `Qwen3-14B-AWQ` if 16 GB with modest context.
- We deliberately **avoid Llama and Gemma as shipped defaults** (contractual surface area for a product we intend to sell). They remain installable as customer-supplied components with notices handled by the customer.

---

## 7. Storage / RAG

| Component | License | Comm. | Note | Decision |
|---|---|---|---|---|
| **PostgreSQL** | PostgreSQL Licence (BSD-like) | Yes | RLS / schema-per-tenant isolation | **USE** |
| **pgvector** | PostgreSQL Licence | Yes | Simplest ops; good to ~10–50 M vectors | **USE — default** |
| **Qdrant** | Apache-2.0 | Yes | Better filtered ANN + payload indexing; scale-out | **OPTIONAL** |
| **BGE-M3** | **MIT** | Yes | 100+ languages incl. German + Albanian, 8192 ctx, 1024-dim, dense+sparse+ColBERT | **USE** |
| **multilingual-e5** | MIT | Yes | Solid alternative, 512 ctx | OPTIONAL |
| **jina-embeddings-v3** | **CC-BY-NC-4.0** | **No** | Self-host requires a paid licence | **REJECT** |
| **bge-reranker-v2-m3** | Apache-2.0 | Yes | Multilingual cross-encoder reranker | **USE** |

**RAG stack:** PostgreSQL + pgvector + BGE-M3 + bge-reranker-v2-m3 — entirely permissive, covers German and Albanian.

---

## 8. Observability / evaluation

| Tool | License | Comm. self-host | Note | Decision |
|---|---|---|---|---|
| **OpenTelemetry** | Apache-2.0 | Yes | Vendor-neutral traces/metrics | **USE** |
| **Langfuse** | **MIT core, `ee/` under a separate commercial licence** | Yes (MIT core) | ⚠️ Open-core: EE features (RBAC, SSO, some evals) need a licence key. Audit before enabling. | **USE — core only** |
| **Promptfoo** | MIT | Yes | LLM/agent eval harness; regression tests on DE/SQ prompts | **USE** |
| **Pipecat STT benchmark** | BSD-2-Clause | Yes | Harness for DE/SQ WER baselines | OPTIONAL |
| **SIPp** | GPLv2 | test-only | SIP load/conformance | **USE — test-only** |
| **Locust** | MIT | Yes | Load testing | **USE** |
| **k6** | **AGPL-3.0** | Yes (internal) | ⚠️ Fine to run as a separate tool; do not embed/link into the product or expose a modified k6 over a network to third parties | OPTIONAL |

---

## 9. Albanian datasets

| Dataset | License | Comm. derivative models | Note |
|---|---|---|---|
| **Common Voice Scripted — Albanian (`sq`)** | **CC0-1.0** | **Yes** | Large, scripted read speech |
| **Common Voice Spontaneous — Gheg (`aln`)** | **CC0-1.0** | **Yes** | v5.0 (2026-09-17): **10.86 h total / 10.49 h validated / 1,654 clips / 14 speakers**. Very small; non-standard orthography (‹Ε› for ë, ‹C› for ç, ‹gh›, ‹hj›). |
| Common Voice terms (all) | CC0-1.0 + usage terms | Yes | **Forbidden:** speaker identification attempts; re-hosting/re-sharing the corpus. Training and shipping *models* is permitted. |
| **MMS-TTS `sqi`** | CC-BY-NC-4.0 | **No** | Confirmed non-commercial |

**Implication:** Albanian quality is bounded by ~10.9 h Gheg + scripted `sq`. Commercial use is legally clean (CC0) but real quality requires data collection + fine-tuning. **Do not** shortcut with MMS or XTTS.

---

## 10. Valkey vs Redis (for LiveKit)

| Question | Answer |
|---|---|
| Does LiveKit Server need Redis? | **Only in distributed/multi-node mode** ("Redis is required as shared data store and message bus"). A **single-node deployment requires none.** |
| Is Valkey a drop-in replacement? | **Yes.** Linux Foundation fork of Redis 7.2.4; ships `redis-server`/`redis-cli` symlinks, same RESP protocol. LiveKit's usage is plain RESP. |
| Licences | **Valkey: BSD-3-Clause** (clean). **Redis: RSALv2/SSPLv1** since Mar 2024 (non-OSI); Redis 8 adds AGPLv3. |
| Decision | **Valkey**, and only when going multi-node. Single-node dev/local needs no cache at all. |

---

## 11. Top commercial-licence risks (and the mitigation baked into this repo)

1. **LiveKit turn-detector weights** — Apache-2.0 repo, proprietary weights usable **only inside LiveKit Agents**. → Default to **Silero VAD + Pipecat SmartTurn (BSD-2)**; LiveKit turn-detector is opt-in and flagged in the UI.
2. **Piper GPL-3.0 on-prem distribution** — → out-of-process only, never link; sherpa-onnx alternative documented; `COMMERCIAL_MODE` warns.
3. **TEN Framework / TEN VAD additional conditions** — → **not shipped at all**.
4. **Non-commercial weights behind permissive code** (F5-TTS, MMS-TTS `sqi`/`deu`, jina-v3, XTTS-v2) — → model registry carries `commercial_allowed`; CI test fails if a production-configured model has `commercial_allowed=false`.
5. **Llama 3.3 / Gemma terms creep** — → shipped defaults are **Qwen3 (Apache-2.0)** and **Mistral Small/7B (Apache-2.0)**; Llama/Gemma are customer-installed options.

*Secondary:* Asterisk/Kamailio/PJSIP/SIPp are copyleft (fine as unmodified out-of-process services); Langfuse `ee/` is not MIT; k6 is AGPL-3.0; Piper voice weights need per-voice provenance.

**Clean, ship-ready core:** LiveKit Server/SIP (Apache-2.0) · LiveKit Agents (Apache-2.0) · Pipecat (BSD-2) · faster-whisper / whisper.cpp (MIT) · Whisper weights (MIT) · sherpa-onnx (Apache-2.0) · Silero VAD (MIT) · SmartTurn (BSD-2) · Chatterbox (MIT code + weights) · PostgreSQL / pgvector (PostgreSQL Licence) · Qdrant (Apache-2.0) · BGE-M3 (MIT) · Valkey (BSD-3) · Qwen3 (Apache-2.0) · llama.cpp / Ollama / vLLM / SGLang (MIT / Apache-2.0) · OpenTelemetry (Apache-2.0) · Promptfoo (MIT) · Locust (MIT) · Common Voice `sq`/`aln` (CC0-1.0).

---

## 12. V2.2 Phase H — training stack & future-path research (research-only)

**Status of everything below: RESEARCH ONLY. Nothing was installed,
downloaded or executed** (standing rule: no install without approval;
V2.2 additionally forbids model downloads, training jobs, account
creation, billing activation and external deployment). Sources were
checked in December 2026; licences change — re-verify before any future
install.

### 12.1 Fine-tuning frameworks (for the *future* opt-in path)

| Tool | Licence | Commercial use | Hardware (vendor-stated minimums) | Portability | Verdict |
|---|---|---|---|---|---|
| **Unsloth** (core library) | **Apache-2.0** | ✅ yes | NVIDIA CUDA compute ≥ 7.0 (T4/RTX 20-series+), CUDA ≥ 12.4; QLoRA VRAM ≈ 3.5 GB (3B) / 6 GB (8B) / 8.5 GB (14B) | Exports GGUF (llama.cpp/Ollama), safetensors, merged 16-bit; Linux/WSL/Windows/macOS paths | **Candidate for a future authorized run.** Fastest route to a QLoRA adapter on modest hardware |
| **Unsloth Studio / `unsloth` CLI** | **AGPL-3.0** | ⚠️ self-host fine; *network-serving modified* Studio triggers source-offer obligations | same as core | — | **Do not embed in a product/service without a licence review**; use the Apache-2.0 core API only |
| **Hugging Face PEFT** | **Apache-2.0** | ✅ | any torch backend; LoRA on 3B ≈ 14 GB GPU (their table) | adapter `safetensors` + `merge_and_unload()` | Generic LoRA/DoRA/IA3 — the reference implementation |
| **Hugging Face TRL** | **Apache-2.0** (LICENSE + pyproject verified) | ✅ | NVIDIA GPU for anything beyond toy runs; DDP/DeepSpeed/FSDP via Accelerate | CLI + Python; integrates PEFT/QLoRA (bitsandbytes) | SFT/DPO/KTO/GRPO trainers — matches our future checkpoint/eval/rollback shape |
| **Transformers** | **Apache-2.0** | ✅ | — | HF-format ↔ our llama.cpp conversion path | Trainer + tokenizer stack |

**Licence-inheritance trap (why our adapter manifest must be explicit):**
research on Hub metadata ([arXiv 2605.24383](https://arxiv.org/html/2605.24383))
shows PEFT, TRL (≥0.12), Unsloth and mergekit write a *fixed or empty*
licence into children's model cards regardless of the base model —
adapter uploads routinely lose the parent licence. Our
`TRAINING_STUDIO.md` §6 adapter manifest therefore carries
`base_model.name/revision/license` as **required** fields, plus the
dataset id/version/checksum, so provenance survives tool defaults.

### 12.2 Inference, conversion, speech

| Component | Licence | Role | Note |
|---|---|---|---|
| **llama.cpp** | **MIT** | local LLM inference (already our runtime) | `convert_hf_to_gguf.py` (HF folder → `--outtype f16`) then `llama-quantize … Q4_K_M`; GGUF is a single portable file (weights+tokenizer+metadata). Tool licence ≠ model licence — Qwen3-1.7B stays Apache-2.0. v1.0.0 (2026-11-13) marks API stability |
| **CTranslate2** | **MIT** (SYSTRAN/OpenNMT) | **inference only** — Whisper, Qwen2/3, BERT… | It *is* faster-whisper's runtime (already shipped). int8/FP16 quantization, CPU (MKL/oneDNN) + GPU CC ≥ 7.0. **No training capability — by design** |
| **Whisper fine-tuning** (future) | openai/whisper **MIT** + HF Trainer | possible STT adaptation | Legally clean *only* with CC0 data (Common Voice §9); **NOT attempted in V2.2** (no downloads, no training) |
| **NVIDIA CUDA Toolkit** | **proprietary NVIDIA EULA** (no-cost; redistribution restricted) | GPU compute | Host driver + toolkit required; **NVIDIA Container Toolkit = Apache-2.0** for the compose `gpu` profile. No GPU exists in this build environment → profile is **NOT_RUN** |

### 12.3 Datasets for a future multilingual training run

| Dataset | Licence | Commercial derivatives | Relevance |
|---|---|---|---|
| **Common Voice Scripted 27.0 — Albanian (`sq`)** | **CC0-1.0** | ✅ (waiver; no attribution) | 9.26 h / 6,553 clips / 155 speakers (2026-09-17); sentence corpus is **47.9% Kosovo Laws** — domain-perfect for our booking/ticket vocabulary. **No Gheg variant** (standard `sq` only) |
| **Common Voice Spontaneous 5.0 — Gheg (`aln`)** | **CC0-1.0** | ✅ | **10.86 h / 1,654 clips / 14 speakers** (§9) — the only open Gheg speech corpus found; tiny + non-standard orthography |
| **FLEURS** | **CC-BY-4.0** | ✅ with attribution | 102 languages incl. Albanian — eval benchmark more than training set |
| **VoxPopuli / CoVoST-2** | **CC0** | ✅ | additional multilingual speech |
| **MMS / MMS-TTS** | **CC-BY-NC-4.0** | ❌ | **exclude** (non-commercial) — same verdict as §9 |

**Gheg gap remains the binding constraint:** ~10.9 h spontaneous Gheg +
scripted `sq` legally clean but thin — the honest path is targeted data
collection (owner-approved recordings via the Training Studio's
authorized-audio import), not a licence workaround.

### 12.4 FUTO — excluded

**FUTO's models are NOT commercially cleared and were NOT downloaded or
integrated.** Alternatives already in-shipped-defaults cover the same
slot: **Qwen3-1.7B (Apache-2.0)** local default + **Mistral
(Apache-2.0)** option, both runnable via llama.cpp (§11 clean-ship
core). Nothing in the platform depends on FUTO; re-evaluate only if a
future licence review explicitly clears it.

### 12.5 Free-GPU research policy

Per V2.2 rules: **no account creation, no billing activation, no external
deployment** — so no free-tier GPU platform was even evaluated for use.
When (and only when) the owner authorizes a training run, two
provider-neutral options exist: (a) local CUDA on owned hardware (compose
`gpu` profile + Unsloth/TRL above), or (b) a bring-your-own-key remote
endpoint configured through the existing `external_ai` authorization +
data-flow disclosure (`MODEL_RUNTIME_PROFILES.md` §5). No vendor is
endorsed here.

### 12.6 Phase H status matrix

| Item | Status |
|---|---|
| Licence/provenance research (frameworks, conversion, datasets) | **DONE** (this section; sources Dec 2026) |
| Any package installed / model downloaded / training executed | **NOT RUN — prohibited by V2.2** |
| GPU hardware validation of VRAM figures | **NOT_RUN** (no GPU here; figures are vendor-stated) |
| FUTO integration | **EXCLUDED — not commercially cleared** |
| Free-GPU platform accounts | **NOT RUN — prohibited (no accounts/billing)** |
