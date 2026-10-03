# Voice Benchmark

**Status: methodology defined, no measurements taken.**

This document specifies *how* to benchmark the realtime voice pipeline and records why no results
appear below. It is not a placeholder — it is a test plan someone with adequate hardware can
execute, plus an honest statement of what is missing.

---

## 1. Why there are no numbers

The build machine:

```
CPU      Intel Core i3-1005G1 @ 1.20 GHz — 4 cores / 4 threads
RAM      7.7 GB total, ~1.6 GB free
GPU      Intel UHD Graphics — integrated, no CUDA, 0 GB VRAM
Profile  CPU_ONLY   (the spec's weakest profile is A; this is below it)
```

`detect_hardware()` reports, verbatim:

```
warning: Only 4 threads and 7.7 GB RAM detected. Local LLM + STT + TTS will not run at
         conversational latency on this machine.
warning: GPU Intel(R) UHD Graphics is an integrated Intel adapter with no CUDA support — it
         cannot accelerate LLM/STT/TTS inference.
recommended_concurrent_calls = 1
```

A voice benchmark requires, at minimum:

1. A running LiveKit server (WebRTC transport)
2. A local STT model loaded
3. A local TTS model loaded
4. A local LLM loaded
5. All four running **simultaneously**, within the latency budget

Items 2–4 alone exceed the free RAM. **No benchmark was run, and no latency figure for the voice
path appears anywhere in this repository.**

Any number in this project's documentation labelled "latency" refers to the **text-mode turn
pipeline** (`GET /api/v1/calls/metrics/latency`), which is measured and real — and is not a voice
measurement.

---

## 2. The latency budget

The target is conversational: a caller must not perceive a pause. The platform's own threshold,
encoded in `apps/api/app/api/v1/calls.py`, is **1500 ms p95** for end-to-end turn latency:

```python
if e2e.p95 > 1500:
    notes.append(
        f"p95 end-to-end turn latency is {e2e.p95:.0f} ms, above the 1500 ms conversational "
        "comfort threshold. Check whether an external LLM provider is in the path."
    )
```

The budget breaks down as follows. These are **targets**, not measurements.

| Stage | Target p95 | Notes |
|---|---|---|
| VAD detects end of speech | 50 ms | Frame-level, cheap |
| Turn-detection confirmation | 150 ms | Adaptive pause + semantic heuristic |
| STT finalisation | 300 ms | Whisper-small class on GPU |
| LLM first token | 400 ms | Local 7B quantised, warm |
| LLM full response | — | Streamed; TTS starts on first sentence |
| TTS first audio byte | 250 ms | Streaming TTS |
| Network / jitter buffer | 150 ms | Depends on transport and geography |
| **Total to first audio** | **≤ 1300 ms** | Leaves 200 ms headroom under the 1500 ms gate |

The budget is dominated by LLM first-token and STT. This is why the spec's hardware profiles exist:
on CPU-only, STT alone can exceed the entire budget.

---

## 3. What to measure

### 3.1 Per-stage latency

The platform records `CallMetric` rows keyed by `stage`, and
`GET /api/v1/calls/metrics/latency` reports p50/p90/p95/p99 per stage. Today only these stages are
produced, from the text pipeline:

| Stage | Produced by | Exists now |
|---|---|---|
| `turn` | Text conversation loop | **Yes** |
| `tool:<name>` | Tool executor | **Yes** |
| `vad` | Voice pipeline | **No** |
| `stt` | Voice pipeline | **No** |
| `llm` | Voice pipeline | **No** |
| `tts` | Voice pipeline | **No** |
| `eou` | Voice pipeline | **No** |

The voice-worker must emit the missing stages through the same `CallMetric` mechanism. The reporting
endpoint already aggregates by stage, so **no reporting changes are needed** — only producers.

### 3.2 Percentile methodology

Percentiles use **nearest-rank**, not interpolation:

```python
def _percentiles(values: list[float]) -> dict[str, float]:
    if not values:
        return {"p50": 0.0, "p90": 0.0, "p95": 0.0, "p99": 0.0, "mean": 0.0, "max": 0.0}
    # Nearest-rank: with a handful of samples an interpolated percentile would be a fiction.
```

This is deliberate. With 20 samples, an interpolated p99 invents a value between the largest two
observations. Nearest-rank reports an observation that actually occurred.

**Reporting rule:** when there are no samples, the endpoint returns `null` for the percentiles and a
note explaining the absence — never `0.0`. A percentile with no samples is undefined, and reporting
`0` would look like excellent performance.

### 3.3 Other metrics

| Metric | Why it matters |
|---|---|
| **Barge-in latency** | How long after the caller starts speaking before the agent stops. Too slow = the agent talks over people. |
| **False-interruption rate** | How often the agent stops for a noise (cough, "mm-hm"). Too high = unusable. |
| **Turn-detection accuracy** | Correct end-of-utterance vs premature cutoff, per language. |
| **Time to first audio** | The number a caller actually perceives. |
| **Jitter / packet loss tolerance** | Quality degradation under adverse network conditions. |
| **Concurrent calls per node** | The capacity-planning number. |
| **Memory per concurrent call** | Determines how many calls fit before OOM. |

---

## 4. Benchmark procedure

Run this on a machine with a CUDA GPU and ≥16 GB RAM.

### 4.1 Prepare

```bash
python scripts/dev.py setup
docker compose -f infra/docker/docker-compose.yml --profile voice up -d
docker compose -f infra/docker/docker-compose.yml --profile app   up -d
docker compose -f infra/docker/docker-compose.yml --profile gpu   up -d   # local LLM

docker compose --profile app run --rm api alembic upgrade head
```

### 4.2 Warm the models

First inference includes model load and CUDA graph capture, which can be **10–50× slower** than
steady state. Discard the first N calls:

```bash
for i in $(seq 1 5); do curl -s -X POST .../api/v1/calls/simulate ... > /dev/null; done
```

**A benchmark that does not state its warm-up procedure is not reproducible.**

### 4.3 Measure

```bash
# Text pipeline (works today)
curl -s "http://127.0.0.1:8000/api/v1/calls/metrics/latency?window_hours=1" | jq

# Voice pipeline — requires the voice-worker, which is NOT BUILT
```

### 4.4 Sample size

Report p99 only with **≥100 samples per stage**. Below that, report p50/p90/p95 and state the sample
count. A p99 from 20 samples is the maximum wearing a costume.

### 4.5 Report conditions

Every published result must state:

- CPU and GPU model
- RAM
- Model names **and quantisation** (e.g. "Qwen3-7B Q4_K_M")
- Concurrency level
- Sample count per stage
- Warm-up procedure
- Whether any provider was external

---

## 5. Scenarios that must be measured

The spec requires 40 voice regression scenarios. They are defined
(`app/services/evaluation.py`: 20 German, 10 Albanian, 10 English) but the **runner is not built**.

| Scenario class | Examples | What it stresses |
|---|---|---|
| Short confirmation | "Ja." / "Po." / "Yes." | Turn detection on one-word replies |
| Long compound sentence | Multi-clause German with trailing `und` | Premature cutoff — **the highest-risk case** |
| Interruption / barge-in | Caller talks over the agent | Barge-in latency |
| Background noise | TV, traffic, another speaker | VAD false positives |
| Digit sequences | Phone numbers, order IDs | STT accuracy on digits |
| Code-switching | German sentence with an Albanian word | Language detection |
| Silence / hesitation | "Hmm… also…" | False end-of-turn |
| Numbers and dates | "am dritten März" | STT and TTS normalisation |

The **trailing-conjunctive** case is the one the architecture was specifically designed for. The
layered turn detector suppresses end-of-utterance on trailing connectives (`und`, `dhe`, `and`), so
a caller who pauses mid-sentence is not cut off. That design has never been measured against a real
caller.

---

## 6. Expected bottlenecks

Predictions to test, not conclusions:

| Prediction | Reasoning | How to falsify |
|---|---|---|
| LLM first-token dominates | A 7B model on GPU still needs 200–600 ms for the first token | Measure the `llm` stage in isolation |
| STT is the CPU bottleneck | Whisper-class models are compute-heavy; CPU inference is 10–30× slower | Run STT-only on CPU vs GPU |
| TTS is the most forgiving | Streaming TTS starts audio before the sentence completes | Measure time-to-first-audio-byte |
| Concurrency scales sub-linearly | GPU memory bandwidth is shared across calls | Measure 1/2/4/8 concurrent calls |
| Albanian is the weakest language | Fewer training hours than German or English | Compare per-language STT WER (§[STT_BENCHMARK.md](STT_BENCHMARK.md)) |

The Albanian prediction is the one to watch. It is a primary target language for this platform and
has the least model support.

---

## 7. What exists vs what does not

| Component | Status |
|---|---|
| Latency instrumentation (`CallMetric`) | **Built** |
| Percentile reporting with honest nulls | **Built** |
| 1500 ms p95 threshold and advisory note | **Built** |
| 40 evaluation scenarios (20 DE / 10 SQ / 10 EN) | **Defined** |
| Rule-based scenario scoring | **Built** |
| Voice worker emitting `vad`/`stt`/`llm`/`tts` stages | **Not built** |
| Voice scenario runner | **Not built** |
| `benchmarks/run_benchmark.py` | **Not built** — `scripts/dev.py benchmark` references a missing file |
| Any voice measurement | **Not performed** |

**The measurement apparatus is ready and the subjects are missing.** When the voice-worker exists,
it needs only to write `CallMetric` rows for the new stages and the existing reporting endpoint will
aggregate them correctly.
