import asyncio
from urllib.parse import parse_qsl

import pytest
from aiohttp import ClientSession, web
from aiohttp.test_utils import TestServer

from bridge.backend import (
    NONCE_HEADER,
    SIGNATURE_HEADER,
    TIMESTAMP_HEADER,
    BackendClient,
    compute_request_signature,
    compute_signature,
)
from bridge.config import ConfigError, load_config
from bridge.targets import caller_address, dial_string
from fakes import config

SECRET = "bridge-secret-for-the-tests-0123456789"


def test_the_request_signature_is_the_one_the_backend_checks():
    # The same vector is in backend/tests/test_asterisk_telephony.py.
    assert compute_request_signature(
        SECRET,
        "1763447100",
        "0f1e2d3c4b5a69788796a5b4c3d2e1f0",
        "/api/v1/telephony/asterisk/answer",
        {"To": "4400000000", "CallId": "1763.12", "From": "+919800000001"},
    ) == "0a39979a52c0c4681910c3d31b7364bf90996f84288e827ce467de0131d510eb"


def test_the_signature_is_the_one_the_backend_checks():
    # The same vector is in backend/tests/test_asterisk_telephony.py.
    assert compute_signature(
        SECRET,
        "1763447100",
        "/api/v1/telephony/asterisk/answer",
        {"To": "4400000000", "CallId": "1763.12", "From": "+919800000001"},
    ) == "676f114320b67a82b515614f6b445b5831c4c82301a5605e9ad99450486cf095"


class Server:
    def __init__(self, responses: list) -> None:
        self.responses = list(responses)
        self.requests: list[tuple[str, dict, dict]] = []

    async def handler(self, request: web.Request) -> web.Response:
        body = dict(parse_qsl(await request.text(), keep_blank_values=True))
        self.requests.append((request.path, body, dict(request.headers)))
        response = self.responses.pop(0) if self.responses else 200
        if isinstance(response, dict):
            return web.json_response(response)
        return web.Response(status=response)


async def _no_wait(_seconds: float) -> None:
    return None


def _exchange(server: Server, ask):
    async def main():
        application = web.Application()
        application.router.add_post("/api/v1/telephony/asterisk/{webhook}", server.handler)
        test_server = TestServer(application)
        await test_server.start_server()
        try:
            async with ClientSession() as http:
                client = BackendClient(
                    http,
                    str(test_server.make_url("/")),
                    SECRET,
                    sleep=_no_wait,
                    clock=lambda: 1763447100.0,
                )
                return await ask(client)
        finally:
            await test_server.close()

    return asyncio.run(asyncio.wait_for(main(), 10))


PLAN = {
    "stream_url": "wss://calls.example.com/stream?token=t",
    "targets": ["sip:1002@pbx.example.com"],
    "caller_id": None,
    "dial_timeout_seconds": 25,
}


def test_the_answer_is_signed_and_read():
    server = Server([PLAN])

    plan = _exchange(server, lambda c: c.answer("1763.12", "+919800000001", "4400000000"))

    assert plan.stream_url == PLAN["stream_url"]
    assert plan.targets == ("sip:1002@pbx.example.com",)
    assert plan.dial_timeout_seconds == 25
    path, body, headers = server.requests[0]
    assert body == {"CallId": "1763.12", "From": "+919800000001", "To": "4400000000"}
    assert headers[TIMESTAMP_HEADER] == "1763447100"
    assert len(headers[NONCE_HEADER]) == 32
    assert headers[SIGNATURE_HEADER] == compute_request_signature(
        SECRET, "1763447100", headers[NONCE_HEADER], path, body
    )


def test_a_failing_backend_is_asked_again():
    server = Server([503, PLAN])

    plan = _exchange(server, lambda c: c.answer("1763.12", "a", "b"))

    assert plan is not None
    assert len(server.requests) == 2


def test_every_attempt_has_its_own_nonce():
    # The backend refuses a nonce it has seen, even from a genuine retry.
    server = Server([503, PLAN])

    _exchange(server, lambda c: c.answer("1763.12", "a", "b"))

    first, second = (headers[NONCE_HEADER] for _, _, headers in server.requests)
    assert first != second


def test_a_refusal_is_not_retried():
    server = Server([403, PLAN])

    assert _exchange(server, lambda c: c.answer("1763.12", "a", "b")) is None
    assert len(server.requests) == 1


def test_the_backend_never_answering_gives_no_plan():
    server = Server([500, 500, 500])

    assert _exchange(server, lambda c: c.answer("1763.12", "a", "b")) is None
    assert len(server.requests) == 2


def test_an_unreadable_answer_gives_no_plan():
    server = Server([{"stream_url": "x"}])

    assert _exchange(server, lambda c: c.answer("1763.12", "a", "b")) is None


def test_the_end_of_a_call_is_reported_until_it_arrives():
    server = Server([500, 500, 200])

    assert _exchange(server, lambda c: c.status("1763.12", "completed", 42.5)) is True
    assert server.requests[-1][1] == {
        "CallId": "1763.12",
        "CallStatus": "completed",
        "Duration": "42.500",
    }


def test_who_answered_is_reported():
    server = Server([200])

    assert _exchange(server, lambda c: c.dial_answered("1763.12", "sip:1002@x")) is True
    assert server.requests[0][1] == {"CallId": "1763.12", "AnsweredTarget": "sip:1002@x"}


# ---- Addresses ----


@pytest.mark.parametrize(
    "target, expected",
    [
        ("sip:1002@pbx.example.com", "PJSIP/1002"),
        ("SIP:1002@PBX.example.com", "PJSIP/1002"),
        ("sip:1002@elsewhere.example.com", None),
        ("+919800000001", "PJSIP/1001"),
        ("+919999999999", None),
    ],
)
def test_how_a_target_is_rung(target, expected):
    assert dial_string(target, config()) == expected


def test_a_phone_number_uses_the_trunk_when_there_is_one():
    assert (
        dial_string("+919999999999", config(trunk_endpoint="carrier"))
        == "PJSIP/+919999999999@carrier"
    )


def test_a_customer_is_known_by_their_number():
    channel = {"name": "PJSIP/carrier-00000001", "caller": {"number": "+919800000001"}}

    assert caller_address(channel, config()) == "+919800000001"


def test_a_softphone_with_only_an_extension_is_known_by_its_sip_address():
    channel = {"name": "PJSIP/1002-0000000a", "caller": {"number": "1002"}}

    assert caller_address(channel, config()) == "sip:1002@pbx.example.com"


def test_a_withheld_number_on_the_trunk_stays_unknown():
    channel = {"name": "PJSIP/carrier-00000001", "caller": {"number": ""}}

    assert caller_address(channel, config(trunk_endpoint="carrier")) == ""


# ---- Settings ----

REQUIRED = {
    "ARI_URL": "http://127.0.0.1:8088/",
    "ARI_USERNAME": "bridge",
    "ARI_PASSWORD": "secret",
    "BACKEND_URL": "https://calls.example.com/",
    "ASTERISK_BRIDGE_SECRET": SECRET,
    "SIP_DOMAIN": "PBX.Example.com",
}


def test_settings_are_read():
    settings = load_config(
        {
            **REQUIRED,
            "TEST_PHONE_MAP": "+919800000001=1001, +919800000002=1003",
            "FALLBACK_TARGETS": "sip:1002@pbx.example.com, +919800000003",
            "RTP_PORT_START": "42000",
        }
    )

    assert settings.ari_url == "http://127.0.0.1:8088"
    assert settings.sip_domain == "pbx.example.com"
    assert settings.phone_map == {"+919800000001": "1001", "+919800000002": "1003"}
    assert settings.fallback_targets == ("sip:1002@pbx.example.com", "+919800000003")
    assert settings.rtp_port_start == 42000


def test_missing_settings_are_all_named():
    with pytest.raises(ConfigError, match="ARI_PASSWORD, ASTERISK_BRIDGE_SECRET"):
        load_config({k: v for k, v in REQUIRED.items() if k not in {"ARI_PASSWORD", "ASTERISK_BRIDGE_SECRET"}})


def test_a_malformed_phone_map_is_refused():
    with pytest.raises(ConfigError, match="TEST_PHONE_MAP"):
        load_config({**REQUIRED, "TEST_PHONE_MAP": "+919800000001"})
