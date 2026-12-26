"""Decode owner-uploaded recordings for the local audio simulation (V2 §7).

Software-only: WAV in, PCM16 mono @16 kHz out — the exact format the STT
adapter consumes. No external services, no new dependencies (stdlib ``wave``
plus a plain linear resampler). Bounds are enforced here so a mislabelled
file can never turn into an unbounded job: 5 MB, 60 seconds.
"""

from __future__ import annotations

import io
import wave
from array import array
from typing import Any

MAX_UPLOAD_BYTES = 5 * 1024 * 1024
MAX_DURATION_S = 60
TARGET_RATE = 16000


class AudioUploadError(Exception):
    """Validation failure with a stable code for the API response."""

    def __init__(self, code: str, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


def _to_pcm16_mono(frames: bytes, *, channels: int, sampwidth: int, rate: int) -> array:
    if sampwidth == 2:
        samples = array("h")
        samples.frombytes(frames)
    elif sampwidth == 1:
        # 8-bit WAV is unsigned; shift to signed 16-bit.
        samples = array("h", ((b - 128) << 8 for b in frames))
    else:  # pragma: no cover — guarded by the caller
        raise AudioUploadError(
            "unsupported_format",
            f"{sampwidth * 8}-bit WAV is not supported; use 8- or 16-bit PCM.",
            status=415,
        )
    if channels == 2:
        if len(samples) < 2:
            samples = array("h")
        else:
            samples = array(
                "h",
                (
                    (samples[i] + samples[i + 1]) // 2
                    for i in range(0, len(samples) - 1, 2)
                ),
            )
    elif channels != 1:
        raise AudioUploadError(
            "unsupported_format",
            f"{channels}-channel audio is not supported; use mono or stereo.",
            status=415,
        )
    if rate == TARGET_RATE:
        return samples
    return _resample_linear(samples, rate, TARGET_RATE)


def _resample_linear(samples: array, src_rate: int, dst_rate: int) -> array:
    if src_rate <= 0 or not samples:
        return samples
    out_len = int(len(samples) * dst_rate / src_rate)
    if out_len <= 0:
        return array("h")
    out = array("h", bytes(2 * out_len))
    step = src_rate / dst_rate
    last = len(samples) - 1
    for i in range(out_len):
        pos = i * step
        left = int(pos)
        if left >= last:
            out[i] = samples[last]
            continue
        frac = pos - left
        out[i] = int(samples[left] * (1.0 - frac) + samples[left + 1] * frac)
    return out


def decode_upload(data: bytes) -> tuple[bytes, dict[str, Any]]:
    """Validate + decode an uploaded recording.

    Returns ``(pcm16_mono_16k, info)`` where ``info`` carries the measured
    duration and format facts for the saved result. Raises
    :class:`AudioUploadError` for anything out of bounds — never truncates
    silently, never guesses a format.
    """
    if not data:
        raise AudioUploadError("empty_file", "The uploaded file is empty.")
    if len(data) > MAX_UPLOAD_BYTES:
        raise AudioUploadError(
            "too_large",
            f"File is larger than {MAX_UPLOAD_BYTES // (1024 * 1024)} MB.",
            status=413,
        )
    try:
        with wave.open(io.BytesIO(data), "rb") as wav:
            channels = wav.getnchannels()
            sampwidth = wav.getsampwidth()
            rate = wav.getframerate()
            frame_count = wav.getnframes()
            frames = wav.readframes(frame_count)
    except wave.Error as exc:
        raise AudioUploadError(
            "unsupported_format",
            "Only uncompressed WAV audio (PCM) is supported by the local pipeline.",
            status=415,
        ) from exc
    except (EOFError, ValueError) as exc:
        raise AudioUploadError(
            "unsupported_format", "The file could not be read as WAV audio.", status=415
        ) from exc

    if rate <= 0:
        raise AudioUploadError("unsupported_format", "Invalid sample rate.", status=415)
    if sampwidth not in (1, 2):
        raise AudioUploadError(
            "unsupported_format",
            f"{sampwidth * 8}-bit WAV is not supported; use 8- or 16-bit PCM.",
            status=415,
        )
    if channels not in (1, 2):
        raise AudioUploadError(
            "unsupported_format",
            f"{channels}-channel audio is not supported; use mono or stereo.",
            status=415,
        )

    duration_ms = int(frame_count / rate * 1000)
    if duration_ms > MAX_DURATION_S * 1000:
        raise AudioUploadError(
            "too_long",
            f"Recording is longer than {MAX_DURATION_S} seconds — "
            "audio simulations are bounded to keep the local stack responsive.",
            status=413,
        )

    samples = _to_pcm16_mono(frames, channels=channels, sampwidth=sampwidth, rate=rate)
    pcm = samples.tobytes()
    if not pcm:
        raise AudioUploadError("empty_file", "The recording contains no audio frames.")
    return pcm, {
        "duration_ms": int(len(samples) / TARGET_RATE * 1000),
        "source_sample_rate": rate,
        "source_channels": channels,
        "source_bits": sampwidth * 8,
        "decoded_sample_rate": TARGET_RATE,
    }


def pcm_to_wav(pcm: bytes, sample_rate: int) -> bytes:
    """Wrap raw PCM16 mono into a standard WAV container for preview/playback."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(sample_rate or TARGET_RATE)
        wav.writeframes(pcm)
    return buf.getvalue()
