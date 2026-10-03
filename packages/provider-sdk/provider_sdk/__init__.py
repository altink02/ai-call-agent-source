"""provider-sdk — typed provider contracts + router for the AI call-agent platform.

Import from here, never from submodules, so the public surface stays stable:

    from provider_sdk import LLMProvider, LLMRequest, ChatMessage, ProviderRouter
"""

from .embedding import (
    EmbeddingProvider,
    EmbeddingResult,
    RerankerProvider,
    RerankHit,
)
from .errors import (
    ProviderAuthError,
    ProviderBadRequest,
    ProviderCancelled,
    ProviderCapabilityError,
    ProviderError,
    ProviderLicenceRefused,
    ProviderRateLimited,
    ProviderTimeout,
    ProviderUnavailable,
)
from .llm import (
    ChatMessage,
    ChatRole,
    FinishReason,
    LLMChunk,
    LLMProvider,
    LLMRequest,
    LLMResponse,
    TokenUsage,
    ToolCall,
    ToolSpec,
)
from .router import (
    AttemptLog,
    ProviderNotConfigured,
    ProviderRoute,
    ProviderRouter,
    RoutingOutcome,
)
from .storage import (
    MessagingProvider,
    RetentionAction,
    RetentionPolicy,
    SignedUrl,
    StorageClass,
    StorageProvider,
    StoredObject,
)
from .stt import STTProvider, TranscriptionResult, TranscriptionSegment
from .telephony import (
    CallDirection,
    CallHandle,
    CallState,
    Codec,
    DialRequest,
    DtmfEvent,
    SipTrunkConfig,
    TelephonyProvider,
    TransferRequest,
)
from .tts import (
    AudioChunk,
    SynthesisRequest,
    TTSProvider,
    Voice,
    VoiceGender,
)
from .types import (
    CostModel,
    DeploymentMode,
    HealthReport,
    HealthState,
    LicenseInfo,
    LicenseRisk,
    Modality,
    ProviderCallStats,
    ProviderCapabilities,
    ProviderInfo,
    ProviderKind,
)
from .vad import (
    SpeechState,
    TurnDecision,
    TurnDetector,
    TurnSignal,
    VADFrame,
    VADProvider,
)

__version__ = "0.1.0"

# Grouped by provider kind rather than sorted globally: this list is the public API of the SDK and
# is far easier to navigate by category than alphabetically. Each group is internally sorted.
__all__ = [  # noqa: RUF022
    # types
    "CostModel",
    "DeploymentMode",
    "HealthReport",
    "HealthState",
    "LicenseInfo",
    "LicenseRisk",
    "Modality",
    "ProviderCallStats",
    "ProviderCapabilities",
    "ProviderInfo",
    "ProviderKind",
    # errors
    "ProviderAuthError",
    "ProviderBadRequest",
    "ProviderCancelled",
    "ProviderCapabilityError",
    "ProviderError",
    "ProviderLicenceRefused",
    "ProviderNotConfigured",
    "ProviderRateLimited",
    "ProviderTimeout",
    "ProviderUnavailable",
    # llm
    "ChatMessage",
    "ChatRole",
    "FinishReason",
    "LLMChunk",
    "LLMProvider",
    "LLMRequest",
    "LLMResponse",
    "TokenUsage",
    "ToolCall",
    "ToolSpec",
    # stt
    "STTProvider",
    "TranscriptionResult",
    "TranscriptionSegment",
    # tts
    "AudioChunk",
    "SynthesisRequest",
    "TTSProvider",
    "Voice",
    "VoiceGender",
    # embedding
    "EmbeddingProvider",
    "EmbeddingResult",
    "RerankHit",
    "RerankerProvider",
    # vad / turn
    "SpeechState",
    "TurnDecision",
    "TurnDetector",
    "TurnSignal",
    "VADFrame",
    "VADProvider",
    # telephony
    "CallDirection",
    "CallHandle",
    "CallState",
    "Codec",
    "DialRequest",
    "DtmfEvent",
    "SipTrunkConfig",
    "TelephonyProvider",
    "TransferRequest",
    # storage / messaging
    "MessagingProvider",
    "RetentionAction",
    "RetentionPolicy",
    "SignedUrl",
    "StorageClass",
    "StorageProvider",
    "StoredObject",
    # router
    "AttemptLog",
    "ProviderRoute",
    "ProviderRouter",
    "RoutingOutcome",
]
