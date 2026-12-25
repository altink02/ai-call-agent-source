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


def run(
    name: str, cmd: list[str], timeout: int = 1800, cwd: Path | None = None
) -> dict:
    """Run one suite and record command, timestamps, exit code, counts."""
    started = _now()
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
        tail = f"TIMEOUT after {timeout}s: {exc}"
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
        "ok": ok,
        "test_count": test_count,
        "source_files": source_files,
        "tail": tail,
    }


def git(*args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=ROOT, capture_output=True, text=True, check=True
    ).stdout.strip()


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
        run("web_build", ["npm", "run", "build"], timeout=900, cwd=web),
        run("web_types", ["npx", "tsc", "--noEmit"], timeout=600, cwd=web),
        run("web_tests", ["npm", "test"], timeout=900, cwd=web),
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
    head = git("rev-parse", "HEAD")
    status = git("status", "--porcelain=v1")
    try:
        remote_sha = git(
            "ls-remote", "origin", f"refs/heads/{args.remote_ref.split('/', 1)[1]}"
        ).split()[0]
        remote_error = None
    except (subprocess.SubprocessError, IndexError) as exc:
        remote_sha = ""
        remote_error = str(exc)

    checks: dict[str, object] = {
        "head_matches_expected": head == args.revision,
        "working_tree_clean": status == "",
        "remote_ref": args.remote_ref,
        "remote_sha": remote_sha,
        "remote_matches_head": bool(remote_sha) and remote_sha == head,
        "remote_error": remote_error,
        "head": head,
        "status": status,
    }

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

    # evidence is written strictly AFTER the suites ran
    out = (
        Path(args.out)
        if args.out
        else ROOT / "docs" / "evidence" / "v2" / f"release_check_{head[:7]}.json"
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(evidence, indent=1), encoding="utf-8")
    print(
        json.dumps(
            {
                "out": str(out),
                "all_ok": evidence["all_ok"],
                "checks": checks,
                "test_counts": evidence["test_counts"],
                "suites": [
                    {"name": r["name"], "ok": r["ok"], "exit_code": r["exit_code"]}
                    for r in results
                ],
            },
            indent=1,
        )
    )
    return 0 if evidence["all_ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
