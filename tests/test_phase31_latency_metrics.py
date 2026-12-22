"""Phase 3.1 — latency instrumentation (measured, never guessed).

Covers the turn-metrics breakdown (end-of-turn detection, prompt build, TTS
startup, interrupt → audio_stop), the stable-prefix message assembly that lets
a llama.cpp slot reuse its evaluated prompt, and the VAD's measured silence
window. Simulated engines; the real numbers must come from the owner machine
(procedure: docs/PHASE_3_1_ACCEPTANCE.md).
"""

from __future__ import annotations

from dataclasses import replace as dc_replace

import pytest
from app.agent.prompt import build_messages
from app.voice.vad import EnergyVad, VadConfig

try:  # pytest may expose tests/ as a package or as a plain root (namespace vs direct)
    from tests.voice.test_pipeline import Harness
except ImportError:  # pragma: no cover - path layout fallback
    from voice.test_pipeline import Harness


@pytest.mark.asyncio
async def test_turn_metrics_include_phase31_breakdown() -> None:
    h = Harness(tts_delay=0.005)
    inner = h.pipeline.hooks.respond

    async def respond_with_latency(text: str, language: str, on_delta):  # type: ignore[no-untyped-def]
        turn = await inner(text, language, on_delta)
        turn.latency.update(
            {
                "retrieval_ms": 5.0,
                "prompt_ms": 12.5,
                "usage_prompt_tokens": 900,
                "usage_completion_tokens": 42,
                "generation_ms": 810.0,
            }
        )
        return turn

    h.pipeline.hooks = dc_replace(h.pipeline.hooks, respond=respond_with_latency)
    await h.start()
    await h.speak()
    await h.wait_idle()

    metrics = h.kinds("turn_metrics")
    assert metrics, h.sent
    first = metrics[0]
    # measured conversation-core breakdown
    assert first["retrieval_ms"] == 5.0
    assert first["prompt_ms"] == 12.5
    assert first["usage_prompt_tokens"] == 900
    assert first["usage_completion_tokens"] == 42
    # measured pipeline stages
    assert first["end_of_turn_ms"] is not None and first["end_of_turn_ms"] >= 0
    assert first["tts_startup_ms"] is not None and first["tts_startup_ms"] >= 0
    assert first["stt_ms"] is not None
    assert first["ttft_ms"] is not None
    assert first["first_audio_ms"] is not None
    assert first["total_ms"] is not None


@pytest.mark.asyncio
async def test_interrupt_emits_measured_audio_stop() -> None:
    h = Harness(tts_delay=0.5, chunks_per_phrase=6)
    await h.start()
    await h.speak()
    await h.wait_state("speaking")
    await h.pipeline.interrupt(reason="test_interrupt")
    stops = h.kinds("interrupt_metrics")
    assert stops, h.sent
    assert stops[-1]["reason"] == "test_interrupt"
    assert isinstance(stops[-1]["audio_stop_ms"], (int, float))
    assert stops[-1]["audio_stop_ms"] >= 0
    # recorded on the in-memory session (no audio) for later audit
    events = [e for e in h.recorder.events if e.get("kind") == "interrupted"]
    assert events and isinstance(events[-1].get("audio_stop_ms"), (int, float))
    # no stale audio after the interruption
    await h.wait_idle()
    assert h.pipeline.state == "listening"


def test_build_messages_keeps_system_prefix_stable() -> None:
    from provider_sdk import ChatMessage as CM

    system = "SYSTEM PROMPT — identical every turn"
    history = [CM.user("Hallo"), CM.assistant("Guten Tag!"), CM.user("Was kostet X?")]

    first = build_messages(system, history, turn_context="[A] 89 EUR")
    second = build_messages(system, history, turn_context="[B] andere Quelle")

    # The system message must be byte-identical — that is what a prompt cache keys on.
    assert first[0].content == second[0].content == system
    # Knowledge rides the current (last) user message only.
    assert "[A] 89 EUR" in first[-1].content
    assert "[B] andere Quelle" in second[-1].content
    assert "[A]" not in second[-1].content
    # Stored history is untouched: no knowledge leaks into past turns.
    assert history[-1].content == "Was kostet X?"


def test_build_messages_attaches_knowledge_behind_tool_loop_messages() -> None:
    from provider_sdk import ChatMessage as CM

    system = "S"
    history = [
        CM.user("Frage"),
        CM.assistant("", tool_calls=[]),  # tool-loop bookkeeping after the user msg
        CM.tool("call-1", "result", name="x"),
    ]
    messages = build_messages(system, history, turn_context="WISSEN")
    user_msgs = [m for m in messages if m.role.value == "user"]
    assert len(user_msgs) == 1
    assert "WISSEN" in user_msgs[0].content
    assert history[0].content == "Frage"


def test_vad_reports_measured_end_of_turn_silence() -> None:
    import math
    import struct

    sr = 16000

    def tone(ms: int) -> bytes:
        n = sr * ms // 1000
        return b"".join(
            struct.pack("<h", int(0.3 * 32767 * math.sin(2 * math.pi * 220.0 * i / sr)))
            for i in range(n)
        )

    def silence(ms: int) -> bytes:
        return b"\x00\x00" * (sr * ms // 1000)

    vad = EnergyVad(VadConfig(sample_rate=sr))
    events = []
    events.extend(vad.feed(tone(320)))
    events.extend(vad.feed(silence(900)))
    ends = [e for e in events if e.kind == "speech_end"]
    assert ends, events
    # The detector waited its configured silence window (in whole frames) after
    # the last voiced frame — measured, not assumed.
    expected = max(1, vad.config.silence_ms // vad.config.frame_ms) * vad.config.frame_ms
    assert ends[0].end_of_turn_ms == expected
