# Model & runtime profiles (V2.2 Phase E)

How this platform identifies, locates, verifies and governs the models it
runs — on one machine or across a migration. Implemented by
`apps/api/app/services/model_manifest.py`, served by
`GET /api/v1/system/model-manifest` (superadmin), documented here.

**Evidence class:** implemented and covered by automated tests
(`tests/test_v22_model_manifest.py`, 13 tests). Hardware figures are
catalogue metadata, not measurements of your machine — the manifest always
reports the *effective* runtime profile derived from actual probes next to
whatever you configured.

---

## 1. Guarantees

* **No mandatory model.** The platform boots and serves with zero model
  files: the scripted stand-in covers development, the energy VAD and
  hashing embeddings need no weights, and every real model is opt-in.
* **No downloads, ever.** Nothing in the manifest, the router or the
  readiness paths fetches weights. Files must already exist; if they don't,
  the manifest says `files_present: false` and the runtime reports
  unavailable — it does not "helpfully" download.
* **Local inference is fully supported and the default.** Qwen3-1.7B via
  llama.cpp (CPU), faster-whisper (STT), sherpa-onnx/Piper voices (TTS) —
  all in-process or on loopback endpoints, no account, no bill.
* **Remote inference is possible but never silent.** See §5.

---

## 2. The manifest

`GET /api/v1/system/model-manifest[?checksums=true]` returns:

```jsonc
{
  "generated_at": "…",
  "runtime_profile": {
    "configured": "auto",          // RUNTIME_PROFILE setting
    "effective": "linux-cpu",      // derived from probes — reality wins
    "host_os": "Linux", "host_release": "…", "gpu_count": 0
  },
  "authorization": {
    "external_ai_flag": false,     // the owner's remote-data switch
    "statement": "12 configured model(s) run entirely on this host. …"
  },
  "entries": [ /* one per configured model — see below */ ],
  "fallback_chains": { "llm": [ {"route": "…", "priority": 100, "is_fallback": false} ], … },
  "warnings": ["…"],               // mismatches, test doubles in chain, …
  "include_checksums": false
}
```

### Entry fields (configured vs actual)

| Field | Meaning |
| --- | --- |
| `role` | `llm` / `stt` / `tts` / `vad`. |
| `route` | Provider row display name, or the settings source (`settings.stt_model`, …). |
| `provider` | Provider type key (`llamacpp`, `faster_whisper`, `sherpa_onnx`, …). |
| `logical_id` | **Machine-independent identity** — `qwen3-1.7b`, `whisper-small`, … This is what travels in backups and agent configs; paths never do. |
| `upstream`, `revision`, `quantization` | Provenance (e.g. `Qwen/Qwen3-1.7B`, `Q4_K_M GGUF`). |
| `license`, `commercial_allowed`, `license_risk`, `attribution_required` | From the seeded `ModelConfig` catalogue (licence registry in `core/licensing.py`), overlaid per entry. |
| `runtime`, `hardware` | How it runs and the catalogue's RAM/VRAM floor (`min_ram_gb`, `min_vram_gb`, `size_mb`, `context_length`). |
| `configured_location` | The URL or filesystem path **on this machine**. |
| `location_class` | `loopback` / `private` / `hostname` / `public` / `filesystem` / `none`. |
| `is_local_declared` | What the row claims. A public URL claimed local is reported as a **warning** and treated as remote (the write path refuses to save that shape at all). |
| `data_flow` | `local` \| `remote-authorized` \| `remote-blocked` — computed with the same policy that gates routing (§5). |
| `availability` | The actual probe: endpoint → `reachable`/`http_status`/`latency_ms` (a bare `GET …/models` with **no credentials attached**; any HTTP answer, even 401, counts as reachable); files → `files_present`. `configured but unreachable` is a normal, visible state. |
| `last_health_state` | The provider row's own last recorded health, next to the live probe. |
| `catalogue` | `is_installed`, `local_path`, `checksum_sha256` from the catalogue row when present. |

### Checksums

`?checksums=true` adds sha256 digests for file-backed models (voice `.onnx`,
Silero, …) up to **512 MB** per file. Larger files report size identity and
an explicit `sha256_note` — hashing a multi-GB GGUF inline would stall the
request, and pretending otherwise would be worse than saying so. Hash those
offline (`sha256sum model.gguf`) if you need the digest.

---

## 3. Logical identity vs machine paths (path remapping)

Logical ids (`qwen3-1.7b`, `whisper-small`, voice ids) are what the
database, agent configs and backups store. Machine paths are *settings*:

| Setting / env | Points at | On migration |
| --- | --- | --- |
| `MODEL_DIR` | model root (Silero, optional whisper copies) | repoint to the target's directory |
| `PIPER_VOICES_DIR` | Piper/sherpa voice `.onnx` tree | copy the directory (or install the same voices) |
| `LLAMA_CPP_BASE_URL` | llama.cpp server | repoint (usually still `http://localhost:8080/v1`) |
| `OLLAMA_BASE_URL`, `VLLM_BASE_URL` | other local runtimes | repoint or leave unused |
| `LOCAL_PROVIDER_EXTRA_HOSTS` | owner-vouched local hostnames (e.g. Docker service names) | re-vouch on the target if used |
| `HF_HOME` (faster-whisper cache) | where whisper weights live | move the cache or copy the weights |

The backup archive carries `config/model_manifest.json` + `voice_manifest.json`
recording the **source** values exactly so a migration can diff them against
the target (see `PORTABLE_BACKUP_AND_RESTORE.md` §6). Provider credentials
are ciphertext rows — they decrypt only with the same
`SECRETS_ENCRYPTION_KEY` (§8 of that document).

---

## 4. Runtime profiles

`RUNTIME_PROFILE` (env/.env) declares intent; the manifest always computes
the **effective** profile from probes and warns on mismatch:

| Profile | What it means | Typical configuration |
| --- | --- | --- |
| `windows-cpu` | Owner workstation, CPU-only inference (the V2.1 acceptance shape) | llama.cpp on loopback, `STT_DEVICE=cpu`, `STT_COMPUTE_TYPE=int8`, Qwen3-1.7B Q4_K_M, sherpa-onnx TTS |
| `linux-cpu` | Headless Ubuntu box, same CPU stack | identical settings; install per `CLOUD_DEPLOYMENT.md` (Phase F) |
| `local-cuda` | This machine has an NVIDIA GPU the runtimes use | `STT_DEVICE=cuda` (+ compute type `float16`), llama.cpp CUDA build, larger quant offloaded |
| `remote-inference` | At least one AI endpoint runs on **another host** (LAN vLLM/llama.cpp server) | rows with `is_local=False` + `external_ai` flag ON (§5) |
| `full-cloud` | Every LLM route is an external paid API | all LLM rows external + flag ON + credentials set |

`auto` (default) derives: all-LLM-external → `full-cloud`; any authorized
remote endpoint → `remote-inference`; GPUs present → `local-cuda`; else the
OS's CPU profile. Nothing is inferred *about your data* — only where the
compute sits.

**Hardware floors** in the catalogue are requirements, not benchmarks:
Qwen3-1.7B ≈ 4 GB RAM (Q4_K_M), whisper-small ≈ 1.5 GB, etc. Real
performance numbers only ever come from WorkBuddy measurements on the
owner's machine — none are claimed here.

---

## 5. Remote endpoints: authorization and disclosure

Three layers, all pre-existing and now surfaced in the manifest:

1. **Write-path validation** (`core/local_endpoints.py`): a row that claims
   `is_local=True` must target loopback/private addresses or an
   owner-vouched hostname (`LOCAL_PROVIDER_EXTRA_HOSTS`), with DNS checks
   that fail closed. Public URLs cannot be saved as "local" — no SSRF
   pivot, no silent exfiltration path.
2. **The `external_ai` feature flag** (default **OFF**): gates every
   external/remote AI route at router build time — with it off, those rows
   are not registered at all, no credential is decrypted for them, and the
   manifest's probes skip them (`remote-blocked`, detail says why).
   Enabling it is the owner's **authorization** act.
3. **Disclosure**: `authorization.statement` is a plain-language count of
   what runs locally, what is blocked, and what would receive conversation
   text/audio if authorized. Probes themselves carry **no credentials and
   no conversation data** — reachability only.

Conversation data flows only to routes that are registered (enabled +
flag-gated) — i.e. exactly the endpoints the owner configured and
authorized. Model files, recordings and customer data are never uploaded
by the platform, in any profile.

---

## 6. Explicit fallback policies

`fallback_chains` lists each kind's routes **in execution order** (priority
ascending, `is_fallback` routes last) — the same order `ProviderRouter.chain`
executes. Rules that stay true:

* built-in defaults (energy VAD, hashing embeddings, local storage) remain
  last-resort fallbacks so a misconfigured tenant degrades instead of dying;
* the **scripted stand-in** is a test double, never a model — it appears in
  the LLM chain only when scripted routes are included, is always last, and
  the manifest emits an explicit warning when present ("remove it for
  acceptance runs");
* paid/external routes are additionally gated by the flag (§5) — a fallback
  can never smuggle traffic past authorization;
* per-route `max_cost_usd` (from `max_cost_cents_per_day`) caps spend on
  any route that does carry cost.

There is no *silent* fallback to a paid API: without the flag, external
routes are absent from the chain entirely.

---

## 7. The five profiles — quick start

**Windows CPU** (default acceptance machine)
```env
RUNTIME_PROFILE=windows-cpu
STT_DEVICE=cpu
STT_COMPUTE_TYPE=int8
# llama.cpp server on loopback; llama_cpp_base_url default is fine
```

**Linux CPU**
```env
RUNTIME_PROFILE=linux-cpu
# same model settings; MODEL_DIR/PIPER_VOICES_DIR point at the Linux paths
```

**Local CUDA**
```env
RUNTIME_PROFILE=local-cuda
STT_DEVICE=cuda
STT_COMPUTE_TYPE=float16
# llama.cpp built with CUDA; Qwen3-1.7B (or the preserved 4B for experiments)
```

**Remote inference server** (LAN)
```env
RUNTIME_PROFILE=remote-inference
# provider row: base_url=http://<server>:8000/v1, is_local=False
# then flip the external_ai feature flag ON — that IS the authorization
```

**Full cloud**
```env
RUNTIME_PROFILE=full-cloud
# every LLM row external (openai/deepseek/mistral) + credentials + flag ON
# local STT/TTS can still be used alongside — profiles describe the LLM path
```

In every profile: local models remain supported; `external_ai` OFF means
**zero** off-host inference regardless of what rows exist.

---

## 8. Known limits (honest)

* Endpoint probes measure reachability of `GET /models`, not model quality
  — a 200 says "server answers", not "this is the right weights". The
  catalogue's `checksum_sha256` (when filled) is the identity check.
* `runtime_profile.effective` is derived, not declared by the OS: a GPU
  that exists but is unused by the runtimes still yields `local-cuda` from
  `gpu_count` — check the entries for what actually runs where.
* Inline checksums stop at 512 MB (§2).
* The manifest is read-only: it never mutates rows, flags or files.
* Automated tests prove the contract, not production behaviour — the
  owner-machine acceptance run (WorkBuddy measurements) remains the only
  source of performance claims.
