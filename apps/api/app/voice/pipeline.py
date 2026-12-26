"""Transport-agnostic real-time voice pipeline: VAD → STT → Phase-2 agent → streamed TTS.

One shared conversation runtime: the browser WebSocket transport, and later WhatsApp /
Twilio connectors, feed PCM16 audio into :class:`VoicePipeline` and receive events.
The pipeline never talks to a model directly — it calls the same
``AgentSession.respond`` the text console uses (Phase 2), so voice cannot drift from the
configured agent (draft or published), the provider router, the licence gate, or the
no-simulated-fallback rule.

Streaming + interruption model:

* LLM text deltas are split into sentences (:class:`SentenceChunker`) and each sentence
  is synthesised as soon as it is complete, while the model keeps writing.
* Every assistant utterance carries a monotonically increasing ``utt`` id. Barge-in
  (VAD ``speech_start`` while busy, or the client's ``barge_in`` message) cancels the
  in-flight generation and synthesis tasks, bumps ``utt`` and sends ``audio_stop``.
  Any audio chunk produced afterwards is dropped server-side before it reaches the
  transport, and the client drops chunks whose ``utt`` is stale — stale buffered audio
  can never play after an interruption.
* A simulated reply is never spoken: if the router ever returned ``simulated=True`` the
  pipeline emits an error instead of audio (no silent scripted fallback).
"""

from __future__ import annotations

import asyncio
import contextlib
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from app.voice.recorder import VoiceSessionRecorder
from app.voice.sentences import SentenceChunker
from app.voice.vad import EnergyVad, VadConfig, VadEvent


@dataclass(slots=True)
class VoiceHooks:
    """Injected engine calls so the pipeline is testable without models or a socket."""

    transcribe: Callable[[bytes, str | None], Awaitable[Any]]
    respond: Callable[[str, str, Callable[[str], None]], Awaitable[Any]]
    synthesize: Callable[[str, str, str, float], AsyncIterator[Any]]


SendJson = Callable[[dict[str, Any]], Awaitable[None]]
SendAudio = Callable[[bytes], Awaitable[None]]

#: While the assistant is thinking/speaking the VAD needs louder speech to trigger, so
#: residual speaker echo (after browser AEC) does not interrupt the assistant.
BUSY_SENSITIVITY = 0.55
IDLE_SENSITIVITY = 1.0

BUSY_STATES = {"understanding", "thinking", "speaking"}

#: V2.2 Phase B: localized clarifications for transcripts the quality gate
#: refused (heuristics — see Settings `stt_low_confidence_threshold` and
#: `stt_echo_guard_enabled`). Gheg renders the Albanian wording.
_CLARIFICATIONS: dict[str, dict[str, str]] = {
    "low_confidence": {
        "de": "Entschuldigung, ich habe Sie nicht ganz verstanden — "
        "können Sie das bitte wiederholen?",
        "en": "Sorry, I didn't quite catch that — could you please repeat it?",
        "sq": "Më vjen keq, nuk ju kuptova mirë — a mund të përsëritni?",
    },
    "echo": {
        "de": "Es klingt, als ob sich mein eigenes Gespräch zu Ihnen "
        "gespiegelt hat — bitte sagen Sie Ihren Satz noch einmal mit "
        "Ihren eigenen Worten.",
        "en": "It sounds like my own voice echoed back to me — please say "
        "that again in your own words.",
        "sq": "Duket si jehuna e zërit tim — ju lutem thuhet sërish me "
        "fjalët tuaja.",
    },
}


def clarification_for(language: str, reason: str) -> str:
    """The localized repeat-request for a refused transcript (never silent)."""
    variants = _CLARIFICATIONS.get(reason) or _CLARIFICATIONS["low_confidence"]
    lang = (language or "de").split("-")[0].lower()
    if lang == "gheg":
        lang = "sq"
    return variants.get(lang, variants["de"])


class VoicePipeline:
    def __init__(
        self,
        *,
        recorder: VoiceSessionRecorder,
        hooks: VoiceHooks,
        send_json: SendJson,
        send_audio: SendAudio,
        language: str = "",
        voice_id: str = "",
        speed: float = 1.0,
        stt_language: str | None = None,
        auto_language: bool = False,
        vad: EnergyVad | None = None,
        chunker_factory: Callable[[], SentenceChunker] = SentenceChunker,
        sample_rate: int = 16000,
        streaming_allowed: bool = True,
        endpoint_silence_ms: int | None = None,
        low_confidence_threshold: float | None = None,
        echo_guard: bool | None = None,
    ) -> None:
        self.recorder = recorder
        self.hooks = hooks
        self._send_json = send_json
        self._send_audio = send_audio
        self.language = (language or "").strip().lower()
        self.voice_id = voice_id
        self.speed = speed
        self.stt_language = stt_language
        self.auto_language = auto_language
        from app.core.config import get_settings

        _settings = get_settings()
        # End-of-turn silence (default 1.0 s, was 0.65 s): callers who pause
        # briefly between words were being cut into 1-3 s fragments, which the
        # recognizer transcribes far worse than a full sentence. Configurable
        # via Settings `vad_endpoint_silence_ms` (V2.2 Phase B).
        silence_ms = (
            endpoint_silence_ms
            if endpoint_silence_ms is not None
            else int(_settings.vad_endpoint_silence_ms)
        )
        self.vad = vad or EnergyVad(VadConfig(sample_rate=sample_rate, silence_ms=silence_ms))
        #: V2.2 Phase B transcript-quality heuristics (see Settings).
        self._low_confidence_threshold = (
            low_confidence_threshold
            if low_confidence_threshold is not None
            else float(_settings.stt_low_confidence_threshold)
        )
        self._echo_guard = (
            echo_guard if echo_guard is not None else bool(_settings.stt_echo_guard_enabled)
        )
        self._last_user_text = ""
        #: normalized text of the assistant's last spoken reply — compared
        #: by the echo guard so speaker echo (AEC residue of OUR voice) is
        #: caught, matching the documented behaviour (V2.2 C3)
        self._last_assistant_text = ""
        self.chunker_factory = chunker_factory
        #: When False (no verified real LLM provider), deltas are buffered and speech only
        #: starts after the turn is confirmed non-simulated — a scripted stand-in can never
        #: be heard even for a moment.
        self.streaming_allowed = streaming_allowed
        self.state = "connecting"
        self._utt = 0
        self._turn_task: asyncio.Task[Any] | None = None
        self._tts_task: asyncio.Task[Any] | None = None
        self._closed = False
        self._timing: dict[str, Any] = {}
        self._first_audio_sent = False
        self.metrics: list[dict[str, Any]] = []

    # -- lifecycle ---------------------------------------------------------------------

    async def start(self) -> None:
        await self._send_json(
            {
                "type": "session",
                "session_id": self.recorder.session_id,
                "language": self.language,
                "voice_id": self.voice_id,
                "config_source": self.recorder.config_source,
                "config_version": self.recorder.config_version,
                "sample_rate": self.vad.config.sample_rate,
            }
        )
        await self._set_state("listening")

    async def close(self) -> None:
        self._closed = True
        await self._cancel_tasks(include_turn=True)
        self.recorder.add("closed")
        await self._set_state("disconnected")

    # -- inbound audio / control -------------------------------------------------------

    async def feed_audio(self, pcm: bytes) -> None:
        if self._closed or not pcm:
            return
        sensitivity = BUSY_SENSITIVITY if self.state in BUSY_STATES else IDLE_SENSITIVITY
        events = self.vad.feed(pcm, sensitivity=sensitivity)
        await self._handle_vad_events(events)

    async def flush_utterance(self) -> None:
        if self._closed:
            return
        await self._handle_vad_events(self.vad.flush())

    async def on_client_barge_in(self) -> None:
        """The browser detected speech locally while assistant audio was playing."""
        if self._closed:
            return
        if self.state in BUSY_STATES:
            await self.interrupt(reason="client_barge_in")

    async def stop_playback(self) -> None:
        """Owner pressed "Stop assistant speech" — stop talking, keep listening."""
        if self._closed:
            return
        await self.interrupt(reason="owner_stop")
        self.recorder.add("playback_stopped")

    # -- interruption ------------------------------------------------------------------

    async def interrupt(self, *, reason: str) -> None:
        interrupt_started = time.perf_counter()
        self._utt += 1
        await self._cancel_tasks(include_turn=True)
        self.vad.set_sensitivity(IDLE_SENSITIVITY)
        self._first_audio_sent = False
        await self._send_json({"type": "audio_stop", "utt": self._utt, "reason": reason})
        # Phase 3.1: how long from the interrupt decision until playback stop was
        # told to the client (target: <= 500 ms; client-side playback adds its own
        # buffered remainder, which only the browser can measure).
        interrupt_ms = round((time.perf_counter() - interrupt_started) * 1000, 1)
        self._timing["interrupt_ms"] = interrupt_ms
        self._timing["interrupt_reason"] = reason
        await self._send_json(
            {"type": "interrupt_metrics", "utt": self._utt, "reason": reason, "audio_stop_ms": interrupt_ms}
        )
        self.recorder.add("interrupted", reason=reason, utt=self._utt, audio_stop_ms=interrupt_ms)
        await self._set_state("interrupted")
        if not self._closed:
            await self._set_state("listening")

    async def _cancel_tasks(self, *, include_turn: bool) -> None:
        current = asyncio.current_task()
        tasks: list[asyncio.Task[Any]] = []
        if self._tts_task is not None and not self._tts_task.done():
            tasks.append(self._tts_task)
        if include_turn and self._turn_task is not None and not self._turn_task.done():
            tasks.append(self._turn_task)
        self._tts_task = None
        if include_turn:
            self._turn_task = None
        for task in tasks:
            if task is not current:
                task.cancel()
        for task in tasks:
            if task is current:
                continue
            # Never let one slow-cancelling provider block the barge-in control path:
            # audio_stop must reach the browser immediately even if a task winds down late.
            # asyncio.wait reports the task as done without re-raising its CancelledError.
            try:
                await asyncio.wait({task}, timeout=0.35)
            except asyncio.CancelledError:
                raise

    async def _handle_vad_events(self, events: list[VadEvent]) -> None:
        for event in events:
            if event.kind == "speech_start":
                if self.state in BUSY_STATES:
                    await self.interrupt(reason="barge_in")
                self.recorder.add("speech_start")
                await self._send_json({"type": "speech_start"})
            elif event.kind == "speech_end":
                if self._turn_task is not None and not self._turn_task.done():
                    await self.interrupt(reason="new_utterance")
                self._timing["end_of_turn_ms"] = event.end_of_turn_ms
                self._timing["vad_onset_to_end_ms"] = event.onset_to_end_ms
                self._turn_task = asyncio.create_task(
                    self._handle_utterance(event.audio, event.duration_ms)
                )
            elif event.kind == "discarded":
                await self._send_json({"type": "speech_discarded", "duration_ms": event.duration_ms})

    # -- one conversational turn -------------------------------------------------------

    async def _handle_utterance(self, audio: bytes, duration_ms: int) -> None:
        speech_end_at = time.perf_counter()
        self._utt += 1
        utt = self._utt
        self._first_audio_sent = False
        self._timing = {
            "speech_end_at": speech_end_at,
            "utt": utt,
            # carried over from the VAD event that triggered this turn
            "end_of_turn_ms": self._timing.get("end_of_turn_ms"),
            "vad_onset_to_end_ms": self._timing.get("vad_onset_to_end_ms"),
        }
        self.recorder.add("speech_end", duration_ms=duration_ms, utt=utt)
        try:
            await self._set_state("understanding")
            stt_started = time.perf_counter()
            try:
                result = await self.hooks.transcribe(audio, self.stt_language)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                await self._error("stt", f"Speech recognition failed: {exc}", utt)
                await self._set_state("listening")
                return
            self._timing["stt_ms"] = round((time.perf_counter() - stt_started) * 1000, 1)
            text = (getattr(result, "text", "") or "").strip()
            if not text:
                self.recorder.add("transcript_empty", utt=utt)
                await self._send_json({"type": "transcript_empty", "utt": utt})
                await self._set_state("listening")
                return
            detected = getattr(result, "language", None)
            # No silent default: an unset language stays empty (the chosen voice
            # governs pronunciation) instead of quietly claiming German.
            language = self.language or (detected if self.auto_language and detected else "")
            confidence = getattr(result, "confidence", None)
            self.recorder.add(
                "user_transcript",
                utt=utt,
                text=text,
                confidence=confidence,
                stt_ms=self._timing["stt_ms"],
                language=language,
            )
            await self._send_json(
                {
                    "type": "transcript",
                    "role": "user",
                    "utt": utt,
                    "text": text,
                    "language": language,
                    "confidence": confidence,
                    "stt_ms": self._timing["stt_ms"],
                }
            )
            if utt != self._utt:
                return

            # V2.2 Phase B: transcript quality gate (HEURISTICS). A transcript
            # that is too uncertain — or an exact echo of the previous one —
            # gets a localized clarification instead of driving the agent, so
            # no business action can start from an unreliable transcript.
            verdict = self._transcript_verdict(text, confidence)
            if verdict != "ok":
                self.recorder.add(
                    "transcript_clarification",
                    utt=utt,
                    reason=verdict,
                    confidence=confidence,
                )
                await self._send_json(
                    {
                        "type": "transcript_clarification",
                        "utt": utt,
                        "reason": verdict,
                        "confidence": confidence,
                    }
                )
                await self._set_state("thinking")
                clarify_queue: asyncio.Queue[str | None] = asyncio.Queue()
                clarify_queue.put_nowait(clarification_for(language, verdict))
                clarify_queue.put_nowait(None)
                self._tts_task = asyncio.create_task(
                    self._speak(utt, clarify_queue, language)
                )
                await self._tts_task
                if not self._closed:
                    await self._set_state("listening")
                return

            await self._set_state("thinking")
            queue: asyncio.Queue[str | None] = asyncio.Queue()
            chunker = self.chunker_factory()
            respond_started = time.perf_counter()
            self._timing["respond_started_at"] = respond_started

            def on_delta(delta: str) -> None:
                if utt != self._utt or not delta:
                    return
                if self._timing.get("first_token_ms") is None:
                    self._timing["first_token_ms"] = round(
                        (time.perf_counter() - respond_started) * 1000, 1
                    )
                if not self.streaming_allowed:
                    return
                for phrase in chunker.feed(delta):
                    queue.put_nowait(phrase)

            self._tts_task = asyncio.create_task(self._speak(utt, queue, language))
            try:
                turn = await self.hooks.respond(text, language, on_delta)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self._abort_tts(queue)
                await self._error("llm", f"The language model failed: {exc}", utt)
                await self._set_state("listening")
                return
            if utt != self._utt:
                return

            if getattr(turn, "simulated", False):
                # Honesty rule: voice never speaks a scripted stand-in.
                self._abort_tts(queue)
                await self._error(
                    "llm",
                    "The configured provider returned a simulated reply. Voice playback "
                    "requires a real model — connect a local model in AI Models.",
                    utt,
                )
                await self._set_state("listening")
                return
            blocked = getattr(turn, "blocked_reason", None)
            if blocked:
                self._abort_tts(queue)
                message = (
                    "Your AI model is not connected. Open AI Models and test the model."
                    if blocked == "model_not_connected"
                    else f"The model did not answer ({blocked})."
                )
                await self._error("llm", message, utt, code=blocked)
                await self._set_state("listening")
                return

            # Phase 3.1: carry the conversation-core breakdown (retrieval, prompt
            # build, usage tokens, tools) into the emitted turn metrics.
            turn_latency = getattr(turn, "latency", None)
            if isinstance(turn_latency, dict):
                for key, value in turn_latency.items():
                    if value is not None:
                        self._timing[key] = value
            reply = (getattr(turn, "reply", "") or "").strip()
            self._last_assistant_text = " ".join(reply.casefold().split())
            self.recorder.provider = getattr(turn, "provider", None) or self.recorder.provider
            self.recorder.model = getattr(turn, "model", None) or self.recorder.model
            self.recorder.add(
                "assistant_transcript",
                utt=utt,
                text=reply,
                provider=getattr(turn, "provider", None),
                model=getattr(turn, "model", None),
                simulated=False,
            )
            await self._send_json(
                {
                    "type": "transcript",
                    "role": "assistant",
                    "utt": utt,
                    "text": reply,
                    "language": getattr(turn, "language", language) or language,
                    "provider": getattr(turn, "provider", None),
                    "model": getattr(turn, "model", None),
                    "simulated": False,
                    "config_source": self.recorder.config_source,
                    "config_version": self.recorder.config_version,
                }
            )
            if not reply:
                self._abort_tts(queue)
                await self._set_state("listening")
                return
            if not self.streaming_allowed:
                # Buffered mode: only now that the turn is confirmed real may speech start.
                for phrase in chunker.feed(reply):
                    queue.put_nowait(phrase)
            remainder = chunker.flush()
            if remainder:
                queue.put_nowait(remainder)
            queue.put_nowait(None)
            await self._tts_task
        except asyncio.CancelledError:
            self._abort_tts(None)
            raise
        except Exception as exc:
            self.recorder.add("pipeline_error", error=str(exc))
            await self._error("pipeline", f"Voice pipeline error: {exc}", utt)
            if not self._closed:
                await self._set_state("listening")

    def _transcript_verdict(self, text: str, confidence: float | None) -> str:
        """``"ok"``, ``"low_confidence"`` or ``"echo"`` (V2.2 Phase B/C3).

        * echo — the normalized text equals EITHER the previous user
          transcript (repetition loop) OR the assistant's last spoken reply
          (speaker echo of our own words through the mic). The marker is
          cleared on trigger, so the next identical utterance gets one free
          attempt — a deliberate repeat is never blocked twice in a row.
          Very short affirmatives (≤ 4 normalized characters: "ja", "ok",
          "po"…) are exempt: users legitimately repeat them constantly and
          an echo prompt on them would be noise, not safety.
        * low_confidence — confidence is known AND below the configured
          heuristic threshold (the composite STT score from
          ``provider_sdk.builtin.local_models.composite_segment_confidence``,
          calibrated on the Round-3 recordings). ``None`` (unknown) never
          blocks: refusing every transcript from a provider that reports no
          score would break voice entirely.
        """
        normalized = " ".join(str(text or "").casefold().split())
        short_affirmative = len(normalized) <= 4
        if self._echo_guard and normalized and not short_affirmative:
            if normalized == self._last_user_text:
                self._last_user_text = ""
                return "echo"
            if normalized == self._last_assistant_text:
                # caught OUR OWN words coming back through the microphone
                self._last_assistant_text = ""
                return "echo"
        self._last_user_text = normalized
        if (
            confidence is not None
            and confidence < self._low_confidence_threshold
        ):
            return "low_confidence"
        return "ok"

    def _abort_tts(self, queue: asyncio.Queue[str | None] | None) -> None:
        if queue is not None:
            try:
                while True:
                    queue.get_nowait()
            except asyncio.QueueEmpty:
                pass
            queue.put_nowait(None)
        task = self._tts_task
        if task is not None and not task.done() and task is not asyncio.current_task():
            task.cancel()
        self._tts_task = None

    async def _speak(self, utt: int, queue: asyncio.Queue[str | None], language: str) -> None:
        seq = 0
        spoke_any = False
        first_phrase_at: float | None = None
        try:
            while True:
                phrase = await queue.get()
                if phrase is None:
                    break
                if utt != self._utt:
                    return
                if first_phrase_at is None:
                    first_phrase_at = time.perf_counter()
                try:
                    async for chunk in self.hooks.synthesize(phrase, self.voice_id, language, self.speed):
                        if utt != self._utt:
                            return
                        data = getattr(chunk, "data", b"") or b""
                        if not data:
                            continue
                        if not spoke_any:
                            spoke_any = True
                            if first_phrase_at is not None and self._timing.get("tts_startup_ms") is None:
                                self._timing["tts_startup_ms"] = round(
                                    (time.perf_counter() - first_phrase_at) * 1000, 1
                                )
                            await self._set_state("speaking")
                            await self._on_first_audio(utt)
                        seq += 1
                        await self._send_json(
                            {
                                "type": "audio",
                                "utt": utt,
                                "seq": seq,
                                "sample_rate": getattr(chunk, "sample_rate", 22050),
                                "bytes": len(data),
                            }
                        )
                        if utt != self._utt:
                            return
                        send_started = time.perf_counter()
                        await self._send_audio(data)
                        if self._timing.get("first_audio_send_ms") is None:
                            # Server-side transport write for the first frame —
                            # distinct from synthesis (tts_startup_ms) and from
                            # what the browser reports as received/audible.
                            self._timing["first_audio_send_ms"] = round(
                                (time.perf_counter() - send_started) * 1000, 2
                            )
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    self.recorder.add("tts_error", error=str(exc), utt=utt)
                    await self._send_json(
                        {
                            "type": "error",
                            "stage": "tts",
                            "utt": utt,
                            "message": f"Speech synthesis failed: {exc}",
                            "actionable": "Check the voice in Settings → Providers (Piper executable and voice file).",
                        }
                    )
                    continue
        except asyncio.CancelledError:
            raise
        finally:
            if utt == self._utt and not self._closed:
                await self._send_json({"type": "audio_end", "utt": utt, "seq": seq})
                self.recorder.add("assistant_audio_done", utt=utt, chunks=seq, spoke=spoke_any)
                if spoke_any:
                    total_ms = self._total_ms()
                    if total_ms is not None:
                        await self._send_json(
                            {"type": "turn_metrics", "utt": utt, "total_ms": total_ms, **self._metrics_payload()}
                        )
                if self.state in ("speaking", "thinking"):
                    await self._set_state("listening")

    async def _on_first_audio(self, utt: int) -> None:
        if self._first_audio_sent:
            return
        self._first_audio_sent = True
        self._timing["first_audio_at"] = time.perf_counter()
        payload = self._metrics_payload()
        total_ms = self._total_ms()
        metrics = {"utt": utt, **payload, "total_ms": total_ms}
        self.metrics.append(metrics)
        self.recorder.add("first_audio", **metrics)
        await self._send_json({"type": "turn_metrics", "utt": utt, **payload, "total_ms": total_ms})

    def _metrics_payload(self) -> dict[str, Any]:
        speech_end = self._timing.get("speech_end_at")
        first_audio = self._timing.get("first_audio_at")
        payload: dict[str, Any] = {
            "stt_ms": self._timing.get("stt_ms"),
            "ttft_ms": self._timing.get("first_token_ms"),
            "first_audio_ms": (
                round((first_audio - speech_end) * 1000, 1)
                if first_audio is not None and speech_end is not None
                else None
            ),
            # Phase 3.1 breakdown — every key is measured, none guessed.
            "end_of_turn_ms": self._timing.get("end_of_turn_ms"),
            "tts_startup_ms": self._timing.get("tts_startup_ms"),
            "interrupt_ms": self._timing.get("interrupt_ms"),
            "interrupt_reason": self._timing.get("interrupt_reason"),
        }
        # Conversation-core latency (retrieval_ms, prompt_ms, usage_*_tokens,
        # tool_ms, generation_ms …) copied from TurnResult.latency above.
        for key, value in self._timing.items():
            if key.endswith("_ms") or key.endswith("_tokens"):
                payload.setdefault(key, value)
        return payload

    def _total_ms(self) -> float | None:
        speech_end = self._timing.get("speech_end_at")
        if speech_end is None:
            return None
        return round((time.perf_counter() - speech_end) * 1000, 1)

    # -- helpers -----------------------------------------------------------------------

    async def _set_state(self, state: str) -> None:
        if self.state == state and state != "listening":
            return
        self.state = state
        self.recorder.add("state", state=state)
        with contextlib.suppress(Exception):
            await self._send_json({"type": "state", "state": state})

    async def _error(
        self, stage: str, message: str, utt: int, *, code: str | None = None, actionable: str | None = None
    ) -> None:
        self.recorder.add("error", stage=stage, message=message, code=code, utt=utt)
        await self._send_json(
            {
                "type": "error",
                "stage": stage,
                "utt": utt,
                "message": message,
                "code": code,
                "actionable": actionable,
            }
        )
