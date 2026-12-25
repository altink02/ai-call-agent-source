"""Model & runtime manifest (V2.2 Phase E).

One honest document answering the owner's four questions:

1. **What is configured** — every model-bearing provider row plus the
   file-backed settings models (STT/TTS/VAD), with logical identity,
   upstream provenance, licence posture and machine location.
2. **What is actually there** — probes, never guesses: endpoints get a bare
   ``GET /models`` with **no credentials attached**; file-backed models are
   checked on disk. "Configured but unavailable" is a first-class state,
   not an error to hide.
3. **Where data would flow** — local / remote-authorized / remote-blocked,
   computed with the same policy that gates routing (``external_ai`` flag +
   ``is_external_ai`` + ``validate_local_endpoint``) and a plain-language
   disclosure the owner can read at a glance.
4. **What runs where** — configured vs effective runtime profile (Windows
   CPU, Linux CPU, local CUDA, remote inference, full cloud).

Nothing is downloaded, no conversation data is involved in any probe, and
no secret ever leaves the process: probes attach no credentials, and
ciphertext credentials stay in the database.
"""

from __future__ import annotations

import hashlib
import platform
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from app.core.config import settings
from app.core.logging import get_logger

logger = get_logger(__name__)

#: Inline checksum cap — hashing multi-GB GGUF files on every manifest call
#: would stall the request; larger files report size identity instead
#: (documented in MODEL_RUNTIME_PROFILES.md).
CHECKSUM_MAX_BYTES = 512 * 1024 * 1024

#: Provenance for the models this project is built and accepted around.
#: Hardware/quantisation entries describe the *documented default* — the
#: manifest always reports what is actually configured next to this, and
#: ``notes`` says when the operator must compare the two.
PROVENANCE: dict[str, dict[str, Any]] = {
    "qwen3-1.7b": {
        "role": "llm",
        "name": "Qwen3-1.7B (local default)",
        "provider": "llama.cpp / OpenAI-compatible endpoint",
        "upstream": "Qwen/Qwen3-1.7B weights, served by llama.cpp (ggml-org/llama.cpp)",
        "revision": "Qwen3-1.7B",
        "quantization": "Q4_K_M GGUF (the project's documented local default)",
        "license": "Apache-2.0 (weights) + MIT (llama.cpp runtime)",
        "commercial_allowed": True,
        "runtime": "llama.cpp server (CPU; CUDA optional)",
        "hardware": {"min_ram_gb": 4, "gpu": "optional (CUDA speeds up prefill)"},
        "notes": "Local default since V2.1. The 4B variant is preserved for "
        "future GPU experiments; neither is ever downloaded by this application.",
    },
    "scripted-llm": {
        "role": "llm",
        "name": "Scripted stand-in (test double)",
        "provider": "scripted",
        "upstream": "in-repo rule engine — NOT a language model",
        "revision": "n/a",
        "quantization": "n/a",
        "license": "part of this repository",
        "commercial_allowed": True,
        "runtime": "in-process",
        "hardware": {"min_ram_gb": 0, "gpu": "not required"},
        "notes": "Development/CI fallback only. Its presence in a chain is "
        "reported explicitly so a deployment can never mistake it for a model.",
    },
    "piper-voices": {
        "role": "tts",
        "name": "Piper voices (via sherpa-onnx runtime)",
        "provider": "sherpa-onnx (default) / piper subprocess (legacy)",
        "upstream": "rhasspy/piper voices; k2-fsa/sherpa-onnx runtime",
        "revision": "installed voice set (reported from disk)",
        "quantization": "onnx (voice-dependent)",
        "license": "Apache-2.0 (sherpa-onnx runtime); individual voices vary — "
        "check each voice's license before commercial use",
        "commercial_allowed": True,
        "runtime": "sherpa-onnx in-process (default) or piper subprocess "
        "(PIPER_TTS_MODE=legacy, GPL-3.0 out-of-process)",
        "hardware": {"min_ram_gb": 0.5, "gpu": "not required"},
        "notes": "Voice .onnx files are machine-local; copy the voices "
        "directory when migrating (PORTABLE_BACKUP_AND_RESTORE.md §6).",
    },
    "silero-vad": {
        "role": "vad",
        "name": "Silero VAD",
        "provider": "silero_vad (onnx)",
        "upstream": "snakers4/silero-vad",
        "revision": "bundled silero_vad.onnx",
        "quantization": "onnx",
        "license": "MIT",
        "commercial_allowed": True,
        "runtime": "onnxruntime in-process",
        "hardware": {"min_ram_gb": 0.1, "gpu": "not required"},
        "notes": "Optional: the energy VAD (heuristic, no model) is the "
        "automatic fallback and needs no files at all.",
    },
}
for _size, _gb in (
    ("tiny", 0.4),
    ("base", 0.6),
    ("small", 1.5),
    ("medium", 3.0),
    ("large-v3", 6.0),
):
    PROVENANCE[f"whisper-{_size}"] = {
        "role": "stt",
        "name": f"faster-whisper {_size}",
        "provider": "faster-whisper (CTranslate2)",
        "upstream": "Systran/faster-whisper (OpenAI Whisper weights)",
        "revision": _size,
        "quantization": "int8 CPU (default compute type)",
        "license": "MIT (code and weights)",
        "commercial_allowed": True,
        "runtime": "CTranslate2 in-process",
        "hardware": {"min_ram_gb": _gb, "gpu": "optional (CUDA compute types)"},
        "notes": "Model files live in the local Whisper/HuggingFace cache — "
        "this application never downloads them.",
    }


def classify_endpoint(url: str | None) -> str:
    """Where a base_url points: loopback | private | hostname | public | none."""
    if not url:
        return "none"
    host = (urlparse(str(url).strip()).hostname or "").lower()
    if not host:
        return "none"
    if host in {"localhost", "host.docker.internal"} or host.endswith(".localhost"):
        return "loopback"
    try:
        import ipaddress

        addr = ipaddress.ip_address(host)
    except ValueError:
        # Bare hostname (docker service name etc.) vs dotted public name.
        return "hostname" if "." not in host else "public"
    if addr.is_loopback:
        return "loopback"
    if addr.is_private:
        return "private"
    return "public"


async def probe_endpoint(base_url: str, *, timeout_s: float = 2.5) -> dict[str, Any]:
    """Reachability probe: bare GET ``{base}/models``, NO credentials attached.

    Any HTTP response (even 401) proves the endpoint is reachable — the
    probe distinguishes "not running" from "running", never authenticates.
    """
    import time

    import httpx

    url = str(base_url).rstrip("/") + "/models"
    started = time.perf_counter()
    try:
        async with httpx.AsyncClient(timeout=timeout_s, follow_redirects=False) as client:
            response = await client.get(url)
        return {
            "reachable": True,
            "http_status": response.status_code,
            "latency_ms": round((time.perf_counter() - started) * 1000, 1),
            "detail": "any HTTP response counts as reachable; the probe sends no credentials",
        }
    except Exception as exc:
        return {
            "reachable": False,
            "http_status": None,
            "latency_ms": round((time.perf_counter() - started) * 1000, 1),
            "detail": f"{type(exc).__name__}: {exc}",
        }


def _sha256(path: Path) -> str | None:
    try:
        if path.stat().st_size > CHECKSUM_MAX_BYTES:
            return None
        digest = hashlib.sha256()
        with path.open("rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                digest.update(chunk)
        return digest.hexdigest()
    except OSError:
        return None


def _stt_candidates(model_size: str) -> list[Path]:
    """Where faster-whisper models can live — reported, never downloaded."""
    import os

    hf_root = Path(os.environ.get("HF_HOME", str(Path.home() / ".cache" / "huggingface")))
    repo = f"models--Systran--faster-whisper-{model_size}"
    return [
        hf_root / "hub" / repo,
        Path(settings.model_dir) / f"faster-whisper-{model_size}",
        Path(settings.model_dir) / repo,
    ]


def _file_entry(path: Path, *, include_checksum: bool) -> dict[str, Any]:
    entry: dict[str, Any] = {"path": str(path), "exists": path.exists()}
    if not path.exists():
        return entry
    if path.is_dir():
        onnx = sorted(path.rglob("*.onnx"))
        entry["files"] = len(onnx)
        entry["bytes"] = sum(f.stat().st_size for f in onnx)
        if include_checksum and onnx:
            entry["sha256"] = {f.name: _sha256(f) for f in onnx[:20]}
        return entry
    entry["bytes"] = path.stat().st_size
    if include_checksum:
        digest = _sha256(path)
        entry["sha256"] = digest
        if digest is None:
            entry["sha256_note"] = (
                f"file exceeds the {CHECKSUM_MAX_BYTES // (1024 * 1024)} MB inline "
                "checksum limit — hash it offline if you need the digest"
            )
    return entry


def _effective_profile(
    *, has_remote: bool, all_llm_external: bool, gpus: list[Any], os_name: str
) -> str:
    if all_llm_external:
        return "full-cloud"
    if has_remote:
        return "remote-inference"
    if gpus:
        return "local-cuda"
    return "windows-cpu" if os_name.lower().startswith("win") else "linux-cpu"


def _catalog_key(provider_type: str, logical_id: str | None) -> str:
    text = f"{provider_type} {logical_id or ''}".lower()
    if "qwen" in text:
        return "qwen3-1.7b"
    for size in ("large-v3", "medium", "small", "base", "tiny"):
        if f"whisper-{size}" in text or text.strip().endswith(size):
            return f"whisper-{size}"
    if "piper" in text or "sherpa" in text:
        return "piper-voices"
    if "silero" in text:
        return "silero-vad"
    if "scripted" in text:
        return "scripted-llm"
    return ""


def _license_of(provider_type: str) -> str | None:
    """Licence posture from the SDK's own provider metadata (no instantiation)."""
    try:
        from provider_sdk.builtin import PROVIDER_TYPES, canonical_type

        meta = PROVIDER_TYPES.get(canonical_type(provider_type), {})
    except Exception:
        return None
    notes = meta.get("notes")
    return str(notes) if notes else None


async def _load_catalogue(db: Any, tenant_id: Any) -> dict[str, Any]:
    """``ModelConfig`` rows keyed by model_key: global rows plus tenant overrides.

    The catalogue (seeded from the licence registry in core/licensing.py) is
    the primary source for licence posture and hardware requirements — the
    static PROVENANCE table only fills upstream/revision details it lacks.
    """
    from sqlalchemy import select

    from app.models.provider import ModelConfig

    rows = (
        (
            await db.execute(
                select(ModelConfig).where(
                    ModelConfig.deleted_at.is_(None),
                    (ModelConfig.tenant_id == tenant_id)
                    | (ModelConfig.tenant_id.is_(None)),
                )
            )
        )
        .scalars()
        .all()
    )
    out: dict[str, Any] = {}
    for row in rows:
        if row.tenant_id is None:
            out.setdefault(row.model_key, row)
        else:
            out[row.model_key] = row  # tenant override wins
    return out


def _match_catalogue(catalogue: dict[str, Any], *candidates: str | None) -> Any:
    for candidate in candidates:
        if not candidate:
            continue
        if candidate in catalogue:
            return catalogue[candidate]
        for key, row in catalogue.items():
            if candidate.startswith(key) or key.startswith(candidate):
                return row
    return None


def _catalogue_overlay(entry: dict[str, Any], row: Any) -> dict[str, Any]:
    """Overlay catalogue facts (licence, hardware, checksum) onto an entry."""
    if row is None:
        return entry
    license_parts = [f"code: {row.code_license}"]
    if row.weights_license and row.weights_license != row.code_license:
        license_parts.append(f"weights: {row.weights_license}")
    entry["catalogue_key"] = row.model_key
    entry["license"] = " / ".join(license_parts)
    entry["commercial_allowed"] = bool(row.commercial_allowed)
    entry["license_risk"] = row.license_risk
    entry["attribution_required"] = bool(row.attribution_required)
    if row.license_notes:
        entry["license_notes"] = row.license_notes
    entry["hardware"] = {
        "min_ram_gb": row.min_ram_gb,
        "min_vram_gb": row.min_vram_gb,
        "size_mb": row.size_mb,
    }
    if row.context_length:
        entry["context_length"] = row.context_length
    entry["catalogue"] = {
        "is_installed": bool(row.is_installed),
        "local_path": row.local_path,
        "checksum_sha256": row.checksum_sha256,
        "enabled": bool(row.enabled),
    }
    return entry


def _disclosure(*, external_ai_allowed: bool, entries: list[dict[str, Any]]) -> str:
    local = sum(1 for e in entries if e.get("data_flow") == "local")
    remote_auth = sum(1 for e in entries if e.get("data_flow") == "remote-authorized")
    remote_blocked = sum(1 for e in entries if e.get("data_flow") == "remote-blocked")
    parts = [
        f"{local} configured model(s) run entirely on this host.",
        f"{remote_blocked} remote endpoint(s) are configured but BLOCKED "
        "(the external_ai feature flag is off — no conversation data can reach them).",
    ]
    if remote_auth:
        parts.append(
            f"{remote_auth} remote endpoint(s) are AUTHORIZED: while the "
            "external_ai flag stays on, conversation text/audio is sent to "
            "exactly those URLs. Nothing else leaves this machine — model "
            "files, recordings and customer data are never uploaded."
        )
    else:
        parts.append(
            "No remote endpoint is currently authorized. Conversation data "
            "stays on this machine."
        )
    if not external_ai_allowed:
        parts.append("Current state: external AI OFF (the safe default).")
    return " ".join(parts)


async def build_model_manifest(
    db: Any,
    tenant_id: Any,
    *,
    include_checksums: bool = False,
) -> dict[str, Any]:
    """Build the full manifest (see module docstring)."""
    from provider_sdk.types import ProviderKind
    from sqlalchemy import select

    from app.models.provider import ProviderConfig
    from app.services.feature_flags import is_enabled as flag_enabled
    from app.services.provider_manager import (
        KIND_MAP,
        build_router_for_tenant,
        is_external_ai,
    )

    external_ai_allowed = await flag_enabled(
        db, "external_ai", tenant_id=tenant_id, default=False
    )
    catalogue = await _load_catalogue(db, tenant_id)

    entries: list[dict[str, Any]] = []
    warnings: list[str] = []
    has_remote = False
    llm_rows = 0
    llm_external = 0
    #: The faster-whisper reference the RUNTIME will actually load: the STT
    #: provider row's ``extra.model_size`` (or ``model_path``) — a directory
    #: path or a logical name like "small". Captured from the configured
    #: rows below so ``files_present`` inspects what is configured instead
    #: of only guessing well-known cache locations (audit C4-B).
    stt_configured_ref: str | None = None

    # ---- configured provider rows (the authoritative "what is configured") --------
    rows = (
        (
            await db.execute(
                select(ProviderConfig).where(
                    ProviderConfig.tenant_id == tenant_id,
                    ProviderConfig.deleted_at.is_(None),
                    ProviderConfig.enabled.is_(True),
                )
            )
        )
        .scalars()
        .all()
    )

    for row in rows:
        kind = KIND_MAP.get(row.kind)
        if kind not in {ProviderKind.LLM, ProviderKind.STT, ProviderKind.TTS}:
            continue  # storage/messaging/vad rows are not model-bearing
        provider_type = str(row.provider_type)
        logical_id = row.default_model
        catalog_key = _catalog_key(provider_type, logical_id)
        catalog = PROVENANCE.get(catalog_key, {})

        if kind is ProviderKind.STT and provider_type == "faster_whisper":
            extra = dict(row.extra) if isinstance(row.extra, dict) else {}
            stt_configured_ref = str(
                extra.get("model_size") or row.model_path or ""
            ).strip() or None

        external = is_external_ai(provider_type, is_local=row.is_local)
        location_class = classify_endpoint(row.base_url) if row.base_url else "none"
        declared_local = bool(row.is_local)

        if (
            declared_local
            and row.base_url
            and location_class in {"public"}
            and not external
        ):
            warnings.append(
                f"{row.display_name}: declared local but base_url points at a "
                f"public address ({row.base_url}) — reported as remote here; "
                "the write path refuses to save such a row"
            )
            declared_local = False

        # A legacy row may claim local while pointing at a public address
        # (the write path refuses to save one now). Such a row must never be
        # probed or reported as local — it only flows under the same
        # authorization as any other remote endpoint.
        effectively_remote = external or not declared_local

        if effectively_remote and not external_ai_allowed:
            data_flow = "remote-blocked"
            probe: dict[str, Any] = {
                "reachable": None,
                "detail": "external AI feature flag is OFF — provider is not "
                "registered for routing and the endpoint is not probed",
            }
        elif effectively_remote:
            data_flow = "remote-authorized"
            has_remote = True
            probe = await probe_endpoint(str(row.base_url)) if row.base_url else {
                "reachable": False,
                "detail": "external provider without a base_url",
            }
        else:
            data_flow = "local"
            probe = await probe_endpoint(str(row.base_url)) if row.base_url else {
                "reachable": None,
                "detail": "no network endpoint (file-backed or in-process)",
            }

        if kind is ProviderKind.LLM:
            llm_rows += 1
            if effectively_remote:
                llm_external += 1

        entries.append(
            {
                "role": kind.value,
                "route": row.display_name,
                "provider": provider_type,
                "is_fallback": bool(row.is_fallback),
                "priority": int(row.priority),
                "logical_id": logical_id or catalog.get("name") or row.display_name,
                "upstream": catalog.get("upstream"),
                "revision": catalog.get("revision"),
                "quantization": catalog.get("quantization"),
                "license": catalog.get("license") or _license_of(provider_type),
                "commercial_allowed": catalog.get("commercial_allowed"),
                "runtime": catalog.get("runtime"),
                "hardware": catalog.get("hardware"),
                "configured_location": row.base_url
                or (str(row.model_path) if row.model_path else None),
                "location_class": location_class,
                "is_local_declared": declared_local,
                "data_flow": data_flow,
                "availability": probe,
                "last_health_state": row.last_health_state or None,
                "last_health_detail": row.last_health_detail or None,
                "notes": catalog.get("notes"),
            }
        )
        _catalogue_overlay(
            entries[-1],
            _match_catalogue(catalogue, logical_id, catalog_key, provider_type),
        )

    # ---- file-backed settings models -----------------------------------------------
    # The configured provider reference (extra.model_size / model_path) wins
    # over the settings default: that is what WhisperProvider will load.
    configured_ref = (stt_configured_ref or str(settings.stt_model)).strip()
    stt_size = configured_ref
    stt_catalog = PROVENANCE.get(f"whisper-{configured_ref}", {})
    ref_path = Path(configured_ref)
    ref_is_path = ref_path.is_absolute() or "/" in configured_ref or "\\" in configured_ref
    if ref_is_path:
        # a configured directory is authoritative: it must contain the
        # faster-whisper payload (model.bin), exactly like voice readiness
        stt_candidates = [ref_path]
        stt_files_present = ref_path.is_dir() and any(
            f.name == "model.bin" for f in ref_path.glob("*")
        )
        stt_files_detail = (
            f"configured faster-whisper path {ref_path} "
            + ("contains model.bin" if stt_files_present else "is missing or has no model.bin")
        )
    else:
        # a logical name ("small", "base", …) resolves where faster-whisper
        # looks: HF cache first, then the configured model dir
        stt_candidates = _stt_candidates(configured_ref)
        stt_files_present = any(c.exists() for c in stt_candidates)
        stt_files_detail = (
            f"model files for '{configured_ref}' must already exist — nothing is downloaded"
        )
    entries.append(
        {
            "role": "stt",
            "route": "settings.stt_model",
            "provider": "faster_whisper",
            "is_fallback": False,
            "logical_id": f"whisper-{configured_ref}",
            "label": (
                f"faster-whisper {configured_ref} "
                f"({settings.stt_device}/{settings.stt_compute_type})"
            ),
            "upstream": stt_catalog.get("upstream"),
            "revision": stt_size,
            "quantization": settings.stt_compute_type,
            "license": stt_catalog.get("license"),
            "commercial_allowed": stt_catalog.get("commercial_allowed"),
            "configured_reference": configured_ref,
            "configured_reference_source": (
                "provider_row" if stt_configured_ref else "settings.stt_model"
            ),
            "runtime": (
                f"{stt_catalog.get('runtime')} (beam={settings.stt_beam_size}, "
                f"cpu_threads={settings.stt_cpu_threads}, "
                f"warmup={settings.stt_warmup_enabled})"
            ),
            "hardware": stt_catalog.get("hardware"),
            "configured_location": str(settings.model_dir),
            "location_class": "filesystem",
            "is_local_declared": True,
            "data_flow": "local",
            "candidates": [
                _file_entry(c, include_checksum=include_checksums) for c in stt_candidates
            ],
            "availability": {
                "reachable": None,
                "files_present": stt_files_present,
                "detail": stt_files_detail,
            },
            "notes": stt_catalog.get("notes"),
        }
    )
    _catalogue_overlay(
        entries[-1], _match_catalogue(catalogue, f"whisper-{stt_size}", stt_size, "faster-whisper")
    )

    voices_dir = Path(settings.piper_voices_dir)
    piper_catalog = PROVENANCE["piper-voices"]
    entries.append(
        {
            "role": "tts",
            "route": "settings.tts_engine",
            "provider": settings.tts_engine,
            "is_fallback": False,
            "logical_id": f"piper-voices/{settings.tts_engine}",
            "label": f"{settings.tts_engine} ({settings.piper_tts_mode} piper mode)",
            **{
                k: piper_catalog[k]
                for k in (
                    "upstream",
                    "revision",
                    "quantization",
                    "license",
                    "commercial_allowed",
                    "runtime",
                    "hardware",
                    "notes",
                )
            },
            "configured_location": str(voices_dir),
            "location_class": "filesystem",
            "is_local_declared": True,
            "data_flow": "local",
            "voices_dir": _file_entry(voices_dir, include_checksum=include_checksums),
            "availability": {
                "reachable": None,
                "files_present": voices_dir.is_dir() and any(voices_dir.rglob("*.onnx")),
                "detail": "voice .onnx files must already exist — nothing is downloaded",
            },
        }
    )
    _catalogue_overlay(
        entries[-1],
        _match_catalogue(catalogue, settings.tts_engine, "piper1-gpl", "piper-legacy"),
    )

    silero = Path(settings.model_dir) / "silero_vad.onnx"
    silero_catalog = PROVENANCE["silero-vad"]
    entries.append(
        {
            "role": "vad",
            "route": "silero-vad",
            "provider": "silero_vad",
            "is_fallback": False,
            "logical_id": "silero-vad",
            "label": "Silero VAD (energy VAD fallback needs no files)",
            **{
                k: silero_catalog[k]
                for k in (
                    "upstream",
                    "revision",
                    "quantization",
                    "license",
                    "commercial_allowed",
                    "runtime",
                    "hardware",
                    "notes",
                )
            },
            "configured_location": str(silero),
            "location_class": "filesystem",
            "is_local_declared": True,
            "data_flow": "local",
            "file": _file_entry(silero, include_checksum=include_checksums),
            "availability": {
                "reachable": None,
                "files_present": silero.exists(),
                "detail": "absent file = energy VAD heuristic takes over (by design)",
            },
        }
    )
    _catalogue_overlay(entries[-1], _match_catalogue(catalogue, "silero-vad", "silero"))

    # ---- fallback chains (explicit, in execution order) ------------------------------
    built = await build_router_for_tenant(db, tenant_id, include_scripted=True)
    fallback_chains: dict[str, list[dict[str, Any]]] = {}
    for kind in ProviderKind:
        routes = built.router.routes_for(kind)
        if routes:
            fallback_chains[kind.value] = [
                {
                    "route": r.name,
                    "priority": r.priority,
                    "is_fallback": bool(r.is_fallback),
                }
                for r in routes
            ]
    if "scripted" in {r["route"] for r in fallback_chains.get("llm", [])}:
        warnings.append(
            "the scripted stand-in (NOT a model) is in the LLM fallback chain — "
            "fine for development, remove it for acceptance runs"
        )

    # ---- runtime profile ----------------------------------------------------------------
    from app.core.hardware import detect_hardware

    try:
        gpus = list(detect_hardware().gpus)
    except Exception as exc:
        gpus = []
        warnings.append(f"hardware probe failed: {exc}")

    configured_profile = str(settings.runtime_profile)
    all_llm_external = bool(llm_rows) and llm_external == llm_rows and external_ai_allowed
    effective_profile = _effective_profile(
        has_remote=has_remote,
        all_llm_external=all_llm_external,
        gpus=gpus,
        os_name=platform.system(),
    )
    if configured_profile != "auto" and configured_profile != effective_profile:
        warnings.append(
            f"configured runtime profile '{configured_profile}' does not match "
            f"what this host looks like ('{effective_profile}') — the effective "
            "one describes reality; fix RUNTIME_PROFILE or the deployment"
        )

    return {
        "generated_at": datetime.now(UTC).isoformat(),
        "runtime_profile": {
            "configured": configured_profile,
            "effective": effective_profile,
            "host_os": platform.system(),
            "host_release": platform.release(),
            "gpu_count": len(gpus),
        },
        "authorization": {
            "external_ai_flag": external_ai_allowed,
            "statement": _disclosure(
                external_ai_allowed=external_ai_allowed, entries=entries
            ),
        },
        "entries": entries,
        "fallback_chains": fallback_chains,
        "warnings": warnings,
        "include_checksums": include_checksums,
    }
