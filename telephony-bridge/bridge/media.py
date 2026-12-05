"""The call's audio: mu-law RTP from Asterisk in, the backend's media stream
out, in the frames the backend reads (backend/app/telephony/plivo/provider.py)."""

import asyncio
import base64
import json
import logging
import struct
from collections import deque
from collections.abc import Awaitable, Callable

import aiohttp

logger = logging.getLogger(__name__)

SAMPLE_RATE = 8000
FRAMES_PER_SECOND = 50  # 20 ms per RTP packet, per track
TRACKS = ("inbound", "outbound")

_PCMU_PAYLOAD_TYPE = 0
_MULAW_SILENCE = 0xFF
_RTP_HEADER_BYTES = 12
# A longer gap is not filled in: something other than packet loss happened.
_MAX_FILLED_PACKETS = 25
_SEQUENCE_MODULO = 1 << 16

_RECONNECT_FIRST_SECONDS = 0.5
_RECONNECT_MAX_SECONDS = 5.0
_SOCKET_HEARTBEAT_SECONDS = 20.0
_CLOSE_TIMEOUT_SECONDS = 10.0
# The backend closes with this once the call has ended on its side.
_NORMAL_CLOSURE = 1000


def parse_rtp(packet: bytes) -> tuple[int, int, bytes] | None:
    """(sequence, payload type, payload) of an RTP packet; None if malformed."""
    if len(packet) < _RTP_HEADER_BYTES or packet[0] >> 6 != 2:
        return None
    has_padding = bool(packet[0] & 0x20)
    has_extension = bool(packet[0] & 0x10)
    offset = _RTP_HEADER_BYTES + (packet[0] & 0x0F) * 4
    payload_type = packet[1] & 0x7F
    sequence = struct.unpack_from("!H", packet, 2)[0]
    if has_extension:
        if len(packet) < offset + 4:
            return None
        words = struct.unpack_from("!H", packet, offset + 2)[0]
        offset += 4 + words * 4
    end = len(packet)
    if has_padding:
        if end <= offset:
            return None
        end -= packet[-1]
    if end < offset:
        return None
    return sequence, payload_type, packet[offset:end]


class TrackAssembler:
    """Puts one track's packets in order of time: a repeated or late packet
    is dropped, a lost one replaced by silence so the two sides of the call
    stay aligned."""

    def __init__(self) -> None:
        self._last_sequence: int | None = None

    def accept(self, sequence: int, payload: bytes) -> list[bytes]:
        if self._last_sequence is None:
            self._last_sequence = sequence
            return [payload]
        ahead = (sequence - self._last_sequence) % _SEQUENCE_MODULO
        if ahead == 0 or ahead >= _SEQUENCE_MODULO // 2:
            return []
        self._last_sequence = sequence
        missing = ahead - 1
        if not missing or missing > _MAX_FILLED_PACKETS:
            return [payload]
        return [bytes([_MULAW_SILENCE]) * len(payload)] * missing + [payload]


class RtpReceiver(asyncio.DatagramProtocol):
    """One track's RTP, handed on as mu-law frames."""

    def __init__(self, track: str, on_audio: Callable[[str, bytes], None]) -> None:
        self._track = track
        self._on_audio = on_audio
        self._assembler = TrackAssembler()

    def datagram_received(self, data: bytes, addr: tuple) -> None:
        parsed = parse_rtp(data)
        if parsed is None:
            return
        sequence, payload_type, payload = parsed
        if payload_type != _PCMU_PAYLOAD_TYPE or not payload:
            return
        for frame in self._assembler.accept(sequence, payload):
            self._on_audio(self._track, frame)


class PortPool:
    """UDP ports for the calls' audio."""

    def __init__(self, host: str, start: int, count: int) -> None:
        self.host = host
        self._free = deque(range(start, start + count))

    async def bind(
        self, protocol_factory: Callable[[], asyncio.DatagramProtocol]
    ) -> tuple[int, asyncio.DatagramTransport]:
        for _ in range(len(self._free)):
            port = self._free.popleft()
            try:
                transport, _protocol = await asyncio.get_running_loop().create_datagram_endpoint(
                    protocol_factory, local_addr=(self.host, port)
                )
            except OSError:
                self._free.append(port)  # in use by something else for now
                continue
            return port, transport
        raise RuntimeError("No free UDP port for a call's audio.")

    def release(self, port: int, transport: asyncio.DatagramTransport) -> None:
        transport.close()
        self._free.append(port)


def start_frame(call_id: str) -> str:
    """As Plivo's: callId is the id the backend was told when the call was
    answered; the backend refuses a stream that names another call."""
    return json.dumps(
        {
            "event": "start",
            "start": {
                "callId": call_id,
                "tracks": list(TRACKS),
                "mediaFormat": {"encoding": "audio/x-mulaw", "sampleRate": SAMPLE_RATE},
            },
        }
    )


def media_frame(track: str, chunk: int, payload: bytes) -> str:
    return json.dumps(
        {
            "event": "media",
            "media": {
                "track": track,
                "chunk": chunk,
                "payload": base64.b64encode(payload).decode("ascii"),
            },
        }
    )


STOP_FRAME = json.dumps({"event": "stop"})


class MediaStream:
    """Sends one call's audio to the backend. A lost connection is opened
    again for as long as the call lasts; the audio meanwhile waits here, the
    oldest giving way once buffer_seconds are held."""

    def __init__(
        self,
        http: aiohttp.ClientSession,
        call_id: str,
        stream_url: str,
        refresh_url: Callable[[], Awaitable[str | None]],
        buffer_seconds: float,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._http = http
        self._call_id = call_id
        self._url = stream_url
        self._refresh_url = refresh_url
        self._sleep = sleep
        self._frames: deque[tuple[str, bytes]] = deque(
            maxlen=max(1, int(buffer_seconds * FRAMES_PER_SECOND * len(TRACKS)))
        )
        self._chunks = dict.fromkeys(TRACKS, 0)
        self._wake = asyncio.Event()
        self._ending = False
        self._task: asyncio.Task | None = None

    def start(self) -> None:
        self._task = asyncio.create_task(self._run())

    def push(self, track: str, payload: bytes) -> None:
        if self._ending:
            return
        self._frames.append((track, payload))
        self._wake.set()

    async def close(self) -> None:
        """The call is over: send what is left, then the end of the stream."""
        self._ending = True
        self._wake.set()
        if self._task is None:
            return
        try:
            await asyncio.wait_for(asyncio.shield(self._task), _CLOSE_TIMEOUT_SECONDS)
        except TimeoutError:
            logger.warning("Call %s: gave up sending the last of its audio", self._call_id)
            self._task.cancel()

    async def _run(self) -> None:
        delay = _RECONNECT_FIRST_SECONDS
        first = True
        while True:
            if not first:
                if self._ending:
                    return
                await self._sleep(delay)
                delay = min(delay * 2, _RECONNECT_MAX_SECONDS)
                # The address's token may have expired by now.
                try:
                    self._url = await self._refresh_url() or self._url
                except Exception:
                    logger.exception("Call %s: could not renew its stream address", self._call_id)
            first = False
            try:
                async with self._http.ws_connect(
                    self._url, heartbeat=_SOCKET_HEARTBEAT_SECONDS
                ) as socket:
                    delay = _RECONNECT_FIRST_SECONDS
                    await socket.send_str(start_frame(self._call_id))
                    if await self._send_until_over(socket):
                        return
            except Exception as exc:
                logger.warning("Call %s: audio connection lost: %r", self._call_id, exc)

    async def _send_until_over(self, socket: aiohttp.ClientWebSocketResponse) -> bool:
        """True when the stream is finished, False to connect again."""
        closed = asyncio.create_task(socket.receive())
        try:
            while True:
                while self._frames:
                    if closed.done():
                        return self._closed_for_good(socket)
                    track, payload = self._frames.popleft()
                    chunk = self._chunks[track]
                    try:
                        await socket.send_str(media_frame(track, chunk, payload))
                    except Exception:
                        # Not delivered: first in line on the next connection.
                        self._frames.appendleft((track, payload))
                        raise
                    self._chunks[track] = chunk + 1
                if self._ending:
                    await socket.send_str(STOP_FRAME)
                    # A proper close: an abrupt one can discard the last
                    # words before the backend has read them.
                    await socket.close()
                    return True
                self._wake.clear()
                woken = asyncio.create_task(self._wake.wait())
                try:
                    await asyncio.wait({closed, woken}, return_when=asyncio.FIRST_COMPLETED)
                finally:
                    woken.cancel()
                if closed.done():
                    return self._closed_for_good(socket)
        finally:
            closed.cancel()

    def _closed_for_good(self, socket: aiohttp.ClientWebSocketResponse) -> bool:
        """The backend closed the socket. A normal closure means the call is
        over on its side; anything else is worth another connection."""
        if socket.close_code == _NORMAL_CLOSURE:
            logger.info("Call %s: the backend ended the audio stream", self._call_id)
            self._ending = True
            return True
        return False
