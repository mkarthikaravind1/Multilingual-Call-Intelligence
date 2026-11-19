from abc import ABC, abstractmethod
from dataclasses import dataclass

_DEFAULT_FALLBACK_LANGUAGE = "en"

@dataclass(frozen=True)
class TimedText:
    text: str
    start_time: float
    end_time: float

@dataclass
class ASRResult:
    transcript: str
    detected_language: str
    start_time: float
    end_time: float
    confidence: float | None = None
    transcript: str
    detected_language: str
    start_time: float
    end_time: float
    confidence: float | None = None
    timed_text: tuple[TimedText, ...] = ()

class NoSpeechDetected(Exception):
    """The audio held no speech to transcribe (e.g. silence at the end of a
    call). Not a failure: there is simply nothing to add."""


class UnsupportedLanguageHeard(Exception):
    """The ASR took the speech for a language this product does not handle,
    as short or noisy phone audio often is. The speech itself is still there:
    see transcribe_in_supported_language."""


class ASRProvider(ABC):
    # Whether transcribe() takes a language_hint. Providers without one are
    # only ever called with the audio.
    supports_language_hint: bool = False

    @abstractmethod
    def transcribe(self, audio: bytes, language_hint: str | None = None) -> ASRResult:
        """language_hint: the language the speech is known to be in (a
        SUPPORTED_LANGUAGES code), instead of detecting it from the audio."""
        raise NotImplementedError


def transcribe_in_supported_language(
    provider: ASRProvider,
    audio: bytes,
    language_hint: str | None = None,
    fallback_language: str | None = None,
) -> ASRResult:
    """Transcribe audio; speech taken for an unsupported language is heard
    again in fallback_language (English when none is known), so it is not lost."""
    try:
        if language_hint is None:
            return provider.transcribe(audio)
        return provider.transcribe(audio, language_hint=language_hint)
    except UnsupportedLanguageHeard:
        return provider.transcribe(
            audio, language_hint=fallback_language or _DEFAULT_FALLBACK_LANGUAGE
        )