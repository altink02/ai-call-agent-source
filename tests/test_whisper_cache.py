"""Shared Whisper model cache.

Regression: every provider-router build created a new FasterWhisperSTT and
loaded another copy of the weights; on a memory-constrained machine two live
instances failed with "bad allocation". All instances with the same model key
must share one loaded WhisperModel.
"""

from __future__ import annotations

import sys
import types
from typing import Any

from provider_sdk.builtin import local_models


def test_whisper_model_is_loaded_once_per_key(monkeypatch: Any) -> None:
    calls: list[tuple[str, str, str]] = []

    class FakeWhisperModel:
        def __init__(self, model_size: str, device: str, compute_type: str, download_root: str | None = None) -> None:
            calls.append((model_size, device, compute_type))

    fake = types.SimpleNamespace(WhisperModel=FakeWhisperModel)
    monkeypatch.setitem(sys.modules, "faster_whisper", fake)
    local_models.reset_whisper_cache_for_tests()
    try:
        a = local_models.FasterWhisperSTT(model_size="small", device="cpu", compute_type="int8")
        b = local_models.FasterWhisperSTT(model_size="small", device="cpu", compute_type="int8")
        assert a._ensure_model() is b._ensure_model()
        assert len(calls) == 1
        c = local_models.FasterWhisperSTT(model_size="base", device="cpu", compute_type="int8")
        assert c._ensure_model() is not a._ensure_model()
        assert len(calls) == 2
    finally:
        local_models.reset_whisper_cache_for_tests()
