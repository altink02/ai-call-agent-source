"""Incremental sentence segmentation for streaming speech synthesis.

A 1.7B CPU model generates roughly 7 tokens/s, so waiting for the full reply before the
first Piper call would add seconds of dead air. The pipeline feeds streamed LLM text
deltas into :class:`SentenceChunker` and synthesises each completed phrase while the
model is still writing the next one.

Rules that matter for spoken German/English/Albanian:

* only split at real sentence boundaries (``. ! ? …`` or a newline) followed by
  whitespace/end — never inside ``89.50`` or ``z.B.``;
* hard-split an over-long run-on at the last comma/space so one giant sentence cannot
  block speech forever;
* :meth:`flush` returns whatever is left when the model finishes.
"""

from __future__ import annotations

_ABBREVIATIONS = {
    "z.b",
    "z. b",
    "bzw",
    "usw",
    "u.a",
    "d.h",
    "ca",
    "ggf",
    "evtl",
    "inkl",
    "exkl",
    "bzgl",
    "abs",
    "tel",
    "nr",
    "str",
    "dr",
    "mr",
    "mrs",
    "ms",
    "st",
    "vgl",
    "sog",
    "max",
    "min",
    "mio",
    "mrd",
    "e.g",
    "i.e",
    "etc",
    "vs",
    "approx",
    "no",
}

_TERMINATORS = ".!?…"


class SentenceChunker:
    """Collects text deltas and returns speakable phrases in order."""

    def __init__(self, *, min_chars: int = 12, max_chars: int = 180) -> None:
        if min_chars < 1 or max_chars < min_chars:
            raise ValueError("max_chars must be >= min_chars >= 1")
        self.min_chars = min_chars
        self.max_chars = max_chars
        self._buffer = ""
        self._emitted_any = False

    @property
    def pending(self) -> str:
        return self._buffer

    def feed(self, delta: str) -> list[str]:
        if not delta:
            return []
        self._buffer += delta
        out: list[str] = []
        while True:
            # min_chars only guards the very first phrase of a reply; once speaking has
            # started, short complete sentences ("Ja!", "Gerne.") are split normally.
            minimum = self.min_chars if not self._emitted_any else 2
            cut = self._find_boundary(self._buffer, minimum)
            if cut is None:
                if len(self._buffer) >= self.max_chars:
                    cut = self._hard_cut(self._buffer, self.max_chars)
                else:
                    break
            phrase = self._buffer[:cut].strip()
            self._buffer = self._buffer[cut:]
            if phrase:
                out.append(phrase)
                self._emitted_any = True
        return out

    def flush(self) -> str | None:
        rest = self._buffer.strip()
        self._buffer = ""
        return rest or None

    # -- internals ---------------------------------------------------------------------

    def _find_boundary(self, text: str, minimum: int) -> int | None:
        """Index just after the earliest valid sentence end at/after ``minimum`` chars."""
        for i, ch in enumerate(text):
            if i + 1 < minimum:
                continue
            if ch == "\n":
                return i + 1
            if ch not in _TERMINATORS:
                continue
            # A terminator must be followed by whitespace or the end of the text.
            if i + 1 < len(text) and not text[i + 1].isspace():
                continue
            if ch == "." and self._is_abbreviation_or_decimal(text, i):
                continue
            # Include any closing quotes/brackets directly after the terminator.
            j = i + 1
            while j < len(text) and text[j] in "\"'»«”’)]":
                j += 1
            return j
        return None

    @staticmethod
    def _is_abbreviation_or_decimal(text: str, dot_index: int) -> bool:
        # "89.50" / "1.000" — a decimal/thousands separator, not a sentence end.
        if (
            dot_index > 0
            and text[dot_index - 1].isdigit()
            and dot_index + 1 < len(text)
            and text[dot_index + 1].isdigit()
        ):
            return True
        # Look back to the start of the token before the dot.
        start = dot_index
        while start > 0 and (text[start - 1].isalnum() or text[start - 1] == "."):
            start -= 1
        token = text[start:dot_index].lower().strip()
        if token in _ABBREVIATIONS:
            return True
        # Single-letter initials ("Dr. M." style) — avoid splitting after one letter.
        return len(token) == 1 and token.isalpha() and token not in {"a", "i"}

    @staticmethod
    def _hard_cut(text: str, max_chars: int) -> int:
        window = text[:max_chars]
        for sep in (",", ";", ":", " "):
            idx = window.rfind(sep)
            if idx > 0:
                return idx + 1
        return len(window)
