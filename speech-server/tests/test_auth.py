from starlette.testclient import TestClient
from app.config import get_settings
from tests.conftest import make_wav_bytes


def test_auth_not_configured_allows_access(client: TestClient):
    """When SPEECH_SERVER_TOKEN is not set, requests are allowed without auth."""
    settings = get_settings()
    settings.SPEECH_SERVER_TOKEN = None

    response = client.get("/health")
    assert response.status_code == 200

    audio_bytes = make_wav_bytes(duration_seconds=0.5)
    post_res = client.post(
        "/v1/transcribe",
        files={"file": ("sample.wav", audio_bytes, "audio/wav")},
    )
    assert post_res.status_code == 200


def test_auth_configured_requires_bearer_token(client: TestClient):
    """When SPEECH_SERVER_TOKEN is set, /health remains public for Docker/probes,
    while API endpoints require valid Bearer token."""
    settings = get_settings()
    settings.SPEECH_SERVER_TOKEN = "secret-token-123"

    # 1. Health check is always accessible for container healthcheck (Docker, K8s)
    res_health = client.get("/health")
    assert res_health.status_code == 200

    audio_bytes = make_wav_bytes(duration_seconds=0.5)

    # 2. POST /v1/transcribe without Authorization header -> 401
    res1 = client.post(
        "/v1/transcribe",
        files={"file": ("sample.wav", audio_bytes, "audio/wav")},
    )
    assert res1.status_code == 401

    # 3. POST /v1/transcribe with wrong token -> 401
    res2 = client.post(
        "/v1/transcribe",
        headers={"Authorization": "Bearer wrong-token"},
        files={"file": ("sample.wav", audio_bytes, "audio/wav")},
    )
    assert res2.status_code == 401

    # 4. POST /v1/transcribe with invalid scheme -> 401
    res3 = client.post(
        "/v1/transcribe",
        headers={"Authorization": "Basic secret-token-123"},
        files={"file": ("sample.wav", audio_bytes, "audio/wav")},
    )
    assert res3.status_code == 401

    # 5. POST /v1/transcribe with correct token -> 200
    res4 = client.post(
        "/v1/transcribe",
        headers={"Authorization": "Bearer secret-token-123"},
        files={"file": ("sample.wav", audio_bytes, "audio/wav")},
    )
    assert res4.status_code == 200


def test_websocket_auth(client: TestClient):
    """WebSocket connection auth validation."""
    settings = get_settings()
    settings.SPEECH_SERVER_TOKEN = "secret-token-123"

    # Connection without token should be rejected
    try:
        with client.websocket_connect("/v1/stream") as ws:
            pass
        assert False, "Expected WebSocket to be rejected"
    except Exception:
        # Expected closure due to 1008 policy violation
        pass

    # Connection with query token should succeed
    with client.websocket_connect("/v1/stream?token=secret-token-123") as ws:
        ws.send_text('{"type": "end"}')

