"""Read-only local storage monitor (Phase 2/3 operations helper).

Reports the things that have actually filled this machine before — physical free space,
the LucidLink data cache, model files, WorkBuddy workspaces, Docker's virtual disk,
temporary files, logs and development caches — and prints conservative warnings.

It never deletes, moves or truncates anything: it only reads sizes and, when available,
asks the LucidLink CLI for cache info. Safe to run at any time (including while a model
is being served).

Usage:
    python scripts/storage_monitor.py            # human-readable report
    python scripts/storage_monitor.py --json     # machine-readable
    python scripts/storage_monitor.py --root D:\\  # override the drive checked

Thresholds are project safety thresholds, not Windows requirements:
    < 15 GiB  limited space — review upcoming downloads
    < 10 GiB  defer large installations and builds until budgeted
    <  5 GiB  suspend non-essential downloads and disk-intensive work
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from pathlib import Path

GIB = 1024**3

#: Project safety thresholds in GiB of free physical space (most severe last).
THRESHOLDS: tuple[tuple[float, str, str], ...] = (
    (15.0, "limited", "limited space — review upcoming downloads"),
    (10.0, "defer", "defer large installations and builds until budgeted"),
    (5.0, "suspend", "suspend non-essential downloads and disk-intensive work"),
)


@dataclass(slots=True)
class Area:
    """One measured storage consumer."""

    key: str
    label: str
    path: str
    exists: bool
    bytes: int
    detail: str = ""


def classify_free_space(free_gib: float) -> tuple[str, str]:
    """Return (level, message) for the free-space budget.

    ``level`` is one of ``ok``, ``limited``, ``defer``, ``suspend``.
    """
    # Check the most severe threshold first (5 GiB, then 10, then 15).
    for threshold, level, message in sorted(THRESHOLDS):
        if free_gib < threshold:
            return level, message
    return "ok", "enough free space for normal work"


def _dir_size(path: Path, *, max_entries: int = 400_000) -> int:
    """Total apparent size of files under ``path`` (bounded walk, never follows links)."""
    total = 0
    seen = 0
    stack = [path]
    while stack:
        current = stack.pop()
        try:
            with os.scandir(current) as it:
                for entry in it:
                    seen += 1
                    if seen > max_entries:
                        return total
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(Path(entry.path))
                        elif entry.is_file(follow_symlinks=False):
                            total += entry.stat(follow_symlinks=False).st_size
                    except OSError:
                        continue
        except OSError:
            continue
    return total


def _file_size(path: Path) -> int:
    try:
        return path.stat().st_size
    except OSError:
        return 0


def _lucid_cli() -> str | None:
    """Locate the LucidLink CLI without assuming it is on PATH."""
    found = shutil.which("lucid")
    if found:
        return found
    candidates = [
        Path(r"C:\Program Files\LucidLink\bin\Lucid.exe"),
        Path("/Applications/Lucid.app/Contents/MacOS/lucid"),
        Path("/usr/local/bin/lucid"),
    ]
    for candidate in candidates:
        if candidate.exists():
            return str(candidate)
    return None


def lucid_cache_info(timeout_s: float = 8.0) -> dict[str, str]:
    """Ask the LucidLink CLI for cache state; empty dict when unavailable."""
    cli = _lucid_cli()
    if not cli:
        return {}
    try:
        proc = subprocess.run(
            [cli, "cache", "--info"],
            capture_output=True,
            text=True,
            timeout=timeout_s,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return {}
    if proc.returncode != 0:
        return {}
    info: dict[str, str] = {}
    for line in proc.stdout.splitlines():
        if ":" in line:
            key, _, value = line.partition(":")
            info[key.strip()] = value.strip()
    return info


def _parse_size_gib(value: str) -> float | None:
    """Parse strings like '2.34GiB', '3GiB', '2395MiB', '0B' into GiB."""
    text = value.strip()
    for suffix, factor in (("TiB", 1024.0), ("GiB", 1.0), ("MiB", 1 / 1024.0), ("KiB", 1 / 1024.0**2)):
        if text.endswith(suffix):
            try:
                return float(text[: -len(suffix)]) * factor
            except ValueError:
                return None
    if text.endswith("B"):
        try:
            return float(text[:-1]) / GIB
        except ValueError:
            return None
    return None


def _home() -> Path:
    return Path.home()


def collect_areas(*, root: str | None = None, workspace_root: Path | None = None) -> list[Area]:
    """Measure the known storage consumers. Missing paths are reported with exists=False."""
    home = _home()
    local = home / "AppData" / "Local"
    is_windows = os.name == "nt"
    areas: list[Area] = []

    def add_dir(key: str, label: str, path: Path, detail: str = "") -> None:
        exists = path.exists()
        areas.append(Area(key, label, str(path), exists, _dir_size(path) if exists else 0, detail))

    if is_windows:
        add_dir("workbuddy_install", "WorkBuddy installation",
                local / "Programs" / "WorkBuddyAI", "installed application")
        add_dir("workbuddy_spaces", "WorkBuddy workspaces",
                home / "WorkBuddy AI", "all spaces (includes this project)")
        add_dir("workbuddy_state", "WorkBuddy state/logs",
                home / ".workbuddy-ai", "sessions, plugins, binaries, logs")
        add_dir("temp", "Windows temporary files", local / "Temp")
        add_dir("npm_cache", "npm cache", local / "npm-cache")
        add_dir("pip_cache", "pip cache", local / "pip")
        add_dir("lucid_cache", "LucidLink local cache",
                home / ".lucid", "local block cache of the mounted filespace")
        vhdx = local / "Docker" / "wsl"
        if vhdx.exists():
            total = sum(_file_size(p) for p in vhdx.rglob("*.vhdx"))
            areas.append(Area("docker", "Docker virtual disk", str(vhdx), True, total,
                              "WSL2 virtual disks; never delete or move while Docker runs"))
        chrome = local / "Google" / "Chrome" / "User Data"
        add_dir("chrome", "Chrome user data", chrome,
                "profiles + browser caches; clear caches from Chrome settings")
    else:
        add_dir("temp", "Temporary files", Path("/tmp"))
        add_dir("lucid_cache", "LucidLink local cache", home / ".lucid")

    if workspace_root is not None:
        nested = workspace_root / "ai-call-agent-source"
        repo = nested if nested.exists() else workspace_root
        add_dir("project", "This project workspace", workspace_root)
        add_dir("project_venv", "Project Python venv", repo / ".venv")
        add_dir("project_node_modules", "Project node_modules", repo / "apps" / "web" / "node_modules")
        add_dir("project_next", "Next.js build output", repo / "apps" / "web" / ".next")
        add_dir("project_logs", "Application logs", repo / "data")
        for cache_name in (".mypy_cache", ".pytest_cache", ".ruff_cache"):
            add_dir(f"cache_{cache_name.strip('.')}", f"Dev cache {cache_name}", repo / cache_name)

    models = Path(r"C:\Volumes\localai\test\AI-Models") if is_windows else home / "AI-Models"
    if models.exists():
        total = _dir_size(models)
        areas.append(Area("ai_models", "AI model files (LucidLink)",
                          str(models), True, total,
                          "logical size in the filespace; SSD cost is the LucidLink cache copy"))
    add_dir("local_runtime", "Local AI runtime (llama.cpp / Piper)",
            home / ".local", "binaries + speech models outside LucidLink")

    return areas


def build_report(*, root: str | None = None, workspace_root: Path | None = None) -> dict[str, object]:
    root = root or ("C:\\" if os.name == "nt" else "/")
    usage = shutil.disk_usage(root)
    free_gib = usage.free / GIB
    level, message = classify_free_space(free_gib)
    cache = lucid_cache_info()
    cache_gib = _parse_size_gib(cache.get("Current size on disk", ""))
    cache_limit_gib = _parse_size_gib(cache.get("Cache limit", ""))
    areas = collect_areas(root=root, workspace_root=workspace_root)
    warnings: list[str] = []
    if level != "ok":
        warnings.append(f"free space {free_gib:.1f} GiB: {message}")
    if (
        cache_gib is not None
        and cache_limit_gib is not None
        and cache_limit_gib > 0
        and cache_gib >= cache_limit_gib * 0.9
    ):
        warnings.append(
            f"LucidLink cache {cache_gib:.2f} GiB is near its {cache_limit_gib:.1f} GiB limit; "
            "eviction will slow model reads"
        )
    return {
        "root": root,
        "total_gib": round(usage.total / GIB, 2),
        "free_gib": round(free_gib, 2),
        "used_gib": round(usage.used / GIB, 2),
        "free_level": level,
        "free_message": message,
        "lucid_cache": cache,
        "lucid_cache_gib": round(cache_gib, 2) if cache_gib is not None else None,
        "lucid_cache_limit_gib": round(cache_limit_gib, 2) if cache_limit_gib is not None else None,
        "areas": [asdict(a) for a in areas],
        "warnings": warnings,
    }


def _fmt(n: int | float) -> str:
    value = float(n)
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if abs(value) < 1024.0 or unit == "TiB":
            return f"{value:.1f} {unit}"
        value /= 1024.0
    return f"{value:.1f} TiB"


def format_report(report: dict[str, object]) -> str:
    lines: list[str] = []
    lines.append(f"Storage report for {report['root']}")
    lines.append(
        f"  physical free: {report['free_gib']} GiB of {report['total_gib']} GiB "
        f"({report['free_level']}: {report['free_message']})"
    )
    cache = report.get("lucid_cache")
    if isinstance(cache, dict) and cache:
        lines.append(
            "  LucidLink cache: "
            f"{report.get('lucid_cache_gib')} GiB used, limit {report.get('lucid_cache_limit_gib')} GiB, "
            f"remaining upload {cache.get('Remaining upload', '?')}, pinned {cache.get('Pinned size on disk', '?')}"
        )
    else:
        lines.append("  LucidLink cache: CLI not available or filespace not linked")
    lines.append("")
    lines.append(f"  {'area':32} {'size':>12}  path")
    areas: Iterable[dict[str, object]] = report["areas"]  # type: ignore[assignment]
    for area in sorted(areas, key=lambda a: -float(a["bytes"] or 0)):  # type: ignore[arg-type]
        mark = "" if area["exists"] else " (not present)"
        lines.append(
            f"  {str(area['label'])[:32]:32} {_fmt(float(area['bytes'] or 0)):>12}  {area['path']}{mark}"
        )
    warnings = report.get("warnings") or []
    if warnings:
        lines.append("")
        lines.append("Warnings:")
        for warning in warnings:  # type: ignore[union-attr]
            lines.append(f"  - {warning}")
    lines.append("")
    lines.append("Read-only report: nothing was deleted or moved.")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Read-only storage monitor")
    parser.add_argument("--root", default=None, help="drive or mount point to check (default C:\\)")
    parser.add_argument("--json", action="store_true", help="print JSON instead of text")
    parser.add_argument("--workspace", default=None, help="workspace directory to include")
    args = parser.parse_args(argv)
    workspace = Path(args.workspace) if args.workspace else Path(__file__).resolve().parent.parent
    report = build_report(root=args.root, workspace_root=workspace)
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(format_report(report))
    return 0


if __name__ == "__main__":
    sys.exit(main())
