"""Listens to Asterisk and gives each event to the call it belongs to; carries
out what the backend asks for (place a call, hang up, hold)."""

import asyncio
import hmac
import logging
import time
from typing import Any

import aiohttp
from aiohttp import web

from bridge.ari import AriClient, AriError
from bridge.backend import (
    SIGNATURE_HEADER,
    TIMESTAMP_HEADER,
    BackendClient,
    compute_signature,
)
from bridge.call import (
    CALL_BRIDGE_PREFIX,
    EXTERNAL_PREFIX,
    HOLD_BRIDGE_PREFIX,
    LEG_PREFIX,
    PLACED_PREFIX,
    SNOOP_PREFIX,
    TAP_BRIDGE_PREFIX,
    CallDeps,
    CallSession,
)
from bridge.config import Config
from bridge.media import PortPool
from bridge.targets import dial_string

logger = logging.getLogger(__name__)

_RECONNECT_SECONDS = 2.0
_OWN_CHANNEL_PREFIXES = (LEG_PREFIX, SNOOP_PREFIX, EXTERNAL_PREFIX, PLACED_PREFIX)
_COMMAND_MAX_AGE_SECONDS = 300
_PJSIP_PREFIX = "PJSIP/"


class PlaceCallError(Exception):
    """Why a call could not be placed; code is what the backend is told."""

    def __init__(self, code: str, status: int) -> None:
        super().__init__(code)
        self.code = code
        self.status = status


class BridgeApp:
    def __init__(
        self,
        config: Config,
        ari: AriClient,
        backend: BackendClient,
        http: aiohttp.ClientSession,
        ports: PortPool | None = None,
    ) -> None:
        self.config = config
        self._ari = ari
        self.connected = False
        self._sessions: dict[str, CallSession] = {}
        self._channels: dict[str, CallSession] = {}
        self._deps = CallDeps(
            config=config,
            ari=ari,
            backend=backend,
            http=http,
            ports=ports
            or PortPool(config.rtp_bind_host, config.rtp_port_start, config.rtp_port_count),
            own_channel=self._own_channel,
            finished=self._forget,
        )

    @property
    def active_calls(self) -> int:
        return len(self._sessions)

    def _own_channel(self, channel_id: str, session: CallSession) -> None:
        self._channels[channel_id] = session

    def _forget(self, session: CallSession) -> None:
        self._sessions.pop(session.caller_id, None)
        for channel_id in [c for c, owner in self._channels.items() if owner is session]:
            del self._channels[channel_id]

    async def run(self) -> None:
        """Stay connected to Asterisk for as long as the service runs."""
        while True:
            try:
                async for event in self._ari.events():
                    await self.handle_event(event)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("Connection to Asterisk lost: %r", exc)
            self.connected = False
            await asyncio.sleep(_RECONNECT_SECONDS)

    async def handle_event(self, event: dict[str, Any]) -> None:
        kind = event.get("type")
        if kind == "BridgeConnected":
            await self.recover()
            self.connected = True
        elif kind == "StasisStart":
            self._on_stasis_start(event)
        elif kind == "ChannelDestroyed":
            self._on_channel_gone(event["channel"]["id"], int(event.get("cause") or 0))
        elif kind == "StasisEnd":
            channel_id = event["channel"]["id"]
            # A leg leaves the application only by hanging up as well, which
            # ChannelDestroyed reports with its cause.
            if channel_id in self._sessions:
                self._on_channel_gone(channel_id, 0)

    def _on_stasis_start(self, event: dict[str, Any]) -> None:
        channel = event["channel"]
        channel_id = channel["id"]
        owner = self._channels.get(channel_id)
        if owner is not None:
            owner.on_stasis_start(channel)
            return
        if channel_id.startswith(_OWN_CHANNEL_PREFIXES):
            # Left over from before a restart.
            asyncio.create_task(self._ari.hangup(channel_id))
            return
        args = event.get("args") or []
        dialled = args[0] if args else str((channel.get("dialplan") or {}).get("exten") or "")
        self._begin_call(channel, dialled)

    def _begin_call(self, channel: dict[str, Any], dialled: str) -> CallSession:
        session = CallSession(self._deps, channel, dialled)
        self._sessions[session.caller_id] = session
        self._channels[session.caller_id] = session
        session.start()
        return session

    def _on_channel_gone(self, channel_id: str, cause: int) -> None:
        owner = self._channels.pop(channel_id, None)
        if owner is not None:
            owner.on_channel_gone(channel_id, cause)

    # --- What the backend asks for ---

    async def place_call(
        self, call_id: str, from_address: str, to_number: str, timeout_seconds: int
    ) -> None:
        """Ring the executive at from_address, then the customer."""
        if not call_id.startswith(PLACED_PREFIX):
            raise PlaceCallError("invalid_call", 422)
        if call_id in self._sessions:
            return  # asked twice: the call is already on its way
        endpoint = dial_string(from_address, self.config)
        if endpoint is None:
            raise PlaceCallError("executive_unreachable", 409)
        resource = endpoint.removeprefix(_PJSIP_PREFIX)
        if "@" not in resource and not await self._ari.endpoint_is_online(resource):
            raise PlaceCallError("executive_offline", 409)

        session = CallSession(self._deps, {"id": call_id}, to_number)
        self._sessions[call_id] = session
        self._channels[call_id] = session
        try:
            await session.place(endpoint, from_address, timeout_seconds)
        except (AriError, aiohttp.ClientError, TimeoutError) as exc:
            logger.warning("Could not ring the executive for call %s: %s", call_id, exc)
            self._forget(session)
            raise PlaceCallError("dial_failed", 502) from exc

    def hang_up(self, call_id: str) -> bool:
        session = self._sessions.get(call_id)
        if session is None:
            return False
        session.hang_up()
        return True

    async def set_hold(self, call_id: str, on_hold: bool, customer_is_caller: bool) -> bool:
        session = self._sessions.get(call_id)
        return session is not None and await session.set_hold(on_hold, customer_is_caller)

    # --- After a restart or a lost connection ---

    async def recover(self) -> None:
        """Line up what this service knows with what Asterisk has now: end
        the calls that went away, take back the ones still connected, and
        clear what the previous run left behind."""
        channels = {channel["id"]: channel for channel in await self._ari.list_channels()}
        bridges = await self._ari.list_bridges()
        on_hold = {
            bridge["id"][len(HOLD_BRIDGE_PREFIX) :]: list(bridge.get("channels", []))
            for bridge in bridges
            if bridge["id"].startswith(HOLD_BRIDGE_PREFIX)
        }

        for session in list(self._sessions.values()):
            session.reconcile(set(channels))

        kept: set[str] = set(self._channels)
        for bridge in bridges:
            bridge_id = bridge["id"]
            if not bridge_id.startswith(CALL_BRIDGE_PREFIX):
                continue
            caller_id = bridge_id[len(CALL_BRIDGE_PREFIX) :]
            held = on_hold.get(caller_id, [])
            members = [
                c
                for c in [*bridge.get("channels", []), *held]
                if c != caller_id and c in channels
            ]
            if caller_id in self._sessions:
                continue
            if caller_id not in channels or not members:
                await self._ari.delete_bridge(bridge_id)
                continue
            caller = channels[caller_id]
            session = CallSession(self._deps, caller, _dialled(caller))
            self._sessions[caller_id] = session
            self._channels[caller_id] = session
            self._channels[members[0]] = session
            kept.update({caller_id, members[0]})
            session.resume(members[0], caller.get("creationtime"), held[0] if held else None)
            logger.info("Took back call %s after a restart", caller_id)

        owned_bridges = {f"{CALL_BRIDGE_PREFIX}{caller_id}" for caller_id in self._sessions}
        for bridge in bridges:
            bridge_id = bridge["id"]
            if bridge_id.startswith(TAP_BRIDGE_PREFIX) and not self._tap_is_live(bridge):
                await self._ari.delete_bridge(bridge_id)
            elif bridge_id.startswith(CALL_BRIDGE_PREFIX) and bridge_id not in owned_bridges:
                await self._ari.delete_bridge(bridge_id)
            elif (
                bridge_id.startswith(HOLD_BRIDGE_PREFIX)
                and bridge_id[len(HOLD_BRIDGE_PREFIX) :] not in self._sessions
            ):
                await self._ari.delete_bridge(bridge_id)

        for channel_id, channel in channels.items():
            if channel_id in kept:
                continue
            if channel_id.startswith(_OWN_CHANNEL_PREFIXES):
                await self._ari.hangup(channel_id)
            elif (channel.get("dialplan") or {}).get("app_name") == "Stasis":
                # Was still ringing: ring again.
                self._begin_call(channel, _dialled(channel))

    def _tap_is_live(self, bridge: dict[str, Any]) -> bool:
        return any(channel_id in self._channels for channel_id in bridge.get("channels", []))


def _dialled(channel: dict[str, Any]) -> str:
    return str((channel.get("dialplan") or {}).get("exten") or "")


class SeenSignatures:
    """The signatures of the commands already carried out, for as long as a
    signature is accepted at all: a captured command sent again (a second
    "place call", say) is refused. One bridge process serves the backend,
    so memory is enough."""

    def __init__(self, clock=time.monotonic) -> None:
        self._clock = clock
        self._seen: dict[str, float] = {}

    def first_time(self, signature: str) -> bool:
        now = self._clock()
        # Forget the ones too old to be accepted again anyway.
        for old in [s for s, expires in self._seen.items() if expires <= now]:
            del self._seen[old]
        if signature in self._seen:
            return False
        self._seen[signature] = now + 2 * _COMMAND_MAX_AGE_SECONDS
        return True


async def _signed_form(
    request: web.Request, secret: str, seen: SeenSignatures | None = None
) -> dict[str, str]:
    """The form of a command the backend signed, once; 403 for anything else."""
    form = {key: str(value) for key, value in (await request.post()).items()}
    timestamp = request.headers.get(TIMESTAMP_HEADER, "")
    signature = request.headers.get(SIGNATURE_HEADER, "")
    try:
        sent_at = int(timestamp)
    except ValueError:
        raise web.HTTPForbidden() from None
    if abs(time.time() - sent_at) > _COMMAND_MAX_AGE_SECONDS:
        raise web.HTTPForbidden()
    expected = compute_signature(secret, timestamp, request.path, form)
    if not hmac.compare_digest(expected.encode(), signature.encode()):
        raise web.HTTPForbidden()
    if seen is not None and not seen.first_time(signature):
        logger.warning("Refused a repeated command to %s", request.path)
        raise web.HTTPForbidden()
    return form


def health_app(bridge: BridgeApp) -> web.Application:
    secret = bridge.config.bridge_secret
    seen = SeenSignatures()

    async def health(_request: web.Request) -> web.Response:
        return web.json_response(
            {"asterisk_connected": bridge.connected, "active_calls": bridge.active_calls},
            status=200 if bridge.connected else 503,
        )

    async def place_call(request: web.Request) -> web.Response:
        form = await _signed_form(request, secret, seen)
        try:
            call_id, from_address, to_number = form["CallId"], form["From"], form["To"]
            timeout_seconds = int(form.get("DialTimeout") or 30)
        except (KeyError, ValueError):
            raise web.HTTPUnprocessableEntity() from None
        try:
            await bridge.place_call(call_id, from_address, to_number, timeout_seconds)
        except PlaceCallError as exc:
            return web.json_response({"error": exc.code}, status=exc.status)
        return web.json_response({"status": "ringing"})

    async def hang_up(request: web.Request) -> web.Response:
        form = await _signed_form(request, secret, seen)
        found = bridge.hang_up(form.get("CallId", ""))
        return web.json_response({"found": found}, status=200 if found else 404)

    async def hold(request: web.Request) -> web.Response:
        form = await _signed_form(request, secret, seen)
        try:
            done = await bridge.set_hold(
                form.get("CallId", ""),
                form.get("OnHold") == "true",
                form.get("CustomerIsCaller") == "true",
            )
        except (AriError, aiohttp.ClientError, TimeoutError) as exc:
            logger.warning("Could not change hold for call %s: %s", form.get("CallId"), exc)
            return web.json_response({"error": "hold_failed"}, status=502)
        return web.json_response({"done": done}, status=200 if done else 409)

    application = web.Application()
    application.router.add_get("/health", health)
    application.router.add_post("/control/calls", place_call)
    application.router.add_post("/control/hangup", hang_up)
    application.router.add_post("/control/hold", hold)
    return application
