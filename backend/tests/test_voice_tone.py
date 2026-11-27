"""The voice cue of a line, on generated voice-like audio: a pitched,
harmonic-rich sound in syllable-like bursts, made higher and louder."""

import io
import math
import wave

import numpy as np
import pytest

from app.audio.voice_tone import (
    VoiceBaselines,
    VoiceCue,
    VoiceFeatures,
    VoiceTone,
    measure_voice,
    measure_wav,
)

RATE = 16000


def _voice(pitch_hz: float, seconds: float = 2.5, level: float = 0.1, seed: int = 0) -> np.ndarray:
    """A voice-like line: ten harmonics of a slightly wandering pitch, in
    syllables of about 0.2 s with short gaps, over faint noise."""
    rng = np.random.default_rng(seed)
    t = np.arange(int(seconds * RATE)) / RATE
    wander = pitch_hz * (1 + 0.03 * np.sin(2 * np.pi * 1.3 * t))
    phase = 2 * np.pi * np.cumsum(wander) / RATE
    tone = sum(np.sin(k * phase) / k for k in range(1, 11))
    syllables = np.clip(np.sin(2 * np.pi * 4.0 * t) * 1.5, 0, 1)
    signal = level * tone / np.max(np.abs(tone)) * syllables
    return signal + rng.normal(0, 0.0005, len(t))


def _features(pitch_hz: float, level: float = 0.1, words: int = 6, seconds: float = 2.5):
    return measure_voice(_voice(pitch_hz, seconds, level), RATE, words=words, duration=seconds)


@pytest.mark.parametrize("pitch", [90.0, 120.0, 210.0, 300.0])
def test_pitch_is_found_within_five_percent(pitch):
    features = _features(pitch)
    assert features is not None and features.pitch_hz is not None
    assert features.pitch_hz == pytest.approx(pitch, rel=0.05)
    # The 3% wander shows as a pitch range of about one semitone.
    assert 0.2 < features.pitch_range_semitones < 2.0


def test_loudness_follows_the_level():
    quiet = _features(150, level=0.05)
    loud = _features(150, level=0.2)
    assert loud.loudness_db - quiet.loudness_db == pytest.approx(20 * math.log10(4), abs=0.5)


def test_speaking_rate_is_words_per_second():
    features = _features(150, words=10, seconds=2.5)
    assert features.speaking_rate == pytest.approx(4.0)


def test_silence_or_too_short_a_line_is_not_judged():
    assert measure_voice(np.zeros(RATE * 2), RATE, words=3, duration=2.0) is None
    assert measure_voice(_voice(150, seconds=0.3), RATE, words=1, duration=0.3) is None


def test_rising_pitch_and_loudness_go_calm_then_raised_then_agitated():
    baselines = VoiceBaselines()
    for seed in range(3):
        line = measure_voice(_voice(120, seed=seed), RATE, words=6, duration=2.5)
        baselines.add("customer", line)

    calm = baselines.judge("customer", _features(122))
    raised = baselines.judge("customer", _features(120 * 2 ** (2.5 / 12)))
    agitated = baselines.judge("customer", _features(120 * 2 ** (4 / 12), level=0.25))

    assert calm.cue == VoiceCue.CALM
    assert raised.cue == VoiceCue.RAISED
    assert raised.pitch_change_semitones == pytest.approx(2.5, abs=0.4)
    assert agitated.cue == VoiceCue.AGITATED
    assert agitated.loudness_change_db == pytest.approx(8.0, abs=1.0)


def test_louder_alone_is_raised_and_faster_and_louder_is_agitated():
    baselines = VoiceBaselines()
    for _ in range(3):
        baselines.add("c", _features(150, words=6))
    assert baselines.judge("c", _features(150, level=0.17)).cue == VoiceCue.RAISED
    faster_louder = baselines.judge("c", _features(150, level=0.22, words=10))
    assert faster_louder.rate_ratio == pytest.approx(10 / 6, rel=0.01)
    assert faster_louder.cue == VoiceCue.AGITATED


def test_quieter_lower_or_slower_is_calm():
    baselines = VoiceBaselines()
    for _ in range(3):
        baselines.add("c", _features(150))
    assert baselines.judge("c", _features(120, level=0.04, words=3)).cue == VoiceCue.CALM


def test_no_cue_until_the_speaker_has_a_baseline():
    baselines = VoiceBaselines()
    first = baselines.judge("c", _features(150))
    assert first.cue is None and first.loudness_change_db is None
    assert first.pitch_hz == pytest.approx(150, rel=0.05)
    baselines.add("c", _features(150))
    assert baselines.judge("c", _features(300)).cue is None
    baselines.add("c", _features(150))
    assert baselines.judge("c", _features(300)).cue is not None


def test_each_speaker_is_judged_against_their_own_voice():
    baselines = VoiceBaselines()
    for _ in range(3):
        baselines.add("low", _features(100))
        baselines.add("high", _features(240))
    # A naturally high voice at its usual pitch is calm; the low voice
    # at that pitch would be far above its usual.
    assert baselines.judge("high", _features(240)).cue == VoiceCue.CALM
    assert baselines.judge("low", _features(240)).pitch_change_semitones > 10


def test_two_parts_of_a_line_combine():
    first = _features(120, level=0.1, words=4, seconds=2.0)
    second = _features(180, level=0.1, words=6, seconds=2.0)
    both = first.combined_with(second)
    assert both.words == 10 and both.duration == pytest.approx(4.0)
    assert first.pitch_hz < both.pitch_hz < second.pitch_hz
    assert both.pitch_low_hz == first.pitch_low_hz and both.pitch_high_hz == second.pitch_high_hz
    assert both.loudness_db == pytest.approx(first.loudness_db, abs=0.5)


def test_measure_wav_reads_audio_and_keeps_to_the_spans():
    line = _voice(150, seconds=2.0)
    other = _voice(260, seconds=2.0, seed=3)
    pcm = (np.concatenate((line, other)) * 32768).astype("<i2").tobytes()
    out = io.BytesIO()
    with wave.open(out, "wb") as target:
        target.setnchannels(1)
        target.setsampwidth(2)
        target.setframerate(RATE)
        target.writeframes(pcm)
    first_only = measure_wav(out.getvalue(), words=5, duration=2.0, spans=[(0.0, 2.0)])
    assert first_only.pitch_hz == pytest.approx(150, rel=0.05)
    assert measure_wav(b"not audio", words=1, duration=1.0) is None


def test_tone_is_stored_and_read_back():
    baselines = VoiceBaselines()
    for _ in range(2):
        baselines.add("c", _features(150))
    tone = baselines.judge("c", _features(190, level=0.3))
    again = VoiceTone.from_stored(tone.cue.value, tone.to_dict())
    assert again.cue == tone.cue
    assert again.loudness_change_db == pytest.approx(tone.loudness_change_db, abs=0.05)
    assert VoiceTone.from_stored(None, None) is None
    assert VoiceTone.from_stored("calm", {"pitch_hz": 1}) is None  # no loudness: unusable


def test_measuring_a_line_is_quick():
    import time

    samples = _voice(150, seconds=3.0)
    measure_voice(samples, RATE, words=8, duration=3.0)
    started = time.perf_counter()
    measure_voice(samples, RATE, words=8, duration=3.0)
    assert time.perf_counter() - started < 0.1


def test_features_without_pitch_still_judge_loudness():
    baselines = VoiceBaselines()
    quiet = VoiceFeatures(loudness_db=-30.0, speech_seconds=2.0, duration=2.0, words=5)
    for _ in range(2):
        baselines.add("c", quiet)
    tone = baselines.judge("c", VoiceFeatures(loudness_db=-24.0, speech_seconds=2.0, duration=2.0, words=5))
    assert tone.cue == VoiceCue.RAISED and tone.pitch_change_semitones is None
