"""Every way a call can go, against a stand-in Asterisk and backend."""

import asyncio

import pytest

from bridge.app import BridgeApp, health_app
from bridge.backend import CallPlan
from fakes import FakeAri, FakeBackend, caller_channel, config, settle

EXECUTIVE = "sip:1002@pbx.example.com"
SECOND_EXECUTIVE = "sip:1003@pbx.example.com"


def plan(*targets: str, stream_url: str | None = None, caller_id: str | None = None) -> CallPlan:
    return CallPlan(stream_url, targets or (EXECUTIVE,), caller_id, 30)


class Scene:
    def __init__(self, backend_plan: CallPlan | None, **config_overrides) -> None:
        self.ari = FakeAri()
        self.backend = FakeBackend(backend_plan)
        self.app = BridgeApp(
            config(**config_overrides), self.ari, self.backend, http=None  # type: ignore[arg-type]
        )
        self.ari.on_stasis = lambda channel_id: asyncio.get_running_loop().call_soon(
            lambda: asyncio.ensure_future(self.stasis_start(channel_id))
        )

    async def stasis_start(self, channel_id: str) -> None:
        await self.app.handle_event({"type": "StasisStart", "channel": {"id": channel_id}})

    async def incoming(self, channel_id: str = "1763.12", dialled: str = "4400000000") -> None:
        await self.app.handle_event(
            {"type": "StasisStart", "channel": caller_channel(channel_id), "args": [dialled]}
        )
        await settle()

    def legs(self) -> list[str]:
        return [call[1] for call in self.ari.named("originate")]

    async def answers(self, leg_id: str) -> None:
        await self.stasis_start(leg_id)
        await settle()

    async def gone(self, channel_id: str, cause: int = 16) -> None:
        await self.app.handle_event(
            {"type": "ChannelDestroyed", "channel": {"id": channel_id}, "cause": cause}
        )
        await settle()


def run(scenario):
    asyncio.run(asyncio.wait_for(scenario(), 10))


def test_an_incoming_call_rings_the_executive_and_connects():
    async def scenario():
        scene = Scene(plan(caller_id="+914400000000"))

        await scene.incoming()

        assert scene.ari.named("ring") == [("ring", "1763.12")]
        assert scene.backend.answers == [("1763.12", "+919800000001", "4400000000")]
        leg = scene.legs()[0]
        assert scene.ari.named("originate")[0][2:] == ("PJSIP/1002", "+914400000000", 30)
        assert not scene.ari.named("answer")  # the customer hears ringing until then

        await scene.answers(leg)

        assert scene.ari.named("stop_ring") == [("stop_ring", "1763.12")]
        assert scene.ari.named("answer") == [("answer", "1763.12")]
        assert scene.ari.bridges["call-1763.12"]["channels"] == ["1763.12", leg]
        assert scene.backend.dials == [("1763.12", EXECUTIVE)]

    run(scenario)


def test_an_executive_calling_out_is_shown_by_number_not_sip_address():
    async def scenario():
        scene = Scene(plan("+919800000001"))
        caller = caller_channel("1763.20", number="1002")
        caller["name"] = "PJSIP/1002-00000020"

        await scene.app.handle_event(
            {"type": "StasisStart", "channel": caller, "args": ["9800000001"]}
        )
        await settle()

        assert scene.backend.answers == [("1763.20", "sip:1002@pbx.example.com", "9800000001")]
        assert scene.ari.named("originate")[0][2:] == ("PJSIP/1001", "1002", 30)

    run(scenario)


def test_the_first_to_answer_gets_the_call_and_the_others_stop_ringing():
    async def scenario():
        scene = Scene(plan(EXECUTIVE, SECOND_EXECUTIVE))
        await scene.incoming()
        first, second = scene.legs()

        await scene.answers(second)

        assert ("hangup", first, "answered_elsewhere") in scene.ari.calls
        assert scene.backend.dials == [("1763.12", SECOND_EXECUTIVE)]
        assert scene.ari.bridges["call-1763.12"]["channels"] == ["1763.12", second]

    run(scenario)


def test_a_second_answer_at_the_same_moment_is_hung_up():
    async def scenario():
        scene = Scene(plan(EXECUTIVE, SECOND_EXECUTIVE))
        await scene.incoming()
        first, second = scene.legs()

        await scene.stasis_start(first)
        await scene.stasis_start(second)
        await settle()

        assert len(scene.ari.named("create_bridge")) == 1
        assert ("hangup", second, "answered_elsewhere") in scene.ari.calls

    run(scenario)


@pytest.mark.parametrize("who_hangs_up", ["customer", "executive"])
def test_either_side_hanging_up_ends_the_call_once(who_hangs_up):
    async def scenario():
        scene = Scene(plan())
        await scene.incoming()
        leg = scene.legs()[0]
        await scene.answers(leg)

        await scene.gone("1763.12" if who_hangs_up == "customer" else leg)
        await scene.gone(leg if who_hangs_up == "customer" else "1763.12")

        assert [s[:2] for s in scene.backend.statuses] == [("1763.12", "completed")]
        assert scene.app.active_calls == 0
        assert "call-1763.12" not in scene.ari.bridges
        hung_up = {call[1] for call in scene.ari.named("hangup")}
        assert {"1763.12", leg} <= hung_up

    run(scenario)


def test_the_customer_giving_up_while_it_rings():
    async def scenario():
        scene = Scene(plan())
        await scene.incoming()
        leg = scene.legs()[0]

        await scene.gone("1763.12")

        assert [s[1] for s in scene.backend.statuses] == ["cancel"]
        assert leg in {call[1] for call in scene.ari.named("hangup")}

    run(scenario)


@pytest.mark.parametrize(
    "cause, status, reason",
    [(19, "no-answer", "no_answer"), (17, "busy", "busy"), (38, "failed", "failure")],
)
def test_nobody_picking_up(cause, status, reason):
    async def scenario():
        scene = Scene(plan())
        await scene.incoming()

        await scene.gone(scene.legs()[0], cause)

        assert [s[1] for s in scene.backend.statuses] == [status]
        assert ("hangup", "1763.12", reason) in scene.ari.calls

    run(scenario)


def test_one_executive_busy_while_another_still_rings():
    async def scenario():
        scene = Scene(plan(EXECUTIVE, SECOND_EXECUTIVE))
        await scene.incoming()
        first, second = scene.legs()

        await scene.gone(first, 17)

        assert scene.backend.statuses == []
        await scene.answers(second)
        assert scene.backend.dials == [("1763.12", SECOND_EXECUTIVE)]

    run(scenario)


def test_the_caller_hanging_up_before_the_backend_answers_rings_nobody():
    async def scenario():
        scene = Scene(plan())
        scene.backend.answer_gate = asyncio.Event()
        await scene.incoming()

        await scene.gone("1763.12")
        scene.backend.answer_gate.set()
        await settle()

        assert scene.legs() == []
        assert [s[1] for s in scene.backend.statuses] == ["cancel"]

    run(scenario)


def test_the_backend_being_down_still_reaches_a_fallback_executive():
    async def scenario():
        scene = Scene(None, fallback_targets=(EXECUTIVE,))

        await scene.incoming()
        leg = scene.legs()[0]
        await scene.answers(leg)

        assert scene.ari.bridges["call-1763.12"]["channels"] == ["1763.12", leg]
        assert scene.ari.named("snoop") == []  # no stream to send audio to

    run(scenario)


def test_no_backend_and_no_fallback_ends_the_call_cleanly():
    async def scenario():
        scene = Scene(None)

        await scene.incoming()

        assert scene.legs() == []
        assert [s[1] for s in scene.backend.statuses] == ["failed"]
        assert ("hangup", "1763.12", "failure") in scene.ari.calls

    run(scenario)


def test_a_target_this_server_cannot_reach_is_skipped():
    async def scenario():
        scene = Scene(plan("+919999999999", EXECUTIVE))

        await scene.incoming()

        assert [call[2] for call in scene.ari.named("originate")] == ["PJSIP/1002"]

    run(scenario)


def test_real_numbers_go_out_through_the_trunk():
    async def scenario():
        scene = Scene(plan("+919999999999"), trunk_endpoint="carrier")

        await scene.incoming()

        assert scene.ari.named("originate")[0][2] == "PJSIP/+919999999999@carrier"

    run(scenario)


def test_connecting_failing_ends_the_call_rather_than_leaving_it_hanging():
    async def scenario():
        scene = Scene(plan())
        await scene.incoming()
        scene.ari.failing.add("create_bridge")

        await scene.answers(scene.legs()[0])

        assert [s[1] for s in scene.backend.statuses] == ["failed"]

    run(scenario)


def test_each_side_of_the_call_is_tapped_separately():
    async def scenario():
        scene = Scene(plan(stream_url="ws://127.0.0.1:9/stream"))
        scene.app._deps.http = _NoSocket()
        await scene.incoming()

        await scene.answers(scene.legs()[0])
        await settle(100)

        assert [(c[1], c[3]) for c in scene.ari.named("snoop")] == [
            ("1763.12", "in"),
            ("1763.12", "out"),
        ]
        hosts = [c[2] for c in scene.ari.named("external_media")]
        assert len(set(hosts)) == 2
        taps = [b for b in scene.ari.bridges if b.startswith("tap-")]
        assert len(taps) == 2
        for tap in taps:
            members = scene.ari.bridges[tap]["channels"]
            assert members[0].startswith("snoop-") and members[1].startswith("ext-")

        await scene.gone("1763.12")

        assert not [b for b in scene.ari.bridges if b.startswith("tap-")]

    run(scenario)


def test_audio_trouble_does_not_end_the_conversation():
    async def scenario():
        scene = Scene(plan(stream_url="ws://127.0.0.1:9/stream"))
        scene.app._deps.http = _NoSocket()
        scene.ari.failing.add("snoop")
        await scene.incoming()

        await scene.answers(scene.legs()[0])
        await settle(100)

        assert scene.backend.statuses == []
        assert scene.app.active_calls == 1
        await scene.gone("1763.12")

    run(scenario)


# ---- After a restart ----


def test_a_restart_takes_back_a_connected_call():
    async def scenario():
        scene = Scene(plan())
        caller = caller_channel()
        scene.ari.channels = {"1763.12": caller, "leg-old": {"id": "leg-old"}}
        scene.ari.bridges = {
            "call-1763.12": {"id": "call-1763.12", "channels": ["1763.12", "leg-old"]}
        }

        await scene.app.handle_event({"type": "BridgeConnected"})
        await settle()

        assert scene.app.active_calls == 1
        assert scene.backend.answers == [("1763.12", "+919800000001", "4400000000")]
        assert ("hangup", "leg-old", "normal") not in scene.ari.calls

        await scene.gone("leg-old")

        assert [s[1] for s in scene.backend.statuses] == ["completed"]

    run(scenario)


def test_a_restart_clears_what_the_previous_run_left_behind():
    async def scenario():
        scene = Scene(plan())
        scene.ari.channels = {
            "snoop-in-old": {"id": "snoop-in-old"},
            "ext-in-old": {"id": "ext-in-old"},
        }
        scene.ari.bridges = {
            "tap-in-old": {"id": "tap-in-old", "channels": ["snoop-in-old", "ext-in-old"]},
            "call-gone": {"id": "call-gone", "channels": []},
        }

        await scene.app.handle_event({"type": "BridgeConnected"})
        await settle()

        assert scene.ari.channels == {}
        assert scene.ari.bridges == {}

    run(scenario)


def test_a_call_still_ringing_at_a_restart_rings_again():
    async def scenario():
        scene = Scene(plan())
        scene.ari.channels = {"1763.12": caller_channel()}

        await scene.app.handle_event({"type": "BridgeConnected"})
        await settle()

        assert len(scene.legs()) == 1

    run(scenario)


def test_a_call_that_ended_while_disconnected_is_reported():
    async def scenario():
        scene = Scene(plan())
        await scene.incoming()
        await scene.answers(scene.legs()[0])
        scene.ari.channels = {}

        await scene.app.handle_event({"type": "BridgeConnected"})
        await settle()

        assert [s[1] for s in scene.backend.statuses] == ["completed"]

    run(scenario)


def test_the_executive_leaving_while_disconnected_ends_the_call():
    async def scenario():
        scene = Scene(plan())
        await scene.incoming()
        await scene.answers(scene.legs()[0])
        scene.ari.channels = {"1763.12": caller_channel()}

        await scene.app.handle_event({"type": "BridgeConnected"})
        await settle()

        assert [s[1] for s in scene.backend.statuses] == ["completed"]

    run(scenario)


def test_a_phone_rung_just_as_someone_else_answers_stops_ringing():
    async def scenario():
        scene = Scene(plan(EXECUTIVE, SECOND_EXECUTIVE))
        original = scene.ari.originate
        gate = asyncio.Event()

        async def slow_second(channel_id, endpoint, caller_id, timeout_seconds):
            await original(channel_id, endpoint, caller_id, timeout_seconds)
            if endpoint == "PJSIP/1003":
                await gate.wait()

        scene.ari.originate = slow_second
        await scene.incoming()
        first, second = scene.legs()

        await scene.answers(first)
        gate.set()
        await settle()

        assert ("hangup", second, "answered_elsewhere") in scene.ari.calls

    run(scenario)


def test_who_answered_is_reported_before_the_end_of_a_very_short_call():
    async def scenario():
        scene = Scene(plan())
        order: list[str] = []
        report_gate = asyncio.Event()

        async def slow_dial(call_id, target):
            await report_gate.wait()
            order.append("answered")
            return True

        async def status(call_id, status, duration_seconds):
            order.append(status)
            return True

        scene.backend.dial_answered = slow_dial
        scene.backend.status = status
        await scene.incoming()
        await scene.answers(scene.legs()[0])

        await scene.gone("1763.12")
        report_gate.set()
        await settle()

        assert order == ["answered", "completed"]

    run(scenario)


def test_no_ringing_tone_does_not_stop_the_call():
    async def scenario():
        scene = Scene(plan())
        scene.ari.failing.add("ring")

        await scene.incoming()

        assert len(scene.legs()) == 1

    run(scenario)


def test_a_softphone_on_this_server_is_not_answered_by_a_channel_outside_this_app():
    async def scenario():
        scene = Scene(plan())
        scene.ari.channels = {
            "echo.1": {"id": "echo.1", "dialplan": {"app_name": "Echo", "exten": "600"}}
        }

        await scene.app.handle_event({"type": "BridgeConnected"})
        await settle()

        assert scene.app.active_calls == 0
        assert scene.ari.channels != {}

    run(scenario)


def test_the_health_page_reports_the_connection():
    async def scenario():
        from aiohttp.test_utils import TestClient, TestServer

        scene = Scene(plan())
        async with TestClient(TestServer(health_app(scene.app))) as client:
            assert (await client.get("/health")).status == 503
            await scene.app.handle_event({"type": "BridgeConnected"})
            response = await client.get("/health")
            assert response.status == 200
            assert await response.json() == {"asterisk_connected": True, "active_calls": 0}

    run(scenario)


class _NoSocket:
    """An HTTP session whose WebSocket connections always fail."""

    def ws_connect(self, *args, **kwargs):
        raise ConnectionError("no backend in this test")
