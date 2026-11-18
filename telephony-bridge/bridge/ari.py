"""Asterisk's REST Interface: the calls this service makes and the events it
listens to. https://docs.asterisk.org/Latest_API/API_Documentation/Asterisk_REST_Interface/"""

import json
import logging
from collections.abc import AsyncIterator
from typing import Any
from urllib.parse import quote

import aiohttp

logger = logging.getLogger(__name__)

_REQUEST_TIMEOUT_SECONDS = 5.0
_EVENTS_HEARTBEAT_SECONDS = 20.0


class AriError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(f"ARI answered {status}: {message}")
        self.status = status


def _id(value: str) -> str:
    return quote(value, safe="")


class AriClient:
    def __init__(
        self,
        http: aiohttp.ClientSession,
        base_url: str,
        username: str,
        password: str,
        app: str,
    ) -> None:
        self._http = http
        self._base_url = f"{base_url.rstrip('/')}/ari"
        self._auth = aiohttp.BasicAuth(username, password)
        self._app = app

    async def _request(self, method: str, path: str, **params: str) -> Any:
        async with self._http.request(
            method,
            f"{self._base_url}{path}",
            params=params,
            auth=self._auth,
            timeout=aiohttp.ClientTimeout(total=_REQUEST_TIMEOUT_SECONDS),
        ) as response:
            if response.status >= 300:
                raise AriError(response.status, (await response.text())[:200])
            if response.status == 204:
                return None
            return await response.json()

    async def _ignoring_gone(self, method: str, path: str, **params: str) -> None:
        """For acting on a channel that may have hung up a moment ago."""
        try:
            await self._request(method, path, **params)
        except AriError as exc:
            if exc.status not in (404, 409, 412):
                raise

    async def list_channels(self) -> list[dict[str, Any]]:
        return await self._request("GET", "/channels")

    async def list_bridges(self) -> list[dict[str, Any]]:
        return await self._request("GET", "/bridges")

    async def channel_exists(self, channel_id: str) -> bool:
        try:
            await self._request("GET", f"/channels/{_id(channel_id)}")
        except AriError as exc:
            if exc.status == 404:
                return False
            raise
        return True

    async def ring(self, channel_id: str) -> None:
        await self._ignoring_gone("POST", f"/channels/{_id(channel_id)}/ring")

    async def stop_ring(self, channel_id: str) -> None:
        await self._ignoring_gone("DELETE", f"/channels/{_id(channel_id)}/ring")

    async def answer(self, channel_id: str) -> None:
        await self._request("POST", f"/channels/{_id(channel_id)}/answer")

    async def hangup(self, channel_id: str, reason: str = "normal") -> None:
        await self._ignoring_gone("DELETE", f"/channels/{_id(channel_id)}", reason=reason)

    async def originate(
        self, channel_id: str, endpoint: str, caller_id: str | None, timeout_seconds: int
    ) -> None:
        """Ring endpoint. The channel enters this application when answered."""
        params = {
            "endpoint": endpoint,
            "app": self._app,
            "appArgs": "leg",
            "channelId": channel_id,
            "timeout": str(timeout_seconds),
        }
        if caller_id:
            params["callerId"] = caller_id
        await self._request("POST", "/channels", **params)

    async def snoop(self, channel_id: str, snoop_id: str, spy: str) -> None:
        await self._request(
            "POST",
            f"/channels/{_id(channel_id)}/snoop",
            spy=spy,
            app=self._app,
            appArgs="tap",
            snoopId=snoop_id,
        )

    async def external_media(self, channel_id: str, external_host: str) -> None:
        """A channel that sends what it hears to external_host as mu-law RTP."""
        await self._request(
            "POST",
            "/channels/externalMedia",
            app=self._app,
            channelId=channel_id,
            external_host=external_host,
            format="ulaw",
            encapsulation="rtp",
            transport="udp",
            connection_type="client",
            direction="both",
        )

    async def endpoint_is_online(self, resource: str) -> bool:
        """Whether this PJSIP endpoint (a softphone) is signed in."""
        try:
            endpoint = await self._request("GET", f"/endpoints/PJSIP/{_id(resource)}")
        except AriError as exc:
            if exc.status == 404:
                return False
            raise
        return endpoint.get("state") == "online"

    async def create_bridge(self, bridge_id: str, kind: str = "mixing") -> None:
        """kind "holding": whoever is in it hears the hold music."""
        await self._request("POST", "/bridges", type=kind, bridgeId=bridge_id)

    async def add_to_bridge(self, bridge_id: str, channel_ids: list[str]) -> None:
        await self._request(
            "POST", f"/bridges/{_id(bridge_id)}/addChannel", channel=",".join(channel_ids)
        )

    async def remove_from_bridge(self, bridge_id: str, channel_id: str) -> None:
        await self._request(
            "POST", f"/bridges/{_id(bridge_id)}/removeChannel", channel=channel_id
        )

    async def delete_bridge(self, bridge_id: str) -> None:
        await self._ignoring_gone("DELETE", f"/bridges/{_id(bridge_id)}")

    async def events(self) -> AsyncIterator[dict[str, Any]]:
        """This application's events, until the connection to Asterisk ends."""
        url = f"{self._base_url}/events"
        async with self._http.ws_connect(
            url,
            params={"app": self._app, "subscribeAll": "false"},
            auth=self._auth,
            heartbeat=_EVENTS_HEARTBEAT_SECONDS,
        ) as socket:
            logger.info("Connected to Asterisk as application %r", self._app)
            yield {"type": "BridgeConnected"}
            async for message in socket:
                if message.type is aiohttp.WSMsgType.TEXT:
                    try:
                        yield json.loads(message.data)
                    except json.JSONDecodeError:
                        logger.warning("Ignored an unreadable event from Asterisk")
                elif message.type is aiohttp.WSMsgType.ERROR:
                    break
