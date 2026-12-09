import io
import math
import wave
from typing import Optional
import numpy as np
from fastapi import HTTPException, status
from scipy import signal

TARGET_SAMPLE_RATE = 16000
MAX_DURATION_SECONDS = 30.0
MIN_SAMPLE_RATE = 8000
SILENCE_ENERGY_THRESHOLD = 0.002  # RMS threshold for silence detection

KNOWN_NON_AUDIO_PREFIXES = (
    b"PK\x03\x04",   # ZIP/JAR/DOCX
    b"%PDF",         # PDF
    b"\x7fELF",      # Linux ELF
    b"MZ",           # Windows PE
    b"\x89PNG",      # PNG
    b"\xff\xd8\xff", # JPEG
    b"GIF8",         # GIF
    b"<!DOC",        # HTML
    b"<html",        # HTML
    b"<?xml",        # XML
    b"{\"",          # JSON
    b"[{\"",         # JSON
)


def _looks_like_text(data: bytes, sample_size: int = 128) -> bool:
    """Checks if payload looks like ASCII/UTF-8 text rather than audio bytes."""
    sample = data[:sample_size]
    if not sample:
        return False
    printable = sum(1 for b in sample if 32 <= b <= 126 or b in (9, 10, 13))
    return (printable / len(sample)) > 0.85


def decode_audio_bytes(
    data: bytes,
    content_type: Optional[str] = None,
    filename: Optional[str] = None,
) -> tuple[np.ndarray, float]:
    """
    Decodes audio bytes (WAV, MP3, FLAC, OGG, or explicit raw PCM) into 16 kHz mono float32 numpy array.
    Rejects corrupted data, text files, and non-audio binaries with HTTP 400.
    Rejects audio > 30 s with HTTP 413.
    """
    if not data or len(data) == 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Empty audio payload received",
        )

    # 0. Immediate rejection of common non-audio file headers and plain text
    for prefix in KNOWN_NON_AUDIO_PREFIXES:
        if data.startswith(prefix):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Cannot decode audio file. Unsupported format or corrupted data.",
            )

    if _looks_like_text(data):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot decode audio file. Received text data instead of audio.",
        )

    samples: np.ndarray | None = None
    orig_sr: int | None = None

    # 1. Try PyAV first (handles MP3, WAV, FLAC, OGG, AAC, etc.)
    try:
        import av

        container = av.open(io.BytesIO(data))
        audio_stream = next((s for s in container.streams if s.type == "audio"), None)
        if audio_stream is not None:
            orig_sr = audio_stream.codec_context.sample_rate or audio_stream.rate
            if orig_sr and orig_sr < MIN_SAMPLE_RATE:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Audio sample rate {orig_sr} Hz is below minimum required {MIN_SAMPLE_RATE} Hz",
                )

            resampler = av.AudioResampler(
                format="flt",
                layout="mono",
                rate=TARGET_SAMPLE_RATE,
            )
            chunks = []
            for frame in container.decode(audio=0):
                resampled_frames = resampler.resample(frame)
                for rf in resampled_frames:
                    chunks.append(rf.to_ndarray())

            if chunks:
                samples = np.concatenate(chunks, axis=1).squeeze(0)
    except HTTPException:
        raise
    except Exception:
        pass

    # 2. Try standard library wave module (standard WAV format)
    if samples is None:
        try:
            with wave.open(io.BytesIO(data), "rb") as wf:
                orig_sr = wf.getframerate()
                if orig_sr < MIN_SAMPLE_RATE:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail=f"Audio sample rate {orig_sr} Hz is below minimum required {MIN_SAMPLE_RATE} Hz",
                    )
                n_channels = wf.getnchannels()
                sampwidth = wf.getsampwidth()
                raw_frames = wf.readframes(wf.getnframes())

                if sampwidth == 2:
                    raw_samples = np.frombuffer(raw_frames, dtype=np.int16).astype(np.float32) / 32768.0
                elif sampwidth == 1:
                    raw_samples = (np.frombuffer(raw_frames, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
                elif sampwidth == 4:
                    raw_samples = np.frombuffer(raw_frames, dtype=np.int32).astype(np.float32) / 2147483648.0
                else:
                    raise ValueError(f"Unsupported bit depth: {sampwidth * 8}")

                if n_channels > 1:
                    raw_samples = raw_samples.reshape(-1, n_channels).mean(axis=1)

                samples = resample_audio(raw_samples, orig_sr, TARGET_SAMPLE_RATE)
        except HTTPException:
            raise
        except Exception:
            pass

    # 3. Only accept raw PCM if explicitly indicated by mime-type or file extension
    is_explicit_pcm = False
    if content_type in ("audio/pcm", "audio/raw", "audio/l16", "application/octet-stream"):
        is_explicit_pcm = True
    elif filename and filename.lower().endswith((".pcm", ".raw")):
        is_explicit_pcm = True

    if samples is None and is_explicit_pcm and len(data) % 2 == 0 and len(data) >= 320:
        try:
            raw_int16 = np.frombuffer(data, dtype="<i2").astype(np.float32) / 32768.0
            samples = raw_int16
        except Exception:
            pass

    if samples is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot decode audio file. Unsupported format or corrupted data.",
        )

    # Ensure float32 1-D array
    samples = np.ascontiguousarray(samples, dtype=np.float32)
    duration = float(len(samples)) / TARGET_SAMPLE_RATE

    # Check 30 seconds limit
    if duration > MAX_DURATION_SECONDS:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"Audio duration ({duration:.2f} s) exceeds maximum allowed duration of {MAX_DURATION_SECONDS} seconds",
        )

    return samples, duration


def resample_audio(samples: np.ndarray, orig_sr: int, target_sr: int = TARGET_SAMPLE_RATE) -> np.ndarray:
    """Resamples mono audio to target_sr."""
    if orig_sr == target_sr:
        return samples

    gcd = math.gcd(orig_sr, target_sr)
    up = target_sr // gcd
    down = orig_sr // gcd
    resampled = signal.resample_poly(samples, up, down)
    return resampled.astype(np.float32)


def is_silence(samples: np.ndarray, threshold: float = SILENCE_ENERGY_THRESHOLD) -> bool:
    """Detects whether audio is silent / no speech using RMS energy."""
    if len(samples) == 0:
        return True
    rms = np.sqrt(np.mean(samples ** 2))
    return bool(rms < threshold)
