"""Speech the ASR takes for a language this product does not handle (common on
short or noisy phone audio) is heard again instead of being thrown away."""

from unittest.mock import MagicMock

import httpx
import pytest

from app.ai.asr.provider import NoSpeechDetected, transcribe_in_supported_language
from app.ai.asr.sarvam_provider import SarvamASRProvider, SarvamUnsupportedLanguageError
from app.ai.language.provider import (
    LanguageIdentificationProvider,
    LanguageIdentificationResult,
    LanguageSpan,
)
from app.core.config import Settings
from app.domain.utterance import SpeakerRole
from app.services.audio_processing_pipeline import AudioProcessingPipeline
from app.services.language_lock import LanguageLock
from app.services.post_call_retranscription import PostCallRetranscriptionService, _Window

MISHEARD = "ಹಾ ಅವಳು"
HEARD_AGAIN = "My car is not cooling"


def _body(transcript: str, language_code: str | None) -> dict:
    return {
        "transcript": transcript,
        "language_code": language_code,
        "timestamps": {
            "words": [transcript],
            "start_time_seconds": [0.1],
            "end_time_seconds": [2.0],
        },
    }


class _Sarvam:
    """Takes speech for Gujarati unless it is told the language."""

    def __init__(self, heard_again: dict | None = None) -> None:
        self.languages_asked: list[str] = []
        self._heard_again = heard_again

    def handler(self, request: httpx.Request) -> httpx.Response:
        asked = request.content.split(b'name="language_code"\r\n\r\n')[1].split(b"\r\n")[0].decode()
        self.languages_asked.append(asked)
        if asked == "unknown":
            return httpx.Response(200, json=_body(MISHEARD, "gu-IN"))
        return httpx.Response(200, json=self._heard_again or _body(HEARD_AGAIN, asked))

    def provider(self) -> SarvamASRProvider:
        settings = Settings.model_construct(
            sarvam_api_key="k",
            sarvam_base_url="https://sarvam.test",
            sarvam_stt_model="saaras:v3",
            sarvam_stt_mode="codemix",
            sarvam_timeout_seconds=5.0,
            sarvam_input_audio_codec=None,
        )
        client = httpx.Client(transport=httpx.MockTransport(self.handler))
        return SarvamASRProvider(settings, client=client)


class _NoLanguageFound(LanguageIdentificationProvider):
    def identify(self, text: str) -> LanguageIdentificationResult:
        return LanguageIdentificationResult(languages=[])


class _TamilText(LanguageIdentificationProvider):
    def identify(self, text: str) -> LanguageIdentificationResult:
        return LanguageIdentificationResult(languages=[LanguageSpan(language="ta")])


def _pipeline(asr, lock: LanguageLock, language=None) -> tuple[AudioProcessingPipeline, MagicMock]:
    workflow = MagicMock()
    pipeline = AudioProcessingPipeline(
        asr, language or _NoLanguageFound(), MagicMock(), MagicMock(), workflow, language_lock=lock
    )
    return pipeline, workflow


def _saved_line(workflow: MagicMock):
    return workflow.process_utterance.call_args.args[1]


def test_provider_reports_an_unsupported_language_when_it_was_not_told_one():
    with pytest.raises(SarvamUnsupportedLanguageError):
        _Sarvam().provider().transcribe(b"audio")


def test_speech_is_heard_again_in_english_when_no_language_is_known():
    sarvam = _Sarvam()

    result = transcribe_in_supported_language(sarvam.provider(), b"audio")

    assert sarvam.languages_asked == ["unknown", "en-IN"]
    assert result.transcript == HEARD_AGAIN
    assert result.detected_language == "en"


def test_speech_is_heard_again_in_the_fallback_language():
    sarvam = _Sarvam()

    result = transcribe_in_supported_language(sarvam.provider(), b"audio", fallback_language="ta")

    assert sarvam.languages_asked == ["unknown", "ta-IN"]
    assert result.detected_language == "ta"


def test_an_unsupported_label_on_a_told_language_keeps_the_words_without_a_second_request():
    sarvam = _Sarvam(heard_again=_body(HEARD_AGAIN, "bn-IN"))

    result = transcribe_in_supported_language(sarvam.provider(), b"audio", language_hint="ta")

    assert sarvam.languages_asked == ["ta-IN"]
    assert result.transcript == HEARD_AGAIN
    assert result.detected_language == "ta"


def test_noise_that_holds_no_speech_when_heard_again_adds_nothing():
    sarvam = _Sarvam(heard_again=_body("", "en-IN"))

    with pytest.raises(NoSpeechDetected):
        transcribe_in_supported_language(sarvam.provider(), b"audio")


def test_live_line_is_saved_when_both_recognisers_name_unsupported_languages():
    pipeline, workflow = _pipeline(_Sarvam().provider(), LanguageLock())

    pipeline.process_audio(
        "CALL-1", b"audio", track="inbound", speaker_role=SpeakerRole.CUSTOMER
    )

    line = _saved_line(workflow)
    assert line.transcript == HEARD_AGAIN
    assert line.languages == ("en",)


def test_live_speech_is_heard_again_in_the_language_the_speaker_was_last_heard_in():
    sarvam = _Sarvam()
    lock = LanguageLock()
    lock.observe("inbound", "ta")
    pipeline, workflow = _pipeline(sarvam.provider(), lock, _TamilText())

    pipeline.process_audio(
        "CALL-1", b"audio", track="inbound", speaker_role=SpeakerRole.CUSTOMER
    )

    assert sarvam.languages_asked == ["unknown", "ta-IN"]
    assert _saved_line(workflow).languages == ("ta",)


def test_likely_language_prefers_the_locked_one():
    lock = LanguageLock(lock_after=2)
    assert lock.likely_language("inbound") is None

    lock.observe("inbound", "te")
    assert lock.likely_language("inbound") == "te"

    lock.observe("inbound", "ta")
    lock.observe("inbound", "ta")
    assert lock.hint("inbound") == "ta"
    assert lock.likely_language("inbound") == "ta"


def test_transcribing_the_recording_again_keeps_such_speech():
    service = PostCallRetranscriptionService(_Sarvam().provider(), _NoLanguageFound(), MagicMock())
    window = _Window(
        track="inbound", role=SpeakerRole.CUSTOMER, language_hint=None, start_time=0.0, audio=b"wav"
    )

    lines = service._transcribe_window(window, ())

    assert [line.transcript for line in lines] == [HEARD_AGAIN]
    assert lines[0].languages == ("en",)
