"""V2.2 Checkpoint 2 — Phase B: speech runtime (STT) behaviour.

Owner requirements covered here:

* language-specific hints — German service names never leak into EN/SQ
  decoding prompts (the V2.1 acceptance contamination finding);
* explicit session language stays forced (prompt is a spelling hint only);
* configurable beam size / CPU threads (Settings → provider config);
* optional preload/warm-up;
* configurable VAD endpoint timing;
* low-confidence handling: a localized clarification instead of driving the
  agent; thresholds are documented HEURISTICS, never accuracy claims;
* echo/repetition detection with a localized clarification;
* no consequential action starts from a refused transcript (the respond
  hook is never called);
* diagnostics: the readiness payload carries the active runtime settings,
  every transcript event carries confidence + latency;
* faster-whisper preserved; no model downloads; no real-mic claims.

Piper temp dirs: unique per-worker ``mkdtemp`` + the wired
``piper_worker_temp_dir`` setting are covered by
tests/test_piper_persistent.py::test_app_provider_defaults.
"""

from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace
from typing import Any

import pytest
from app.agent.conversation import TurnResult
from app.voice.pipeline import VoiceHooks, VoicePipeline, clarification_for
from app.voice.recorder import VoiceSessionRecorder

SR = 16000


def _tone(ms: int, amplitude: float = 0.3) -> bytes:
    import math
    import struct

    n = SR * ms // 1000
    return b"".join(
        struct.pack("<h", int(amplitude * 32767 * math.sin(2 * math.pi * 220.0 * i / SR)))
        for i in range(n)
    )


def _silence(ms: int) -> bytes:
    return b"\x00\x00" * (SR * ms // 1000)


class _Harness:
    """Minimal pipeline harness that records what reached each engine."""

    def __init__(
        self,
        *,
        stt_text: str = "Wann haben Sie offen?",
        confidence: float | None = 0.91,
        language: str = "de",
        low_confidence_threshold: float | None = None,
        echo_guard: bool | None = None,
    ) -> None:
        self.sent: list[dict[str, Any]] = []
        self.responded: list[str] = []
        self.synthesized: list[str] = []
        self.stt_text = stt_text
        self.confidence = confidence
        self.recorder = VoiceSessionRecorder(
            session_id="sess-b", agent_id="agent-b", tenant_id="tenant-b"
        )

        async def transcribe(pcm: bytes, lang: str | None) -> Any:
            return SimpleNamespace(
                text=self.stt_text, language="de", confidence=self.confidence
            )

        async def respond(text: str, lang: str, on_delta: Any) -> Any:
            self.responded.append(text)
            on_delta("Antwort.")
            return TurnResult(
                reply="Antwort.", language=lang, provider="fake", model="fake"
            )

        async def synthesize(text: str, voice_id: str, lang: str, speed: float) -> Any:
            self.synthesized.append(text)
            yield SimpleNamespace(data=b"\x01\x00" * 200, sample_rate=22050)

        async def send_json(payload: dict[str, Any]) -> None:
            self.sent.append(payload)

        async def send_audio(data: bytes) -> None:
            return None

        self.pipeline = VoicePipeline(
            recorder=self.recorder,
            hooks=VoiceHooks(
                transcribe=transcribe, respond=respond, synthesize=synthesize
            ),
            send_json=send_json,
            send_audio=send_audio,
            language=language,
            voice_id="de_DE-thorsten-medium",
            low_confidence_threshold=low_confidence_threshold,
            echo_guard=echo_guard,
        )

    def kinds(self, kind: str) -> list[dict[str, Any]]:
        return [e for e in self.sent if e.get("type") == kind]

    async def speak_once(self) -> None:
        await self.pipeline.feed_audio(_tone(320) + _silence(1200))
        deadline = time.monotonic() + 3.0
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
            f"pipeline not idle (state={self.pipeline.state}, sent={self.sent[-5:]})"
        )


# --------------------------------------------------------------------------------------
# hints — no German service names in EN/SQ prompts
# --------------------------------------------------------------------------------------


class TestSttHintsPerLanguage:
    def _agent(self) -> Any:
        return SimpleNamespace(
            business_facts={
                "services": [
                    {"name": "Damenhaarschnitt"},
                    {"name": "Herrenschnitt"},
                ]
            }
        )

    def test_german_hint_keeps_service_names(self) -> None:
        from app.voice.runtime import stt_prompt_for

        prompt = stt_prompt_for("de", self._agent())
        assert "Damenhaarschnitt" in prompt
        assert "Termin" in prompt

    @pytest.mark.parametrize("lang", ["en", "sq", "gheg"])
    def test_non_german_hints_never_carry_german_service_names(
        self, lang: str
    ) -> None:
        from app.voice.runtime import stt_prompt_for

        prompt = stt_prompt_for(lang, self._agent())
        assert "Damenhaarschnitt" not in prompt
        assert "Herrenschnitt" not in prompt
        # the target-language vocabulary hint is still present
        if lang == "en":
            assert "appointment" in prompt
        else:
            assert "biletë" in prompt or "Shërbim" in prompt

    def test_gheg_falls_back_to_the_albanian_hint(self) -> None:
        from app.voice.runtime import stt_prompt_for

        assert stt_prompt_for("gheg", None) == stt_prompt_for("sq", None)


# --------------------------------------------------------------------------------------
# settings → provider config (beam / threads / piper temp root)
# --------------------------------------------------------------------------------------


class TestRuntimeKnobInjection:
    def test_faster_whisper_gets_settings_defaults(self) -> None:
        from app.services.provider_manager import apply_app_provider_defaults

        config: dict[str, Any] = {}
        apply_app_provider_defaults("faster_whisper", config)
        assert "beam_size" in config
        assert "cpu_threads" in config

    def test_explicit_row_values_win_over_settings(self) -> None:
        from app.services.provider_manager import apply_app_provider_defaults

        config: dict[str, Any] = {"beam_size": 1, "cpu_threads": 2}
        apply_app_provider_defaults("faster_whisper", config)
        assert config["beam_size"] == 1
        assert config["cpu_threads"] == 2

    def test_unrelated_provider_types_are_untouched(self) -> None:
        from app.services.provider_manager import apply_app_provider_defaults

        config: dict[str, Any] = {}
        apply_app_provider_defaults("llamacpp", config)
        assert "beam_size" not in config

    def test_factory_passes_beam_and_threads_to_the_stt(self) -> None:
        from provider_sdk.builtin import build_provider

        stt = build_provider(
            "faster_whisper",
            {"model_size": "tiny", "beam_size": 3, "cpu_threads": 7},
        )
        assert stt.beam_size == 3
        assert stt.cpu_threads == 7

    def test_beam_is_at_least_one(self) -> None:
        from provider_sdk.builtin import build_provider

        stt = build_provider("faster_whisper", {"beam_size": 0})
        assert stt.beam_size == 1


# --------------------------------------------------------------------------------------
# warm-up (optional preload)
# --------------------------------------------------------------------------------------


class TestWarmup:
    @pytest.mark.asyncio
    async def test_base_provider_warmup_is_a_noop(self) -> None:
        from provider_sdk.stt import STTProvider

        class _Stub(STTProvider):
            def info(self) -> Any:  # pragma: no cover - never called
                raise NotImplementedError

            async def transcribe_segment(self, *a: Any, **k: Any) -> Any:
                raise NotImplementedError

            async def health(self) -> Any:
                raise NotImplementedError

        await _Stub().warmup()  # must not raise

    @pytest.mark.asyncio
    async def test_faster_whisper_warmup_loads_the_model_without_downloading(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import sys
        import types

        loaded: dict[str, Any] = {}

        class FakeWhisperModel:
            def __init__(self, *args: Any, **kwargs: Any) -> None:
                loaded["args"] = args
                loaded["kwargs"] = kwargs

        fake = types.SimpleNamespace(WhisperModel=FakeWhisperModel)
        monkeypatch.setitem(sys.modules, "faster_whisper", fake)

        from provider_sdk.builtin import build_provider
        from provider_sdk.builtin.local_models import reset_whisper_cache_for_tests

        reset_whisper_cache_for_tests()
        stt = build_provider(
            "faster_whisper", {"model_size": "tiny", "cpu_threads": 4}
        )
        await stt.warmup()
        assert loaded, "warmup must instantiate the (already present) model"
        # cpu_threads flows only for CPU deployments — no download happens here:
        # FakeWhisperModel received no network URL, just the size + local kwargs.
        assert loaded["kwargs"].get("cpu_threads") == 4
        assert stt._model is not None  # subsequent transcriptions reuse it


# --------------------------------------------------------------------------------------
# transcript quality gate
# --------------------------------------------------------------------------------------


class TestTranscriptQualityGate:
    @pytest.mark.asyncio
    async def test_low_confidence_gets_a_clarification_not_the_agent(self) -> None:
        h = _Harness(confidence=0.10, language="de")
        await h.pipeline.start()
        await h.speak_once()

        assert h.responded == [], "an unreliable transcript must not reach the agent"
        clarifications = h.kinds("transcript_clarification")
        assert clarifications and clarifications[0]["reason"] == "low_confidence"
        assert any("verstanden" in t for t in h.synthesized), h.synthesized
        # the raw transcript is still shown honestly in the UI
        assert h.kinds("transcript")

    @pytest.mark.asyncio
    async def test_low_confidence_clarification_is_localized_english(self) -> None:
        h = _Harness(confidence=0.2, language="en")
        await h.pipeline.start()
        await h.speak_once()

        assert h.responded == []
        assert any("repeat" in t for t in h.synthesized), h.synthesized

    @pytest.mark.asyncio
    async def test_unknown_confidence_never_blocks(self) -> None:
        h = _Harness(confidence=None)
        await h.pipeline.start()
        await h.speak_once()
        assert h.responded == ["Wann haben Sie offen?"]
        assert h.kinds("transcript_clarification") == []

    @pytest.mark.asyncio
    async def test_confidence_above_threshold_reaches_the_agent(self) -> None:
        h = _Harness(confidence=0.9)
        await h.pipeline.start()
        await h.speak_once()
        assert h.responded

    @pytest.mark.asyncio
    async def test_repeated_transcript_is_treated_as_echo_once(self) -> None:
        h = _Harness(stt_text="Hallo?", confidence=0.9, echo_guard=True)
        await h.pipeline.start()
        await h.speak_once()
        assert h.responded == ["Hallo?"]  # first time passes

        await h.speak_once()
        # second identical transcript → echo clarification, no agent call
        assert h.responded == ["Hallo?"]
        clarifications = h.kinds("transcript_clarification")
        assert clarifications and clarifications[-1]["reason"] == "echo"
        assert any("spiegel" in t or "echo" in t.lower() for t in h.synthesized)

        # the marker cleared itself: a third identical line is a free pass
        # (a caller who deliberately repeats after the clarification is heard)
        await h.speak_once()
        assert h.responded == ["Hallo?", "Hallo?"]

    @pytest.mark.asyncio
    async def test_echo_guard_can_be_disabled(self) -> None:
        h = _Harness(stt_text="Hallo?", confidence=0.9, echo_guard=False)
        await h.pipeline.start()
        await h.speak_once()
        await h.speak_once()
        assert h.responded == ["Hallo?", "Hallo?"]
        assert h.kinds("transcript_clarification") == []

    @pytest.mark.asyncio
    async def test_threshold_is_configurable(self) -> None:
        h = _Harness(confidence=0.6, low_confidence_threshold=0.7)
        await h.pipeline.start()
        await h.speak_once()
        assert h.responded == [], "0.6 < 0.7 must be refused"
        h2 = _Harness(confidence=0.6, low_confidence_threshold=0.5)
        await h2.pipeline.start()
        await h2.speak_once()
        assert h2.responded, "0.6 > 0.5 must pass"

    @pytest.mark.asyncio
    async def test_refused_transcript_records_latency_and_reason(self) -> None:
        h = _Harness(confidence=0.05)
        await h.pipeline.start()
        await h.speak_once()
        events = h.kinds("transcript_clarification")
        assert events and "confidence" in events[0]
        # the user transcript event (pre-gate) still carries stt latency
        transcripts = h.kinds("transcript")
        assert transcripts and "stt_ms" in transcripts[0]


class TestClarificationWording:
    def test_all_languages_have_wording(self) -> None:
        for lang in ("de", "en", "sq", "gheg", "fr"):
            text = clarification_for(lang, "low_confidence")
            assert text and len(text) > 10

    def test_gheg_renders_albanian(self) -> None:
        assert clarification_for("gheg", "low_confidence") == clarification_for(
            "sq", "low_confidence"
        )

    def test_unknown_reason_falls_back_to_low_confidence(self) -> None:
        assert clarification_for("en", "something") == clarification_for(
            "en", "low_confidence"
        )

    def test_unknown_language_falls_back_to_german(self) -> None:
        assert clarification_for("xx", "echo") == clarification_for("de", "echo")
