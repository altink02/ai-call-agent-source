"""Single source of truth for licence gating (ADR-015, D-015).

The API, the voice worker and the CI licence-gate test all import from here, so the denylist
cannot drift between runtime and build.

Anything in :data:`REJECTED_MODELS` is refused outright. Anything with an unknown licence is
refused in commercial mode. See ``docs/THIRD_PARTY_LICENSE_AUDIT.md`` for the reasoning behind
every entry.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from provider_sdk import LicenseInfo, LicenseRisk

RiskLevel = Literal["LOW", "MEDIUM", "HIGH", "BLOCKER"]


@dataclass(frozen=True, slots=True)
class ModelLicense:
    """Licence record for a model or voice artifact."""

    key: str
    task: str
    code_license: str
    weights_license: str
    commercial_allowed: bool
    attribution_required: bool
    risk: RiskLevel
    note: str = ""

    def to_info(self) -> LicenseInfo:
        return LicenseInfo(
            code_license=self.code_license,
            weights_license=self.weights_license,
            commercial_allowed=self.commercial_allowed,
            attribution_required=self.attribution_required,
            risk=LicenseRisk(self.risk),
            notes=self.note,
        )


# --------------------------------------------------------------------------------------
# BLOCKER: never usable in any build that may be sold.
# --------------------------------------------------------------------------------------
REJECTED_MODELS: dict[str, ModelLicense] = {
    "ten-vad": ModelLicense(
        key="ten-vad",
        task="vad",
        code_license="Apache-2.0 + additional conditions",
        weights_license="same",
        commercial_allowed=False,
        attribution_required=False,
        risk="BLOCKER",
        note="Agora additional conditions forbid deployment that enables third parties to deploy "
        "applications — incompatible with a multi-tenant SaaS.",
    ),
    "f5-tts": ModelLicense(
        key="f5-tts",
        task="tts",
        code_license="MIT",
        weights_license="CC-BY-NC-4.0",
        commercial_allowed=False,
        attribution_required=False,
        risk="BLOCKER",
        note="MIT code, NON-COMMERCIAL weights. Classic trap.",
    ),
    "mms-tts-sqi": ModelLicense(
        key="mms-tts-sqi",
        task="tts",
        code_license="(Meta)",
        weights_license="CC-BY-NC-4.0",
        commercial_allowed=False,
        attribution_required=False,
        risk="BLOCKER",
        note="Non-commercial. Useful for Albanian research only — never shipped.",
    ),
    "mms-tts-deu": ModelLicense(
        key="mms-tts-deu",
        task="tts",
        code_license="(Meta)",
        weights_license="CC-BY-NC-4.0",
        commercial_allowed=False,
        attribution_required=False,
        risk="BLOCKER",
        note="Non-commercial.",
    ),
    "xtts-v2": ModelLicense(
        key="xtts-v2",
        task="tts",
        code_license="Coqui CPML",
        weights_license="Coqui CPML",
        commercial_allowed=False,
        attribution_required=False,
        risk="BLOCKER",
        note="Coqui Public Model License — non-commercial.",
    ),
    "jina-embeddings-v3": ModelLicense(
        key="jina-embeddings-v3",
        task="embedding",
        code_license="CC-BY-NC-4.0",
        weights_license="CC-BY-NC-4.0",
        commercial_allowed=False,
        attribution_required=False,
        risk="BLOCKER",
        note="Self-hosting requires a paid licence.",
    ),
    "kokoro-82m": ModelLicense(
        key="kokoro-82m",
        task="tts",
        code_license="Apache-2.0",
        weights_license="Apache-2.0",
        commercial_allowed=True,
        attribution_required=False,
        risk="LOW",
        note="Licence is fine but it has NO German and NO Albanian voice — rejected on capability.",
    ),
}


# --------------------------------------------------------------------------------------
# Known-good / conditionally-good artifacts. Used to seed the model registry.
# --------------------------------------------------------------------------------------
KNOWN_MODELS: dict[str, ModelLicense] = {
    # -- LLM ---------------------------------------------------------------------------
    "qwen3": ModelLicense(
        "qwen3",
        "llm",
        "Apache-2.0",
        "Apache-2.0",
        True,
        False,
        "LOW",
        "Default shipped LLM family.",
    ),
    "qwen2.5-3b": ModelLicense(
        "qwen2.5-3b",
        "llm",
        "Apache-2.0",
        "Qwen Research License",
        False,
        False,
        "BLOCKER",
        "3B and 72B sizes are research-only.",
    ),
    "mistral-small-3": ModelLicense(
        "mistral-small-3",
        "llm",
        "Apache-2.0",
        "Apache-2.0",
        True,
        False,
        "LOW",
        "Allowed shipped default.",
    ),
    "phi-4": ModelLicense("phi-4", "llm", "MIT", "MIT", True, False, "LOW", ""),
    "tinyllama-1.1b": ModelLicense(
        "tinyllama-1.1b",
        "llm",
        "Apache-2.0",
        "Apache-2.0",
        True,
        False,
        "LOW",
        "Last-resort fallback; weak German.",
    ),
    "llama-3.3": ModelLicense(
        "llama-3.3",
        "llm",
        "Llama 3.3 Community License",
        "Llama 3.3 Community License",
        True,
        True,
        "MEDIUM",
        'Requires "Built with Llama" display, NOTICE file, derivative names '
        "must begin with 'Llama', <700M MAU, exclusive California jurisdiction.",
    ),
    "gemma-3": ModelLicense(
        "gemma-3",
        "llm",
        "Gemma Terms of Use",
        "Gemma Terms of Use",
        True,
        True,
        "MEDIUM",
        "Google reserves the right to restrict usage remotely; not OSI-approved.",
    ),
    # -- STT ---------------------------------------------------------------------------
    "whisper": ModelLicense("whisper", "stt", "MIT", "MIT", True, False, "LOW", ""),
    "faster-whisper": ModelLicense("faster-whisper", "stt", "MIT", "MIT", True, False, "LOW", ""),
    "whisper-cpp": ModelLicense("whisper-cpp", "stt", "MIT", "MIT", True, False, "LOW", ""),
    "sherpa-onnx": ModelLicense(
        "sherpa-onnx",
        "runtime",
        "Apache-2.0",
        "per-model",
        True,
        True,
        "MEDIUM",
        "Runtime is Apache-2.0; each bundled model needs its own audit.",
    ),
    "parakeet-tdt-0.6b-v3": ModelLicense(
        "parakeet-tdt-0.6b-v3",
        "stt",
        "CC-BY-4.0",
        "CC-BY-4.0",
        True,
        True,
        "MEDIUM",
        "No Albanian support.",
    ),
    # -- VAD / turn --------------------------------------------------------------------
    "silero-vad": ModelLicense(
        "silero-vad", "vad", "MIT", "MIT", True, False, "LOW", "Default frame-level VAD."
    ),
    "pipecat-smart-turn": ModelLicense(
        "pipecat-smart-turn",
        "turn_detector",
        "BSD-2-Clause",
        "BSD-2-Clause",
        True,
        True,
        "LOW",
        "Fully open incl. training script. Default EOU model.",
    ),
    "livekit-turn-detector": ModelLicense(
        "livekit-turn-detector",
        "turn_detector",
        "Apache-2.0",
        "LiveKit Model License (proprietary)",
        True,
        True,
        "HIGH",
        "Weights may ONLY be used together with LiveKit Agents. No standalone use; outputs may not "
        "train non-LiveKit models. California law.",
    ),
    # -- TTS ---------------------------------------------------------------------------
    "chatterbox": ModelLicense(
        "chatterbox",
        "tts",
        "MIT",
        "MIT",
        True,
        False,
        "LOW",
        "German supported. PerTh watermark is embedded in output audio — "
        "a practical disclosure obligation.",
    ),
    "piper1-gpl": ModelLicense(
        "piper1-gpl",
        "tts_engine",
        "GPL-3.0",
        "n/a",
        True,
        True,
        "HIGH",
        "Out-of-process only. Never link libpiper. On-prem distribution "
        "triggers source-disclosure; prefer sherpa-onnx.",
    ),
    "piper-legacy": ModelLicense(
        "piper-legacy", "tts_engine", "MIT", "n/a", True, False, "LOW", "Frozen upstream build."
    ),
    "piper-voice-thorsten": ModelLicense(
        "piper-voice-thorsten",
        "tts_voice",
        "CC0",
        "CC0",
        True,
        False,
        "LOW",
        "Only German voice confirmed fully clean.",
    ),
    "piper-voice-sq-al-edon": ModelLicense(
        "piper-voice-sq-al-edon",
        "tts_voice",
        "per-voice",
        "UNVERIFIED",
        False,
        False,
        "HIGH",
        "Albanian voice. Provenance not yet verified — dev-only until audited.",
    ),
    "openvoice-v2": ModelLicense("openvoice-v2", "tts", "MIT", "MIT", True, False, "MEDIUM", ""),
    # -- Embeddings --------------------------------------------------------------------
    "bge-m3": ModelLicense(
        "bge-m3",
        "embedding",
        "MIT",
        "MIT",
        True,
        False,
        "LOW",
        "100+ languages incl. German and Albanian.",
    ),
    "multilingual-e5": ModelLicense(
        "multilingual-e5", "embedding", "MIT", "MIT", True, False, "LOW", ""
    ),
    "bge-reranker-v2-m3": ModelLicense(
        "bge-reranker-v2-m3", "reranker", "Apache-2.0", "Apache-2.0", True, False, "LOW", ""
    ),
}


def lookup(key: str) -> ModelLicense | None:
    """Look up a licence record, preferring the denylist."""
    return REJECTED_MODELS.get(key) or KNOWN_MODELS.get(key)


def is_rejected(key: str) -> bool:
    return key in REJECTED_MODELS


def assert_commercial_ok(key: str, *, commercial_mode: bool) -> None:
    """Raise if ``key`` must not be used in the current mode."""
    record = lookup(key)
    if record is None:
        if commercial_mode:
            raise LicenseError(
                f"model {key!r} has an UNVERIFIED licence and cannot be used with "
                "COMMERCIAL_MODE=true"
            )
        return
    if commercial_mode and not record.commercial_allowed:
        raise LicenseError(
            f"model {key!r} is blocked in commercial mode: {record.code_license} / "
            f"{record.weights_license} (risk={record.risk}). {record.note}"
        )


class LicenseError(RuntimeError):
    """Raised when a licence gate refuses an operation. Never swallowed silently."""


def as_str_list(value: object) -> list[str]:
    """Narrow one of `audit_report`'s `object` values into a list of strings.

    `audit_report` returns `dict[str, object]` — deliberately, so that consumers must state what
    they expect rather than assume. Most did not, and the failure mode was quiet: `report.get(
    "warnings", [])` on a key that did not exist produced `[]`, and both the health check and the
    licence page treated that as "no problems". This helper makes the expectation explicit and
    total: anything that is not a list becomes an empty list rather than an error, because a
    malformed audit report must not take down the endpoint that reports on it.
    """
    return [str(item) for item in value] if isinstance(value, list) else []


def audit_report(commercial_mode: bool) -> dict[str, object]:
    """Machine-readable audit summary — used by CI, the health endpoint and the licence page.

    ``warnings`` is populated from the **registry**, not from the providers a tenant happens to
    have configured. That distinction caused a real defect: `system.py` built its `licence_gate`
    health component from `report.get("warnings", [])`, and `providers.py` filled
    `LicenseAuditResponse.warnings` the same way. Because no `warnings` key existed, both read an
    empty list — so the health check reported `ok=True, detail="clean"` unconditionally, and the
    licence page could never show a warning. A check that can only report success is worse than no
    check, because it is read as one.

    The registry is the right source for warnings. A model that is HIGH risk or needs an
    attribution notice is a fact about the catalogue, whether or not anyone has wired it up yet —
    and the point of a warning is to arrive before the operator does.
    """
    rejected = sorted(REJECTED_MODELS)
    high_risk = sorted(k for k, v in KNOWN_MODELS.items() if v.risk in ("HIGH", "BLOCKER"))
    attribution = sorted(k for k, v in KNOWN_MODELS.items() if v.attribution_required)

    warnings: list[str] = []
    if commercial_mode:
        blockers = sorted(k for k, v in KNOWN_MODELS.items() if v.risk == "BLOCKER")
        if blockers:
            warnings.append(
                f"{len(blockers)} model(s) in the catalogue are BLOCKER-licensed and are refused "
                f"in every mode: {', '.join(blockers)}"
            )
        high_only = sorted(k for k, v in KNOWN_MODELS.items() if v.risk == "HIGH")
        if high_only:
            warnings.append(
                f"{len(high_only)} model(s) carry HIGH licence risk and need review before "
                f"commercial use: {', '.join(high_only)}"
            )
        if attribution:
            warnings.append(
                f"{len(attribution)} model(s) require a visible attribution notice in the "
                f"product: {', '.join(attribution)}"
            )
        if not warnings:
            warnings.append(
                "no licence warnings: no BLOCKER or HIGH risk models and no attribution "
                "obligations in the known-model registry"
            )

    return {
        "commercial_mode": commercial_mode,
        "rejected_count": len(rejected),
        "rejected": rejected,
        "high_risk": high_risk,
        "attribution_required": attribution,
        "known_models": len(KNOWN_MODELS),
        "warnings": warnings,
    }
