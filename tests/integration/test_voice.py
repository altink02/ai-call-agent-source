"""Voice test console: reply + locally synthesized audio, honestly reported.

The audio half runs against a scripted espeak-ng *test double* so the suite is
deterministic on machines without the binary; a separate test exercises the real
CLI when it is installed (and skips with a reason when it is not — a skipped
voice test is never a pass).
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from app.api.v1 import voice

FAKE_ESPEAK = """#!/usr/bin/env python3
import sys

args = sys.argv[1:]
if "--version" in args:
    print("espeak-ng test double 0.0")
    sys.exit(0)
try:
    out = args[args.index("-w") + 1]
except (ValueError, IndexError):
    sys.exit(2)
sys.stdin.read()
header = b"RIFF" + (36).to_bytes(4, "little") + b"WAVEfmt "
body = b"\\x00" * 28 + b"data" + (0).to_bytes(4, "little")
with open(out, "wb") as fh:
    fh.write(header + body)
sys.exit(0)
"""


@pytest.fixture()
def fake_espeak(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    script = tmp_path / "espeak-ng"
    script.write_text(FAKE_ESPEAK)
    script.chmod(0o755)
    target = script
    if sys.platform == "win32":
        # Windows cannot execute a shebang script directly (WinError 193), so a tiny .cmd
        # launcher hands the same fake to the interpreter. The production subprocess path is
        # still what runs.
        launcher = tmp_path / "espeak-ng.cmd"
        launcher.write_text(f'@"{sys.executable}" "{script}" %*\r\n')
        target = launcher
    monkeypatch.setattr(voice, "find_espeak", lambda: str(target))
    return target


def test_voice_talk_replies_and_speaks(
    client, admin_session, agent_id, fake_espeak
) -> None:
    """Type a message -> real console reply -> real WAV bytes."""
    response = client.post(
        "/api/v1/voice/talk",
        headers=admin_session,
        json={"message": "Guten Tag, wie spät ist es?", "agent_id": agent_id, "allow_simulated": True},
    )
    assert response.status_code == 200, response.text
    body = response.json()

    # Reply half: the genuine agent console path.
    assert body["reply"], "the agent produced no reply"
    assert body["language"] in ("de", "sq", "en")
    assert body["simulated"] is True, "the scripted stand-in must declare itself"

    # Audio half: base64 WAV with the RIFF/WAVE magic.
    assert body["audio_b64"], "expected synthesized audio"
    import base64

    wav = base64.b64decode(body["audio_b64"])
    assert len(wav) >= 44
    assert wav[:4] == b"RIFF" and wav[8:12] == b"WAVE"

    engine = body["voice"]
    assert engine["available"] is True
    assert engine["engine"] == "espeak-ng"
    assert engine["quality"] == "experimental"
    assert "GPL-3.0" in engine["licence"]
    # German text maps to the German espeak voice.
    assert engine["voice"] == "de"


def test_voice_talk_reports_a_missing_engine_without_faking_audio(
    client, admin_session, agent_id, monkeypatch
) -> None:
    """No binary -> reply still works, audio is null, reason is explicit."""
    monkeypatch.setattr(voice, "find_espeak", lambda: None)

    response = client.post(
        "/api/v1/voice/talk",
        headers=admin_session,
        json={"message": "Hello there", "agent_id": agent_id, "allow_simulated": True},
    )
    assert response.status_code == 200, response.text
    body = response.json()

    assert body["reply"], "the text reply must not depend on TTS"
    assert body["audio_b64"] is None, "no engine means no audio, ever"
    assert body["voice"]["available"] is False
    assert "espeak-ng" in (body["voice"]["reason"] or "")


def test_real_espeak_produces_wav_when_installed() -> None:
    """Exercise the actual espeak-ng CLI when present; skip honestly otherwise."""
    binary = voice.find_espeak()
    if binary is None:
        pytest.skip("espeak-ng CLI not installed on this machine")

    wav, info = voice.synthesize("Hallo, dies ist ein Test.", "de")
    assert info.available is True, info.reason
    assert wav is not None
    assert wav[:4] == b"RIFF" and wav[8:12] == b"WAVE"
    assert info.voice == "de"
    assert info.version and "eSpeak" in info.version
