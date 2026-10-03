#!/usr/bin/env python
"""CI licence gate (spec §64, §65).

Blocks a build that would ship a licence problem. Four independent checks:

1. **Denylist integrity** — the models known to be unusable commercially are still refused. A
   silently-emptied denylist is the single most dangerous change anybody could make to this
   repository, so its contents are asserted here rather than trusted.
2. **Dependency contamination** — no installed Python distribution carries a copyleft licence that
   would make a sold or hosted product a derivative work. ``piper1-gpl`` (GPL-3.0) is the specific
   trap: it is usable *only* as a separate subprocess and must never appear as a dependency.
3. **Mode sanity** — ``COMMERCIAL_MODE`` and ``DEVELOPMENT_MODE`` must not both be on.
4. **Documentation drift** — every rejected model must be named in
   ``docs/THIRD_PARTY_LICENSE_AUDIT.md``, so the written audit cannot fall behind the code.

Exit code 0 means the build may proceed. Anything else blocks it.

Usage::

    python scripts/licence_gate.py [--json]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "apps" / "api"))
sys.path.insert(0, str(REPO_ROOT / "packages" / "provider-sdk"))
sys.path.insert(0, str(REPO_ROOT / "packages" / "tool-sdk"))

#: Models whose **licence** must always be refused when COMMERCIAL_MODE=true.
#: The gate asserts the refusal actually fires, not merely that the entry exists.
MUST_BE_LICENCE_BLOCKED = {
    "ten-vad": "Agora additional conditions forbid multi-tenant deployment",
    "f5-tts": "MIT code but CC-BY-NC-4.0 weights (non-commercial)",
    "xtts-v2": "Coqui Public Model License — non-commercial weights",
    "mms-tts-sqi": "CC-BY-NC-4.0 weights (Albanian TTS)",
    "mms-tts-deu": "CC-BY-NC-4.0 weights (German TTS)",
    "jina-embeddings-v3": "CC-BY-NC-4.0 weights (embeddings)",
}

#: Models that belong in the denylist for a reason *other* than licence — currently capability.
#: Kept separate on purpose: conflating "this model's licence forbids it" with "this model cannot
#: do the job" would make the licence gate lie in one direction or the other. Kokoro is
#: Apache-2.0 and therefore perfectly licensable; it simply has no German or Albanian voice.
MUST_BE_DENYLISTED = {
    "kokoro-82m": "Apache-2.0, but no German/Albanian support — rejected on capability",
}

#: Everything the gate expects to find refused or denylisted, for the documentation cross-check.
MUST_BE_REJECTED = {**MUST_BE_LICENCE_BLOCKED, **MUST_BE_DENYLISTED}

#: Copyleft licences that must not be linked into a distributable/hosted product.
COPYLEFT_MARKERS = (
    "GNU Affero General Public License",
    "GNU General Public License",
    "GNU Lesser General Public License",
    "AGPL",
    "GPL-3.0",
    "GPL-2.0",
    "SSPL",
)

#: Distributions allowed to be copyleft, with the reason. Keeping this explicit means a new
#: copyleft dependency cannot slip in unnoticed.
COPYLEFT_ALLOWLIST: dict[str, str] = {
    # Nothing by default. Add an entry only with a written justification in the licence audit doc.
}


def check_denylist() -> tuple[bool, list[str]]:
    from app.core.licensing import REJECTED_MODELS, LicenseError, assert_commercial_ok, audit_report

    problems: list[str] = []
    report = audit_report(commercial_mode=True)

    for key, reason in MUST_BE_LICENCE_BLOCKED.items():
        if key not in REJECTED_MODELS:
            problems.append(f"denylist lost '{key}' ({reason})")
            continue
        try:
            assert_commercial_ok(key, commercial_mode=True)
        except LicenseError:
            pass  # expected: the gate refused it
        else:
            problems.append(f"'{key}' is no longer refused in commercial mode ({reason})")

    for key, reason in MUST_BE_DENYLISTED.items():
        if key not in REJECTED_MODELS:
            problems.append(f"denylist lost '{key}' ({reason})")

    expected = len(MUST_BE_LICENCE_BLOCKED) + len(MUST_BE_DENYLISTED)
    if report["rejected_count"] < expected:
        problems.append(
            f"denylist shrank to {report['rejected_count']} entries (expected at least {expected})"
        )

    return (not problems), problems


def check_dependencies() -> tuple[bool, list[str]]:
    """Scan installed distributions for copyleft licences."""
    from importlib.metadata import distributions

    problems: list[str] = []
    flagged: list[str] = []

    for dist in distributions():
        try:
            meta = dist.metadata
            name = meta["Name"] or "unknown"
            expression = meta.get("License-Expression") or ""
            licence = meta.get("License") or ""
            classifiers = meta.get_all("Classifier") or []
        except Exception:
            continue

        haystack = " ".join([expression, licence, *classifiers])
        if not any(marker in haystack for marker in COPYLEFT_MARKERS):
            continue

        if name.lower() in COPYLEFT_ALLOWLIST:
            continue
        flagged.append(name)

    for name in sorted(set(flagged)):
        problems.append(
            f"'{name}' carries a copyleft licence and is not on the allowlist — "
            "a sold or hosted product would be a derivative work"
        )
    return (not problems), problems


def check_modes() -> tuple[bool, list[str]]:
    """Detect contradictory or unsafe mode configuration.

    This reads the **raw environment**, not the parsed settings. ``Settings`` silently forces
    ``development_mode`` off when ``commercial_mode`` is on, which is a sensible runtime recovery
    but means a gate reading the parsed object can never see that the operator asked for both.
    A gate that cannot observe the misconfiguration it exists to catch is decoration.
    """
    import os

    from app.core.config import settings

    problems: list[str] = []

    def truthy(name: str) -> bool:
        return str(os.environ.get(name, "")).strip().lower() in {"1", "true", "yes", "on"}

    if truthy("COMMERCIAL_MODE") and truthy("DEVELOPMENT_MODE"):
        problems.append(
            "COMMERCIAL_MODE and DEVELOPMENT_MODE are both set — simulation/stand-in providers "
            "must never be reachable from a build that claims to be commercial (spec §64). "
            "The runtime disables DEVELOPMENT_MODE, but the configuration is still wrong."
        )

    if settings.commercial_mode:
        if settings.secret_key.startswith("dev-insecure-"):
            problems.append("COMMERCIAL_MODE is on but SECRET_KEY is the generated development key")
        if not settings.secrets_encryption_key:
            problems.append(
                "COMMERCIAL_MODE is on but SECRETS_ENCRYPTION_KEY is unset — stored provider "
                "credentials would be unreadable after a restart"
            )
        if settings.environment not in ("production", "staging"):
            problems.append(
                f"COMMERCIAL_MODE is on but ENVIRONMENT={settings.environment!r} "
                "(expected 'production' or 'staging')"
            )

    return (not problems), problems


def check_documentation() -> tuple[bool, list[str]]:
    """Every rejected model must be named in the written audit.

    Matching normalises away case and punctuation, so a document that writes "TEN VAD" or
    "MMS-TTS `sqi`" still satisfies the check for ``ten-vad`` / ``mms-tts-sqi``. Requiring the
    literal key would force the prose to be written for the linter rather than for a reader.
    """
    import re

    doc = REPO_ROOT / "docs" / "THIRD_PARTY_LICENSE_AUDIT.md"
    if not doc.exists():
        return False, [f"{doc.relative_to(REPO_ROOT)} is missing — the audit cannot be verified"]

    def normalise(value: str) -> str:
        return re.sub(r"[^a-z0-9]+", "", value.lower())

    haystack = normalise(doc.read_text(encoding="utf-8"))
    missing = [key for key in MUST_BE_REJECTED if normalise(key) not in haystack]
    if missing:
        return False, [
            f"{doc.name} does not mention rejected model(s): {', '.join(missing)} — "
            "the written audit has drifted from the code"
        ]
    return True, []


CHECKS = {
    "denylist": check_denylist,
    "dependencies": check_dependencies,
    "modes": check_modes,
    "documentation": check_documentation,
}


def main() -> int:
    parser = argparse.ArgumentParser(description="CI licence gate")
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    args = parser.parse_args()

    results: dict[str, dict[str, object]] = {}
    failed = False

    for name, check in CHECKS.items():
        try:
            ok, problems = check()
        except Exception as exc:
            ok, problems = False, [f"check raised {type(exc).__name__}: {exc}"]
        results[name] = {"ok": ok, "problems": problems}
        failed = failed or not ok

    if args.json:
        print(json.dumps({"passed": not failed, "checks": results}, indent=2))
        return 1 if failed else 0

    print("=" * 72)
    print("LICENCE GATE  (spec §64, §65)")
    print("=" * 72)
    for name, result in results.items():
        status = "PASS" if result["ok"] else "FAIL"
        print(f"\n[{status}] {name}")
        for problem in result["problems"]:  # type: ignore[union-attr]
            print(f"        - {problem}")

    print("\n" + "=" * 72)
    if failed:
        print("LICENCE GATE FAILED — this build must not be shipped or published.")
        return 1
    print("LICENCE GATE PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
