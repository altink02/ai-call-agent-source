"""Unit tests for the Local Voice Test Mode helper (read-only logic only)."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "local_voice_mode.py"
_spec = importlib.util.spec_from_file_location("local_voice_mode", _SCRIPT)
assert _spec and _spec.loader
lvm = importlib.util.module_from_spec(_spec)
sys.modules.setdefault("local_voice_mode", lvm)
_spec.loader.exec_module(lvm)


def test_resource_warnings_thresholds() -> None:
    tight = " ".join(lvm.classify_resources(1.0, 9.0))
    assert "RAM free" in tight and "disk free" in tight
    mid = " ".join(lvm.classify_resources(2.5, 12.0))
    assert "4 GiB target" in mid and "15 GiB target" in mid
    good = " ".join(lvm.classify_resources(5.0, 16.0))
    assert "enough for the 1.7B stack" in good and "meets the 15 GiB target" in good


def test_closable_apps_never_include_workbuddy_or_webview2() -> None:
    processes = [
        {"name": "chrome.exe", "count": 26, "working_set_mb": 3500.0},
        {"name": "Discord.exe", "count": 6, "working_set_mb": 200.0},
        {"name": "msedge.exe", "count": 7, "working_set_mb": 300.0},
        {"name": "WorkBuddyAI-app.exe", "count": 7, "working_set_mb": 1500.0},
        {"name": "msedgewebview2.exe", "count": 13, "working_set_mb": 560.0},
        {"name": "explorer.exe", "count": 1, "working_set_mb": 100.0},
    ]
    closable = {str(p["name"]) for p in lvm.closable_apps(processes)}
    assert closable == {"chrome.exe", "Discord.exe", "msedge.exe"}
    assert "WorkBuddyAI-app.exe" not in closable
    assert "msedgewebview2.exe" not in closable


def test_supabase_stop_list_only_targets_supabase_containers(monkeypatch) -> None:
    class Result:
        stdout = "supabase_db_workspace\nsupabase_auth_workspace\naloco-node-db-1\nai-call-agent-api-1\n"

    monkeypatch.setattr(lvm.subprocess, "run", lambda *a, **k: Result())
    assert lvm.docker_supabase_containers() == ["supabase_auth_workspace", "supabase_db_workspace"]
