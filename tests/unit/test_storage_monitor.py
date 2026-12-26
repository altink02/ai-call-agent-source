"""Unit tests for the read-only storage monitor."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "storage_monitor.py"
_spec = importlib.util.spec_from_file_location("storage_monitor", _SCRIPT)
assert _spec and _spec.loader
storage_monitor = importlib.util.module_from_spec(_spec)
sys.modules.setdefault("storage_monitor", storage_monitor)
_spec.loader.exec_module(storage_monitor)


@pytest.mark.parametrize(
    ("free_gib", "level"),
    [
        (40.0, "ok"),
        (15.0, "ok"),
        (14.9, "limited"),
        (10.0, "limited"),
        (9.9, "defer"),
        (5.0, "defer"),
        (4.9, "suspend"),
        (0.5, "suspend"),
    ],
)
def test_thresholds(free_gib: float, level: str) -> None:
    got, message = storage_monitor.classify_free_space(free_gib)
    assert got == level
    assert message


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("2.34GiB", 2.34),
        ("3GiB", 3.0),
        ("2395MiB", pytest.approx(2395 / 1024)),
        ("0B", 0.0),
        ("garbage", None),
    ],
)
def test_parse_size(text: str, expected: object) -> None:
    assert storage_monitor._parse_size_gib(text) == expected


def test_report_is_read_only_and_contains_areas(tmp_path: Path) -> None:
    workspace = tmp_path / "ws"
    (workspace / "ai-call-agent-source" / ".venv").mkdir(parents=True)
    (workspace / "ai-call-agent-source" / ".venv" / "a.bin").write_bytes(b"x" * 2048)
    report = storage_monitor.build_report(root=str(tmp_path), workspace_root=workspace)
    assert report["free_gib"] > 0
    keys = {a["key"] for a in report["areas"]}
    assert {"project", "project_venv", "temp"} <= keys
    venv = next(a for a in report["areas"] if a["key"] == "project_venv")
    assert venv["bytes"] == 2048
    text = storage_monitor.format_report(report)
    assert "Read-only report" in text
    # the file is still there: the monitor never deletes anything
    assert (workspace / "ai-call-agent-source" / ".venv" / "a.bin").exists()
