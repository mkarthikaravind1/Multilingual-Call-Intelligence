"""Calls placed from the app, and Complete call and Hold acting on the phone."""

import dataclasses
import threading
from urllib.parse import parse_qsl

import httpx
import pytest
from fastapi.testclient import TestClient

from app.ai.complaint.provider import ComplaintDetectionProvider, ComplaintDetectionResult
from app.ai.question.provider import QuestionGenerationContext, QuestionSuggestionProvider
from app.ai.sentiment.provider import SentimentAnalysisProvider, SentimentLabel, SentimentResult
from app.api.app_factory import create_app
from app.api.security_dependencies import get_signed_in_user
from app.api.wiring import build_api_services
from app.core.config import Settings
from app.domain.conversation import CallDirection, Conversation, ConversationStatus
from app.domain.question_suggestion import QuestionSuggestion
from app.domain.telephony_call_mapping import TelephonyCallMapping
from app.domain.user import User, UserRole
from app.services.call_routing_service import CallRoute
from app.services.call_service import CallService
from app.services.conversation_service import ConversationService
from app.services.in_memory_conversation_repository import InMemoryConversationRepository
from app.services.phone_call_service import PhoneCallService, PlaceCallError
from app.services.redis_telephony_call_mapping_repository import (
    RedisTelephonyCallMappingRepository,
)
from app.services.telephony_call_mapping_repository import (
    InMemoryTelephonyCallMappingRepository,
)
from app.services.telephony_call_service import TelephonyCallService
from app.telephony.asterisk.control import BridgeCallControl, CallControlError
from app.telephony.asterisk.signature import (
    SIGNATURE_HEADER,
    TIMESTAMP_HEADER,
    compute_signature,
)
from app.telephony.provider import InboundCallEvent

SECRET = "bridge-secret-for-the-tests-0123456789"
EXECUTIVE_TARGET = "sip:1002@pbx.local"
CUSTOMER = "+919800000001"


def _user(**overrides) -> User:
    values = {
        "user_id": "exec-1",
        "email": "exec@example.com",
        "password_hash": "x",
        "role": UserRole.ICR,
        "is_active": True,
        "created_at": 1.0,
        "location_id": "chennai",
        "dial_target": EXECUTIVE_TARGET,
    }
    values.update(overrides)
    return User(**values)


class _Routing:
    def __init__(self, route: CallRoute | None = None) -> None:
        self.route_result = route or CallRoute(
            direction=CallDirection.OUTBOUND,
            location_id="chennai",
            executive_user_id="exec-1",
            customer_number=CUSTOMER,
            dial_targets=(CUSTOMER,),
        )
        self.asked: list[tuple[str, str]] = []

    def route(self, from_number: str, to_number: str) -> CallRoute:
        self.asked.append((from_number, to_number))
        return self.route_result


class _Control:
    def __init__(self, error: str | None = None) -> None:
        self.error = error
        self.placed: list[tuple] = []
        self.hung_up: list[str] = []
        self.holds: list[tuple] = []

    def place_call(self, call_id, from_address, to_number, timeout_seconds):
        self.placed.append((call_id, from_address, to_number, timeout_seconds))
        if self.error:
            raise CallControlError(self.error)

    def hang_up(self, call_id):
        self.hung_up.append(call_id)
        if self.error:
            raise CallControlError(self.error)

    def set_hold(self, call_id, on_hold, customer_is_caller):
        self.holds.append((call_id, on_hold, customer_is_caller))
        if self.error:
            raise CallControlError(self.error)


def _scene(control: _Control | None = None, routing: _Routing | None = None):
    calls = CallService(ConversationService(InMemoryConversationRepository()))
    telephony = TelephonyCallService(
        calls, InMemoryTelephonyCallMappingRepository(), call_routing=routing or _Routing()
    )
    control = control or _Control()
    service = PhoneCallService(
        control, telephony, calls, default_country_code="91", dial_timeout_seconds=25
    )
    return service, control, calls, telephony


# ---- Placing a call ----


def test_the_call_is_recorded_as_the_executives_outgoing_call():
    service, control, _, telephony = _scene()

    call = service.place_call(_user(), "98000 00001")

    assert call.status is ConversationStatus.ACTIVE
    assert call.direction is CallDirection.OUTBOUND
    assert call.executive_user_id == "exec-1"
    provider_call_id, from_address, to_number, timeout = control.placed[0]
    assert provider_call_id.startswith("c2c-")
    assert (from_address, to_number, timeout) == (EXECUTIVE_TARGET, CUSTOMER, 25)
    assert telephony.resolve_call_id(provider_call_id) == call.call_id


@pytest.mark.parametrize("number", ["", "12345", "not a number"])
def test_an_unusable_number_rings_nobody(number):
    service, control, _, _ = _scene()

    with pytest.raises(PlaceCallError, match="invalid_number"):
        service.place_call(_user(), number)

    assert control.placed == []


def test_an_executive_without_a_phone_cannot_place_a_call():
    service, control, _, _ = _scene()

    with pytest.raises(PlaceCallError, match="no_dial_target"):
        service.place_call(_user(dial_target=None), CUSTOMER)

    assert control.placed == []


@pytest.mark.parametrize("role", [UserRole.ADMIN, UserRole.MANAGEMENT])
def test_roles_that_take_no_calls_cannot_place_one(role):
    service, _, _, _ = _scene()

    assert service.placing_calls(_user(role=role)).reason == "role"


def test_our_own_service_centres_number_is_refused():
    routing = _Routing(CallRoute(direction=CallDirection.INBOUND, location_id="chennai"))
    service, control, calls, _ = _scene(routing=routing)

    with pytest.raises(PlaceCallError, match="not_routable"):
        service.place_call(_user(), CUSTOMER)

    assert control.placed == []
    assert not calls.list_calls(10, 0)


def test_a_call_the_phone_system_refuses_does_not_stay_active():
    service, _, calls, _ = _scene(_Control("executive_offline"))

    with pytest.raises(PlaceCallError, match="executive_offline"):
        service.place_call(_user(), CUSTOMER)

    (call,) = calls.list_calls(10, 0)
    assert call.status is ConversationStatus.COMPLETED


# ---- Acting on the phone call ----


def _placed_call(service) -> str:
    return service.place_call(_user(), CUSTOMER).call_id


def test_completing_a_phone_call_hangs_it_up():
    service, control, _, _ = _scene()
    call_id = _placed_call(service)

    service.hang_up(call_id)

    assert control.hung_up == [control.placed[0][0]]


def test_hanging_up_waits_for_the_last_words_to_be_transcribed():
    service, _, _, telephony = _scene()
    call_id = _placed_call(service)
    telephony.stream_opened(call_id)
    drained = threading.Event()

    def last_words_done() -> None:
        drained.set()
        telephony.stream_drained(call_id)

    threading.Timer(0.2, last_words_done).start()
    service.hang_up(call_id)

    assert drained.is_set()


def test_trouble_hanging_up_is_not_passed_on():
    service, control, _, _ = _scene()
    call_id = _placed_call(service)
    control.error = "bridge_unavailable"

    service.hang_up(call_id)
    service.set_hold(call_id, True)

    assert len(control.hung_up) == 1


def test_hold_on_an_outgoing_call_holds_the_party_that_was_rung():
    service, control, _, _ = _scene()
    call_id = _placed_call(service)

    service.set_hold(call_id, True)
    service.set_hold(call_id, False)

    provider_call_id = control.placed[0][0]
    assert control.holds == [(provider_call_id, True, False), (provider_call_id, False, False)]


def test_hold_on_an_incoming_call_holds_the_caller():
    routing = _Routing(CallRoute(customer_number=CUSTOMER))
    service, control, _, telephony = _scene(routing=routing)
    event = InboundCallEvent("1763.12", CUSTOMER, "+914400000000")
    call_id = telephony.start_call_from_provider("asterisk", event, routing.route_result)

    service.set_hold(call_id, True)

    assert control.holds == [("1763.12", True, True)]


@pytest.mark.parametrize("provider", ["plivo", "test"])
def test_calls_from_elsewhere_are_left_alone(provider):
    service, control, _, telephony = _scene()
    event = InboundCallEvent("other-1", CUSTOMER, "+914400000000")
    call_id = telephony.start_call_from_provider(provider, event)

    service.hang_up(call_id)
    service.set_hold(call_id, True)

    assert control.hung_up == []
    assert control.holds == []


def test_a_manual_call_is_left_alone():
    service, control, calls, _ = _scene()
    calls.start_call("CALL-000009", 0.0)

    service.hang_up("CALL-000009")
    service.set_hold("CALL-000009", True)

    assert control.hung_up == []
    assert control.holds == []


class _FakeRedis:
    def __init__(self) -> None:
        self.store: dict[str, str] = {}

    def get(self, key):
        return self.store.get(key)

    def set(self, key, value, ex=None):
        self.store[key] = value


def test_redis_finds_the_phone_call_behind_a_call():
    mappings = RedisTelephonyCallMappingRepository(Settings(_env_file=None), _FakeRedis())  # type: ignore[call-arg]
    mapping = TelephonyCallMapping("asterisk", "c2c-1", "CALL-000001", 1.0)

    mappings.save(mapping)

    assert mappings.get_by_call_id("CALL-000001") == mapping
    assert mappings.get_by_call_id("CALL-000002") is None
    assert mappings.has_call("CALL-000001") is True


# ---- Commands sent to the bridge ----


def _bridge(handler) -> BridgeCallControl:
    return BridgeCallControl(
        "http://bridge:8099/", SECRET, transport=httpx.MockTransport(handler)
    )


def test_commands_are_signed_as_the_bridge_expects():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["path"] = request.url.path
        seen["form"] = dict(parse_qsl(request.content.decode()))
        seen["headers"] = {
            SIGNATURE_HEADER: request.headers[SIGNATURE_HEADER],
            TIMESTAMP_HEADER: request.headers[TIMESTAMP_HEADER],
        }
        return httpx.Response(200, json={"status": "ringing"})

    _bridge(handler).place_call("c2c-1", EXECUTIVE_TARGET, CUSTOMER, 25)

    assert seen["path"] == "/control/calls"
    assert seen["form"] == {
        "CallId": "c2c-1",
        "From": EXECUTIVE_TARGET,
        "To": CUSTOMER,
        "DialTimeout": "25",
    }
    # Commands carry no nonce: the bridge remembers their signatures.
    assert seen["headers"][SIGNATURE_HEADER] == compute_signature(
        SECRET, seen["headers"][TIMESTAMP_HEADER], "/control/calls", seen["form"]
    )


def test_the_bridges_reason_is_passed_on():
    control = _bridge(lambda _: httpx.Response(409, json={"error": "executive_offline"}))

    with pytest.raises(CallControlError, match="executive_offline"):
        control.place_call("c2c-1", EXECUTIVE_TARGET, CUSTOMER, 25)


def test_a_bridge_that_cannot_be_reached_is_named():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    with pytest.raises(CallControlError, match="bridge_unavailable"):
        _bridge(handler).hang_up("c2c-1")


def test_hanging_up_a_call_that_has_already_ended_is_fine():
    _bridge(lambda _: httpx.Response(404, json={"found": False})).hang_up("c2c-1")


# ---- The API ----


class _NoComplaints(ComplaintDetectionProvider):
    def detect(self, conversation: Conversation) -> list[ComplaintDetectionResult]:
        return []


class _NeutralTone(SentimentAnalysisProvider):
    def analyze(self, conversation: Conversation) -> SentimentResult:
        return SentimentResult(SentimentLabel.NEUTRAL, 0.5, "No strong signal yet.")


class _NoQuestions(QuestionSuggestionProvider):
    def generate(self, context: QuestionGenerationContext) -> QuestionSuggestion | None:
        return None


class _FakePhoneCalls:
    def __init__(self, service: PhoneCallService, calls: CallService) -> None:
        self.service = service
        self.calls = calls
        self.hung_up: list[str] = []
        self.holds: list[tuple] = []

    def placing_calls(self, user):
        return self.service.placing_calls(user)

    def place_call(self, user, number):
        return self.service.place_call(user, number)

    def hang_up(self, call_id):
        self.hung_up.append(call_id)
        self.status_at_hang_up = self.calls.get_call(call_id).status

    def set_hold(self, call_id, on_hold):
        self.holds.append((call_id, on_hold))


def _client(user: User, control: _Control | None = None, configured: bool = True):
    services = build_api_services(
        _NoComplaints(), _NeutralTone(), _NoQuestions(), Settings(_env_file=None)  # type: ignore[call-arg]
    )
    routing = _Routing()
    telephony = TelephonyCallService(
        services.call_service, InMemoryTelephonyCallMappingRepository(), call_routing=routing
    )
    phone_calls = _FakePhoneCalls(
        PhoneCallService(
            control or _Control(),
            telephony,
            services.call_service,
            default_country_code="91",
            dial_timeout_seconds=25,
        ),
        services.call_service,
    )
    app = create_app(
        dataclasses.replace(services, phone_calls=phone_calls if configured else None)
    )
    app.dependency_overrides[get_signed_in_user] = lambda: user
    return TestClient(app), phone_calls


def test_the_app_is_told_when_it_can_place_calls():
    client, _ = _client(_user())

    assert client.get("/api/v1/click-to-call").json() == {"available": True, "reason": None}


def test_the_app_is_told_why_it_cannot():
    no_phone, _ = _client(_user(dial_target=None))
    no_bridge, _ = _client(_user(), configured=False)

    assert no_phone.get("/api/v1/click-to-call").json()["reason"] == "no_dial_target"
    assert no_bridge.get("/api/v1/click-to-call").json()["reason"] == "not_configured"


def test_placing_a_call_returns_the_call_to_open():
    client, _ = _client(_user())

    response = client.post("/api/v1/click-to-call", json={"customer_number": "9800000001"})

    assert response.status_code == 201
    assert response.json()["call_id"].startswith("CALL-")
    assert response.json()["status"] == "active"


@pytest.mark.parametrize(
    "error, status, words",
    [
        ("executive_offline", 409, "softphone"),
        ("bridge_unavailable", 503, "not available"),
        ("something_new", 502, "Try again"),
    ],
)
def test_the_executive_is_told_what_went_wrong(error, status, words):
    client, _ = _client(_user(), _Control(error))

    response = client.post("/api/v1/click-to-call", json={"customer_number": "9800000001"})

    assert response.status_code == status
    assert words in response.json()["detail"]


def test_a_bad_number_gets_a_clear_message():
    client, _ = _client(_user())

    response = client.post("/api/v1/click-to-call", json={"customer_number": "12"})

    assert response.status_code == 422
    assert "full phone number" in response.json()["detail"]


def test_a_system_without_the_bridge_says_so():
    client, _ = _client(_user(), configured=False)

    response = client.post("/api/v1/click-to-call", json={"customer_number": "9800000001"})

    assert response.status_code == 503


@pytest.mark.parametrize("role", [UserRole.ADMIN, UserRole.MANAGEMENT])
def test_roles_that_take_no_calls_are_refused(role):
    client, _ = _client(_user(role=role))

    assert client.get("/api/v1/click-to-call").status_code == 403
    assert (
        client.post("/api/v1/click-to-call", json={"customer_number": "9800000001"}).status_code
        == 403
    )


def test_complete_and_hold_buttons_reach_the_phone():
    client, phone_calls = _client(_user())
    call_id = client.post("/api/v1/calls", json={"start_time": None}).json()["call_id"]

    assert client.post(f"/api/v1/calls/{call_id}/hold", json={}).status_code == 200
    assert client.post(f"/api/v1/calls/{call_id}/resume", json={}).status_code == 200
    assert client.post(f"/api/v1/calls/{call_id}/complete", json={}).status_code == 200

    assert phone_calls.holds == [(call_id, True), (call_id, False)]
    assert phone_calls.hung_up == [call_id]
    # Hung up first: completing the call would discard its last words.
    assert phone_calls.status_at_hang_up is ConversationStatus.ACTIVE
