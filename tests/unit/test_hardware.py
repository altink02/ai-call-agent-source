"""Unit tests for hardware detection.

These are fast and touch no IO. They exist because ``detect_hardware`` had a real bug that the
end-to-end smoke test could not catch: see ``test_detected_core_count_is_propagated`` below.
"""

from __future__ import annotations

import pytest
from app.core import hardware as hw


@pytest.fixture(autouse=True)
def _clear_hardware_cache():
    """``detect_hardware`` is lru_cached, so every test must start from a cold cache."""
    hw.detect_hardware.cache_clear()
    yield
    hw.detect_hardware.cache_clear()


@pytest.mark.unit
def test_detected_core_count_is_propagated(monkeypatch):
    """``cpu_cores`` must be whatever the probe returned — never ``os.cpu_count()``.

    Regression test for a real bug. The original code was::

        cpu_cores=os.cpu_count() or 1,      # logical count, presented as physical
        cpu_threads=os.cpu_count() or 1,
        ...
        if sys.platform == "win32":
            # comment: "try to recover the physical core count on Windows"
            cores = int(os.environ.get("NUMBER_OF_PROCESSORS", report.cpu_cores))
            report.cpu_threads = cores    # already correct; a no-op that contradicted its comment

    On this 2-core/4-thread machine that reported **4 physical cores** — a 2x overstatement — and
    the branch meant to fix it did nothing.

    A test asserting ``cpu_cores <= cpu_threads`` does **not** catch this, because 4 <= 4. Nor does
    an end-to-end test, which can only observe whatever the probe happened to return on the host.
    The only reliable way is to inject a known probe result and assert it is propagated, which is
    what this test does.

    ``(2, True)`` is deliberately distinctive, and the logical count is pinned to 4 alongside
    it: the assertion must hold on *every* host, not only machines that happen to have a
    non-2-thread CPU. The original ``cpu_threads != 2`` was unsatisfiable on a 2-thread
    machine — where the logical count legitimately is 2 — so correct code failed there while
    the bug this test exists to catch was still caught only by luck of the host. Pinning
    both inputs makes the expected pair exact: cores 2, threads 4. If the original bug were
    reintroduced (``cpu_threads`` copied from the probe), threads would come back as 2 and
    this assertion would fail on any machine.
    """
    monkeypatch.setattr(hw, "_physical_cores", lambda logical: (2, True))
    # detect_hardware reads os.cpu_count() for the logical count; pin it so the test does
    # not depend on how many processors this particular host has.
    monkeypatch.setattr(hw.os, "cpu_count", lambda: 4)

    report = hw.detect_hardware()

    assert report.cpu_cores == 2, "the probe result was not propagated to cpu_cores"
    assert report.cpu_cores_exact is True
    assert report.cpu_threads == 4, (
        "cpu_threads must remain the logical count (4), not the probe result (2)"
    )


@pytest.mark.unit
def test_an_inexact_core_count_is_flagged_and_explained(monkeypatch):
    """When physical cores cannot be probed, the fallback must be labelled, not silent.

    An operator capacity-planning from an overstated core count finds out under load. The flag
    plus the warning are what stop the number being presented as exact.
    """
    monkeypatch.setattr(hw, "_physical_cores", lambda logical: (3, False))

    report = hw.detect_hardware()

    assert report.cpu_cores == 3
    assert report.cpu_cores_exact is False
    assert any("core count could not be determined" in w for w in report.warnings), (
        f"an inexact count must be explained; warnings were {report.warnings}"
    )


@pytest.mark.unit
def test_physical_cores_never_exceeds_logical():
    """SMT only multiplies threads, so a physical count above the logical count is impossible."""
    logical = hw.detect_hardware().cpu_threads
    cores, _exact = hw._physical_cores(logical)

    assert cores >= 1
    assert cores <= logical, (
        f"probe returned {cores} physical cores but only {logical} threads exist"
    )


@pytest.mark.unit
def test_profile_and_concurrency_are_always_positive():
    report = hw.detect_hardware()

    assert report.recommended_concurrent_calls >= 1
    assert report.profile in hw.HardwareProfile
