"""The Indic-Transcribe engine, with a stand-in for the downloaded model."""

import asyncio
import wave

import numpy as np
import pytest

from app.engine.indic_transcribe import (
    IndicTranscribeEngine,
    latin_word_share,
    settle_language,
)


class FakeModel:
    """Answers like IndicTranscribe.transcribe and records what it was asked."""

    def __init__(self, text, lang="te"):
        self.text, self.lang, self.calls = text, lang, []

    def transcribe(self, path, lang=None, return_lid=False, **kwargs):
        with wave.open(path, "rb") as w:
            frames = w.getnframes()
        self.calls.append({"lang": lang, "return_lid": return_lid, "frames": frames, **kwargs})
        if return_lid:
            return self.text, {"lang": self.lang}
        return self.text


def _engine(model):
    engine = IndicTranscribeEngine("unused")
    engine.model, engine._loaded = model, True
    return engine


def _tone(seconds=1.0, rate=16000):
    t = np.arange(int(seconds * rate)) / rate
    return (0.3 * np.sin(2 * np.pi * 220 * t)).astype(np.float32)


def _run(coro):
    return asyncio.run(coro)


def test_detected_language_is_limited_and_english_settled_by_script():
    model = FakeModel("Thank you, please go ahead.", lang="te")
    result = _run(_engine(model).transcribe(_tone()))
    assert result.transcript == "Thank you, please go ahead."
    assert result.language == "en"  # Flex said Telugu; the letters say English
    call = model.calls[0]
    assert call["return_lid"] and call["allowed_langs"] == ["ta", "te", "kn", "ml", "en"]
    assert call["use_cache"] is True and call["mode"] == "mixed"
    assert call["frames"] == 16000
    assert result.segments and result.segments[0].end == pytest.approx(1.0)


def test_indic_line_with_english_words_keeps_the_detected_language():
    model = FakeModel("வண்டி brake சரியா work ஆகல", lang="ta")
    assert _run(_engine(model).transcribe(_tone())).language == "ta"


def test_given_language_is_passed_and_kept():
    model = FakeModel("Okay sir", lang="te")
    result = _run(_engine(model).transcribe(_tone(), language="kn"))
    assert result.language == "kn"
    assert model.calls[0]["lang"] == "kn" and not model.calls[0]["return_lid"]


def test_silence_and_empty_text_are_no_speech():
    model = FakeModel("")
    engine = _engine(model)
    assert _run(engine.transcribe(np.zeros(16000, dtype=np.float32))).no_speech
    assert not model.calls  # silence never reaches the model
    assert _run(engine.transcribe(_tone())).no_speech


def test_not_loaded_is_refused():
    with pytest.raises(RuntimeError):
        _run(IndicTranscribeEngine("unused").transcribe(_tone()))


def test_load_without_a_download_says_how_to_get_it(tmp_path):
    pytest.importorskip("torch")
    with pytest.raises(RuntimeError, match="download_model.py"):
        IndicTranscribeEngine(str(tmp_path / "missing")).load()


@pytest.mark.parametrize("text, detected, expected", [
    ("How may I help?", "te", "en"),
    ("MP99GH4004", "kn", "en"),
    ("నా బండి service ఎప్పుడు", "te", "te"),
    # Mostly English words, but Telugu: stays Telugu (seen on the laptop smoke test).
    ("నమస్కారం Sir Apex Honda Service Center నుంచి మాట్లాడుతున్నాను How may I assist you?", "te", "te"),
    ("5678", "ta", "ta"),  # no letters: the model's answer stands
    ("5678", "hi", "en"),  # never a language outside the five
])
def test_settle_language(text, detected, expected):
    assert settle_language(text, detected, 1.0) == expected


def test_latin_word_share():
    assert latin_word_share("hello வணக்கம்") == 0.5
    assert latin_word_share("123 ,,") is None


def test_model_runs_on_all_threads_after_silero_lowers_them(monkeypatch):
    torch = pytest.importorskip("torch")
    monkeypatch.setenv("OMP_NUM_THREADS", "2")
    seen = []

    class ThreadModel(FakeModel):
        def transcribe(self, path, **kwargs):
            seen.append(torch.get_num_threads())
            return super().transcribe(path, **kwargs)

    engine = _engine(ThreadModel("Okay sir", lang="en"))
    before = torch.get_num_threads()
    torch.set_num_threads(1)  # what importing Silero VAD does
    try:
        _run(engine.transcribe(_tone()))
    finally:
        torch.set_num_threads(before)
    assert seen == [2]


def test_silero_vad_loads_from_the_package_without_download(monkeypatch):
    """The VAD comes from the pinned silero-vad package, never torch.hub."""
    torch = pytest.importorskip("torch")
    pytest.importorskip("silero_vad")
    import app.vad as vad

    def no_download(*args, **kwargs):
        raise AssertionError("torch.hub must not be used")

    monkeypatch.setattr(torch.hub, "load", no_download)
    monkeypatch.setattr(vad, "_GLOBAL_VAD_MODEL", None)
    monkeypatch.setattr(vad, "_VAD_INITIALIZED", False)
    before = torch.get_num_threads()
    try:
        model = vad.init_global_vad()
    finally:
        torch.set_num_threads(before)  # importing silero_vad lowers it to 1
    assert model is not None
    frame = torch.zeros(512)
    assert 0.0 <= model(frame, 16000).item() <= 1.0
