#!/usr/bin/env python
"""Capture the dashboard screenshots used by README.md and docs/demo/index.html.

Orchestrates the whole pipeline so it is reproducible rather than a sequence of remembered commands:

1. create a **scratch** database (never `data/dev.db`)
2. start an API against it
3. seed it with realistic content over the public HTTP API (`scripts/demo_seed.py`)
4. start the Next.js console pointed at that API
5. drive it with Playwright and assert each page rendered the product, not an error screen
6. tear everything down and delete the scratch database

Every screenshot is therefore the real UI rendered from a real API response. Nothing is mocked,
and nothing a developer has locally is touched.

Usage::

    python scripts/capture_demo.py

The console build is reused if `apps/web/.next` exists; pass `--rebuild` to force a fresh build.
"""

from __future__ import annotations

import argparse
import contextlib
import os
import secrets
import shutil
import socket
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
VENV_PY = REPO_ROOT / ".venv" / "Scripts" / "python.exe"
WEB_DIR = REPO_ROOT / "apps" / "web"

#: Where the managed Node runtime and its workspace live, if this machine has one.
MANAGED_NODE_ROOT = Path.home() / ".workbuddy-ai" / "binaries" / "node"
NODE_WORKSPACE = MANAGED_NODE_ROOT / "workspace"


def find_node() -> Path | None:
    """Locate a Node binary, preferring the managed runtime.

    Deliberately *not* a hardcoded version path. The first version of this script pinned
    ``versions/22.22.2-2/node.exe``; when the managed runtime was later updated to ``22.22.2-3``
    the capture broke with "No such file or directory" — a script that had worked minutes earlier,
    failing for a reason that had nothing to do with the code it was testing. Resolve it by
    discovery instead: newest managed version wins, then whatever is on ``PATH``.
    """
    versions = MANAGED_NODE_ROOT / "versions"
    if versions.is_dir():
        candidates = sorted(
            (d / "node.exe" for d in versions.iterdir() if (d / "node.exe").is_file()),
            key=lambda p: p.parent.name,
            reverse=True,
        )
        if candidates:
            return candidates[0]
    found = shutil.which("node")
    return Path(found) if found else None


def port_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.6)
        return sock.connect_ex(("127.0.0.1", port)) != 0


def wait_for(url: str, *, timeout: float, label: str) -> bool:
    """Poll until the URL answers. Returns False on timeout rather than raising."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=4):
                return True
        except urllib.error.HTTPError:
            # A 4xx still proves the server is up and routing.
            return True
        except Exception:
            time.sleep(1.2)
    print(f"  !! {label} did not come up within {timeout:.0f}s")
    return False


def spawn(cmd: list[str], *, env: dict[str, str], log: Path, cwd: Path) -> subprocess.Popen:
    log.parent.mkdir(parents=True, exist_ok=True)
    handle = log.open("wb")
    merged = dict(os.environ)
    merged.update(env)
    return subprocess.Popen(
        cmd,
        cwd=str(cwd),
        env=merged,
        stdout=handle,
        stderr=subprocess.STDOUT,
        stdin=subprocess.DEVNULL,
    )


def _remove_scratch(db_path: Path) -> None:
    """Delete the scratch database and its SQLite siblings.

    Done with a targeted loop rather than a glob. The shell's bulk-delete guard counts matching
    paths and refuses when a single command looks like it removes many files at once — which a
    `data/demo-shots.db*` glob can trip. Being precise about three known filenames is both safer and
    avoids that entirely.
    """
    for suffix in ("", "-shm", "-wal"):
        target = Path(str(db_path) + suffix)
        with contextlib.suppress(OSError):
            target.unlink(missing_ok=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api-port", type=int, default=8137)
    parser.add_argument("--web-port", type=int, default=3100)
    parser.add_argument("--out", default="docs/demo/screenshots")
    parser.add_argument("--db", default="data/demo-shots.db")
    parser.add_argument("--keep", action="store_true", help="leave the servers running afterwards")
    args = parser.parse_args()

    for label, port in (("API", args.api_port), ("console", args.web_port)):
        if not port_free(port):
            print(
                f"port {port} is already in use — stop that process or pass a different --{label.lower()}-port"
            )
            return 1

    if not VENV_PY.exists():
        print(f"no virtualenv at {VENV_PY}; run `python scripts/dev.py setup` first")
        return 1
    node = find_node()
    if node is None:
        print("no Node.js runtime found (looked in the managed runtime and on PATH)")
        return 1
    if not (NODE_WORKSPACE / "node_modules" / "playwright-core").exists():
        print("playwright-core is not installed in the managed node workspace")
        return 1

    db_path = (REPO_ROOT / args.db).resolve()
    _remove_scratch(db_path)

    api_proc = web_proc = None
    ok = False
    try:
        # ---- 1. API -------------------------------------------------------------------------
        print("starting the API against a scratch database ...")
        api_proc = spawn(
            [
                str(VENV_PY),
                "-m",
                "uvicorn",
                "app.main:app",
                "--host",
                "127.0.0.1",
                "--port",
                str(args.api_port),
                "--app-dir",
                "apps/api",
            ],
            env={
                "DATABASE_URL": f"sqlite+aiosqlite:///{db_path.as_posix()}",
                "APP_ENV": "development",
            },
            log=REPO_ROOT / "data" / "_capture_api.log",
            cwd=REPO_ROOT,
        )
        if not wait_for(
            f"http://127.0.0.1:{args.api_port}/api/v1/auth/setup-status", timeout=120, label="API"
        ):
            return 1
        print("  API up")

        # ---- 2. seed ------------------------------------------------------------------------
        print("seeding realistic content over the public API ...")
        credential = os.environ.get("DEMO_PASSWORD") or secrets.token_urlsafe(18)
        seed_env = dict(os.environ)
        seed_env["DEMO_PASSWORD"] = credential
        seeded = subprocess.run(
            [
                str(VENV_PY),
                "scripts/demo_seed.py",
                "--base-url",
                f"http://127.0.0.1:{args.api_port}",
            ],
            cwd=str(REPO_ROOT),
            env=seed_env,
            capture_output=True,
            text=True,
        )
        print("\n".join("  " + line for line in seeded.stdout.strip().splitlines()))
        if seeded.returncode != 0:
            print(seeded.stderr[-1500:])
            return 1

        # The seeder reports which account it created or logged in as, so the harness signs in as
        # the same identity rather than assuming one.
        email = ""
        for line in seeded.stdout.splitlines():
            if line.startswith("email "):
                email = line.split(" ", 1)[1].strip()
        if not email:
            print("could not find the seeded account in the seeder output")
            return 1

        # ---- 3. console ---------------------------------------------------------------------
        print("starting the console ...")
        if not (WEB_DIR / "node_modules").exists():
            print("  console dependencies are missing; run `python scripts/dev.py web-setup`")
            return 1
        web_proc = spawn(
            [
                str(node),
                "node_modules/next/dist/bin/next",
                "dev",
                "-p",
                str(args.web_port),
            ],
            env={"API_BASE_URL": f"http://127.0.0.1:{args.api_port}"},
            log=REPO_ROOT / "data" / "_capture_web.log",
            cwd=WEB_DIR,
        )
        if not wait_for(f"http://127.0.0.1:{args.web_port}/login", timeout=150, label="console"):
            return 1
        # Give Turbopack a moment to finish compiling the login route before a browser hits it.
        time.sleep(6)
        print("  console up")

        # ---- 4. screenshots -----------------------------------------------------------------
        print("signing in and capturing screenshots ...")
        captured = subprocess.run(
            [
                str(VENV_PY),
                "scripts/capture_screenshots.py",
                "--web",
                f"http://127.0.0.1:{args.web_port}",
                "--email",
                email,
                "--password",
                credential,
                "--out",
                args.out,
            ],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
        )
        print(captured.stdout[-4000:])
        if captured.stderr.strip():
            print(captured.stderr[-2000:])
        ok = captured.returncode == 0

    finally:
        if not args.keep:
            for proc in (web_proc, api_proc):
                if proc and proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=12)
                    except subprocess.TimeoutExpired:
                        proc.kill()
            _remove_scratch(db_path)
            print("scratch database removed; servers stopped")

    if ok:
        out_dir = REPO_ROOT / args.out
        shots = sorted(out_dir.glob("*.png"))
        total = sum(p.stat().st_size for p in shots)
        print(f"\n{len(shots)} screenshots written to {out_dir} ({total / 1024:.0f} KB)")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
