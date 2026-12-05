import io
import wave
from dataclasses import dataclass
from typing import Protocol

from app.ai.asr.provider import ASRResult
from app.services import pcm_audio


class AudioCleaner(Protocol):
    """Cleans a track's audio as it arrives (see TrackNoiseFilter)."""

    def process(self, pcm: bytes) -> bytes: ...

    def take_snr(self) -> float | None: ...

    def drain(self) -> bytes: ...


class TelephonyAudioBufferError(Exception):
    pass


@dataclass(frozen=True)
class BufferedAudioChunk:
    audio: bytes  # WAV bytes, ready for the existing ASR pipeline
    start_time: float
    end_time: float
    # The chunk ends in a pause (pause_seconds of silence), whether that
    # pause triggered the flush or the time limit was reached during it.
    ends_on_pause: bool = False
    # The chunk's speech carries straight on from the previous chunk's
    # speech: no pause in between, so the time limit cut a sentence.
    continues_previous: bool = False
    # Any audio above the silence level. Always True with pause detection
    # off (nothing is measured then).
    has_speech: bool = True
    # The chunk's text, when the streaming recogniser already heard it
    # (times count from the start of the chunk).
    transcribed: ASRResult | None = None
    # The speech's signal-to-noise ratio in dB, as it came in; None when
    # not measured (no cleaner, or too little speech).
    snr_db: float | None = None

    @property
    def duration(self) -> float:
        return self.end_time - self.start_time


class TelephonyAudioBuffer:
    """Accumulates raw 16-bit PCM audio for one call's live media stream
    and flushes it into WAV chunks for the existing ASR pipeline.
    Provider-agnostic: works on decoded PCM16 mono audio, regardless of
    which TelephonyProvider produced it, and tracks frame sequence numbers
    to drop duplicate/out-of-order/replayed frames.

    A chunk is flushed when the speaker pauses (at least min_speech_seconds
    of speech followed by pause_seconds below silence_rms), so the
    transcript follows the speech closely and words are not cut in half;
    flush_after_seconds is the upper limit. pause_seconds=0 turns pause
    detection off (fixed-length chunks). Audio is never dropped: if no
    pause is recognised, chunks simply reach the upper limit.

    Each chunk records whether it ends on a pause and whether its speech
    continues the previous chunk's (a pause can straddle a time-limit cut),
    so speech cut by the time limit can be joined back into one utterance.
    With pause detection off, chunks never continue one another.

    A cleaner, when given, cleans each frame accepted (after the duplicate
    check, before pause detection) and measures each chunk's
    signal-to-noise ratio.
    """

    def __init__(
        self,
        sample_rate: int,
        flush_after_seconds: float,
        sample_width_bytes: int = 2,
        channels: int = 1,
        pause_seconds: float = 0.0,
        min_speech_seconds: float = 1.0,
        silence_rms: int = 350,
        start_time: float = 0.0,
        cleaner: AudioCleaner | None = None,
    ) -> None:
        if sample_rate <= 0:
            raise TelephonyAudioBufferError("sample_rate must be positive.")
        if flush_after_seconds <= 0:
            raise TelephonyAudioBufferError("flush_after_seconds must be positive.")
        if pause_seconds < 0 or min_speech_seconds < 0 or silence_rms < 0:
            raise TelephonyAudioBufferError("Pause detection settings must not be negative.")

        self._sample_rate = sample_rate
        self._sample_width = sample_width_bytes
        self._channels = channels
        self._bytes_per_second = sample_rate * sample_width_bytes * channels
        self._flush_after_bytes = int(flush_after_seconds * self._bytes_per_second)
        self._pending = bytearray()
        # Where in the stream this buffer's audio begins (not 0 when it
        # takes over part-way, see the streaming recogniser's fallback).
        self._elapsed_seconds = start_time
        self._last_sequence: int | None = None
        self._pause_bytes = int(pause_seconds * self._bytes_per_second)
        self._min_speech_bytes = int(min_speech_seconds * self._bytes_per_second)
        self._silence_rms = silence_rms
        self._speech_bytes = 0
        self._trailing_silence_bytes = 0
        # Silence since the last speech, across flushes; the stream starts
        # as if after a pause.
        self._silence_run_bytes = self._pause_bytes
        self._chunk_has_speech = False
        self._continues_previous = False
        self._cleaner = cleaner

    def accept(self, sequence: int | None, audio: bytes, *, clean: bool = True) -> bool:
        """Append a frame's audio unless it's a duplicate or out-of-order
        replay of one already seen. Returns False if the frame was dropped.
        clean=False: the audio was cleaned already."""
        if sequence is not None and self._last_sequence is not None and sequence <= self._last_sequence:
            return False
        if sequence is not None:
            self._last_sequence = sequence
        if audio and clean and self._cleaner is not None:
            audio = self._cleaner.process(audio)
        if audio:
            self._pending.extend(audio)
            self._track_speech(audio)
        return True

    def drain_cleaner(self) -> None:
        """The stream ends: take in what the cleaner still holds back (its
        delay), so the end of the speech is not lost."""
        if self._cleaner is None:
            return
        tail = self._cleaner.drain()
        if tail:
            self._pending.extend(tail)
            self._track_speech(tail)

    def should_flush(self) -> bool:
        if len(self._pending) >= self._flush_after_bytes:
            return True
        return (
            self._pause_bytes > 0
            and self._chunk_has_speech
            and self._speech_bytes >= self._min_speech_bytes
            and self._trailing_silence_bytes >= self._pause_bytes
        )

    def _track_speech(self, audio: bytes) -> None:
        if not self._pause_bytes:
            return
        try:
            loud = pcm_audio.rms(audio) >= self._silence_rms
        except pcm_audio.PcmError:
            return  # odd-sized frame: leave the counters as they are
        if loud:
            if not self._chunk_has_speech:
                self._chunk_has_speech = True
                self._continues_previous = self._silence_run_bytes < self._pause_bytes
            self._speech_bytes += len(audio)
            self._trailing_silence_bytes = 0
            self._silence_run_bytes = 0
        else:
            self._trailing_silence_bytes += len(audio)
            self._silence_run_bytes += len(audio)

    def flush(self, *, force: bool = False) -> BufferedAudioChunk | None:
        if not self._pending:
            return None
        if not force and not self.should_flush():
            return None

        data = bytes(self._pending)
        ends_on_pause = self._pause_bytes > 0 and self._trailing_silence_bytes >= self._pause_bytes
        continues_previous = self._continues_previous
        has_speech = self._chunk_has_speech or not self._pause_bytes
        self._pending.clear()
        if ends_on_pause or not self._pause_bytes:
            self._speech_bytes = 0
        # else: the time limit cut a sentence, so its speech so far still
        # counts and the pause that ends it flushes at once (min_speech
        # counts the sentence, not just the part after the cut).
        self._trailing_silence_bytes = 0
        self._chunk_has_speech = False
        self._continues_previous = False

        start_time = self._elapsed_seconds
        duration = len(data) / self._bytes_per_second
        end_time = start_time + duration
        self._elapsed_seconds = end_time

        return BufferedAudioChunk(
            audio=encode_wav(data, self._sample_rate, self._sample_width, self._channels),
            start_time=start_time,
            end_time=end_time,
            ends_on_pause=ends_on_pause,
            continues_previous=continues_previous,
            has_speech=has_speech,
            snr_db=self._cleaner.take_snr() if self._cleaner is not None else None,
        )


def encode_wav(pcm: bytes, sample_rate: int, sample_width: int = 2, channels: int = 1) -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as target:
        target.setnchannels(channels)
        target.setsampwidth(sample_width)
        target.setframerate(sample_rate)
        target.writeframes(pcm)
    return buffer.getvalue()


# The speech recogniser takes 16 kHz at most; anything finer is wasted on it.
MAX_PROCESSING_SAMPLE_RATE = 16000


class Downsampler:
    """Brings a stream sampled above 16 kHz (24, 32, 44.1 or 48 kHz) down
    to 16 kHz as it arrives: 16-bit mono PCM in, 16-bit mono PCM out. A
    stream at 16 kHz or below passes through untouched. Each track keeps
    its own state, so frames can be converted one at a time without a
    click where they join."""

    def __init__(
        self, source_rate: int, target_rate: int = MAX_PROCESSING_SAMPLE_RATE
    ) -> None:
        if source_rate <= 0:
            raise TelephonyAudioBufferError("sample_rate must be positive.")
        self.source_rate = source_rate
        # The rate everything after this works at.
        self.rate = min(source_rate, target_rate)
        self._states: dict[str | None, object] = {}

    @property
    def converts(self) -> bool:
        return self.rate != self.source_rate

    def convert(self, track: str | None, pcm: bytes) -> bytes:
        if not self.converts or not pcm:
            return pcm
        # Whole samples only: an odd byte cannot be half of one.
        pcm = pcm[: len(pcm) - len(pcm) % 2]
        converted, self._states[track] = pcm_audio.ratecv(
            pcm, self.source_rate, self.rate, self._states.get(track)
        )
        return converted
