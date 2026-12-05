import pytest

from app.ai.speaker import pyannote_provider
from app.ai.speaker.provider import DiarizedSegment
from app.ai.speaker.scripted_diarization_provider import ScriptedDiarizationProvider
from app.composition.providers import (
    UnsupportedProviderError,
    create_diarization_provider,
)
from app.core.config import Settings


class Recorder:
    captured: dict = {}

    def __init__(self, **kwargs) -> None:
        Recorder.captured = kwargs


def test_scripted_still_supported() -> None:
    segments = [DiarizedSegment("S1", 0.0, 1.0)]
    provider = create_diarization_provider(
        segments, Settings(diarization_provider="scripted")
    )
    assert isinstance(provider, ScriptedDiarizationProvider)
    assert provider.diarize(b"audio") == segments


def test_pyannote_builds_provider_with_model_and_token(monkeypatch) -> None:
    monkeypatch.setattr(pyannote_provider, "PyannoteDiarizationProvider", Recorder)
    settings = Settings(
        diarization_provider=" Pyannote ",
        pyannote_model="custom/model",
        huggingface_token="tok",
        diarization_cpu_threads=6,
    )
    provider = create_diarization_provider((), settings)
    assert isinstance(provider, Recorder)
    assert Recorder.captured == {
        "model": "custom/model",
        "token": "tok",
        "cpu_threads": 6,
        "revision": None,
    }


def test_the_default_model_loads_its_tested_commit(monkeypatch) -> None:
    from app.composition.providers import DEFAULT_PYANNOTE_REVISION

    monkeypatch.setattr(pyannote_provider, "PyannoteDiarizationProvider", Recorder)
    settings = Settings(diarization_provider="pyannote", pyannote_model_revision="")
    create_diarization_provider((), settings)
    assert Recorder.captured["revision"] == DEFAULT_PYANNOTE_REVISION


def test_latest_turns_the_pin_off(monkeypatch) -> None:
    monkeypatch.setattr(pyannote_provider, "PyannoteDiarizationProvider", Recorder)
    settings = Settings(diarization_provider="pyannote", pyannote_model_revision="latest")
    create_diarization_provider((), settings)
    assert Recorder.captured["revision"] is None


def test_pyannote_revision_is_passed_when_set(monkeypatch) -> None:
    monkeypatch.setattr(pyannote_provider, "PyannoteDiarizationProvider", Recorder)
    settings = Settings(diarization_provider="pyannote", pyannote_model_revision="abc123")
    create_diarization_provider((), settings)
    assert Recorder.captured["revision"] == "abc123"


def test_pyannote_empty_token_becomes_none(monkeypatch) -> None:
    monkeypatch.setattr(pyannote_provider, "PyannoteDiarizationProvider", Recorder)
    settings = Settings(
        diarization_provider="pyannote",
        pyannote_model="custom/model",
        huggingface_token="",
    )
    create_diarization_provider((), settings)
    assert Recorder.captured["token"] is None


def test_unknown_provider_lists_pyannote_as_available() -> None:
    with pytest.raises(UnsupportedProviderError, match="pyannote"):
        create_diarization_provider((), Settings(diarization_provider="nope"))