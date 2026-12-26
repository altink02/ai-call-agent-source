"""OpenAI-compatible adapters.

One implementation covers a surprising amount of ground because almost every local server speaks
the OpenAI HTTP dialect:

* **LLM** — llama.cpp server, Ollama (`/v1`), vLLM, SGLang, DeepSeek, OpenAI, Mistral, Groq,
  LM Studio, and any custom endpoint.
* **STT** — `/v1/audio/transcriptions` (OpenAI, faster-whisper-server, whisper.cpp server, Speaches).
* **TTS** — `/v1/audio/speech` (OpenAI, Kokoro-FastAPI, openedai-speech).
* **Embeddings** — `/v1/embeddings` (Ollama, vLLM, TEI, OpenAI).

Implemented with ``httpx`` directly rather than the vendor SDK: fewer dependencies, full control
over streaming and cancellation, and it works with servers that are only *mostly* compatible.
"""

from __future__ import annotations

import json
import time
from collections.abc import AsyncIterator
from typing import Any

import httpx

from ..embedding import EmbeddingProvider, EmbeddingResult
from ..errors import (
    ProviderAuthError,
    ProviderBadRequest,
    ProviderCancelled,
    ProviderRateLimited,
    ProviderTimeout,
    ProviderUnavailable,
)
from ..llm import (
    ChatMessage,
    ChatRole,
    FinishReason,
    LLMChunk,
    LLMProvider,
    LLMRequest,
    LLMResponse,
    TokenUsage,
    ToolCall,
)
from ..stt import STTProvider, TranscriptionResult, TranscriptionSegment
from ..tts import AudioChunk, SynthesisRequest, TTSProvider, Voice
from ..types import (
    CostModel,
    DeploymentMode,
    HealthReport,
    HealthState,
    LicenseInfo,
    LicenseRisk,
    Modality,
    ProviderCapabilities,
    ProviderInfo,
)


def _role(role: ChatRole) -> str:
    # OpenAI has no "developer" role on most compatible servers; fold it into "system".
    return "system" if role in (ChatRole.DEVELOPER, ChatRole.SYSTEM) else role.value


def _serialise_message(message: ChatMessage) -> dict[str, Any]:
    payload: dict[str, Any] = {"role": _role(message.role), "content": message.content}
    if message.tool_calls:
        payload["tool_calls"] = [
            {
                "id": call.id,
                "type": "function",
                "function": {
                    "name": call.name,
                    "arguments": call.raw_arguments or json.dumps(call.arguments),
                },
            }
            for call in message.tool_calls
        ]
    if message.tool_call_id:
        payload["tool_call_id"] = message.tool_call_id
    if message.name:
        payload["name"] = message.name
    return payload


class _BaseHTTP:
    """Shared HTTP plumbing: base URL, auth header, timeouts, error mapping."""

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str | None = None,
        default_model: str | None = None,
        timeout_s: float = 20.0,
        provider_name: str = "openai_compatible",
        license_info: LicenseInfo | None = None,
        deployment: DeploymentMode = DeploymentMode.LOCAL,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.default_model = default_model
        self.timeout_s = timeout_s
        self.provider_name = provider_name
        self.license_info = license_info or LicenseInfo(
            code_license="MIT",
            weights_license="MIT",
            commercial_allowed=True,
            risk=LicenseRisk.LOW,
            notes="Adapter code only; the licence of the served model is configured separately.",
        )
        self.deployment = deployment
        self._client: httpx.AsyncClient | None = None

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    async def client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(
                base_url=self.base_url,
                headers=self._headers(),
                timeout=httpx.Timeout(self.timeout_s, connect=5.0),
            )
        return self._client

    async def aclose(self) -> None:
        if self._client is not None and not self._client.is_closed:
            await self._client.aclose()
        self._client = None

    def _effective_timeout(self, request_timeout_s: float | None) -> float:
        """The provider's configured timeout is a floor, never overridden by the request default.

        ``LLMRequest.timeout_s`` defaults to 20 s, which is far too short for a CPU-only
        llama.cpp server prefilling a ~1,700-token agent prompt (~25-30 s). Using the request
        value directly silently cut the call off and fell back to the scripted LLM even though
        the operator had configured a longer timeout on the provider row.
        """
        return max(request_timeout_s or 0.0, self.timeout_s)

    def _map_error(self, exc: Exception, *, timeout_s: float | None = None) -> Exception:
        if isinstance(exc, httpx.TimeoutException):
            return ProviderTimeout(
                f"timeout after {timeout_s if timeout_s is not None else self.timeout_s}s",
                provider=self.provider_name,
            )
        if isinstance(exc, httpx.ConnectError):
            return ProviderUnavailable(
                f"cannot reach {self.base_url} — is the server running?",
                provider=self.provider_name,
            )
        if isinstance(exc, httpx.HTTPStatusError):
            status = exc.response.status_code
            body = exc.response.text[:500]
            if status in (401, 403):
                return ProviderAuthError(
                    f"authentication failed ({status}): {body}", provider=self.provider_name
                )
            if status == 429:
                return ProviderRateLimited("rate limited", provider=self.provider_name)
            if status >= 500:
                return ProviderUnavailable(
                    f"server error {status}: {body}", provider=self.provider_name
                )
            return ProviderBadRequest(f"bad request {status}: {body}", provider=self.provider_name)
        return ProviderUnavailable(str(exc), provider=self.provider_name)

    async def _ping(self, path: str) -> HealthReport:
        started = time.perf_counter()
        try:
            client = await self.client()
            response = await client.get(path)
            latency = (time.perf_counter() - started) * 1000
            if response.status_code < 500:
                return HealthReport(
                    state=HealthState.HEALTHY,
                    latency_ms=round(latency, 1),
                    detail=f"HTTP {response.status_code}",
                )
            return HealthReport(
                state=HealthState.DEGRADED,
                latency_ms=round(latency, 1),
                detail=f"HTTP {response.status_code}",
            )
        except Exception as exc:
            return HealthReport(state=HealthState.DOWN, detail=f"{type(exc).__name__}: {exc}")


# --------------------------------------------------------------------------------------
# LLM
# --------------------------------------------------------------------------------------


class OpenAICompatibleLLM(_BaseHTTP, LLMProvider):
    """Streaming chat completion against any OpenAI-compatible endpoint."""

    name = "openai_compatible"

    def __init__(self, **kwargs: Any) -> None:
        provider_name = kwargs.pop("provider_name", "openai_compatible")
        super().__init__(provider_name=provider_name, **kwargs)
        self.name = provider_name

    def info(self) -> ProviderInfo:
        return ProviderInfo(
            name=self.name,
            kind=__import__("provider_sdk.types", fromlist=["ProviderKind"]).ProviderKind.LLM,
            deployment=self.deployment,
            license=self.license_info,
            capabilities=ProviderCapabilities(
                streaming=True,
                tool_calling=True,
                json_mode=True,
                structured_output=True,
                cancellation=True,
                languages=["de", "sq", "en", "it", "fr", "tr"],
                input_modalities=[Modality.TEXT],
                output_modalities=[Modality.TEXT],
            ),
            min_ram_gb=0.0,
            description=f"OpenAI-compatible LLM endpoint at {self.base_url}",
        )

    def _payload(self, request: LLMRequest, *, stream: bool) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": request.model or self.default_model or "default",
            "messages": [_serialise_message(m) for m in request.messages],
            "temperature": request.temperature,
            "top_p": request.top_p,
            "max_tokens": request.max_tokens,
            "stream": stream,
        }
        if request.stop:
            payload["stop"] = request.stop
        if request.tools:
            payload["tools"] = [t.to_openai() for t in request.tools]
            payload["tool_choice"] = request.tool_choice
        if request.response_format == "json":
            payload["response_format"] = {"type": "json_object"}
        if stream:
            # Ask for usage on the final chunk where the server supports it.
            payload["stream_options"] = {"include_usage": True}
        return payload

    async def generate(self, request: LLMRequest) -> LLMResponse:
        started = time.perf_counter()
        client = await self.client()
        timeout_s = self._effective_timeout(request.timeout_s)
        try:
            response = await client.post(
                "/chat/completions",
                json=self._payload(request, stream=False),
                timeout=timeout_s,
            )
            response.raise_for_status()
        except Exception as exc:
            raise self._map_error(exc, timeout_s=timeout_s) from exc

        body = response.json()
        choice = (body.get("choices") or [{}])[0]
        message = choice.get("message") or {}
        usage = body.get("usage") or {}

        tool_calls: list[ToolCall] = []
        for raw in message.get("tool_calls") or []:
            fn = raw.get("function") or {}
            arguments_raw = fn.get("arguments") or "{}"
            try:
                parsed = json.loads(arguments_raw)
            except json.JSONDecodeError:
                parsed = {}
            tool_calls.append(
                ToolCall(
                    id=raw.get("id") or f"call_{len(tool_calls)}",
                    name=fn.get("name") or "",
                    arguments=parsed if isinstance(parsed, dict) else {},
                    raw_arguments=arguments_raw,
                )
            )

        finish = {
            "stop": FinishReason.STOP,
            "length": FinishReason.LENGTH,
            "tool_calls": FinishReason.TOOL_CALLS,
        }.get(choice.get("finish_reason") or "stop", FinishReason.STOP)

        return LLMResponse(
            message=ChatMessage(
                role=ChatRole.ASSISTANT,
                content=message.get("content") or "",
                tool_calls=tool_calls,
            ),
            usage=TokenUsage(
                prompt_tokens=usage.get("prompt_tokens", 0),
                completion_tokens=usage.get("completion_tokens", 0),
                total_tokens=usage.get("total_tokens", 0),
            ),
            finish_reason=finish,
            total_ms=round((time.perf_counter() - started) * 1000, 2),
            model=body.get("model"),
            provider=self.name,
        )

    async def stream(self, request: LLMRequest) -> AsyncIterator[LLMChunk]:
        started = time.perf_counter()
        client = await self.client()
        timeout_s = self._effective_timeout(request.timeout_s)
        tool_buffer: dict[int, dict[str, Any]] = {}
        first_token_ms: float | None = None
        yielded_tool_calls = False
        last_finish_reason: str | None = None

        try:
            async with client.stream(
                "POST",
                "/chat/completions",
                json=self._payload(request, stream=True),
                timeout=timeout_s,
            ) as response:
                if response.status_code >= 400:
                    body = (await response.aread()).decode("utf-8", "replace")[:500]
                    response.raise_for_status() if response.status_code < 500 else None
                    raise ProviderBadRequest(
                        f"HTTP {response.status_code}: {body}", provider=self.name
                    )

                async for line in response.aiter_lines():
                    if not line or not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        break
                    try:
                        chunk = json.loads(data)
                    except json.JSONDecodeError:
                        continue

                    elapsed = round((time.perf_counter() - started) * 1000, 2)
                    usage = chunk.get("usage")
                    choices = chunk.get("choices") or []

                    if not choices:
                        if usage:
                            yield LLMChunk(
                                usage=TokenUsage(
                                    prompt_tokens=usage.get("prompt_tokens", 0),
                                    completion_tokens=usage.get("completion_tokens", 0),
                                    total_tokens=usage.get("total_tokens", 0),
                                ),
                                elapsed_ms=elapsed,
                            )
                        continue

                    choice = choices[0]
                    delta = choice.get("delta") or {}
                    text = delta.get("content") or ""

                    for raw in delta.get("tool_calls") or []:
                        index = raw.get("index", 0)
                        slot = tool_buffer.setdefault(
                            index, {"id": "", "name": "", "arguments": ""}
                        )
                        if raw.get("id"):
                            slot["id"] = raw["id"]
                        fn = raw.get("function") or {}
                        if fn.get("name"):
                            slot["name"] += fn["name"]
                        if fn.get("arguments"):
                            slot["arguments"] += fn["arguments"]

                    finish_reason = choice.get("finish_reason")
                    if finish_reason:
                        last_finish_reason = finish_reason
                    if text and first_token_ms is None:
                        first_token_ms = elapsed

                    if text or finish_reason or usage:
                        yield LLMChunk(
                            text=text,
                            finish_reason=(
                                {
                                    "stop": FinishReason.STOP,
                                    "length": FinishReason.LENGTH,
                                    "tool_calls": FinishReason.TOOL_CALLS,
                                }.get(finish_reason)
                                if finish_reason
                                else None
                            ),
                            usage=(
                                TokenUsage(
                                    prompt_tokens=usage.get("prompt_tokens", 0),
                                    completion_tokens=usage.get("completion_tokens", 0),
                                    total_tokens=usage.get("total_tokens", 0),
                                )
                                if usage
                                else None
                            ),
                            elapsed_ms=elapsed,
                        )

                    if finish_reason == "tool_calls":
                        yielded_tool_calls = True
                        for index in sorted(tool_buffer):
                            slot = tool_buffer[index]
                            arguments_raw = slot["arguments"] or "{}"
                            try:
                                parsed = json.loads(arguments_raw)
                            except json.JSONDecodeError:
                                parsed = {}
                            yield LLMChunk(
                                tool_call_delta=ToolCall(
                                    id=slot["id"] or f"call_{index}",
                                    name=slot["name"],
                                    arguments=parsed if isinstance(parsed, dict) else {},
                                    raw_arguments=arguments_raw,
                                ),
                                elapsed_ms=round((time.perf_counter() - started) * 1000, 2),
                            )

                # V2.3 B2: some compatible servers end the stream without an
                # explicit "tool_calls" finish (usage-only final chunk, then
                # [DONE]).  Their buffered calls used to be silently lost —
                # the model appeared to ignore the tool API entirely.  Yield
                # complete buffered calls once, unless generation was cut
                # off by length (partial arguments are never executed).
                if not yielded_tool_calls and tool_buffer and last_finish_reason != "length":
                    for index in sorted(tool_buffer):
                        slot = tool_buffer[index]
                        arguments_raw = slot["arguments"] or "{}"
                        try:
                            parsed = json.loads(arguments_raw)
                        except json.JSONDecodeError:
                            continue  # incomplete JSON without a tool_calls finish: drop
                        if not isinstance(parsed, dict):
                            continue
                        yield LLMChunk(
                            tool_call_delta=ToolCall(
                                id=slot["id"] or f"call_{index}",
                                name=slot["name"],
                                arguments=parsed,
                                raw_arguments=arguments_raw,
                            ),
                            elapsed_ms=round((time.perf_counter() - started) * 1000, 2),
                        )
        except ProviderCancelled:
            raise
        except Exception as exc:
            raise self._map_error(exc, timeout_s=timeout_s) from exc

    async def health(self) -> HealthReport:
        return await self._ping("/models")


# --------------------------------------------------------------------------------------
# STT
# --------------------------------------------------------------------------------------


class OpenAICompatibleSTT(_BaseHTTP, STTProvider):
    """Chunked transcription via ``/v1/audio/transcriptions``."""

    name = "openai_compatible_stt"

    def __init__(self, **kwargs: Any) -> None:
        provider_name = kwargs.pop("provider_name", "openai_compatible_stt")
        super().__init__(provider_name=provider_name, **kwargs)
        self.name = provider_name

    def info(self) -> ProviderInfo:
        from ..types import ProviderKind

        return ProviderInfo(
            name=self.name,
            kind=ProviderKind.STT,
            deployment=self.deployment,
            license=self.license_info,
            capabilities=ProviderCapabilities(
                streaming=False,
                languages=["de", "sq", "en", "it", "fr", "tr", "sr"],
                sample_rates=[8000, 16000, 24000, 48000],
                input_modalities=[Modality.AUDIO],
                output_modalities=[Modality.TEXT],
            ),
            description=f"OpenAI-compatible STT endpoint at {self.base_url}",
        )

    async def transcribe_segment(
        self,
        audio: bytes,
        *,
        sample_rate: int = 16000,
        language: str | None = None,
        hotwords: list[str] | None = None,
        prompt: str | None = None,
    ) -> TranscriptionResult:
        started = time.perf_counter()
        client = await self.client()
        files = {"file": ("audio.wav", _pcm_to_wav(audio, sample_rate), "audio/wav")}
        data: dict[str, str] = {
            "model": self.default_model or "whisper-1",
            "response_format": "verbose_json",
        }
        if language:
            data["language"] = language
        if prompt or hotwords:
            data["prompt"] = prompt or ", ".join(hotwords or [])

        try:
            response = await client.post("/audio/transcriptions", files=files, data=data)
            response.raise_for_status()
        except Exception as exc:
            raise self._map_error(exc) from exc

        body = response.json()
        segments = [
            TranscriptionSegment(
                text=(s.get("text") or "").strip(),
                start_ms=int(float(s.get("start", 0)) * 1000),
                end_ms=int(float(s.get("end", 0)) * 1000),
            )
            for s in body.get("segments") or []
        ]
        return TranscriptionResult(
            text=(body.get("text") or "").strip(),
            language=body.get("language"),
            segments=segments,
            duration_ms=int((time.perf_counter() - started) * 1000),
            latency_ms=round((time.perf_counter() - started) * 1000, 2),
            provider=self.name,
            model=self.default_model,
        )

    async def health(self) -> HealthReport:
        return await self._ping("/models")


# --------------------------------------------------------------------------------------
# TTS
# --------------------------------------------------------------------------------------


class OpenAICompatibleTTS(_BaseHTTP, TTSProvider):
    """Streaming-capable speech synthesis via ``/v1/audio/speech``."""

    name = "openai_compatible_tts"

    def __init__(self, *, voices: list[Voice] | None = None, **kwargs: Any) -> None:
        provider_name = kwargs.pop("provider_name", "openai_compatible_tts")
        super().__init__(provider_name=provider_name, **kwargs)
        self.name = provider_name
        self._voices = voices or []

    def info(self) -> ProviderInfo:
        from ..types import ProviderKind

        return ProviderInfo(
            name=self.name,
            kind=ProviderKind.TTS,
            deployment=self.deployment,
            license=self.license_info,
            capabilities=ProviderCapabilities(
                streaming=True,
                languages=["de", "sq", "en"],
                sample_rates=[8000, 16000, 24000],
                output_modalities=[Modality.AUDIO],
                supports_speed=True,
            ),
            description=f"OpenAI-compatible TTS endpoint at {self.base_url}",
        )

    async def list_voices(self, language: str | None = None) -> list[Voice]:
        if language:
            return [v for v in self._voices if v.language == language]
        return list(self._voices)

    async def synthesize_stream(self, request: SynthesisRequest) -> AsyncIterator[AudioChunk]:
        started = time.perf_counter()
        client = await self.client()
        payload = {
            "model": self.default_model or "tts-1",
            "input": request.text,
            "voice": request.voice_id,
            "response_format": "pcm",
            "speed": request.speed,
        }
        try:
            async with client.stream(
                "POST", "/audio/speech", json=payload, timeout=request.timeout_s
            ) as response:
                response.raise_for_status()
                # Emit in ~100 ms slices so TTS playback can start immediately.
                chunk_bytes = max(1, request.sample_rate // 10) * 2
                buffer = bytearray()
                async for data in response.aiter_bytes():
                    buffer.extend(data)
                    while len(buffer) >= chunk_bytes:
                        yield AudioChunk(
                            data=bytes(buffer[:chunk_bytes]),
                            sample_rate=request.sample_rate,
                            elapsed_ms=round((time.perf_counter() - started) * 1000, 2),
                        )
                        del buffer[:chunk_bytes]
                if buffer:
                    yield AudioChunk(
                        data=bytes(buffer),
                        sample_rate=request.sample_rate,
                        elapsed_ms=round((time.perf_counter() - started) * 1000, 2),
                        is_final=True,
                    )
        except Exception as exc:
            raise self._map_error(exc) from exc

    async def health(self) -> HealthReport:
        return await self._ping("/models")


# --------------------------------------------------------------------------------------
# Embeddings
# --------------------------------------------------------------------------------------


class OpenAICompatibleEmbedding(_BaseHTTP, EmbeddingProvider):
    name = "openai_compatible_embedding"

    def __init__(self, *, dimensions: int = 1024, **kwargs: Any) -> None:
        provider_name = kwargs.pop("provider_name", "openai_compatible_embedding")
        super().__init__(provider_name=provider_name, **kwargs)
        self.name = provider_name
        self.dimensions = dimensions

    def info(self) -> ProviderInfo:
        from ..types import ProviderKind

        return ProviderInfo(
            name=self.name,
            kind=ProviderKind.EMBEDDING,
            deployment=self.deployment,
            license=self.license_info,
            capabilities=ProviderCapabilities(
                languages=["de", "sq", "en", "it", "fr", "tr"],
                output_modalities=[Modality.TEXT],
            ),
            description=f"OpenAI-compatible embedding endpoint at {self.base_url}",
        )

    async def embed(self, texts: list[str], *, kind: str = "document") -> EmbeddingResult:
        started = time.perf_counter()
        client = await self.client()
        payload = {"model": self.default_model or "default", "input": texts}
        try:
            response = await client.post("/embeddings", json=payload)
            response.raise_for_status()
        except Exception as exc:
            raise self._map_error(exc) from exc

        body = response.json()
        vectors = [item.get("embedding", []) for item in body.get("data") or []]
        usage = body.get("usage") or {}
        return EmbeddingResult(
            vectors=vectors,
            model=body.get("model"),
            dimensions=len(vectors[0]) if vectors else self.dimensions,
            usage_tokens=usage.get("total_tokens", 0),
            latency_ms=round((time.perf_counter() - started) * 1000, 2),
        )

    async def health(self) -> HealthReport:
        return await self._ping("/models")


# --------------------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------------------


def _pcm_to_wav(pcm: bytes, sample_rate: int, channels: int = 1) -> bytes:
    """Wrap raw PCM16LE in a minimal WAV container (STT endpoints expect a file)."""
    import struct

    byte_rate = sample_rate * channels * 2
    header = b"RIFF" + struct.pack("<I", 36 + len(pcm)) + b"WAVE"
    header += b"fmt " + struct.pack(
        "<IHHIIHH", 16, 1, channels, sample_rate, byte_rate, channels * 2, 16
    )
    header += b"data" + struct.pack("<I", len(pcm))
    return header + pcm


#: Cost models so the dashboard can show external spend separately from local compute (spec §42).
EXTERNAL_COST_MODELS: dict[str, CostModel] = {
    "deepseek": CostModel(unit="token", price_per_unit_usd=0.0000003),
    "openai": CostModel(unit="token", price_per_unit_usd=0.0000025),
    "anthropic": CostModel(unit="token", price_per_unit_usd=0.000003),
    "mistral": CostModel(unit="token", price_per_unit_usd=0.0000002),
}

#: Rough local compute cost so local inference is not reported as literally "free" (spec §42).
LOCAL_COMPUTE_COST = CostModel(unit="second", local_compute_seconds_per_unit=1.0)
