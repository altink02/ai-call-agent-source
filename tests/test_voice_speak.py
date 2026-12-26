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


async def test_speak_voice_selection_prefers_installed_language_voice(
    db_session: Any, tenant_id: str
) -> None:
    """Global seed voices (older sherpa/chatterbox rows) must not shadow the
    tenant's installed Piper voices for the requested language."""
    import uuid as _uuid

    from app.api.v1.voice import _select_speak_voice
    from app.models.provider import Voice

    tenant = _uuid.UUID(tenant_id)
    db_session.add_all(
        [
            Voice(
                tenant_id=None,
                provider_type="sherpa_onnx",
                engine="sherpa-onnx",
                voice_id="sq-al-sherpa-01",
                name="Albanian seed",
                language="sq",
                enabled=True,
            ),
            Voice(
                tenant_id=tenant,
                provider_type="piper",
                engine="piper-subprocess",
                voice_id="de_DE-thorsten-medium",
                name="German Thorsten",
                language="de",
                enabled=True,
            ),
            Voice(
                tenant_id=tenant,
                provider_type="piper",
                engine="piper-subprocess",
                voice_id="en_US-joe-medium",
                name="English Joe",
                language="en",
                enabled=True,
            ),
        ]
    )
    await db_session.commit()
    picked_de = await _select_speak_voice(db_session, tenant, None, "de", "piper")
    picked_en = await _select_speak_voice(db_session, tenant, None, "en", "piper")
    assert picked_de is not None and picked_de.voice_id == "de_DE-thorsten-medium"
    assert picked_en is not None and picked_en.voice_id == "en_US-joe-medium"


def test_pcm_to_wav_produces_browser_playable_container() -> None:
    """Piper streams raw PCM; /voice/speak must return RIFF/WAVE for <audio>."""
    from app.api.v1.voice import _pcm_to_wav

    pcm = b"\x00\x01" * 1000  # 1000 mono 16-bit samples
    wav = _pcm_to_wav(pcm, 22050)
    assert wav[:4] == b"RIFF" and wav[8:12] == b"WAVE"
    import io
    import wave as _wave

    with _wave.open(io.BytesIO(wav), "rb") as handle:
        assert handle.getnchannels() == 1
        assert handle.getsampwidth() == 2
        assert handle.getframerate() == 22050
        assert handle.getnframes() == 1000
