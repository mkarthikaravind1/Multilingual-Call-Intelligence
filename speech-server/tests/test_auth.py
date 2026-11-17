import pytest
from starlette.testclient import TestClient
from app.config import get_settings
from app.main import app
from tests.conftest import make_wav_bytes


def test_auth_unconfigured_defaults_to_closed():
    """When SPEECH_SERVER_TOKEN is empty or unset, server refuses access (closed by default)."""
    settings = get_settings()
    settings.SPEECH_SERVER_TOKEN = None

    client = TestClient(app)

    # Health remains open for container probes
    assert client.get("/health").status_code == 200

    # API endpoints are closed by default (401)
    audio_bytes = make_wav_bytes(duration_seconds=0.5)
    res = client.post(
        "/v1/transcribe",
        files={"file": ("sample.wav", audio_bytes, "audio/wav")},
    )
    assert res.status_code == 401
    assert "SPEECH_SERVER_TOKEN is not configured" in res.json()["detail"]


def test_auth_configured_requires_bearer_token():
    """When SPEECH_SERVER_TOKEN is set, requests require valid Bearer token."""
    settings = get_settings()
    settings.SPEECH_SERVER_TOKEN = "secret-token-123"

    client = TestClient(app)

    # 1. Health check is always public for container probes
    assert client.get("/health").status_code == 200

    audio_bytes = make_wav_bytes(duration_seconds=0.5)

    # 2. No Authorization header -> 401
    res1 = client.post(
        "/v1/transcribe",
        files={"file": ("sample.wav", audio_bytes, "audio/wav")},
    )
    assert res1.status_code == 401

    # 3. Wrong token -> 401
    res2 = client.post(
        "/v1/transcribe",
        headers={"Authorization": "Bearer wrong-token"},
        files={"file": ("sample.wav", audio_bytes, "audio/wav")},
    )
    assert res2.status_code == 401

    # 4. Correct token -> 200
    res3 = client.post(
        "/v1/transcribe",
        headers={"Authorization": "Bearer secret-token-123"},
        files={"file": ("sample.wav", audio_bytes, "audio/wav")},
    )
    assert res3.status_code == 200


def test_websocket_auth():
    """WebSocket connection auth validation with strict failure assertion."""
    settings = get_settings()
    settings.SPEECH_SERVER_TOKEN = "secret-token-123"

    client = TestClient(app)

    # 1. Connection without token MUST fail (raises exception on handshake close)
    with pytest.raises(Exception):
        with client.websocket_connect("/v1/stream") as ws:
            ws.receive_text()

    # 2. Connection with valid query token succeeds
    with client.websocket_connect("/v1/stream?token=secret-token-123") as ws:
        ws.send_text('{"type": "end"}')
