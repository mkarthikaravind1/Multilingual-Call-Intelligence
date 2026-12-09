"""ASR_PROVIDER=local: the backend's client for our own speech server."""

import httpx
import pytest

from app.ai.asr.local_provider import (
    LocalASRError,
    LocalASRProvider,
    LocalNoSpeechError,
    LocalUnsupportedLanguageError,
)
from app.ai.asr.provider import (
    ASRResult,
    NoSpeechDetected,
    UnsupportedLanguageHeard,
    transcribe_in_supported_language,
)
from app.ai.language.local_provider import ScriptLanguageProvider
from app.composition.providers import create_asr_provider, create_language_provider
from app.core.config import Settings

AUDIO = b"RIFF-fake-wav"
TOKEN = "speech-token"


def _settings(**overrides) -> Settings:
    values = {
        "asr_provider": "local",
        "language_provider": "local",
        "local_asr_url": "http://speech.test:8090/",
        "local_asr_token": TOKEN,
        "local_asr_timeout_seconds": 5.0,
        "local_asr_retry_attempts": 0,
        "local_asr_retry_delay_seconds": 0.0,
        # Sarvam stays configured next to it; nothing here may touch it.
        "sarvam_api_key": "sarvam-key",
    }
    values.update(overrides)
    return Settings.model_construct(**values)


def _payload(**overrides) -> dict:
    payload = {
        "transcript": "வண்டி brake சரியா work ஆகல sir",
        "language": "ta",
        "confidence": None,
        "duration": 3.2,
        "no_speech": False,
        "segments": [{"text": "வண்டி brake சரியா work ஆகல sir", "start": 0.0, "end": 3.2}],
    }
    payload.update(overrides)
    return payload


def _provider(handler, **overrides) -> tuple[LocalASRProvider, list]:
    seen: list[httpx.Request] = []

    def record(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)

    client = httpx.Client(transport=httpx.MockTransport(record))
    sleeps: list[float] = []
    provider = LocalASRProvider(_settings(**overrides), client=client, sleep=sleeps.append)
    return provider, seen


def test_sends_audio_token_and_hint_and_maps_the_answer():
    provider, seen = _provider(lambda r: httpx.Response(200, json=_payload()))
    result = provider.transcribe(AUDIO, language_hint="ta")

    assert isinstance(result, ASRResult)
    assert result.transcript == "வண்டி brake சரியா work ஆகல sir"
    assert result.detected_language == "ta"
    assert (result.start_time, result.end_time) == (0.0, 3.2)
    assert len(result.timed_text) == 1
    request = seen[0]
    assert str(request.url) == "http://speech.test:8090/v1/transcribe"
    assert request.headers["Authorization"] == f"Bearer {TOKEN}"
    body = request.content
    assert b'name="language"' in body and b"\r\n\r\nta\r\n" in body
    assert AUDIO in body


def test_no_hint_sends_no_language():
    provider, seen = _provider(lambda r: httpx.Response(200, json=_payload(language="en")))
    assert provider.transcribe(AUDIO).detected_language == "en"
    assert b'name="language"' not in seen[0].content


@pytest.mark.parametrize("payload", [
    _payload(no_speech=True, transcript=""),
    _payload(transcript="   "),
    _payload(transcript=None),
])
def test_no_speech_is_the_shared_no_speech_error(payload):
    provider, _ = _provider(lambda r: httpx.Response(200, json=payload))
    with pytest.raises(NoSpeechDetected):
        provider.transcribe(AUDIO)
    with pytest.raises(LocalNoSpeechError):
        provider.transcribe(AUDIO)


def test_unsupported_language_is_heard_again_in_the_fallback():
    answers = iter([_payload(language="hi"), _payload(language="en", transcript="hello sir")])
    provider, seen = _provider(lambda r: httpx.Response(200, json=next(answers)))
    with pytest.raises(UnsupportedLanguageHeard):
        _provider(lambda r: httpx.Response(200, json=_payload(language="hi")))[0].transcribe(AUDIO)
    result = transcribe_in_supported_language(provider, AUDIO, fallback_language="en")
    assert result.transcript == "hello sir"
    assert b"\r\n\r\nen\r\n" in seen[1].content


def test_hint_wins_over_an_odd_language():
    provider, _ = _provider(lambda r: httpx.Response(200, json=_payload(language="xx")))
    assert provider.transcribe(AUDIO, language_hint="kn").detected_language == "kn"


def test_retries_once_when_the_server_is_loading():
    answers = iter([httpx.Response(503), httpx.Response(200, json=_payload())])
    provider, seen = _provider(lambda r: next(answers), local_asr_retry_attempts=1)
    assert provider.transcribe(AUDIO).detected_language == "ta"
    assert len(seen) == 2


def test_gives_up_after_the_retries():
    provider, seen = _provider(lambda r: httpx.Response(503), local_asr_retry_attempts=1)
    with pytest.raises(LocalASRError):
        provider.transcribe(AUDIO)
    assert len(seen) == 2


@pytest.mark.parametrize("status", [400, 401, 413])
def test_client_errors_are_not_retried(status):
    provider, seen = _provider(lambda r: httpx.Response(status), local_asr_retry_attempts=1)
    with pytest.raises(LocalASRError):
        provider.transcribe(AUDIO)
    assert len(seen) == 1


def test_connection_failure_is_retried_then_reported():
    def fail(request):
        raise httpx.ConnectError("down", request=request)

    provider, seen = _provider(fail, local_asr_retry_attempts=1)
    with pytest.raises(LocalASRError):
        provider.transcribe(AUDIO)
    assert len(seen) == 2


def test_malformed_segments_keep_the_text_and_use_the_duration():
    payload = _payload(segments=[{"text": "x", "start": 2.0, "end": 1.0}])
    provider, _ = _provider(lambda r: httpx.Response(200, json=payload))
    result = provider.transcribe(AUDIO)
    assert result.transcript and (result.start_time, result.end_time) == (0.0, 3.2)
    assert result.timed_text == ()


def test_non_json_answer_is_an_error():
    provider, _ = _provider(lambda r: httpx.Response(200, text="oops"))
    with pytest.raises(LocalASRError):
        provider.transcribe(AUDIO)


def test_refuses_empty_audio_and_unknown_hint():
    provider, seen = _provider(lambda r: httpx.Response(200, json=_payload()))
    with pytest.raises(LocalASRError):
        provider.transcribe(b"")
    with pytest.raises(LocalASRError):
        provider.transcribe(AUDIO, language_hint="hi")
    assert not seen


@pytest.mark.parametrize("override", [{"local_asr_token": "not_configured"}, {"local_asr_url": ""}])
def test_unconfigured_provider_refuses_to_start(override):
    with pytest.raises(LocalASRError):
        LocalASRProvider(_settings(**override))


def test_settings_select_the_local_providers_and_sarvam_still_selectable():
    assert isinstance(create_asr_provider(_settings()), LocalASRProvider)
    assert isinstance(create_language_provider(_settings()), ScriptLanguageProvider)
    sarvam = _settings(asr_provider="sarvam", language_provider="sarvam",
                       sarvam_base_url="https://sarvam.test", sarvam_stt_model="saaras:v3",
                       sarvam_stt_mode="codemix", sarvam_timeout_seconds=5.0,
                       sarvam_input_audio_codec=None, sarvam_retry_attempts=0,
                       sarvam_retry_delay_seconds=0.0)
    assert type(create_asr_provider(sarvam)).__name__ == "SarvamASRProvider"
    assert type(create_language_provider(sarvam)).__name__ == "SarvamLanguageProvider"
