"""Stage 1 of the security and quality fixes (audit-report/): what a client
may send, the answers for a call that has ended, call numbers already
taken, tokens without an expiry, and what reaches the logs."""

import json
import time

import jwt
import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.api.app_factory import create_app
from app.api.audit import RECORDED_READS
from app.api.wiring import build_api_services
from app.core.config import Settings, get_settings
from app.domain.user import User, UserRole
from app.infrastructure.database.engine import build_engine
from app.security.jwt import create_access_token
from app.security.stream_token import create_live_call_ticket

BASE = "/api/v1/calls"


class _NoComplaints:
    def detect(self, conversation):
        return []


class _Neutral:
    def analyze(self, conversation):
        from app.ai.sentiment.provider import SentimentLabel, SentimentResult

        return SentimentResult(SentimentLabel.NEUTRAL, 0.5, "test")


class _NoQuestions:
    def generate(self, context):
        return None


def _user(role: UserRole) -> User:
    name = role.value.lower()
    return User(
        user_id=f"{name}-1",
        email=f"{name}@example.com",
        password_hash="unused",
        role=role,
        is_active=True,
        created_at=time.time(),
    )


@pytest.fixture()
def setup():
    services = build_api_services(_NoComplaints(), _Neutral(), _NoQuestions())
    app = create_app(services)
    icr, supervisor = _user(UserRole.ICR), _user(UserRole.SUPERVISOR)
    for user in (icr, supervisor):
        app.state.services.user_repository.save(user)
    client = TestClient(
        app,
        raise_server_exceptions=False,
        headers={"Authorization": f"Bearer {create_access_token(icr)}"},
    )
    return client, app, icr, supervisor


def _line(index: int = 0, **overrides) -> dict:
    line = {
        "utterance_id": f"u{index}",
        "transcript": f"The brakes squeak, line {index}.",
        "speaker_role": "CUSTOMER",
        "languages": ["en"],
        "start_time": index * 5.0,
        "end_time": index * 5.0 + 4.0,
    }
    line.update(overrides)
    return line


# ---- A call that has ended -------------------------------------------------


def test_a_line_for_an_ended_call_is_refused_with_409(setup):
    client, *_ = setup
    client.post(BASE, json={"call_id": "ended"})
    client.post(f"{BASE}/ended/complete", json={})

    response = client.post(f"{BASE}/ended/utterances", json=_line())

    assert response.status_code == 409
    assert response.json()["detail"] == "The call has already ended."


def test_the_live_view_says_the_call_has_ended(setup):
    client, app, icr, _ = setup
    client.post(BASE, json={"call_id": "ended"})
    client.post(f"{BASE}/ended/complete", json={})
    ticket = create_live_call_ticket(icr.user_id, "ended").token

    with client.websocket_connect(f"{BASE}/ended/live?ticket={ticket}") as ws:
        ws.send_json({"type": "utterance", **_line()})
        answer = ws.receive_json()

    assert answer["type"] == "error"
    assert answer["code"] == "invalid_utterance"
    assert answer["message"] == "The call has already ended."


# ---- Call ids and call numbers ----------------------------------------------


@pytest.mark.parametrize("call_id", ["CALL-000001", "CALL-7", "CALL-123456789"])
def test_a_client_cannot_choose_an_id_of_the_server_form(setup, call_id):
    client, *_ = setup

    response = client.post(BASE, json={"call_id": call_id})

    assert response.status_code == 422
    assert "given by the server" in response.text


@pytest.mark.parametrize("call_id", ["call-1", "manual-2", "CALL-12a", "abc.DEF_9:x"])
def test_ordinary_client_ids_still_work(setup, call_id):
    client, *_ = setup

    assert client.post(BASE, json={"call_id": call_id}).status_code == 201


@pytest.mark.parametrize(
    "call_id", ["x" * 65, "../../etc/passwd", "a b", "a?b", "CALL-க", ""]
)
def test_unsafe_or_long_call_ids_are_refused(setup, call_id):
    client, *_ = setup

    assert client.post(BASE, json={"call_id": call_id}).status_code == 422


def test_a_taken_call_number_is_skipped(setup):
    client, app, *_ = setup
    calls = app.state.services.call_service
    # As an older client could: an id the server would give next.
    calls.start_call("CALL-000001", 0.0)

    response = client.post(BASE, json={})

    assert response.status_code == 201
    assert response.json()["call_id"] == "CALL-000002"


def test_a_phone_call_skips_a_taken_call_number(setup):
    from app.telephony.provider import InboundCallEvent

    _, app, *_ = setup
    services = app.state.services
    services.call_service.start_call("CALL-000001", 0.0)

    call_id = services.telephony_call_service.start_call_from_provider(
        "test", InboundCallEvent("provider-1", "+919845000001", "test-line")
    )

    assert call_id == "CALL-000002"


# ---- Lines -------------------------------------------------------------------


def test_a_line_up_to_the_limit_is_accepted(setup):
    client, *_ = setup
    client.post(BASE, json={"call_id": "c1"})

    response = client.post(f"{BASE}/c1/utterances", json=_line(transcript="a" * 4000))

    assert response.status_code == 200


@pytest.mark.parametrize(
    "overrides",
    [
        {"transcript": "a" * 4001},
        {"transcript": "brake\x00squeak"},
        {"transcript": "brake\x1bsqueak"},
        {"transcript": "‮brake"},
        {"transcript": "⁦brake"},
        {"languages": ["en"] * 6},
        {"utterance_id": "u" * 65},
        {"utterance_id": "has space"},
        {"start_time": -1.0, "end_time": 1.0},
        {"start_time": 0.0, "end_time": time.time() + 3 * 86400},
    ],
)
def test_unsafe_or_oversized_lines_are_refused(setup, overrides):
    client, *_ = setup
    client.post(BASE, json={"call_id": "c1"})

    response = client.post(f"{BASE}/c1/utterances", json=_line(**overrides))

    assert response.status_code == 422
    assert client.get(f"{BASE}/c1").json()["utterance_count"] == 0


@pytest.mark.parametrize("number", ["NaN", "Infinity"])
def test_a_time_that_is_not_a_number_is_refused(setup, number):
    client, *_ = setup
    client.post(BASE, json={"call_id": "c1"})
    body = json.dumps(_line()).replace('"start_time": 0.0', f'"start_time": {number}')

    response = client.post(
        f"{BASE}/c1/utterances", content=body, headers={"Content-Type": "application/json"}
    )

    assert response.status_code == 422


@pytest.mark.parametrize(
    "text",
    [
        "മലയാളം കാർ‍ brake",  # Malayalam with ZWJ
        "ಸಿಂಗ್‌ brake",  # Kannada with ZWNJ
        "Line one\nline two\twith a tab",
        "\U0001F697 brake",
    ],
)
def test_indian_scripts_joiners_line_breaks_and_emoji_are_kept(setup, text):
    client, *_ = setup
    client.post(BASE, json={"call_id": "c1"})

    response = client.post(f"{BASE}/c1/utterances", json=_line(transcript=text))

    assert response.status_code == 200
    assert client.get(f"{BASE}/c1").json()["utterances"][0]["transcript"] == text


# ---- Times sent by a client ---------------------------------------------------


@pytest.mark.parametrize("start_time", [-1.0, time.time() + 3 * 86400])
def test_a_call_cannot_start_before_1970_or_days_ahead(setup, start_time):
    client, *_ = setup

    response = client.post(BASE, json={"call_id": "c1", "start_time": start_time})

    assert response.status_code == 422


def test_a_call_cannot_be_completed_days_ahead(setup):
    client, *_ = setup
    client.post(BASE, json={"call_id": "c1", "start_time": None})

    response = client.post(f"{BASE}/c1/complete", json={"end_time": time.time() + 3 * 86400})

    assert response.status_code == 422


def test_a_hold_cannot_start_days_ahead(setup):
    client, *_ = setup
    client.post(BASE, json={"call_id": "c1", "start_time": None})

    response = client.post(f"{BASE}/c1/hold", json={"at": time.time() + 3 * 86400})

    assert response.status_code == 422


# ---- Tokens, audit, logs --------------------------------------------------------


@pytest.mark.parametrize("missing", ["exp", "iat", "sub"])
def test_a_session_token_missing_a_required_claim_is_refused(setup, missing):
    client, _, icr, _ = setup
    now = int(time.time())
    claims = {"sub": icr.user_id, "iat": now, "exp": now + 60}
    del claims[missing]
    token = jwt.encode(claims, get_settings().auth_secret_key, algorithm="HS256")

    response = client.get(BASE, headers={"Authorization": f"Bearer {token}"})

    assert response.status_code == 401


def test_the_call_log_export_is_audited():
    assert "/reports/call-log/export" in RECORDED_READS


def test_database_errors_leave_out_the_values():
    engine = build_engine(Settings(_env_file=None, database_url="sqlite://"))

    assert engine.hide_parameters is True
