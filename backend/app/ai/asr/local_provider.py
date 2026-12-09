"""ASR_PROVIDER=local: speech-to-text from our own speech server.

The server (speech-server/) runs the downloaded Indic-Transcribe model and
answers POST /v1/transcribe with
    {"transcript", "language", "confidence", "duration", "no_speech", "segments": [{"text", "start", "end"}]}
It behaves like SarvamASRProvider towards the rest of the backend: the same
errors for no speech and for an unsupported language, a language hint once
the language is locked, and one retry when the server is busy or loading.
"""

from __future__ import annotations

import logging
import math
import time
from collections.abc import Callable
from typing import Any

import httpx

from app.ai.asr.provider import (
    ASRProvider,
    ASRResult,
    NoSpeechDetected,
    TimedText,
    UnsupportedLanguageHeard,
)
from app.core.config import Settings, get_settings
from app.core.constants import SUPPORTED_LANGUAGES

_ENDPOINT_PATH = "/v1/transcribe"
_UNCONFIGURED = "not_configured"
# Busy, still loading its model (503) or briefly down: worth one more try.
_RETRY_STATUSES = frozenset({429, 500, 502, 503, 504})
_MAX_RETRY_ATTEMPTS = 3
_MAX_RETRY_DELAY_SECONDS = 10.0

logger = logging.getLogger(__name__)


class LocalASRError(Exception):
    pass


class _RetryableLocalASRError(LocalASRError):
    """A failure that may pass if the same request is sent again."""


class LocalNoSpeechError(LocalASRError, NoSpeechDetected):
    """The speech server heard no speech in the audio."""


class LocalUnsupportedLanguageError(LocalASRError, UnsupportedLanguageHeard):
    """The speech server named a language this product does not handle."""


class LocalASRProvider(ASRProvider):
    supports_language_hint = True

    def __init__(
        self,
        settings: Settings | None = None,
        client: httpx.Client | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        settings = settings or get_settings()
        base_url = (settings.local_asr_url or "").strip().rstrip("/")
        token = (settings.local_asr_token or "").strip()
        if not base_url:
            raise LocalASRError("LOCAL_ASR_URL is not configured.")
        if not token or token == _UNCONFIGURED:
            raise LocalASRError("LOCAL_ASR_TOKEN is not configured (the speech server's token).")
        self._url = f"{base_url}{_ENDPOINT_PATH}"
        self._token = token
        self._client = client or httpx.Client(timeout=settings.local_asr_timeout_seconds)
        self._retry_attempts = min(
            max(int(settings.local_asr_retry_attempts or 0), 0), _MAX_RETRY_ATTEMPTS
        )
        self._retry_delay = min(
            max(float(settings.local_asr_retry_delay_seconds or 0.0), 0.0),
            _MAX_RETRY_DELAY_SECONDS,
        )
        self._sleep = sleep

    def transcribe(self, audio: bytes, language_hint: str | None = None) -> ASRResult:
        if not audio:
            raise LocalASRError("audio must not be empty.")
        if language_hint is not None and language_hint not in SUPPORTED_LANGUAGES:
            raise LocalASRError(f"Unsupported language hint {language_hint!r}.")
        return _to_result(self._post(audio, language_hint), language_hint)

    def _post(self, audio: bytes, language_hint: str | None) -> Any:
        attempt = 0
        while True:
            try:
                return self._post_once(audio, language_hint)
            except _RetryableLocalASRError as exc:
                if attempt >= self._retry_attempts:
                    raise
                attempt += 1
                logger.warning(
                    "%s Sending it again (%d of %d) in %.1fs.",
                    exc, attempt, self._retry_attempts, self._retry_delay,
                )
                self._sleep(self._retry_delay)

    def _post_once(self, audio: bytes, language_hint: str | None) -> Any:
        form = {"with_timestamps": "true"}
        if language_hint:
            form["language"] = language_hint
        try:
            response = self._client.post(
                self._url,
                headers={"Authorization": f"Bearer {self._token}"},
                data=form,
                files={"file": ("audio.wav", audio, "audio/wav")},
            )
        except (httpx.TransportError, httpx.TimeoutException) as exc:
            raise _RetryableLocalASRError(
                f"Speech server request failed ({type(exc).__name__})."
            ) from exc
        except httpx.HTTPError as exc:
            raise LocalASRError(f"Speech server request failed ({type(exc).__name__}).") from exc

        if response.status_code in _RETRY_STATUSES:
            raise _RetryableLocalASRError(f"Speech server returned HTTP {response.status_code}.")
        if response.status_code != 200:
            raise LocalASRError(f"Speech server returned HTTP {response.status_code}.")
        try:
            return response.json()
        except ValueError as exc:
            raise LocalASRError("Speech server returned a non-JSON response.") from exc


def _to_result(payload: Any, language_hint: str | None) -> ASRResult:
    if not isinstance(payload, dict):
        raise LocalASRError("Speech server response is not a JSON object.")
    transcript = payload.get("transcript")
    if payload.get("no_speech") or not isinstance(transcript, str) or not transcript.strip():
        raise LocalNoSpeechError("Speech server heard no speech.")

    duration = _seconds(payload.get("duration"))
    timed = _timed_text(payload.get("segments"))
    if timed:
        start, end = timed[0].start_time, max(t.end_time for t in timed)
    else:
        start, end = 0.0, duration or 0.0
    return ASRResult(
        transcript=transcript.strip(),
        detected_language=_map_language(payload.get("language"), language_hint),
        start_time=start,
        end_time=end,
        confidence=_confidence(payload.get("confidence")),
        timed_text=timed,
    )


def _map_language(code: Any, language_hint: str | None) -> str:
    language = code.strip().split("-")[0].lower() if isinstance(code, str) else ""
    if language in SUPPORTED_LANGUAGES:
        return language
    if language_hint is not None:
        return language_hint
    if not language:
        raise LocalASRError("Speech server response has no language.")
    raise LocalUnsupportedLanguageError(
        f"Speech server returned unsupported language {code[:20]!r}."
    )


def _timed_text(segments: Any) -> tuple[TimedText, ...]:
    if not isinstance(segments, list):
        return ()
    items = []
    for seg in segments:
        if not isinstance(seg, dict):
            return ()
        text, start, end = seg.get("text"), _seconds(seg.get("start")), _seconds(seg.get("end"))
        if not isinstance(text, str) or start is None or end is None or end < start:
            return ()  # malformed: keep the transcript, drop the times
        if text.strip():
            items.append(TimedText(text=text.strip(), start_time=start, end_time=end))
    return tuple(sorted(items, key=lambda t: t.start_time))


def _seconds(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    value = float(value)
    return value if math.isfinite(value) and value >= 0 else None


def _confidence(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    value = float(value)
    return value if math.isfinite(value) and 0.0 <= value <= 1.0 else None
