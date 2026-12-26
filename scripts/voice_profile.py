#!/usr/bin/env python3
"""Percentile report over captured voice turn metrics (V2 §8).

Input is JSON, either:

* a list of ``turn_metrics``-style span dicts, or
* a recorder transcript dict (``GET /voice/sessions/{id}/transcript``) — its
  ``events`` list is scanned for dicts that carry a ``first_audio_ms`` or
  ``total_ms`` key.

Usage:
    python scripts/voice_profile.py capture.json
    cat capture.json | python scripts/voice_profile.py -

Prints count/p50/p95/max per span and a bottleneck ranking by p50. Every value
comes from the capture; nothing is interpolated beyond percentile selection.
`playback_audible_ms` is the browser's scheduled start — an ESTIMATE of
audible onset; physical speaker output is never measured (owner acceptance).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

#: Spans in pipeline order — used for the bottleneck ranking.
SPAN_ORDER = [
    "end_of_turn_ms",
    "vad_onset_to_end_ms",
    "stt_ms",
    "retrieval_ms",
    "prompt_ms",
    "validation_ms",
    "ttft_ms",
    "generation_ms",
    "tool_ms",
    "tts_startup_ms",
    "first_audio_ms",
    "first_audio_send_ms",
    "total_ms",
    "playback_arrival_ms",
    "playback_queue_ms",
    "playback_audible_ms",
    "interrupt_ms",
]


def _load(path: str) -> Any:
    if path == "-":
        return json.loads(sys.stdin.read())
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _extract_rows(data: Any) -> list[dict[str, Any]]:
    if isinstance(data, list):
        return [row for row in data if isinstance(row, dict)]
    if isinstance(data, dict):
        events = data.get("events")
        if isinstance(events, list):
            rows: list[dict[str, Any]] = []
            for event in events:
                if not isinstance(event, dict):
                    continue
                is_server_metrics = "first_audio_ms" in event or "total_ms" in event
                is_client_metrics = event.get("type") in (
                    "playback_metrics",
                    "playback_started",
                )
                # server turn metrics + client-reported playback spans
                if is_server_metrics or is_client_metrics:
                    rows.append(event)
            return rows
    raise SystemExit("unsupported input: expected a list of metrics or a transcript dict")


def _percentile(values: list[float], pct: float) -> float:
    ordered = sorted(values)
    if not ordered:
        raise ValueError("empty")
    index = min(len(ordered) - 1, max(0, round(pct / 100 * (len(ordered) - 1))))
    return ordered[index]


def main() -> None:
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    rows = _extract_rows(_load(sys.argv[1]))
    if not rows:
        raise SystemExit("no metric rows found in the capture")

    spans: dict[str, list[float]] = {}
    for row in rows:
        for key in SPAN_ORDER:
            value = row.get(key)
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                spans.setdefault(key, []).append(float(value))

    header = f"{'span':28} {'n':>4} {'p50':>10} {'p95':>10} {'max':>10}"
    print(header)
    print("-" * len(header))
    ranking: list[tuple[float, str]] = []
    for key in SPAN_ORDER:
        values = spans.get(key)
        if not values:
            continue
        p50 = _percentile(values, 50)
        p95 = _percentile(values, 95)
        print(f"{key:28} {len(values):>4} {p50:>10.1f} {p95:>10.1f} {max(values):>10.1f}")
        ranking.append((p50, key))

    print("\nbottleneck ranking (by p50, ms):")
    for p50, key in sorted(ranking, reverse=True):
        print(f"  {p50:>9.1f}  {key}")

    if "playback_audible_ms" in spans:
        print(
            "\nnote: playback_audible_ms is the browser's scheduled start "
            "(estimated audible onset) — physical speaker output is not measured."
        )

    first = spans.get("first_audio_ms") or spans.get("total_ms")
    if first:
        p50 = _percentile(first, 50)
        p95 = _percentile(first, 95)
        verdict = "MEETS TARGET" if (3000 <= p50 <= 5000 and p95 < 8000) else "below target"
        print(f"\nfirst-audio p50={p50:.0f} ms p95={p95:.0f} ms → {verdict}")
        print("targets: median 3000–5000 ms, p95 < 8000 ms")


if __name__ == "__main__":
    main()
