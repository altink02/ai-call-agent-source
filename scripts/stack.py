"""Idempotent local stack control: start | stop | status | diagnostics.

Docker path (default): the `app` + `local` (CPU-only Ollama) Compose profiles.
Dev-lite path: `python scripts/dev.py migrate && python scripts/dev.py dev` (no Docker).

`diagnostics` never prints secret values — only whether each variable is set.

Usage:
    python scripts/stack.py start [--gpu]
    python scripts/stack.py stop
    python scripts/stack.py status
    python scripts/stack.py diagnostics [--json]
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
COMPOSE = REPO / "infra" / "docker" / "docker-compose.yml"
ENV_FILE = REPO / "infra" / "docker" / "app.env"
DOTENV = REPO / "infra" / "docker" / ".env"

SECRET_HINTS = ("KEY", "SECRET", "PASSWORD", "TOKEN", "CREDENTIAL")


def _run(cmd: list[str], *, timeout: int = 60) -> tuple[int, str]:
    try:
        proc = subprocess.run(cmd, cwd=str(REPO), capture_output=True, text=True, timeout=timeout)
        return proc.returncode, (proc.stdout or "") + (proc.stderr or "")
    except FileNotFoundError:
        return 127, f"command not found: {cmd[0]}"
    except subprocess.TimeoutExpired:
        return 124, f"timed out after {timeout}s: {' '.join(cmd)}"


def _http_ok(url: str, timeout: float = 3.0) -> tuple[bool, str]:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            return resp.status < 500, f"HTTP {resp.status}"
    except urllib.error.HTTPError as exc:
        return exc.code < 500, f"HTTP {exc.code}"
    except Exception as exc:
        return False, f"{type(exc).__name__}"


def _docker_ready() -> tuple[bool, str]:
    if shutil.which("docker") is None:
        return False, "docker CLI not on PATH"
    code, out = _run(["docker", "info", "--format", "{{.ServerVersion}}"], timeout=15)
    if code != 0:
        return False, "Docker daemon not reachable (is Docker Desktop running?)"
    return True, f"Docker engine {out.strip()}"


def _compose_profiles(args: argparse.Namespace) -> list[str]:
    profiles = ["--profile", "app", "--profile", "local"]
    if args.gpu:
        profiles = ["--profile", "app", "--profile", "gpu"]
    return profiles


def cmd_start(args: argparse.Namespace) -> int:
    ok, detail = _docker_ready()
    if not ok:
        print(f"FAIL start: {detail}")
        print("Alternative without Docker: python scripts/dev.py migrate && python scripts/dev.py dev")
        return 1
    if not ENV_FILE.is_file() or not DOTENV.is_file():
        print("FAIL start: missing infra/docker/app.env or infra/docker/.env")
        print("Copy infra/docker/app.env.example -> app.env and create .env with POSTGRES_PASSWORD.")
        return 1
    code, out = _run(
        ["docker", "compose", "-f", str(COMPOSE), *_compose_profiles(args), "up", "-d", "--wait"],
        timeout=600,
    )
    print(out.strip()[-1500:])
    if code != 0:
        print("FAIL start: docker compose up failed")
        return 1
    code, out = _run(
        ["docker", "compose", "-f", str(COMPOSE), "--profile", "app", "run", "--rm", "api",
         "alembic", "upgrade", "head"],
        timeout=300,
    )
    print("migrations:", "ok" if code == 0 else "FAILED")
    if code != 0:
        print(out.strip()[-800:])
        return 1
    print("PASS start: http://127.0.0.1:3000  (API http://127.0.0.1:8000)")
    return 0


def cmd_stop(args: argparse.Namespace) -> int:
    ok, detail = _docker_ready()
    if not ok:
        print(f"SKIP stop: {detail}")
        return 0
    code, out = _run(
        ["docker", "compose", "-f", str(COMPOSE), "--profile", "app", "--profile", "local",
         "--profile", "gpu", "down"],
        timeout=180,
    )
    print(out.strip()[-800:] or "stack stopped")
    return 0 if code == 0 else 1


def _port_open(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.8)
        return sock.connect_ex(("127.0.0.1", port)) == 0


def cmd_status(_args: argparse.Namespace) -> int:
    rows: list[tuple[str, str, str]] = []
    ok, detail = _docker_ready()
    rows.append(("docker", "PASS" if ok else "NOT RUN", detail))
    for name, url, port in (
        ("api", "http://127.0.0.1:8000/healthz", 8000),
        ("dashboard", "http://127.0.0.1:3000/login", 3000),
        ("llama.cpp (host)", "http://127.0.0.1:8080/health", 8080),
        ("ollama (host)", "http://127.0.0.1:11434/api/tags", 11434),
    ):
        if not _port_open(port):
            rows.append((name, "NOT RUN", f"port {port} closed"))
            continue
        good, info = _http_ok(url)
        rows.append((name, "PASS" if good else "FAIL", f"{url} -> {info}"))
    width = max(len(r[0]) for r in rows)
    for name, state, info in rows:
        print(f"{name:<{width}}  {state:<8} {info}")
    return 0


def _sanitized_env() -> dict[str, str]:
    out: dict[str, str] = {}
    for path in (DOTENV, ENV_FILE):
        if not path.is_file():
            continue
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            if any(h in key.upper() for h in SECRET_HINTS):
                out[f"{path.name}:{key}"] = "set" if value.strip() else "unset"
            else:
                out[f"{path.name}:{key}"] = value.strip()[:80]
    return out


def _disk_free_gb(path: Path) -> float | None:
    try:
        usage = shutil.disk_usage(path)
        return round(usage.free / (1024**3), 2)
    except OSError:
        return None


def cmd_diagnostics(args: argparse.Namespace) -> int:
    docker_ok, docker_detail = _docker_ready()
    code, head = _run(["git", "rev-parse", "HEAD"])
    _, branch = _run(["git", "rev-parse", "--abbrev-ref", "HEAD"])
    _, status = _run(["git", "status", "--porcelain"])
    report = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "os": platform.platform(),
        "python": sys.version.split()[0],
        "cpu_count": os.cpu_count(),
        "disk_free_gb": {
            "repo": _disk_free_gb(REPO),
            "home": _disk_free_gb(Path.home()),
        },
        "git": {
            "branch": branch.strip(),
            "head": head.strip() if code == 0 else "unknown",
            "dirty_files": [line for line in status.splitlines() if line.strip()][:20],
        },
        "docker": {"available": docker_ok, "detail": docker_detail},
        "env_files": _sanitized_env(),
        "ports": {str(p): _port_open(p) for p in (3000, 5432, 6379, 8000, 8080, 11434)},
    }
    if docker_ok:
        _, ps = _run(
            ["docker", "compose", "-f", str(COMPOSE), "--profile", "app", "--profile", "local",
             "ps", "--format", "{{.Name}} {{.State}} {{.Image}}"],
            timeout=30,
        )
        report["docker"]["services"] = ps.strip().splitlines()[:20]
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(json.dumps(report, indent=2))
        print("\n(sanitized: secret values are reported only as set/unset)")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    p_start = sub.add_parser("start")
    p_start.add_argument("--gpu", action="store_true", help="use the GPU Ollama profile instead of CPU")
    p_start.set_defaults(func=cmd_start)
    sub.add_parser("stop").set_defaults(func=cmd_stop)
    sub.add_parser("status").set_defaults(func=cmd_status)
    p_diag = sub.add_parser("diagnostics")
    p_diag.add_argument("--json", action="store_true")
    p_diag.set_defaults(func=cmd_diagnostics)
    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
