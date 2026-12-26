"""Persistent Piper worker — one long-lived ``piper`` process reused across phrases.

WHY THIS EXISTS
    The legacy :class:`~provider_sdk.builtin.local_models.PiperTTS` path spawns a fresh
    piper process (and reloads the voice model) for EVERY phrase. On the owner machine that
    costs seconds per phrase. This module keeps ONE process alive and serialises synthesis
    requests through a bounded queue, so the model load is paid once.

PROTOCOL — verified against upstream ``OHF-Voice/piper1-gpl`` tag ``v1.9.2``
    (the installed ``piper-tts`` 1.9.2; ``src/piper_tts/__main__.py`` at that tag):

    * The CLI reads UTF-8 text lines from stdin and stays alive across lines.
    * With ``-d/--output-dir`` it writes ONE WAV file per non-empty line, named with a
      unique ``time.monotonic_ns()`` value, and logs ``Wrote <path>`` to stderr **after**
      the ``wave`` context manager closes the file — i.e. after the RIFF/data sizes have
      been patched. The "Wrote" line is therefore the explicit *completion* signal.
    * Because requests are serialized on this single process, the next "Wrote" line after
      submitting request N is request N's output: the explicit *association*.
    * ``--output-raw`` concatenates unframed PCM across lines (no boundaries) — rejected
      as a reuse protocol. ``-f -`` only flushes at EOF — also rejected.
    * Speed (``--length-scale``) and the voice model are fixed at spawn time; a request
      with a different voice or speed replaces the worker (a measured cold start).

    Rejected alternatives (documented for the record):
    * built-in HTTP server (``piper_tts.http_server``): needs the optional ``[http]``
      extra and a second listening service — not guaranteed installed, more lifecycle.
    * in-process ``piper_tts``/libpiper Python API: GPL-3.0 code linked into this
      process — forbidden by D-014 (subprocess-only licensing control).

SAFETY PROPERTIES
    * One worker process at a time (the owner runs one conversation at a time).
    * Bounded queue; overflow is a visible busy/timeout error, never unbounded memory.
    * Output is validated (RIFF framing, PCM format, sizes consistent with the payload)
      before it is handed back; a header alone never proves completeness.
    * Cancelled/interrupted generations are discarded by generation/future — stale audio
      can never be delivered to the next turn.
    * Temp WAVs live in a private directory under the SYSTEM temp (never LucidLink),
      are deleted after every request, and the directory is swept on start/stop.
    * No customer text is ever written to logs (piper's own INFO log only names files;
      ``--debug`` is never passed).
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import shutil
import struct
import sys
import tempfile
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..errors import ProviderTimeout, ProviderUnavailable

#: Completion polling granularity for the "Wrote" signal (seconds).
_POLL_S = 0.05
#: After a cancellation, how long the in-flight phrase may finish before the worker is
#: killed and restarted (discarding is cheaper than a cold restart while it is short).
CANCEL_GRACE_S = 5.0
#: Consecutive job failures before the worker is marked failed (bounded restarts).
MAX_CONSECUTIVE_FAILURES = 3
#: How many recent request measurements to keep for diagnostics.
METRIC_HISTORY = 8
#: Bounded recent engine log lines (never customer text — see module docstring).
LOG_HISTORY = 12


def piper_executable_ok(executable: str) -> bool:
    """True when the Piper command can be spawned (path or PATH lookup)."""
    return Path(executable).is_file() or shutil.which(executable) is not None


def piper_command(executable: str, *args: str) -> list[str]:
    """Build the argv for Piper; on Windows a .py launcher runs via this interpreter.

    Production Piper is a native ``piper.exe``; the .py branch keeps the simulated
    test engine and developer scripts usable on Windows too.
    """
    path = Path(executable)
    if os.name == "nt" and path.suffix.lower() == ".py":
        return [sys.executable, str(path), *args]
    return [executable, *args]


class WorkerBusy(Exception):
    """A preview/secondary request cannot take the worker right now."""


class PiperWorkerError(ProviderUnavailable):
    """Persistent-worker synthesis failed (engine exit, timeout, malformed output)."""


@dataclass(frozen=True, slots=True)
class WorkerSpec:
    """What a worker process is bound to — a mismatch replaces the worker."""

    executable: str
    model_path: str
    length_scale: float


@dataclass(slots=True)
class WavResult:
    """One completed synthesis: raw PCM payload plus verified audio metadata."""

    data: bytes
    sample_rate: int
    channels: int
    sample_width: int
    queue_wait_ms: float
    synth_ms: float


@dataclass(slots=True)
class _Job:
    text: str
    spec: WorkerSpec
    timeout_s: float
    preview: bool
    future: asyncio.Future[WavResult]
    enqueued_at: float = field(default_factory=time.monotonic)
    started_at: float | None = None
    cancelled_at: float | None = None
    generation: int = 0


def _parse_wav_payload(payload: bytes) -> tuple[int, int, int, int, int]:
    """Validate a completed WAV and return ``(rate, channels, width, data_off, data_size)``.

    Rejects anything whose framing is inconsistent with the bytes actually on disk — a
    file that is still open (sizes still zero) or truncated fails here even though its
    RIFF magic looked fine.
    """
    if len(payload) < 44 or payload[:4] != b"RIFF" or payload[8:12] != b"WAVE":
        raise PiperWorkerError("Piper output is not a RIFF/WAVE file", provider="piper")
    pos = 12
    rate = channels = width = bits = 0
    data_off = data_size = -1
    while pos + 8 <= len(payload):
        chunk_id = payload[pos : pos + 4]
        (chunk_size,) = struct.unpack_from("<I", payload, pos + 4)
        body = pos + 8
        if chunk_id == b"fmt ":
            if body + 16 > len(payload):
                raise PiperWorkerError("truncated fmt chunk in Piper output", provider="piper")
            audio_format, channels, rate, _byte_rate, _block_align, bits = struct.unpack_from(
                "<HHIIHH", payload, body
            )
            if audio_format != 1:
                raise PiperWorkerError(
                    f"Piper output is not PCM (format={audio_format})", provider="piper"
                )
            if bits % 8 == 0:
                width = bits // 8  # bytes per sample (fmt stores bits per sample)
        elif chunk_id == b"data":
            data_off, data_size = body, chunk_size
            break
        pos = body + chunk_size + (chunk_size & 1)
    if rate <= 0 or channels not in (1, 2) or width not in (1, 2, 3, 4):
        raise PiperWorkerError(
            f"Piper output has invalid audio metadata "
            f"(rate={rate}, channels={channels}, width={width})",
            provider="piper",
        )
    if data_off < 0 or data_size <= 0:
        # Sizes are patched by ``wave`` on close — zero/absent means the file was never
        # finished. "File exists" and "valid header" are NOT completion signals.
        raise PiperWorkerError("Piper output WAV is incomplete (no audio frames)", provider="piper")
    if data_off + data_size > len(payload):
        raise PiperWorkerError(
            f"Piper output WAV is truncated ({data_off + data_size} > {len(payload)} bytes)",
            provider="piper",
        )
    if width != 2:
        raise PiperWorkerError(
            f"Piper output is not 16-bit PCM ({bits}-bit)", provider="piper"
        )
    if data_size % (channels * width) != 0:
        raise PiperWorkerError("Piper output WAV data is not frame-aligned", provider="piper")
    return rate, channels, width, data_off, data_size


class _WorkerProcess:
    """One piper subprocess plus its stderr reader and per-worker temp directory."""

    def __init__(self, spec: WorkerSpec, temp_root: str | None) -> None:
        self.spec = spec
        self.generation = 0
        self.proc: asyncio.subprocess.Process | None = None
        self.temp_dir: Path = Path(
            tempfile.mkdtemp(prefix="aca-piper-", dir=temp_root or None)
        )
        #: "Wrote <path>" completions signalled by piper on stderr, in order.
        self.wrote_q: asyncio.Queue[Path] = asyncio.Queue()
        self.stderr_tail: deque[str] = deque(maxlen=LOG_HISTORY)
        self._reader: asyncio.Task[Any] | None = None
        self.started_at = 0.0
        self.first_success_at: float | None = None

    @property
    def alive(self) -> bool:
        return self.proc is not None and self.proc.returncode is None

    async def start(self) -> None:
        for stale in self.temp_dir.glob("*.wav"):  # only OUR identifiable files
            with contextlib.suppress(OSError):
                stale.unlink()
        self.started_at = time.monotonic()
        self.proc = await asyncio.create_subprocess_exec(
            *piper_command(
                self.spec.executable,
                "--model",
                self.spec.model_path,
                "--output-dir",
                str(self.temp_dir),
                "--length_scale",
                str(self.spec.length_scale),
            ),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        self._reader = asyncio.create_task(self._read_stderr())

    async def _read_stderr(self) -> None:
        proc = self.proc
        assert proc is not None and proc.stderr is not None
        while True:
            line = await proc.stderr.readline()
            if not line:
                break
            text = line.decode("utf-8", errors="replace").rstrip()
            # piper's INFO log is "Wrote <path>" — no customer text (never --debug).
            marker = "Wrote "
            idx = text.find(marker)
            if idx >= 0:
                path_text = text[idx + len(marker) :].strip().strip('"')
                with contextlib.suppress(Exception):
                    self.wrote_q.put_nowait(Path(path_text))
            else:
                self.stderr_tail.append(text[-200:])

    async def send_line(self, text: str) -> None:
        proc = self.proc
        if proc is None or proc.stdin is None or not self.alive:
            raise PiperWorkerError("Piper worker process is not running", provider="piper")
        proc.stdin.write((text + "\n").encode("utf-8"))
        try:
            await proc.stdin.drain()
        except (BrokenPipeError, ConnectionResetError, OSError) as exc:
            raise PiperWorkerError(f"Piper stdin broke: {exc}", provider="piper") from exc

    async def kill(self) -> None:
        """Hard-stop the process (timeout, cancellation grace exceeded, shutdown)."""
        proc = self.proc
        if proc is not None and proc.returncode is None:
            with contextlib.suppress(ProcessLookupError, OSError):
                proc.kill()
            with contextlib.suppress(Exception):
                await asyncio.wait_for(proc.wait(), timeout=2.0)
        await self.dispose()

    async def dispose(self) -> None:
        if self._reader is not None:
            self._reader.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await self._reader
            self._reader = None
        if self.proc is not None and self.proc.stdin is not None:
            with contextlib.suppress(Exception):
                self.proc.stdin.close()
        if self.proc is not None and self.proc.returncode is None:
            with contextlib.suppress(Exception):
                await asyncio.wait_for(self.proc.wait(), timeout=1.0)
        self.proc = None
        shutil.rmtree(self.temp_dir, ignore_errors=True)


class PiperWorkerManager:
    """Process-wide singleton owning at most one persistent piper worker.

    Provider instances are recreated per session/preview; this manager is NOT, so the
    worker (and its warm model) survives provider recreation — that is what makes reuse
    real on the application path rather than a class-level cache that never survives.
    """

    def __init__(self) -> None:
        self._queue: asyncio.Queue[_Job] = asyncio.Queue(maxsize=8)
        self._consumer: asyncio.Task[Any] | None = None
        self._worker: _WorkerProcess | None = None
        self._idle_handle: asyncio.TimerHandle | None = None
        self._idle_close_s = 300.0
        self._temp_root: str | None = None
        self._leases = 0
        self._state = "stopped"  # stopped | starting | ready | busy | dead | failed
        self._last_error: str | None = None
        self._last_voice: str | None = None
        self._restarts = 0
        self._consecutive_failures = 0
        self._interrupt_kills = 0
        self._cold_start_ms: float | None = None
        self._metrics: deque[dict[str, Any]] = deque(maxlen=METRIC_HISTORY)
        self._current_job: _Job | None = None
        self._bg_tasks: set[asyncio.Task[Any]] = set()

    # -- configuration / lifecycle -----------------------------------------------------

    def configure(self, *, idle_close_s: float | None = None, temp_root: str | None = None) -> None:
        if idle_close_s is not None and idle_close_s > 0:
            self._idle_close_s = float(idle_close_s)
        if temp_root:
            self._temp_root = temp_root

    def _ensure_consumer(self) -> None:
        if self._consumer is None or self._consumer.done():
            self._consumer = asyncio.create_task(self._consume())

    # -- leases (active conversation vs preview arbitration) ---------------------------

    def acquire_lease(self) -> int:
        self._leases += 1
        self._cancel_idle()
        return self._leases

    def release_lease(self) -> None:
        self._leases = max(0, self._leases - 1)
        if self._leases == 0:
            self._schedule_idle_close()

    # -- submission --------------------------------------------------------------------

    async def submit(
        self,
        *,
        text: str,
        spec: WorkerSpec,
        timeout_s: float,
        preview: bool = False,
    ) -> WavResult:
        if self._state == "failed":
            raise PiperWorkerError(
                f"Piper worker failed repeatedly ({self._last_error or 'unknown error'}). "
                "Restart the API to retry — bounded restarts were exhausted.",
                provider="piper",
            )
        if preview and self._leases > 0:
            active = self._worker.spec if self._worker is not None and self._worker.alive else None
            if active is not None and active != spec:
                raise WorkerBusy(
                    "A voice preview cannot take over the worker while an active "
                    "conversation is using a different voice."
                )
        self._ensure_consumer()
        self._cancel_idle()
        loop = asyncio.get_running_loop()
        future: asyncio.Future[WavResult] = loop.create_future()
        job = _Job(text=text, spec=spec, timeout_s=timeout_s, preview=preview, future=future)
        try:
            await asyncio.wait_for(self._queue.put(job), timeout=min(timeout_s, 5.0))
        except TimeoutError as exc:
            raise WorkerBusy(
                f"The speech worker queue is full ({self._queue.maxsize} pending requests)."
            ) from exc
        try:
            return await future
        except asyncio.CancelledError:
            # Barge-in / task cancellation: never let a cancelled generation complete
            # into the future, and tell the consumer to discard in-flight output.
            job.cancelled_at = time.monotonic()
            if not future.done():
                future.cancel()
            raise

    # -- consumer loop -----------------------------------------------------------------

    async def _consume(self) -> None:
        while True:
            job = await self._queue.get()
            if job.future.cancelled() or job.cancelled_at is not None:
                continue  # cancelled before it started — nothing to synthesise
            try:
                await self._run_job(job)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self._note_failure(exc)
                # The engine itself is fine unless it died: a malformed output fails
                # the request but must not leave diagnostics claiming "busy".
                if self._state == "busy":
                    self._state = (
                        "ready" if (self._worker is not None and self._worker.alive) else "dead"
                    )
                if not job.future.done():
                    job.future.set_exception(exc)
            finally:
                self._current_job = None
                if self._leases == 0 and self._queue.empty():
                    self._schedule_idle_close()

    def _note_failure(self, exc: Exception) -> None:
        self._last_error = str(exc)[:300]
        self._consecutive_failures += 1
        if self._consecutive_failures >= MAX_CONSECUTIVE_FAILURES:
            self._state = "failed"
            self._last_error = (
                f"{self._last_error} (failed {self._consecutive_failures} consecutive times — "
                "restart attempts bounded)"
            )

    async def _run_job(self, job: _Job) -> None:
        job.started_at = time.monotonic()
        queue_wait_ms = round((job.started_at - job.enqueued_at) * 1000, 2)
        await self._ensure_worker(job.spec)
        worker = self._worker
        assert worker is not None
        job.generation = worker.generation
        self._current_job = job
        self._state = "busy"

        # Private, bounded output directory: only our identifiable *.wav files.
        for stale in worker.temp_dir.glob("*.wav"):
            with contextlib.suppress(OSError):
                stale.unlink()

        await worker.send_line(job.text)

        path = await self._await_completion(job, worker)
        try:
            payload = path.read_bytes()
        except OSError as exc:
            raise PiperWorkerError(f"cannot read Piper output: {exc}", provider="piper") from exc
        with contextlib.suppress(OSError):
            path.unlink()  # completed/cancelled output never accumulates

        if job.future.cancelled() or job.cancelled_at is not None:
            return  # discarded: interrupted generation must not reach the caller

        rate, channels, width, _off, _size = _parse_wav_payload(payload)
        data = payload[_off : _off + _size]
        now = time.monotonic()
        synth_ms = round((now - (job.started_at or now)) * 1000, 2)
        if worker.first_success_at is None:
            worker.first_success_at = now
            self._cold_start_ms = round((now - worker.started_at) * 1000, 2)
            self._state = "ready"
        else:
            self._state = "ready"
        self._consecutive_failures = 0
        self._last_error = None
        self._metrics.append(
            {
                "queue_wait_ms": queue_wait_ms,
                "synth_ms": synth_ms,
                "bytes": len(data),
                "sample_rate": rate,
                "voice": job.spec.model_path,
                "at": now,
            }
        )
        job.future.set_result(
            WavResult(
                data=data,
                sample_rate=rate,
                channels=channels,
                sample_width=width,
                queue_wait_ms=queue_wait_ms,
                synth_ms=synth_ms,
            )
        )

    async def _await_completion(self, job: _Job, worker: _WorkerProcess) -> Path:
        """Wait for this request's explicit completion signal (serialized association)."""
        deadline = (job.started_at or time.monotonic()) + job.timeout_s
        while True:
            try:
                return await asyncio.wait_for(worker.wrote_q.get(), timeout=_POLL_S)
            except TimeoutError:
                pass
            now = time.monotonic()
            if not worker.alive:
                tail = "; ".join(worker.stderr_tail) or "no error output"
                code = worker.proc.returncode if worker.proc is not None else None
                raise PiperWorkerError(
                    f"Piper exited during synthesis (code {code}): {tail}",
                    provider="piper",
                )
            if job.cancelled_at is not None and now - job.cancelled_at > CANCEL_GRACE_S:
                # Engine has no cancel protocol: discard the obsolete output and
                # restart so the next turn never waits on it (cold start measured).
                self._interrupt_kills += 1
                self._restarts += 1
                await worker.kill()
                self._worker = None
                self._state = "dead"
                raise PiperWorkerError(
                    "synthesis discarded after interruption (worker restarted)",
                    provider="piper",
                )
            if now > deadline:
                self._restarts += 1
                await worker.kill()
                self._worker = None
                self._state = "dead"
                raise ProviderTimeout(
                    f"Piper produced no audio within {job.timeout_s}s", provider="piper"
                )

    # -- worker management -------------------------------------------------------------

    async def _ensure_worker(self, spec: WorkerSpec) -> None:
        if self._worker is not None and self._worker.alive and self._worker.spec == spec:
            return
        if self._worker is not None:
            await self._worker.kill()
            self._worker = None
            self._restarts += 1
        if not piper_executable_ok(spec.executable):
            raise PiperWorkerError(
                f"'{spec.executable}' executable not found", provider="piper"
            )
        if not Path(spec.model_path).is_file():
            raise PiperWorkerError(f"voice model not found: {spec.model_path}", provider="piper")
        self._state = "starting"
        worker = _WorkerProcess(spec, self._temp_root)
        try:
            await worker.start()
        except OSError as exc:
            with contextlib.suppress(Exception):
                shutil.rmtree(worker.temp_dir, ignore_errors=True)
            raise PiperWorkerError(f"cannot start Piper: {exc}", provider="piper") from exc
        self._worker = worker
        self._last_voice = Path(spec.model_path).stem

    def _schedule_idle_close(self) -> None:
        if self._idle_handle is not None or self._worker is None:
            return
        loop = asyncio.get_running_loop()
        self._idle_handle = loop.call_later(self._idle_close_s, self._idle_fire)

    def _idle_fire(self) -> None:
        self._idle_handle = None
        if self._leases == 0 and self._queue.empty() and self._current_job is None:
            task = asyncio.create_task(self._stop_worker())
            self._bg_tasks.add(task)
            task.add_done_callback(self._bg_tasks.discard)

    def _cancel_idle(self) -> None:
        if self._idle_handle is not None:
            self._idle_handle.cancel()
            self._idle_handle = None

    async def _stop_worker(self) -> None:
        worker, self._worker = self._worker, None
        if worker is not None:
            await worker.kill()
        if self._state not in ("failed", "stopped"):
            self._state = "stopped"

    async def shutdown(self) -> None:
        """Application shutdown: stop the worker, cancel queued jobs, remove temp files."""
        self._cancel_idle()
        while True:
            try:
                job = self._queue.get_nowait()
            except asyncio.QueueEmpty:
                break
            if not job.future.done():
                job.future.cancel()
        if self._consumer is not None:
            self._consumer.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await self._consumer
            self._consumer = None
        current, self._current_job = self._current_job, None
        if current is not None and not current.future.done():
            current.future.cancel()
        worker, self._worker = self._worker, None
        if worker is not None:
            await worker.kill()
        self._state = "stopped"

    # -- diagnostics -------------------------------------------------------------------

    @property
    def state(self) -> str:
        return self._state

    def snapshot(self) -> dict[str, Any]:
        """Compact diagnostics: mode/state/voice/recent error — never customer text."""
        worker = self._worker
        return {
            "state": self._state,
            "voice": self._last_voice,
            "generation": worker.generation if worker is not None else 0,
            "queue_depth": self._queue.qsize(),
            "queue_max": self._queue.maxsize,
            "leases": self._leases,
            "restarts": self._restarts,
            "interrupt_kills": self._interrupt_kills,
            "cold_start_ms": self._cold_start_ms,
            "last_error": self._last_error,
            "recent": list(self._metrics),
            "engine_log_tail": list(worker.stderr_tail) if worker is not None else [],
        }


_MANAGER: PiperWorkerManager | None = None


def get_piper_worker_manager() -> PiperWorkerManager:
    """The process-wide worker manager (created on first use)."""
    global _MANAGER
    if _MANAGER is None:
        _MANAGER = PiperWorkerManager()
    return _MANAGER


async def shutdown_piper_workers() -> None:
    """Best-effort application-shutdown hook (idempotent)."""
    global _MANAGER
    if _MANAGER is not None:
        with contextlib.suppress(Exception):
            await _MANAGER.shutdown()


def reset_piper_worker_manager_for_tests() -> None:
    """Drop the singleton so tests start from a clean manager (test-only)."""
    global _MANAGER
    _MANAGER = None


def resolve_mode(explicit: str | None = None) -> str:
    """Resolve the mode: constructor/DB override → env → persistent (default).

    ``PIPER_TTS_MODE=legacy`` keeps the verified spawn-per-phrase rollback path;
    unknown values also fall back to legacy, which never depends on worker state.
    """
    value = (explicit or os.environ.get("PIPER_TTS_MODE") or "persistent").strip().lower()
    return "persistent" if value == "persistent" else "legacy"


__all__ = [
    "CANCEL_GRACE_S",
    "MAX_CONSECUTIVE_FAILURES",
    "PiperWorkerError",
    "PiperWorkerManager",
    "WavResult",
    "WorkerBusy",
    "WorkerSpec",
    "get_piper_worker_manager",
    "reset_piper_worker_manager_for_tests",
    "resolve_mode",
    "shutdown_piper_workers",
]
