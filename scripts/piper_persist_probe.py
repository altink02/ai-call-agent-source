#!/usr/bin/env python3
"""Opt-in feasibility probe for a PERSISTENT Piper speech process (Phase 3.1 §8).

WHY THIS EXISTS
    Per-phrase Piper synthesis in this project currently pays process/model
    start-up for every phrase (reported 2.5-5.5 s on the owner machine —
    piper-tts-server's README measurement of ``PiperVoice.load()``, not ours).
    The upstream ``piper1-gpl`` CLI reads text lines from stdin in a loop, so a
    single long-lived process MIGHT amortise that cost. This script measures
    whether it does — on the machine that matters (WorkBuddy's Windows box).

WHAT IT IS NOT
    * It does NOT download anything. It refuses to run unless you point it at
      an existing piper binary and an existing .onnx voice you already have.
    * It does NOT claim performance gains. It prints measurements; the
      conclusion belongs to whoever runs it on real hardware.
    * It does NOT wire anything into the product. No runtime imports this file.
    * It is single-worker by construction: one piper process, sequential
      phrases — the same <=1 active voice worker constraint the runtime has.
    * A separate process is NOT a licence exemption: piper1-gpl is GPL-3.0.
      Version + licence obligations are printed in the report header.

OPT-IN
    Running without the flag prints the explanation and exits 2 — an explicit
    local experiment on a machine the operator owns, never an automatic path::

        python scripts/piper_persist_probe.py --i-own-this-machine \\
            --bin C:\\piper\\piper.exe --voice C:\\piper\\voices\\de_DE-low.onnx

    Windows-native Python 3.10+ and a POSIX box both work; only stdlib is
    required (psutil is used for memory if installed, else skipped).
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import shutil
import struct
import subprocess
import sys
import time
import wave
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

OPT_IN_FLAG = "--i-own-this-machine"

DEFAULT_PHRASES = [
    "Guten Tag, wie kann ich Ihnen helfen?",
    "Ihr Termin ist am Donnerstag um vierzehn Uhr.",
    "Die Dauerwelle kostet fünfundsiebzig Euro.",
    "Ich habe Ihren Rückrufwunsch notiert, Vorgangsnummer T-ABC123DEF45.",
    "Dazu kann ich Ihnen keine verlässliche Auskunft geben.",
]


@dataclass
class Measurement:
    """One timing sample. ``kind`` distinguishes the phases we compare."""

    kind: str  # cold_start | first_phrase | warm_phrase | voice_swap | shutdown
    seconds: float
    detail: str = ""


@dataclass
class Report:
    piper_bin: str
    voice: str
    piper_version: str
    licence_note: str = (
        "piper1-gpl is GPL-3.0: running it as a separate process does NOT "
        "remove licence obligations for distribution. Record the exact "
        "version and its licence text with any shipped bundle."
    )
    wav_sample_rate: int | None = None
    wav_channels: int | None = None
    measurements: list[Measurement] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    verdict: str = ""


def _fail(message: str, code: int) -> None:
    print(message, file=sys.stderr)
    raise SystemExit(code)


def _piper_version(binary: str) -> str:
    try:
        proc = subprocess.run(
            [binary, "--version"], capture_output=True, text=True, timeout=30
        )
    except (OSError, subprocess.TimeoutExpired) as exc:  # pragma: no cover - host dependent
        return f"unknown ({exc})"
    out = (proc.stdout or proc.stderr or "").strip().splitlines()
    return out[0] if out else "unknown"


def _read_wav_header(payload: bytes) -> tuple[int | None, int | None, int | None]:
    """Parse RiffHeader minimally: returns (sample_rate, channels, data_bytes).

    The stdout stream of a looping piper process concatenates WAV segments; we
    only need the FIRST header to confirm the actual sample rate metadata
    instead of assuming one.
    """
    if len(payload) < 44 or payload[:4] != b"RIFF":
        return None, None, None
    try:
        with wave.open(_BytesReader(payload), "rb") as wav:
            return wav.getframerate(), wav.getnchannels(), wav.getnframes()
    except Exception:
        # fall back to manual parse of fmt chunk
        if payload[8:12] != b"WAVE":
            return None, None, None
        channels, rate = struct.unpack_from("<HI", payload, 22)
        return rate, channels, None


class _BytesReader:
    """file-like over bytes for wave.open (py3.12 wants a seekable stream)."""

    def __init__(self, data: bytes) -> None:
        self._data = data
        self._pos = 0

    def read(self, n: int = -1) -> bytes:
        if n < 0:
            chunk = self._data[self._pos :]
            self._pos = len(self._data)
            return chunk
        chunk = self._data[self._pos : self._pos + n]
        self._pos += len(chunk)
        return chunk

    def seek(self, pos: int, whence: int = 0) -> int:
        if whence == 0:
            self._pos = pos
        elif whence == 1:
            self._pos += pos
        else:
            self._pos = len(self._data) + pos
        self._pos = max(0, min(self._pos, len(self._data)))
        return self._pos

    def tell(self) -> int:
        return self._pos


def _read_available(stream: Any, timeout: float) -> bytes:
    """Read whatever arrives within ``timeout`` seconds (portable-ish)."""
    import selectors

    sel = selectors.DefaultSelector()
    sel.register(stream, selectors.EVENT_READ)
    chunks: list[bytes] = []
    deadline = time.monotonic() + timeout
    try:
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            if sel.select(timeout=remaining):
                chunk = os.read(stream.fileno(), 65536)
                if not chunk:
                    break
                chunks.append(chunk)
                # enough for a header + some audio: keep collecting briefly
                if sum(len(c) for c in chunks) > 8192:
                    deadline = min(deadline, time.monotonic() + 0.2)
    finally:
        sel.close()
    return b"".join(chunks)


def _rss_mb(pid: int) -> float | None:
    try:
        import psutil  # type: ignore[import-not-found]
    except Exception:
        return None
    try:
        return psutil.Process(pid).memory_info().rss / (1024 * 1024)
    except Exception:
        return None


def run_probe(args: argparse.Namespace) -> Report:
    binary = args.bin or os.environ.get("PIPER_BIN") or shutil.which("piper")
    if not binary or not Path(binary).exists():
        _fail(
            "No piper binary found. Point --bin or PIPER_BIN at an existing "
            "installation (nothing is downloaded by this script).",
            2,
        )
    voice = args.voice or os.environ.get("PIPER_VOICE")
    if not voice or not Path(voice).exists():
        _fail(
            "No voice model found. Point --voice or PIPER_VOICE at an existing "
            ".onnx voice file (nothing is downloaded by this script).",
            2,
        )

    report = Report(
        piper_bin=str(binary),
        voice=str(voice),
        piper_version=_piper_version(binary),
    )
    phrases = DEFAULT_PHRASES if args.phrases == 0 else [
        f"Testphrase Nummer {i + 1} für die Messung."
        for i in range(args.phrases)
    ]

    # ---------------- cold start: first spawn -> first audio bytes ----------------
    t0 = time.perf_counter()
    proc = subprocess.Popen(
        [binary, "-m", voice],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        bufsize=0,
    )
    assert proc.stdin is not None and proc.stdout is not None
    report.measurements.append(
        Measurement("cold_start", time.perf_counter() - t0, "spawn to ready")
    )
    rss_after_spawn = _rss_mb(proc.pid or 0)

    try:
        # ---------------- first phrase (model lazy-load inside piper) --------------
        t1 = time.perf_counter()
        proc.stdin.write((phrases[0] + "\n").encode("utf-8"))
        proc.stdin.flush()
        first = _read_available(proc.stdout, timeout=args.timeout)
        report.measurements.append(
            Measurement(
                "first_phrase",
                time.perf_counter() - t1,
                f"{len(first)} bytes",
            )
        )
        rate, channels, _ = _read_wav_header(first)
        report.wav_sample_rate, report.wav_channels = rate, channels
        if rate is None:
            report.notes.append(
                "first stdout block had no RIFF header — piper may be writing "
                "files instead of stdout on this build; see --help."
            )

        # ---------------- warm phrases (the persistent-process hypothesis) ---------
        for i, phrase in enumerate(phrases[1 : 1 + args.warm], start=2):
            t2 = time.perf_counter()
            proc.stdin.write((phrase + "\n").encode("utf-8"))
            proc.stdin.flush()
            payload = _read_available(proc.stdout, timeout=args.timeout)
            report.measurements.append(
                Measurement(
                    "warm_phrase",
                    time.perf_counter() - t2,
                    f"phrase {i}, {len(payload)} bytes",
                )
            )
            if not payload:
                report.notes.append(f"no audio within {args.timeout}s for phrase {i}")

        # ---------------- baseline: fresh process per phrase -----------------------
        if args.baseline:
            for i, phrase in enumerate(phrases[:2], start=1):
                t3 = time.perf_counter()
                proc2 = subprocess.run(
                    [binary, "-m", voice],
                    input=(phrase + "\n").encode("utf-8"),
                    capture_output=True,
                    timeout=args.timeout,
                )
                report.measurements.append(
                    Measurement(
                        "cold_start",
                        time.perf_counter() - t3,
                        f"baseline fresh-process phrase {i}, {len(proc2.stdout)} bytes",
                    )
                )

        # ---------------- voice swap cost (voice change = respawn by design) -------
        if args.voice_alt and Path(args.voice_alt).exists():
            proc.stdin.close()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
            t4 = time.perf_counter()
            proc3 = subprocess.Popen(
                [binary, "-m", args.voice_alt],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                bufsize=0,
            )
            assert proc3.stdin is not None and proc3.stdout is not None
            proc3.stdin.write((phrases[0] + "\n").encode("utf-8"))
            proc3.stdin.flush()
            _read_available(proc3.stdout, timeout=args.timeout)
            report.measurements.append(
                Measurement("voice_swap", time.perf_counter() - t4, "respawn with alt voice")
            )
            proc3.stdin.close()
            proc3.wait(timeout=5)

        # ---------------- cancellation: SIGINT mid-stream --------------------------
        if args.cancel:
            proc.stdin.write((phrases[0] * 40 + "\n").encode("utf-8"))
            proc.stdin.flush()
            time.sleep(0.05)
            t5 = time.perf_counter()
            proc.kill()  # hard stop — worst case the customer hears
            proc.wait(timeout=5)
            report.measurements.append(
                Measurement("shutdown", time.perf_counter() - t5, "kill mid-synthesis")
            )

        rss_end = _rss_mb(proc.pid or 0) if proc.poll() is None else rss_after_spawn
        if rss_after_spawn and rss_end:
            report.notes.append(
                f"RSS after spawn {rss_after_spawn:.1f} MB -> end {rss_end:.1f} MB "
                "(psutil; skipped if unavailable)"
            )
    finally:
        if proc.poll() is None:
            proc.kill()
            with contextlib.suppress(subprocess.TimeoutExpired):
                proc.wait(timeout=5)

    # ---------------- verdict: purely arithmetic, no marketing -------------------
    cold = [m.seconds for m in report.measurements if m.kind == "cold_start" and "baseline" not in m.detail]
    warm = [m.seconds for m in report.measurements if m.kind == "warm_phrase"]
    if cold and warm:
        delta = sum(cold) / len(cold) - sum(warm) / len(warm)
        report.verdict = (
            f"cold average {sum(cold) / len(cold):.3f}s vs warm average "
            f"{sum(warm) / len(warm):.3f}s (delta {delta:+.3f}s, "
            f"n_cold={len(cold)}, n_warm={len(warm)}). "
            "Interpretation and any product decision belong to the operator "
            "on the target machine — this script claims no gain."
        )
    else:
        report.verdict = "insufficient samples for a cold/warm comparison."
    return report


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if OPT_IN_FLAG not in argv:
        print(
            "REFUSED: this is an opt-in local feasibility experiment.\n"
            "Run it only on a machine you own, with your own piper binary and\n"
            "voice files, by adding the flag:\n"
            f"    python scripts/piper_persist_probe.py {OPT_IN_FLAG} --bin ... --voice ...\n"
            "No downloads are performed. No performance gain is claimed by "
            "this script; it only measures.",
            file=sys.stderr,
        )
        return 2
    argv.remove(OPT_IN_FLAG)

    parser = argparse.ArgumentParser(
        description="Persistent-Piper feasibility probe (opt-in, no downloads)."
    )
    parser.add_argument("--bin", default=None, help="existing piper executable")
    parser.add_argument("--voice", default=None, help="existing .onnx voice for the main process")
    parser.add_argument("--voice-alt", default=None, help="second voice, to time a voice swap")
    parser.add_argument("--phrases", type=int, default=0, help="0 = use the built-in phrase list")
    parser.add_argument("--warm", type=int, default=5, help="how many warm phrases to measure")
    parser.add_argument("--timeout", type=float, default=30.0, help="per-phrase audio timeout (s)")
    parser.add_argument("--baseline", action="store_true", help="also time fresh-process-per-phrase")
    parser.add_argument("--cancel", action="store_true", help="also time a hard mid-synthesis kill")
    parser.add_argument("--json", default=None, help="write the machine-readable report here")
    args = parser.parse_args(argv)

    report = run_probe(args)
    payload = asdict(report)
    print(json.dumps(payload, indent=2, ensure_ascii=False))
    if args.json:
        Path(args.json).write_text(
            json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8"
        )
        print(f"report written to {args.json}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
