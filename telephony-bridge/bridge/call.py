"""One phone call, from the moment Asterisk hands it over until it ends.

Asterisk's events arrive in on_* methods, which only change state and start
tasks. Everything that waits happens in those tasks, which look at self._ended
again after each wait: the caller can hang up at any moment."""

import asyncio
import logging
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import aiohttp

from bridge.ari import AriClient, AriError
from bridge.backend import BackendClient, CallPlan
from bridge.config import Config
from bridge.media import MediaStream, PortPool, RtpReceiver
from bridge.targets import caller_address, dial_string

logger = logging.getLogger(__name__)

LEG_PREFIX = "leg-"
SNOOP_PREFIX = "snoop-"
EXTERNAL_PREFIX = "ext-"
TAP_BRIDGE_PREFIX = "tap-"
CALL_BRIDGE_PREFIX = "call-"
HOLD_BRIDGE_PREFIX = "hold-"
# The executive's channel of a call placed from the app; the backend names it.
PLACED_PREFIX = "c2c-"

# Extra time past the dial timeout before the ringing is called off.
_RING_GRACE_SECONDS = 5.0
_STASIS_WAIT_SECONDS = 5.0

_CAUSE_BUSY = {17, 21}
_CAUSE_NO_ANSWER = {16, 18, 19}
_HANGUP_REASONS = {"busy": "busy", "no-answer": "no_answer", "failed": "failure"}


@dataclass
class CallDeps:
    config: Config
    ari: AriClient
    backend: BackendClient
    http: aiohttp.ClientSession
    ports: PortPool
    # This call now owns that channel: its events are to come here.
    own_channel: Callable[[str, "CallSession"], None]
    finished: Callable[["CallSession"], None]


@dataclass
class _Tap:
    """Asterisk's copy of one side of the call, on its way here."""

    port: int
    transport: asyncio.DatagramTransport
    snoop_id: str
    external_id: str
    bridge_id: str


def _status_for_causes(causes: list[int]) -> str:
    if any(cause in _CAUSE_NO_ANSWER for cause in causes):
        return "no-answer"
    if any(cause in _CAUSE_BUSY for cause in causes):
        return "busy"
    return "failed"


class CallSession:
    def __init__(
        self,
        deps: CallDeps,
        caller: dict[str, Any],
        dialled: str,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._deps = deps
        self.caller_id: str = caller["id"]
        self._from = caller_address(caller, deps.config)
        # What the rung phone displays; never a SIP address.
        self._caller_number = str((caller.get("caller") or {}).get("number") or "").strip() or None
        self._to = dialled
        self._clock = clock
        self._started = clock()
        self._plan: CallPlan | None = None
        # Rung channels not yet answered -> the target each one rings.
        self._legs: dict[str, str] = {}
        self._leg_causes: list[int] = []
        self._dialling = False
        self._winner: str | None = None
        self._bridge_id = f"{CALL_BRIDGE_PREFIX}{self.caller_id}"
        self._hold_bridge_id = f"{HOLD_BRIDGE_PREFIX}{self.caller_id}"
        # The party on hold just now.
        self._held_channel: str | None = None
        # Placed from the app: the executive's phone is rung first.
        self._waiting_for_executive = False
        self._caller_answered = False
        self._taps: list[_Tap] = []
        self._stream: MediaStream | None = None
        self._stasis: dict[str, asyncio.Future] = {}
        self._tasks: set[asyncio.Task] = set()
        # Who answered is reported even if the call ends straight away.
        self._answer_report: asyncio.Task | None = None
        self._ending = False
        self._ended = False

    @property
    def is_over(self) -> bool:
        return self._ended

    # --- Starting ---

    def start(self) -> None:
        self._spawn(self._take_call())

    async def place(self, endpoint: str, from_address: str, timeout_seconds: int) -> None:
        """A call placed from the app: ring the executive; once they answer,
        the call carries on as one they dialled themselves."""
        self._from = from_address
        self._caller_number = from_address.removeprefix("sip:").split("@", 1)[0]
        self._caller_answered = True
        self._waiting_for_executive = True
        # The executive's phone shows who is about to be called.
        await self._deps.ari.originate(self.caller_id, endpoint, self._to, timeout_seconds)

    def resume(
        self, winner_id: str, created: str | None, held_channel: str | None = None
    ) -> None:
        """Pick a connected call up again after this service restarted."""
        self._winner = winner_id
        self._caller_answered = True
        self._held_channel = held_channel
        if created:
            try:
                age = time.time() - datetime.fromisoformat(created).timestamp()
                self._started = self._clock() - max(age, 0.0)
            except ValueError:
                pass
        self._spawn(self._resume_audio())

    async def _resume_audio(self) -> None:
        self._plan = await self._deps.backend.answer(self.caller_id, self._from, self._to)
        if not self._ended and self._plan is not None:
            await self._start_audio()

    async def _take_call(self) -> None:
        try:
            await self._deps.ari.ring(self.caller_id)
        except (AriError, aiohttp.ClientError, TimeoutError) as exc:
            logger.warning("Call %s: no ringing tone: %s", self.caller_id, exc)
        plan = await self._deps.backend.answer(self.caller_id, self._from, self._to)
        if self._ended:
            return
        if plan is None or not plan.targets:
            if self._caller_answered:
                # The executive chose whom to call: nobody else is rung instead.
                self._end("failed")
                return
            plan = self._fallback_plan(plan)
        self._plan = plan
        await self._ring(plan)

    def reconcile(self, present: set[str]) -> None:
        """Asterisk's events were missed for a while: catch up on who left."""
        for channel_id in (self.caller_id, self._winner, *self._legs):
            if channel_id is not None and channel_id not in present:
                self.on_channel_gone(channel_id, 0)

    def _fallback_plan(self, plan: CallPlan | None) -> CallPlan:
        config = self._deps.config
        if plan is None:
            logger.error(
                "Call %s: the backend did not answer; ringing the fallback targets", self.caller_id
            )
        return CallPlan(
            stream_url=plan.stream_url if plan else None,
            targets=config.fallback_targets,
            caller_id=plan.caller_id if plan else None,
            dial_timeout_seconds=(
                plan.dial_timeout_seconds if plan else config.fallback_dial_timeout_seconds
            ),
        )

    # --- Ringing ---

    async def _ring(self, plan: CallPlan) -> None:
        self._dialling = True
        caller_id = plan.caller_id or self._caller_number
        for target in plan.targets:
            endpoint = dial_string(target, self._deps.config)
            if endpoint is None or self._ended or self._winner:
                continue
            leg_id = f"{LEG_PREFIX}{uuid.uuid4().hex}"
            self._legs[leg_id] = target
            self._deps.own_channel(leg_id, self)
            try:
                await self._deps.ari.originate(
                    leg_id, endpoint, caller_id, plan.dial_timeout_seconds
                )
            except (AriError, aiohttp.ClientError, TimeoutError) as exc:
                logger.warning("Call %s: could not ring %s: %s", self.caller_id, target, exc)
                self._legs.pop(leg_id, None)
                continue
            if self._winner is not None and self._winner != leg_id:
                # Someone answered while this phone was being rung.
                self._legs.pop(leg_id, None)
                await self._deps.ari.hangup(leg_id, "answered_elsewhere")
        self._dialling = False
        if self._ended or self._winner:
            return
        if not self._legs:
            self._end(_status_for_causes(self._leg_causes))
            return
        self._spawn(self._call_off_ringing(plan.dial_timeout_seconds + _RING_GRACE_SECONDS))

    async def _call_off_ringing(self, after_seconds: float) -> None:
        await asyncio.sleep(after_seconds)
        if not self._ended and self._winner is None:
            await self._finish("no-answer")

    async def _connect(self, leg_id: str) -> None:
        target = self._legs.pop(leg_id)
        others = list(self._legs)
        self._legs.clear()
        ari = self._deps.ari
        try:
            await asyncio.gather(
                *(ari.hangup(other, "answered_elsewhere") for other in others),
                return_exceptions=True,
            )
            await ari.stop_ring(self.caller_id)
            if not self._caller_answered:
                await ari.answer(self.caller_id)
            await ari.create_bridge(self._bridge_id)
            await ari.add_to_bridge(self._bridge_id, [self.caller_id, leg_id])
        except (AriError, aiohttp.ClientError, TimeoutError):
            logger.exception("Call %s: could not connect the two sides", self.caller_id)
            await self._finish("failed")
            return
        logger.info("Call %s connected to %s", self.caller_id, target)
        self._answer_report = asyncio.create_task(
            self._deps.backend.dial_answered(self.caller_id, target)
        )
        await self._start_audio()

    # --- Audio ---

    async def _start_audio(self) -> None:
        plan = self._plan
        if plan is None or not plan.stream_url or self._ended:
            return
        config = self._deps.config
        self._stream = MediaStream(
            self._deps.http,
            self.caller_id,
            plan.stream_url,
            self._renewed_stream_url,
            config.media_buffer_seconds,
        )
        self._stream.start()
        # Audio trouble must never end the conversation itself.
        for track, spy in (("inbound", "in"), ("outbound", "out")):
            try:
                await self._open_tap(track, spy)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Call %s: no audio from the %s side", self.caller_id, track)

    async def _renewed_stream_url(self) -> str | None:
        plan = await self._deps.backend.answer(self.caller_id, self._from, self._to)
        return plan.stream_url if plan else None

    async def _open_tap(self, track: str, spy: str) -> None:
        deps = self._deps
        stream = self._stream
        assert stream is not None
        port, transport = await deps.ports.bind(lambda: RtpReceiver(track, stream.push))
        suffix = f"{spy}-{uuid.uuid4().hex}"
        tap = _Tap(
            port,
            transport,
            f"{SNOOP_PREFIX}{suffix}",
            f"{EXTERNAL_PREFIX}{suffix}",
            f"{TAP_BRIDGE_PREFIX}{suffix}",
        )
        self._taps.append(tap)
        ready = [self._expect_stasis(tap.snoop_id), self._expect_stasis(tap.external_id)]
        await deps.ari.snoop(self.caller_id, tap.snoop_id, spy)
        await deps.ari.external_media(tap.external_id, f"{deps.ports.host}:{port}")
        await asyncio.wait_for(asyncio.gather(*ready), _STASIS_WAIT_SECONDS)
        await deps.ari.create_bridge(tap.bridge_id)
        await deps.ari.add_to_bridge(tap.bridge_id, [tap.snoop_id, tap.external_id])

    def _expect_stasis(self, channel_id: str) -> asyncio.Future:
        future = asyncio.get_running_loop().create_future()
        self._stasis[channel_id] = future
        self._deps.own_channel(channel_id, self)
        return future

    # --- Asterisk's events ---

    def on_stasis_start(self, channel: dict[str, Any]) -> None:
        channel_id = channel["id"]
        expected = self._stasis.pop(channel_id, None)
        if expected is not None and not expected.done():
            expected.set_result(None)
        if channel_id == self.caller_id and self._waiting_for_executive:
            self._waiting_for_executive = False
            if not self._ended:
                self._spawn(self._take_call())
            return
        if channel_id not in self._legs:
            return
        if self._ended or self._winner is not None:
            self._spawn(self._deps.ari.hangup(channel_id, "answered_elsewhere"))
            return
        self._winner = channel_id
        self._spawn(self._connect(channel_id))

    def on_channel_gone(self, channel_id: str, cause: int) -> None:
        if channel_id == self.caller_id and self._waiting_for_executive:
            self._end(_status_for_causes([cause]))
        elif channel_id == self.caller_id:
            self._end("completed" if self._winner else "cancel")
        elif channel_id == self._winner:
            self._end("completed")
        elif channel_id in self._legs:
            del self._legs[channel_id]
            self._leg_causes.append(cause)
            if not self._legs and not self._dialling and self._winner is None:
                self._end(_status_for_causes(self._leg_causes))

    # --- What the app asks for ---

    def hang_up(self) -> None:
        self._end("completed" if self._winner else "cancel")

    async def set_hold(self, on_hold: bool, customer_is_caller: bool) -> bool:
        """Put the customer on hold, or bring them back. False: there is no
        connected conversation to do that to."""
        if self._ended or self._winner is None:
            return False
        if on_hold == (self._held_channel is not None):
            return True
        ari = self._deps.ari
        if on_hold:
            customer = self.caller_id if customer_is_caller else self._winner
            await ari.create_bridge(self._hold_bridge_id, "holding")
            await ari.remove_from_bridge(self._bridge_id, customer)
            await ari.add_to_bridge(self._hold_bridge_id, [customer])
            self._held_channel = customer
        else:
            customer = self._held_channel
            assert customer is not None
            await ari.remove_from_bridge(self._hold_bridge_id, customer)
            await ari.add_to_bridge(self._bridge_id, [customer])
            self._held_channel = None
            await ari.delete_bridge(self._hold_bridge_id)
        return True

    # --- Ending ---

    def _end(self, status: str) -> None:
        if not self._ending:
            self._ending = True
            self._spawn(self._finish(status))

    async def _finish(self, status: str) -> None:
        if self._ended:
            return
        self._ended = True
        current = asyncio.current_task()
        for task in list(self._tasks):
            if task is not current:
                task.cancel()
        duration = self._clock() - self._started
        await self._release_channels(status)
        if self._stream is not None:
            await self._stream.close()
        self._deps.finished(self)
        if self._answer_report is not None:
            await asyncio.gather(self._answer_report, return_exceptions=True)
        logger.info("Call %s ended: %s after %.1f s", self.caller_id, status, duration)
        await self._deps.backend.status(self.caller_id, status, duration)

    async def _release_channels(self, status: str) -> None:
        ari = self._deps.ari
        steps = []
        for tap in self._taps:
            self._deps.ports.release(tap.port, tap.transport)
            steps += [
                ari.hangup(tap.external_id),
                ari.hangup(tap.snoop_id),
                ari.delete_bridge(tap.bridge_id),
            ]
        self._taps = []
        steps += [ari.hangup(leg_id) for leg_id in self._legs]
        self._legs = {}
        if self._winner:
            steps.append(ari.hangup(self._winner))
        steps.append(ari.hangup(self.caller_id, _HANGUP_REASONS.get(status, "normal")))
        steps.append(ari.delete_bridge(self._bridge_id))
        steps.append(ari.delete_bridge(self._hold_bridge_id))
        for outcome in await asyncio.gather(*steps, return_exceptions=True):
            if isinstance(outcome, Exception):
                logger.warning("Call %s: cleaning up: %s", self.caller_id, outcome)

    def _spawn(self, work) -> None:
        task = asyncio.create_task(self._guarded(work))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _guarded(self, work) -> None:
        try:
            await work
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Call %s: unexpected failure", self.caller_id)
