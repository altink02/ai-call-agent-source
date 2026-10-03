"""Measure real latency on this machine (spec §14) and report it honestly.

Run via ``python scripts/dev.py benchmark`` or directly:

    python benchmarks/run_benchmark.py --runs 20 --language de --write

**What this measures.** The text-mode agent turn pipeline: prompt assembly, provider routing, the
tool-calling loop, and persistence. Those are the real implementations, and the per-stage numbers
come from ``CallMetric`` rows written *inside* the service — so the figures are not polluted by
HTTP or ASGI overhead.

**What this does NOT measure.** Anything to do with voice. There is no audio capture, no VAD, no
STT, no TTS, no jitter buffer and no transport. If you are looking for voice latency, this script
will tell you exactly which prerequisites are missing rather than inventing a number. See
``docs/VOICE_BENCHMARK.md`` for the methodology to run once that hardware exists.

Percentiles use the **same function the API uses** (imported, not reimplemented) so the numbers here
match what ``GET /api/v1/calls/metrics/latency`` reports.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import sys
import time
import uuid
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "apps" / "api"))

# --------------------------------------------------------------------------------------
# Environment must be configured BEFORE any application import.
#
# The benchmark uses its own database so a run never pollutes the developer's data/dev.db, and so
# repeated runs are comparable (an empty metrics table each time unless --keep-db is passed).
# --------------------------------------------------------------------------------------

DEFAULT_DB = REPO_ROOT / "data" / "benchmark.db"


def configure_environment(db_path: Path) -> None:
    os.environ.update(
        {
            "DATABASE_URL": f"sqlite+aiosqlite:///{db_path.as_posix()}",
            "SECRET_KEY": "benchmark-secret-key-0123456789abcdef0123456789abcdef",
            "SECRETS_ENCRYPTION_KEY": "YmVuY2htYXJrLWZlcm5ldC1rZXktcGxhY2Vob2xkZXItMDA=",
            "ENVIRONMENT": "development",  # the only literal that fits: this is a local dev-lite run
            "DEVELOPMENT_MODE": "true",
            "COMMERCIAL_MODE": "false",
            "DEPLOY_PROFILE": "dev-lite",
            "LOG_JSON": "false",
            "LOG_LEVEL": "ERROR",
            "LIVEKIT_ENABLED": "false",
            "SIP_ENABLED": "false",
            "STORAGE_LOCAL_ROOT": str(REPO_ROOT / "data" / "benchmark-storage"),
            "MODEL_DIR": str(REPO_ROOT / "data" / "benchmark-models"),
        }
    )


#: Must be a domain with a real TLD: the setup schema uses ``EmailStr``, which rejects
#: ``something@localhost``. Cost me a 422 to learn.
BENCH_EMAIL = "benchmark@example.com"
#: Must not contain the local-part of the email — the password policy rejects that, correctly.
BENCH_PASSWORD = "Correct-Horse-Battery-Staple-7"


# --------------------------------------------------------------------------------------
# Voice prerequisites
# --------------------------------------------------------------------------------------


def voice_prerequisites() -> list[tuple[str, bool, str]]:
    """What would have to be true before a *voice* latency number could be measured.

    Returned as data rather than prose so the report can state it precisely. Every one of these is
    currently unsatisfied on the reference machine, and each is checked rather than assumed.
    """
    checks: list[tuple[str, bool, str]] = []

    # 1. A CUDA GPU, or at least a discrete one. Integrated Intel cannot accelerate inference.
    try:
        from app.core.hardware import GpuVendor, detect_hardware

        report = detect_hardware()
        usable_gpu = any(g.usable_for_inference for g in report.gpus)
        nvidia = any(g.vendor is GpuVendor.NVIDIA for g in report.gpus)
        checks.append(
            (
                "CUDA-capable GPU",
                usable_gpu,
                f"{len(report.gpus)} GPU(s) detected, none usable for inference"
                if not usable_gpu
                else "usable GPU present",
            )
        )
        del nvidia
        ram_ok = report.ram_total_gb >= 16
        checks.append(
            (
                ">= 16 GB RAM",
                ram_ok,
                f"{report.ram_total_gb:.1f} GB detected",
            )
        )
    except Exception as exc:  # pragma: no cover - diagnostic path
        checks.append(("Hardware probe", False, repr(exc)))

    # 2. Model weights actually present on disk.
    model_dir = Path(os.environ["MODEL_DIR"])
    weights = (
        (
            any(model_dir.rglob("*.gguf"))
            or any(model_dir.rglob("*.bin"))
            or any(model_dir.rglob("*.onnx"))
        )
        if model_dir.exists()
        else False
    )
    # Report the path relative to the repo: an absolute path is machine-specific noise in a
    # generated document that may be read on another host.
    try:
        shown = model_dir.relative_to(REPO_ROOT).as_posix()
    except ValueError:
        shown = model_dir.name
    checks.append(
        (
            "Model weights downloaded",
            weights,
            f"no weights under {shown}/" if not weights else "weights found",
        )
    )

    # 3. A reachable LiveKit signalling server (WebRTC transport).
    try:
        from app.core.config import settings

        livekit = bool(getattr(settings, "livekit_url", "")) and bool(
            getattr(settings, "livekit_api_key", "")
        )
        checks.append(
            (
                "LiveKit configured",
                livekit,
                "LIVEKIT_URL / LIVEKIT_API_KEY unset" if not livekit else "configured",
            )
        )
    except Exception as exc:  # pragma: no cover - diagnostic path
        checks.append(("LiveKit configured", False, repr(exc)))

    # 4. A voice worker to drive the pipeline at all.
    #
    # Note the size check. ``apps/voice-worker`` is *scaffolded* — package directories, a
    # pyproject declaring the intended dependencies — but every Python file in it is 0 bytes. A
    # naive ``rglob("*.py")`` therefore reports the worker as "present", which is wrong and was a
    # real false positive in the first version of this script. Empty files are not an
    # implementation.
    worker_dir = REPO_ROOT / "apps" / "voice-worker"
    worker_modules = (
        [p for p in worker_dir.rglob("*.py") if p.stat().st_size > 0] if worker_dir.exists() else []
    )
    worker = len(worker_modules) > 0
    checks.append(
        (
            "Voice worker implemented",
            worker,
            f"scaffold only — {len(list(worker_dir.rglob('*.py')))} Python file(s), all empty"
            if not worker and worker_dir.exists()
            else ("no directory" if not worker else f"{len(worker_modules)} non-empty module(s)"),
        )
    )

    return checks


# --------------------------------------------------------------------------------------
# The benchmark itself
# --------------------------------------------------------------------------------------


def _auth_headers(client: Any) -> tuple[dict[str, str], str]:
    """Bootstrap the first organisation and return (headers, tenant_id)."""
    status = client.get("/api/v1/auth/setup-status")
    status.raise_for_status()

    if status.json().get("needs_setup", True):
        response = client.post(
            "/api/v1/auth/setup",
            json={
                "email": BENCH_EMAIL,
                "password": BENCH_PASSWORD,
                "full_name": "Benchmark",
                "organization_name": "Benchmark Org",
                "organization_slug": f"bench-{uuid.uuid4().hex[:6]}",
                "country_code": "DE",
            },
        )
        response.raise_for_status()
        token = response.json()["access_token"]
    else:
        response = client.post(
            "/api/v1/auth/login", json={"email": BENCH_EMAIL, "password": BENCH_PASSWORD}
        )
        response.raise_for_status()
        token = response.json()["access_token"]

    headers = {"Authorization": f"Bearer {token}"}
    tenant = client.get("/api/v1/system/tenant", headers=headers)
    tenant.raise_for_status()
    tenant_id = tenant.json()["id"]
    return {**headers, "X-Tenant-Id": tenant_id}, tenant_id


def _ensure_agent(client: Any, headers: dict[str, str], language: str) -> str:
    created = client.post(
        "/api/v1/agents",
        headers=headers,
        json={
            "name": f"Benchmark agent {uuid.uuid4().hex[:6]}",
            "template": "customer_support",
            "default_language": language,
            "supported_languages": ["de", "sq", "en"],
        },
    )
    created.raise_for_status()
    agent_id = created.json()["id"]

    # The body is required even though every field has a default: FastAPI treats a non-Optional
    # model as a required body.
    published = client.post(
        f"/api/v1/agents/{agent_id}/publish",
        headers=headers,
        json={"label": "benchmark", "changelog": "published by run_benchmark.py"},
    )
    if published.status_code not in (200, 201):
        raise RuntimeError(f"could not publish the benchmark agent: {published.text}")
    return agent_id


def run(args: argparse.Namespace) -> int:
    db_path = Path(args.db).resolve()
    db_path.parent.mkdir(parents=True, exist_ok=True)
    if args.fresh and db_path.exists():
        db_path.unlink()
        for suffix in ("-shm", "-wal"):
            sibling = db_path.with_name(db_path.name + suffix)
            if sibling.exists():
                sibling.unlink()

    configure_environment(db_path)

    from app.core.hardware import detect_hardware
    from app.main import create_app
    from fastapi.testclient import TestClient

    hardware = detect_hardware()

    print("=" * 78)
    print("BENCHMARK  (spec §14 — latency measurement)")
    print("=" * 78)
    print()
    print("MACHINE")
    print(f"  CPU      {hardware.cpu_name}")
    cores = f"{hardware.cpu_cores}" + ("" if hardware.cpu_cores_exact else " (est.)")
    print(f"  Cores    {cores} physical / {hardware.cpu_threads} threads")
    print(
        f"  RAM      {hardware.ram_total_gb:.1f} GB total, {hardware.ram_available_gb:.2f} GB free"
    )
    print(f"  GPU      {', '.join(g.name for g in hardware.gpus) or 'none'}")
    print(f"  Profile  {hardware.profile.value}")
    print(f"  Python   {platform.python_version()} on {platform.system()}")
    print()

    app = create_app()
    results: dict[str, Any] = {
        "machine": {
            "cpu": hardware.cpu_name,
            "cores": hardware.cpu_cores,
            "cores_exact": hardware.cpu_cores_exact,
            "threads": hardware.cpu_threads,
            "ram_total_gb": round(hardware.ram_total_gb, 2),
            "ram_available_gb": round(hardware.ram_available_gb, 2),
            "gpus": [g.name for g in hardware.gpus],
            "profile": hardware.profile.value,
            "python": platform.python_version(),
            "platform": platform.system(),
        },
        "runs_requested": args.runs,
        "language": args.language,
    }

    with TestClient(app) as client:
        headers, tenant_id = _auth_headers(client)
        agent_id = _ensure_agent(client, headers, args.language)
        results["tenant_id"] = tenant_id
        results["agent_id"] = agent_id

        print("PIPELINE   text-mode agent turn (no audio, no transport)")
        print(f"Language   {args.language}")
        print(f"Runs       {args.runs}")
        print(f"Database   {db_path}")
        print()

        # Warm-up: the first run pays for lazy imports, model/template loading and JIT. Reporting it
        # would inflate every percentile, and discarding it silently would be dishonest — so it is
        # discarded *explicitly*, and stated in the report.
        warmup = args.warmup
        if warmup:
            print(f"Warming up ({warmup} run(s), discarded) ...")
            for _ in range(warmup):
                client.post(
                    "/api/v1/calls/simulate",
                    params={"agent_id": agent_id, "language": args.language},
                    headers=headers,
                )

        print("Measuring ...")
        wall_times: list[float] = []
        failures = 0
        for index in range(args.runs):
            started = time.perf_counter()
            response = client.post(
                "/api/v1/calls/simulate",
                params={"agent_id": agent_id, "language": args.language},
                headers=headers,
            )
            elapsed_ms = (time.perf_counter() - started) * 1000
            if response.status_code != 200:
                failures += 1
                print(f"  run {index + 1}: FAILED ({response.status_code}) {response.text[:120]}")
                continue
            wall_times.append(elapsed_ms)
            print(f"  run {index + 1:>3}: {elapsed_ms:8.1f} ms wall")

        results["failures"] = failures
        results["wall_ms"] = {
            "count": len(wall_times),
            "min": round(min(wall_times), 2) if wall_times else None,
            "max": round(max(wall_times), 2) if wall_times else None,
            "mean": round(sum(wall_times) / len(wall_times), 2) if wall_times else None,
        }

        # Per-stage numbers come from CallMetric rows written by the service, so they exclude the
        # in-process ASGI overhead that the wall-clock figures include.
        latency = client.get(
            "/api/v1/calls/metrics/latency", params={"window_hours": 1}, headers=headers
        )
        latency.raise_for_status()
        report = latency.json()
        results["latency"] = report

    print()
    print("=" * 78)
    print("RESULTS — TEXT-MODE TURN PIPELINE")
    print("=" * 78)
    print()

    stages = report.get("stages") or []
    if not stages:
        print("  No latency samples were recorded. That is an absence of data, not a measurement")
        print("  of zero — nothing should be concluded from this run.")
    else:
        header = f"  {'stage':<26}{'n':>5}{'p50':>10}{'p90':>10}{'p95':>10}{'p99':>10}{'max':>10}"
        print(header)
        print("  " + "-" * (len(header) - 2))
        for stage in sorted(stages, key=lambda s: s["stage"]):
            print(
                f"  {stage['stage']:<26}{stage['samples']:>5}"
                f"{stage['p50']:>10.1f}{stage['p90']:>10.1f}{stage['p95']:>10.1f}"
                f"{stage['p99']:>10.1f}{stage['max']:>10.1f}"
            )

    end_to_end = report.get("end_to_end")
    if end_to_end:
        print()
        print(
            f"  end-to-end turn: n={end_to_end['samples']} "
            f"p50={end_to_end['p50']:.1f} ms  p90={end_to_end['p90']:.1f} ms  "
            f"p95={end_to_end['p95']:.1f} ms  p99={end_to_end['p99']:.1f} ms"
        )
    print()
    for note in report.get("notes") or []:
        print(f"  NOTE: {note}")

    if results["wall_ms"]["count"]:
        print()
        print(
            f"  wall clock (includes in-process HTTP): "
            f"mean {results['wall_ms']['mean']:.1f} ms, max {results['wall_ms']['max']:.1f} ms"
        )

    # ----------------------------------------------------------------------------------
    # The part that matters most: saying clearly what was NOT measured.
    # ----------------------------------------------------------------------------------
    print()
    print("=" * 78)
    print("NOT MEASURED — VOICE PIPELINE")
    print("=" * 78)
    print()
    print("  No voice latency was measured. There is no audio path in this build:")
    print("  no capture, no VAD, no STT, no TTS, no jitter buffer, no transport.")
    print()
    print("  Prerequisites, each checked rather than assumed:")
    print()

    checks = voice_prerequisites()
    results["voice_prerequisites"] = [
        {"requirement": name, "satisfied": ok, "detail": detail} for name, ok, detail in checks
    ]
    for name, ok, detail in checks:
        mark = "OK  " if ok else "MISS"
        print(f"    [{mark}] {name:<28} {detail}")

    missing = [name for name, ok, _ in checks if not ok]
    print()
    if missing:
        print(f"  {len(missing)} of {len(checks)} prerequisites are unsatisfied, so a voice")
        print("  measurement is impossible on this machine. No number is reported, because any")
        print("  number would be fiction. See docs/VOICE_BENCHMARK.md for the procedure.")
    else:
        print("  All prerequisites appear satisfied — run the voice scenario suite to measure.")

    results["voice_measured"] = False
    results["voice_missing_prerequisites"] = missing

    if args.json:
        print()
        print(json.dumps(results, indent=2, default=str))

    if args.write:
        out = REPO_ROOT / "docs" / "BENCHMARK_RESULTS.md"
        out.write_text(render_markdown(results), encoding="utf-8")
        print()
        print(f"  Wrote {out.relative_to(REPO_ROOT)}")

    print()
    print("=" * 78)
    if failures:
        print(f"BENCHMARK COMPLETED WITH {failures} FAILED RUN(S)")
        return 1
    print("BENCHMARK COMPLETE — text pipeline measured, voice pipeline not measured")
    return 0


# --------------------------------------------------------------------------------------
# Report rendering
# --------------------------------------------------------------------------------------


def render_markdown(results: dict[str, Any]) -> str:
    machine = results["machine"]
    latency = results.get("latency") or {}
    stages = sorted(latency.get("stages") or [], key=lambda s: s["stage"])
    end_to_end = latency.get("end_to_end")
    wall = results.get("wall_ms") or {}

    lines: list[str] = [
        "# Benchmark Results",
        "",
        "**This file is generated** by `python scripts/dev.py benchmark`. Do not edit by hand.",
        "",
        "It reports **text-mode agent turn latency only**. No voice latency was measured, and none",
        "is reported. The methodology for measuring voice lives in",
        "[`VOICE_BENCHMARK.md`](VOICE_BENCHMARK.md) — this file is the results of what could",
        "actually be run.",
        "",
        "---",
        "",
        "## Machine",
        "",
        "| Item | Value |",
        "|---|---|",
        f"| CPU | {machine['cpu']} |",
        f"| Cores | {machine['cores']}{'' if machine['cores_exact'] else ' (estimated)'} "
        f"physical / {machine['threads']} threads |",
        f"| RAM | {machine['ram_total_gb']} GB total, {machine['ram_available_gb']} GB free |",
        f"| GPU | {', '.join(machine['gpus']) or 'none'} |",
        f"| Hardware profile | `{machine['profile']}` |",
        f"| Python | {machine['python']} on {machine['platform']} |",
        "",
        "## What was measured",
        "",
        "- **Pipeline:** text-mode agent turn — prompt assembly, provider routing, tool loop,",
        "  persistence",
        f"- **Language:** `{results['language']}`",
        f"- **Runs requested:** {results['runs_requested']}, **failed:** {results.get('failures', 0)}",
        "- **Source of the numbers:** `CallMetric` rows written inside the service, so the figures",
        "  exclude HTTP/ASGI overhead. Wall-clock is reported separately and does include it.",
        "",
        "## Per-stage latency",
        "",
    ]

    if not stages:
        lines += [
            "**No samples were recorded.** This is an absence of data, not a measurement of zero.",
            "Nothing should be concluded from this run.",
            "",
        ]
    else:
        lines += [
            "| Stage | n | p50 (ms) | p90 (ms) | p95 (ms) | p99 (ms) | max (ms) |",
            "|---|---|---|---|---|---|---|",
        ]
        for stage in stages:
            lines.append(
                f"| `{stage['stage']}` | {stage['samples']} | {stage['p50']} | {stage['p90']} | "
                f"{stage['p95']} | {stage['p99']} | {stage['max']} |"
            )
        lines.append("")

    if end_to_end:
        lines += [
            f"**End-to-end turn:** n={end_to_end['samples']}, "
            f"p50={end_to_end['p50']} ms, p90={end_to_end['p90']} ms, "
            f"p95={end_to_end['p95']} ms, p99={end_to_end['p99']} ms.",
            "",
        ]
    if wall.get("count"):
        lines += [
            f"**Wall clock** (includes in-process HTTP): mean {wall['mean']} ms, "
            f"max {wall['max']} ms across {wall['count']} runs.",
            "",
        ]
    for note in latency.get("notes") or []:
        lines.append(f"> {note}")
    if latency.get("notes"):
        lines.append("")

    lines += [
        "## Not measured — voice pipeline",
        "",
        "**No voice latency was measured.** There is no audio path in this build: no capture, no VAD,",
        "no STT, no TTS, no jitter buffer, no transport.",
        "",
        "| Prerequisite | Satisfied | Detail |",
        "|---|---|---|",
    ]
    for item in results.get("voice_prerequisites", []):
        mark = "yes" if item["satisfied"] else "**no**"
        lines.append(f"| {item['requirement']} | {mark} | {item['detail']} |")
    lines.append("")

    missing = results.get("voice_missing_prerequisites") or []
    if missing:
        lines += [
            f"{len(missing)} prerequisite(s) unsatisfied, so a voice measurement is impossible on",
            "this machine. No number is reported, because any number would be fiction.",
            "",
        ]
    else:
        lines += ["All prerequisites satisfied — run the voice scenario suite to measure.", ""]

    lines += [
        "## Reproducing",
        "",
        "```bash",
        f"python scripts/dev.py benchmark --runs {results['runs_requested']} "
        f"--language {results['language']} --write",
        "```",
        "",
        "The benchmark uses its own database (`data/benchmark.db`) so a run never touches",
        "`data/dev.db`. Pass `--fresh` to start from an empty metrics table.",
        "",
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="run_benchmark.py",
        description="Measure text-pipeline latency and report what could not be measured.",
    )
    parser.add_argument("--runs", type=int, default=10, help="measured runs (default: 10)")
    parser.add_argument("--warmup", type=int, default=1, help="discarded warm-up runs (default: 1)")
    parser.add_argument(
        "--language", default="de", choices=["de", "sq", "en"], help="agent language"
    )
    parser.add_argument("--db", default=str(DEFAULT_DB), help="benchmark database path")
    parser.add_argument("--fresh", action="store_true", help="delete the benchmark DB first")
    parser.add_argument("--json", action="store_true", help="also print the raw JSON result")
    parser.add_argument("--write", action="store_true", help="write docs/BENCHMARK_RESULTS.md")
    args = parser.parse_args(argv)

    if args.runs < 1:
        parser.error("--runs must be at least 1")
    return run(args)


if __name__ == "__main__":
    raise SystemExit(main())
