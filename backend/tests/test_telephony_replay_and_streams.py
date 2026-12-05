"""Stage 5 of the security fixes (audit-report/, SEC-04, SEC-05, SEC-16):
replayed Plivo webhooks, one media stream per call, and the limits on calls
placed from the app."""

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.api.app_factory import create_app
from app.api.v1.telephony_ws import (
    STREAM_ALREADY_OPEN_CLOSE_CODE,
    STREAM_CALL_COMPLETED_CLOSE_CODE,
    _StreamLock,
)
from app.api.wiring import build_api_services
from app.core.config import Settings
from app.domain.conversation import CallDirection
from app.security.stream_token import create_stream_token
from app.services.call_routing_service import CallRoute
from app.services.call_service import CallService
from app.services.conversation_service import ConversationService
from app.services.in_memory_conversation_repository import InMemoryConversationRepository
from app.services.live_state_store import InMemoryLiveStateStore
from app.services.phone_call_service import PhoneCallService, PlaceCallError
from app.services.telephony_call_mapping_repository import (
    InMemoryTelephonyCallMappingRepository,
)
from app.services.telephony_call_service import TelephonyCallService
from app.telephony.plivo.signature import NONCE_HEADER, SIGNATURE_HEADER, compute_signature
from tests.test_click_to_call import _Control, _Routing, _user

TOKEN = "test-auth-token"
ANSWER = "/api/v1/telephony/plivo/answer"
STATUS = "/api/v1/telephony/plivo/status"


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


@pytest.fixture()
def plivo():
    settings = Settings(_env_file=None, plivo_auth_token=TOKEN)  # type: ignore[call-arg]
    services = build_api_services(_NoComplaints(), _Neutral(), _NoQuestions(), settings)
    return TestClient(create_app(services), raise_server_exceptions=False), services


def _signed(path: str, data: dict[str, str], nonce: str) -> dict[str, str]:
    url = f"http://testserver{path}"
    return {SIGNATURE_HEADER: compute_signature(TOKEN, url, nonce, data), NONCE_HEADER: nonce}


CALL = {"CallUUID": "plivo-uuid-1", "From": "+919800000001", "To": "+914400000000"}


# ---- Replayed webhooks ------------------------------------------------------------


def test_a_replayed_answer_webhook_is_refused_and_hands_out_no_token(plivo):
    client, _ = plivo
    headers = _signed(ANSWER, CALL, "nonce-a")

    first = client.post(ANSWER, data=CALL, headers=headers)
    replay = client.post(ANSWER, data=CALL, headers=headers)

    assert first.status_code == 200 and "token=" in first.text
    assert replay.status_code == 403
    assert replay.json()["detail"] == "Repeated webhook."
    assert "token=" not in replay.text


def test_plivo_asking_again_with_a_new_nonce_still_gets_the_same_call(plivo):
    client, _ = plivo

    first = client.post(ANSWER, data=CALL, headers=_signed(ANSWER, CALL, "nonce-a"))
    again = client.post(ANSWER, data=CALL, headers=_signed(ANSWER, CALL, "nonce-b"))

    assert again.status_code == 200
    call_id = first.text.split("/api/v1/calls/")[1].split("/")[0]
    assert again.text.split("/api/v1/calls/")[1].split("/")[0] == call_id


def test_a_nonce_seen_on_one_webhook_is_refused_on_another(plivo):
    client, _ = plivo
    client.post(ANSWER, data=CALL, headers=_signed(ANSWER, CALL, "nonce-a"))
    hung_up = {"CallUUID": "plivo-uuid-1", "CallStatus": "completed"}

    replayed = client.post(STATUS, data=hung_up, headers=_signed(STATUS, hung_up, "nonce-a"))
    fresh = client.post(STATUS, data=hung_up, headers=_signed(STATUS, hung_up, "nonce-c"))

    assert replayed.status_code == 403
    assert fresh.status_code == 200


def test_the_store_never_holds_the_nonce_itself(plivo):
    client, services = plivo
    client.post(ANSWER, data=CALL, headers=_signed(ANSWER, CALL, "nonce-secret-value"))

    keys = list(services.live_state_store._values)
    assert any(key.startswith("lock:webhook_seen:plivo:") or "webhook_seen" in key for key in keys)
    assert all("nonce-secret-value" not in key for key in keys)


def test_an_unreachable_store_does_not_stop_phone_calls(plivo):
    client, services = plivo

    def down(*args, **kwargs):
        raise ConnectionError("redis down")

    services.live_state_store.acquire_lock = down  # type: ignore[method-assign]
    headers = _signed(ANSWER, CALL, "nonce-a")

    assert client.post(ANSWER, data=CALL, headers=headers).status_code == 200


# ---- One media stream per call ------------------------------------------------------


def _close_code(client, url) -> int:
    with pytest.raises(WebSocketDisconnect) as closed:
        with client.websocket_connect(url) as socket:
            socket.receive_text()
    return closed.value.code


def test_a_second_stream_is_refused_while_the_first_sends_audio(plivo):
    client, services = plivo
    services.call_service.start_call("tel-1", 0.0)
    url = f"/api/v1/calls/tel-1/telephony-stream?token={create_stream_token('tel-1')}"
    first = _StreamLock(services.live_state_store, "tel-1")  # a stream already open
    assert first.take()

    assert _close_code(client, url) == STREAM_ALREADY_OPEN_CLOSE_CODE

    # The first one has ended: the call can be streamed again (a reconnect).
    # (No audio pipeline in this test, so that stream then stops with 1011.)
    first.release()
    assert _close_code(client, url) != STREAM_ALREADY_OPEN_CLOSE_CODE
    # And it gave the call back when it ended.
    assert _StreamLock(services.live_state_store, "tel-1").take()


def test_a_valid_token_opens_no_stream_once_the_call_has_ended(plivo):
    client, services = plivo
    services.call_service.start_call("tel-2", 0.0)
    url = f"/api/v1/calls/tel-2/telephony-stream?token={create_stream_token('tel-2')}"
    services.call_service.end_call("tel-2", 30.0)

    assert _close_code(client, url) == STREAM_CALL_COMPLETED_CLOSE_CODE
    # It never held the call either.
    assert _StreamLock(services.live_state_store, "tel-2").take()


def test_a_dead_streams_hold_runs_out_so_the_provider_can_reconnect():
    now = [0.0]
    store = InMemoryLiveStateStore(clock=lambda: now[0])
    first, second = _StreamLock(store, "c1"), _StreamLock(store, "c1")

    assert first.take()
    assert not second.take()
    now[0] = 4.0
    assert first.keep()  # still sending: renewed
    now[0] = 8.0
    assert not second.take()  # renewed at 4 s, good until 9 s
    now[0] = 9.5
    assert second.take()  # the first went quiet
    assert not first.keep()  # and must stop
    second.release()
    assert _StreamLock(store, "c1").take()


def test_without_a_store_streams_are_not_limited():
    assert _StreamLock(None, "c1").take()
    assert _StreamLock(None, "c1").keep()


# ---- Calls placed from the app --------------------------------------------------------


def _phone(prefixes=("+91",), daily_limit=0, store=None, routing=None):
    calls = CallService(ConversationService(InMemoryConversationRepository()))
    telephony = TelephonyCallService(
        calls, InMemoryTelephonyCallMappingRepository(), call_routing=routing or _Routing()
    )
    control = _Control()
    service = PhoneCallService(
        control,
        telephony,
        calls,
        default_country_code="91",
        dial_timeout_seconds=25,
        allowed_prefixes=prefixes,
        daily_limit=daily_limit,
        limits_store=store,
    )
    return service, control


@pytest.mark.parametrize("number", ["+1 900 555 0100", "+44 20 7946 0000", "00 882 1234 5678"])
def test_numbers_outside_the_allowed_prefixes_are_not_rung(number):
    service, control = _phone()

    with pytest.raises(PlaceCallError) as refused:
        service.place_call(_user(), number)

    assert refused.value.code == "destination_not_allowed"
    assert control.placed == []


@pytest.mark.parametrize("number", ["9800000001", "+91 98000 00001", "098000 00001"])
def test_indian_numbers_are_rung(number):
    service, control = _phone()

    service.place_call(_user(), number)

    assert len(control.placed) == 1


def test_an_executive_can_place_only_so_many_calls_a_day():
    store = InMemoryLiveStateStore()
    service, control = _phone(daily_limit=2, store=store)

    service.place_call(_user(), "9800000001")
    service.place_call(_user(), "9800000002")
    with pytest.raises(PlaceCallError) as refused:
        service.place_call(_user(), "9800000003")

    assert refused.value.code == "daily_limit"
    assert len(control.placed) == 2
    # Another executive has their own count.
    other = _Routing(
        CallRoute(
            direction=CallDirection.OUTBOUND,
            location_id="chennai",
            executive_user_id="exec-2",
            customer_number="+919800000009",
            dial_targets=("+919800000009",),
        )
    )
    service2, control2 = _phone(daily_limit=2, store=store, routing=other)
    service2.place_call(_user(user_id="exec-2", dial_target="sip:1003@pbx.local"), "9800000009")
    assert len(control2.placed) == 1


def test_no_prefixes_and_no_limit_ring_anything():
    service, control = _phone(prefixes=(), daily_limit=0)

    service.place_call(_user(), "+1 900 555 0100")

    assert len(control.placed) == 1


def test_the_api_explains_both_refusals():
    from app.api.v1.click_to_call import _ERRORS

    assert _ERRORS["destination_not_allowed"][0] == 422
    assert _ERRORS["daily_limit"][0] == 429
