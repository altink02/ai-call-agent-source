"""Energy VAD: speech start/end, click rejection, barge-in sensitivity."""

from __future__ import annotations

import math
import struct

from app.voice.vad import EnergyVad, VadConfig

SR = 16000
FRAME_MS = 20
FRAME_SAMPLES = SR * FRAME_MS // 1000


def tone(ms: int, amplitude: float = 0.3, freq: float = 220.0) -> bytes:
    n = SR * ms // 1000
    return b"".join(
        struct.pack("<h", int(amplitude * 32767 * math.sin(2 * math.pi * freq * i / SR)))
        for i in range(n)
    )


def silence(ms: int) -> bytes:
    return b"\x00\x00" * (SR * ms // 1000)


def make_vad(**overrides) -> EnergyVad:
    cfg = VadConfig(sample_rate=SR, **overrides)
    return EnergyVad(cfg)


def test_speech_start_and_end_with_audio() -> None:
    vad = make_vad()
    events = vad.feed(tone(300))
    assert [e.kind for e in events] == ["speech_start"]
    assert vad.in_speech
    events = vad.feed(silence(800))
    assert [e.kind for e in events] == ["speech_end"]
    end = events[0]
    assert len(end.audio) >= 300 * SR // 1000 * 2
    assert end.duration_ms >= 300


def test_short_click_is_discarded_not_transcribed() -> None:
    vad = make_vad(speech_start_ms=60, min_speech_ms=200)
    events = vad.feed(tone(60))
    assert [e.kind for e in events] == ["speech_start"]
    events = vad.feed(silence(800))
    assert [e.kind for e in events] == ["discarded"]


def test_quiet_audio_never_opens_the_microphone() -> None:
    vad = make_vad()
    assert vad.feed(silence(1000)) == []
    assert not vad.in_speech


def test_busy_sensitivity_requires_louder_speech() -> None:
    vad = make_vad()
    medium = tone(400, amplitude=0.03)  # above 0.018 idle threshold, below 0.018/0.55
    assert vad.feed(medium, sensitivity=0.55) == []
    vad2 = make_vad()
    events = vad2.feed(medium, sensitivity=1.0)
    assert events and events[0].kind == "speech_start"


def test_flush_ends_open_utterance() -> None:
    vad = make_vad()
    vad.feed(tone(300))
    events = vad.flush()
    assert [e.kind for e in events] == ["speech_end"]
    assert vad.flush() == []


def test_max_utterance_forces_end() -> None:
    vad = make_vad(max_utterance_ms=400, silence_ms=650)
    events = vad.feed(tone(700))
    kinds = [e.kind for e in events]
    assert "speech_start" in kinds
    assert "speech_end" in kinds


def test_onset_instrumentation_spans() -> None:
    """V2 §8: detection spans are measured from the first loud frame."""
    vad = make_vad()
    start = vad.feed(tone(300))[0]
    assert start.kind == "speech_start"
    assert start.onset_to_start_ms is not None
    assert start.onset_to_start_ms >= 0

    end = vad.feed(silence(800))[0]
    assert end.kind == "speech_end"
    assert end.onset_to_end_ms is not None
    assert end.onset_to_end_ms >= 0
    # both spans share the same onset instant, so the end span is the larger one
    assert end.onset_to_end_ms >= start.onset_to_start_ms
