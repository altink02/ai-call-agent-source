"""Application settings.

Everything is environment-driven (12-factor) so the same image runs in dev-lite, local, GPU and
cluster profiles (ADR-008). No secret has a usable default.
"""

from __future__ import annotations

import functools
import secrets
from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[4]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(REPO_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # -- runtime mode ---------------------------------------------------------------
    environment: Literal["development", "staging", "production", "test"] = "development"
    #: Comma-separated hostnames the owner trusts as *local* AI endpoints even when DNS
    #: cannot resolve them yet (e.g. ``ollama-cpu`` before the compose network exists).
    #: Used by ``app.core.local_endpoints.validate_local_endpoint`` — never a wildcard.
    local_provider_extra_hosts: str = ""
    development_mode: bool = True
    commercial_mode: bool = False

    #: Force interactive API docs on or off. ``None`` means "decide from ENVIRONMENT".
    expose_api_docs_override: bool | None = None
    deploy_profile: Literal["dev-lite", "local", "gpu", "cluster"] = "dev-lite"

    # -- secrets --------------------------------------------------------------------
    secret_key: str = ""
    secrets_encryption_key: str = ""
    superadmin_email: str = "admin@localhost"

    # -- database -------------------------------------------------------------------
    database_url: str = "sqlite+aiosqlite:///./data/dev.db"
    db_echo: bool = False
    db_pool_size: int = 5

    # -- http -----------------------------------------------------------------------
    api_host: str = "0.0.0.0"
    api_port: int = 8000
    web_origin: str = "http://localhost:3000"
    allowed_origins: str = "http://localhost:3000,http://127.0.0.1:3000"
    public_base_url: str = "http://localhost:8000"

    # -- auth -----------------------------------------------------------------------
    access_token_ttl_minutes: int = 60
    refresh_token_ttl_days: int = 14
    cookie_secure: bool = False
    cookie_name: str = "aca_refresh"
    password_min_length: int = 10
    rate_limit_login_per_minute: int = 10
    jwt_algorithm: str = "HS256"

    # -- livekit --------------------------------------------------------------------
    livekit_enabled: bool = False
    livekit_url: str = "ws://localhost:7880"
    livekit_api_key: str = ""
    livekit_api_secret: str = ""

    # -- sip ------------------------------------------------------------------------
    sip_enabled: bool = False
    sip_listen_port: int = 5060
    sip_default_codec: str = "opus"

    # -- whatsapp business calling (Cloud API / Graph) -------------------------------
    # Main channel per the owner brief. Every value is a launch prerequisite; empty
    # means "not connected" and the readiness probes report exactly which one is
    # missing. Never commit real values — environment only.
    whatsapp_token: str = ""  # access token with whatsapp_business_messaging
    whatsapp_phone_number_id: str = ""  # Cloud API phone number id placing the calls
    whatsapp_app_secret: str = ""  # verifies X-Hub-Signature-256 on inbound webhooks
    whatsapp_verify_token: str = ""  # GET webhook challenge token
    whatsapp_graph_version: str = "v23.0"  # Meta requires v17.0 or later
    #: ISO-2 country of the *business* number. Business-initiated calling is not
    #: available for US/CA/EG/VN/NG numbers (Meta's exclusion list); an unset value
    #: blocks outbound dispatch because unknown policy must never be assumed OK.
    whatsapp_business_country: str = ""

    # -- local model servers --------------------------------------------------------
    llama_cpp_base_url: str = "http://localhost:8080/v1"
    ollama_base_url: str = "http://localhost:11434/v1"
    vllm_base_url: str = "http://localhost:8001/v1"

    # -- models ---------------------------------------------------------------------
    model_dir: Path = REPO_ROOT / "models"
    stt_model: str = "small"
    stt_device: str = "cpu"
    stt_compute_type: str = "int8"
    # -- V2.2 Phase B: speech runtime knobs -------------------------------------
    # All of these are HEURISTICS tuned for CPU telephony on modest hardware —
    # they are deployment settings, never accuracy claims, and they are shown
    # in the voice readiness diagnostics so an owner can see what is active.
    #: Beam width for faster-whisper decoding (1 = greedy; higher = slower and
    #: often better on non-native speech). Applied at model construction.
    stt_beam_size: int = 5
    #: CTranslate2 CPU threads for Whisper (0 = library default). Raise when
    #: the machine has spare cores; lower to leave headroom for the LLM.
    stt_cpu_threads: int = 0
    #: Optional preload of STT+TTS before the first caller turn (the model load
    #: cost is paid at session start instead of the first utterance).
    stt_warmup_enabled: bool = True
    #: Transcript confidence below this (0-1) triggers a localized
    #: clarification instead of driving the agent. The score is the
    #: composite STT confidence (Round-3-calibrated avg_logprob window ×
    #: no_speech_prob × compression_ratio × repetition — see
    #: provider_sdk.builtin.local_models.composite_segment_confidence), NOT
    #: the old 1 + avg_logprob/5 that accepted garbled output. Unknown
    #: confidence never blocks.
    stt_low_confidence_threshold: float = 0.55
    #: End-of-turn silence in ms for the energy VAD. Higher = fewer
    #: interruptions, slower turns.
    vad_endpoint_silence_ms: int = 1000
    #: Echo/repetition guard: the same transcript twice in a row — or the
    #: assistant's own last reply coming back through the mic — gets a
    #: localized clarification instead of being executed again. Short
    #: affirmatives (≤ 4 characters) are exempt so legitimate repeats of
    #: "ja"/"ok"/"po" are never interrogated; markers clear after one hit.
    stt_echo_guard_enabled: bool = True
    tts_engine: str = "sherpa-onnx"
    piper_voices_dir: Path = REPO_ROOT / "models" / "piper"
    #: "persistent" = one long-lived worker reused across phrases — the default
    #: since WorkBuddy's owner-machine acceptance (warm synthesis 161–210 ms vs
    #: 2167–3739 ms legacy). "legacy" = one piper process per phrase and stays
    #: the rollback path: PIPER_TTS_MODE=legacy in the environment or .env.
    piper_tts_mode: Literal["legacy", "persistent"] = "persistent"
    #: Seconds an unused persistent worker stays alive before it is stopped.
    piper_worker_idle_s: int = 300
    #: Private temp root for persistent-mode WAV files (empty = system temp — never
    #: a network/LucidLink drive). Only this application's files are ever cleaned.
    piper_worker_temp_dir: str = ""

    # -- V2.2 Phase E: runtime profile ------------------------------------------------
    #: Declared deployment profile for model/runtime manifests and docs
    #: (docs/MODEL_RUNTIME_PROFILES.md). "auto" means "derive it from this
    #: host"; an explicit value is recorded as the *configured* profile and
    #: compared against what the hardware probes actually show — a mismatch
    #: is reported as a manifest warning, never silently ignored.
    runtime_profile: Literal[
        "auto",
        "windows-cpu",
        "linux-cpu",
        "local-cuda",
        "remote-inference",
        "full-cloud",
    ] = "auto"

    # -- optional paid fallbacks (never required) ------------------------------------
    deepseek_api_key: str = ""
    openai_api_key: str = ""
    anthropic_api_key: str = ""
    mistral_api_key: str = ""

    # -- storage --------------------------------------------------------------------
    storage_backend: Literal["local", "s3"] = "local"
    storage_local_root: Path = REPO_ROOT / "data"
    s3_endpoint: str = ""
    s3_bucket: str = ""
    s3_access_key: str = ""
    s3_secret_key: str = ""

    # -- observability --------------------------------------------------------------
    log_level: str = "INFO"
    log_json: bool = True
    otel_enabled: bool = False
    otel_exporter_otlp_endpoint: str = "http://localhost:4317"

    # -- compliance -----------------------------------------------------------------
    default_recording_enabled: bool = False
    default_retention_days: int = 90
    pii_redaction_enabled: bool = True
    default_disclosure_required: bool = True

    # --- Phase 3: conversation intelligence defaults for small local models ---
    #: Compact platform style block (shorter prompt, same mandatory rules).
    agent_prompt_compact: bool = True
    #: Maximum tool schemas sent per request when more are bound (relevance-selected).
    agent_tool_top_k: int = 2
    #: Token budget for conversation history (system prompt + tools are NEVER trimmed).
    agent_context_budget_tokens: int = 3072

    # -- derived --------------------------------------------------------------------
    cors_origins: list[str] = Field(default_factory=list)

    # ---------------------------------------------------------------------------------
    # Validators
    # ---------------------------------------------------------------------------------

    @field_validator("log_level")
    @classmethod
    def _upper_log_level(cls, v: str) -> str:
        return v.upper()

    @field_validator("allowed_origins")
    @classmethod
    def _strip_origins(cls, v: str) -> str:
        return ",".join(o.strip() for o in v.split(",") if o.strip())

    @model_validator(mode="after")
    def _finalise(self) -> Settings:
        object.__setattr__(self, "cors_origins", [o for o in self.allowed_origins.split(",") if o])

        # Ephemeral secrets are fine for development but fatal in production: a rotating
        # SECRET_KEY invalidates every session on restart, and a rotating encryption key
        # makes stored provider credentials undecryptable.
        if self.environment in ("production", "staging"):
            if not self.secret_key:
                raise ValueError("SECRET_KEY must be set when ENVIRONMENT is production/staging")
            if not self.secrets_encryption_key:
                raise ValueError(
                    "SECRETS_ENCRYPTION_KEY must be set when ENVIRONMENT is production/staging"
                )
        else:
            if not self.secret_key:
                object.__setattr__(self, "secret_key", "dev-insecure-" + secrets.token_hex(16))

        if self.commercial_mode and self.development_mode:
            # Not fatal, but it is almost always a mistake: dev mode exposes research-only
            # models that must never reach production.
            object.__setattr__(self, "development_mode", False)

        return self

    # ---------------------------------------------------------------------------------
    # Helpers
    # ---------------------------------------------------------------------------------

    @property
    def is_sqlite(self) -> bool:
        return self.database_url.startswith("sqlite")

    @property
    def is_postgres(self) -> bool:
        return self.database_url.startswith("postgresql")

    @property
    def is_test(self) -> bool:
        return self.environment == "test"

    @property
    def expose_api_docs(self) -> bool:
        """Whether to serve /docs, /redoc and /openapi.json.

        Off in production unless explicitly turned on. The OpenAPI schema is a complete map of the
        API surface, including every parameter name and the permission each endpoint expects — a
        free head start for anyone probing the deployment. Development keeps them on because they
        are genuinely useful there.

        Set ``EXPOSE_API_DOCS=true`` to override either way.
        """
        if self.expose_api_docs_override is not None:
            return self.expose_api_docs_override
        return self.environment != "production"

    def any_external_ai_key(self) -> bool:
        return any(
            [
                self.deepseek_api_key,
                self.openai_api_key,
                self.anthropic_api_key,
                self.mistral_api_key,
            ]
        )


@functools.lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
