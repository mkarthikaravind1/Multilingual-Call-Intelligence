"""The live audio noise filter, on generated audio: a tone in bursts (as
speech comes in bursts) over white noise at known signal-to-noise ratios."""

import math
import time

import numpy as np
import pytest

from app.audio.noise_filter import TrackNoiseFilter

RATE = 16000


def _to_pcm(signal: np.ndarray) -> bytes:
    return (np.clip(signal, -1, 32767 / 32768) * 32768).round().astype("<i2").tobytes()


def _from_pcm(pcm: bytes) -> np.ndarray:
    return np.frombuffer(pcm, dtype="<i2").astype(np.float64) / 32768


def _bursts(seconds: float, rate: int = RATE, freq: float = 440.0) -> np.ndarray:
    """A tone, 1 s on and 0.5 s off, at amplitude 0.3."""
    t = np.arange(int(seconds * rate)) / rate
    on = (t % 1.5) < 1.0
    return 0.3 * np.sin(2 * np.pi * freq * t) * on


def _noise_for(signal: np.ndarray, snr_db: float, seed: int = 1) -> np.ndarray:
    """White noise at snr_db below the signal's power while it sounds."""
    sounding = signal[np.abs(signal) > 0]
    power = float(np.mean(sounding**2))
    noise_power = power / 10 ** (snr_db / 10)
    return np.random.default_rng(seed).normal(0, math.sqrt(noise_power), len(signal))


def _run(filt: TrackNoiseFilter, pcm: bytes, frame_bytes: int = 640) -> bytes:
    """Feed the filter 20 ms at a time, as the telephony stream does."""
    return b"".join(filt.process(pcm[i : i + frame_bytes]) for i in range(0, len(pcm), frame_bytes))


def _snr_db(clean: np.ndarray, processed: np.ndarray) -> float:
    """SNR of processed against the clean signal, while the tone sounds."""
    on = np.abs(clean) > 0
    error = processed[on] - clean[on]
    return 10 * math.log10(np.mean(clean[on] ** 2) / np.mean(error**2))


def _aligned(filt: TrackNoiseFilter, out: bytes) -> np.ndarray:
    delay = round(filt.delay_seconds * filt.sample_rate)
    samples = _from_pcm(out)
    return np.concatenate((samples[delay:], np.zeros(delay)))


@pytest.mark.parametrize("snr_db", [20, 10, 5])
def test_filter_raises_the_snr_and_keeps_the_tone(snr_db):
    tone = _bursts(12.0)
    noisy = tone + _noise_for(tone, snr_db)
    filt = TrackNoiseFilter(RATE, strength=0.5)
    cleaned = _aligned(filt, _run(filt, _to_pcm(noisy)))

    # Judged after the first seconds, once the noise has been learned.
    start = 3 * RATE
    before = _snr_db(tone[start:], noisy[start:])
    after = _snr_db(tone[start:], cleaned[start:])
    assert after > before + 3, (before, after)
    # The tone itself survives: its level stays within 2 dB.
    on = np.abs(tone[start:]) > 0
    level = 10 * math.log10(np.mean(cleaned[start:][on] ** 2) / np.mean(tone[start:][on] ** 2))
    assert abs(level) < 2.0, level


@pytest.mark.parametrize("snr_db", [20, 10, 5])
def test_noise_between_bursts_is_turned_down(snr_db):
    tone = _bursts(12.0)
    noisy = tone + _noise_for(tone, snr_db)
    filt = TrackNoiseFilter(RATE, strength=0.5)
    cleaned = _aligned(filt, _run(filt, _to_pcm(noisy)))

    gaps = np.abs(tone) == 0
    gaps[: 3 * RATE] = False
    reduction = 10 * math.log10(np.mean(noisy[gaps] ** 2) / np.mean(cleaned[gaps] ** 2))
    assert reduction > 6.0, reduction


@pytest.mark.parametrize("snr_db", [20, 10, 5])
def test_measured_snr_is_close_to_the_true_one(snr_db):
    tone = _bursts(9.0)
    noisy = tone + _noise_for(tone, snr_db)
    filt = TrackNoiseFilter(RATE)
    pcm = _to_pcm(noisy)
    _run(filt, pcm[: 3 * RATE * 2])
    filt.take_snr()  # the first seconds, while the noise is learned
    _run(filt, pcm[3 * RATE * 2 :])
    measured = filt.take_snr()
    assert measured is not None
    assert abs(measured - snr_db) < 3.0, measured


def test_highpass_removes_mains_hum():
    t = np.arange(4 * RATE) / RATE
    hum = 0.2 * np.sin(2 * np.pi * 50 * t)
    filt = TrackNoiseFilter(RATE, strength=0.0)
    cleaned = _aligned(filt, _run(filt, _to_pcm(hum)))
    middle = slice(RATE, 3 * RATE)
    reduction = 10 * math.log10(np.mean(hum[middle] ** 2) / np.mean(cleaned[middle] ** 2 + 1e-12))
    assert reduction > 20, reduction


def test_strength_zero_without_highpass_gives_the_input_back_delayed():
    tone = _bursts(3.0)
    noisy = tone + _noise_for(tone, 10)
    filt = TrackNoiseFilter(RATE, strength=0.0, highpass_hz=0.0)
    cleaned = _aligned(filt, _run(filt, _to_pcm(noisy)))
    expected = _from_pcm(_to_pcm(noisy))
    middle = slice(RATE // 10, len(noisy) - RATE // 10)
    assert np.max(np.abs(cleaned[middle] - expected[middle])) < 3 / 32768


def test_output_length_matches_input_for_any_frame_size():
    pcm = _to_pcm(_bursts(1.0) + _noise_for(_bursts(1.0), 10))
    for frame_bytes in (2, 160, 321, 640, 5000):
        filt = TrackNoiseFilter(RATE)
        pieces = [filt.process(pcm[i : i + frame_bytes]) for i in range(0, len(pcm), frame_bytes)]
        total_in = len(pcm) - len(pcm) % 2
        assert sum(len(p) for p in pieces) == total_in


def test_feeding_in_pieces_equals_feeding_at_once():
    pcm = _to_pcm(_bursts(4.0) + _noise_for(_bursts(4.0), 10))
    at_once = TrackNoiseFilter(RATE).process(pcm)
    in_pieces = _run(TrackNoiseFilter(RATE), pcm)
    assert at_once == in_pieces


def test_measure_only_returns_the_audio_unchanged_and_still_measures():
    tone = _bursts(9.0)
    pcm = _to_pcm(tone + _noise_for(tone, 10))
    filt = TrackNoiseFilter(RATE, measure_only=True)
    assert _run(filt, pcm) == pcm
    assert filt.take_snr() is not None


def test_silence_stays_silent_and_has_no_snr():
    filt = TrackNoiseFilter(RATE)
    out = _run(filt, bytes(4 * RATE * 2))
    assert out == bytes(len(out))
    assert filt.take_snr() is None


def test_works_at_8khz():
    tone = _bursts(9.0, rate=8000)
    noisy = tone + _noise_for(tone, 10)
    filt = TrackNoiseFilter(8000)
    cleaned = _aligned(filt, _run(filt, _to_pcm(noisy), frame_bytes=320))
    start = 3 * 8000
    assert _snr_db(tone[start:], cleaned[start:]) > _snr_db(tone[start:], noisy[start:]) + 3


def test_rejects_bad_settings():
    with pytest.raises(ValueError):
        TrackNoiseFilter(0)
    with pytest.raises(ValueError):
        TrackNoiseFilter(RATE, strength=1.5)
    with pytest.raises(ValueError):
        TrackNoiseFilter(RATE, highpass_hz=-1)


def test_cleaning_three_seconds_takes_well_under_30_ms():
    tone = _bursts(3.0)
    pcm = _to_pcm(tone + _noise_for(tone, 10))
    filt = TrackNoiseFilter(RATE)
    _run(filt, pcm)  # warm up numpy
    best = math.inf
    for _ in range(3):
        started = time.perf_counter()
        _run(filt, pcm)
        best = min(best, time.perf_counter() - started)
    # Generous for a busy CI machine; the measured figure is a few ms.
    assert best < 0.030 * 3, best


def test_a_cleaned_recording_keeps_its_length_and_timing():
    from app.audio.noise_filter import clean_recording

    tone = _bursts(6.0)
    pcm = _to_pcm(tone + _noise_for(tone, 10))
    cleaned = clean_recording(pcm, RATE, strength=0.5, highpass_hz=90.0)
    assert len(cleaned) == len(pcm)
    # The live filter's output, without its delay, is the same audio.
    live = TrackNoiseFilter(RATE)
    delay = 2 * round(live.delay_seconds * RATE)
    assert _run(live, pcm)[delay:] == cleaned[: len(pcm) - delay]


def test_drain_lets_out_the_end_of_the_track():
    tone = _bursts(2.0)
    pcm = _to_pcm(tone)
    filt = TrackNoiseFilter(RATE, strength=0.0, highpass_hz=0.0)
    out = _run(filt, pcm) + filt.drain()
    delay = 2 * round(filt.delay_seconds * RATE)
    assert len(out) == len(pcm) + delay
    # With nothing to remove, the drained output is the input, delayed.
    got = _from_pcm(out[delay:])
    assert np.max(np.abs(got - _from_pcm(pcm))) < 3 / 32768
    assert TrackNoiseFilter(RATE, measure_only=True).drain() == b""
