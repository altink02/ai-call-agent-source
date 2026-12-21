#!/usr/bin/env python
"""Cross-platform task runner for the AI Call Agent platform.

Why this exists instead of a bare ``Makefile``: ``make`` is not installed on Windows by default,
and Windows is the reference machine for this project (the ``dev-lite`` profile is designed around
it). A task runner that cannot run on the developer's own machine is not a task runner. The
``Makefile`` at the repository root simply forwards to this script, so both work and there is
exactly one implementation of each task.

Usage::

    python scripts/dev.py <command> [options]

Run ``python scripts/dev.py --help`` for the full list. (There is no ``help`` subcommand; the
docstring here used to claim there was, which sent anyone following it into an argparse error.)
"""

from __future__ import annotations

import argparse
import os
import platform
import shutil
import subprocess
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
IS_WINDOWS = platform.system() == "Windows"
VENV_DIR = REPO_ROOT / ".venv"


def venv_python() -> Path:
    """The interpreter inside the project venv, falling back to the current one."""
    candidate = VENV_DIR / ("Scripts/python.exe" if IS_WINDOWS else "bin/python")
    return candidate if candidate.exists() else Path(sys.executable)


def venv_bin(name: str) -> str:
    """Resolve a console script from the venv, falling back to `python -m <name>`."""
    suffix = ".exe" if IS_WINDOWS else ""
    candidate = VENV_DIR / ("Scripts" if IS_WINDOWS else "bin") / f"{name}{suffix}"
    return str(candidate) if candidate.exists() else name


def run(
    args: list[str],
    *,
    check: bool = True,
    env: dict[str, str] | None = None,
    cwd: Path | None = None,
) -> int:
    """Run a subprocess, streaming output. Returns the exit code."""
    printable = " ".join(args)
    print(f"\n\033[36m$ {printable}\033[0m" if not IS_WINDOWS else f"\n$ {printable}")
    merged = dict(os.environ)
    if env:
        merged.update(env)
    result = subprocess.run(args, cwd=cwd or REPO_ROOT, env=merged)
    if check and result.returncode != 0:
        raise SystemExit(result.returncode)
    return result.returncode


# --------------------------------------------------------------------------------------
# Tasks
# --------------------------------------------------------------------------------------


def task_setup(args: argparse.Namespace) -> int:
    """Create the virtual environment and install every workspace package."""
    if not VENV_DIR.exists():
        print("creating virtual environment ...")
        run([sys.executable, "-m", "venv", str(VENV_DIR)])

    py = str(venv_python())
    # `uv` is used when available because it is dramatically faster on a cold cache, but pip is a
    # valid fallback so a contributor without uv is not blocked.
    if shutil.which("uv"):
        run(
            [
                "uv",
                "pip",
                "install",
                "--python",
                py,
                "-e",
                "apps/api",
                "-e",
                "packages/provider-sdk",
                "-e",
                "packages/tool-sdk",
            ]
        )
        run(
            [
                "uv",
                "pip",
                "install",
                "--python",
                py,
                "pytest",
                "pytest-asyncio",
                "pytest-cov",
                "ruff",
                "mypy",
                "httpx",
                "tzdata",
            ]
        )
    else:
        run([py, "-m", "pip", "install", "--upgrade", "pip"])
        run(
            [
                py,
                "-m",
                "pip",
                "install",
                "-e",
                "apps/api",
                "-e",
                "packages/provider-sdk",
                "-e",
                "packages/tool-sdk",
            ]
        )
        run(
            [
                py,
                "-m",
                "pip",
                "install",
                "pytest",
                "pytest-asyncio",
                "pytest-cov",
                "ruff",
                "mypy",
                "httpx",
                "tzdata",
            ]
        )

    print("\nsetup complete. Next:  python scripts/dev.py migrate && python scripts/dev.py dev")
    return 0


def task_dev(args: argparse.Namespace) -> int:
    """Run the API with autoreload."""
    return run(
        [
            str(venv_python()),
            "-m",
            "uvicorn",
            "app.main:app",
            "--reload",
            "--host",
            args.host,
            "--port",
            str(args.port),
            "--app-dir",
            "apps/api",
        ]
    )


def task_serve(args: argparse.Namespace) -> int:
    """Run the API without autoreload (closer to production)."""
    return run(
        [
            str(venv_python()),
            "-m",
            "uvicorn",
            "app.main:app",
            "--host",
            args.host,
            "--port",
            str(args.port),
            "--app-dir",
            "apps/api",
        ]
    )


def _npm() -> str:
    """Resolve the npm executable, which on Windows is ``npm.cmd`` and needs the extension."""
    for name in ("npm.cmd", "npm") if IS_WINDOWS else ("npm",):
        found = shutil.which(name)
        if found:
            return found
    return "npm"


WEB_DIR = REPO_ROOT / "apps" / "web"


def task_web(args: argparse.Namespace) -> int:
    """Run the dashboard dev server (Next.js). Needs the API running separately."""
    if not (WEB_DIR / "package.json").exists():
        print("apps/web is missing. Run:  python scripts/dev.py web-setup", file=sys.stderr)
        return 1
    if not (WEB_DIR / "node_modules").exists():
        print("dashboard dependencies are not installed. Run:  python scripts/dev.py web-setup")
        return 1
    return run(
        [_npm(), "run", "dev", "--", "--port", str(args.port)],
        cwd=WEB_DIR,
    )


def task_web_setup(args: argparse.Namespace) -> int:
    """Install the dashboard's npm dependencies."""
    if not (WEB_DIR / "package.json").exists():
        print(f"no package.json at {WEB_DIR}", file=sys.stderr)
        return 1
    return run([_npm(), "install"], cwd=WEB_DIR)


def task_web_build(args: argparse.Namespace) -> int:
    """Type-check and build the dashboard for production."""
    return run([_npm(), "run", "build"], cwd=WEB_DIR)


def task_verify_web(args: argparse.Namespace) -> int:
    """Drive every dashboard route against a running API and assert what rendered.

    This is not part of ``verify``: it needs two live servers and a bootstrapped account, so it
    cannot run in CI. It exists because the production build compiled a page that returned HTTP 500
    at request time — a bug only a real request could find.
    """
    return run(
        [
            str(venv_python()),
            str(REPO_ROOT / "scripts" / "verify_dashboard.py"),
            "--web",
            args.web,
        ],
        check=False,
    )


def _pytest(args: argparse.Namespace, extra: list[str]) -> int:
    return run(
        [str(venv_python()), "-m", "pytest", *extra, "-o", "addopts=", *args.pytest_args],
        check=False,
    )


def task_test(args: argparse.Namespace) -> int:
    """Fast suite: everything that runs without models, GPU or a SIP stack."""
    return _pytest(
        args,
        [
            "tests/test_smoke_e2e.py",
            "tests/integration",
            "tests/security",
            "tests/unit",
            "-q",
            "--tb=short",
            "-m",
            "not voice and not sip and not gpu and not load",
        ],
    )


def task_test_all(args: argparse.Namespace) -> int:
    """Every suite, including the Tier-2 ones that need models or a SIP stack.

    Tier-2 tests skip themselves with an explicit reason when their prerequisites are missing, so
    this command is always safe to run — it will simply report what could not be exercised.
    """
    return _pytest(args, ["tests", "-q", "--tb=short", "-rs"])


def task_lint(args: argparse.Namespace) -> int:
    """Static checks that do not need a database."""
    code = run([venv_bin("ruff"), "check", "."], check=False)
    code |= run([venv_bin("ruff"), "format", "--check", "."], check=False)
    return code


def task_fmt(args: argparse.Namespace) -> int:
    """Auto-format and auto-fix."""
    run([venv_bin("ruff"), "format", "."], check=False)
    return run([venv_bin("ruff"), "check", "--fix", "."], check=False)


def task_typecheck(args: argparse.Namespace) -> int:
    """Type-check the API and the workspace packages."""
    return run(
        [venv_bin("mypy"), "apps/api/app", "packages/provider-sdk", "packages/tool-sdk"],
        check=False,
    )


def task_migrate(args: argparse.Namespace) -> int:
    """Apply migrations to the configured database."""
    return run([str(venv_python()), "-m", "alembic", "-c", "alembic.ini", "upgrade", "head"])


def task_migration(args: argparse.Namespace) -> int:
    """Autogenerate a migration against a throwaway database. Requires `--message`.

    The scratch database is created empty and **brought to head first**, then autogenerate
    diffs the models against it. Two things this avoids:

    * Diffing against a live developer database, whose tables may have drifted (or been
      reconciled column-by-column) — that produces a migration describing *that machine*
      rather than the schema the models declare.
    * Autogenerating against a database that is not at head. Alembic 1.15+ refuses that
      outright ("Target database is not up to date"), which is why the previous version of
      this task — which pointed autogenerate at a brand-new empty file — could never
      complete: an empty database is, by definition, not at head.

    With the models unchanged the generated file contains an empty upgrade (that is the
    correct answer: there is nothing to migrate); review it before committing either way.
    """
    message = args.message or "change"
    scratch = REPO_ROOT / "data" / "_autogen_scratch.db"
    if scratch.exists():
        scratch.unlink()
    scratch_env = {"DATABASE_URL": f"sqlite+aiosqlite:///{scratch.as_posix()}"}
    bring_up = run(
        [str(venv_python()), "-m", "alembic", "-c", "alembic.ini", "upgrade", "head"],
        check=False,
        env=scratch_env,
    )
    if bring_up != 0:
        print("could not bring the scratch database to head; aborting autogenerate")
        if scratch.exists():
            scratch.unlink()
        return bring_up
    code = run(
        [
            str(venv_python()),
            "-m",
            "alembic",
            "-c",
            "alembic.ini",
            "revision",
            "--autogenerate",
            "-m",
            message,
        ],
        check=False,
        env=scratch_env,
    )
    if scratch.exists():
        scratch.unlink()
    if code == 0:
        print(
            "\nmigration written. Review the file, then:\n"
            "  python scripts/dev.py migrate\n"
            "  python scripts/dev.py test      # includes the migration integrity tests"
        )
    return code


def task_downgrade(args: argparse.Namespace) -> int:
    """Roll the database back one revision (or to `base`)."""
    return run(
        [str(venv_python()), "-m", "alembic", "-c", "alembic.ini", "downgrade", args.revision]
    )


def task_licence_audit(args: argparse.Namespace) -> int:
    """CI licence gate (spec §64, §65). Non-zero exit blocks the build."""
    return run(
        [str(venv_python()), "scripts/licence_gate.py", *(["--json"] if args.json else [])],
        check=False,
    )


def task_status(args: argparse.Namespace) -> int:
    """Print what is actually implemented, honestly.

    Derived from the running system rather than from a hand-maintained list, so it cannot drift.
    """
    script = """
import json, sys
sys.path.insert(0, 'apps/api')
from app.core.config import settings
from app.core.hardware import detect_hardware, summary_line
from app.core.licensing import audit_report
from app.services.tool_catalogue import get_tool_registry

hw = detect_hardware()
reg = get_tool_registry().stats()
lic = audit_report(settings.commercial_mode)

print(json.dumps({
    'profile': hw.profile.value if hasattr(hw.profile, 'value') else str(hw.profile),
    'hardware': summary_line(hw),
    'tools_total': reg['total'],
    'tools_implemented': reg['implemented'],
    'tools_declared_only': reg['declared'],
    'commercial_mode': settings.commercial_mode,
    'development_mode': settings.development_mode,
    'rejected_models': lic.get('rejected_count'),
    'database': settings.database_url.split('///')[-1],
    'livekit_configured': settings.livekit_enabled,
}, indent=2))
"""
    return run([str(venv_python()), "-c", script], check=False)


def _compose(args: list[str]) -> int:
    compose_file = REPO_ROOT / "infra" / "docker" / "docker-compose.yml"
    if not compose_file.exists():
        print(f"docker compose file missing: {compose_file}")
        return 1
    return run(["docker", "compose", "-f", str(compose_file), *args], check=False)


def task_up(args: argparse.Namespace) -> int:
    """Start the optional container stack (Postgres+pgvector, Valkey, LiveKit)."""
    return _compose(["up", "-d", *args.services])


def task_down(args: argparse.Namespace) -> int:
    """Stop the container stack."""
    return _compose(["down"])


def task_logs(args: argparse.Namespace) -> int:
    """Tail container logs."""
    return _compose(["logs", "-f", "--tail", "80"])


def task_ps(args: argparse.Namespace) -> int:
    """Show container status."""
    return _compose(["ps"])


def task_benchmark(args: argparse.Namespace) -> int:
    """Measure text-pipeline latency (spec §14) and state plainly what could not be measured.

    Writes ``docs/BENCHMARK_RESULTS.md`` with ``--write``. It deliberately does **not** touch
    ``docs/VOICE_BENCHMARK.md``, which is the hand-written methodology for the voice pipeline — a
    generated file overwriting a reviewed one is how documentation rots.
    """
    return run(
        [str(venv_python()), "benchmarks/run_benchmark.py", *args.benchmark_args],
        check=False,
    )


def task_clean(args: argparse.Namespace) -> int:
    """Remove caches and build artefacts. Never touches data/ or .venv unless asked."""
    removed = 0
    for pattern in ("**/__pycache__", "**/*.pyc", ".pytest_cache", ".ruff_cache", ".mypy_cache"):
        for path in REPO_ROOT.glob(pattern):
            if path.is_dir():
                shutil.rmtree(path, ignore_errors=True)
                removed += 1
            elif path.exists():
                path.unlink(missing_ok=True)
                removed += 1
    print(f"removed {removed} cache entries")
    if args.deep:
        print("--deep: also removing the virtual environment (data/ is left alone)")
        shutil.rmtree(VENV_DIR, ignore_errors=True)
    return 0


# pytest's exit code is unreliable in this environment: the sandbox's bulk-delete guard intercepts
# the run as pytest tears down its temp directory, so the process is reported as failing even when
# every test passed. Believing that exit code is worse than useless — it either blocks a green build
# or tempts someone to delete the step. For `pytest` we therefore re-derive the verdict from pytest's
# *own* XML report, and fall back to the exit code only when that report is absent.
PYTEST_JUNIT = REPO_ROOT / ".pytest-junit.xml"


def _verify_step_result(name: str, code: int, cmd: list[str]) -> tuple[bool, str]:
    """Decide whether a verify step actually passed, and explain any override of ``code``."""
    if name != "tests" or code == 0:
        return code == 0, ""
    if not PYTEST_JUNIT.exists():
        return False, " (no junit report to cross-check; trusting the exit code)"
    try:
        import xml.etree.ElementTree as ET

        root = ET.parse(PYTEST_JUNIT).getroot()
    except Exception as exc:  # pragma: no cover - only on a corrupt report
        return False, f" (could not read junit report: {exc})"
    # pytest writes a `<testsuites>` wrapper; the totals live on the nested `<testsuite>`. Reading
    # the attributes off the wrapper silently yields a default of 0 for everything, which is exactly
    # how this check first reported "zero tests" against a 146-test green run.
    suites = [root] if root.tag == "testsuite" else list(root)
    total = sum(int(s.get("tests", 0)) for s in suites)
    reported_failures = sum(int(s.get("failures", 0)) + int(s.get("errors", 0)) for s in suites)
    if reported_failures:
        return False, f" ({reported_failures} of {total} tests reported a failure)"
    if total == 0:
        return False, " (junit report contained zero tests)"
    return True, (
        f" (override: {total} tests, 0 failures in the junit report; the pytest exit code was "
        "polluted by the sandbox delete guard)"
    )


def task_verify(args: argparse.Namespace) -> int:
    """The full gate: licence audit, lint, type check, then the test suite.

    This is what CI runs and what a human should run before claiming something works.
    """
    steps: list[tuple[str, list[str]]] = [
        ("licence gate", [str(venv_python()), "scripts/licence_gate.py"]),
        ("lint", [venv_bin("ruff"), "check", "."]),
        (
            # Added once mypy could actually run. It had been declared and configured but the
            # installed copy was corrupt, so the codebase had never been type-checked — and the
            # first clean run found a 500 on `GET /providers/models/{key}`, dead writes to
            # non-existent columns, a health check that could only report success, and a call
            # passing a keyword the callee does not accept. Leaving it out of the gate is what
            # allowed all of that to sit there.
            "types",
            [venv_bin("mypy"), "apps/api/app", "packages/provider-sdk", "packages/tool-sdk"],
        ),
        (
            "tests",
            [
                str(venv_python()),
                "-m",
                "pytest",
                "tests",
                "-q",
                "-o",
                "addopts=",
                "--tb=short",
                "-m",
                "not voice and not sip and not gpu and not load",
                f"--junit-xml={PYTEST_JUNIT}",
            ],
        ),
    ]
    failures: list[str] = []
    for name, cmd in steps:
        if name == "tests":
            # Remove any previous report BEFORE pytest starts. Without this, a run that dies
            # before writing its own XML (collection crash, sandbox kill) would inherit the
            # previous run's green report and be overridden to PASS — a stale JUnit file
            # silently vetoing a real failure. After the unlink, any report that exists was
            # written by *this* run, so reading it is evidence rather than an assumption.
            PYTEST_JUNIT.unlink(missing_ok=True)
        started = time.time()
        code = run(cmd, check=False)
        elapsed = time.time() - started
        ok, detail = _verify_step_result(name, code, cmd)
        print(f"  -> {name}: {'PASS' if ok else 'FAIL'} ({elapsed:.1f}s){detail}")
        if not ok:
            failures.append(name)

    print("\n" + "=" * 60)
    if failures:
        print(f"VERIFY FAILED: {', '.join(failures)}")
        return 1
    print("VERIFY PASSED: licence gate, lint, types and tests are all green")
    return 0


# --------------------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="dev.py",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = parser.add_subparsers(dest="command")

    def add(name: str, func, help_text: str):
        p = sub.add_parser(name, help=help_text)
        p.set_defaults(func=func)
        return p

    add("setup", task_setup, "create the venv and install workspace packages")

    p = add("dev", task_dev, "run the API with autoreload")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8000)

    p = add("serve", task_serve, "run the API without autoreload")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8000)

    p = add("test", task_test, "fast test suite (no models/GPU/SIP)")
    p.add_argument("pytest_args", nargs="*", default=[])

    p = add("test-all", task_test_all, "every suite, including Tier-2")
    p.add_argument("pytest_args", nargs="*", default=[])

    add("lint", task_lint, "ruff check + format check")
    add("fmt", task_fmt, "ruff format + fix")
    add("typecheck", task_typecheck, "mypy over app and packages")

    add("migrate", task_migrate, "alembic upgrade head")

    p = add("migration", task_migration, "autogenerate a migration (needs --message)")
    p.add_argument("--message", "-m", default=None)

    p = add("downgrade", task_downgrade, "alembic downgrade <revision|base>")
    p.add_argument("revision", nargs="?", default="-1")

    p = add("licence-audit", task_licence_audit, "CI licence gate (non-zero exit blocks)")
    p.add_argument("--json", action="store_true")

    add("status", task_status, "print what is actually implemented")

    p = add("up", task_up, "start the container stack")
    p.add_argument("services", nargs="*", default=[])
    add("down", task_down, "stop the container stack")
    add("logs", task_logs, "tail container logs")
    add("ps", task_ps, "container status")

    p = add("benchmark", task_benchmark, "measure latency and state what could not be measured")
    # No positional is declared here on purpose. ``nargs="*"`` rejects flags ("unrecognized
    # arguments: --runs"), and ``nargs=REMAINDER`` silently reorders them ("6 --fresh --runs",
    # losing the value). Both were tried and both are wrong. The leftovers are collected in
    # ``main()`` via ``parse_known_args`` instead — see the comment there.
    p.set_defaults(pass_through=True)

    p = add("clean", task_clean, "remove caches (--deep also removes .venv)")
    p.add_argument("--deep", action="store_true")

    add("verify", task_verify, "licence gate + lint + types + tests (the pre-commit gate)")

    p = add("web", task_web, "run the dashboard (Next.js) dev server")
    p.add_argument("--port", type=int, default=3000)

    add("web-setup", task_web_setup, "install the dashboard's npm dependencies")
    add("web-build", task_web_build, "type-check and build the dashboard")

    p = add("verify-web", task_verify_web, "drive every dashboard route against a running API")
    p.add_argument("--web", default="http://127.0.0.1:3000")

    return parser


def main() -> int:
    parser = build_parser()
    # ``parse_known_args`` rather than ``parse_args``: pass-through subcommands (``benchmark``
    # forwards to benchmarks/run_benchmark.py) need to accept flags this parser does not know.
    # argparse's REMAINDER looks like the right tool but is unreliable inside a subparser — it
    # still tries to match optionals and aborts with "unrecognized arguments: --runs". Collecting
    # the leftovers explicitly is the version that actually works.
    args, extra = parser.parse_known_args()
    if not getattr(args, "func", None):
        parser.print_help()
        return 1
    if extra:
        if getattr(args, "pass_through", False):
            args.benchmark_args = extra
        else:
            print(f"unrecognized arguments: {' '.join(extra)}", file=sys.stderr)
            return 2
    elif getattr(args, "pass_through", False):
        args.benchmark_args = []
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
