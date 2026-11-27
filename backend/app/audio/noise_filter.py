"""Cleaning one track of live call audio before speech-to-text.

A TrackNoiseFilter takes the track's 16-bit mono PCM as it arrives, in
frames of any size, and gives back the same number of samples, cleaned:

- a high-pass (about 90 Hz) takes out mains hum and rumble;
- light spectral noise reduction takes out steady background noise (fans,
  traffic, line hiss). The noise is estimated from the quietest frames of
  the call so far, so it follows the line as it changes.

Both are done on a short-time spectrum (32 ms frames, half overlapping,
added back together), so a track can be cleaned 20 ms at a time without a
click where frames join. The output lags the input by one spectrum frame
(32 ms); nothing else changes length or timing.

The filter also measures each stretch's signal-to-noise ratio on the audio
as it came in (before cleaning), for the poor-audio alert. With cleaning
off, measure_only=True keeps the measurement and returns the audio as it
was, byte for byte.

numpy only, on the CPU: about 2-3 ms of work per second of 16 kHz audio.
"""

from __future__ import annotations

import math
from collections import deque

import numpy as np

# One spectrum frame, in seconds; rounded to a power of two in samples.
_FRAME_SECONDS = 0.032
# The quietest share of recent frames that tells what the noise is.
_QUIET_SHARE = 15.0  # percent
# How many recent frames that share is taken from (about 30 s), and how
# often it is worked out again.
_ENERGY_HISTORY_FRAMES = 1875
_QUIET_LEVEL_EVERY = 25
# Frames before the quiet level is trusted; until then every frame updates
# the noise estimate quickly (the call starts with whatever the line has).
_WARMUP_FRAMES = 10
# How quickly the noise estimate follows a quiet frame (0: at once).
_NOISE_SMOOTHING = 0.9
# A frame this much above the noise (in power) counts as speech for the
# signal-to-noise measurement: 6 dB.
_SPEECH_ABOVE_NOISE = 4.0
# A stretch needs this many speech frames for its signal-to-noise ratio.
_MIN_SPEECH_FRAMES = 5
# The most a frame's gain may fall from the last one's (keeps the
# reduction from fluttering, the "musical noise" of spectral subtraction).
_GAIN_RELEASE = 0.6
# The width over which the high-pass rises from nothing to full.
_HIGHPASS_RAMP_HZ = 20.0
_EPS = 1e-10


class TrackNoiseFilter:
    """Cleans (and measures) one track of a call. Not thread-safe: one per
    track, fed in order."""

    def __init__(
        self,
        sample_rate: int,
        *,
        strength: float = 0.5,
        highpass_hz: float = 90.0,
        measure_only: bool = False,
    ) -> None:
        if sample_rate <= 0:
            raise ValueError("sample_rate must be positive.")
        if not 0.0 <= strength <= 1.0:
            raise ValueError("strength must be between 0 and 1.")
        if highpass_hz < 0:
            raise ValueError("highpass_hz must not be negative.")
        self.sample_rate = sample_rate
        self.measure_only = measure_only
        self._n = 2 ** round(math.log2(_FRAME_SECONDS * sample_rate))
        self._hop = self._n // 2
        # Square-root Hann on the way in and out: at half overlap the two
        # add back to exactly 1, so unchanged spectra give the input back.
        hann = 0.5 - 0.5 * np.cos(2 * np.pi * np.arange(self._n) / self._n)
        self._window = np.sqrt(hann)
        freqs = np.fft.rfftfreq(self._n, 1.0 / sample_rate)
        if highpass_hz > 0:
            start = highpass_hz - _HIGHPASS_RAMP_HZ
            self._highpass = np.clip((freqs - start) / _HIGHPASS_RAMP_HZ, 0.0, 1.0)
        else:
            self._highpass = np.ones_like(freqs)
        # The bins the measurement looks at: what is left after the high-pass.
        self._band = self._highpass > 0.5
        # Strength 0: no reduction at all; 1: subtract twice the noise,
        # down to a floor 30 dB under.
        self._oversubtract = 2.0 * strength
        self._gain_floor = 10 ** (-30.0 * strength / 20.0)
        # Input not yet in a full frame, starting with half a frame of
        # silence so the first frame overlaps something.
        self._input = np.zeros(self._n - self._hop, dtype=np.float64)
        # Overlap-add of the frames processed so far.
        self._overlap = np.zeros(self._n, dtype=np.float64)
        # Cleaned samples not handed out yet, starting with half a frame of
        # silence: with the half frame above, the output lags by one frame.
        self._output = np.zeros(self._hop, dtype=np.float64)
        self._noise: np.ndarray | None = None
        self._last_gain = np.ones_like(freqs)
        self._energies: deque[float] = deque(maxlen=_ENERGY_HISTORY_FRAMES)
        self._quiet_level = math.inf
        self._frames = 0
        self._speech_energy = 0.0
        self._speech_frames = 0
        self._odd_byte = b""

    @property
    def delay_seconds(self) -> float:
        return self._n / self.sample_rate

    def process(self, pcm: bytes) -> bytes:
        """Clean the next piece of the track: as many samples back as went
        in (bar an odd trailing byte, carried to the next call). With
        measure_only, the input itself."""
        data = self._odd_byte + pcm
        whole = len(data) - len(data) % 2
        self._odd_byte = data[whole:]
        if whole == 0:
            return b"" if not self.measure_only else pcm
        samples = np.frombuffer(data[:whole], dtype="<i2").astype(np.float64) / 32768.0
        self._input = np.concatenate((self._input, samples))
        produced: list[np.ndarray] = []
        while len(self._input) >= self._n:
            produced.append(self._frame(self._input[: self._n]))
            self._input = self._input[self._hop :]
        if self.measure_only:
            return pcm
        if produced:
            self._output = np.concatenate((self._output, *produced))
        out, self._output = self._output[: len(samples)], self._output[len(samples) :]
        return (np.clip(out, -1.0, 32767 / 32768) * 32768.0).round().astype("<i2").tobytes()

    def drain(self) -> bytes:
        """The end of the track: the cleaned audio still held back by the
        delay (one frame's worth). Empty with measure_only, which holds
        nothing back."""
        if self.measure_only:
            return b""
        delay = round(self.delay_seconds * self.sample_rate)
        return self.process(bytes(2 * delay))

    def take_snr(self) -> float | None:
        """The signal-to-noise ratio (dB) of the speech since the last call,
        as it came in; None when there was too little speech, or no noise
        estimate yet. Resets the measurement."""
        frames, energy = self._speech_frames, self._speech_energy
        self._speech_frames, self._speech_energy = 0, 0.0
        if frames < _MIN_SPEECH_FRAMES or self._noise is None:
            return None
        noise = float(np.mean(self._noise[self._band]))
        if noise <= _EPS:
            return None
        # Speech frames carry the noise too: take it out of their power.
        return _power_db(max(energy / frames / noise - 1.0, 1e-3))

    def _frame(self, frame: np.ndarray) -> np.ndarray:
        spectrum = np.fft.rfft(frame * self._window)
        power = spectrum.real**2 + spectrum.imag**2
        energy = float(np.mean(power[self._band]))
        self._learn_noise(power, energy)
        if self._noise is not None and energy > _SPEECH_ABOVE_NOISE * float(
            np.mean(self._noise[self._band])
        ):
            self._speech_energy += energy
            self._speech_frames += 1
        if self.measure_only:
            return np.empty(0)
        gain = self._highpass * self._reduction(power)
        cleaned = np.fft.irfft(spectrum * gain, n=self._n) * self._window
        self._overlap += cleaned
        out = self._overlap[: self._hop].copy()
        self._overlap = np.concatenate((self._overlap[self._hop :], np.zeros(self._hop)))
        return out

    def _learn_noise(self, power: np.ndarray, energy: float) -> None:
        self._frames += 1
        self._energies.append(energy)
        if self._frames % _QUIET_LEVEL_EVERY == 0 or self._frames == _WARMUP_FRAMES:
            self._quiet_level = float(np.percentile(self._energies, _QUIET_SHARE))
        warming_up = self._frames <= _WARMUP_FRAMES
        if self._noise is None:
            self._noise = power.copy()
        elif warming_up:
            self._noise = np.minimum(self._noise, power) * 0.5 + self._noise * 0.5
        elif energy <= self._quiet_level:
            self._noise = _NOISE_SMOOTHING * self._noise + (1 - _NOISE_SMOOTHING) * power

    def _reduction(self, power: np.ndarray) -> np.ndarray:
        if self._oversubtract == 0.0 or self._noise is None:
            return np.ones_like(power)
        gain = 1.0 - self._oversubtract * self._noise / np.maximum(power, _EPS)
        gain = np.maximum(gain, self._gain_floor)
        # Neighbouring bins together, so single bins do not flicker.
        gain[1:-1] = 0.25 * gain[:-2] + 0.5 * gain[1:-1] + 0.25 * gain[2:]
        gain = np.maximum(gain, _GAIN_RELEASE * self._last_gain)
        self._last_gain = gain
        return gain


def _power_db(power: float) -> float:
    return 10.0 * math.log10(max(power, _EPS))


def cleaner_for(sample_rate: int, settings) -> TrackNoiseFilter | None:
    """The cleaner one track of a live call gets: a filter when
    AUDIO_NOISE_FILTER_ENABLED is on, a measurement only when just the
    noisy-line alert wants one, else none (the audio as before)."""
    if settings.audio_noise_filter_enabled:
        return TrackNoiseFilter(
            sample_rate,
            strength=min(max(float(settings.audio_noise_reduction_strength), 0.0), 1.0),
            highpass_hz=max(float(settings.audio_highpass_hz), 0.0),
        )
    if settings.alert_poor_audio_snr_below_db > 0:
        return TrackNoiseFilter(sample_rate, measure_only=True)
    return None


def clean_recording(pcm: bytes, sample_rate: int, *, strength: float, highpass_hz: float) -> bytes:
    """A whole recorded track cleaned as the live filter would, without its
    delay: the same length, and every sound at the same time as before."""
    filt = TrackNoiseFilter(sample_rate, strength=strength, highpass_hz=highpass_hz)
    delay_bytes = 2 * round(filt.delay_seconds * sample_rate)
    pcm = pcm[: len(pcm) - len(pcm) % 2]
    cleaned = filt.process(pcm) + filt.process(bytes(delay_bytes))
    return cleaned[delay_bytes:]
