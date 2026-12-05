"""Where the noise filter sits in a live call: after the recording is kept,
before the chunks are cut; and off means the audio goes on as before."""

import base64
import io
import json
import wave

import numpy as np

from app.audio.noise_filter import TrackNoiseFilter, cleaner_for
from app.core.config import Settings, get_settings
from app.services.telephony_audio_buffer import TelephonyAudioBuffer
from tests.test_noise_filter import _bursts, _noise_for, _to_pcm
from tests.test_telephony import (
    _answer_call,
    _build_client,
    _FakeASRProvider,
    _stream_path,
    _wait_for_stream,
)

RATE = 16000


def _settings(**values) -> Settings:
    return Settings(_env_file=None, **values)  # type: ignore[call-arg]


def test_cleaner_follows_the_settings():
    assert cleaner_for(RATE, _settings(audio_noise_filter_enabled=False, alert_poor_audio_snr_below_db=0)) is None
    measuring = cleaner_for(RATE, _settings(audio_noise_filter_enabled=False))
    assert isinstance(measuring, TrackNoiseFilter) and measuring.measure_only
    cleaning = cleaner_for(
        RATE, _settings(audio_noise_filter_enabled=True, audio_noise_reduction_strength=7)
    )
    assert isinstance(cleaning, TrackNoiseFilter) and not cleaning.measure_only


def test_buffer_cleans_accepted_frames_and_measures_each_chunk():
    tone = _bursts(9.0)
    pcm = _to_pcm(tone + _noise_for(tone, 6))
    buffer = TelephonyAudioBuffer(
        sample_rate=RATE, flush_after_seconds=3.0, cleaner=TrackNoiseFilter(RATE)
    )
    chunks = []
    for index, start in enumerate(range(0, len(pcm), 640)):
        assert buffer.accept(index + 1, pcm[start : start + 640])
        # A replayed frame is dropped before it reaches the filter.
        assert not buffer.accept(index + 1, pcm[start : start + 640])
        chunk = buffer.flush()
        if chunk is not None:
            chunks.append(chunk)
    assert len(chunks) == 3
    assert chunks[0].audio != _wav(pcm[: len(pcm) // 3])
    assert chunks[-1].snr_db is not None and 3 < chunks[-1].snr_db < 9


def test_buffer_without_a_cleaner_is_as_before():
    pcm = _to_pcm(_bursts(1.0))
    buffer = TelephonyAudioBuffer(sample_rate=RATE, flush_after_seconds=10.0)
    buffer.accept(1, pcm)
    chunk = buffer.flush(force=True)
    assert chunk.audio == _wav(pcm) and chunk.snr_db is None


def _wav(pcm: bytes) -> bytes:
    out = io.BytesIO()
    with wave.open(out, "wb") as target:
        target.setnchannels(1)
        target.setsampwidth(2)
        target.setframerate(RATE)
        target.writeframes(pcm)
    return out.getvalue()


def _stream(monkeypatch, pcm: bytes, **settings_values):
    asr = _FakeASRProvider()
    settings = get_settings().model_copy(update=settings_values)
    monkeypatch.setattr("app.api.v1.telephony_ws.get_settings", lambda: settings)
    client, services = _build_client(
        monkeypatch, asr_provider=asr, post_call_retranscription_enabled=True
    )
    call_id = _answer_call(client, "uuid-noise")
    kept = {}
    store = services.call_recording_store
    original_put = store.put
    monkeypatch.setattr(store, "put", lambda cid, rec: (kept.setdefault(cid, rec), original_put(cid, rec)))
    with client.websocket_connect(_stream_path(call_id)) as ws:
        ws.send_text(
            json.dumps(
                {"event": "start", "start": {"callId": "uuid-noise", "mediaFormat": {"encoding": "audio/x-l16", "sampleRate": RATE}}}
            )
        )
        _wait_for_stream(services, "uuid-noise", is_open=True)
        for index, start in enumerate(range(0, len(pcm), 640)):
            payload = base64.b64encode(pcm[start : start + 640]).decode()
            ws.send_text(
                json.dumps({"event": "media", "media": {"chunk": str(index + 1), "payload": payload}})
            )
        ws.send_text(json.dumps({"event": "stop"}))
        _wait_for_stream(services, "uuid-noise", is_open=False)
    heard = b"".join(_frames(chunk) for chunk in asr.calls)
    recording = kept[call_id]
    return heard, bytes(recording.tracks[next(iter(recording.tracks))])


def _frames(wav_bytes: bytes) -> bytes:
    with wave.open(io.BytesIO(wav_bytes)) as source:
        return source.readframes(source.getnframes())


def test_filter_off_sends_the_audio_exactly_as_before(monkeypatch):
    tone = _bursts(4.0)
    pcm = _to_pcm(tone + _noise_for(tone, 10))
    heard, recorded = _stream(monkeypatch, pcm, audio_noise_filter_enabled=False)
    assert recorded == pcm
    assert heard == pcm


def test_filter_on_cleans_what_is_heard_but_keeps_the_recording_original(monkeypatch):
    tone = _bursts(4.0)
    pcm = _to_pcm(tone + _noise_for(tone, 10))
    heard, recorded = _stream(monkeypatch, pcm, audio_noise_filter_enabled=True)
    assert recorded == pcm
    # The filter's 32 ms delay is let out when the stream ends; a final
    # piece that short is below the minimum chunk and is not transcribed.
    assert len(heard) in (len(pcm), len(pcm) + 2 * 512) and heard != pcm
    original = np.frombuffer(pcm, dtype="<i2").astype(float)
    cleaned = np.frombuffer(heard, dtype="<i2").astype(float)
    gaps = np.abs(np.concatenate((np.zeros(512), tone))[: len(tone)]) == 0
    gaps[: 2 * RATE] = False
    assert np.mean(cleaned[gaps] ** 2) < np.mean(original[gaps] ** 2) / 2


def test_the_end_of_the_speech_is_let_out_when_the_stream_stops():
    tone = _bursts(1.0)
    pcm = _to_pcm(tone)
    buffer = TelephonyAudioBuffer(
        sample_rate=RATE, flush_after_seconds=10.0, cleaner=TrackNoiseFilter(RATE, strength=0.0)
    )
    buffer.accept(1, pcm)
    buffer.drain_cleaner()
    chunk = buffer.flush(force=True)
    assert chunk.duration == len(pcm) / (2 * RATE) + 0.032
