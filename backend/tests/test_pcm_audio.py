"""pcm_audio gives exactly what audioop gave (checked while audioop is still
there, on Python 3.12), so removing audioop changes no audio."""

import random
import warnings

import pytest

from app.services import pcm_audio

with warnings.catch_warnings():
    warnings.simplefilter("ignore", DeprecationWarning)
    audioop = pytest.importorskip("audioop")


def _pcm(count: int, seed: int, loud: int = 32767) -> bytes:
    rng = random.Random(seed)
    samples = [rng.randint(-loud - 1, loud) for _ in range(count)]
    samples[:2] = [-32768, 32767][: len(samples[:2])]
    return b"".join(s.to_bytes(2, "little", signed=True) for s in samples)


@pytest.mark.parametrize("count", [0, 1, 2, 160, 320, 4801])
@pytest.mark.parametrize("loud", [32767, 400, 3])
def test_rms_matches_audioop(count, loud):
    pcm = _pcm(count, seed=count + loud, loud=loud)
    assert pcm_audio.rms(pcm) == audioop.rms(pcm, 2)


def test_rms_refuses_half_a_sample():
    with pytest.raises(pcm_audio.PcmError):
        pcm_audio.rms(b"\x01\x02\x03")


def test_every_mu_law_byte_decodes_as_audioop_does():
    raw = bytes(range(256)) * 3
    assert pcm_audio.ulaw_to_pcm16(raw) == audioop.ulaw2lin(raw, 2)
    assert pcm_audio.ulaw_to_pcm16(b"") == b""


@pytest.mark.parametrize(
    ("in_rate", "out_rate"), [(48_000, 16_000), (44_100, 16_000), (22_050, 16_000), (8_000, 16_000)]
)
@pytest.mark.parametrize("frame_samples", [1, 160, 441, 960, 4000])
def test_ratecv_matches_audioop_frame_by_frame(in_rate, out_rate, frame_samples):
    pcm = _pcm(frame_samples * 7 + 3, seed=frame_samples)
    ours_state = theirs_state = None
    ours, theirs = [], []
    for start in range(0, len(pcm), frame_samples * 2):
        frame = pcm[start : start + frame_samples * 2]
        converted, ours_state = pcm_audio.ratecv(frame, in_rate, out_rate, ours_state)
        ours.append(converted)
        converted, theirs_state = audioop.ratecv(frame, 2, 1, in_rate, out_rate, theirs_state)
        theirs.append(converted)
        assert ours_state == theirs_state
    assert b"".join(ours) == b"".join(theirs)


def test_ratecv_refuses_bad_rates_and_half_samples():
    with pytest.raises(pcm_audio.PcmError):
        pcm_audio.ratecv(b"\x00\x00", 0, 16_000, None)
    with pytest.raises(pcm_audio.PcmError):
        pcm_audio.ratecv(b"\x00", 48_000, 16_000, None)


def test_the_backend_no_longer_imports_audioop_or_passlib():
    from pathlib import Path

    app = Path(__file__).resolve().parents[1] / "app"
    for path in app.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        assert "import audioop" not in text, path
        assert "from passlib" not in text and "import passlib" not in text, path
