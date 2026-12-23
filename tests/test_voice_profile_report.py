"""V2 review round 2 — profiling measurement honesty (§8 follow-up).

The report must label `playback_audible_ms` as an ESTIMATE (the browser's
scheduled start), and the profiling doc must state plainly that physical
speaker output is never measured — WorkBuddy's owner-machine acceptance
decides audible reality.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_report_labels_audible_playback_as_an_estimate(tmp_path: Path) -> None:
    capture = tmp_path / "capture.json"
    capture.write_text(
        json.dumps(
            [
                {
                    "first_audio_ms": 3200.0,
                    "total_ms": 4100.0,
                    "ttft_ms": 900.0,
                },
                {
                    "playback_arrival_ms": 40.0,
                    "playback_queue_ms": 12.0,
                    "playback_audible_ms": 150.0,
                },
            ]
        ),
        encoding="utf-8",
    )
    proc = subprocess.run(
        [sys.executable, "scripts/voice_profile.py", str(capture)],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    out = proc.stdout
    # every span is reported …
    assert "playback_audible_ms" in out
    assert "first_audio_ms" in out
    # … and the audible span is explicitly labelled an estimate
    assert "estimated audible onset" in out
    assert "physical speaker output is not measured" in out


def test_profiling_doc_distinguishes_measured_from_estimated() -> None:
    doc = (REPO_ROOT / "docs" / "VOICE_PROFILING.md").read_text(encoding="utf-8")
    # measured-vs-estimated is stated up front
    assert "**estimate**" in doc or "estimated" in doc
    # browser timeline ≠ physical speaker output is stated plainly
    assert "What none of this measures" in doc
    assert "physical sound" in doc
    # audible row carries the estimated marker in the span dictionary
    assert "`playback_audible_ms`" in doc and "estimated" in doc
    # WorkBuddy owns final acceptance
    assert "WorkBuddy" in doc


def test_studio_voice_labels_audible_row_as_estimated() -> None:
    source = (
        REPO_ROOT / "apps" / "web" / "app" / "(app)" / "agents" / "[id]" / "studio-voice.tsx"
    ).read_text(encoding="utf-8")
    assert "First audible playback (estimated):" in source
    assert "estimated: true" in source
    # the old overclaim must be gone
    assert 'is measured, not estimated' not in source
