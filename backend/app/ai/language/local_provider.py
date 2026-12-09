"""LANGUAGE_PROVIDER=local: a line's language from the letters it is written in.

With ASR_PROVIDER=local the transcript is in each language's own script, and
English words are in Latin letters (Flex "mixed" mode, like Sarvam codemix).
So the script tells the language without any API or model:

- no word in an Indian script -> English (the same rule as the speech
  server's default ENGLISH_SHARE=1.0, so both name the same language);
- otherwise the Indian script with the most letters, even when most words
  are English, the way Sarvam's text-LID answers for code-mixed lines.

Like the Sarvam provider it answers with one language. Romanised Indian
speech written in Latin letters ("enna problem sir") is reported as English;
the ASR's own language is used by the caller when a line has no letters.
"""

from __future__ import annotations

from app.ai.language.provider import (
    LanguageIdentificationProvider,
    LanguageIdentificationResult,
    LanguageSpan,
)

_BLOCKS = {
    "ta": (0x0B80, 0x0BFF),
    "te": (0x0C00, 0x0C7F),
    "kn": (0x0C80, 0x0CFF),
    "ml": (0x0D00, 0x0D7F),
}

# A line with at least this share of words in Latin letters is English
# (1.0: only lines with no Indian-script word; see the module docstring).
ENGLISH_SHARE = 1.0


class LocalLanguageError(Exception):
    pass


class ScriptLanguageProvider(LanguageIdentificationProvider):
    def identify(self, text: str) -> LanguageIdentificationResult:
        if not text or not text.strip():
            raise LocalLanguageError("text must not be empty.")
        counts = dict.fromkeys(_BLOCKS, 0)
        words = latin_words = 0
        for word in text.split():
            indic_letters = 0
            has_latin = False
            for ch in word:
                lang = _script(ch)
                if lang == "latin":
                    has_latin = True
                elif lang:
                    counts[lang] += 1
                    indic_letters += 1
            if indic_letters or has_latin:
                words += 1
                latin_words += not indic_letters
        if not words:
            # Digits or punctuation only: the caller keeps the ASR's language.
            return LanguageIdentificationResult(languages=[])
        if latin_words / words >= ENGLISH_SHARE:
            return LanguageIdentificationResult(languages=[LanguageSpan(language="en")])
        best = max(counts, key=counts.get)
        return LanguageIdentificationResult(languages=[LanguageSpan(language=best)])


def _script(ch: str) -> str | None:
    if ("a" <= ch <= "z") or ("A" <= ch <= "Z"):
        return "latin"
    cp = ord(ch)
    for lang, (lo, hi) in _BLOCKS.items():
        if lo <= cp <= hi:
            return lang
    return None
