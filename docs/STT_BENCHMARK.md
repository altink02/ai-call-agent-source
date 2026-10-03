# STT Benchmark

**Status: methodology defined, no measurements taken.**

Same caveat as [`VOICE_BENCHMARK.md`](VOICE_BENCHMARK.md): no speech model has been downloaded or
run on this machine, so **no word error rate appears below**. What follows is the evaluation plan,
the model shortlist with its licence posture, and an explicit statement of what is unknown.

---

## 1. Why there are no numbers

The build machine has 4 threads, 7.7 GB RAM, ~1.6 GB free, and no CUDA GPU. Downloading and running
Whisper-class models is possible in principle on CPU — but not at conversational latency, and not
alongside an LLM and a TTS engine.

More importantly, **a WER measured on the wrong hardware against a synthetic corpus would be worse
than no measurement**, because it would look authoritative. The procedure below is designed so that
whoever runs it on adequate hardware produces a result that means something.

---

## 2. Candidate models

From the platform's licence catalogue (`app/core/licensing.py`, 24 models tracked):

| Model | Code licence | Weights licence | Commercial | Attribution | Risk | Languages |
|---|---|---|---|---|---|---|
| **faster-whisper** | MIT | MIT | Yes | No | LOW | Multilingual |
| **whisper** | MIT | MIT | Yes | No | LOW | Multilingual |
| **whisper-cpp** | MIT | MIT | Yes | No | LOW | Multilingual |
| **sherpa-onnx** | Apache-2.0 | **per-model** | Yes | **Yes** | MEDIUM | Depends on model |
| **parakeet-tdt-0.6b-v3** | CC-BY-4.0 | CC-BY-4.0 | Yes | **Yes** | MEDIUM | **No Albanian** |

### Assessment

**`faster-whisper` is the primary candidate.** MIT code, MIT weights, no attribution requirement,
and a CTranslate2 backend that is materially faster than reference Whisper. The cleanest licence
position of any capable multilingual STT model.

**`parakeet-tdt-0.6b-v3` is rejected for Albanian specifically** — not on licence (CC-BY-4.0 permits
commercial use) but because it has no Albanian support, and Albanian is a primary target language
for this platform. It remains a viable candidate for German and English.

**`sherpa-onnx` is the Albanian candidate.** The runtime is Apache-2.0 and the platform already
depends on it. The catch, stated in the catalogue entry itself:

> Runtime is Apache-2.0; each bundled model needs its own audit.

That is the real work. `sherpa-onnx` ships many models with different licences; the runtime licence
tells you nothing about the weights you load. **Each Albanian model must be audited individually
before commercial use.** This is tracked as an open item in
[`THIRD_PARTY_LICENSE_AUDIT.md`](THIRD_PARTY_LICENSE_AUDIT.md).

### Rejected outright

| Model | Reason |
|---|---|
| **MMS-TTS `sqi` / `deu`** | Licence-blocked — see the audit |
| **F5-TTS** | MIT code, **CC-BY-NC-4.0 weights** — non-commercial. The classic trap. |
| **XTTS-v2** | Licence-blocked |
| **TEN VAD** | Agora clauses forbid multi-tenant deployment |

Note that MMS was *the* obvious Albanian option. Its rejection is why Albanian STT is the hardest
part of this project's language matrix.

---

## 3. Metrics

### 3.1 Word Error Rate (primary)

```
WER = (Substitutions + Deletions + Insertions) / Total reference words
```

**Must be reported per language**, never pooled. A pooled WER across German, Albanian and English
hides the fact that one language may be unusable.

### 3.2 Character Error Rate (secondary)

For Albanian, CER matters as much as WER. Albanian has digraphs (`dh`, `th`, `xh`, `sh`, `zh`, `ll`,
`rr`, `gj`, `nj`) that a model trained mostly on English may segment incorrectly. A model can have
tolerable WER while mangling the orthography in ways that break downstream entity extraction.

### 3.3 Domain-specific accuracy

General WER is not the number that matters operationally. These are:

| Category | Example | Why it matters |
|---|---|---|
| **Phone numbers** | "+49 170 1234567" | Getting this wrong calls the wrong person |
| **Digits** | "zwei drei vier" vs "234" | Order IDs, dates, amounts |
| **Proper nouns** | Company and street names | Entity extraction |
| **Dates and times** | "am dritten März um halb zehn" | Appointment booking |
| **Spelled-out letters** | "A wie Anton" | Name capture |
| **Albanian digraphs** | `th`, `dh`, `xh`, `gj`, `nj` | Orthography integrity |

Report these **separately**. A model at 8% general WER that gets phone numbers wrong 30% of the
time is not a good model for this application.

### 3.4 Real-time factor (RTF)

```
RTF = processing_time / audio_duration
```

RTF < 1.0 is required for realtime. Must be measured **per language** and **at the target
concurrency**, because a GPU shared across 8 calls has a very different RTF than one serving a
single stream.

### 3.5 End-of-utterance latency contribution

STT does not just transcribe — it must *finalise* fast enough for the turn detector. Measure
time-from-speech-end to final-transcript, not total transcription time. A model that streams
interim results quickly but finalises slowly produces an agent that feels hesitant.

---

## 4. Evaluation corpus

**Do not use a synthetic corpus.** TTS-generated test audio measures how well a model transcribes
another TTS model, not how well it transcribes people.

Requirements:

| Requirement | Target |
|---|---|
| Languages | German, Albanian, English |
| Speakers per language | ≥ 10 |
| Speaker diversity | Age, gender, accent — including non-native |
| Audio | Real telephone audio, 8 kHz μ-law where possible |
| Duration | ≥ 30 minutes per language |
| Conditions | Quiet, noisy, compressed, clipped |
| Reference | Human-verified transcript, double-checked |

**The 8 kHz requirement matters.** Telephone audio is narrowband. A model that scores well on 16 kHz
studio audio can degrade significantly on the μ-law 8 kHz stream an actual call delivers. Benchmark
on the audio you will actually receive.

### Albanian specifically

Albanian has two major dialect groups — **Tosk** (south, basis of standard Albanian) and **Gheg**
(north, including Kosovo). Standard Albanian is Tosk-based, but a Kosovo caller speaks Gheg.

**The corpus must include both**, and results must be reported separately. A model that scores well
on standard Albanian and poorly on Gheg will fail Kosovo callers — and Kosovo is a target market
for this platform (`XK` is one of the seven configured jurisdictions).

---

## 5. Procedure

### 5.1 Prepare

```bash
python scripts/dev.py setup
# Download models into ./models (gitignored)
# Configure the STT provider in the dashboard or via POST /api/v1/providers
```

### 5.2 Run

```bash
# Per-language, per-model
for model in faster-whisper sherpa-onnx; do
  for lang in de sq en; do
    # transcribe corpus, compute WER/CER
  done
done
```

The runner does not exist yet — `benchmarks/stt/` is an empty directory.

### 5.3 Report

Every published result must state:

- Model name **and** quantisation / size variant (e.g. `large-v3`, `medium`, `int8`)
- Hardware (CPU, GPU, VRAM)
- Audio conditions (sample rate, codec, noise)
- Corpus size, speaker count, dialect breakdown
- Whether the corpus was real or synthetic — **if synthetic, say so prominently**
- Concurrency level
- RTF at each concurrency level

---

## 6. Expected results

Predictions to test. Not conclusions.

| Prediction | Reasoning | Confidence |
|---|---|---|
| German WER < English WER | Whisper was trained on large German corpora; German is well-resourced | Medium |
| Albanian WER is the worst of the three | Least training data of the three | **High** |
| Gheg WER > Tosk WER | Standard Albanian is Tosk-based | **High** |
| Telephone audio degrades all languages | 8 kHz narrowband loses phonemic detail | High |
| `sherpa-onnx` beats Whisper on Albanian | Purpose-built models often beat generalists on low-resource languages | Medium |
| Digits are the worst category everywhere | Homophones, no context | **High** |

**The Albanian predictions are the ones that matter.** Albanian is a primary target language, and it
is the one where the model landscape is weakest — compounded by MMS-TTS `sqi` being licence-blocked,
which removed the most obvious option.

If Albanian WER turns out to be unacceptable, the realistic paths are:

1. Fine-tune an MIT-licensed Whisper variant on Albanian audio
2. Use `sherpa-onnx` with an Albanian model **after auditing that specific model's weights licence**
3. Accept degraded Albanian and route Albanian calls to a human — an honest product decision

---

## 7. Status summary

| Component | Status |
|---|---|
| Model licence catalogue (24 models) | **Built** |
| Seven models refused by the licence gate | **Enforced in CI** |
| STT provider interface | **Built** |
| `ScriptedSTT` simulation provider | **Built** |
| **Any real STT model** | **Not downloaded** |
| Evaluation corpus | **Does not exist** |
| `benchmarks/stt/` runner | **Empty directory** |
| **Any WER / CER / RTF measurement** | **Not performed** |

**No STT accuracy claim in this repository is measured.** Every language-support statement elsewhere
in these docs is about *licence* and *declared capability*, not about measured accuracy.
