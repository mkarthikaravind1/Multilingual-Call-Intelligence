"""What the app asks the bridge to do: place a call, hang up, hold."""

import asyncio
import time

import pytest
from aiohttp.test_utils import TestClient, TestServer

from bridge.app import BridgeApp, PlaceCallError, health_app
from bridge.backend import (
    SIGNATURE_HEADER,
    TIMESTAMP_HEADER,
    CallPlan,
    compute_signature,
)
from fakes import FakeAri, FakeBackend, caller_channel, config, settle

CALL_ID = "c2c-1234"
EXECUTIVE = "sip:1002@pbx.example.com"
CUSTOMER = "+919800000001"


def _plan() -> CallPlan:
    return CallPlan("", (CUSTOMER,), "+914400000000", 30)


class Scene:
    def __init__(self) -> None:
        self.ari = FakeAri()
        self.backend = FakeBackend(_plan())
        self.app = BridgeApp(config(), self.ari, self.backend, http=None)  # type: ignore[arg-type]

    async def stasis_start(self, channel_id: str) -> None:
        await self.app.handle_event({"type": "StasisStart", "channel": {"id": channel_id}})
        await settle()

    async def gone(self, channel_id: str, cause: int = 16) -> None:
        await self.app.handle_event(
            {"type": "ChannelDestroyed", "channel": {"id": channel_id}, "cause": cause}
        )
        await settle()

    async def placed(self) -> None:
        await self.app.place_call(CALL_ID, EXECUTIVE, CUSTOMER, 25)
        await settle()

    async def connected(self) -> str:
        await self.placed()
        await self.stasis_start(CALL_ID)
        leg = self.ari.named("originate")[1][1]
        await self.stasis_start(leg)
        return leg


def run(scenario):
    asyncio.run(asyncio.wait_for(scenario(), 10))


def test_the_executive_is_rung_first_and_sees_the_customers_number():
    async def scenario():
        scene = Scene()

        await scene.placed()

        assert scene.ari.named("originate") == [
            ("originate", CALL_ID, "PJSIP/1002", CUSTOMER, 25)
        ]
        assert scene.backend.answers == []

    run(scenario)


def test_the_customer_is_rung_once_the_executive_answers():
    async def scenario():
        scene = Scene()
        await scene.placed()

        await scene.stasis_start(CALL_ID)

        assert scene.backend.answers == [(CALL_ID, EXECUTIVE, CUSTOMER)]
        assert scene.ari.named("ring") == [("ring", CALL_ID)]
        customer_leg = scene.ari.named("originate")[1]
        assert customer_leg[2:] == ("PJSIP/1001", "+914400000000", 30)

    run(scenario)


def test_both_sides_are_connected_when_the_customer_answers():
    async def scenario():
        scene = Scene()

        leg = await scene.connected()

        assert scene.ari.bridges[f"call-{CALL_ID}"]["channels"] == [CALL_ID, leg]
        assert scene.ari.named("stop_ring") == [("stop_ring", CALL_ID)]
        assert scene.ari.named("answer") == []  # the executive already answered
        assert scene.backend.dials == [(CALL_ID, CUSTOMER)]

    run(scenario)


@pytest.mark.parametrize(
    "cause, status", [(19, "no-answer"), (17, "busy"), (38, "failed")]
)
def test_the_executive_not_answering_ends_the_call_without_ringing_the_customer(cause, status):
    async def scenario():
        scene = Scene()
        await scene.placed()

        await scene.gone(CALL_ID, cause)

        assert len(scene.ari.named("originate")) == 1
        assert [s[:2] for s in scene.backend.statuses] == [(CALL_ID, status)]
        assert scene.app.active_calls == 0

    run(scenario)


def test_the_customer_not_answering_hangs_up_the_executive():
    async def scenario():
        scene = Scene()
        await scene.placed()
        await scene.stasis_start(CALL_ID)
        leg = scene.ari.named("originate")[1][1]

        await scene.gone(leg, 19)

        assert [s[1] for s in scene.backend.statuses] == ["no-answer"]
        assert ("hangup", CALL_ID, "no_answer") in scene.ari.calls

    run(scenario)


def test_nobody_else_is_rung_when_the_backend_cannot_be_reached_mid_call():
    async def scenario():
        scene = Scene()
        scene.app = BridgeApp(
            config(fallback_targets=("sip:1003@pbx.example.com",)),
            scene.ari,
            scene.backend,
            http=None,  # type: ignore[arg-type]
        )
        scene.backend.plan = None
        await scene.placed()

        await scene.stasis_start(CALL_ID)

        assert len(scene.ari.named("originate")) == 1
        assert [s[1] for s in scene.backend.statuses] == ["failed"]

    run(scenario)


def test_an_offline_executive_is_told_at_once():
    async def scenario():
        scene = Scene()
        scene.ari.offline.add("1002")

        with pytest.raises(PlaceCallError, match="executive_offline"):
            await scene.app.place_call(CALL_ID, EXECUTIVE, CUSTOMER, 25)

        assert scene.ari.named("originate") == []
        assert scene.app.active_calls == 0

    run(scenario)


def test_an_executive_this_server_cannot_reach_is_refused():
    async def scenario():
        scene = Scene()

        with pytest.raises(PlaceCallError, match="executive_unreachable"):
            await scene.app.place_call(CALL_ID, "sip:1002@elsewhere.example.com", CUSTOMER, 25)

    run(scenario)


def test_asterisk_refusing_the_call_is_reported_and_forgotten():
    async def scenario():
        scene = Scene()
        scene.ari.failing.add("originate")

        with pytest.raises(PlaceCallError, match="dial_failed"):
            await scene.app.place_call(CALL_ID, EXECUTIVE, CUSTOMER, 25)

        assert scene.app.active_calls == 0

    run(scenario)


def test_placing_the_same_call_twice_rings_once():
    async def scenario():
        scene = Scene()

        await scene.placed()
        await scene.placed()

        assert len(scene.ari.named("originate")) == 1

    run(scenario)


def test_complete_call_in_the_app_hangs_up_both_phones():
    async def scenario():
        scene = Scene()
        leg = await scene.connected()

        assert scene.app.hang_up(CALL_ID) is True
        await settle()

        hung_up = {call[1] for call in scene.ari.named("hangup")}
        assert {CALL_ID, leg} <= hung_up
        assert [s[1] for s in scene.backend.statuses] == ["completed"]

    run(scenario)


def test_hanging_up_a_call_that_is_gone_is_harmless():
    async def scenario():
        assert Scene().app.hang_up("c2c-unknown") is False

    run(scenario)


def test_hold_on_a_call_placed_from_the_app_moves_the_customer():
    async def scenario():
        scene = Scene()
        leg = await scene.connected()

        assert await scene.app.set_hold(CALL_ID, True, customer_is_caller=False) is True

        assert scene.ari.bridges[f"hold-{CALL_ID}"]["kind"] == "holding"
        assert scene.ari.bridges[f"hold-{CALL_ID}"]["channels"] == [leg]
        assert scene.ari.bridges[f"call-{CALL_ID}"]["channels"] == [CALL_ID]

        assert await scene.app.set_hold(CALL_ID, False, customer_is_caller=False) is True

        assert scene.ari.bridges[f"call-{CALL_ID}"]["channels"] == [CALL_ID, leg]
        assert f"hold-{CALL_ID}" not in scene.ari.bridges

    run(scenario)


def test_hold_on_an_incoming_call_moves_the_caller():
    async def scenario():
        scene = Scene()
        await scene.app.handle_event(
            {"type": "StasisStart", "channel": caller_channel("1763.12"), "args": ["4400000000"]}
        )
        await settle()
        leg = scene.ari.named("originate")[0][1]
        await scene.stasis_start(leg)

        await scene.app.set_hold("1763.12", True, customer_is_caller=True)

        assert scene.ari.bridges["hold-1763.12"]["channels"] == ["1763.12"]
        assert scene.ari.bridges["call-1763.12"]["channels"] == [leg]

    run(scenario)


def test_asking_for_hold_twice_changes_nothing():
    async def scenario():
        scene = Scene()
        await scene.connected()

        await scene.app.set_hold(CALL_ID, True, customer_is_caller=False)
        await scene.app.set_hold(CALL_ID, True, customer_is_caller=False)

        assert len(scene.ari.named("remove_from_bridge")) == 1

    run(scenario)


def test_hold_needs_a_connected_conversation():
    async def scenario():
        scene = Scene()
        await scene.placed()

        assert await scene.app.set_hold(CALL_ID, True, customer_is_caller=False) is False
        assert await scene.app.set_hold("c2c-unknown", True, customer_is_caller=False) is False

    run(scenario)


def test_the_hold_bridge_is_cleared_when_the_call_ends():
    async def scenario():
        scene = Scene()
        leg = await scene.connected()
        await scene.app.set_hold(CALL_ID, True, customer_is_caller=False)

        await scene.gone(leg)

        assert f"hold-{CALL_ID}" not in scene.ari.bridges

    run(scenario)


def test_a_restart_during_hold_keeps_the_call_and_can_bring_the_customer_back():
    async def scenario():
        scene = Scene()
        scene.ari.channels = {
            CALL_ID: {"id": CALL_ID, "dialplan": {}},
            "leg-old": {"id": "leg-old"},
        }
        scene.ari.bridges = {
            f"call-{CALL_ID}": {"id": f"call-{CALL_ID}", "channels": [CALL_ID]},
            f"hold-{CALL_ID}": {"id": f"hold-{CALL_ID}", "channels": ["leg-old"]},
        }

        await scene.app.handle_event({"type": "BridgeConnected"})
        await settle()

        assert scene.app.active_calls == 1
        assert await scene.app.set_hold(CALL_ID, False, customer_is_caller=False) is True
        assert scene.ari.bridges[f"call-{CALL_ID}"]["channels"] == [CALL_ID, "leg-old"]

    run(scenario)


# ---- The signed commands ----


def _signed(path: str, form: dict[str, str], secret: str | None = None, age: int = 0) -> dict:
    timestamp = str(int(time.time()) - age)
    key = secret or config().bridge_secret
    return {
        TIMESTAMP_HEADER: timestamp,
        SIGNATURE_HEADER: compute_signature(key, timestamp, path, form),
    }


def _with_client(scenario):
    async def main():
        scene = Scene()
        async with TestClient(TestServer(health_app(scene.app))) as client:
            await scenario(scene, client)

    asyncio.run(asyncio.wait_for(main(), 10))


PLACE = {"CallId": CALL_ID, "From": EXECUTIVE, "To": CUSTOMER, "DialTimeout": "25"}


def test_a_signed_command_places_the_call():
    async def scenario(scene, client):
        response = await client.post(
            "/control/calls", data=PLACE, headers=_signed("/control/calls", PLACE)
        )

        assert response.status == 200
        assert len(scene.ari.named("originate")) == 1

    _with_client(scenario)


@pytest.mark.parametrize(
    "headers",
    [
        {},
        _signed("/control/calls", PLACE, secret="another-secret"),
        _signed("/control/hangup", PLACE),
        _signed("/control/calls", PLACE, age=600),
        {TIMESTAMP_HEADER: "soon", SIGNATURE_HEADER: "abc"},
    ],
)
def test_an_unsigned_or_wrongly_signed_command_is_refused(headers):
    async def scenario(scene, client):
        response = await client.post("/control/calls", data=PLACE, headers=headers)

        assert response.status == 403
        assert scene.ari.named("originate") == []

    _with_client(scenario)


def test_a_command_sent_again_is_refused():
    async def scenario(scene, client):
        headers = _signed("/control/calls", PLACE)
        first = await client.post("/control/calls", data=PLACE, headers=headers)
        again = await client.post("/control/calls", data=PLACE, headers=headers)

        assert first.status == 200
        assert again.status == 403
        assert len(scene.ari.named("originate")) == 1

    _with_client(scenario)


def test_a_signature_is_forgotten_once_it_could_not_be_accepted_anyway():
    from bridge.app import SeenSignatures

    now = [0.0]
    seen = SeenSignatures(clock=lambda: now[0])

    assert seen.first_time("sig")
    assert not seen.first_time("sig")
    now[0] = 601.0
    assert seen.first_time("sig")  # its timestamp is refused by then anyway
    assert seen.first_time("other")


def test_the_reason_a_call_cannot_be_placed_is_returned():
    async def scenario(scene, client):
        scene.ari.offline.add("1002")

        response = await client.post(
            "/control/calls", data=PLACE, headers=_signed("/control/calls", PLACE)
        )

        assert response.status == 409
        assert await response.json() == {"error": "executive_offline"}

    _with_client(scenario)


def test_hangup_and_hold_commands():
    async def scenario(scene, client):
        await scene.connected()
        hold = {"CallId": CALL_ID, "OnHold": "true", "CustomerIsCaller": "false"}
        hangup = {"CallId": CALL_ID}

        held = await client.post("/control/hold", data=hold, headers=_signed("/control/hold", hold))
        ended = await client.post(
            "/control/hangup", data=hangup, headers=_signed("/control/hangup", hangup)
        )
        await settle()

        assert held.status == 200
        assert f"hold-{CALL_ID}" not in scene.ari.bridges  # cleared as the call ended
        assert ended.status == 200
        assert [s[1] for s in scene.backend.statuses] == ["completed"]

    _with_client(scenario)
