"""A stand-in Asterisk and backend that record what the bridge asks of them."""

import asyncio
from typing import Any

from bridge.ari import AriError
from bridge.backend import CallPlan
from bridge.config import Config


def config(**overrides) -> Config:
    values: dict[str, Any] = {
        "ari_url": "http://asterisk:8088",
        "ari_username": "bridge",
        "ari_password": "secret",
        "backend_url": "https://calls.example.com",
        "bridge_secret": "s" * 40,
        "sip_domain": "pbx.example.com",
        "phone_map": {"+919800000001": "1001"},
        "rtp_port_start": 41000,
        "rtp_port_count": 20,
    }
    values.update(overrides)
    return Config(**values)


def caller_channel(channel_id: str = "1763.12", number: str = "+919800000001") -> dict:
    return {
        "id": channel_id,
        "name": f"PJSIP/1001-0000000{channel_id[-1]}",
        "caller": {"number": number},
        "dialplan": {"exten": "4400000000", "app_name": "Stasis"},
        "creationtime": "2026-11-18T10:00:00.000+0530",
    }


class FakeAri:
    def __init__(self) -> None:
        self.calls: list[tuple] = []
        self.channels: dict[str, dict] = {}
        self.bridges: dict[str, dict] = {}
        self.failing: set[str] = set()
        self.offline: set[str] = set()
        # Called with each channel the bridge creates that enters the app.
        self.on_stasis = None

    def _record(self, name: str, *args) -> None:
        self.calls.append((name, *args))
        if name in self.failing:
            raise AriError(500, f"{name} failed")

    def named(self, name: str) -> list[tuple]:
        return [call for call in self.calls if call[0] == name]

    async def list_channels(self):
        return list(self.channels.values())

    async def list_bridges(self):
        return list(self.bridges.values())

    async def ring(self, channel_id):
        self._record("ring", channel_id)

    async def stop_ring(self, channel_id):
        self._record("stop_ring", channel_id)

    async def answer(self, channel_id):
        self._record("answer", channel_id)

    async def hangup(self, channel_id, reason="normal"):
        self._record("hangup", channel_id, reason)
        self.channels.pop(channel_id, None)

    async def originate(self, channel_id, endpoint, caller_id, timeout_seconds):
        self._record("originate", channel_id, endpoint, caller_id, timeout_seconds)

    async def snoop(self, channel_id, snoop_id, spy):
        self._record("snoop", channel_id, snoop_id, spy)
        if self.on_stasis:
            self.on_stasis(snoop_id)

    async def external_media(self, channel_id, external_host):
        self._record("external_media", channel_id, external_host)
        if self.on_stasis:
            self.on_stasis(channel_id)

    async def endpoint_is_online(self, resource):
        self._record("endpoint_is_online", resource)
        return resource not in self.offline

    async def create_bridge(self, bridge_id, kind="mixing"):
        self._record("create_bridge", bridge_id, kind)
        self.bridges[bridge_id] = {"id": bridge_id, "channels": [], "kind": kind}

    async def remove_from_bridge(self, bridge_id, channel_id):
        self._record("remove_from_bridge", bridge_id, channel_id)
        self.bridges[bridge_id]["channels"].remove(channel_id)

    async def add_to_bridge(self, bridge_id, channel_ids):
        self._record("add_to_bridge", bridge_id, list(channel_ids))
        self.bridges[bridge_id]["channels"].extend(channel_ids)

    async def delete_bridge(self, bridge_id):
        self._record("delete_bridge", bridge_id)
        self.bridges.pop(bridge_id, None)


class FakeBackend:
    def __init__(self, plan: CallPlan | None = None) -> None:
        self.plan = plan
        self.answers: list[tuple] = []
        self.dials: list[tuple] = []
        self.statuses: list[tuple] = []
        self.answer_gate: asyncio.Event | None = None

    async def answer(self, call_id, from_address, to_number):
        self.answers.append((call_id, from_address, to_number))
        if self.answer_gate is not None:
            await self.answer_gate.wait()
        return self.plan

    async def dial_answered(self, call_id, target):
        self.dials.append((call_id, target))
        return True

    async def status(self, call_id, status, duration_seconds):
        self.statuses.append((call_id, status, duration_seconds))
        return True


async def settle(rounds: int = 30) -> None:
    """Let the tasks the bridge started run until they wait on something."""
    for _ in range(rounds):
        await asyncio.sleep(0)
