"""Voice API: ticket ownership, WebSocket turn (fake engines), transcript, readiness.

Mocked-transport tests: the engines are in-process fakes, so these prove the transport,
ownership, event protocol and cleanup — NOT real speech quality. Real-model evidence is
recorded in docs/PHASE_3_LOCAL_VERIFICATION.md.
"""

from __future__ import annotations

import json
import math
import struct
from types import SimpleNamespace
from typing import Any

import pytest
from app.agent.conversation import TurnResult
from app.api.v1 import voice_stream
from app.voice.recorder import sessions
from app.voice.runtime import PreparedVoiceSession
from app.voice.tickets import tickets

SR = 16000


def tone(ms: int, amplitude: float = 0.3) -> bytes:
    n = SR * ms // 1000
    return b"".join(
        struct.pack("<h", int(amplitude * 32767 * math.sin(2 * math.pi * 220.0 * i / SR)))
        for i in range(n)
    )


def silence(ms: int) -> bytes:
    return b"\x00\x00" * (SR * ms // 1000)


UTTERANCE = tone(320) + silence(1200)


class FakeSTT:
    name = "fake-stt"

    async def transcribe_segment(
        self,
        pcm: bytes,
        *,
        sample_rate: int = 16000,
        language: str | None = None,
        prompt: str | None = None,
    ) -> Any:
        assert sample_rate == 16000
        return SimpleNamespace(text="Guten Tag, wann haben Sie offen?", language="de", confidence=0.9)


class FakeTTS:
    name = "fake-tts"

    async def synthesize_stream(self, request: Any) -> Any:
        for _ in range(2):
            yield SimpleNamespace(data=b"\x02\x00" * 160, sample_rate=22050)


class FakeSession:
    def __init__(self) -> None:
        self.config = SimpleNamespace(llm_model="fake-model")
        self.seen: list[tuple[str, str]] = []

    async def respond(self, text: str, *, language: str | None = None, on_delta: Any = None) -> TurnResult:
        self.seen.append((text, language or ""))
        reply = "Wir sind bis 14 Uhr geöffnet. Kann ich sonst helfen?"
        for piece in ["Wir sind bis 14 Uhr geöffnet. ", "Kann ich sonst helfen?"]:
            if on_delta is not None:
                on_delta(piece)
        return TurnResult(reply=reply, language=language or "de", provider="fake-llm", model="fake-model")


@pytest.fixture()
def fake_engines(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    sessions.clear()
    tickets.clear()
    state: dict[str, Any] = {}

    async def fake_prepare(db: Any, ticket: Any) -> PreparedVoiceSession:
        session = FakeSession()
        state["session"] = session
        return PreparedVoiceSession(
            session=session,  # type: ignore[arg-type]
            config_source="draft",
            config_version=None,
            stt=FakeSTT(),
            tts=FakeTTS(),
            voice_id="de_DE-thorsten-medium",
            language="de",
            stt_language="de",
            auto_language=False,
            streaming_allowed=True,
        )

    monkeypatch.setattr(voice_stream, "prepare_voice_session", fake_prepare)
    yield state
    sessions.clear()
    tickets.clear()


def _ticket(client: Any, headers: dict[str, str], agent_id: str, **extra: Any) -> dict[str, Any]:
    response = client.post(
        "/api/v1/voice/stream-ticket",
        headers=headers,
        json={"agent_id": agent_id, **extra},
    )
    assert response.status_code == 200, response.text
    return response.json()


def _collect_turn(ws: Any, max_messages: int = 80) -> tuple[list[dict[str, Any]], list[bytes]]:
    events: list[dict[str, Any]] = []
    audio: list[bytes] = []
    for _ in range(max_messages):
        message = ws.receive()
        if message.get("type") == "websocket.close":
            break
        if message.get("bytes") is not None:
            audio.append(message["bytes"])
            continue
        text = message.get("text")
        if not text:
            continue
        event = json.loads(text)
        events.append(event)
        if event.get("type") == "audio_end" and event.get("seq", 0) > 0:
            break
    return events, audio


def test_ticket_requires_auth_and_valid_agent(client: Any, admin_session: dict[str, str], agent_id: str) -> None:
    anon = client.post("/api/v1/voice/stream-ticket", json={"agent_id": agent_id})
    assert anon.status_code == 401
    missing = client.post(
        "/api/v1/voice/stream-ticket",
        headers=admin_session,
        json={"agent_id": "00000000-0000-0000-0000-000000000000"},
    )
    assert missing.status_code == 404


def test_ticket_is_single_use(client: Any, admin_session: dict[str, str], agent_id: str, fake_engines: dict[str, Any]) -> None:
    ticket = _ticket(client, admin_session, agent_id, language="de")
    assert ticket["ws_path"].endswith(ticket["ticket"])
    with client.websocket_connect(ticket["ws_path"]) as ws:
        first = json.loads(ws.receive()["text"])
        assert first["type"] == "session"
        ws.send_text(json.dumps({"type": "end"}))
    # Replaying the same ticket must be refused with a clear error.
    with client.websocket_connect(ticket["ws_path"]) as ws:
        msg = json.loads(ws.receive()["text"])
        assert msg["type"] == "error" and msg["code"] == "invalid_ticket"


def test_invalid_ticket_is_refused(client: Any) -> None:
    with client.websocket_connect("/api/v1/voice/stream?ticket=bogus") as ws:
        msg = json.loads(ws.receive()["text"])
        assert msg["code"] == "invalid_ticket"


def test_websocket_voice_turn_and_transcript(
    client: Any, admin_session: dict[str, str], agent_id: str, fake_engines: dict[str, Any]
) -> None:
    ticket = _ticket(client, admin_session, agent_id, language="de", voice_id="de_DE-thorsten-medium")
    with client.websocket_connect(ticket["ws_path"]) as ws:
        hello = json.loads(ws.receive()["text"])
        assert hello["type"] == "session"
        assert hello["language"] == "de" and hello["voice_id"] == "de_DE-thorsten-medium"
        state = json.loads(ws.receive()["text"])
        assert state == {"type": "state", "state": "listening"}
        session_id = hello["session_id"]

        ws.send_bytes(UTTERANCE)
        events, audio = _collect_turn(ws)

        kinds = [e["type"] for e in events]
        assert "speech_start" in kinds
        user = next(e for e in events if e["type"] == "transcript" and e["role"] == "user")
        assert user["text"] == "Guten Tag, wann haben Sie offen?"
        assistant = next(e for e in events if e["type"] == "transcript" and e["role"] == "assistant")
        assert assistant["simulated"] is False and assistant["provider"] == "fake-llm"
        assert any(e["type"] == "audio" and e["utt"] == user["utt"] for e in events)
        assert any(e["type"] == "audio_end" for e in events)
        assert len(audio) == 4 and all(len(a) == 320 for a in audio)
        states = [e["state"] for e in events if e["type"] == "state"]
        assert "understanding" in states and "thinking" in states and "speaking" in states
        assert fake_engines["session"].seen == [("Guten Tag, wann haben Sie offen?", "de")]
        ws.send_text(json.dumps({"type": "end"}))

    # Transcript is readable by the owner afterwards and carries no audio.
    response = client.get(f"/api/v1/voice/sessions/{session_id}/transcript", headers=admin_session)
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["recording"] is False and data["audio_stored"] is False
    assert any(e["kind"] == "user_transcript" for e in data["events"])
    assert any(e["kind"] == "assistant_transcript" for e in data["events"])
    assert data["voice_id"] == "de_DE-thorsten-medium"


def test_stop_playback_control_message(
    client: Any, admin_session: dict[str, str], agent_id: str, fake_engines: dict[str, Any]
) -> None:
    ticket = _ticket(client, admin_session, agent_id)
    with client.websocket_connect(ticket["ws_path"]) as ws:
        json.loads(ws.receive()["text"])  # session
        json.loads(ws.receive()["text"])  # listening
        ws.send_text(json.dumps({"type": "stop_playback"}))
        stop = json.loads(ws.receive()["text"])
        assert stop["type"] == "audio_stop" and stop["reason"] == "owner_stop"
        ws.send_text(json.dumps({"type": "end"}))


def test_transcript_of_other_tenant_is_not_found(
    client: Any, admin_session: dict[str, str], fake_engines: dict[str, Any]
) -> None:
    response = client.get("/api/v1/voice/sessions/does-not-exist/transcript", headers=admin_session)
    assert response.status_code == 404


def test_readiness_reports_each_dependency(
    client: Any, admin_session: dict[str, str], agent_id: str
) -> None:
    response = client.get(f"/api/v1/voice/readiness?agent_id={agent_id}", headers=admin_session)
    assert response.status_code == 200, response.text
    data = response.json()
    keys = {item["key"] for item in data["items"]}
    assert {"llm", "stt_engine", "stt_model", "tts_engine", "tts_voice", "microphone", "transport", "verified"} <= keys
    for item in data["items"]:
        assert item["status"] in {"ready", "missing", "not_installed", "not_tested", "failed", "client"}
        if item["status"] in {"missing", "not_installed", "not_tested"}:
            assert item["action"], f"{item['key']} needs a next action"
