# PHASE_3_LOCAL_VERIFICATION.md — real-time voice on the owner machine

**Status (2026-12-22, branch `arena/f5ba8a97-ai-call-agent-source`):** the voice
runtime, the browser Voice Playground and the authenticated WebSocket PCM transport are
**implemented** and **locally verified on the dev-lite path with a synthetic microphone**
(Piper-synthesised speech → WebSocket → faster-whisper → llama.cpp/Qwen3-1.7B → Piper →
PCM back to the client). A **real browser microphone session (human speaking into the
laptop) is NOT RUN** — the verification session was headless, so the browser audio path
(`getUserMedia`, AudioContext playback, local barge-in) still needs one owner run; the
exact procedure is in §5 below.

**Architecture decision:** Pipecat is **not installed** (documented technical blocker:
`pipecat-ai` 1.19.0 pulls torch ≥ 2.5, onnxruntime, transformers and kokoro-onnx; torch
alone does not fit the remaining SSD budget on this 4-thread, 16 GB, CPU-only machine).
The pipeline keeps Pipecat's concepts (VAD → STT → conversation engine → streaming TTS,
sentence chunking, barge-in with utterance-id invalidation, stale-audio rejection) in
`apps/api/app/voice/`, transport-agnostic so a future Pipecat/Twilio/WhatsApp transport
can reuse it. Full research table and licences: `docs/OPEN_SOURCE_DECISIONS.md` §7.

---

## 1. What runs where (dev-lite, no Docker)

| Piece | Where | Status |
|---|---|---|
| API + WebSocket `/api/v1/voice/stream` | `ai-call-agent-source/.venv` (uvicorn, `:8000`) | running |
| Dashboard + Voice tab | `apps/web` (`next start`, `:3000`), built | running |
| LLM | llama.cpp b13584 CPU, `:8080`, `Qwen3-1.7B-Q4_K_M.gguf` from LucidLink, ctx 4096, thinking disabled | ready |
| STT | faster-whisper 1.2.1 `base` int8 CPU, model on LucidLink (`C:/Volumes/localai/test/AI-Models/Speech-Recognition/faster-whisper/base`) | ready |
| TTS | piper-tts 1.9.2 in isolated venv `C:/Users/panti/.local/piper/venv`, voice `de_DE-thorsten-medium` (63 MB, MIT weights) on LucidLink | ready |
| VAD | in-repo energy VAD with adaptive noise floor, pre-roll, busy sensitivity 0.55 | active |
| Voice library | **only `de_DE-thorsten-medium` installed.** EN/SQ neural voices are not installed and eSpeak is never used as a fallback | honest gap |

Start on Windows:

```bat
cd C:\Users\panti\WorkBuddy AI\spaces\2026_12_21_14-29-12
python start_llm.py                 :: llama.cpp on 127.0.0.1:8080 (loads GGUF from LucidLink)
python run_local.py --no-browser    :: API :8000 + dashboard :3000 (stdin detached for child processes)
```

`run_local.py` no longer prints or stores the admin password. The password lives outside
the repo in `data/.admin_pass` (or the `ACA_ADMIN_PASSWORD` environment variable).

Open <http://127.0.0.1:3000> → **Agents → Local Qwen3 – Multilingual → Voice**.

---

## 2. Voice Playground (Agent Studio → Voice tab)

* One control area: language, voice, microphone device, “test the published version”,
  **Start conversation / End conversation**, Mute, Stop assistant speech, Test speaker.
* State pill driven by real runtime events: connecting → listening → understanding →
  thinking → speaking → interrupted → listening → disconnected / error.
* Live transcript bubbles with provider, model, language and per-turn metrics; session
  duration; mic level bar; actionable error banner.
* **Voice readiness panel** (GET `/api/v1/voice/readiness`): language model, recognition
  engine, recognition model, speech engine, selected voice, microphone permission (client),
  audio transport (client), genuine conversation verified. Each missing item has a
  next-action sentence.
* Privacy: audio is never stored. `GET /api/v1/voice/sessions/{id}/transcript` returns
  events only (`recording: false`, `audio_stored: false`). Recording is off by default.

---

## 3. Real-model verification evidence (2026-12-22)

Harness: `voice_ws_check.py` (workspace) synthesises the caller’s speech with Piper,
resamples it to 16 kHz PCM and streams it in real-time 20 ms frames over the authenticated
WebSocket (ticket from `POST /api/v1/voice/stream-ticket`). No audio device is used.

### 3.1 German 3-turn conversation (`voice_ws_de_3turns.json`)

| Turn | STT transcript (faster-whisper) | Assistant reply (Qwen3-1.7B) | Audio | stt_ms | ttft_ms | first_audio_ms | total_ms |
|---|---|---|---|---|---|---|---|
| 1 | „Guten Tag, man haben sie Samstags geöffnet.“ | „Guten Tag. Wir sind Samstag von 09:00 bis 14:00 geöffnet. Können Sie mir bitte eine Callback-Nummer geben …“ | 366,592 B | 2,669 | 13,305 | 23,967 | 23,967 |
| 2 | „Was kostet eine Dauerwelle bei Ihnen?“ | „Die Dauerwelle kostet 69 EUR. …“ (wrong price, see §6) | 284,160 B | 1,088 | 1,131 | 9,645 | 9,645 |
| 3 | „Können Sie mir einen Termin für morgen bestätigen?“ | „Wir können keinen Termin für morgen bestätigen. Können Sie bitte eine Callback-Nummer geben …“ | 262,144 B | 1,160 | 15,203 | 22,758 | 22,758 |

`simulated=false`, `provider=llamacpp:llama.cpp_local`, `model=qwen3` on every turn;
states `understanding → thinking → speaking → listening`; `turn_metrics` events carry
`stt_ms`, `ttft_ms`, `first_audio_ms` (speech-end → first synthesized chunk), `total_ms`.

Worst case (median in brackets): STT 2,669 ms (1,160 ms); TTFT 15,203 ms (13,305 ms);
speech-end → first audio 23,967 ms (22,758 ms). **This is not conversational latency** —
the 1.7B model on 4 CPU threads needs ~9–15 s to process the ~1,400-token production
prompt plus tool schemas. Prompt-size reduction is the main lever (§7).

### 3.2 Barge-in / interruption (`voice_ws_de_interrupt.json`)

Caller starts a second question 0.4 s after the first reply begins generating:

* `audio_stop` with `reason: "barge_in"` **0.54 s** after the client started the
  interrupting utterance (VAD needs 100 ms of voiced frames + 20 ms framing + cancellation).
* The interrupted turn produced **no assistant transcript and no audio**; zero stale audio
  chunks arrived after `audio_stop` (server-side utterance-id check + client-side check).
* The interrupting utterance was then recognised and answered normally.
* Fixed during this verification: cancelling Piper’s `communicate()` on Windows used to
  delay `audio_stop` by ~3.4 s; the provider now kills the child on cancellation and the
  pipeline bounds the wait to 0.35 s. State machine: `speaking → interrupted → listening`.

### 3.3 Language routing (`voice_ws_en.json`, `voice_ws_sq.json`)

* `language=en`: session language `en`, English default greeting, English replies, audio
  291,840 B + 152,064 B. STT transcript is degraded („Hey, Aachen you open on the twir
  day?“) because the only installed voice is German and the synthetic English audio is
  pronounced with German phonemes — **this is an input-fixture limitation, not an STT
  language failure**; a real English voice is needed for a fair test.
* `language=sq`: session language `sq`, Albanian greeting and replies, audio 356,864 B +
  349,184 B; STT degraded for the same reason (German voice reading Albanian).
* Voice routing falls back to the single installed voice (`de_DE-thorsten-medium`) for
  EN/SQ; the readiness panel shows EN/SQ voices as not installed.

### 3.4 Readiness after a completed session

`verified: true`; llm/stt_engine/stt_model/tts_engine/tts_voice = `ready`;
microphone/transport = `client`. `voices`: `de_DE-thorsten-medium` (60.3 MB).

### 3.5 Unit / integration tests

`tests/voice/` (30 tests) + `tests/unit/test_prompt_language.py` +
`tests/unit/test_storage_monitor.py`: mocked-transport pipeline tests (streaming turn,
barge-in, owner stop, simulated never spoken, model_not_connected, STT failure, TTS
failure, empty transcript), ticket auth/single-use/eviction, VAD, sentence chunker, voice
API (ticket, WS turn, transcript endpoint, cross-tenant 404, readiness). All pass.
These are **mocked-transport tests**; §3.1–3.4 are the **genuine-model tests**.

---

## 4. Bugs found and fixed during real verification

1. **Silent TTS failure** — `PiperTTS.synthesize_stream` yielded nothing when Piper exited
   non-zero, so the turn ended with `audio_end seq=0` and no error. It now raises
   `ProviderUnavailable` with the exit code and stderr; the pipeline emits an actionable
   `error {stage: "tts"}` event.
2. **Slow barge-in cancellation** — see §3.2.
3. **Piper exit code 5 under `run_local.py`** — the API process inherited an unusable
   stdin handle from the launcher; `run_local.py` now starts API and dashboard with
   `stdin=subprocess.DEVNULL`.
4. **`auto_language` was ignored** — the pipeline always received the default language;
   it now receives `""` when auto-detect is on, so the STT-detected language drives reply
   and voice.
5. **Greeting anchored the wrong language** — `AgentSession.start()` always used the
   German configured greeting even for EN/SQ sessions. `start(language=...)` now uses the
   localized default greeting for non-default session languages (owner greeting is kept
   for the default language).
6. **All language rule blocks in every prompt** — the prompt carried German + Albanian +
   English rules simultaneously (~230 wasted tokens, confused the 1.7B model). Only the
   active language’s rules are included now; safety block unchanged.
7. **`-NoOllama` was ignored by `scripts/docker/start.ps1`** — fixed to drop the `local`
   profile (matching `start.sh --no-ollama`).

---

## 5. Real microphone test (owner, ~3 minutes) — NOT RUN here

1. Start llama.cpp and the stack (§1), open the Voice tab.
2. Readiness should show llm / STT / Piper / voice **ready**.
3. Press **Start conversation** → allow microphone access (127.0.0.1 is a secure context).
4. **Demo A — German:** say „Hallo, wie geht es Ihnen?“ then „Wann haben Sie samstags
   geöffnet?“ → expect a German reply with 09:00–14:00 and audible Piper speech.
5. **Demo B — unexpected question:** „Verkaufen Sie Fahrräder?“ → „Nein, wir verkaufen
   keine Fahrräder.“
6. **Demo C — interruption:** while the assistant is speaking (or thinking), start
   talking → state shows *interrupted*, playback stops, the new question is answered.
7. **Demo D — language change:** end the conversation, choose **English** (or Albanian)
   in the language selector, start again and ask „Are you open on Saturday?“ → English
   greeting and reply. (An EN/SQ voice is not installed; the German voice will read the
   reply until a voice `.onnx` is added.)
8. **Demo E — custom instructions:** edit Agent Studio → Instructions/Rules (e.g. “Always
   mention that dogs are welcome”), save, start a new conversation → reply reflects it.
9. Press **End conversation**; the transcript stays visible until the tab is reloaded.

---

## 6. Known limits and blockers (honest)

* **Model quality (Qwen3-1.7B):** see `docs/HANDOVER.md` §8. Wrong perm price (39/69
  instead of 89 EUR), ignored price objection, invented opening on an unknown date,
  incomplete Albanian answers, occasional German reply on later turns. Primarily model
  capacity; a 4B model is evaluated but **not downloaded** (see §8).
* **Latency:** 9–24 s speech-end → first audio on this CPU. Not yet a natural
  conversation; the browser plays audio as it arrives (sentence by sentence).
* **Voices:** only German installed; no EN/SQ listening test yet. The German voice reads
  EN/SQ text when those languages are selected.
* **Real browser audio path** (getUserMedia, AudioContext playback, local barge-in during
  playback, echo cancellation) is implemented but not exercised by a human here.
* **Piper TTS buffers a whole sentence** before yielding audio (CLI subprocess), so
  server-side “speaking” lasts only while chunks are being sent; the browser stops local
  playback on its own VAD and sends `barge_in`. True chunked Piper output would need the
  Piper Python API (GPL) or a streaming wrapper — out of scope now.
* **Docker Compose path** for the voice pipeline is not run (dev-lite only).

---

## 7. Prompt / tool optimisation experiment (same model, 13 cases)

`prompt_experiments.py` → `prompt_experiments_results.json`. Same Qwen3-1.7B, temperature
0.3, max_tokens 140, identical cases and German/English/Albanian greeting history.

| Variant | Passed | Median latency | Median prompt tokens |
|---|---|---|---|
| A — minimal prompt, no tools | 5/13 | 5.03 s | 313 |
| B — production business prompt, no tools | 3/13 | 5.36 s | 1,449 |
| C — production prompt + only the relevant tool | 5/13 | 7.02 s | 1,621 |
| D — full production (prompt + 4 tools + developer policy) | 5/13 | 7.15 s | 1,886 |

Findings:
* Tool schemas cost ~400 prompt tokens and ~1.8 s median latency; removing them did not
  improve accuracy (B vs D), so the 4 bound tools are not the main quality problem.
* Perm price (89 EUR) was answered as 39 EUR in **all** variants, the price objection was
  ignored in **all** variants, and Albanian was degenerate in **all** variants → model
  capacity limits, not prompt or tool bloat.
* English was answered in German under the production prompt in **all** variants, even
  with an English greeting; a compact (~1,000-char) English prompt produced correct
  English answers (`prompt_followup_probes.json`). The compact prompt also gave a wrong
  perm price (25 EUR) and broken Albanian → language adherence improves, accuracy does not.
* Application-side fixes that did help: active-language-only rules and localized greeting
  (§4.5–4.6) → acceptance suite rose to 23/30 (§8).

---

## 8. Multilingual acceptance suite (through the real app path)

`multilingual_acceptance.py` → `multilingual_acceptance_results.json`; 30 scored turns,
real business facts, `simulated=false` on all turns.

| Language | Passed | Failures |
|---|---|---|
| German | 9/12 | perm price 39 instead of 89; objection ignored; invented “open on 24 December” |
| Standard Albanian | 4/6 | Saturday hours missing; Sunday question echoed |
| Kosovo/Gheg | 1/2 | “open tomorrow” invented; replies are standard Albanian, Gheg not verified |
| American English | 9/10 | booking request answered with “I can check the booking policy” (no callback offered) |

No tool calls were made by the model on any turn; no booking or callback was invented as
confirmed.

---

## 9. Storage, LucidLink cache, model budget

* **Physical SSD:** C: **10.3 GiB free** of 110.6 GiB (was 7.8 GiB before cleanup).
  Cleanup performed earlier in this session: installers (489.9 MB WorkBuddy +
  240.6 MB LucidLink) moved to `C:\Volumes\localai\test\Archive\Installers\` and hashed;
  npm cache purged (2.10 GB → ~1 MB, `_npx` removed after the final build);
  pip cache purged; `Temp\pytest-of-panti` deleted; Recycle Bin emptied; C: free
  8.6 GiB afterwards and 10.3 GiB after the Next.js rebuild and model runs.
* **LucidLink cache:** `lucid config --set --local --DataCache.Size 3GiB` applied to the
  filespace (default was 25 GiB). `lucid cache --info`: limit 3 GiB, **current 2.34 GiB**,
  pinned 0 B, remaining upload 0 B. The 2.34 GiB is the local block cache of the mounted
  filespace (models are mmapped from LucidLink) — it is not a duplicate of the model files
  and cannot be “moved”; it is bounded by the limit now.
* **LucidLink trial expiry / recovery:** the CLI (`lucid info`, `lucid status`) does not
  expose the trial end date — check the LucidLink desktop client/account portal. If the
  trial ends, the mount disappears and `start_llm.py` refuses to start. Recovery: renew,
  or recreate the filespace and re-download the three artefacts into `AI-Models/` with the
  SHA-256 values in `docs/model-manifests/` (Qwen3-1.7B-Q4_K_M.gguf 1,282,439,264 B;
  faster-whisper base; de_DE-thorsten-medium.onnx 63,221,984 B). Keep a second copy of
  anything irreplaceable outside LucidLink.
* **Qwen3-4B-Q4_K_M assessment (NOT downloaded):** `Qwen3-4B-Q4_K_M.gguf` is
  **2,497,280,256 bytes (2.33 GiB)**, SHA-256
  `7485fe6f11af29433bc51cab58009521f205840f5b4ae3a32fa7f92e8534fdf5`, licence
  **Apache-2.0** (Hugging Face API, 2026-12-22). It does **not** fit safely now:
  * Disk: downloading 2.33 GiB to LucidLink pushes the 3 GiB cache to its limit
    (+0.66 GiB on C:, evicting the 1.7B pages) and leaves C: around 9.6 GiB — below the
    10 GiB “defer large installations” threshold, before any download temp files.
  * RAM: 15.66 GB total; with WorkBuddy, Chrome (~1.8 GB), Docker/WSL, llama-server 1.7B
    (~1.9–2.9 GB) and the API, free physical RAM is **0.9–1.3 GB** and commit is
    25.8 / 27.7 GB. A 4B Q4 model needs ~3.5–4 GB RSS; it would thrash the pagefile.
  * Revisit when C: has ≥ 12 GiB free, the cache limit can be raised to ~4 GiB, and
    ≥ 4 GiB physical RAM is free with Chrome closed (or Docker stack stopped with owner
    approval). Benchmark procedure: `start_llm.py --model <path>` (extend the script) and
    the same `multilingual_acceptance.py`.
* **Docker (read-only diagnostics, untouched):** 22 images 13.61 GB (17 active, 748.8 MB
  reported reclaimable), 18 containers 1.975 GB (12 running; 6 stopped = 1.97 GB: the old
  `2026_12_15_23-13-28-*` stack, `aloco-desktop-08`, `aloco-local-07`,
  `supabase_edge_runtime_workspace`), 6 volumes 238.6 MB (all data preserved), build cache
  1.573 GB with 632.9 MB reclaimable. **Proposal only (needs approval):**
  `docker builder prune` (~633 MB) and removing the three stopped old-workspace/aloco
  containers (~1.97 GB); do not prune the Supabase stack containers or volumes.
* **Chrome (not touched):** 6.44 GB in `User Data` = ~3.08 GB cache-like (Service Worker
  caches 1.64 GB, Code Cache 0.69 GB, Cache 0.62 GB, crx/model caches) + ~3.36 GB profile
  data (Extensions 2.62 GB, WebStorage 259 MB, IndexedDB 127 MB, logins/history/cookies).
  Safe recovery: Chrome → Settings → Clear browsing data → Cached images and files
  (~3 GB); do not delete the profile or Extensions folders.
* **Other consumers:** WorkBuddy workspaces 3.66 GB (current 1.03; older spaces
  ForexTrading 899 MB, wallet-recovery 832 MB, aloco-node 578 MB, 2026_12_15 479 MB —
  report only), `.workbuddy-ai` 2.72 GB (1.59 GB sessions = private conversation data;
  do not upload/delete without approval), WorkBuddy install 1.33 GB (single version),
  npm cache ~1 MB, Temp 174 MB, project `.venv` 457 MB, `node_modules` 415 MB,
  `.next` 126 MB, `.mypy_cache` 34 MB.
* **Monitoring utility:** `python scripts/storage_monitor.py [--json]` (read-only;
  thresholds <15 GiB limited, <10 GiB defer, <5 GiB suspend; warns when the LucidLink
  cache is ≥90 % of its limit).
