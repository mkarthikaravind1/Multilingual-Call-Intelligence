"""16-bit mono PCM helpers in place of the audioop module, which Python 3.13
removed. Each gives the same result audioop did (see test_pcm_audio)."""

import math
from array import array
from math import gcd
from sys import byteorder

import numpy as np

SAMPLE_WIDTH = 2


class PcmError(ValueError):
    """Audio that is not whole 16-bit samples."""


def _samples(pcm: bytes) -> array:
    if len(pcm) % SAMPLE_WIDTH:
        raise PcmError("not a whole number of 16-bit samples")
    samples = array("h")
    samples.frombytes(pcm)
    if byteorder == "big":
        samples.byteswap()
    return samples


def _to_bytes(samples: array) -> bytes:
    if byteorder == "big":
        samples = array("h", samples)
        samples.byteswap()
    return samples.tobytes()


def rms(pcm: bytes) -> int:
    """The root mean square of the samples (audioop.rms(pcm, 2))."""
    if len(pcm) % SAMPLE_WIDTH:
        raise PcmError("not a whole number of 16-bit samples")
    if not pcm:
        return 0
    samples = np.frombuffer(pcm, dtype="<i2").astype(np.int64)
    return int(math.sqrt(int(np.dot(samples, samples)) / len(samples)))


def _ulaw_to_linear(code: int) -> int:
    """One G.711 mu-law byte as a 16-bit sample."""
    code = ~code & 0xFF
    magnitude = (((code & 0x0F) << 3) + 0x84) << ((code & 0x70) >> 4)
    return 0x84 - magnitude if code & 0x80 else magnitude - 0x84


_ULAW_TABLE = np.array([_ulaw_to_linear(code) for code in range(256)], dtype="<i2")


def ulaw_to_pcm16(raw: bytes) -> bytes:
    """Mu-law bytes as 16-bit PCM (audioop.ulaw2lin(raw, 2))."""
    return _ULAW_TABLE[np.frombuffer(raw, dtype=np.uint8)].tobytes()


# The resampler's state between calls: (d, ((previous, current),)), as
# audioop.ratecv kept it, so a stream can be converted frame by frame.
RateState = tuple[int, tuple[tuple[int, int], ...]]


def ratecv(
    pcm: bytes, in_rate: int, out_rate: int, state: RateState | None
) -> tuple[bytes, RateState]:
    """Mono 16-bit pcm from in_rate to out_rate by linear interpolation
    (audioop.ratecv(pcm, 2, 1, in_rate, out_rate, state)). Returns the
    converted audio and the state to pass with the next part."""
    if in_rate <= 0 or out_rate <= 0:
        raise PcmError("sampling rates must be positive")
    samples = _samples(pcm)
    divisor = gcd(in_rate, out_rate)
    in_rate //= divisor
    out_rate //= divisor
    if state is None:
        d, previous, current = -out_rate, 0, 0
    else:
        d, ((previous, current),) = state

    out = array("h")
    index, count = 0, len(samples)
    while True:
        while d < 0:
            if index == count:
                return _to_bytes(out), (d, ((previous, current),))
            previous, current = current, samples[index] << 16
            index += 1
            d += out_rate
        while d >= 0:
            value = int((previous * d + current * (out_rate - d)) / out_rate)
            out.append(value >> 16)
            d -= in_rate
