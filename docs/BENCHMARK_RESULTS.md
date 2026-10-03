# Benchmark Results

**This file is generated** by `python scripts/dev.py benchmark`. Do not edit by hand.

It reports **text-mode agent turn latency only**. No voice latency was measured, and none
is reported. The methodology for measuring voice lives in
[`VOICE_BENCHMARK.md`](VOICE_BENCHMARK.md) — this file is the results of what could
actually be run.

---

## Machine

| Item | Value |
|---|---|
| CPU | Intel64 Family 6 Model 126 Stepping 5, GenuineIntel |
| Cores | 4 (estimated) physical / 4 threads |
| RAM | 7.7 GB total, 1.22 GB free |
| GPU | Intel(R) UHD Graphics |
| Hardware profile | `cpu-only` |
| Python | 3.13.14 on Windows |

## What was measured

- **Pipeline:** text-mode agent turn — prompt assembly, provider routing, tool loop,
  persistence
- **Language:** `de`
- **Runs requested:** 10, **failed:** 0
- **Source of the numbers:** `CallMetric` rows written inside the service, so the figures
  exclude HTTP/ASGI overhead. Wall-clock is reported separately and does include it.

## Per-stage latency

| Stage | n | p50 (ms) | p90 (ms) | p95 (ms) | p99 (ms) | max (ms) |
|---|---|---|---|---|---|---|
| `turn` | 55 | 249.62 | 259.04 | 265.62 | 292.84 | 292.84 |

**End-to-end turn:** n=55, p50=249.62 ms, p90=259.04 ms, p95=265.62 ms, p99=292.84 ms.

**Wall clock** (includes in-process HTTP): mean 1226.59 ms, max 1294.82 ms across 10 runs.

> p95 end-to-end turn latency is 266 ms, within the conversational budget.

## Not measured — voice pipeline

**No voice latency was measured.** There is no audio path in this build: no capture, no VAD,
no STT, no TTS, no jitter buffer, no transport.

| Prerequisite | Satisfied | Detail |
|---|---|---|
| CUDA-capable GPU | **no** | 1 GPU(s) detected, none usable for inference |
| >= 16 GB RAM | **no** | 7.7 GB detected |
| Model weights downloaded | **no** | no weights under data/benchmark-models/ |
| LiveKit configured | **no** | LIVEKIT_URL / LIVEKIT_API_KEY unset |
| Voice worker implemented | **no** | scaffold only — 6 Python file(s), all empty |

5 prerequisite(s) unsatisfied, so a voice measurement is impossible on
this machine. No number is reported, because any number would be fiction.

## Reproducing

```bash
python scripts/dev.py benchmark --runs 10 --language de --write
```

The benchmark uses its own database (`data/benchmark.db`) so a run never touches
`data/dev.db`. Pass `--fresh` to start from an empty metrics table.
