"""Release-check runner for the V2 local acceptance (audit condition C6).

Runs the verification suites ITSELF — evidence is never assembled from
externally reported results:

* **required suites** (always run, cannot be deselected):
  ``lint`` (ruff), ``types`` (mypy), ``tests`` (full backend pytest with a
  parsed test count), ``alembic_upgrade`` + ``alembic_check`` (upgrade head, schema drift).
* **web suites** (build → tsc → vitest) run by default; ``--no-web`` skips
  them when npm is unavailable (the JSON then records them as skipped, and
  ``all_ok`` stays honest about it).
* ``--suite api`` adds live HTTP probes against a running instance.

The JSON is written only AFTER all suites finished, and includes per-suite
exact commands, start/finish timestamps, exit codes and test counts.
``all_ok`` requires: expected HEAD, clean tree, remote HEAD == tested HEAD,
every required suite green, and a non-zero backend test count. An empty
suite list is impossible — the required suites always run.

**Windows execution (N2):** npm/npx resolve through ``tool_command`` —
``shutil.which`` finds the real shim (``npm.cmd`` on Windows) and batch
shims are launched as ``[COMSPEC, "/c", shim, *args]`` in LIST form (no
``shell=True``, no command strings; our args are fixed safe tokens). A
suite that cannot even launch (missing executable, permission error,
timeout) is recorded as a structured FAILED suite — attempted command,
timestamps, ``error``, ``exit_code: null``, no invented test count — and
the run continues so the evidence JSON is still written and the process
exits non-zero. A Linux/WSL/mocked run does NOT prove native Windows;
that stays NOT_RUN until verified on Windows itself.

Usage:
  python scripts/release_check_v2.py --revision <full-sha> [--out <json>]
      [--remote-ref origin/...] [--no-web] [--suite api]
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_REMOTE = "origin/arena/f5ba8a97-ai-call-agent-source"
API = os.environ.get("ACA_API_BASE", "http://127.0.0.1:8000")

REQUIRED_SUITES = ("lint", "types", "tests", "alembic_upgrade", "alembic_check")

_TEST_COUNT = re.compile(r"(\d+) passed")
_MYPY_FILES = re.compile(r"no issues found in (\d+) source files")


def _now() -> str:
    return dt.datetime.now(dt.UTC).isoformat()


def tool_command(
    name: str,
    *args: str,
    platform: str | None = None,
    which=shutil.which,
) -> list[str]:
    """Resolve an external tool (npm/npx/…) to a safe argv list (N2).

    On Windows, npm/npx are ``.cmd`` batch shims: ``CreateProcess`` cannot
    execute them directly (WinError 193) and ``shutil.which`` — PATHEXT-
    aware — returns e.g. ``C:\\Program Files\\nodejs\\npm.cmd`` (spaces and
    all). Batch shims are therefore launched through the command
    interpreter as ``[COMSPEC, "/c", shim, *args]`` — still strict LIST
    form, never ``shell=True`` and never a shell command string built from
    values (our args are fixed tokens: ``run``/``build``/``test``/…).
    Real ``.exe`` resolutions and every POSIX resolution run directly.
    A missing tool resolves to its bare name so the launch fails loudly
    and is recorded as structured failed-suite evidence by :func:`run`.
    """
    resolved = which(name) or name
    plat = platform if platform is not None else sys.platform
    if plat == "win32" and resolved.lower().endswith((".cmd", ".bat")):
        comspec = os.environ.get("COMSPEC", "cmd.exe")
        return [comspec, "/c", resolved, *args]
    return [resolved, *args]


def run(
    name: str, cmd: list[str], timeout: int = 1800, cwd: Path | None = None
) -> dict:
    """Run one suite and record command, timestamps, exit code, counts.

    Launch failures (missing executable, permission error) and timeouts
    never abort the run: the suite is recorded as FAILED with the
    attempted command, timestamps, an ``error`` string and
    ``exit_code: null`` — no invented exit/test result (N2).
    """
    started = _now()
    error: str | None = None
    try:
        proc = subprocess.run(
            cmd,
            cwd=cwd or ROOT,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        output = (proc.stdout + "\n" + proc.stderr).strip()
        exit_code: int | None = proc.returncode
        ok = proc.returncode == 0
        tail = output[-2500:]
    except subprocess.TimeoutExpired as exc:
        output = ""
        exit_code = None
        ok = False
        error = f"timeout after {timeout}s"
        tail = f"TIMEOUT after {timeout}s: {exc}"
    except OSError as exc:
        output = ""
        exit_code = None
        ok = False
        error = f"{type(exc).__name__}: {exc}"
        tail = f"LAUNCH FAILED: {error}"
    finished = _now()

    test_count: int | None = None
    if name in ("tests", "web_tests"):
        counts = [int(m) for m in _TEST_COUNT.findall(output)]
        test_count = max(counts) if counts else None
        # a green run with zero tests collected is NOT a pass
        if ok and not test_count:
            ok = False
            tail = (tail + "\n[suite failed: no tests counted]")[-2500:]
    source_files: int | None = None
    if name == "types":
        match = _MYPY_FILES.search(output)
        if match:
            source_files = int(match.group(1))

    return {
        "name": name,
        "cmd": cmd,
        "cwd": str(cwd or ROOT),
        "started_at": started,
        "finished_at": finished,
        "exit_code": exit_code,
        "error": error,
        "ok": ok,
        "test_count": test_count,
        "source_files": source_files,
        "tail": tail,
    }


def git(*args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=ROOT, capture_output=True, text=True, check=True
    ).stdout.strip()


def collect_checks(revision: str, remote_ref: str) -> dict:
    """HEAD/tree/remote checks — failures are RECORDED, never raised (N2).

    A missing/failing git must not abort the run before suites execute
    and evidence is written: every check key is always present, failed
    comparisons are False, and the cause lands in ``git_error`` /
    ``remote_error`` so ``all_ok`` stays honestly false.
    """
    checks: dict[str, object] = {
        "head_matches_expected": False,
        "working_tree_clean": False,
        "remote_ref": remote_ref,
        "remote_sha": "",
        "remote_matches_head": False,
        "remote_error": None,
        "git_error": None,
        "head": "",
        "status": "",
    }
    try:
        head = git("rev-parse", "HEAD")
        status = git("status", "--porcelain=v1")
    except (subprocess.SubprocessError, OSError) as exc:
        checks["git_error"] = f"{type(exc).__name__}: {exc}"
        return checks
    checks["head"] = head
    checks["status"] = status
    checks["head_matches_expected"] = head == revision
    checks["working_tree_clean"] = status == ""
    try:
        remote_sha = git(
            "ls-remote", "origin", f"refs/heads/{remote_ref.split('/', 1)[1]}"
        ).split()[0]
        checks["remote_sha"] = remote_sha
        checks["remote_matches_head"] = bool(remote_sha) and remote_sha == head
    except (subprocess.SubprocessError, OSError, IndexError) as exc:
        checks["remote_error"] = str(exc)
    return checks


def write_evidence(out: Path, evidence: dict) -> bool:
    """Write the evidence JSON; on failure fall back to stdout (N2).

    The payload carries ``evidence_written`` itself, so the persisted file
    and the stdout fallback each state their own truth. Returns True only
    when the file was actually written — an unwritable destination must
    not masquerade as persisted evidence.
    """
    try:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(
            json.dumps({**evidence, "evidence_written": True}, indent=1),
            encoding="utf-8",
        )
        return True
    except OSError:
        print(json.dumps({**evidence, "evidence_written": False}, indent=1))
        return False


def api_get(path: str, timeout: float = 10.0) -> dict:
    try:
        with urllib.request.urlopen(API + path, timeout=timeout) as resp:
            return {"status": resp.status, "body": json.loads(resp.read().decode())}
    except urllib.error.HTTPError as exc:
        return {"status": exc.code, "body": exc.read().decode()[:300]}
    except Exception as exc:
        return {"status": 0, "error": str(exc)}


def web_suite() -> list[dict]:
    """Build first (generates .next/types), then tsc, then vitest.

    Runs inside apps/web because `npx tsc --noEmit` resolves tsconfig.json
    from the working directory.
    """
    web = ROOT / "apps" / "web"
    return [
        run("web_build", tool_command("npm", "run", "build"), timeout=900, cwd=web),
        run("web_types", tool_command("npx", "tsc", "--noEmit"), timeout=600, cwd=web),
        run("web_tests", tool_command("npm", "test"), timeout=900, cwd=web),
    ]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--revision", required=True, help="exact expected local HEAD SHA")
    parser.add_argument("--remote-ref", default=DEFAULT_REMOTE)
    parser.add_argument(
        "--suite",
        action="append",
        default=[],
        choices=["api"],
        help="opt-in extras beyond the required + web suites (api = live probes)",
    )
    parser.add_argument(
        "--no-web", action="store_true", help="skip the web suites (recorded as skipped)"
    )
    parser.add_argument("--out", default="")
    args = parser.parse_args()

    py = str(Path(sys.executable))
    checks = collect_checks(args.revision, args.remote_ref)
    head = str(checks["head"])

    # ---- required suites: always run, in order ------------------------------------
    results: list[dict] = []
    results.append(run("lint", [py, "-m", "ruff", "check", "apps/api", "tests", "packages"]))
    results.append(
        run("types", [py, "scripts/dev.py", "typecheck"], timeout=900)
    )
    results.append(
        run(
            "tests",
            [
                py,
                "-m",
                "pytest",
                "tests/",
                "-q",
                "-o",
                "addopts=",
                "-p",
                "no:randomly",
            ],
            timeout=1800,
        )
    )
    results.append(run("alembic_upgrade", [py, "-m", "alembic", "upgrade", "head"]))
    results.append(run("alembic_check", [py, "-m", "alembic", "check"]))

    # ---- web suites (default on) --------------------------------------------------
    skipped: list[dict] = []
    if args.no_web:
        for name in ("web_build", "web_types", "web_tests"):
            skipped.append({"name": name, "skipped": True, "reason": "--no-web"})
    else:
        results.extend(web_suite())

    # ---- optional live API probes -------------------------------------------------
    if "api" in args.suite:
        checks["api_version"] = api_get("/api/v1/system/version")
        checks["api_health"] = api_get("/healthz")
        checks["api_ready"] = api_get("/readyz")

    # ---- aggregate ONLY after every suite finished --------------------------------
    by_name = {r["name"]: r for r in results}
    required_ok = all(
        by_name.get(name, {}).get("ok") is True for name in REQUIRED_SUITES
    )
    tests_count = by_name.get("tests", {}).get("test_count") or 0
    web_ok = args.no_web or all(
        by_name.get(name, {}).get("ok") is True
        for name in ("web_build", "web_types", "web_tests")
    )

    evidence = {
        "generated_at": _now(),
        "expected_revision": args.revision,
        "required_suites": list(REQUIRED_SUITES),
        "checks": checks,
        "suites": results,
        "skipped_suites": skipped,
        "test_counts": {
            r["name"]: r.get("test_count") for r in results if r.get("test_count")
        },
        "all_ok": bool(
            checks["head_matches_expected"]
            and checks["working_tree_clean"]
            and checks["remote_matches_head"]
            and required_ok
            and tests_count > 0
            and web_ok
        ),
    }

    # evidence is written strictly AFTER the suites ran (N2: an unwritable
    # destination falls back to stdout and can never count as success)
    out = (
        Path(args.out)
        if args.out
        else ROOT / "docs" / "evidence" / "v2" / f"release_check_{head[:7]}.json"
    )
    evidence_written = write_evidence(out, evidence)
    print(
        json.dumps(
            {
                "out": str(out),
                "evidence_written": evidence_written,
                "all_ok": evidence["all_ok"],
                "checks": checks,
                "test_counts": evidence["test_counts"],
                "suites": [
                    {
                        "name": r["name"],
                        "ok": r["ok"],
                        "exit_code": r["exit_code"],
                        "error": r.get("error"),
                    }
                    for r in results
                ],
            },
            indent=1,
        )
    )
    return 0 if evidence["all_ok"] and evidence_written else 1


if __name__ == "__main__":
    raise SystemExit(main())
