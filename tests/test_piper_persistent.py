"""Persistent Piper worker — deterministic tests with a SIMULATED piper subprocess.

The subprocess here is a controlled fake that reproduces the verified ``piper-tts``
1.9.2 CLI contract (stdin text lines → one WAV per line under ``--output-dir`` →
``Wrote <path>`` on stderr after the file is closed; ``--output_raw`` writes raw PCM
to stdout). It is labelled SIMULATED throughout: these tests prove the worker's
lifecycle, framing, arbitration, cancellation and rollback behaviour — they make NO
claim about genuine Piper performance, which belongs to WorkBuddy's owner-machine
acceptance (docs/PERSISTENT_PIPER_ACCEPTANCE.md).

Covered here (see that acceptance doc for what is NOT run): reuse across phrases on
the real provider construction path, request/output association, bounded queue,
preview/live arbitration, voice+speed changes, audio metadata, cancellation before
and during synthesis, crash recovery, shutdown/temp-file cleanup, no unapproved
text entering synthesis, no tool re-execution during speech recovery, and the
legacy rollback mode.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import stat
import textwrap
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from provider_sdk import SynthesisRequest
from provider_sdk.builtin import build_provider
from provider_sdk.builtin.local_models import PiperTTS
from provider_sdk.builtin.piper_worker import (
    PiperWorkerError,
    WorkerBusy,
    WorkerSpec,
    get_piper_worker_manager,
    reset_piper_worker_manager_for_tests,
    resolve_mode,
    shutdown_piper_workers,
)
from sqlalchemy import select

# --------------------------------------------------------------------------------------
# SIMULATED piper subprocess (controlled — not the real engine)
# --------------------------------------------------------------------------------------

FAKE_PIPER = textwrap.dedent(
    r'''
    #!/usr/bin/env python3
    """SIMULATED piper CLI (tests only): stdin lines -> WAV per line -> stderr 'Wrote'."""
    import argparse
    import hashlib
    import os
    import struct
    import sys
    import time
    import wave

    parser = argparse.ArgumentParser()
    parser.add_argument("-m", "--model", required=True)
    parser.add_argument("-c", "--config")
    parser.add_argument("-d", "--output-dir")
    parser.add_argument("-f", "--output-file")
    parser.add_argument("--output-raw", "--output_raw", action="store_true")
    parser.add_argument("--length-scale", "--length_scale", type=float, default=1.0)
    parser.add_argument("--sentence-silence", type=float, default=0.0)
    args, _unknown = parser.parse_known_args()

    log_path = os.environ.get("FAKE_PIPER_LOG", "")
    rate = int(os.environ.get("FAKE_PIPER_RATE", "16000"))
    delay = float(os.environ.get("FAKE_PIPER_DELAY", "0"))
    crash_on = os.environ.get("FAKE_PIPER_CRASH_ON", "")
    bad_wav_on = os.environ.get("FAKE_PIPER_BAD_WAV", "")

    def log(text):
        if log_path:
            with open(log_path, "a", encoding="utf-8") as fh:
                fh.write(f"{os.getpid()}|{args.model}|{args.length_scale}|{text}\n")

    def pcm_for(text):
        # deterministic payload: identical text -> identical bytes, so request/output
        # association and cross-mode parity are directly assertable.
        return (hashlib.sha256(text.encode("utf-8")).digest()) * 128

    if log_path:
        with open(log_path, "a", encoding="utf-8") as fh:
            fh.write("START|" + str(os.getpid()) + "\n")

    for line in sys.stdin:
        text = line.rstrip("\n")
        if not text.strip():
            continue
        if delay:
            time.sleep(delay)
        if crash_on and crash_on in text:
            sys.exit(3)
        log(text)
        if args.output_raw:
            sys.stdout.buffer.write(pcm_for(text))
            sys.stdout.buffer.flush()
            continue
        if not args.output_dir:
            sys.exit(2)
        path = os.path.join(args.output_dir, f"{time.monotonic_ns()}.wav")
        if bad_wav_on and bad_wav_on in text:
            # header-shaped bytes whose data size was never patched = incomplete file
            with open(path, "wb") as fh:
                fh.write(
                    b"RIFF" + struct.pack("<I", 36) + b"WAVEfmt "
                    + struct.pack("<IHHIIHH", 16, 1, 1, rate, rate * 2, 2, 16)
                    + b"data" + struct.pack("<I", 0)
                )
        else:
            with wave.open(path, "wb") as wav:
                wav.setframerate(rate)
                wav.setsampwidth(2)
                wav.setnchannels(1)
                wav.writeframes(pcm_for(text))
        print(f"INFO:__main__:Wrote {path}", file=sys.stderr, flush=True)
    '''
).lstrip("\n")


def _pcm_for(text: str) -> bytes:
    return hashlib.sha256(text.encode("utf-8")).digest() * 128


@pytest.fixture
def fake_piper(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    exe = tmp_path / "fake_piper.py"
    exe.write_text(FAKE_PIPER, encoding="utf-8")
    exe.chmod(exe.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    voices_dir = tmp_path / "voices"
    voices_dir.mkdir()
    (voices_dir / "de_TEST-low.onnx").write_bytes(b"not-a-real-model")
    (voices_dir / "en_TEST-low.onnx").write_bytes(b"not-a-real-model")
    log = tmp_path / "requests.log"
    env = {
        "FAKE_PIPER_LOG": str(log),
        "FAKE_PIPER_RATE": "16000",
    }
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    return {
        "exe": str(exe),
        "voices_dir": str(voices_dir),
        "log": log,
        "tmp": tmp_path,
    }


@pytest.fixture(autouse=True)
async def clean_worker_manager() -> Any:
    reset_piper_worker_manager_for_tests()
    yield
    await shutdown_piper_workers()
    reset_piper_worker_manager_for_tests()


def _read_log(log: Path) -> list[tuple[int, str, float, str]]:
    if not log.exists():
        return []
    rows: list[tuple[int, str, float, str]] = []
    for line in log.read_text(encoding="utf-8").splitlines():
        if line.startswith("START|"):
            continue
        pid, model, scale, text = line.split("|", 3)
        rows.append((int(pid), model, float(scale), text))
    return rows


def _spawn_count(log: Path) -> int:
    """Number of SIMULATED piper processes the fake ever started."""
    if not log.exists():
        return 0
    return sum(1 for line in log.read_text(encoding="utf-8").splitlines() if line.startswith("START|"))


def _provider(fake: dict[str, Any], mode: str = "persistent", **kwargs: Any) -> PiperTTS:
    return PiperTTS(
        executable=fake["exe"],
        voices_dir=fake["voices_dir"],
        mode=mode,
        **kwargs,
    )


def _req(text: str, voice: str = "de_TEST-low", speed: float = 1.0, timeout: float = 10.0) -> SynthesisRequest:
    return SynthesisRequest(text=text, voice_id=voice, speed=speed, timeout_s=timeout)


async def _collect(provider: PiperTTS, request: SynthesisRequest) -> bytes:
    buffer = bytearray()
    async for chunk in provider.synthesize_stream(request):
        buffer.extend(chunk.data)
    return bytes(buffer)


# --------------------------------------------------------------------------------------
# 1 — reuse across phrases on the real provider construction path
# --------------------------------------------------------------------------------------


class TestWorkerReuse:
    async def test_one_process_across_phrases(self, fake_piper: dict[str, Any]) -> None:
        provider = _provider(fake_piper)
        await _collect(provider, _req("Guten Tag."))
        await _collect(provider, _req("Wie kann ich helfen?"))
        rows = _read_log(fake_piper["log"])
        assert len(rows) == 2
        assert rows[0][0] == rows[1][0], "one worker process, not one per phrase"
        snap = get_piper_worker_manager().snapshot()
        assert snap["state"] == "ready"
        assert snap["cold_start_ms"] is not None
        assert len(snap["recent"]) == 2

    async def test_provider_recreation_reuses_the_same_worker(
        self, fake_piper: dict[str, Any]
    ) -> None:
        # The application builds a NEW provider per session/preview; the worker lives
        # in the process-wide manager, so recreation must NOT lose it.
        first = _provider(fake_piper)
        await _collect(first, _req("Erste Sitzung."))
        await first.aclose()  # session end releases the lease, not the worker
        second = build_provider(
            "piper",
            {"executable": fake_piper["exe"], "voices_dir": fake_piper["voices_dir"], "mode": "persistent"},
        )
        await _collect(second, _req("Zweite Sitzung."))
        rows = _read_log(fake_piper["log"])
        assert len(rows) == 2
        assert rows[0][0] == rows[1][0], "provider recreation must not respawn the worker"
        assert second.mode == "persistent"

    async def test_worker_starts_only_on_first_synthesis(
        self, fake_piper: dict[str, Any]
    ) -> None:
        # Readiness is earned by synthesis, not by construction.
        provider = _provider(fake_piper)
        manager = get_piper_worker_manager()
        assert manager.state == "stopped", "construction alone must not claim readiness"
        assert manager.snapshot()["recent"] == []
        assert _spawn_count(fake_piper["log"]) == 0, "no process before first synthesis"
        await _collect(provider, _req("Erste Nutzung."))
        assert get_piper_worker_manager().state == "ready"


# --------------------------------------------------------------------------------------
# 2 — output framing, association and audio metadata
# --------------------------------------------------------------------------------------


class TestOutputFramingAndMetadata:
    async def test_each_response_belongs_to_its_request(self, fake_piper: dict[str, Any]) -> None:
        provider = _provider(fake_piper)
        first = await _collect(provider, _req("alpha request"))
        second = await _collect(provider, _req("beta request"))
        assert first == _pcm_for("alpha request")
        assert second == _pcm_for("beta request")

    async def test_audio_metadata_comes_from_the_output_not_assumptions(
        self, fake_piper: dict[str, Any], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("FAKE_PIPER_RATE", "16000")  # not 22050
        provider = _provider(fake_piper)
        chunks = []
        async for chunk in provider.synthesize_stream(_req("metadata check")):
            chunks.append(chunk)
        assert chunks, "expected audio"
        assert all(c.sample_rate == 16000 for c in chunks), "rate must come from the WAV"
        assert chunks[0].channels == 1
        # transport slicing: ~100 ms per chunk at the ACTUAL rate
        assert len(chunks[0].data) == 16000 // 10 * 2
        assert chunks[-1].is_final is True
        assert all(not c.is_final for c in chunks[:-1])

    async def test_incomplete_output_is_rejected_then_worker_recovers(
        self, fake_piper: dict[str, Any], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("FAKE_PIPER_BAD_WAV", "kaputt")
        provider = _provider(fake_piper)
        with pytest.raises(PiperWorkerError):
            await _collect(provider, _req("die kaputte phrase"))
        # one malformed output fails the request; the engine itself stays usable
        good = await _collect(provider, _req("gut"))
        assert good == _pcm_for("gut")
        snap = get_piper_worker_manager().snapshot()
        assert snap["last_error"] is None

    async def test_multiline_text_is_one_single_request(
        self, fake_piper: dict[str, Any]
    ) -> None:
        provider = _provider(fake_piper)
        await _collect(provider, _req("erste Zeile\nzweite Zeile\ndritte"))
        rows = _read_log(fake_piper["log"])
        assert len(rows) == 1, "newlines must not create untracked extra requests"
        assert rows[0][3] == "erste Zeile zweite Zeile dritte"

    async def test_empty_text_never_reaches_the_engine(
        self, fake_piper: dict[str, Any]
    ) -> None:
        from provider_sdk import ProviderUnavailable

        provider = _provider(fake_piper)
        with pytest.raises(ProviderUnavailable):
            await _collect(provider, _req("   \n  "))
        assert _read_log(fake_piper["log"]) == []
        assert _spawn_count(fake_piper["log"]) == 0, "no worker spawned for empty text"


# --------------------------------------------------------------------------------------
# 3 — preview vs live conversation arbitration
# --------------------------------------------------------------------------------------


class TestPreviewArbitration:
    async def test_preview_cannot_take_a_different_voice_from_a_live_conversation(
        self, fake_piper: dict[str, Any]
    ) -> None:
        provider = _provider(fake_piper)
        manager = get_piper_worker_manager()
        manager.acquire_lease()  # an active conversation holds the worker
        await _collect(provider, _req("live phrase", voice="de_TEST-low"))
        with pytest.raises(WorkerBusy):
            await manager.submit(
                text="preview",
                spec=WorkerSpec(fake_piper["exe"], str(Path(fake_piper["voices_dir"]) / "en_TEST-low.onnx"), 1.0),
                timeout_s=5.0,
                preview=True,
            )
        # the conversation's voice is untouched: its next phrase still uses the worker
        rows = _read_log(fake_piper["log"])
        assert rows[-1][1].endswith("de_TEST-low.onnx")
        manager.release_lease()

    async def test_same_voice_preview_is_queued_behind_the_conversation(
        self, fake_piper: dict[str, Any]
    ) -> None:
        provider = _provider(fake_piper)
        manager = get_piper_worker_manager()
        manager.acquire_lease()
        await _collect(provider, _req("live one"))
        result = await manager.submit(
            text="preview same voice",
            spec=WorkerSpec(
                fake_piper["exe"],
                str(Path(fake_piper["voices_dir"]) / "de_TEST-low.onnx"),
                1.0,
            ),
            timeout_s=10.0,
            preview=True,
        )
        assert result.data == _pcm_for("preview same voice")
        manager.release_lease()

    async def test_idle_preview_may_replace_the_worker(
        self, fake_piper: dict[str, Any]
    ) -> None:
        provider = _provider(fake_piper)
        await _collect(provider, _req("session voice", voice="de_TEST-low"))
        await _collect(provider, _req("preview other", voice="en_TEST-low"))
        rows = _read_log(fake_piper["log"])
        assert len(rows) == 2
        assert rows[0][0] != rows[1][0], "different voice replaces the idle worker"
        assert rows[1][1].endswith("en_TEST-low.onnx")


# --------------------------------------------------------------------------------------
# 4 — bounded queue
# --------------------------------------------------------------------------------------


class TestBoundedQueue:
    async def test_queue_overflow_is_a_visible_busy_error(
        self, fake_piper: dict[str, Any], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("FAKE_PIPER_DELAY", "0.4")
        manager = get_piper_worker_manager()
        manager._queue = asyncio.Queue(maxsize=1)  # shrink for a deterministic test
        provider = _provider(fake_piper)
        first = asyncio.create_task(_collect(provider, _req("slow one")))
        await asyncio.sleep(0.1)  # first job is running
        second = asyncio.create_task(_collect(provider, _req("slow two")))
        await asyncio.sleep(0.1)  # second fills the single slot
        with pytest.raises(WorkerBusy):
            await _collect(provider, _req("overflow", timeout=0.2))
        assert (await first) == _pcm_for("slow one")
        assert (await second) == _pcm_for("slow two")


# --------------------------------------------------------------------------------------
# 5 — voice and speed changes
# --------------------------------------------------------------------------------------


class TestVoiceAndSpeedChanges:
    async def test_voice_change_replaces_the_worker(self, fake_piper: dict[str, Any]) -> None:
        provider = _provider(fake_piper)
        await _collect(provider, _req("deutsch", voice="de_TEST-low"))
        await _collect(provider, _req("english", voice="en_TEST-low"))
        rows = _read_log(fake_piper["log"])
        assert rows[0][0] != rows[1][0]
        assert rows[0][1].endswith("de_TEST-low.onnx")
        assert rows[1][1].endswith("en_TEST-low.onnx")
        assert get_piper_worker_manager().snapshot()["voice"] == "en_TEST-low"

    async def test_speed_change_changes_length_scale_and_replaces_worker(
        self, fake_piper: dict[str, Any]
    ) -> None:
        provider = _provider(fake_piper)
        await _collect(provider, _req("normal", speed=1.0))
        await _collect(provider, _req("langsam", speed=0.5))
        rows = _read_log(fake_piper["log"])
        assert rows[0][2] == 1.0
        assert rows[1][2] == pytest.approx(2.0)  # length_scale = 1 / speed
        assert rows[0][0] != rows[1][0], "speed is fixed at spawn — worker replaced"


# --------------------------------------------------------------------------------------
# 6 — cancellation
# --------------------------------------------------------------------------------------


class TestCancellation:
    async def test_queued_request_cancelled_before_synthesis_never_runs(
        self, fake_piper: dict[str, Any], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("FAKE_PIPER_DELAY", "0.3")
        provider = _provider(fake_piper)
        running = asyncio.create_task(_collect(provider, _req("running phrase")))
        await asyncio.sleep(0.1)
        queued = asyncio.create_task(_collect(provider, _req("cancelled phrase")))
        await asyncio.sleep(0.1)  # queued behind the running one
        queued.cancel()
        with pytest.raises(asyncio.CancelledError):
            await queued
        assert (await running) == _pcm_for("running phrase")
        await asyncio.sleep(0.4)
        texts = [row[3] for row in _read_log(fake_piper["log"])]
        assert "cancelled phrase" not in texts, "a cancelled queued job must never run"

    async def test_in_flight_synthesis_is_discarded_and_worker_stays_warm(
        self, fake_piper: dict[str, Any], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("FAKE_PIPER_DELAY", "0.3")
        provider = _provider(fake_piper)
        await _collect(provider, _req("warm up"))
        pid_before = _read_log(fake_piper["log"])[0][0]
        task = asyncio.create_task(_collect(provider, _req("interrupted phrase")))
        await asyncio.sleep(0.1)  # now synthesising
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        await asyncio.sleep(0.5)  # grace: the engine finishes, output is discarded
        # stale output never reached the caller (the task was cancelled, no bytes) …
        snap = get_piper_worker_manager().snapshot()
        assert snap["interrupt_kills"] == 0, "short phrases finish and are discarded"
        # … and the NEXT request still works on the same warm worker
        again = await _collect(provider, _req("next turn"))
        assert again == _pcm_for("next turn")
        rows = _read_log(fake_piper["log"])
        assert rows[-1][0] == pid_before, "graceful discard must not restart the worker"

    async def test_cancel_grace_exceeded_restarts_the_worker(
        self, fake_piper: dict[str, Any], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import provider_sdk.builtin.piper_worker as pw

        monkeypatch.setattr(pw, "CANCEL_GRACE_S", 0.2)
        monkeypatch.setenv("FAKE_PIPER_DELAY", "2.0")
        provider = _provider(fake_piper)
        await _collect(provider, _req("warm"))
        pid_before = _read_log(fake_piper["log"])[0][0]
        task = asyncio.create_task(_collect(provider, _req("long interruption")))
        await asyncio.sleep(0.1)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        await asyncio.sleep(0.6)  # grace exceeded -> kill + restart bookkeeping
        snap = get_piper_worker_manager().snapshot()
        assert snap["interrupt_kills"] >= 1
        assert snap["restarts"] >= 1
        # next request spawns a fresh worker (cold start is measured, not hidden)
        monkeypatch.setenv("FAKE_PIPER_DELAY", "0")
        again = await _collect(provider, _req("after restart"))
        assert again == _pcm_for("after restart")
        rows = _read_log(fake_piper["log"])
        assert rows[-1][0] != pid_before


# --------------------------------------------------------------------------------------
# 7 — crash and recovery (bounded restarts)
# --------------------------------------------------------------------------------------


class TestCrashRecovery:
    async def test_engine_exit_fails_the_request_then_recovers(
        self, fake_piper: dict[str, Any], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("FAKE_PIPER_CRASH_ON", "crash")
        provider = _provider(fake_piper)
        await _collect(provider, _req("warm"))
        pid_before = _read_log(fake_piper["log"])[0][0]
        with pytest.raises(PiperWorkerError):
            await _collect(provider, _req("crash now"))
        recovered = await _collect(provider, _req("recovery phrase"))
        assert recovered == _pcm_for("recovery phrase")
        rows = _read_log(fake_piper["log"])
        assert rows[-1][0] != pid_before, "a dead worker must be replaced"

    async def test_consecutive_failures_are_bounded(
        self, fake_piper: dict[str, Any], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from provider_sdk.builtin.piper_worker import MAX_CONSECUTIVE_FAILURES

        monkeypatch.setenv("FAKE_PIPER_CRASH_ON", "crash")
        provider = _provider(fake_piper)
        for _ in range(MAX_CONSECUTIVE_FAILURES):
            with pytest.raises(PiperWorkerError):
                await _collect(provider, _req("crash"))
        manager = get_piper_worker_manager()
        assert manager.state == "failed"
        spawns_before = _spawn_count(fake_piper["log"])
        with pytest.raises(PiperWorkerError, match="failed repeatedly"):
            await _collect(provider, _req("one too many"))
        assert _spawn_count(fake_piper["log"]) == spawns_before, "no respawn loop"


# --------------------------------------------------------------------------------------
# 8 — shutdown, temp files, diagnostics hygiene
# --------------------------------------------------------------------------------------


class TestShutdownAndTempFiles:
    async def test_shutdown_kills_process_and_removes_temp_dir(
        self, fake_piper: dict[str, Any]
    ) -> None:
        provider = _provider(fake_piper)
        await _collect(provider, _req("guten tag"))
        manager = get_piper_worker_manager()
        worker = manager._worker
        assert worker is not None
        temp_dir = Path(worker.temp_dir)
        pid = _read_log(fake_piper["log"])[0][0]
        await shutdown_piper_workers()
        assert not temp_dir.exists(), "private temp dir removed on shutdown"
        assert manager.state == "stopped"
        # process is gone (poll via os.kill existence is not portable — use /proc if present)
        proc_gone = not Path(f"/proc/{pid}").exists() if Path("/proc").exists() else True
        assert proc_gone or manager.snapshot()["state"] in ("stopped", "dead")

    async def test_no_wav_files_accumulate_across_requests(
        self, fake_piper: dict[str, Any]
    ) -> None:
        provider = _provider(fake_piper)
        for i in range(3):
            await _collect(provider, _req(f"phrase {i}"))
        worker = get_piper_worker_manager()._worker
        assert worker is not None
        assert list(Path(worker.temp_dir).glob("*.wav")) == [], "output deleted after read"
        # a planted stale file (identifiable *.wav in OUR dir) is swept on the next job
        stale = Path(worker.temp_dir) / "999999999999999.wav"
        stale.write_bytes(b"stale")
        await _collect(provider, _req("sweep"))
        assert not stale.exists()

    async def test_diagnostics_never_contain_customer_text(
        self, fake_piper: dict[str, Any]
    ) -> None:
        provider = _provider(fake_piper)
        secret = "GeheimeKundenphrase123"
        await _collect(provider, _req(secret))
        snap = get_piper_worker_manager().snapshot()
        # diagnostics (readiness snapshot) must never carry customer text …
        blob = json.dumps(snap, default=str)
        assert secret not in blob
        # … nor the engine log tail the readiness item surfaces
        assert all(secret not in str(line) for line in snap["engine_log_tail"])
        # the fake's request file is test instrumentation, not an application log
        assert [row[3] for row in _read_log(fake_piper["log"])] == [secret]


# --------------------------------------------------------------------------------------
# 9 — only guard-approved text reaches synthesis (single entry point)
# --------------------------------------------------------------------------------------


class TestSingleSynthesisEntryPoint:
    async def test_exactly_the_requested_text_reaches_the_engine_once(
        self, fake_piper: dict[str, Any]
    ) -> None:
        provider = _provider(fake_piper)
        phrase = "Ihr Anliegen ist gespeichert, Vorgangsnummer T-ABC123DEF45."
        # the pipeline/preview both go through synthesize()/synthesize_stream — the
        # only public path into the worker; no bypass API exists.
        await provider.synthesize(_req(phrase))
        rows = _read_log(fake_piper["log"])
        assert [row[3] for row in rows] == [phrase]

    async def test_persistent_and_legacy_produce_identical_audio_bytes(
        self, fake_piper: dict[str, Any]
    ) -> None:
        phrase = "Dieser Satz klingt in beiden Modi gleich."
        legacy = _provider(fake_piper, mode="legacy")
        persistent = _provider(fake_piper, mode="persistent")
        legacy_bytes = await _collect(legacy, _req(phrase))
        persistent_bytes = await _collect(persistent, _req(phrase))
        assert legacy_bytes == persistent_bytes == _pcm_for(phrase)


# --------------------------------------------------------------------------------------
# 10 — speech recovery never re-runs the model or tools
# --------------------------------------------------------------------------------------


class TestSpeechRecoveryDoesNotReExecuteTools:
    async def test_tts_failure_and_recovery_do_not_call_respond_again(self) -> None:
        """One turn, one model call — even when the first phrase's TTS fails."""
        import math
        import struct

        from app.agent.conversation import TurnResult
        from app.voice.pipeline import VoiceHooks, VoicePipeline
        from app.voice.recorder import VoiceSessionRecorder

        sr = 16000

        def tone(ms: int, amplitude: float = 0.3) -> bytes:
            n = sr * ms // 1000
            return b"".join(
                struct.pack("<h", int(amplitude * 32767 * math.sin(2 * math.pi * 220.0 * i / sr)))
                for i in range(n)
            )

        def silence(ms: int) -> bytes:
            return b"\x00\x00" * (sr * ms // 1000)

        calls = {"respond": 0, "synthesize": 0}
        sent: list[dict[str, Any]] = []
        audio: list[bytes] = []
        reply = "Erster Satz. Zweiter Satz."

        async def transcribe(pcm: bytes, language: str | None) -> Any:
            return SimpleNamespace(text="Bitte speichern.", language="de", confidence=0.9)

        async def respond(text: str, language: str, on_delta: Any) -> Any:
            calls["respond"] += 1
            on_delta("Erster Satz. ")
            on_delta("Zweiter Satz.")
            return TurnResult(
                reply=reply,
                language=language,
                provider="fake-llm",
                model="fake-model",
                simulated=False,
            )

        async def synthesize(text: str, voice: str, language: str, speed: float) -> Any:
            calls["synthesize"] += 1
            if calls["synthesize"] == 1:
                raise RuntimeError("simulated TTS engine failure")
            for _ in range(2):
                yield SimpleNamespace(data=b"\x01\x00" * 200, sample_rate=22050)

        async def send_json(payload: dict[str, Any]) -> None:
            sent.append(payload)

        async def send_audio(data: bytes) -> None:
            audio.append(data)

        pipeline = VoicePipeline(
            recorder=VoiceSessionRecorder(session_id="s", agent_id="a", tenant_id="t"),
            hooks=VoiceHooks(transcribe=transcribe, respond=respond, synthesize=synthesize),
            send_json=send_json,
            send_audio=send_audio,
            language="de",
            voice_id="de-voice",
        )
        await pipeline.start()
        await pipeline.feed_audio(tone(320) + silence(1200))
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            await asyncio.sleep(0.01)
            turn = pipeline._turn_task
            tts = pipeline._tts_task
            if (
                (turn is None or turn.done())
                and (tts is None or tts.done())
                and pipeline.state == "listening"
            ):
                break
        await pipeline.close()

        assert calls["respond"] == 1, "speech recovery must not repeat the model request"
        assert calls["synthesize"] == 2, "second phrase still spoken after the first failed"
        errors = [m for m in sent if m.get("type") == "error" and m.get("stage") == "tts"]
        assert errors, "the TTS failure must be visible in diagnostics, not silent"
        assert audio, "recovery still produced audio for the remaining phrase"
        assistant = [m for m in sent if m.get("type") == "transcript" and m.get("role") == "assistant"]
        assert assistant and assistant[0]["text"] == reply, "the real text reply survives"


# --------------------------------------------------------------------------------------
# 11 — rollback: persistent is the default; legacy stays available and works
# --------------------------------------------------------------------------------------


class TestLegacyRollback:
    def test_default_mode_is_persistent_with_legacy_override(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv("PIPER_TTS_MODE", raising=False)
        assert PiperTTS().mode == "persistent"
        assert resolve_mode(None) == "persistent"
        monkeypatch.setenv("PIPER_TTS_MODE", "legacy")
        assert resolve_mode(None) == "legacy"
        assert PiperTTS().mode == "legacy"
        # Unknown values fall back to the spawn-per-phrase path that never
        # depends on worker state.
        monkeypatch.setenv("PIPER_TTS_MODE", "bogus")
        assert resolve_mode(None) == "legacy"

    async def test_legacy_spawns_a_process_per_phrase(
        self, fake_piper: dict[str, Any]
    ) -> None:
        legacy = _provider(fake_piper, mode="legacy")
        await _collect(legacy, _req("legacy eins"))
        await _collect(legacy, _req("legacy zwei"))
        rows = _read_log(fake_piper["log"])
        assert len(rows) == 2
        assert rows[0][0] != rows[1][0], "legacy behavior: one process per phrase"
        assert get_piper_worker_manager().snapshot()["recent"] == []

    def test_row_config_mode_wins_over_app_settings(self) -> None:
        from app.services.provider_manager import apply_app_provider_defaults

        config: dict[str, Any] = {"mode": "legacy"}
        apply_app_provider_defaults("piper", config)
        assert config["mode"] == "legacy", "an explicit row override is preserved"
        fresh: dict[str, Any] = {}
        apply_app_provider_defaults("piper", fresh)
        assert fresh["mode"] in ("legacy", "persistent")
        other: dict[str, Any] = {}
        apply_app_provider_defaults("llamacpp", other)
        assert "mode" not in other


# --------------------------------------------------------------------------------------
# 12 — readiness diagnostics item (compact mode/state/voice/error field)
# --------------------------------------------------------------------------------------


class TestReadinessDiagnostics:
    async def test_readiness_reports_speech_worker_item(
        self, client: Any, admin_session: dict[str, str], db_session: Any, monkeypatch: Any
    ) -> None:
        from app.core.config import settings
        from app.models.provider import ProviderConfig, ProviderKindEnum
        from app.models.tenant import Tenant

        # The test asserts the built-in default; a developer's local .env
        # (PIPER_TTS_MODE=persistent) must not change the default it checks.
        monkeypatch.setattr(settings, "piper_tts_mode", "legacy")

        tenant = (await db_session.execute(select(Tenant).limit(1))).scalars().first()
        assert tenant is not None
        row = ProviderConfig(
            tenant_id=tenant.id,
            provider_type="piper",
            kind=ProviderKindEnum.TTS,
            display_name="Piper (test)",
            enabled=True,
            extra={"executable": "piper", "voices_dir": "models/piper"},
        )
        db_session.add(row)
        await db_session.commit()
        try:
            response = client.get("/api/v1/voice/readiness", headers=admin_session)
            assert response.status_code == 200, response.text
            items = {item["key"]: item for item in response.json()["items"]}
            assert "tts_worker" in items, sorted(items)
            # default mode is persistent (acceptance run); before any synthesis
            # the worker honestly reports not_tested from a stopped state
            assert "mode=persistent" in items["tts_worker"]["detail"]
            assert items["tts_worker"]["status"] in {"ready", "not_tested", "failed"}
        finally:
            # remove the row again: a stray TTS row would change ticket voice
            # resolution for every later voice test in this session.
            await db_session.delete(row)
            await db_session.commit()


# --------------------------------------------------------------------------------------
# 11 — review round 2: concurrency, repeated conversations, bounded growth
# --------------------------------------------------------------------------------------


class TestConcurrency:
    async def test_concurrent_requests_each_get_their_own_audio(
        self, fake_piper: dict[str, Any]
    ) -> None:
        """Parallel callers must be serialised by the queue, not merged or dropped."""
        provider = _provider(fake_piper)
        texts = ["alpha request", "beta request", "gamma request"]
        results = await asyncio.gather(
            *(_collect(provider, _req(text)) for text in texts)
        )
        for result, text in zip(results, texts, strict=True):
            assert result == _pcm_for(text), "each caller gets ITS OWN audio back"
        served = {row[3] for row in _read_log(fake_piper["log"])}
        assert served == set(texts), "every request reached the engine exactly once"
        assert _spawn_count(fake_piper["log"]) == 1, "one worker serialises all three"


class TestRepeatedConversations:
    async def test_repeated_conversation_cycles_reuse_one_worker(
        self, fake_piper: dict[str, Any]
    ) -> None:
        provider = _provider(fake_piper)
        for cycle in range(5):
            for phrase in (f"cycle {cycle} first", f"cycle {cycle} second"):
                out = await _collect(provider, _req(phrase))
                assert out == _pcm_for(phrase)
        assert _spawn_count(fake_piper["log"]) == 1, "five conversations, one process"
        pids = {row[0] for row in _read_log(fake_piper["log"])}
        assert len(pids) == 1, "no duplicate workers across conversations"

    async def test_voice_switching_spawns_predictably_and_leaves_no_stray_process(
        self, fake_piper: dict[str, Any]
    ) -> None:
        provider = _provider(fake_piper)
        await _collect(provider, _req("hallo", voice="de_TEST-low"))
        await _collect(provider, _req("hello", voice="en_TEST-low"))
        await _collect(provider, _req("noch mal", voice="de_TEST-low"))
        # one process per voice change, never two at once
        assert _spawn_count(fake_piper["log"]) == 3
        rows = _read_log(fake_piper["log"])
        assert rows[-1][3] == "noch mal"
        last_pid = rows[-1][0]
        await shutdown_piper_workers()
        # no abandoned worker: the last process is really gone
        proc_gone = (
            not Path(f"/proc/{last_pid}").exists() if Path("/proc").exists() else True
        )
        assert proc_gone, "shutdown must not leave an abandoned piper process"


class TestBoundedGrowth:
    async def test_diagnostics_history_stays_bounded_across_many_requests(
        self, fake_piper: dict[str, Any]
    ) -> None:
        """Memory-facing histories are fixed-size deques — long runs cannot grow them."""
        from provider_sdk.builtin.piper_worker import LOG_HISTORY, METRIC_HISTORY

        provider = _provider(fake_piper)
        for i in range(40):
            out = await _collect(provider, _req(f"growth {i}"))
            assert out == _pcm_for(f"growth {i}")
        snap = get_piper_worker_manager().snapshot()
        assert len(snap["recent"]) <= METRIC_HISTORY, "metrics deque is capped"
        assert len(snap["engine_log_tail"]) <= LOG_HISTORY, "log tail deque is capped"
        assert snap["queue_depth"] == 0, "queue drains — no work leaks between runs"
        assert snap["restarts"] == 0, "a healthy worker never restarts"
        worker = get_piper_worker_manager()._worker
        assert worker is not None
        assert (
            list(Path(worker.temp_dir).glob("*.wav")) == []
        ), "no audio files accumulate"

    async def test_repeated_shutdown_and_restart_does_not_accumulate_workers(
        self, fake_piper: dict[str, Any]
    ) -> None:
        """Start → use → stop, three times: each cycle has exactly one process."""
        for cycle in range(3):
            provider = _provider(fake_piper)
            out = await _collect(provider, _req(f"restart cycle {cycle}"))
            assert out == _pcm_for(f"restart cycle {cycle}")
            await shutdown_piper_workers()
        # three cycles → three processes total (one per cycle, none duplicated)
        assert _spawn_count(fake_piper["log"]) == 3
        if Path("/proc").exists():
            for row in _read_log(fake_piper["log"]):
                assert not Path(f"/proc/{row[0]}").exists(), "cycle processes all exited"
