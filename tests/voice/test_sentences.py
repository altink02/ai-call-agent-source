"""Sentence chunker: streaming TTS must start early without cutting inside numbers or abbreviations."""

from __future__ import annotations

from app.voice.sentences import SentenceChunker


def test_splits_complete_sentences_and_flushes_remainder() -> None:
    c = SentenceChunker(min_chars=8)
    assert c.feed("Guten Tag, hier ist Musterfirma. ") == ["Guten Tag, hier ist Musterfirma."]
    assert c.feed("Wie kann ich Ihnen helfen") == []
    assert c.flush() == "Wie kann ich Ihnen helfen"
    assert c.flush() is None


def test_streaming_deltas_across_sentence_boundary() -> None:
    c = SentenceChunker(min_chars=8)
    out: list[str] = []
    for delta in ["Guten ", "Tag. Ich ", "helfe Ihnen ", "gerne!"]:
        out.extend(c.feed(delta))
    out.extend(x for x in [c.flush()] if x)
    assert out == ["Guten Tag.", "Ich helfe Ihnen gerne!"]


def test_does_not_split_decimal_or_abbreviation() -> None:
    c = SentenceChunker(min_chars=5)
    assert c.feed("Die Dauerwelle kostet 89.50 Euro, z.B. mit Pflege.") == [
        "Die Dauerwelle kostet 89.50 Euro, z.B. mit Pflege."
    ]
    assert c.feed(" Der Termin ist am 12.03.2026 um 14.30 Uhr.") == [
        "Der Termin ist am 12.03.2026 um 14.30 Uhr."
    ]
    assert c.flush() is None


def test_question_and_exclamation_terminators() -> None:
    c = SentenceChunker(min_chars=5)
    assert c.feed("Sind Sie offen? Ja! Samstag bis 14 Uhr.") == [
        "Sind Sie offen?",
        "Ja!",
        "Samstag bis 14 Uhr.",
    ]
    assert c.flush() is None


def test_long_run_on_is_hard_split() -> None:
    c = SentenceChunker(min_chars=10, max_chars=40)
    phrases = c.feed("Dies ist ein sehr langer Satz ohne Punkt der einfach nicht enden will und weiter")
    assert len(phrases) >= 2
    assert all(len(p) <= 41 for p in phrases)
    rest = c.flush()
    if rest:
        phrases.append(rest)
    assert " ".join(phrases).replace(" ", "") == (
        "DiesisteinsehrlangerSatzohnePunktdereinfachnichtendenwillundweiter"
    )
