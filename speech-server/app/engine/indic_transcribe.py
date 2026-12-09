"""Bodhan AI Indic-Transcribe (Flex or Core) as a speech-to-text engine.

The model and its code ship together in one folder, downloaded once with
scripts/download_model.py (models/ is git-ignored). Nothing is fetched at run
time and no API is called.

Choices, from the benchmark of 2026-12-09 (asr-benchmark/ and
docs/asr-benchmark-results-2026-12-09.md):

- Flex in "mixed" mode writes English words in Latin letters, the way
  Sarvam's codemix mode does. Core writes everything in the Indian script.
- transformers 4.57.6 with the decoder cache on. With transformers 5.x the
  cache produces garbage ("biiii...", single letters) on GPU and CPU alike;
  there USE_CACHE=false gives correct text but 3-5x slower. On 4.57.6 the
  cache works: 1.5-2.7 s per 4-7 s clip on a laptop CPU (2026-12-09).
- When no language is given, the model detects it, limited to the product's
  five languages. A line with no word in an Indian script is English,
  whatever was detected: Flex tagged 150 of 344 English lines in the
  benchmark as Telugu or Kannada, and this rule put 145 of them right. A
  looser rule (70 % of words in Latin letters) also called 39 code-mixed
  Tamil/Telugu lines English, such as a Telugu greeting full of English
  words, so the default is 1.0 (ENGLISH_SHARE).
"""

from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import wave
from typing import Optional

import numpy as np

from app.audio import is_silence
from app.engine.base import BaseSTTEngine, Segment, TranscriptionResponse

LANGS = ("ta", "te", "kn", "ml", "en")
_INDIC_BLOCKS = ((0x0B80, 0x0BFF), (0x0C00, 0x0C7F), (0x0C80, 0x0CFF), (0x0D00, 0x0D7F))


def latin_word_share(text: str) -> Optional[float]:
    """Share of words written only in Latin letters (words with no letters
    are left out). None when there are no words with letters."""
    words = [w for w in text.split() if any(c.isalpha() for c in w)]
    if not words:
        return None

    def indic(c: str) -> bool:
        return any(lo <= ord(c) <= hi for lo, hi in _INDIC_BLOCKS)

    return sum(1 for w in words if not any(indic(c) for c in w)) / len(words)


def settle_language(text: str, detected: Optional[str], english_share: float) -> str:
    """The language to report for a transcribed line."""
    share = latin_word_share(text)
    if share is not None and share >= english_share:
        return "en"
    return detected if detected in LANGS else "en"


def write_wav(path: str, audio: np.ndarray, sample_rate: int) -> None:
    pcm = (np.clip(audio, -1.0, 1.0) * 32767.0).astype(np.int16)
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sample_rate)
        w.writeframes(pcm.tobytes())


def _cpu_threads() -> int:
    """CPU threads for the model: OMP_NUM_THREADS when set, else every core."""
    try:
        return max(1, int(os.environ.get("OMP_NUM_THREADS", "")))
    except ValueError:
        return max(1, os.cpu_count() or 1)


def _use_threads(threads: int) -> None:
    """Silero VAD (loaded at start-up for /v1/stream) calls
    torch.set_num_threads(1) when imported, for the whole process. On a CPU
    that made each transcription about 3x slower (one core instead of eight),
    so the model's thread count is set back before it runs."""
    import torch

    if torch.get_num_threads() != threads:
        torch.set_num_threads(threads)


class IndicTranscribeEngine(BaseSTTEngine):
    """Runs a downloaded Indic-Transcribe folder in this process."""

    def __init__(
        self,
        model_name_or_path: str,
        device: str = "auto",
        compute_type: str = "auto",
        max_concurrent: int = 1,
        mode: str = "mixed",
        use_cache: bool = True,
        max_new_tokens: int = 256,
        english_share: float = 1.0,
    ):
        self.model_name_or_path = model_name_or_path
        self._requested_device = device
        self._requested_compute_type = compute_type
        self.device = "cpu"
        self.mode = mode
        self.use_cache = use_cache
        self.max_new_tokens = max_new_tokens
        self.english_share = english_share
        self.model = None
        self._loaded = False
        # One model on one GPU: transcriptions run one after another.
        self._semaphore = asyncio.Semaphore(max(1, max_concurrent))
        self._threads = _cpu_threads()

    def load(self) -> None:
        import torch

        model_dir = os.path.abspath(self.model_name_or_path)
        missing = RuntimeError(
            f"No Indic-Transcribe model in {model_dir}. Download it first: "
            "python scripts/download_model.py"
        )
        if not os.path.isdir(model_dir):
            raise missing
        if model_dir not in sys.path:
            sys.path.insert(0, model_dir)  # the model's own code ships in its folder
        try:
            from indic_transcribe import IndicTranscribe
        except ImportError as exc:
            raise missing from exc

        if self._requested_device == "auto":
            self.device = "cuda" if torch.cuda.is_available() else "cpu"
        else:
            self.device = self._requested_device
        dtype = {
            "float16": torch.float16,
            "bfloat16": torch.bfloat16,
            "float32": torch.float32,
        }.get(self._requested_compute_type)  # "auto": the model's own choice
        if self.device == "cpu" and dtype is None:
            dtype = torch.float32  # half precision is slow or missing on most CPUs
        self.model = IndicTranscribe.from_pretrained(model_dir, device=self.device, dtype=dtype)
        self._warm_up()
        self._loaded = True

    def _warm_up(self) -> None:
        """The first transcription is far slower than the rest (120 s against
        7-14 s on a laptop CPU): weights are read in from disk on first use.
        Done here, before /health says ready, so no call waits for it."""
        noise = (np.random.default_rng(0).standard_normal(16000) * 0.01).astype(np.float32)
        try:
            self.model.transcribe(
                noise, lang="en", mode=self.mode, max_new_tokens=8, use_cache=self.use_cache
            )
        except Exception as exc:  # a failed warm-up only means a slow first call
            import logging

            logging.getLogger(__name__).warning("Model warm-up failed: %s", exc)

    def is_loaded(self) -> bool:
        return self._loaded

    def get_info(self) -> dict:
        return {
            "model": os.path.basename(os.path.normpath(self.model_name_or_path)),
            "device": self.device,
            "mode": self.mode,
        }

    async def transcribe(
        self,
        audio: np.ndarray,
        sample_rate: int = 16000,
        language: Optional[str] = None,
        with_timestamps: bool = True,
    ) -> TranscriptionResponse:
        if not self._loaded or self.model is None:
            raise RuntimeError("Model is not loaded yet")
        duration = round(float(len(audio)) / sample_rate, 3)
        if len(audio) == 0 or is_silence(audio):
            return TranscriptionResponse(
                transcript="", language=language or "en", duration=duration, no_speech=True
            )
        async with self._semaphore:
            loop = asyncio.get_running_loop()
            text, detected = await loop.run_in_executor(
                None, self._sync_transcribe, audio, sample_rate, language
            )
        text = (text or "").strip()
        if not text:
            return TranscriptionResponse(
                transcript="", language=language or "en", duration=duration, no_speech=True
            )
        # A given language is kept as given; a detected one is settled by script.
        reported = language if language in LANGS else settle_language(
            text, detected, self.english_share
        )
        segments = [Segment(text=text, start=0.0, end=duration)] if with_timestamps else []
        return TranscriptionResponse(
            transcript=text, language=reported, confidence=None,
            duration=duration, no_speech=False, segments=segments,
        )

    def _sync_transcribe(
        self, audio: np.ndarray, sample_rate: int, language: Optional[str]
    ) -> tuple[str, Optional[str]]:
        _use_threads(self._threads)
        # The model reads files; a temporary WAV is the simplest exact input.
        fd, path = tempfile.mkstemp(suffix=".wav")
        os.close(fd)
        try:
            write_wav(path, audio, sample_rate)
            kwargs = dict(
                mode=self.mode, max_new_tokens=self.max_new_tokens, use_cache=self.use_cache
            )
            if language in LANGS:
                return self.model.transcribe(path, lang=language, **kwargs), language
            text, lid = self.model.transcribe(
                path, return_lid=True, allowed_langs=list(LANGS), **kwargs
            )
            return text, (lid or {}).get("lang")
        finally:
            try:
                os.remove(path)
            except OSError:
                pass
