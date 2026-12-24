"""Built-in provider implementations and the factory that builds them from configuration.

The factory is the single place where a ``provider_type`` string from the database becomes a live
object. Adding a provider is therefore: one class + one entry in :data:`PROVIDER_TYPES` + a test.
"""

from __future__ import annotations

from typing import Any

from ..errors import ProviderUnavailable
from ..types import LicenseInfo, ProviderKind
from .local_models import FasterWhisperSTT, PiperTTS, SherpaOnnxTTS, SileroVAD
from .offline import EnergyVAD, HashingEmbedding, ScriptedLLM, ScriptedSTT, ToneTTS
from .openai_compat import (
    EXTERNAL_COST_MODELS,
    LOCAL_COMPUTE_COST,
    OpenAICompatibleEmbedding,
    OpenAICompatibleLLM,
    OpenAICompatibleSTT,
    OpenAICompatibleTTS,
)
from .storage import ConsoleMessaging, LocalStorage, S3Storage

#: Metadata about each provider type: kind, whether it needs a network endpoint, whether it is
#: local, and its licence posture. Drives the admin UI and the licence gate.
PROVIDER_TYPES: dict[str, dict[str, Any]] = {
    # ---- LLM ---------------------------------------------------------------------
    "openai_compatible": {
        "kind": ProviderKind.LLM,
        "label": "OpenAI-compatible endpoint (llama.cpp, vLLM, SGLang, LM Studio, custom)",
        "local": False,
        "needs_base_url": True,
        "needs_api_key": False,
        "notes": "Any server speaking the OpenAI chat-completions dialect.",
    },
    "ollama": {
        "kind": ProviderKind.LLM,
        "label": "Ollama",
        "local": True,
        "needs_base_url": True,
        "default_base_url": "http://localhost:11434/v1",
        "notes": "MIT. Convenience wrapper around llama.cpp.",
    },
    "llamacpp": {
        "kind": ProviderKind.LLM,
        "label": "llama.cpp server",
        "local": True,
        "needs_base_url": True,
        "default_base_url": "http://localhost:8080/v1",
        "notes": "MIT. Best CPU-only option; runs a small quantised model in 8 GB RAM.",
    },
    "vllm": {
        "kind": ProviderKind.LLM,
        "label": "vLLM",
        "local": True,
        "needs_base_url": True,
        "default_base_url": "http://localhost:8001/v1",
        "notes": "Apache-2.0. GPU tier; realistically needs 12 GB+ VRAM.",
    },
    "deepseek": {
        "kind": ProviderKind.LLM,
        "label": "DeepSeek API",
        "local": False,
        "needs_base_url": True,
        "default_base_url": "https://api.deepseek.com/v1",
        "needs_api_key": True,
        "external": True,
        "notes": "Optional paid fallback. Never required for the local demo.",
    },
    "openai": {
        "kind": ProviderKind.LLM,
        "label": "OpenAI API",
        "local": False,
        "needs_base_url": True,
        "default_base_url": "https://api.openai.com/v1",
        "needs_api_key": True,
        "external": True,
    },
    "mistral": {
        "kind": ProviderKind.LLM,
        "label": "Mistral API",
        "local": False,
        "needs_base_url": True,
        "default_base_url": "https://api.mistral.ai/v1",
        "needs_api_key": True,
        "external": True,
    },
    "scripted": {
        "kind": ProviderKind.LLM,
        "label": "Scripted stand-in (no model, for testing)",
        "local": True,
        "needs_base_url": False,
        "notes": "Deterministic rule-based. NOT a language model — development and CI only.",
    },
    # ---- STT ---------------------------------------------------------------------
    "faster_whisper": {
        "kind": ProviderKind.STT,
        "label": "faster-whisper (local)",
        "local": True,
        "needs_base_url": False,
        "notes": "MIT code and MIT weights. CPU-capable with int8.",
    },
    "openai_compatible_stt": {
        "kind": ProviderKind.STT,
        "label": "OpenAI-compatible STT endpoint",
        "local": False,
        "needs_base_url": True,
        "notes": "whisper.cpp server, Speaches, faster-whisper-server, OpenAI.",
    },
    "scripted_stt": {
        "kind": ProviderKind.STT,
        "label": "Scripted transcript (no model, for testing)",
        "local": True,
        "needs_base_url": False,
        "notes": "Returns a canned transcript. NOT a recogniser.",
    },
    # ---- TTS ---------------------------------------------------------------------
    "sherpa_onnx": {
        "kind": ProviderKind.TTS,
        "label": "sherpa-onnx TTS (recommended for on-prem)",
        "local": True,
        "needs_base_url": False,
        "notes": "Apache-2.0 runtime. Runs Piper .onnx voices without GPL-3.0 obligations.",
    },
    "piper": {
        "kind": ProviderKind.TTS,
        "label": "Piper (subprocess — GPL-3.0, out-of-process only)",
        "local": True,
        "needs_base_url": False,
        "notes": (
            "GPL-3.0 engine. Never linked into this process. Shipping a binary/image to a "
            "customer triggers source-disclosure obligations; prefer sherpa-onnx for on-prem."
        ),
    },
    "openai_compatible_tts": {
        "kind": ProviderKind.TTS,
        "label": "OpenAI-compatible TTS endpoint",
        "local": False,
        "needs_base_url": True,
        "notes": "OpenAI, Kokoro-FastAPI, openedai-speech.",
    },
    "tone_tts": {
        "kind": ProviderKind.TTS,
        "label": "Tone generator (no model, for pipeline testing)",
        "local": True,
        "needs_base_url": False,
        "notes": "Emits a tone, NOT intelligible speech.",
    },
    # ---- VAD ---------------------------------------------------------------------
    "silero_vad": {
        "kind": ProviderKind.VAD,
        "label": "Silero VAD (MIT)",
        "local": True,
        "needs_base_url": False,
        "notes": "MIT code and weights — the safe default.",
    },
    "energy_vad": {
        "kind": ProviderKind.VAD,
        "label": "Energy VAD (heuristic, no model)",
        "local": True,
        "needs_base_url": False,
        "notes": "RMS threshold. Cannot distinguish speech from noise.",
    },
    # ---- Embedding ---------------------------------------------------------------
    "openai_compatible_embedding": {
        "kind": ProviderKind.EMBEDDING,
        "label": "OpenAI-compatible embedding endpoint",
        "local": False,
        "needs_base_url": True,
        "notes": "Ollama, vLLM, TEI, OpenAI. Use with BGE-M3 (MIT) for DE/SQ coverage.",
    },
    "hashing_embedding": {
        "kind": ProviderKind.EMBEDDING,
        "label": "Hashing embedding (no model, lexical only)",
        "local": True,
        "needs_base_url": False,
        "notes": "Deterministic lexical signal. No semantic understanding.",
    },
    # ---- Storage -----------------------------------------------------------------
    "local_storage": {
        "kind": ProviderKind.STORAGE,
        "label": "Local filesystem",
        "local": True,
        "needs_base_url": False,
    },
    "s3_storage": {
        "kind": ProviderKind.STORAGE,
        "label": "S3-compatible object storage",
        "local": False,
        "needs_base_url": True,
        "notes": "AWS S3, MinIO, Ceph, Backblaze B2.",
    },
    # ---- Messaging ---------------------------------------------------------------
    "console_messaging": {
        "kind": ProviderKind.MESSAGING,
        "label": "Console (logs instead of sending)",
        "local": True,
        "needs_base_url": False,
        "notes": "Development only — no real delivery.",
    },
}

#: Aliases so a stored provider_type stays valid if we rename the canonical key.
_ALIASES = {
    "llama.cpp": "llamacpp",
    "llama_cpp": "llamacpp",
    "openai-compatible": "openai_compatible",
    "whisper": "faster_whisper",
    "sherpa-onnx": "sherpa_onnx",
    "sherpa": "sherpa_onnx",
    "silero": "silero_vad",
    "local": "local_storage",
}


def canonical_type(provider_type: str) -> str:
    key = provider_type.strip().lower()
    return _ALIASES.get(key, key)


def build_provider(provider_type: str, config: dict[str, Any]) -> Any:
    """Instantiate a provider from its type key and a config dict.

    ``config`` keys mirror :class:`provider_sdk.ProviderInfo` usage:
    ``base_url``, ``api_key``, ``model``, ``timeout_s``, ``model_path``, ``voices_dir``,
    ``root``, ``bucket``, plus provider-specific extras.
    """
    key = canonical_type(provider_type)
    if key not in PROVIDER_TYPES:
        raise ProviderUnavailable(f"unknown provider type {provider_type!r}")

    base_url = config.get("base_url") or PROVIDER_TYPES[key].get("default_base_url")
    api_key = config.get("api_key") or None
    model = config.get("model") or None
    timeout_s = float(config.get("timeout_s", 20.0))
    license_info: LicenseInfo | None = config.get("license")
    name = config.get("name") or key

    if key in {"openai_compatible", "ollama", "llamacpp", "vllm", "deepseek", "openai", "mistral"}:
        if not base_url:
            raise ProviderUnavailable(f"{key} requires a base_url")
        return OpenAICompatibleLLM(
            base_url=base_url,
            api_key=api_key,
            default_model=model,
            timeout_s=timeout_s,
            provider_name=name,
            license_info=license_info,
        )

    if key == "scripted":
        return ScriptedLLM(
            latency_ms=float(config.get("latency_ms", 60.0)),
            token_delay_ms=float(config.get("token_delay_ms", 18.0)),
        )

    if key == "faster_whisper":
        return FasterWhisperSTT(
            model_size=config.get("model_size", "small"),
            device=config.get("device", "cpu"),
            compute_type=config.get("compute_type", "int8"),
            download_root=config.get("download_root"),
            language=config.get("language"),
            beam_size=int(
                config["beam_size"] if config.get("beam_size") is not None else 5
            ),
            cpu_threads=int(
                config["cpu_threads"] if config.get("cpu_threads") is not None else 0
            ),
        )

    if key == "openai_compatible_stt":
        if not base_url:
            raise ProviderUnavailable("openai_compatible_stt requires a base_url")
        return OpenAICompatibleSTT(
            base_url=base_url,
            api_key=api_key,
            default_model=model or "whisper-1",
            timeout_s=timeout_s,
            provider_name=name,
            license_info=license_info,
        )

    if key == "scripted_stt":
        return ScriptedSTT(
            transcript=config.get("transcript", "Guten Tag, ich brauche einen Termin.")
        )

    if key == "sherpa_onnx":
        return SherpaOnnxTTS(voices_dir=config.get("voices_dir", "models/piper"))

    if key == "piper":
        return PiperTTS(
            executable=config.get("executable", "piper"),
            voices_dir=config.get("voices_dir", "models/piper"),
            mode=config.get("mode"),
            worker_idle_s=config.get("worker_idle_s"),
            temp_dir=config.get("temp_dir"),
        )

    if key == "openai_compatible_tts":
        if not base_url:
            raise ProviderUnavailable("openai_compatible_tts requires a base_url")
        return OpenAICompatibleTTS(
            base_url=base_url,
            api_key=api_key,
            default_model=model or "tts-1",
            timeout_s=timeout_s,
            provider_name=name,
            license_info=license_info,
        )

    if key == "tone_tts":
        return ToneTTS(ms_per_character=float(config.get("ms_per_character", 55.0)))

    if key == "silero_vad":
        return SileroVAD(
            model_path=config.get("model_path"), threshold=float(config.get("threshold", 0.5))
        )

    if key == "energy_vad":
        return EnergyVAD(threshold=float(config.get("threshold", 0.012)))

    if key == "openai_compatible_embedding":
        if not base_url:
            raise ProviderUnavailable("openai_compatible_embedding requires a base_url")
        return OpenAICompatibleEmbedding(
            base_url=base_url,
            api_key=api_key,
            default_model=model or "bge-m3",
            timeout_s=timeout_s,
            provider_name=name,
            dimensions=int(config.get("dimensions", 1024)),
            license_info=license_info,
        )

    if key == "hashing_embedding":
        return HashingEmbedding(dimensions=int(config.get("dimensions", 1024)))

    if key == "local_storage":
        return LocalStorage(
            root=config.get("root", "data"),
            signing_key=config.get("signing_key", "dev-signing-key"),
        )

    if key == "s3_storage":
        return S3Storage(
            bucket=config.get("bucket", ""),
            endpoint_url=config.get("endpoint_url"),
            access_key=config.get("access_key"),
            secret_key=config.get("secret_key"),
            region=config.get("region", "eu-central-1"),
        )

    if key == "console_messaging":
        return ConsoleMessaging()

    raise ProviderUnavailable(f"provider type {provider_type!r} has no factory")


__all__ = [
    "EXTERNAL_COST_MODELS",
    "LOCAL_COMPUTE_COST",
    "PROVIDER_TYPES",
    "ConsoleMessaging",
    "EnergyVAD",
    "FasterWhisperSTT",
    "HashingEmbedding",
    "LocalStorage",
    "OpenAICompatibleEmbedding",
    "OpenAICompatibleLLM",
    "OpenAICompatibleSTT",
    "OpenAICompatibleTTS",
    "PiperTTS",
    "S3Storage",
    "ScriptedLLM",
    "ScriptedSTT",
    "SherpaOnnxTTS",
    "SileroVAD",
    "ToneTTS",
    "build_provider",
    "canonical_type",
]
