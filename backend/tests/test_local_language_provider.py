"""LANGUAGE_PROVIDER=local: a line's language from its script."""

import pytest

from app.ai.language.local_provider import LocalLanguageError, ScriptLanguageProvider


def _lang(text: str) -> list[str]:
    return [span.language for span in ScriptLanguageProvider().identify(text).languages]


@pytest.mark.parametrize("text, expected", [
    ("வண்டி brake சரியா work ஆகல sir", ["ta"]),
    ("నా బండి service ఎప్పుడు అవుతుంది", ["te"]),
    ("ನನ್ನ ಗಾಡಿ ready ಆಗಿದೆಯಾ", ["kn"]),
    ("എന്റെ car-ന്റെ service കഴിഞ്ഞോ", ["ml"]),
    ("Thank you, please go ahead.", ["en"]),
    ("Hello sir, how may I help?", ["en"]),
    # Mostly English words but some Telugu/Tamil: the Indian language, as the
    # speech server decides.
    ("Okay sir thank you very much ரொம்ப", ["ta"]),
    ("నమస్కారం Sir Apex Honda Service Center నుంచి మాట్లాడుతున్నాను How may I assist you?", ["te"]),
    ("TN 99 CD 5678", ["en"]),
])
def test_language_from_script(text, expected):
    assert _lang(text) == expected


def test_digits_only_leaves_the_choice_to_the_caller():
    assert _lang("5678 ₹9,500 !") == []


def test_empty_text_is_refused():
    with pytest.raises(LocalLanguageError):
        ScriptLanguageProvider().identify("   ")
