"""Voice pipeline with injected fakes: streaming turn, barge-in, stale audio, failures."""

from __future__ import annotations

import asyncio
import math
import struct
import time
from types import SimpleNamespace
from typing import Any

from app.agent.conversation import TurnResult
from app.voice.pipeline import VoiceHooks, VoicePipeline
from app.voice.recorder import VoiceSessionRecorder

SR = 16000


def tone(ms: int, amplitude: float = 0.3) -> bytes:
    n = SR * ms // 1000
    return b"".join(
        struct.pack("<h", int(amplitude * 32767 * math.sin(2 * math.pi * 220.0 * i / SR)))
        for i in range(n)
    )


def silence(ms: int) -> bytes:
    return b"\x00\x00" * (SR * ms // 1000)


class Harness:
    def __init__(
        self,
        *,
        stt_text: str = "Guten Tag, wann haben Sie offen?",
        reply: str = "Wir sind bis 14 Uhr geöffnet. Kann ich sonst helfen?",
        stream_chunks: list[str] | None = None,
        simulated: bool = False,
        blocked_reason: str | None = None,
        stt_error: Exception | None = None,
        tts_error: Exception | None = None,
        tts_delay: float = 0.0,
        chunks_per_phrase: int = 2,
        streaming_allowed: bool = True,
    ) -> None:
        self.sent: list[dict[str, Any]] = []
        self.audio: list[bytes] = []
        self.recorder = VoiceSessionRecorder(session_id="sess-1", agent_id="agent-1", tenant_id="tenant-1")
        self.calls: list[str] = []
        self.respond_cancelled = False
        self.stt_text = stt_text
        self.reply = reply
        self.stream_chunks = stream_chunks or [reply]
        self.simulated = simulated
        self.blocked_reason = blocked_reason
        self.stt_error = stt_error
        self.tts_error = tts_error
        self.tts_delay = tts_delay
        self.chunks_per_phrase = chunks_per_phrase

        async def transcribe(pcm: bytes, language: str | None) -> Any:
            self.calls.append("stt")
            if self.stt_error is not None:
                raise self.stt_error
            return SimpleNamespace(text=self.stt_text, language="de", confidence=0.91)

        async def respond(text: str, language: str, on_delta: Any) -> Any:
            self.calls.append("llm")
            try:
                for chunk in self.stream_chunks:
                    on_delta(chunk)
                    await asyncio.sleep(0.005)
                return TurnResult(
                    reply=self.reply,
                    language=language,
                    provider="fake-llm",
                    model="fake-model",
                    simulated=self.simulated,
                    blocked_reason=self.blocked_reason,
                )
            except asyncio.CancelledError:
                self.respond_cancelled = True
                raise

        async def synthesize(text: str, voice_id: str, language: str, speed: float) -> Any:
            if self.tts_error is not None:
                raise self.tts_error
            for _ in range(self.chunks_per_phrase):
                if self.tts_delay:
                    await asyncio.sleep(self.tts_delay)
                yield SimpleNamespace(data=b"\x01\x00" * 200, sample_rate=22050)

        async def send_json(payload: dict[str, Any]) -> None:
            self.sent.append(payload)

        async def send_audio(data: bytes) -> None:
            self.audio.append(data)

        self.pipeline = VoicePipeline(
            recorder=self.recorder,
            hooks=VoiceHooks(transcribe=transcribe, respond=respond, synthesize=synthesize),
            send_json=send_json,
            send_audio=send_audio,
            language="de",
            voice_id="de_DE-thorsten-medium",
            streaming_allowed=streaming_allowed,
        )

    def kinds(self, kind: str) -> list[dict[str, Any]]:
        return [e for e in self.sent if e.get("type") == kind]

    def states(self) -> list[str]:
        return [e["state"] for e in self.kinds("state")]

    async def start(self) -> None:
        await self.pipeline.start()

    async def speak(self, text: str = "hallo", *, tail_ms: int = 1200) -> None:
        await self.pipeline.feed_audio(tone(320) + silence(tail_ms))

    async def wait_idle(self, timeout: float = 3.0) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            await asyncio.sleep(0.01)
            turn = self.pipeline._turn_task
            tts = self.pipeline._tts_task
            if (
                (turn is None or turn.done())
                and (tts is None or tts.done())
                and self.pipeline.state == "listening"
            ):
                await asyncio.sleep(0.02)
                return
        raise AssertionError(
            f"pipeline did not become idle (state={self.pipeline.state}, sent={self.sent[-5:]})"
        )

    async def wait_state(self, state: str, timeout: float = 3.0) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.pipeline.state == state:
                return
            await asyncio.sleep(0.01)
        raise AssertionError(f"state {state!r} not reached (state={self.pipeline.state})")


async def test_full_turn_streams_transcript_and_audio() -> None:
    h = Harness()
    await h.start()
    assert h.states() == ["listening"]

    await h.speak()
    await h.wait_idle()

    assert h.calls[:2] == ["stt", "llm"]
    user = [e for e in h.kinds("transcript") if e["role"] == "user"]
    assistant = [e for e in h.kinds("transcript") if e["role"] == "assistant"]
    assert user and user[0]["text"] == "Guten Tag, wann haben Sie offen?"
    assert assistant and assistant[0]["text"] == h.reply
    assert assistant[0]["simulated"] is False
    assert assistant[0]["provider"] == "fake-llm"
    assert len(h.audio) == 4  # 2 sentences x 2 chunks
    audio_meta = h.kinds("audio")
    assert [a["utt"] for a in audio_meta] == [1, 1, 1, 1]
    assert h.kinds("audio_end")[-1]["utt"] == 1
    assert h.kinds("turn_metrics"), "latency metrics must be emitted"
    states = h.states()
    assert "understanding" in states and "thinking" in states and "speaking" in states
    assert states[-1] == "listening"
    kinds = [e["kind"] for e in h.recorder.events]
    assert "user_transcript" in kinds and "assistant_transcript" in kinds and "first_audio" in kinds


async def test_barge_in_stops_audio_and_blocks_stale_chunks() -> None:
    h = Harness(
        reply="Dies ist ein sehr langer erster Satz. Und ein zweiter langer Satz. Und ein dritter.",
        stream_chunks=[
            "Dies ist ein sehr langer erster Satz. ",
            "Und ein zweiter langer Satz. ",
            "Und ein dritter.",
        ],
        tts_delay=0.03,
        chunks_per_phrase=6,
    )
    await h.start()
    await h.speak()
    await h.wait_state("speaking")
    audio_before = len(h.audio)
    assert audio_before >= 1

    # Customer starts talking while the assistant is speaking.
    await h.pipeline.feed_audio(tone(260))
    stops = h.kinds("audio_stop")
    assert stops, "barge-in must send audio_stop"
    assert stops[-1]["reason"] == "barge_in"
    first_stop_utt = stops[-1]["utt"]
    count_at_stop = len(h.audio)
    await asyncio.sleep(0.15)
    assert len(h.audio) == count_at_stop, "no stale audio may be sent after audio_stop"
    assert h.respond_cancelled or h.pipeline.state in ("listening", "speaking")

    # The new utterance becomes the next user turn.
    h.stt_text = "Und samstags?"
    await h.pipeline.feed_audio(silence(1200))
    await h.wait_idle()
    assistant = [e for e in h.kinds("transcript") if e["role"] == "assistant"]
    assert assistant[-1]["text"] == h.reply
    assert assistant[-1]["utt"] > first_stop_utt
    assert h.recorder.events and any(e["kind"] == "interrupted" for e in h.recorder.events)


async def test_client_barge_in_and_owner_stop() -> None:
    h = Harness(tts_delay=0.03, chunks_per_phrase=8)
    await h.start()
    await h.speak()
    await h.wait_state("speaking")
    await h.pipeline.on_client_barge_in()
    assert h.kinds("audio_stop")[-1]["reason"] == "client_barge_in"
    count = len(h.audio)
    await asyncio.sleep(0.15)
    assert len(h.audio) == count

    await h.wait_idle()
    await h.speak()
    await h.wait_state("speaking")
    await h.pipeline.stop_playback()
    assert h.kinds("audio_stop")[-1]["reason"] == "owner_stop"
    count = len(h.audio)
    await asyncio.sleep(0.15)
    assert len(h.audio) == count
    assert any(e["kind"] == "playback_stopped" for e in h.recorder.events)


async def test_simulated_reply_is_never_spoken() -> None:
    h = Harness(simulated=True, reply="Scripted answer.", streaming_allowed=False)
    await h.start()
    await h.speak()
    await h.wait_idle()
    assert h.audio == [], "a simulated reply must never be synthesised in voice"
    errors = h.kinds("error")
    assert errors and errors[-1]["stage"] == "llm"
    assert "simulated" in errors[-1]["message"].lower()


async def test_model_not_connected_is_reported_without_audio() -> None:
    h = Harness(blocked_reason="model_not_connected", reply="")
    await h.start()
    await h.speak()
    await h.wait_idle()
    assert h.audio == []
    err = h.kinds("error")[-1]
    assert err["code"] == "model_not_connected"
    assert "AI Models" in err["message"]
    assert h.pipeline.state == "listening"


async def test_stt_failure_is_reported_and_recovers() -> None:
    h = Harness(stt_error=RuntimeError("whisper model missing"))
    await h.start()
    await h.speak()
    await h.wait_idle()
    err = h.kinds("error")[-1]
    assert err["stage"] == "stt" and "whisper model missing" in err["message"]
    assert not h.kinds("transcript")
    assert h.audio == []
    assert h.pipeline.state == "listening"


async def test_tts_failure_is_reported_but_text_reply_survives() -> None:
    h = Harness(tts_error=RuntimeError("piper executable not found"))
    await h.start()
    await h.speak()
    await h.wait_idle()
    assert [e for e in h.kinds("transcript") if e["role"] == "assistant"]
    err = h.kinds("error")[-1]
    assert err["stage"] == "tts" and "piper" in err["message"]
    assert h.audio == []
    assert h.pipeline.state == "listening"


async def test_empty_transcript_does_not_call_the_model() -> None:
    h = Harness(stt_text="")
    await h.start()
    await h.speak()
    await h.wait_idle()
    assert h.kinds("transcript_empty")
    assert "llm" not in h.calls
    assert h.audio == []


async def test_latency_payload_includes_vad_and_transport_spans() -> None:
    """V2 §8: detection + first-frame transport spans reach turn_metrics."""
    h = Harness()
    await h.start()
    await h.speak()
    await h.wait_idle()

    metrics = h.kinds("turn_metrics")
    assert metrics, "turn_metrics must be emitted"
    # the final metrics message (after audio_end) carries every span
    payload = metrics[-1]
    # VAD detection: first loud frame → utterance end (measured, not configured)
    assert payload.get("vad_onset_to_end_ms") is not None
    # server-side transport write for the first audio frame
    assert payload.get("first_audio_send_ms") is not None
    # pre-existing spans still present
    assert payload.get("stt_ms") is not None
    assert payload.get("first_audio_ms") is not None
    assert payload.get("tts_startup_ms") is not None
