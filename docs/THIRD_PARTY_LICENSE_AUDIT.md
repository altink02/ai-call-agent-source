# THIRD_PARTY_LICENSE_AUDIT.md

> Every code dependency, model, voice model, dataset and copied example must be listed here
> **before** it can be used in a build. This project is intended to be sold; a single
> non-commercial checkpoint in the commercial build is a licence violation.
>
> Audited: 2026-09-18. Risk levels: **LOW** (permissive, no conditions) · **MEDIUM** (permissive
> but with attribution / naming / patent or jurisdiction conditions) · **HIGH** (copyleft,
> network-copyleft, or commercial restrictions) · **BLOCKER** (non-commercial or unknown — must
> never reach a commercial build).

**Golden rule:** a repository's *code* licence never implies anything about its *model weights*.
They are audited as two separate rows below.

---

## 1. Application dependencies

| Component | Version | Source | License | Comm. use | Attribution | Redistribution | SaaS | Derivative restrictions | Risk |
|---|---|---|---|---|---|---|---|---|---|
| FastAPI | ≥0.115 | github.com/fastapi/fastapi | MIT | Yes | No | Yes | Yes | None | LOW |
| Pydantic / pydantic-settings | v2 | github.com/pydantic | MIT | Yes | No | Yes | Yes | None | LOW |
| SQLAlchemy | 2.x | github.com/sqlalchemy | MIT | Yes | No | Yes | Yes | None | LOW |
| Alembic | 1.x | github.com/sqlalchemy/alembic | MIT | Yes | No | Yes | Yes | None | LOW |
| uvicorn | 0.3x | github.com/encode/uvicorn | BSD-3-Clause | Yes | No | Yes | Yes | None | LOW |
| httpx | 0.2x | github.com/encode/httpx | BSD-3-Clause | Yes | No | Yes | Yes | None | LOW |
| python-jose / PyJWT | — | github.com/mpdavis/python-jose | MIT | Yes | No | Yes | Yes | None | LOW |
| passlib + argon2-cffi | — | bitbucket.org/ecollins/passlib | BSD / MIT | Yes | No | Yes | Yes | None | LOW |
| cryptography | 4x | github.com/pyca/cryptography | Apache-2.0 / BSD-3 | Yes | No | Yes | Yes | None | LOW |
| asyncpg | 0.30 | github.com/MagicStack/asyncpg | Apache-2.0 | Yes | No | Yes | Yes | None | LOW |
| aiosqlite | — | github.com/omnilib/aiosqlite | MIT | Yes | No | Yes | Yes | None | LOW |
| numpy / scipy | — | numpy.org | BSD-3-Clause | Yes | No | Yes | Yes | None | LOW |
| soundfile / librosa | — | github.com/bastibe/python-soundfile | BSD-3-Clause / ISC | Yes | No | Yes | Yes | None | LOW |
| faster-whisper | 1.x | github.com/SYSTRAN/faster-whisper | MIT | Yes | No | Yes | Yes | None | LOW |
| sherpa-onnx | 1.10+ | github.com/k2-fsa/sherpa-onnx | Apache-2.0 | Yes | No | Yes | Yes | Bundled models audited separately | LOW |
| onnxruntime | 1.19+ | github.com/microsoft/onnxruntime | MIT | Yes | No | Yes | Yes | None | LOW |
| silero-vad (onnx) | 5.x | github.com/snakers4/silero-vad | MIT | Yes | No | Yes | Yes | None | LOW |
| llama-cpp-python | 0.3.x | github.com/abetlen/llama-cpp-python | MIT | Yes | No | Yes | Yes | None | LOW |
| openai (client) | 1.x | github.com/openai/openai-python | Apache-2.0 | Yes | No | Yes | Yes | None | LOW |
| httpx-sse / sse-starlette | — | — | MIT / BSD-3 | Yes | No | Yes | Yes | None | LOW |
| trafilatura (HTML→text) | 2.x | github.com/adbar/trafilatura | Apache-2.0 | Yes | No | Yes | Yes | None | LOW |
| pypdf / python-docx / openpyxl | — | — | BSD-3 / MIT | Yes | No | Yes | Yes | None | LOW |
| beautifulsoup4 | 4.x | crummy.com/software/BeautifulSoup | MIT | Yes | No | Yes | Yes | None | LOW |
| langdetect / py3langid | — | — | Apache-2.0 | Yes | No | Yes | Yes | None | LOW |
| boto3 (S3 adapter) | 1.x | github.com/boto/boto3 | Apache-2.0 | Yes | No | Yes | Yes | None | LOW |
| opentelemetry-* | 1.x | github.com/open-telemetry | Apache-2.0 | Yes | No | Yes | Yes | None | LOW |
| structlog | 24.x | github.com/hynek/structlog | Apache-2.0 / MIT | Yes | No | Yes | Yes | None | LOW |
| slowapi (rate limit) | 0.1.x | github.com/laurentS/slowapi | MIT | Yes | No | Yes | Yes | None | LOW |
| Next.js / React | 15 / 19 | github.com/vercel/next.js | MIT | Yes | No | Yes | Yes | None | LOW |
| Tailwind CSS | 4.x | github.com/tailwindlabs/tailwindcss | MIT | Yes | No | Yes | Yes | None | LOW |
| TanStack Query | 5.x | github.com/TanStack/query | MIT | Yes | No | Yes | Yes | None | LOW |
| Radix UI primitives | 1.x | github.com/radix-ui/primitives | MIT | Yes | No | Yes | Yes | None | LOW |
| Recharts | 2.x | github.com/recharts/recharts | MIT | Yes | No | Yes | Yes | None | LOW |
| lucide-react | — | github.com/lucide-icons/lucide | ISC | Yes | No | Yes | Yes | None | LOW |

---

## 2. Infrastructure / services

| Component | License | Comm. use | Attribution | Redistribution | SaaS | Notes | Risk |
|---|---|---|---|---|---|---|---|
| LiveKit Server | Apache-2.0 | Yes | NOTICE only | Yes | Yes | Single node needs no Redis | LOW |
| LiveKit SIP | Apache-2.0 | Yes | NOTICE only | Yes | Yes | Built on PJSIP internally (indirect use is fine) | LOW |
| LiveKit Agents | Apache-2.0 | Yes | NOTICE only | Yes | Yes | | LOW |
| Pipecat | BSD-2-Clause | Yes | Notice only | Yes | Yes | | LOW |
| coturn | BSD-3-Clause | Yes | No | Yes | Yes | | LOW |
| PostgreSQL | PostgreSQL Licence | Yes | No | Yes | Yes | | LOW |
| pgvector | PostgreSQL Licence | Yes | No | Yes | Yes | | LOW |
| Valkey | BSD-3-Clause | Yes | No | Yes | Yes | Use instead of Redis | LOW |
| Redis (if ever used) | RSALv2 / SSPLv1 / AGPLv3 (8+) | Conditional | — | — | — | **Avoid.** Non-OSI since Mar 2024 | HIGH |
| FreeSWITCH | MPL-1.1 | Yes | No | Yes (file-level copyleft) | Yes | Optional softswitch | MEDIUM |
| Asterisk | GPLv2 + linking exceptions | Yes (SaaS) | — | ⚠️ copyleft | Yes | Out-of-process only | HIGH |
| Kamailio | GPLv2+ | Yes (SaaS) | — | ⚠️ copyleft | Yes | Out-of-process only | HIGH |
| PJSIP (direct) | GPLv2 **or** commercial | Only via paid licence | — | ⚠️ | — | **Never link directly.** Use via LiveKit SIP | HIGH |
| SIPp | GPLv2 | Yes | — | ⚠️ | n/a | **Test-only, never shipped** | MEDIUM |
| Langfuse | MIT core, `ee/` commercial | Yes (core) | Yes | Yes | Yes | **Core only.** EE features need a licence | MEDIUM |
| k6 | AGPL-3.0 | Yes (internal) | — | ⚠️ network copyleft | — | Do not embed or expose modified | HIGH |
| Locust | MIT | Yes | No | Yes | Yes | | LOW |
| Promptfoo | MIT | Yes | No | Yes | Yes | | LOW |
| OpenTelemetry | Apache-2.0 | Yes | NOTICE only | Yes | Yes | | LOW |

---

## 3. Models & weights

| Model | Task | Source | Code licence | **Weights licence** | Comm. | Attribution | Notes | Risk |
|---|---|---|---|---|---|---|---|---|
| Whisper (all sizes) | STT | openai/whisper | MIT | **MIT** | Yes | No | | LOW |
| faster-whisper (runtime) | STT | SYSTRAN | MIT | n/a | Yes | No | | LOW |
| sherpa-onnx zipformer/paraformer DE | STT | k2-fsa | Apache-2.0 | **per-model — audit individually** | Yes | Usually | Each bundled model card must be checked | MEDIUM |
| Parakeet-TDT-0.6B-v3 | STT | NVIDIA | CC-BY-4.0 | **CC-BY-4.0** | Yes | **Yes** | No Albanian | MEDIUM |
| Silero VAD | VAD | snakers4 | MIT | **MIT** | Yes | No | | LOW |
| Pipecat SmartTurn | EOU | pipecat-ai | BSD-2 | **BSD-2** | Yes | Notice | Fully open incl. training script | LOW |
| LiveKit turn-detector | EOU | livekit | Apache-2.0 | **LIVEKIT MODEL LICENSE (proprietary)** | Conditional | — | **May only be used with LiveKit Agents**; no standalone use; outputs may not train non-LiveKit models; California law | **HIGH** |
| TEN VAD | VAD | TEN-framework | Apache-2.0 + additional conditions | same | **Conditional** | — | Agora clauses: no competing deployment, no enabling third parties to deploy apps | **BLOCKER for SaaS** |
| Chatterbox Multilingual | TTS | resemble-ai | MIT | **MIT** | Yes | No | 23 languages incl. **German**; **PerTh watermark on all outputs** ⇒ practical disclosure duty | LOW (note watermark) |
| Chatterbox Turbo | TTS | resemble-ai | MIT | **MIT** | Yes | No | 350M, 1-step decoder, lowest latency | LOW |
| Piper engine `OHF-Voice/piper1-gpl` | TTS engine | OHF | **GPL-3.0** | n/a | Conditional | Yes | **Out-of-process only.** Never link. See §5 | **HIGH** |
| Piper engine `rhasspy/piper` (legacy) | TTS engine | rhasspy | MIT | n/a | Yes | No | Frozen/superseded | LOW |
| Piper voices (generic) | TTS voices | rhasspy/piper-voices | per-voice | **per-voice — inherits training-data restrictions** | **UNVERIFIED at scale** | per-voice | **Each voice needs its own audit** | **HIGH** |
| Piper voice `sq_AL-edon-medium` | TTS (Albanian) | rhasspy/piper-voices/sq | — | UNVERIFIED — requires per-voice provenance review before commercial ship | **UNVERIFIED** | — | Listed for dev use; flagged in the Voice Lab UI | **HIGH** |
| Thorsten-Voice DE | TTS (German) | thorsten-voice.de | CC0 | **CC0** | Yes | No | Only DE voice confirmed fully clean | LOW |
| F5-TTS | TTS | SWivid | MIT | **CC-BY-NC-4.0** | **No** | — | | **BLOCKER** |
| OpenVoice v2 | TTS/VC | myshell-ai | MIT | MIT | Yes | No | Below current SOTA | MEDIUM |
| Kokoro-82M | TTS | hexgrad | Apache-2.0 | Apache-2.0 | Yes | No | **No German, no Albanian** ⇒ unusable for this product | LOW (but REJECT on capability) |
| MMS-TTS `sqi` / `deu` | TTS | facebook | (Meta) | **CC-BY-NC-4.0** | **No** | — | Non-commercial, confirmed on card | **BLOCKER** |
| XTTS-v2 | TTS | coqui-ai | Coqui CPML | **CPML** | **No** | — | | **BLOCKER** |
| Qwen3 (0.6B–235B) | LLM | Qwen | Apache-2.0 | **Apache-2.0** | Yes | No | **Default LLM family** | LOW |
| Qwen2.5 (3B, 72B) | LLM | Qwen | Apache-2.0 code | **Qwen Research Licence** | **No** | — | Only 3B/72B affected | **BLOCKER for those sizes** |
| Qwen2.5 (other sizes) | LLM | Qwen | Apache-2.0 | Apache-2.0 | Yes | No | | LOW |
| Mistral 7B / Nemo / Small 3.x | LLM | Mistral | Apache-2.0 | Apache-2.0 | Yes | No | Allowed shipped default | LOW |
| Mistral Large / Codestral / Pixtral | LLM | Mistral | Mistral Research Licence | same | **No** | — | | **BLOCKER** |
| Phi-3 / 3.5 / 4 | LLM | Microsoft | MIT | MIT | Yes | No | Multilingual quality below Qwen | LOW |
| TinyLlama-1.1B | LLM | TinyLlama | Apache-2.0 | Apache-2.0 | Yes | No | Last-resort fallback | LOW |
| Llama 3.3 | LLM | Meta | Llama 3.3 Community Licence | same | Yes if <700M MAU | **Yes — "Built with Llama" display + NOTICE + derivative names must begin with "Llama"** | Exclusive California jurisdiction | MEDIUM |
| Gemma 2 / 3 | LLM | Google | Gemma Terms (non-OSI) | same | Yes | Yes | **Google reserves the right to restrict usage remotely**; Prohibited Use Policy | MEDIUM |
| BGE-M3 | Embeddings | BAAI | MIT | **MIT** | Yes | No | 100+ languages incl. DE + SQ | LOW |
| multilingual-e5 | Embeddings | Microsoft | MIT | MIT | Yes | No | | LOW |
| jina-embeddings-v3 | Embeddings | Jina | CC-BY-NC-4.0 | **CC-BY-NC-4.0** | **No** | — | Self-hosting requires a paid licence | **BLOCKER** |
| bge-reranker-v2-m3 | Reranker | BAAI | Apache-2.0 | Apache-2.0 | Yes | No | Verify per-repo on upgrade | LOW |

---

## 4. Datasets

| Dataset | Source | License | Comm. derivative models | Restrictions | Risk |
|---|---|---|---|---|---|
| Common Voice Scripted — Albanian `sq` | Mozilla | **CC0-1.0** | **Yes** | No speaker identification; no re-hosting/re-sharing of the corpus | LOW |
| Common Voice Spontaneous — Gheg `aln` | Mozilla | **CC0-1.0** | **Yes** | Same. **Only 10.86 h / 1,654 clips / 14 speakers (v5.0, 2026-09-17).** Non-standard orthography. | LOW |
| Internal synthetic test phrases (`tests/fixtures/`) | this project | CC0 / project-owned | Yes | Authored in-repo, no third-party data | LOW |

**Prohibited in this project:** any attempt to identify speakers in datasets; any re-hosting of
Common Voice corpora.

---

## 5. Piper GPL-3.0 — operating rules enforced by this codebase

The current Piper engine (`OHF-Voice/piper1-gpl`) is **GPL-3.0** (verified `COPYING`). GPL-3.0 is
not AGPL, so pure network SaaS triggers no source-disclosure duty — but **shipping a binary or
Docker image to a customer does**.

Enforced rules:

1. Piper is **never imported** into the Python process. Only subprocess / HTTP adapters are used
   (`apps/voice-worker/.../providers/tts/piper.py`).
2. `libpiper` / `piper-jni` are **never linked**.
3. `COMMERCIAL_MODE=true` emits an explicit warning and requires the operator to acknowledge the
   distribution obligation before an on-prem bundle can be produced.
4. The **recommended on-prem path** is documented: run the same `.onnx` voices through
   **sherpa-onnx (Apache-2.0)**, which sidesteps GPL-3.0 entirely.
5. Every Piper voice is a separate row in the model registry with its own `commercial_allowed`
   flag. Unknown provenance ⇒ `commercial_allowed=false` ⇒ blocked in commercial mode.

---

## 6. CI enforcement

Two mechanisms, deliberately independent:

**`scripts/licence_gate.py`** (run by `make verify` / `python scripts/dev.py licence-audit`)
performs four checks and exits non-zero on any failure:

1. every model below is still refused with `COMMERCIAL_MODE=true`;
2. no installed Python distribution carries a copyleft licence that would make a sold or hosted
   product a derivative work;
3. `COMMERCIAL_MODE` and `DEVELOPMENT_MODE` are not both set, and commercial mode is not running
   with a development secret or a missing `SECRETS_ENCRYPTION_KEY`;
4. this document still names every rejected model — so the written audit cannot silently fall
   behind the code.

**`tests/security/test_license_gate.py`** asserts the same invariants through the application
API, including that a rejected model cannot be attached to an agent.

### The denylist (`REJECTED_MODELS`, `apps/api/app/core/licensing.py`)

| Key | Task | Reason |
|---|---|---|
| `ten-vad` | VAD | Agora additional conditions forbid deployment enabling third parties to deploy applications |
| `f5-tts` | TTS | MIT code, **CC-BY-NC-4.0 weights** — non-commercial |
| `xtts-v2` | TTS | Coqui Public Model License — non-commercial weights |
| `mms-tts-sqi` | TTS | CC-BY-NC-4.0 weights (Albanian) |
| `mms-tts-deu` | TTS | CC-BY-NC-4.0 weights (German) |
| `jina-embeddings-v3` | Embeddings | CC-BY-NC-4.0 weights; self-hosting needs a paid licence |
| `kokoro-82m` | TTS | Apache-2.0 but no German/Albanian support — rejected on capability, not licence |

The denylist lives in `apps/api/app/core/licensing.py` so it is shared by the API, the worker and
the tests — a single place to change, and a single place for the gate to guard.

---

## 7. Attribution obligations to satisfy before commercial release

| Component | Obligation |
|---|---|
| LiveKit Server / SIP / Agents, OpenTelemetry, BGE-M3, onnxruntime | Include upstream NOTICE/LICENSE text in the distribution |
| Parakeet-TDT (if enabled) | CC-BY-4.0 attribution to NVIDIA |
| Llama 3.3 (if customer-enabled) | Display "Built with Llama"; ship a NOTICE file; derivative model names must begin with "Llama" |
| Chatterbox | PerTh watermark present in output audio — disclose to callers where required |
| Piper (if distributed on-prem) | Publish corresponding GPL-3.0 source of the Piper build |
| Promptfoo, Locust, Pipecat, SmartTurn | Retain licence notices |

Run `python scripts/gen_licenses.py` to write `THIRD_PARTY_NOTICES.md`, which collects the licence
text of every installed distribution. It reports which obligations still need manual attention
rather than pretending the generated file is complete.
