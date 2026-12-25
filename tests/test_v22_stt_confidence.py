"""STT confidence calibration + echo guard (V2.2 audit C3).

The scores below are the Round-3 recorded provider outputs
(`docs/evidence/v21/ROUND3_LOCAL_MODEL_AB_COMPARISON_corrected.md`):

* good DE/EN utterances: ``avg_logprob`` −0.24 … −0.38
* garbled SQ/Gheg:       ``avg_logprob`` −0.62 … −1.00

The old ``1 + avg_logprob/5`` mapped the garbled band to 0.80–0.876, so the
0.55 gate accepted it. The composite must separate the bands, and the echo
guard must match its documentation while never rejecting legitimate repeats.
"""

from __future__ import annotations

import pytest
from provider_sdk.builtin.local_models import (
    apply_language_mismatch,
    composite_segment_confidence,
)

THRESHOLD = 0.55  # settings.stt_low_confidence_threshold


def _old_formula(avg_logprob: float) -> float:
    """The pre-audit mapping — kept here only to prove the regression."""
    return max(0.0, min(1.0, 1.0 + avg_logprob / 5.0))


class TestRound3Calibration:
    def test_good_de_en_band_passes_the_gate(self) -> None:
        # recorded good band: −0.24 … −0.38
        for lp in (-0.24, -0.30, -0.38):
            score = composite_segment_confidence(
                avg_logprob=lp,
                no_speech_prob=0.10,
                compression_ratio=1.2,
                text="Wir haben morgen noch einen Termin frei um zehn.",
            )
            assert score >= THRESHOLD, f"good utterance lp={lp} scored {score}"

    def test_garbled_sq_gheg_band_is_rejected(self) -> None:
        # recorded garbled band: −0.62 … −1.00
        for lp in (-0.62, -0.75, -1.00):
            score = composite_segment_confidence(
                avg_logprob=lp,
                no_speech_prob=0.35,
                compression_ratio=2.6,
                text="po po vij neser a po vini te lutem shume",
            )
            assert score < THRESHOLD, f"garbled utterance lp={lp} scored {score}"

    def test_old_formula_would_have_accepted_the_garbled_band(self) -> None:
        """Regression proof: the defect is real and is now closed."""
        for lp in (-0.62, -0.70, -1.00):
            old = _old_formula(lp)
            new = composite_segment_confidence(
                avg_logprob=lp,
                no_speech_prob=0.35,
                compression_ratio=2.4,
                text="po po vij neser a po vini te lutem shume",
            )
            assert old >= THRESHOLD, "expected the old formula to accept this band"
            assert new < THRESHOLD, "the composite must refuse this band"

    def test_silence_is_rejected_even_with_fine_logprob(self) -> None:
        score = composite_segment_confidence(
            avg_logprob=-0.30,
            no_speech_prob=0.85,
            compression_ratio=1.0,
            text="ahm",
        )
        assert score < THRESHOLD

    def test_compression_loop_is_rejected(self) -> None:
        score = composite_segment_confidence(
            avg_logprob=-0.40,
            no_speech_prob=0.20,
            compression_ratio=3.2,
            text="ja klar morgen kann ich das machen ja klar morgen",
        )
        assert score < THRESHOLD

    def test_token_repetition_is_rejected(self) -> None:
        score = composite_segment_confidence(
            avg_logprob=-0.40,
            no_speech_prob=0.20,
            compression_ratio=1.4,
            text="po po po po po po po po po po po po",
        )
        assert score < THRESHOLD

    def test_missing_signals_never_invent_a_penalty(self) -> None:
        # provider reported nothing but a fine logprob → no evidence, no
        # fabricated zeroes; the logprob window alone decides
        score = composite_segment_confidence(
            avg_logprob=-0.30,
            no_speech_prob=None,
            compression_ratio=None,
            text="Guten Tag, wie kann ich helfen?",
        )
        assert score >= THRESHOLD


class TestLanguageMismatch:
    def test_confident_wrong_language_is_scaled_down(self) -> None:
        scaled = apply_language_mismatch(
            0.9, requested="de", detected="sq", probability=0.92
        )
        assert scaled < 0.9
        assert scaled == 0.9 * 0.75

    def test_matching_language_is_untouched(self) -> None:
        assert apply_language_mismatch(
            0.9, requested="de", detected="de", probability=0.99
        ) == 0.9

    def test_unsure_language_detection_is_untouched(self) -> None:
        # the decoder does not even trust ITS language — mismatch proves
        # nothing, do not double-penalise
        assert apply_language_mismatch(
            0.9, requested="de", detected="sq", probability=0.4
        ) == 0.9

    def test_composite_feeds_the_pipeline_gate(self) -> None:
        """End-to-end shape: a garbled Round-3 score lands below the
        configured pipeline threshold, a good one above."""
        from app.core.config import settings

        garbled = composite_segment_confidence(
            avg_logprob=-0.70,
            no_speech_prob=0.4,
            compression_ratio=2.8,
            text="po po vij neser",
        )
        good = composite_segment_confidence(
            avg_logprob=-0.28,
            no_speech_prob=0.1,
            compression_ratio=1.2,
            text="Bitte rufen Sie mich morgen an.",
        )
        assert garbled < settings.stt_low_confidence_threshold <= good


class TestEchoGuard:
    """The guard must match its documentation (VOICE_PROFILING) and must
    never reject legitimate repeats."""

    @pytest.mark.asyncio
    async def test_assistant_echo_is_caught(self) -> None:
        from tests.test_v22_phase_b import _Harness

        h = _Harness(stt_text="Wann haben Sie offen?", confidence=0.9, echo_guard=True)
        await h.pipeline.start()
        await h.speak_once()  # assistant speaks "Antwort."
        # the mic picks up our own last reply (AEC residue)
        h.stt_text = "Antwort."
        await h.speak_once()
        clarifications = h.kinds("transcript_clarification")
        assert clarifications and clarifications[-1]["reason"] == "echo"

    @pytest.mark.asyncio
    async def test_short_affirmative_repeat_is_never_an_echo(self) -> None:
        """Legitimate repeats of tiny confirmations ("ja", "ok", "po") must
        pass — an echo prompt on them would be noise, not safety."""
        from tests.test_v22_phase_b import _Harness

        h = _Harness(stt_text="Ja", confidence=0.9, echo_guard=True)
        await h.pipeline.start()
        await h.speak_once()
        await h.speak_once()  # identical short affirmative — must NOT echo
        await h.speak_once()  # and again
        clarifications = h.kinds("transcript_clarification")
        assert all(c.get("reason") != "echo" for c in clarifications), clarifications
        # the agent WAS driven each time (no gate swallowed the turn)
        assert len(h.responded) >= 3

    @pytest.mark.asyncio
    async def test_long_user_repeat_clarifies_once_then_passes(self) -> None:
        """Documented behaviour: marker clears after one hit, so a
        deliberate repeat is heard on the next attempt."""
        from tests.test_v22_phase_b import _Harness

        h = _Harness(stt_text="Ich möchte buchen", confidence=0.9, echo_guard=True)
        await h.pipeline.start()
        await h.speak_once()
        await h.speak_once()  # identical → echo clarification (1st time)
        await h.speak_once()  # identical again → free attempt, agent runs
        echo_hits = [
            c for c in h.kinds("transcript_clarification") if c.get("reason") == "echo"
        ]
        assert len(echo_hits) == 1, echo_hits
        assert len(h.responded) >= 2
