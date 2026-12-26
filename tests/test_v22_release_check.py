"""V2.2 minor closeout N2 — release checker: Windows launching + evidence.

Two contracts under test:

* **Tool resolution** (``tool_command``): on Windows, npm/npx are ``.cmd``
  shims that ``CreateProcess`` cannot run directly; they must be launched
  as ``[COMSPEC, "/c", shim, *args]`` in strict list form (no shell
  strings), including shim paths containing spaces. Real ``.exe``
  resolutions and POSIX resolutions run directly. (Mocked here — a mocked
  or Linux run does NOT prove native Windows; that remains NOT_RUN until
  WorkBuddy runs it on Windows.)
* **Structured launch failure** (``run`` / ``collect_checks`` /
  ``write_evidence``): missing executables, permission errors and
  timeouts record a FAILED suite (attempted command, timestamps, error,
  ``exit_code: null``, no invented test count) instead of aborting the
  process without evidence; git failures are recorded in checks; an
  unwritable evidence destination falls back to stdout and reports
  ``evidence_written: false``.
"""

from __future__ import annotations

import importlib.util
import json
import subprocess
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _load_module() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "release_check_v2", ROOT / "scripts" / "release_check_v2.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


rc = _load_module()


# --------------------------------------------------------------------------------------
# tool_command — platform-aware npm/npx resolution
# --------------------------------------------------------------------------------------


def test_windows_cmd_shim_with_spaces_runs_via_cmd_c_list_form(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("COMSPEC", r"C:\Windows\System32\cmd.exe")
    cmd = rc.tool_command(
        "npm",
        "run",
        "build",
        platform="win32",
        which=lambda _name: r"C:\Program Files\nodejs\npm.cmd",
    )
    assert cmd == [
        r"C:\Windows\System32\cmd.exe",
        "/c",
        r"C:\Program Files\nodejs\npm.cmd",
        "run",
        "build",
    ]
    # strict argv list — never a shell command string
    assert all(isinstance(part, str) for part in cmd)


def test_windows_npx_cmd_shim() -> None:
    cmd = rc.tool_command(
        "npx",
        "tsc",
        "--noEmit",
        platform="win32",
        which=lambda _name: r"C:\Program Files\nodejs\npx.cmd",
    )
    assert cmd[1] == "/c"
    assert cmd[2].endswith("npx.cmd")
    assert cmd[3:] == ["tsc", "--noEmit"]


def test_windows_real_exe_runs_directly_without_wrapper() -> None:
    exe = r"C:\Program Files\nodejs\npm.exe"
    cmd = rc.tool_command(
        "npm", "test", platform="win32", which=lambda _name: exe
    )
    assert cmd == [exe, "test"]


def test_posix_resolution_runs_directly() -> None:
    cmd = rc.tool_command(
        "npm", "test", platform="linux", which=lambda _name: "/usr/bin/npm"
    )
    assert cmd == ["/usr/bin/npm", "test"]


def test_missing_tool_resolves_to_bare_name_for_structured_failure() -> None:
    cmd = rc.tool_command(
        "npm", "test", platform="win32", which=lambda _name: None
    )
    # bare name: the subsequent launch fails and run() records it honestly
    assert cmd == ["npm", "test"]


# --------------------------------------------------------------------------------------
# run() — launch failures become structured failed suites, never aborts
# --------------------------------------------------------------------------------------


def test_run_missing_executable_records_structured_failure() -> None:
    missing = "aca-definitely-not-a-real-executable-xyz"
    result = rc.run("lint", [missing, "--version"], timeout=30)
    assert result["ok"] is False
    assert result["exit_code"] is None
    assert result["test_count"] is None
    assert "FileNotFoundError" in (result["error"] or "")
    assert result["cmd"][0] == missing
    assert result["started_at"] and result["finished_at"]
    assert "LAUNCH FAILED" in result["tail"]


def test_run_permission_error_records_structured_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _denied(*_args: Any, **_kwargs: Any) -> None:
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(rc.subprocess, "run", _denied)
    result = rc.run("web_build", ["npm", "run", "build"], timeout=30)
    assert result["ok"] is False
    assert result["exit_code"] is None
    assert "PermissionError" in (result["error"] or "")


def test_run_timeout_records_structured_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _slow(*args: Any, **kwargs: Any) -> None:
        raise subprocess.TimeoutExpired(cmd=args[0] if args else kwargs.get("args"), timeout=5)

    monkeypatch.setattr(rc.subprocess, "run", _slow)
    result = rc.run("tests", ["python", "-m", "pytest"], timeout=5)
    assert result["ok"] is False
    assert result["exit_code"] is None
    assert result["test_count"] is None
    assert "timeout" in (result["error"] or "")


# --------------------------------------------------------------------------------------
# collect_checks / write_evidence — evidence survives infrastructure failure
# --------------------------------------------------------------------------------------


def test_collect_checks_git_failure_is_recorded_not_raised(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _boom(*_args: str) -> str:
        raise subprocess.CalledProcessError(128, "git")

    monkeypatch.setattr(rc, "git", _boom)
    checks = rc.collect_checks("a" * 40, "origin/arena/f5ba8a97-ai-call-agent-source")
    assert checks["head_matches_expected"] is False
    assert checks["working_tree_clean"] is False
    assert checks["remote_matches_head"] is False
    assert "CalledProcessError" in str(checks["git_error"])
    assert checks["head"] == "" and checks["status"] == ""


def test_write_evidence_unwritable_destination_falls_back_to_stdout(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    blocker = tmp_path / "blocker"
    blocker.write_text("a file, not a directory", encoding="utf-8")
    out = blocker / "nested" / "release_check.json"
    evidence = {"all_ok": False, "suites": []}
    assert rc.write_evidence(out, evidence) is False
    printed = json.loads(capsys.readouterr().out)
    assert printed["evidence_written"] is False
    assert printed["all_ok"] is False


def test_write_evidence_success_marks_payload_written(tmp_path: Path) -> None:
    out = tmp_path / "evidence" / "release_check_x.json"
    assert rc.write_evidence(out, {"all_ok": True}) is True
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload["evidence_written"] is True
    assert payload["all_ok"] is True
