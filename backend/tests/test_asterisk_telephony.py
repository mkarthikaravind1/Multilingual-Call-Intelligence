"""The Asterisk provider: what the bridge service sends the backend, signed
as the bridge signs it, and the phone-call sweep that depends on the mapping."""

import base64
import hashlib
import hmac
import json
import time
from urllib.parse import urlencode
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.ai.complaint.provider import ComplaintDetectionProvider, ComplaintDetectionResult
from app.ai.question.provider import QuestionGenerationContext, QuestionSuggestionProvider
from app.ai.sentiment.provider import SentimentAnalysisProvider, SentimentLabel, SentimentResult
from app.api.app_factory import create_app
from app.api.wiring import build_api_services
from app.composition.providers import create_telephony_provider
from app.core.config import Settings
from app.core.production_checks import configuration_problems
from app.domain.conversation import Conversation, ConversationStatus
from app.domain.question_suggestion import QuestionSuggestion
from app.domain.telephony_call_mapping import TelephonyCallMapping
from app.services.call_service import CallService
from app.services.conversation_service import ConversationService
from app.services.in_memory_conversation_repository import InMemoryConversationRepository
from app.services.redis_telephony_call_mapping_repository import (
    RedisTelephonyCallMappingRepository,
)
from app.services.stale_call_service import StaleCallSweeper
from app.services.telephony_call_mapping_repository import (
    InMemoryTelephonyCallMappingRepository,
)
from app.services.telephony_call_service import TelephonyCallService
from app.telephony.asterisk.provider import (
    AsteriskConfigurationError,
    AsteriskTelephonyProvider,
)
from app.telephony.asterisk.signature import (
    MAX_AGE_SECONDS,
    NONCE_HEADER,
    SIGNATURE_HEADER,
    TIMESTAMP_HEADER,
    compute_request_signature,
    compute_signature,
    validate_signature,
)
from app.telephony.provider import (
    CallProviderStatus,
    DialPlan,
    InboundCallEvent,
    TelephonyStreamError,
    TelephonyWebhookError,
)

SECRET = "bridge-secret-for-the-tests-0123456789"
PATH = "/api/v1/telephony/asterisk/answer"
REQUEST_VECTOR = "0a39979a52c0c4681910c3d31b7364bf90996f84288e827ce467de0131d510eb"
URL = "http://testserver" + PATH


def _settings(**overrides) -> Settings:
    values = {"telephony_provider": "asterisk", "asterisk_bridge_secret": SECRET}
    values.update(overrides)
    return Settings(_env_file=None, **values)  # type: ignore[call-arg]


def _bridge_headers(
    path: str,
    params: dict[str, str],
    sent_at: int | None = None,
    nonce: str | None = None,
) -> dict:
    """The bridge's side, written out rather than taken from our own helper."""
    timestamp = str(int(time.time()) if sent_at is None else sent_at)
    nonce = nonce or uuid4().hex
    message = f"{timestamp}.{nonce}.{path}.{urlencode(sorted(params.items()))}"
    signature = hmac.new(SECRET.encode(), message.encode(), hashlib.sha256).hexdigest()
    return {SIGNATURE_HEADER: signature, TIMESTAMP_HEADER: timestamp, NONCE_HEADER: nonce}


# ---- Signature ----


def test_the_signature_is_the_one_the_bridge_computes():
    # The same vector is in telephony-bridge/tests/test_backend_and_targets.py.
    assert compute_signature(
        SECRET,
        "1763447100",
        PATH,
        {"To": "4400000000", "CallId": "1763.12", "From": "+919800000001"},
    ) == "676f114320b67a82b515614f6b445b5831c4c82301a5605e9ad99450486cf095"


def test_the_request_signature_is_the_one_the_bridge_computes():
    # The same vector is in telephony-bridge/tests/test_backend_and_targets.py.
    assert compute_request_signature(
        SECRET,
        "1763447100",
        "0f1e2d3c4b5a69788796a5b4c3d2e1f0",
        PATH,
        {"To": "4400000000", "CallId": "1763.12", "From": "+919800000001"},
    ) == REQUEST_VECTOR


def test_a_request_without_its_nonce_is_rejected():
    params = {"CallId": "1763.12"}
    headers = _bridge_headers(PATH, params)
    del headers[NONCE_HEADER]

    assert validate_signature(SECRET, headers, URL, params) is False


def test_a_changed_nonce_is_rejected():
    params = {"CallId": "1763.12"}
    headers = {**_bridge_headers(PATH, params), NONCE_HEADER: "another"}

    assert validate_signature(SECRET, headers, URL, params) is False


def test_an_over_long_nonce_is_rejected():
    params = {"CallId": "1763.12"}
    headers = _bridge_headers(PATH, params, nonce="n" * 129)

    assert validate_signature(SECRET, headers, URL, params) is False


def test_a_request_signed_as_the_bridge_does_is_accepted():
    params = {"CallId": "1763.12", "From": "+919800000001", "To": "+914400000000"}

    assert validate_signature(SECRET, _bridge_headers(PATH, params), URL, params) is True


def test_the_public_address_does_not_change_the_signature():
    params = {"CallId": "1763.12"}
    public = "https://calls.example.com" + PATH

    assert validate_signature(SECRET, _bridge_headers(PATH, params), public, params) is True


@pytest.mark.parametrize(
    "tamper",
    [
        lambda p: {**p, "To": "+910000000000"},
        lambda p: {**p, "Extra": "1"},
        lambda p: {k: v for k, v in p.items() if k != "From"},
    ],
)
def test_changed_form_fields_are_rejected(tamper):
    params = {"CallId": "1763.12", "From": "+919800000001", "To": "+914400000000"}
    headers = _bridge_headers(PATH, params)

    assert validate_signature(SECRET, headers, URL, tamper(params)) is False


def test_a_signature_for_another_webhook_is_rejected():
    params = {"CallId": "1763.12"}
    headers = _bridge_headers("/api/v1/telephony/asterisk/status", params)

    assert validate_signature(SECRET, headers, URL, params) is False


@pytest.mark.parametrize("age", [MAX_AGE_SECONDS + 5, -(MAX_AGE_SECONDS + 5)])
def test_an_old_or_future_request_is_rejected(age):
    params = {"CallId": "1763.12"}
    headers = _bridge_headers(PATH, params, sent_at=int(time.time()) - age)

    assert validate_signature(SECRET, headers, URL, params) is False


@pytest.mark.parametrize(
    "headers",
    [{}, {SIGNATURE_HEADER: "abc"}, {SIGNATURE_HEADER: "abc", TIMESTAMP_HEADER: "soon"}],
)
def test_missing_or_malformed_headers_are_rejected(headers):
    assert validate_signature(SECRET, headers, URL, {}) is False


# ---- Provider ----


@pytest.mark.parametrize("secret", ["", "not_configured", "replace-with-a-random-secret"])
def test_the_provider_needs_a_real_secret(secret):
    with pytest.raises(AsteriskConfigurationError):
        AsteriskTelephonyProvider(_settings(asterisk_bridge_secret=secret))


def test_the_factory_builds_the_asterisk_provider():
    assert isinstance(create_telephony_provider(_settings()), AsteriskTelephonyProvider)


def test_inbound_call_fields():
    event = AsteriskTelephonyProvider(_settings()).parse_inbound_call(
        {"CallId": "1763.12", "From": "+919800000001", "To": "+914400000000"}
    )

    assert event == InboundCallEvent("1763.12", "+919800000001", "+914400000000")


@pytest.mark.parametrize(
    "parse",
    ["parse_inbound_call", "parse_call_status"],
)
def test_a_request_without_a_call_id_is_refused(parse):
    with pytest.raises(TelephonyWebhookError):
        getattr(AsteriskTelephonyProvider(_settings()), parse)({"CallStatus": "completed"})


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("completed", CallProviderStatus.COMPLETED),
        ("no-answer", CallProviderStatus.NO_ANSWER),
        ("busy", CallProviderStatus.BUSY),
        ("cancel", CallProviderStatus.CANCELLED),
        ("failed", CallProviderStatus.FAILED),
        ("something-new", CallProviderStatus.UNKNOWN),
    ],
)
def test_call_status_values(raw, expected):
    event = AsteriskTelephonyProvider(_settings()).parse_call_status(
        {"CallId": "1763.12", "CallStatus": raw, "Duration": "12.5"}
    )

    assert event.status is expected
    assert event.duration_seconds == 12.5


def test_a_bad_duration_is_ignored():
    event = AsteriskTelephonyProvider(_settings()).parse_call_status(
        {"CallId": "1763.12", "CallStatus": "completed", "Duration": "soon"}
    )

    assert event.duration_seconds is None


def test_who_answered():
    event = AsteriskTelephonyProvider(_settings()).parse_dial_answer(
        {"CallId": "1763.12", "AnsweredTarget": "sip:1002@pbx.example.com"}
    )

    assert event.provider_call_id == "1763.12"
    assert event.answered_target == "sip:1002@pbx.example.com"


def test_a_dial_callback_without_the_target_is_refused():
    with pytest.raises(TelephonyWebhookError):
        AsteriskTelephonyProvider(_settings()).parse_dial_answer({"CallId": "1763.12"})


def test_the_answer_tells_the_bridge_who_to_ring():
    response = AsteriskTelephonyProvider(_settings()).build_stream_response(
        "wss://calls.example.com/stream",
        DialPlan(targets=("sip:1002@pbx.example.com", "+919800000002"), caller_id="+914400000000"),
    )

    assert response.content_type == "application/json"
    assert json.loads(response.content) == {
        "stream_url": "wss://calls.example.com/stream",
        "targets": ["sip:1002@pbx.example.com", "+919800000002"],
        "caller_id": "+914400000000",
        "dial_timeout_seconds": 30,
    }


def test_the_configured_targets_are_the_fallback():
    provider = AsteriskTelephonyProvider(
        _settings(
            asterisk_icr_dial_targets=" sip:1002@pbx.example.com , +919800000002 ",
            asterisk_icr_caller_id="+914400000000",
            asterisk_icr_dial_timeout_seconds=20,
        )
    )

    answer = json.loads(provider.build_stream_response("wss://x/stream").content)

    assert answer["targets"] == ["sip:1002@pbx.example.com", "+919800000002"]
    assert answer["caller_id"] == "+914400000000"
    assert answer["dial_timeout_seconds"] == 20


def test_media_frames_are_read_like_plivo_frames():
    provider = AsteriskTelephonyProvider(_settings())

    start = provider.parse_media_stream_event(
        {
            "event": "start",
            "start": {
                "tracks": ["inbound", "outbound"],
                "mediaFormat": {"encoding": "audio/x-mulaw", "sampleRate": 8000},
            },
        }
    )
    media = provider.parse_media_stream_event(
        {
            "event": "media",
            "media": {
                "track": "outbound",
                "chunk": 7,
                "payload": base64.b64encode(b"\xff" * 160).decode(),
            },
        },
        start.encoding,
    )

    assert start.sample_rate == 8000
    assert start.tracks == ("inbound", "outbound")
    assert media.track == "outbound"
    assert media.sequence == 7
    assert media.audio == b"\x00\x00" * 160
    assert provider.parse_media_stream_event({"event": "stop"}).event_type == "stop"


def test_an_unknown_media_frame_is_an_error():
    with pytest.raises(TelephonyStreamError):
        AsteriskTelephonyProvider(_settings()).parse_media_stream_event({"event": "dance"})


# ---- Production checks ----


def _production_settings(**overrides) -> Settings:
    values = {
        "asterisk_public_base_url": "https://calls.example.com",
        "asterisk_stream_base_url": "wss://calls.example.com",
        "asterisk_icr_dial_targets": "sip:1002@pbx.example.com",
    }
    values.update(overrides)
    return _settings(**values)


def _asterisk_problems(settings: Settings) -> list[str]:
    return [p for p in configuration_problems(settings) if "ASTERISK" in p or "TELEPHONY" in p]


def test_a_complete_asterisk_configuration_has_no_problems():
    assert _asterisk_problems(_production_settings()) == []


@pytest.mark.parametrize(
    "overrides, named",
    [
        ({"asterisk_bridge_secret": "short"}, "ASTERISK_BRIDGE_SECRET"),
        ({"asterisk_bridge_secret": "replace-with-" + "x" * 40}, "ASTERISK_BRIDGE_SECRET"),
        ({"asterisk_stream_base_url": "ws://calls.example.com"}, "ASTERISK_STREAM_BASE_URL"),
        ({"asterisk_public_base_url": "http://calls.example.com"}, "ASTERISK_PUBLIC_BASE_URL"),
        ({"asterisk_icr_dial_targets": " "}, "ASTERISK_ICR_DIAL_TARGETS"),
        ({"telephony_stream_auth_required": False}, "TELEPHONY_STREAM_AUTH_REQUIRED"),
    ],
)
def test_unsafe_asterisk_settings_are_named(overrides, named):
    problems = _asterisk_problems(_production_settings(**overrides))

    assert any(named in problem for problem in problems)


def test_plivo_settings_are_not_demanded_of_an_asterisk_system():
    problems = configuration_problems(_production_settings(plivo_auth_token="left-over-token"))

    assert not [p for p in problems if "PLIVO" in p]


def test_plivo_is_still_checked_when_it_is_the_provider():
    problems = configuration_problems(
        Settings(_env_file=None, plivo_auth_token="token", plivo_stream_base_url="ws://x")  # type: ignore[call-arg]
    )

    assert any("PLIVO_STREAM_BASE_URL" in p for p in problems)


# ---- The webhooks, end to end ----


class _NoComplaints(ComplaintDetectionProvider):
    def detect(self, conversation: Conversation) -> list[ComplaintDetectionResult]:
        return []


class _NeutralTone(SentimentAnalysisProvider):
    def analyze(self, conversation: Conversation) -> SentimentResult:
        return SentimentResult(SentimentLabel.NEUTRAL, 0.5, "No strong signal yet.")


class _NoQuestions(QuestionSuggestionProvider):
    def generate(self, context: QuestionGenerationContext) -> QuestionSuggestion | None:
        return None


def _services(settings: Settings):
    return build_api_services(_NoComplaints(), _NeutralTone(), _NoQuestions(), settings)


@pytest.fixture
def api(monkeypatch):
    settings = _settings(
        asterisk_stream_base_url="wss://calls.example.com",
        asterisk_icr_dial_targets="sip:1002@pbx.example.com",
    )
    monkeypatch.setattr("app.api.v1.telephony.get_settings", lambda: settings)
    services = _services(settings)
    assert isinstance(services.telephony_provider, AsteriskTelephonyProvider)
    with TestClient(create_app(services)) as client:
        yield client, services


def _post(client: TestClient, webhook: str, data: dict[str, str]):
    path = f"/api/v1/telephony/asterisk/{webhook}"
    return client.post(path, data=data, headers=_bridge_headers(path, data))


def test_a_whole_call_through_the_webhooks(api):
    client, services = api
    call = {"CallId": "1763.12", "From": "+919800000001", "To": "+914400000000"}

    answered = _post(client, "answer", call)

    assert answered.status_code == 200
    plan = answered.json()
    assert plan["targets"] == ["sip:1002@pbx.example.com"]
    assert plan["stream_url"].startswith("wss://calls.example.com/api/v1/calls/CALL-")
    assert "/telephony-stream?token=" in plan["stream_url"]
    call_id = services.telephony_call_service.resolve_call_id("1763.12")
    assert services.call_service.get_call(call_id).status is ConversationStatus.ACTIVE

    assert _post(
        client, "dial", {"CallId": "1763.12", "AnsweredTarget": "sip:1002@pbx.example.com"}
    ).status_code == 200
    ended = _post(
        client, "status", {"CallId": "1763.12", "CallStatus": "completed", "Duration": "42"}
    )

    assert ended.status_code == 200
    conversation = services.call_service.get_call(call_id)
    assert conversation.status is ConversationStatus.COMPLETED
    assert conversation.end_time == pytest.approx(conversation.start_time + 42)


def test_a_repeated_answer_keeps_the_call_and_gives_a_working_stream_address(api):
    client, services = api
    call = {"CallId": "1763.13", "From": "+919800000001", "To": "+914400000000"}

    first = _post(client, "answer", call).json()
    second = _post(client, "answer", call).json()

    path = "/api/v1/calls/"
    assert first["stream_url"].split(path)[1].split("/")[0] == (
        second["stream_url"].split(path)[1].split("/")[0]
    )


def test_a_withheld_caller_number_still_passes_the_signature(api):
    client, _ = api

    answered = _post(client, "answer", {"CallId": "1763.15", "From": "", "To": "4400000000"})

    assert answered.status_code == 200


def test_a_copy_of_a_signed_request_is_refused(api):
    client, _ = api
    path = "/api/v1/telephony/asterisk/answer"
    call = {"CallId": "1763.16", "From": "+919800000001", "To": "+914400000000"}
    headers = _bridge_headers(path, call)

    first = client.post(path, data=call, headers=headers)
    copy = client.post(path, data=call, headers=headers)

    assert first.status_code == 200
    assert copy.status_code == 403
    assert "token=" not in copy.text


def test_a_retry_with_a_new_nonce_in_the_same_second_is_accepted(api):
    client, _ = api
    path = "/api/v1/telephony/asterisk/answer"
    call = {"CallId": "1763.17", "From": "+919800000001", "To": "+914400000000"}
    now = int(time.time())

    first = client.post(path, data=call, headers=_bridge_headers(path, call, sent_at=now))
    retry = client.post(path, data=call, headers=_bridge_headers(path, call, sent_at=now))

    assert (first.status_code, retry.status_code) == (200, 200)


def test_the_nonce_is_remembered_for_as_long_as_its_timestamp_is_accepted():
    provider = AsteriskTelephonyProvider(_settings())

    assert provider.replay_key({NONCE_HEADER: "abc"}) == "abc"
    assert provider.replay_key({}) is None
    assert provider.replay_window_seconds >= 2 * MAX_AGE_SECONDS


def test_an_unsigned_request_is_refused(api):
    client, _ = api

    response = client.post("/api/v1/telephony/asterisk/answer", data={"CallId": "1763.14"})

    assert response.status_code == 403


def test_plivo_webhooks_do_not_exist_on_an_asterisk_system(api):
    client, _ = api

    response = client.post("/api/v1/telephony/plivo/answer", data={"CallUUID": "x"})

    assert response.status_code == 404


def test_asterisk_webhooks_do_not_exist_on_a_plivo_system():
    services = _services(
        Settings(_env_file=None, telephony_provider="plivo", plivo_auth_token="token")  # type: ignore[call-arg]
    )

    with TestClient(create_app(services)) as client:
        response = client.post("/api/v1/telephony/asterisk/answer", data={"CallId": "x"})

    assert response.status_code == 404


# ---- Deployment ----


def test_asterisk_runs_only_when_asked_for_and_ari_stays_private():
    from pathlib import Path

    import yaml

    deploy = Path(__file__).resolve().parents[2] / "deploy"
    services = yaml.safe_load((deploy / "docker-compose.prod.yml").read_text(encoding="utf-8"))[
        "services"
    ]

    for name in ("asterisk", "telephony-bridge"):
        assert services[name]["profiles"] == ["asterisk"]
        assert "ports" not in services[name]
    http_conf = (deploy / "asterisk" / "config" / "http.conf").read_text(encoding="utf-8")
    assert "bindaddr=127.0.0.1" in http_conf


def test_no_password_is_stored_in_the_asterisk_configuration():
    from pathlib import Path

    folder = Path(__file__).resolve().parents[2] / "deploy" / "asterisk" / "config"

    for path in folder.iterdir():
        assert "password" not in path.read_text(encoding="utf-8").lower()


# ---- Which calls are phone calls ----


class _FakeRedis:
    def __init__(self) -> None:
        self.store: dict[str, str] = {}

    def get(self, key):
        return self.store.get(key)

    def set(self, key, value, ex=None):
        self.store[key] = value


@pytest.mark.parametrize(
    "repository",
    [
        InMemoryTelephonyCallMappingRepository,
        lambda: RedisTelephonyCallMappingRepository(Settings(_env_file=None), _FakeRedis()),  # type: ignore[call-arg]
    ],
)
def test_the_mapping_knows_which_calls_came_from_a_provider(repository):
    mappings = repository()
    mappings.save(TelephonyCallMapping("asterisk", "1763.12", "CALL-000001", 1.0))

    assert mappings.has_call("CALL-000001") is True
    assert mappings.has_call("CALL-000002") is False


def test_a_phone_call_numbered_like_any_other_is_swept_and_a_manual_one_is_not():
    call_service = CallService(ConversationService(InMemoryConversationRepository()))
    telephony = TelephonyCallService(call_service, InMemoryTelephonyCallMappingRepository())
    phone = telephony.start_call_from_provider(
        "asterisk", InboundCallEvent("1763.12", "+919800000001", "+914400000000")
    )
    manual = call_service.new_call_id()
    call_service.start_call(manual, 0.0)
    now = [1_000_000.0]
    swept: list[str] = []
    sweeper = StaleCallSweeper(
        call_service,
        telephony.stream_is_open,
        lambda call_id, end_time: swept.append(call_id),
        idle_seconds=600.0,
        is_phone_call=telephony.is_phone_call,
        clock=lambda: now[0],
    )

    sweeper.run()
    now[0] += 601
    sweeper.run()

    assert phone.startswith("CALL-") and manual.startswith("CALL-")
    assert swept == [phone]
