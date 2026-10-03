"""Tests for the benchmark harness.

The interesting test here is ``test_scaffold_only_worker_is_not_an_implementation``: the first
version of the prerequisite check used ``rglob("*.py")``, which counted ``apps/voice-worker``'s six
0-byte ``__init__.py`` files and reported the voice worker as "present" — a false positive that
would have let a benchmark claim a voice prerequisite was satisfied when no code exists.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]


def _load_benchmark_module():
    """Import ``benchmarks/run_benchmark.py`` by path.

    It lives outside any package (``benchmarks/`` has no ``__init__.py``) and mutates ``sys.path``
    at import time, so a normal import statement will not find it.
    """
    path = REPO_ROOT / "benchmarks" / "run_benchmark.py"
    spec = importlib.util.spec_from_file_location("run_benchmark", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def bench():
    return _load_benchmark_module()


@pytest.mark.unit
def test_scaffold_only_worker_is_not_an_implementation(bench, monkeypatch, tmp_path):
    """Empty package stubs must not count as an implemented voice worker.

    Regression test for a real false positive. ``apps/voice-worker`` is scaffolded — directories,
    a pyproject declaring the intended dependencies — but every Python file in it is 0 bytes. A
    ``rglob("*.py")`` check reports that as "present".
    """
    fake_root = tmp_path
    worker = fake_root / "apps" / "voice-worker" / "voice_worker"
    (worker / "providers").mkdir(parents=True)
    # Exactly the shape of the real scaffold: files exist, content does not.
    for name in ("__init__.py", "providers/__init__.py", "providers/vad/__init__.py"):
        target = worker / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("", encoding="utf-8")

    monkeypatch.setattr(bench, "REPO_ROOT", fake_root)

    checks = {name: (ok, detail) for name, ok, detail in bench.voice_prerequisites()}
    ok, detail = checks["Voice worker implemented"]

    assert ok is False, "empty scaffold files were counted as an implementation"
    assert "empty" in detail


@pytest.mark.unit
def test_a_real_module_counts_as_implemented(bench, monkeypatch, tmp_path):
    """The counterpart: a module with actual code must be detected."""
    worker = tmp_path / "apps" / "voice-worker" / "voice_worker"
    worker.mkdir(parents=True)
    (worker / "session.py").write_text(
        "def run_session() -> None:\n    return None\n", encoding="utf-8"
    )

    monkeypatch.setattr(bench, "REPO_ROOT", tmp_path)

    checks = {name: (ok, detail) for name, ok, detail in bench.voice_prerequisites()}
    assert checks["Voice worker implemented"][0] is True


@pytest.mark.unit
def test_prerequisites_are_reported_as_structured_checks(bench):
    """Each prerequisite must be a (name, satisfied, detail) triple — the report renders from it."""
    checks = bench.voice_prerequisites()

    assert len(checks) >= 5
    for name, ok, detail in checks:
        assert isinstance(name, str) and name
        assert isinstance(ok, bool)
        assert isinstance(detail, str) and detail


@pytest.mark.unit
def test_report_never_claims_voice_was_measured(bench):
    """The generated report must state plainly that no voice latency was measured.

    This is the whole point of the document. If a future edit ever makes it read as though voice
    had been benchmarked, this test fails.
    """
    results = {
        "machine": {
            "cpu": "Test CPU",
            "cores": 2,
            "cores_exact": True,
            "threads": 4,
            "ram_total_gb": 8.0,
            "ram_available_gb": 2.0,
            "gpus": ["Test GPU"],
            "profile": "cpu-only",
            "python": "3.13.0",
            "platform": "TestOS",
        },
        "runs_requested": 3,
        "language": "de",
        "failures": 0,
        "wall_ms": {"count": 3, "min": 1.0, "max": 2.0, "mean": 1.5},
        "latency": {"stages": [], "end_to_end": None, "notes": []},
        "voice_prerequisites": [
            {"requirement": "CUDA-capable GPU", "satisfied": False, "detail": "none"},
        ],
        "voice_missing_prerequisites": ["CUDA-capable GPU"],
        "voice_measured": False,
    }

    markdown = bench.render_markdown(results)

    assert "No voice latency was measured" in markdown
    assert "Not measured — voice pipeline" in markdown
    assert "**This file is generated**" in markdown
    # An empty sample set must never render as a measurement of zero.
    assert "absence of data" in markdown


@pytest.mark.unit
def test_report_renders_percentiles_when_samples_exist(bench):
    """With real samples the table must carry the numbers through, not swallow them."""
    results = {
        "machine": {
            "cpu": "Test CPU",
            "cores": 2,
            "cores_exact": False,
            "threads": 4,
            "ram_total_gb": 8.0,
            "ram_available_gb": 2.0,
            "gpus": [],
            "profile": "cpu-only",
            "python": "3.13.0",
            "platform": "TestOS",
        },
        "runs_requested": 1,
        "language": "sq",
        "failures": 0,
        "wall_ms": {"count": 1, "min": 1.0, "max": 1.0, "mean": 1.0},
        "latency": {
            "stages": [
                {
                    "stage": "turn",
                    "samples": 42,
                    "p50": 250.0,
                    "p90": 270.0,
                    "p95": 275.0,
                    "p99": 290.0,
                    "mean": 255.0,
                    "max": 290.0,
                }
            ],
            "end_to_end": {
                "stage": "end_to_end_turn",
                "samples": 42,
                "p50": 250.0,
                "p90": 270.0,
                "p95": 275.0,
                "p99": 290.0,
                "mean": 255.0,
                "max": 290.0,
            },
            "notes": ["p95 end-to-end turn latency is 275 ms, within the conversational budget."],
        },
        "voice_prerequisites": [],
        "voice_missing_prerequisites": [],
        "voice_measured": False,
    }

    markdown = bench.render_markdown(results)

    assert "| `turn` | 42 | 250.0 |" in markdown
    assert "`sq`" in markdown
    assert "(estimated)" in markdown, "an inexact core count must be marked in the report"
