import asyncio
import base64
import json
import socket
import struct

from aiohttp import ClientSession, WSMsgType, web
from aiohttp.test_utils import TestServer

from bridge.media import (
    MediaStream,
    PortPool,
    RtpReceiver,
    TrackAssembler,
    media_frame,
    parse_rtp,
    start_frame,
)


def rtp(sequence: int, payload: bytes, payload_type: int = 0, first: int = 0x80) -> bytes:
    return bytes([first, payload_type]) + struct.pack("!HII", sequence, 160, 1234) + payload


def test_a_plain_packet():
    assert parse_rtp(rtp(7, b"\x01\x02")) == (7, 0, b"\x01\x02")


def test_a_marker_bit_does_not_change_the_payload_type():
    assert parse_rtp(rtp(7, b"\x01", payload_type=0x80)) == (7, 0, b"\x01")


def test_contributing_sources_are_skipped():
    packet = bytes([0x82, 0]) + struct.pack("!HII", 7, 160, 1) + b"\0" * 8 + b"\x05"
    assert parse_rtp(packet) == (7, 0, b"\x05")


def test_a_header_extension_is_skipped():
    packet = (
        bytes([0x90, 0])
        + struct.pack("!HII", 7, 160, 1)
        + struct.pack("!HH", 0xBEDE, 1)
        + b"\0" * 4
        + b"\x05"
    )
    assert parse_rtp(packet) == (7, 0, b"\x05")


def test_padding_is_removed():
    assert parse_rtp(rtp(7, b"\x05\0\x02", first=0xA0)) == (7, 0, b"\x05")


def test_malformed_packets_are_refused():
    assert parse_rtp(b"\x80") is None
    assert parse_rtp(b"\x00" * 20) is None  # version 0
    assert parse_rtp(bytes([0x90, 0]) + b"\0" * 10) is None  # extension cut off
    assert parse_rtp(rtp(7, b"\x05\x09", first=0xA0)) is None  # more padding than packet


def test_packets_in_order_pass_through():
    assembler = TrackAssembler()
    assert assembler.accept(1, b"a") == [b"a"]
    assert assembler.accept(2, b"b") == [b"b"]


def test_a_repeated_or_late_packet_is_dropped():
    assembler = TrackAssembler()
    assembler.accept(10, b"a")
    assembler.accept(11, b"b")
    assert assembler.accept(11, b"b") == []
    assert assembler.accept(10, b"a") == []


def test_a_lost_packet_becomes_silence_of_the_same_length():
    assembler = TrackAssembler()
    assembler.accept(10, b"aa")
    assert assembler.accept(13, b"dd") == [b"\xff\xff", b"\xff\xff", b"dd"]


def test_the_sequence_number_wrapping_around_is_not_a_gap():
    assembler = TrackAssembler()
    assembler.accept(65535, b"a")
    assert assembler.accept(0, b"b") == [b"b"]


def test_a_long_gap_is_not_filled_in():
    assembler = TrackAssembler()
    assembler.accept(10, b"a")
    assert assembler.accept(500, b"b") == [b"b"]


def test_the_frames_are_those_the_backend_reads():
    assert json.loads(start_frame("1763.12")) == {
        "event": "start",
        "start": {
            "callId": "1763.12",
            "tracks": ["inbound", "outbound"],
            "mediaFormat": {"encoding": "audio/x-mulaw", "sampleRate": 8000},
        },
    }
    assert json.loads(media_frame("outbound", 3, b"\xff\x00")) == {
        "event": "media",
        "media": {
            "track": "outbound",
            "chunk": 3,
            "payload": base64.b64encode(b"\xff\x00").decode(),
        },
    }


def test_rtp_reaches_the_call_over_a_real_socket():
    async def scenario():
        heard: list[tuple[str, bytes]] = []
        got = asyncio.Event()

        def on_audio(track, frame):
            heard.append((track, frame))
            got.set()

        pool = PortPool("127.0.0.1", 41500, 10)
        port, transport = await pool.bind(lambda: RtpReceiver("inbound", on_audio))
        sender = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sender.sendto(rtp(1, b"\x7f" * 160, payload_type=101), ("127.0.0.1", port))  # DTMF
            sender.sendto(rtp(2, b"\x7f" * 160), ("127.0.0.1", port))
            await asyncio.wait_for(got.wait(), 3)
        finally:
            sender.close()
            pool.release(port, transport)

        assert heard == [("inbound", b"\x7f" * 160)]

    asyncio.run(scenario())


def test_ports_are_used_again_after_a_call():
    async def scenario():
        pool = PortPool("127.0.0.1", 41520, 1)
        port, transport = await pool.bind(asyncio.DatagramProtocol)
        pool.release(port, transport)
        await asyncio.sleep(0)
        port, transport = await pool.bind(asyncio.DatagramProtocol)
        pool.release(port, transport)

    asyncio.run(scenario())


class Backend:
    """A media-stream endpoint that records every connection's frames."""

    def __init__(self) -> None:
        self.connections: list[list[dict]] = []
        self.paths: list[str] = []
        self.drop_after: int | None = None
        self.close_code: int | None = None
        self.frame_arrived = asyncio.Event()

    async def handler(self, request: web.Request) -> web.WebSocketResponse:
        socket_ = web.WebSocketResponse()
        await socket_.prepare(request)
        frames: list[dict] = []
        self.connections.append(frames)
        self.paths.append(request.path_qs)
        async for message in socket_:
            if message.type is not WSMsgType.TEXT:
                continue
            frames.append(json.loads(message.data))
            self.frame_arrived.set()
            if self.close_code is not None and len(frames) >= 2:
                await socket_.close(code=self.close_code)
                break
            if self.drop_after is not None and len(frames) >= self.drop_after:
                self.drop_after = None
                await socket_.close(code=1011)
                break
        return socket_


async def _with_backend(backend: Backend, scenario):
    application = web.Application()
    application.router.add_get("/stream", backend.handler)
    server = TestServer(application)
    await server.start_server()
    try:
        async with ClientSession() as http:
            await scenario(http, str(server.make_url("/stream")))
    finally:
        await server.close()


async def _no_wait(_seconds: float) -> None:
    await asyncio.sleep(0)


def _media(frames: list[dict]) -> list[tuple[str, int]]:
    return [(f["media"]["track"], f["media"]["chunk"]) for f in frames if f["event"] == "media"]


def test_a_call_streams_both_tracks_then_stops():
    async def scenario(http, url):
        async def renew():
            return url

        stream = MediaStream(http, "c1", url, renew, 30.0, sleep=_no_wait)
        stream.start()
        stream.push("inbound", b"\x01" * 160)
        stream.push("outbound", b"\x02" * 160)
        stream.push("inbound", b"\x03" * 160)
        await stream.close()

    async def main():
        backend = Backend()
        await _with_backend(backend, scenario)
        frames = backend.connections[0]
        assert frames[0]["event"] == "start"
        assert _media(frames) == [("inbound", 0), ("outbound", 0), ("inbound", 1)]
        assert frames[-1] == {"event": "stop"}

    asyncio.run(asyncio.wait_for(main(), 10))


def test_a_lost_connection_is_opened_again_with_a_new_address_and_no_audio_is_lost():
    backend = Backend()
    backend.drop_after = 3  # start + two media frames

    async def scenario(http, url):
        connection_lost = asyncio.Event()
        backend_is_back = asyncio.Event()

        async def renew():
            connection_lost.set()
            await backend_is_back.wait()
            return url + "?token=new"

        stream = MediaStream(http, "c1", url, renew, 30.0, sleep=_no_wait)
        stream.start()
        for index in range(2):
            stream.push("inbound", bytes([index]) * 160)
        await connection_lost.wait()
        # Said while the connection is down: it waits here.
        for index in range(2, 6):
            stream.push("inbound", bytes([index]) * 160)
        backend_is_back.set()
        await stream.close()

    async def main():
        await _with_backend(backend, scenario)
        assert len(backend.connections) == 2
        assert backend.paths[1].endswith("?token=new")
        second = backend.connections[1]
        assert second[0]["event"] == "start"
        assert second[-1] == {"event": "stop"}
        delivered = _media(backend.connections[0]) + _media(second)
        assert {chunk for _track, chunk in delivered} == set(range(6))
        chunks = [chunk for _track, chunk in _media(second)]
        assert chunks == sorted(chunks)

    asyncio.run(asyncio.wait_for(main(), 10))


def test_the_last_words_and_the_stop_reach_the_backend_before_the_socket_closes():
    backend = Backend()

    async def scenario(http, url):
        async def renew():
            return url

        stream = MediaStream(http, "c1", url, renew, 30.0, sleep=_no_wait)
        stream.start()
        for index in range(200):
            stream.push("inbound", bytes([index % 256]) * 160)
        await stream.close()

    async def main():
        await _with_backend(backend, scenario)
        frames = backend.connections[0]
        assert len(_media(frames)) == 200
        assert frames[-1] == {"event": "stop"}

    asyncio.run(asyncio.wait_for(main(), 10))


def test_the_backend_ending_the_call_is_not_answered_by_connecting_again():
    backend = Backend()
    backend.close_code = 1000

    async def scenario(http, url):
        async def renew():
            return url

        stream = MediaStream(http, "c1", url, renew, 30.0, sleep=_no_wait)
        stream.start()
        stream.push("inbound", b"\x01" * 160)
        await backend.frame_arrived.wait()
        for _ in range(20):
            await asyncio.sleep(0.01)
        await stream.close()

    async def main():
        await _with_backend(backend, scenario)
        assert len(backend.connections) == 1

    asyncio.run(asyncio.wait_for(main(), 10))


def test_audio_waiting_for_a_connection_is_limited():
    async def scenario():
        async def renew():
            return None

        stream = MediaStream(None, "c1", "ws://x", renew, 0.1)  # type: ignore[arg-type]
        for index in range(100):
            stream.push("inbound", bytes([index]))

        assert len(stream._frames) == 10
        assert stream._frames[-1] == ("inbound", bytes([99]))

    asyncio.run(scenario())
