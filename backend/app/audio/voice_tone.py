"""How a line sounds: its pitch, loudness and speaking rate, against the
same speaker earlier in the call.

People's natural voices differ (a high voice is not an angry one), so each
line is judged against the speaker's own baseline, the median of their
earlier lines, and turned into a simple cue:

- calm: about as usual;
- raised: clearly higher pitched or louder than usual;
- agitated: at least two strong signs at once (much higher pitch, much
  louder, much faster, or a much wider pitch swing).

The numbers stay with the cue, for inspection. The words of the line
remain what its tone is judged from (see the sentiment analysis); this
only adds how it was said. numpy only, a few ms per line on the CPU.
"""

from __future__ import annotations

import io
import math
import statistics
import wave
from collections import deque
from dataclasses import dataclass, replace

import numpy as np

from app.domain.voice_tone import VoiceCue, VoiceTone


# Pitch is looked for between these (Hz): low male to high female speech.
_MIN_PITCH_HZ = 75.0
_MAX_PITCH_HZ = 400.0
_FRAME_SECONDS = 0.04
_HOP_SECONDS = 0.01
# A frame is speech when louder than this (dBFS) and within this much of
# the line's loudest frame.
_SILENCE_DBFS = -50.0
_SPEECH_RANGE_DB = 30.0
# A frame is voiced (has a pitch) when its normalised autocorrelation at
# the pitch period reaches this.
_VOICED_CORRELATION = 0.5
# Of the autocorrelation peaks, the shortest period within this share of
# the highest is the pitch (a period's multiples correlate nearly as well).
_PEAK_SHARE = 0.9
# Too little of a line to judge: less speech, or less voiced speech for
# a pitch, than this (seconds).
MIN_SPEECH_SECONDS = 0.6
_MIN_VOICED_SECONDS = 0.3
# Speaking rate is only compared for lines of at least this many words
# and seconds: on shorter ones it is mostly chance.
_MIN_RATE_WORDS = 4
_MIN_RATE_SECONDS = 1.0
# A baseline needs this many earlier lines; at most this many count.
MIN_BASELINE_LINES = 2
_BASELINE_LINES = 20

# Raised: either of these above the speaker's usual.
RAISED_PITCH_SEMITONES = 2.0
RAISED_LOUDNESS_DB = 4.0
# Agitated: at least two of these.
AGITATED_PITCH_SEMITONES = 3.0
AGITATED_LOUDNESS_DB = 6.0
AGITATED_RATE_RATIO = 1.25
AGITATED_RANGE_RATIO = 1.5


@dataclass(frozen=True)
class VoiceFeatures:
    """What one line (or part of one) sounds like."""

    loudness_db: float
    speech_seconds: float
    # Seconds of the line, as transcribed, and its words: the speaking rate.
    duration: float
    words: int
    # The pitch's median and its 10th and 90th percentiles (Hz); None
    # when too little of the line was voiced.
    pitch_hz: float | None = None
    pitch_low_hz: float | None = None
    pitch_high_hz: float | None = None
    voiced_seconds: float = 0.0

    @property
    def pitch_range_semitones(self) -> float | None:
        if self.pitch_low_hz is None or self.pitch_high_hz is None:
            return None
        return 12.0 * math.log2(self.pitch_high_hz / self.pitch_low_hz)

    @property
    def speaking_rate(self) -> float | None:
        """Words per second."""
        return self.words / self.duration if self.duration > 0 else None

    @property
    def rate_is_reliable(self) -> bool:
        return self.words >= _MIN_RATE_WORDS and self.duration >= _MIN_RATE_SECONDS

    def combined_with(self, later: "VoiceFeatures") -> "VoiceFeatures":
        """This part of a line and the part that carries it on, as one."""
        speech = self.speech_seconds + later.speech_seconds
        loudness = _power_db(
            (
                self.speech_seconds * _db_power(self.loudness_db)
                + later.speech_seconds * _db_power(later.loudness_db)
            )
            / speech
        )
        voiced = self.voiced_seconds + later.voiced_seconds
        pitched = [f for f in (self, later) if f.pitch_hz is not None]
        pitch = low = high = None
        if pitched:
            weights = [f.voiced_seconds for f in pitched]
            pitch = 2 ** (
                sum(w * math.log2(f.pitch_hz) for w, f in zip(weights, pitched)) / sum(weights)
            )
            low = min(f.pitch_low_hz for f in pitched)
            high = max(f.pitch_high_hz for f in pitched)
        return VoiceFeatures(
            loudness_db=loudness,
            speech_seconds=speech,
            duration=self.duration + later.duration,
            words=self.words + later.words,
            pitch_hz=pitch,
            pitch_low_hz=low,
            pitch_high_hz=high,
            voiced_seconds=voiced,
        )


def measure_voice(
    samples: np.ndarray, sample_rate: int, *, words: int, duration: float
) -> VoiceFeatures | None:
    """The features of one speaker's audio (float samples in -1..1); None
    when it holds too little speech to judge."""
    frame = int(_FRAME_SECONDS * sample_rate)
    hop = int(_HOP_SECONDS * sample_rate)
    if sample_rate <= 0 or len(samples) < frame:
        return None
    count = 1 + (len(samples) - frame) // hop
    frames = np.lib.stride_tricks.sliding_window_view(samples, frame)[::hop][:count]
    power = np.mean(frames**2, axis=1)
    level = 10 * np.log10(np.maximum(power, 1e-12))
    speech = (level > _SILENCE_DBFS) & (level > level.max() - _SPEECH_RANGE_DB)
    speech_seconds = float(speech.sum()) * _HOP_SECONDS
    if speech_seconds < MIN_SPEECH_SECONDS:
        return None
    loudness = _power_db(float(np.mean(power[speech])))
    pitches = _frame_pitches(frames[speech], sample_rate)
    features = VoiceFeatures(
        loudness_db=loudness,
        speech_seconds=speech_seconds,
        duration=max(duration, 0.0),
        words=max(words, 0),
        voiced_seconds=len(pitches) * _HOP_SECONDS,
    )
    if features.voiced_seconds < _MIN_VOICED_SECONDS:
        return features
    low, middle, high = np.percentile(pitches, [10, 50, 90])
    return replace(
        features, pitch_hz=float(middle), pitch_low_hz=float(low), pitch_high_hz=float(high)
    )


def measure_wav(
    wav: bytes,
    *,
    words: int,
    duration: float,
    spans: list[tuple[float, float]] | None = None,
) -> VoiceFeatures | None:
    """measure_voice on 16-bit mono WAV audio, only within spans (seconds
    from its start) when given."""
    try:
        with wave.open(io.BytesIO(wav), "rb") as source:
            if source.getsampwidth() != 2 or source.getnchannels() != 1:
                return None
            rate = source.getframerate()
            pcm = source.readframes(source.getnframes())
    except (wave.Error, EOFError):
        return None
    samples = np.frombuffer(pcm[: len(pcm) - len(pcm) % 2], dtype="<i2").astype(np.float64) / 32768
    if spans is not None:
        pieces = [
            samples[max(int(start * rate), 0) : max(int(end * rate), 0)]
            for start, end in spans
            if end > start
        ]
        samples = np.concatenate(pieces) if pieces else np.empty(0)
    return measure_voice(samples, rate, words=words, duration=duration)


class VoiceBaselines:
    """Each speaker's usual voice in one call, from their earlier lines."""

    def __init__(self) -> None:
        self._lines: dict[str, deque[VoiceFeatures]] = {}

    def judge(self, speaker: str, features: VoiceFeatures) -> VoiceTone:
        """The line's tone against the speaker's lines so far (not adding
        it: see add)."""
        earlier = list(self._lines.get(speaker, ()))
        tone = VoiceTone(
            cue=None,
            pitch_hz=features.pitch_hz,
            pitch_range_semitones=features.pitch_range_semitones,
            loudness_db=features.loudness_db,
            speaking_rate=features.speaking_rate,
        )
        if len(earlier) < MIN_BASELINE_LINES:
            return tone
        loudness_change = features.loudness_db - statistics.median(f.loudness_db for f in earlier)
        pitch_change = range_ratio = rate_ratio = None
        pitched = [f for f in earlier if f.pitch_hz is not None]
        if features.pitch_hz is not None and len(pitched) >= MIN_BASELINE_LINES:
            usual = statistics.median(math.log2(f.pitch_hz) for f in pitched)
            pitch_change = 12.0 * (math.log2(features.pitch_hz) - usual)
            usual_range = statistics.median(f.pitch_range_semitones for f in pitched)
            if usual_range > 0.5:
                range_ratio = features.pitch_range_semitones / usual_range
        timed = [f for f in earlier if f.rate_is_reliable]
        if features.rate_is_reliable and len(timed) >= MIN_BASELINE_LINES:
            usual_rate = statistics.median(f.speaking_rate for f in timed)
            if usual_rate > 0:
                rate_ratio = features.speaking_rate / usual_rate
        return replace(
            tone,
            cue=_cue(pitch_change, loudness_change, rate_ratio, range_ratio),
            pitch_change_semitones=pitch_change,
            loudness_change_db=loudness_change,
            rate_ratio=rate_ratio,
        )

    def add(self, speaker: str, features: VoiceFeatures) -> None:
        self._lines.setdefault(speaker, deque(maxlen=_BASELINE_LINES)).append(features)


def _cue(
    pitch_change: float | None,
    loudness_change: float,
    rate_ratio: float | None,
    range_ratio: float | None,
) -> VoiceCue:
    strong = sum(
        (
            pitch_change is not None and pitch_change >= AGITATED_PITCH_SEMITONES,
            loudness_change >= AGITATED_LOUDNESS_DB,
            rate_ratio is not None and rate_ratio >= AGITATED_RATE_RATIO,
            range_ratio is not None and range_ratio >= AGITATED_RANGE_RATIO,
        )
    )
    if strong >= 2:
        return VoiceCue.AGITATED
    if (
        pitch_change is not None and pitch_change >= RAISED_PITCH_SEMITONES
    ) or loudness_change >= RAISED_LOUDNESS_DB:
        return VoiceCue.RAISED
    return VoiceCue.CALM


def _frame_pitches(frames: np.ndarray, sample_rate: int) -> np.ndarray:
    """The pitch (Hz) of each voiced frame."""
    if len(frames) == 0:
        return np.empty(0)
    n = frames.shape[1]
    centred = frames - frames.mean(axis=1, keepdims=True)
    spectrum = np.fft.rfft(centred * np.hanning(n), n=2 * n, axis=1)
    correlation = np.fft.irfft(np.abs(spectrum) ** 2, axis=1)[:, :n]
    energy = correlation[:, :1]
    usable = energy[:, 0] > 1e-9
    correlation = correlation[usable] / energy[usable]
    shortest = int(sample_rate / _MAX_PITCH_HZ)
    longest = min(int(sample_rate / _MIN_PITCH_HZ), n - 2)
    window = correlation[:, shortest : longest + 1]
    best = window.max(axis=1)
    pitches = []
    for row, peak in zip(window, best):
        if peak < _VOICED_CORRELATION:
            continue
        # The shortest period that is a local peak near the best one.
        candidates = np.flatnonzero(
            (row >= _PEAK_SHARE * peak)
            & (row >= np.roll(row, 1))
            & (row >= np.roll(row, -1))
        )
        index = int(candidates[0]) if len(candidates) else int(np.argmax(row))
        lag = index + shortest
        # Between samples: the top of a parabola through the peak.
        if 0 < index < len(row) - 1:
            a, b, c = row[index - 1], row[index], row[index + 1]
            denominator = a - 2 * b + c
            if denominator < 0:
                lag += 0.5 * (a - c) / denominator
        pitches.append(sample_rate / lag)
    return np.asarray(pitches)


def _power_db(power: float) -> float:
    return 10.0 * math.log10(max(power, 1e-12))


def _db_power(db: float) -> float:
    return 10 ** (db / 10)


