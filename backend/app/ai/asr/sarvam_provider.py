import io
import math
import logging
import wave
import time
from collections.abc import Callable
from typing import Any
import httpx
from app.ai.asr.provider import ASRProvider, ASRResult
from app.core.config import Settings, get_settings
from app.core.constants import SUPPORTED_LANGUAGES
from app.ai.asr.provider import (
    ASRProvider,
    ASRResult,
    NoSpeechDetected,
    TimedText,
    UnsupportedLanguageHeard,
)
import re

_ENDPOINT_PATH = "/speech-to-text"
_UNCONFIGURED = "not_configured"
_SENTENCE_BOUNDARY = re.compile(r"(?<=[.?!।])\s+")
# Failures worth one more try: Sarvam was busy or briefly unreachable.
_RETRY_STATUSES = frozenset({429, 500, 502, 503, 504})
_MAX_RETRY_ATTEMPTS = 3
_MAX_RETRY_DELAY_SECONDS = 10.0

logger = logging.getLogger(__name__)

class SarvamASRError(Exception):
    pass


class _RetryableSarvamError(SarvamASRError):
    """A failure that may pass if the same request is sent again."""


class SarvamNoSpeechError(SarvamASRError, NoSpeechDetected):
    """Sarvam heard no speech in the audio."""


class SarvamUnsupportedLanguageError(SarvamASRError, UnsupportedLanguageHeard):
    """Sarvam took the speech for a language this product does not handle."""

class SarvamASRProvider(ASRProvider):
    supports_language_hint = True

    def __init__(
        self,
        settings: Settings | None = None,
        client: httpx.Client | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        settings = settings or get_settings()
        api_key = settings.sarvam_api_key.strip()
        base_url = settings.sarvam_base_url.strip().rstrip("/")
        model = settings.sarvam_stt_model.strip()

        if not api_key or api_key == _UNCONFIGURED:
            raise SarvamASRError("Sarvam API key is not configured.")
        if not base_url or not model:
            raise SarvamASRError("Sarvam base URL and model must be configured.")

        self._api_key = api_key
        self._url = f"{base_url}{_ENDPOINT_PATH}"
        self._model = model
        self._mode = (settings.sarvam_stt_mode or "").strip() or None
        self._audio_codec = (settings.sarvam_input_audio_codec or "").strip() or None
        self._client = client or httpx.Client(timeout=settings.sarvam_timeout_seconds)
        self._retry_attempts = min(max(int(settings.sarvam_retry_attempts or 0), 0), _MAX_RETRY_ATTEMPTS)
        self._retry_delay = min(
            max(float(settings.sarvam_retry_delay_seconds or 0.0), 0.0), _MAX_RETRY_DELAY_SECONDS
        )
        self._sleep = sleep

    def transcribe(self, audio: bytes, language_hint: str | None = None) -> ASRResult:
        if not audio:
            raise SarvamASRError("audio must not be empty.")
        if language_hint is not None and language_hint not in SUPPORTED_LANGUAGES:
            raise SarvamASRError(f"Unsupported language hint {language_hint!r}.")
        return self._to_result(
            self._post(audio, language_hint), language_hint, _wav_seconds(audio)
        )

    def _post(self, audio: bytes, language_hint: str | None = None) -> Any:
        attempt = 0
        while True:
            try:
                return self._post_once(audio, language_hint)
            except _RetryableSarvamError as exc:
                if attempt >= self._retry_attempts:
                    raise
                attempt += 1
                logger.warning(
                    "%s Sending it again (%d of %d) in %.1fs.",
                    exc,
                    attempt,
                    self._retry_attempts,
                    self._retry_delay,
                )
                self._sleep(self._retry_delay)

    def _post_once(self, audio: bytes, language_hint: str | None) -> Any:
        form = {
            "model": self._model,
            # A known language spares Sarvam guessing it from a few seconds
            # of audio; codemix mode still keeps the English words.
            "language_code": f"{language_hint}-IN" if language_hint else "unknown",
            "with_timestamps": "true",
        }
        if self._mode:
            form["mode"] = self._mode
        if self._audio_codec:
            form["input_audio_codec"] = self._audio_codec

        try:
            response = self._client.post(
                self._url,
                headers={"api-subscription-key": self._api_key},
                data=form,
                files={"file": ("audio", audio, "application/octet-stream")},
            )
        except (httpx.TransportError, httpx.TimeoutException) as exc:
            raise _RetryableSarvamError(
                f"Sarvam request failed ({type(exc).__name__})."
            ) from exc
        except httpx.HTTPError as exc:
            raise SarvamASRError(
                f"Sarvam request failed ({type(exc).__name__})."
            ) from exc

        if response.status_code in _RETRY_STATUSES:
            raise _RetryableSarvamError(
                f"Sarvam returned HTTP {response.status_code}."
            )
        if response.status_code != 200:
            raise SarvamASRError(
                f"Sarvam returned HTTP {response.status_code}."
            )

        try:
            return response.json()
        except ValueError as exc:
            raise SarvamASRError("Sarvam returned a non-JSON response.") from exc

    @staticmethod
    def _to_result(
        payload: Any, language_hint: str | None = None, audio_seconds: float | None = None
    ) -> ASRResult:
        if not isinstance(payload, dict):
            raise SarvamASRError("Sarvam response is not a JSON object.")

        transcript = payload.get("transcript")
        if not isinstance(transcript, str) or not transcript.strip():
            raise SarvamNoSpeechError("Sarvam response has no transcript.")

        timestamps = payload.get("timestamps")
        if _has_no_timestamps(timestamps) and audio_seconds is not None:
            # Text without times: the words are kept, spread over the whole
            # clip, rather than lost.
            logger.warning("Sarvam sent text without timestamps; using the clip's length")
            return ASRResult(
                transcript=transcript,
                detected_language=_map_language(payload.get("language_code"), language_hint),
                start_time=0.0,
                end_time=audio_seconds,
                confidence=None,
            )
        start_time, end_time = _extract_time_range(timestamps)
        return ASRResult(
            transcript=transcript,
            detected_language=_map_language(payload.get("language_code"), language_hint),
            start_time=start_time,
            end_time=end_time,
            confidence=None,
            timed_text=_extract_timed_text(timestamps),
        )


def _map_language(code: Any, language_hint: str | None = None) -> str:
    language = code.strip().split("-")[0].lower() if isinstance(code, str) else ""
    if language in SUPPORTED_LANGUAGES:
        return language
    # Told the language, Sarvam may leave it out or still name another one.
    if language_hint is not None:
        return language_hint
    if not language:
        raise SarvamASRError("Sarvam response has no language_code.")
    raise SarvamUnsupportedLanguageError(
        f"Sarvam returned unsupported language {code[:20]!r}."
    )


def _has_no_timestamps(timestamps: Any) -> bool:
    """Timestamps left out altogether (not malformed ones)."""
    if timestamps is None:
        return True
    return isinstance(timestamps, dict) and not timestamps.get("start_time_seconds") and not (
        timestamps.get("end_time_seconds")
    )


def _wav_seconds(audio: bytes) -> float | None:
    """The length of a WAV clip; None when the audio is not WAV."""
    try:
        with wave.open(io.BytesIO(audio), "rb") as clip:
            rate = clip.getframerate()
            return clip.getnframes() / rate if rate > 0 else None
    except (wave.Error, EOFError):
        return None


def _extract_time_range(timestamps: Any) -> tuple[float, float]:
    if not isinstance(timestamps, dict):
        raise SarvamASRError("Sarvam response has no timestamps.")

    starts = timestamps.get("start_time_seconds")
    ends = timestamps.get("end_time_seconds")
    if (
        not isinstance(starts, list)
        or not isinstance(ends, list)
        or not starts
        or len(starts) != len(ends)
        or not all(_is_valid_time(value) for value in (*starts, *ends))
        or any(end < start for start, end in zip(starts, ends))
    ):
        raise SarvamASRError("Sarvam timestamps are malformed.")

    return float(min(starts)), float(max(ends))

def _extract_timed_text(timestamps: Any) -> tuple[TimedText, ...]:
    words = timestamps.get("words")
    starts = timestamps["start_time_seconds"]
    ends = timestamps["end_time_seconds"]
    if (
        not isinstance(words, list)
        or len(words) != len(starts)
        or not all(isinstance(word, str) for word in words)
    ):
        return ()
    items: list[TimedText] = []
    for word, start, end in zip(words, starts, ends):
        if word.strip():
            items.extend(_split_chunk(word, float(start), float(end)))
    return tuple(items)


def _split_chunk(text: str, start: float, end: float) -> list[TimedText]:
    sentences = [s for s in _SENTENCE_BOUNDARY.split(text.strip()) if s]
    if len(sentences) <= 1 or end <= start:
        return [TimedText(text=text, start_time=start, end_time=end)]

    total = sum(len(s) for s in sentences)
    span = end - start
    items: list[TimedText] = []
    cursor = start
    consumed = 0
    for index, sentence in enumerate(sentences):
        consumed += len(sentence)
        sentence_end = (
            end if index == len(sentences) - 1 else start + span * consumed / total
        )
        items.append(TimedText(text=sentence, start_time=cursor, end_time=sentence_end))
        cursor = sentence_end
    return items

def _is_valid_time(value: Any) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
        and value >= 0
    )