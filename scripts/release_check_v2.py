"""Lightweight release-check runner for the V2 local acceptance.

Accepts an exact expected revision, compares the approved remote branch,
optionally runs chosen verification suites, and writes machine-readable
evidence. No watcher, no auto-pull, no self-referential manifest hashes.

Usage:
  python scripts/release_check_v2.py --revision <sha> [--remote-ref origin/...]
      [--suite lint|types|targeted|tests|api]... [--out <json>]
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_REMOTE = "origin/arena/f5ba8a97-ai-call-agent-source"
API = os.environ.get("ACA_API_BASE", "http://127.0.0.1:8000")


def run(cmd: list[str], timeout: int = 600) -> dict:
    started = dt.datetime.now(dt.UTC).isoformat()
    try:
        proc = subprocess.run(
            cmd, cwd=ROOT, capture_output=True, text=True, timeout=timeout, check=False
        )
        return {
            "cmd": cmd,
            "returncode": proc.returncode,
            "ok": proc.returncode == 0,
            "started": started,
            "tail": (proc.stdout + "\n" + proc.stderr).strip()[-2500:],
        }
    except subprocess.TimeoutExpired as exc:
        return {
            "cmd": cmd,
            "returncode": None,
            "ok": False,
            "started": started,
            "tail": f"TIMEOUT after {timeout}s: {exc}",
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


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--revision", required=True, help="exact expected local HEAD SHA")
    parser.add_argument("--remote-ref", default=DEFAULT_REMOTE)
    parser.add_argument(
        "--suite",
        action="append",
        default=[],
        choices=["lint", "types", "targeted", "tests", "api"],
    )
    parser.add_argument("--out", default="")
    args = parser.parse_args()

    py = str(Path(sys.executable))
    head = git("rev-parse", "HEAD")
    status = git("status", "--porcelain=v1")
    remote_sha = git("ls-remote", "origin", f"refs/heads/{args.remote_ref.split('/', 1)[1]}").split()[0]
    checks: dict[str, object] = {
        "head_matches_expected": head == args.revision,
        "working_tree_clean": status == "",
        "remote_ref": args.remote_ref,
        "remote_sha": remote_sha,
        "remote_matches_head": remote_sha == head,
        "head": head,
        "status": status,
    }
    results: list[dict] = []
    for suite in args.suite:
        if suite == "lint":
            results.append(run([py, "-m", "ruff", "check", "."]))
        elif suite == "types":
            results.append(
                run([py, "-m", "mypy", "apps/api/app", "packages/tool-sdk", "packages/provider-sdk"])
            )
        elif suite == "targeted":
            results.append(
                run(
                    [
                        py, "-m", "pytest", "-o", "addopts=--strict-markers", "-q",
                        "tests/test_phase31_correctness.py",
                        "tests/test_phase31_end_to_end.py",
                        "tests/test_phase31_connections.py",
                        "tests/integration/test_phase31_existing_db.py",
                        "tests/test_piper_persistent.py",
                    ],
                    timeout=600,
                )
            )
        elif suite == "tests":
            results.append(
                run(
                    [
                        py, "-m", "pytest", "-o", "addopts=--strict-markers", "-q",
                        "-m", "not voice and not sip and not gpu and not load",
                    ],
                    timeout=900,
                )
            )
        elif suite == "api":
            checks["api_version"] = api_get("/api/v1/system/version")
            checks["api_health"] = api_get("/healthz")
            checks["api_ready"] = api_get("/readyz")

    evidence = {
        "generated_at": dt.datetime.now(dt.UTC).isoformat(),
        "expected_revision": args.revision,
        "checks": checks,
        "suites": results,
        "all_ok": bool(
            checks["head_matches_expected"]
            and checks["working_tree_clean"]
            and all(r["ok"] for r in results)
        ),
    }
    out = Path(args.out) if args.out else ROOT / "docs" / "evidence" / "v2" / f"release_check_{head[:7]}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(evidence, indent=1), encoding="utf-8")
    print(json.dumps({"out": str(out), "all_ok": evidence["all_ok"], "checks": checks}, indent=1))
    return 0 if evidence["all_ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
