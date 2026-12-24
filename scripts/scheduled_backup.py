#!/usr/bin/env python3
"""Scheduled full-instance backup for SQLite deployments (V2.2 Phase F).

Cron-able, side-effect-safe wrapper around the same ``create_backup`` the
owner clicks in System → Backups — one code path, one format, one leak scan.

    # daily at 03:17, keep 14 archives (crontab on the host):
    17 3 * * * cd /opt/ai-call-agent && .venv/bin/python scripts/scheduled_backup.py --keep 14

PostgreSQL deployments do NOT use this script — dump with ``pg_dump`` on a
schedule instead (docs/CLOUD_DEPLOYMENT.md §10). Exit codes: 0 success,
1 failure (so cron mail / a monitoring hook can see it).
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]


def prune(backups_dir: Path, *, keep: int) -> list[str]:
    """Delete all but the ``keep`` newest ``aca-backup-*.zip`` files.

    Only files matching the archive naming pattern are touched — anything
    else the operator keeps in that directory is left alone. Returns the
    removed names (for the log line).
    """
    if keep < 1:
        raise ValueError("keep must be >= 1")
    archives = sorted(
        backups_dir.glob("aca-backup-*.zip"), key=lambda p: p.stat().st_mtime, reverse=True
    )
    removed: list[str] = []
    for stale in archives[keep:]:
        stale.unlink(missing_ok=True)
        removed.append(stale.name)
    return removed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--keep",
        type=int,
        default=14,
        help="archives to keep after each run (default: 14)",
    )
    parser.add_argument(
        "--label",
        default="cron",
        help="label recorded in the manifest (default: cron)",
    )
    parser.add_argument(
        "--include-recordings",
        action="store_true",
        help="also archive call recordings (much larger)",
    )
    args = parser.parse_args(argv)

    # Import inside main so --help works without the app environment.
    sys.path.insert(0, str(REPO_ROOT / "apps" / "api"))
    from app.services.backup import backups_root, create_backup

    try:
        path, manifest = create_backup(
            include_recordings=args.include_recordings, label=args.label
        )
        removed = prune(backups_root(), keep=args.keep)
    except Exception as exc:
        print(
            json.dumps(
                {
                    "ok": False,
                    "at": datetime.now(UTC).isoformat(),
                    "error": f"{type(exc).__name__}: {exc}",
                }
            ),
            file=sys.stderr,
        )
        return 1

    print(
        json.dumps(
            {
                "ok": True,
                "at": datetime.now(UTC).isoformat(),
                "archive": path.name,
                "bytes": path.stat().st_size,
                "rows": sum((manifest.get("row_counts") or {}).values()),
                "pruned": removed,
            }
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
