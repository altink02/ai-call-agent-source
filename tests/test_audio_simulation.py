"""V2 review round 2 — local audio simulation (upload → STT → agent → TTS).

Synthetic fixtures only: tests generate their own WAV bytes and stand-in
providers. Nothing here downloads a model or touches a microphone — the
physical mic and subjective listening stay on the owner's checklist.
"""

from __future__ import annotations

import base64
import io
import math
import struct
import wave
from types import SimpleNamespace
from typing import Any

from app.voice.runtime import VoiceNotReady


def make_wav(*, seconds: float = 0.5, rate: int = 16000, silence: bool = False) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        n = int(seconds * rate)
        if silence:
            frames = b"\x00\x00" * n
        else:
            frames = b"".join(
                struct.pack("<h", int(8000 * math.sin(i / 8))) for i in range(n)
            )
        w.writeframes(frames)
    return buf.getvalue()


class _FakeStt:
    def __init__(self, text: str = "Ich brauche einen Termin bitte.") -> None:
        self.text = text

    async def transcribe_segment(
        self, pcm: bytes, *, sample_rate: int = 16000, language: str | None = None
    ) -> Any:
        return SimpleNamespace(
            text=self.text,
            language="de",
            language_probability=0.95,
            confidence=0.9,
            provider="faster-whisper",
            model="whisper-small",
            latency_ms=42.0,
            duration_ms=len(pcm) // 2 // sample_rate * 1000,
        )


class _FakeTts:
    def synthesize_stream(self, request: Any) -> Any:
        async def gen() -> Any:
            yield SimpleNamespace(
                data=b"\x00\x01" * 8000, sample_rate=16000, elapsed_ms=1.0, is_final=True
            )

        return gen()


class _FakeSession:
    def __init__(
        self,
        reply: str = "Guten Tag, klar helfen ich Ihnen.",
        *,
        simulated: bool = False,
        blocked: str | None = None,
    ) -> None:
        self.reply = reply
        self.simulated = simulated
        self.blocked = blocked

    async def respond(self, text: str, language: str | None = None) -> Any:
        return SimpleNamespace(
            reply=self.reply,
            simulated=self.simulated,
            blocked_reason=self.blocked,
            latency={"total_ms": 5.0},
            tool_executions=[],
            turn_id=1,
        )


_MISSING = object()


def _prepared(
    *,
    stt: Any = _MISSING,
    tts: Any = _MISSING,
    session: Any = _MISSING,
) -> SimpleNamespace:
    return SimpleNamespace(
        session=_FakeSession() if session is _MISSING else session,
        stt=_FakeStt() if stt is _MISSING else stt,
        tts=_FakeTts() if tts is _MISSING else tts,
        voice_id="test-voice",
        language="de",
        stt_language="de",
        auto_language=False,
        config_source="draft",
        config_version=None,
        streaming_allowed=True,
    )


def _patch_prepare(monkeypatch: Any, prepared: Any) -> None:
    from app.voice import runtime

    async def fake_prepare(db: Any, ticket: Any, *, require_tts: bool = True) -> Any:
        if isinstance(prepared, Exception):
            raise prepared
        return prepared

    monkeypatch.setattr(runtime, "prepare_voice_session", fake_prepare)


def _post(client: Any, admin_session: dict, agent_id: str, **data: str) -> Any:
    return client.post(
        "/api/v1/evaluations/audio-simulations",
        files={"file": ("sample.wav", make_wav(), "audio/wav")},
        data={"agent_id": agent_id, **data},
        headers=admin_session,
    )


class TestAudioSimulation:
    def test_happy_path_stt_agent_tts_and_saved_run(
        self, client: Any, admin_session: dict, agent_id: str, monkeypatch: Any
    ) -> None:
        _patch_prepare(monkeypatch, _prepared())
        res = _post(client, admin_session, agent_id, audio_kind="synthetic")
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["outcome"] == "completed"
        assert body["saved"] is True and body["run_id"]
        assert body["stt"]["text"]
        assert body["reply"]
        assert body["simulated"] is False
        # response audio comes back as a real WAV payload
        assert body["tts"]["available"] is True
        wav = base64.b64decode(body["tts"]["audio_base64"])
        assert wav.startswith(b"RIFF")
        assert body["tts"]["voice_id"] == "test-voice"
        # timing waterfall
        for key in ("stt_ms", "respond_ms", "tts_ms", "total_ms"):
            assert key in body["timings_ms"]
        # honest labels
        assert body["labels"]["microphone_captured"] is False
        assert body["labels"]["subjective_listening"] == "not_run"
        assert body["coverage"] is not None and body["coverage"]["total"] > 0
        # stored run carries the audio-upload environment
        detail = client.get(
            f"/api/v1/evaluations/runs/{body['run_id']}", headers=admin_session
        )
        assert detail.status_code == 200, detail.text
        env = detail.json()["environment"]
        assert env["mode"] == "audio_upload"
        assert env["audio_kind"] == "synthetic"
        assert env["microphone_captured"] is False

    def test_rejects_non_wav(self, client: Any, admin_session: dict, agent_id: str) -> None:
        res = client.post(
            "/api/v1/evaluations/audio-simulations",
            files={"file": ("notes.txt", b"plain text", "text/plain")},
            data={"agent_id": agent_id},
            headers=admin_session,
        )
        assert res.status_code == 415
        assert res.json()["error"]["code"] == "unsupported_format"

    def test_rejects_oversize_file(self, client: Any, admin_session: dict, agent_id: str) -> None:
        res = client.post(
            "/api/v1/evaluations/audio-simulations",
            files={"file": ("big.wav", b"\x00" * (5 * 1024 * 1024 + 1), "audio/wav")},
            data={"agent_id": agent_id},
            headers=admin_session,
        )
        assert res.status_code == 413
        assert res.json()["error"]["code"] == "too_large"

    def test_rejects_recording_over_60_seconds(
        self, client: Any, admin_session: dict, agent_id: str
    ) -> None:
        res = client.post(
            "/api/v1/evaluations/audio-simulations",
            files={"file": ("long.wav", make_wav(seconds=61, silence=True), "audio/wav")},
            data={"agent_id": agent_id},
            headers=admin_session,
        )
        assert res.status_code == 413
        assert res.json()["error"]["code"] == "too_long"

    def test_invalid_audio_kind(self, client: Any, admin_session: dict, agent_id: str) -> None:
        res = _post(client, admin_session, agent_id, audio_kind="banana")
        assert res.status_code == 400
        assert res.json()["error"]["code"] == "invalid_audio_kind"

    def test_requires_authentication(self, client: Any, agent_id: str) -> None:
        res = client.post(
            "/api/v1/evaluations/audio-simulations",
            files={"file": ("sample.wav", make_wav(), "audio/wav")},
            data={"agent_id": agent_id},
        )
        assert res.status_code in (401, 403)

    def test_empty_transcript_is_honest_not_a_pass(
        self, client: Any, admin_session: dict, agent_id: str, monkeypatch: Any
    ) -> None:
        _patch_prepare(monkeypatch, _prepared(stt=_FakeStt(text="")))
        res = _post(client, admin_session, agent_id)
        assert res.status_code == 200
        body = res.json()
        assert body["outcome"] == "empty_transcript"
        assert body["error"]["code"] == "no_speech_recognised"
        detail = client.get(
            f"/api/v1/evaluations/runs/{body['run_id']}", headers=admin_session
        )
        assert detail.json()["status"] == "skipped"

    def test_tts_unavailable_is_reported_not_hidden(
        self, client: Any, admin_session: dict, agent_id: str, monkeypatch: Any
    ) -> None:
        _patch_prepare(monkeypatch, _prepared(tts=None))
        res = _post(client, admin_session, agent_id)
        assert res.status_code == 200
        body = res.json()
        assert body["outcome"] == "completed"
        assert body["reply"]
        assert body["tts"]["available"] is False
        assert body["tts"]["reason"] == "tts_not_configured"
        assert "audio_base64" not in body["tts"]

    def test_simulated_reply_is_never_spoken(
        self, client: Any, admin_session: dict, agent_id: str, monkeypatch: Any
    ) -> None:
        _patch_prepare(monkeypatch, _prepared(session=_FakeSession(simulated=True)))
        res = _post(client, admin_session, agent_id)
        assert res.status_code == 200
        body = res.json()
        assert body["outcome"] == "completed"
        assert body["simulated"] is True
        assert body["tts"]["available"] is False
        assert body["tts"]["reason"] == "simulated_reply_not_spoken"

    def test_blocked_reply_saves_failed_run(
        self, client: Any, admin_session: dict, agent_id: str, monkeypatch: Any
    ) -> None:
        _patch_prepare(
            monkeypatch, _prepared(session=_FakeSession(blocked="policy refusal"))
        )
        res = _post(client, admin_session, agent_id)
        assert res.status_code == 200
        body = res.json()
        assert body["outcome"] == "blocked"
        assert "policy refusal" in body["error"]["message"]
        detail = client.get(
            f"/api/v1/evaluations/runs/{body['run_id']}", headers=admin_session
        )
        assert detail.json()["status"] == "failed"

    def test_voice_not_ready_is_an_honest_412_style_result(
        self, client: Any, admin_session: dict, agent_id: str, monkeypatch: Any
    ) -> None:
        _patch_prepare(
            monkeypatch,
            VoiceNotReady(
                "stt_not_configured",
                "No local speech-recognition provider is configured.",
                "Settings → Providers.",
            ),
        )
        res = _post(client, admin_session, agent_id)
        assert res.status_code == 200
        body = res.json()
        assert body["outcome"] == "not_ready"
        assert body["error"]["code"] == "stt_not_configured"
        assert body["saved"] is False
        assert body["run_id"] is None
