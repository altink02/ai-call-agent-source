"""LLM provider contract.

Design notes that matter for a *telephone* agent:

* ``stream()`` is the only method the voice loop uses — first-token latency is the metric that
  decides whether a call feels natural (spec §14).
* ``cancel()`` exists because a caller who barges in must be able to stop generation immediately
  (spec §2, §9). Providers that cannot cancel natively set ``capabilities.cancellation = False``
  and the worker falls back to closing the stream and discarding output.
* Tool calling is modelled explicitly rather than as free text so the tool executor can validate
  arguments against a JSON Schema *outside* the model (spec §38).
"""

from __future__ import annotations

import abc
import enum
import json
from collections.abc import AsyncIterator, Sequence
from typing import Any, Literal

from pydantic import BaseModel, Field

from .types import HealthReport, ProviderInfo

# --------------------------------------------------------------------------------------
# Messages
# --------------------------------------------------------------------------------------


class ChatRole(str, enum.Enum):
    SYSTEM = "system"
    DEVELOPER = "developer"  # spec §38: system/developer policy separation
    USER = "user"
    ASSISTANT = "assistant"
    TOOL = "tool"


class ToolCall(BaseModel):
    id: str
    name: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    #: Raw string as emitted by the model, kept for audit when parsing failed.
    raw_arguments: str | None = None


class ChatMessage(BaseModel):
    role: ChatRole
    content: str = ""
    name: str | None = None
    tool_calls: list[ToolCall] = Field(default_factory=list)
    tool_call_id: str | None = None
    #: True when this message came from untrusted data (retrieved doc, web page, caller speech).
    #: The prompt builder wraps these so the model is told they are data, not instructions.
    untrusted: bool = False

    @classmethod
    def system(cls, content: str) -> ChatMessage:
        return cls(role=ChatRole.SYSTEM, content=content)

    @classmethod
    def developer(cls, content: str) -> ChatMessage:
        return cls(role=ChatRole.DEVELOPER, content=content)

    @classmethod
    def user(cls, content: str, *, untrusted: bool = False) -> ChatMessage:
        return cls(role=ChatRole.USER, content=content, untrusted=untrusted)

    @classmethod
    def assistant(cls, content: str, tool_calls: Sequence[ToolCall] | None = None) -> ChatMessage:
        return cls(role=ChatRole.ASSISTANT, content=content, tool_calls=list(tool_calls or []))

    @classmethod
    def tool(cls, tool_call_id: str, content: str, name: str | None = None) -> ChatMessage:
        return cls(
            role=ChatRole.TOOL,
            content=content,
            tool_call_id=tool_call_id,
            name=name,
            untrusted=True,
        )


# --------------------------------------------------------------------------------------
# Tools
# --------------------------------------------------------------------------------------


class ToolSpec(BaseModel):
    """A JSON-Schema-described function the model may call."""

    name: str
    description: str
    parameters: dict[str, Any] = Field(default_factory=lambda: {"type": "object", "properties": {}})

    def to_openai(self) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }


# --------------------------------------------------------------------------------------
# Request / response
# --------------------------------------------------------------------------------------


class LLMRequest(BaseModel):
    messages: list[ChatMessage]
    model: str | None = None
    tools: list[ToolSpec] = Field(default_factory=list)
    tool_choice: Literal["auto", "none", "required"] = "auto"
    temperature: float = 0.4
    top_p: float = 0.9
    max_tokens: int = 220  # telephone answers are 1-3 short sentences (spec §9)
    stop: list[str] = Field(default_factory=list)
    #: Correlation for logs/metrics.
    call_id: str | None = None
    tenant_id: str | None = None
    #: Ask the provider to emit a JSON object (used by post-call extraction).
    response_format: Literal["text", "json"] = "text"
    timeout_s: float = 20.0
    metadata: dict[str, Any] = Field(default_factory=dict)


class TokenUsage(BaseModel):
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0


class FinishReason(str, enum.Enum):
    STOP = "stop"
    LENGTH = "length"
    TOOL_CALLS = "tool_calls"
    CANCELLED = "cancelled"
    ERROR = "error"


class LLMChunk(BaseModel):
    """One streamed increment. ``text`` is what gets fed to TTS immediately."""

    text: str = ""
    tool_call_delta: ToolCall | None = None
    finish_reason: FinishReason | None = None
    usage: TokenUsage | None = None
    #: ms from request start to this chunk — feeds the latency waterfall.
    elapsed_ms: float = 0.0

    @property
    def is_first_token(self) -> bool:
        return bool(self.text) and self.elapsed_ms > 0


class LLMResponse(BaseModel):
    message: ChatMessage
    usage: TokenUsage = Field(default_factory=TokenUsage)
    finish_reason: FinishReason = FinishReason.STOP
    first_token_ms: float | None = None
    total_ms: float = 0.0
    model: str | None = None
    provider: str | None = None


# --------------------------------------------------------------------------------------
# Provider
# --------------------------------------------------------------------------------------


class LLMProvider(abc.ABC):
    """Contract every LLM backend implements."""

    #: Short unique key used in config, DB rows and metrics.
    name: str = "unnamed-llm"

    @abc.abstractmethod
    def info(self) -> ProviderInfo: ...

    @abc.abstractmethod
    async def generate(self, request: LLMRequest) -> LLMResponse:
        """Non-streaming completion. Used by post-call extraction and the eval harness."""

    @abc.abstractmethod
    def stream(self, request: LLMRequest) -> AsyncIterator[LLMChunk]:
        """Streaming completion.

        Implementations are async generators. They must stop promptly when the consumer stops
        iterating (barge-in) and must not buffer the whole response before yielding.
        """

    @abc.abstractmethod
    async def health(self) -> HealthReport:
        """Cheap liveness probe used by the provider-health dashboard and the router."""

    async def aclose(self) -> None:
        """Release HTTP clients / subprocesses. Optional."""
        return None

    # -- convenience -------------------------------------------------------------------

    async def generate_text(self, request: LLMRequest) -> str:
        response = await self.generate(request)
        return response.message.content

    async def generate_json(self, request: LLMRequest) -> dict[str, Any]:
        request = request.model_copy(update={"response_format": "json"})
        response = await self.generate(request)
        raw = response.message.content.strip()
        if raw.startswith("```"):
            raw = raw.split("```")[1]
            raw = raw[4:] if raw.lower().startswith("json") else raw
        try:
            return json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ValueError(f"model did not return valid JSON: {raw[:400]!r}") from exc
