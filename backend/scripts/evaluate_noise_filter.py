"""Measure what the live noise filter does to transcription (WER and CER),
on clean recordings and on the same recordings with background noise added.

    python -m scripts.evaluate_noise_filter ../test-audio/

(from backend/; calls the real ASR in .env, so it costs Sarvam credits:
each recording is transcribed seven times). Nothing is played aloud.

Each recording is transcribed as a live call is (cut at pauses, chunk by
chunk, with the language lock), clean and with noise mixed in at --snr
levels (10 and 5 dB by default), each with the filter off and on. Noise is
pink-ish (more energy low down, like room, traffic or fan noise), at that
many dB below the speech while someone speaks.

The reference is <name>.txt next to the recording when there is one (true
accuracy). Without one it is the recording transcribed whole after the
call (long windows, the clean audio, no filter): the numbers then say how
far each version drifts from the best transcript the system makes of the
clean audio, not how accurate it is.

Also reported: the filter's CPU time per 3 s of audio, and how long the
voice-tone measurement takes per chunk.
"""

import argparse
import math
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

from app.audio.noise_filter import TrackNoiseFilter
from app.audio.voice_tone import measure_voice
from app.composition.providers import create_asr_provider
from app.core.config import get_settings
from app.services.language_lock import LanguageLock
from scripts.evaluate_transcription import (
    _AUDIO_SUFFIXES,
    Score,
    load_pcm,
    score,
    transcribe_live,
    transcribe_post,
)

RATE = 16000


class _TimedFilter(TrackNoiseFilter):
    """A filter that adds up the time it spends."""

    seconds = 0.0
    audio_bytes = 0

    def process(self, pcm: bytes) -> bytes:
        started = time.perf_counter()
        try:
            return super().process(pcm)
        finally:
            type(self).seconds += time.perf_counter() - started
            type(self).audio_bytes += len(pcm)


def add_noise(pcm: bytes, snr_db: float, seed: int = 7) -> bytes:
    """pcm with pink-ish noise snr_db below its speech."""
    speech = np.frombuffer(pcm, dtype="<i2").astype(np.float64) / 32768
    frame = RATE // 50
    frames = speech[: len(speech) // frame * frame].reshape(-1, frame)
    power = np.mean(frames**2, axis=1)
    loud = power > np.max(power) * 10 ** (-40 / 10)
    speech_power = float(np.mean(power[loud]))
    white = np.random.default_rng(seed).normal(size=len(speech))
    # Pink-ish: each octave a little weaker (1/f in power), shaped in the
    # frequency domain.
    spectrum = np.fft.rfft(white)
    freqs = np.fft.rfftfreq(len(white), 1 / RATE)
    spectrum[1:] /= np.sqrt(freqs[1:] / freqs[1])
    spectrum[0] = 0
    noise = np.fft.irfft(spectrum, n=len(white))
    noise *= math.sqrt(speech_power / 10 ** (snr_db / 10) / np.mean(noise**2))
    mixed = np.clip(speech + noise, -1, 32767 / 32768)
    return (mixed * 32768).round().astype("<i2").tobytes()


def _live(asr, pcm: bytes, filtered: bool, strength: float) -> str:
    settings = get_settings()
    lock = LanguageLock(settings.asr_language_lock_after, settings.asr_language_unlock_after)
    cleaner = (
        _TimedFilter(RATE, strength=strength, highpass_hz=settings.audio_highpass_hz)
        if filtered
        else None
    )
    text, _ = transcribe_live(asr, pcm, RATE, lock, cleaner=cleaner)
    return text


def _voice_timing(pcm: bytes) -> float:
    """Milliseconds to measure the voice of a 3 s stretch."""
    samples = np.frombuffer(pcm, dtype="<i2").astype(np.float64) / 32768
    piece = samples[RATE * 5 : RATE * 8] if len(samples) > RATE * 8 else samples[: RATE * 3]
    measure_voice(piece, RATE, words=8, duration=3.0)
    started = time.perf_counter()
    for _ in range(5):
        measure_voice(piece, RATE, words=8, duration=3.0)
    return (time.perf_counter() - started) / 5 * 1000


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("folder", type=Path)
    parser.add_argument("--snr", type=float, nargs="*", default=[10.0, 5.0])
    parser.add_argument("--strength", type=float, default=None, help="default: the setting")
    parser.add_argument("--show-text", action="store_true")
    args = parser.parse_args(argv)

    recordings = sorted(p for p in args.folder.iterdir() if p.suffix.lower() in _AUDIO_SUFFIXES)
    if not recordings:
        print(f"No recordings in {args.folder}.", file=sys.stderr)
        return 1
    settings = get_settings()
    strength = settings.audio_noise_reduction_strength if args.strength is None else args.strength
    asr = create_asr_provider(settings)
    conditions = [("clean", None)] + [(f"{snr:g} dB", snr) for snr in args.snr]
    columns = [(name, filtered) for name, _ in conditions for filtered in (False, True)]
    totals = {column: Score(0, 0, 0, 0) for column in columns}
    voice_ms: list[float] = []

    header = " ".join(f"{name + (' +filter' if f else ''):>18}" for name, f in columns)
    print(f"strength {strength}, high-pass {settings.audio_highpass_hz} Hz")
    print(f"{'recording':28} {'ref':4} {header}")
    for path in recordings:
        pcm = load_pcm(path, RATE)
        reference_file = path.with_suffix(".txt")
        if reference_file.exists():
            reference, kind = reference_file.read_text(encoding="utf-8"), "txt"
        else:
            reference = transcribe_post(asr, pcm, RATE, None, settings.post_call_retranscription_window_seconds)
            kind = "post"
        audio = {name: pcm if snr is None else add_noise(pcm, snr) for name, snr in conditions}
        with ThreadPoolExecutor(max_workers=len(columns)) as pool:
            texts = dict(
                zip(
                    columns,
                    pool.map(lambda c: _live(asr, audio[c[0]], c[1], strength), columns),
                )
            )
        scores = {column: score(reference, texts[column]) for column in columns}
        for column in columns:
            totals[column] += scores[column]
        voice_ms.append(_voice_timing(pcm))
        print(
            f"{path.stem[:28]:28} {kind:4} "
            + " ".join(f"{s.wer:>8.1%} / {s.cer:<7.1%}" for s in scores.values()),
            flush=True,
        )
        if args.show_text:
            print(f"    reference  {reference}")
            for column in columns:
                print(f"    {column[0]:6}{' +f' if column[1] else '   '} {texts[column]}")

    print(f"{'ALL':28} {'':4} " + " ".join(f"{s.wer:>8.1%} / {s.cer:<7.1%}" for s in totals.values()))
    seconds = _TimedFilter.audio_bytes / (2 * RATE)
    if seconds:
        print(
            f"filter CPU: {_TimedFilter.seconds / seconds * 3 * 1000:.1f} ms per 3 s of audio "
            f"({seconds:.0f} s filtered)"
        )
    print(f"voice tone: {sum(voice_ms) / len(voice_ms):.1f} ms per 3 s line")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
