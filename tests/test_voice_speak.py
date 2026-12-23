"""POST /voice/speak — replay/read-aloud synthesis for Chat & Listen (V2 §6 Mode A).

Contract under test:
* authentication and permission are required;
* the endpoint is synthesis-only — the response shape has no model reply, no
  session id and no tool result, so a replay can never re-run the LLM or
  duplicate a business action;
* audio, when claimed, is a real RIFF/WAV; when synthesis is unavailable the
  exact reason comes back instead of fabricated bytes.
"""

from __future__ import annotations

import base64
from typing import Any


async def test_speak_requires_authentication(client: Any) -> None:
    response = client.post("/api/v1/voice/speak", json={"text": "Guten Tag."})
    assert response.status_code in (401, 403), response.text


async def test_speak_rejects_empty_text(client: Any, admin_session: dict[str, str]) -> None:
    response = client.post(
        "/api/v1/voice/speak", json={"text": ""}, headers=admin_session
    )
    assert response.status_code == 422, response.text


async def test_speak_is_synthesis_only(client: Any, admin_session: dict[str, str]) -> None:
    """The response must never carry a model reply or session — structurally."""
    response = client.post(
        "/api/v1/voice/speak",
        json={"text": "Ihr Termin ist bestätigt, Nummer T-ABC123."},
        headers=admin_session,
    )
    assert response.status_code == 200, response.text
    data = response.json()
    # No conversation fields: replay cannot re-run or re-deliver a model turn.
    assert "reply" not in data
    assert "session_id" not in data
    assert "tool_calls" not in data
    assert set(data) >= {"audio_b64", "available", "reason", "language", "voice"}

    if data["available"]:
        assert data["audio_b64"], "available=true must carry audio bytes"
        wav = base64.b64decode(data["audio_b64"])
        assert len(wav) >= 44 and wav[:4] == b"RIFF" and wav[8:12] == b"WAVE", (
            "claimed audio must be a real RIFF/WAVE file"
        )
        assert data["engine"], "available audio must name the engine that produced it"
    else:
        # Honest unavailability: a concrete reason, never silent fake audio.
        assert data["audio_b64"] is None
        assert data["reason"], "an unavailable synthesis must say exactly why"


async def test_speak_honours_language_override(
    client: Any, admin_session: dict[str, str]
) -> None:
    response = client.post(
        "/api/v1/voice/speak",
        json={"text": "Hello, this is a test.", "language": "en"},
        headers=admin_session,
    )
    assert response.status_code == 200, response.text
    assert response.json()["language"] == "en"
