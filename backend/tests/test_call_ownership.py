"""Stage 3 of the security fixes (audit-report/, SEC-01): only a call's own
executive, or a supervisor, may change it. Everyone on the staff may still
read and watch every call."""

import dataclasses
import json
import time

import pytest
from fastapi.testclient import TestClient

from app.api.app_factory import create_app
from app.api.wiring import build_api_services
from app.core.config import Settings
from app.domain.conversation import ConversationStatus
from app.domain.user import User, UserRole
from app.security.jwt import create_access_token
from app.security.stream_token import create_live_call_ticket
from app.services.call_access import may_change_call
from tests.test_call_customer import CRM

BASE = "/api/v1/calls"
FORBIDDEN = "Only the call's executive or a supervisor can change this call."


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


class _PhoneSpy:
    """Stands in for the phone system: records what it was asked to do."""

    def __init__(self) -> None:
        self.hung_up: list[str] = []
        self.holds: list[tuple[str, bool]] = []

    def hang_up(self, call_id: str) -> None:
        self.hung_up.append(call_id)

    def set_hold(self, call_id: str, on_hold: bool) -> None:
        self.holds.append((call_id, on_hold))


def _user(user_id: str, role: UserRole) -> User:
    return User(
        user_id=user_id,
        email=f"{user_id}@example.com",
        password_hash="unused",
        role=role,
        is_active=True,
        created_at=time.time(),
    )


@pytest.fixture()
def office(tmp_path):
    crm = tmp_path / "crm.json"
    crm.write_text(json.dumps(CRM), encoding="utf-8")
    settings = Settings(  # type: ignore[call-arg]
        _env_file=None, crm_provider="json_file", crm_json_path=str(crm)
    )
    phone = _PhoneSpy()
    services = dataclasses.replace(
        build_api_services(_NoComplaints(), _Neutral(), _NoQuestions(), settings),
        phone_calls=phone,
    )
    app = create_app(services)
    people = {
        "asha": _user("asha", UserRole.ICR),
        "ravi": _user("ravi", UserRole.ICR),
        "meena": _user("meena", UserRole.SUPERVISOR),
        "admin": _user("admin", UserRole.ADMIN),
    }
    for person in people.values():
        services.user_repository.save(person)
    clients = {
        name: TestClient(
            app,
            raise_server_exceptions=False,
            headers={"Authorization": f"Bearer {create_access_token(person)}"},
        )
        for name, person in people.items()
    }
    # Asha takes a call.
    assert clients["asha"].post(BASE, json={"call_id": "asha-call"}).status_code == 201
    return clients, services, phone, people


def _line(index: int = 0) -> dict:
    return {
        "utterance_id": f"line-{index}",
        "transcript": "My brakes squeak when I stop.",
        "speaker_role": "CUSTOMER",
        "languages": ["en"],
        "start_time": index * 5.0,
        "end_time": index * 5.0 + 4.0,
    }


_CHANGES = {
    "add a line": ("post", "/utterances", _line()),
    "hold": ("post", "/hold", {}),
    "resume": ("post", "/resume", {}),
    "complete": ("post", "/complete", {}),
    "say who the customer is": ("put", "/customer", {"phone_number": "9845000001"}),
    "choose the vehicle": ("put", "/customer/vehicle", {"vehicle_id": "V-1"}),
    "record a question choice": (
        "post",
        "/question-outcomes",
        {"question": "When did it start?", "target_category": "Brakes", "outcome": "accepted"},
    ),
}


@pytest.mark.parametrize("change", sorted(_CHANGES))
def test_another_executive_cannot_change_the_call(office, change):
    clients, services, phone, _ = office
    method, path, body = _CHANGES[change]

    response = getattr(clients["ravi"], method)(f"{BASE}/asha-call{path}", json=body)

    assert response.status_code == 403
    assert response.json()["detail"] == FORBIDDEN
    call = services.call_service.get_call("asha-call")
    assert call.status is ConversationStatus.ACTIVE
    assert call.utterances == () or len(call.utterances) == 0
    assert not call.on_hold
    assert phone.hung_up == [] and phone.holds == []


@pytest.mark.parametrize("who", ["asha", "meena"])
@pytest.mark.parametrize("change", sorted(_CHANGES))
def test_the_calls_executive_and_a_supervisor_can_change_it(office, who, change):
    clients, *_ = office
    method, path, body = _CHANGES[change]
    if change == "resume":
        clients[who].post(f"{BASE}/asha-call/hold", json={})
    if change == "choose the vehicle":
        clients[who].put(f"{BASE}/asha-call/customer", json={"phone_number": "9845000001"})

    response = getattr(clients[who], method)(f"{BASE}/asha-call{path}", json=body)

    assert response.status_code == 200, response.text


def test_completing_someone_elses_call_never_hangs_up_the_phone(office):
    clients, _, phone, _ = office

    clients["ravi"].post(f"{BASE}/asha-call/complete", json={})
    assert phone.hung_up == []

    clients["asha"].post(f"{BASE}/asha-call/complete", json={})
    assert phone.hung_up == ["asha-call"]


def test_every_executive_can_still_read_the_call(office):
    clients, *_ = office

    assert clients["ravi"].get(f"{BASE}/asha-call").status_code == 200
    assert clients["ravi"].get(f"{BASE}/asha-call/customer").status_code == 200
    assert clients["ravi"].get(f"{BASE}/asha-call/question-outcomes").status_code == 200
    assert clients["ravi"].post(f"{BASE}/asha-call/live-token").status_code == 200


def test_a_call_nobody_has_taken_yet_can_be_changed_by_any_executive(office):
    clients, services, *_ = office
    services.call_service.start_call("ringing", time.time())  # no executive yet

    response = clients["ravi"].post(f"{BASE}/ringing/utterances", json=_line())

    assert response.status_code == 200


def test_an_unknown_call_is_404_not_403(office):
    clients, *_ = office

    assert clients["ravi"].post(f"{BASE}/no-such-call/hold", json={}).status_code == 404


def test_admins_still_cannot_change_calls(office):
    clients, *_ = office

    assert clients["admin"].post(f"{BASE}/asha-call/utterances", json=_line()).status_code == 403


def test_another_executive_can_watch_live_but_not_add_lines(office):
    clients, services, _, people = office
    ticket = create_live_call_ticket(people["ravi"].user_id, "asha-call").token

    with clients["ravi"].websocket_connect(f"{BASE}/asha-call/live?ticket={ticket}") as ws:
        ws.send_json({"type": "utterance", **_line()})
        answer = ws.receive_json()

    assert answer["type"] == "error"
    assert answer["code"] == "forbidden"
    assert answer["message"] == FORBIDDEN
    assert len(services.call_service.get_call("asha-call").utterances) == 0


def test_the_calls_executive_adds_lines_live(office):
    clients, services, _, people = office
    ticket = create_live_call_ticket(people["asha"].user_id, "asha-call").token

    with clients["asha"].websocket_connect(f"{BASE}/asha-call/live?ticket={ticket}") as ws:
        ws.send_json({"type": "utterance", **_line()})
        answer = ws.receive_json()

    assert answer["type"] == "analysis"
    assert len(services.call_service.get_call("asha-call").utterances) == 1


def test_the_rule_itself():
    from app.domain.conversation import Conversation

    taken = Conversation(call_id="c", executive_user_id="asha")
    untaken = Conversation(call_id="d")
    asha, ravi = _user("asha", UserRole.ICR), _user("ravi", UserRole.ICR)
    meena = _user("meena", UserRole.SUPERVISOR)
    boss = _user("boss", UserRole.MANAGEMENT)

    assert may_change_call(asha, taken)
    assert not may_change_call(ravi, taken)
    assert may_change_call(meena, taken)
    assert may_change_call(ravi, untaken)
    assert not may_change_call(boss, taken)
    assert not may_change_call(boss, untaken)
