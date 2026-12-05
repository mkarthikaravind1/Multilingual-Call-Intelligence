"""Stage 4 of the security fixes (audit-report/, SEC-03 and Part 4): typed
lines per person, the transcript a prompt carries, the Groq timeout, the
provider threads and the bound on audio waiting for transcription."""

import asyncio
import contextvars
import threading
import time

import pytest
from fastapi.testclient import TestClient

from app.ai.complaint.llm_provider import LLMComplaintProvider
from app.ai.llm.client import LLMClient, LLMRequest, LLMResponse
from app.ai.llm.transcript import MAX_PROMPT_TRANSCRIPT_CHARS, fit_lines, numbered_transcript
from app.api.app_factory import create_app
from app.api.wiring import build_api_services
from app.core.config import Settings
from app.domain.conversation import Conversation
from app.domain.user import User, UserRole
from app.domain.utterance import SpeakerRole, Utterance
from app.security.jwt import create_access_token
from app.security.stream_token import create_live_call_ticket
from app.services.line_rate_limit import LineRateLimit
from app.services.live_state_store import InMemoryLiveStateStore
from app.services.provider_pool import run_on_provider_pool
from app.services.telephony_audio_buffer import BufferedAudioChunk

BASE = "/api/v1/calls"


def _long_call(lines: int = 300, words: str = "my brakes squeak " * 15) -> Conversation:
    call = Conversation(call_id="long", start_time=0.0)
    for n in range(lines):
        call.add_utterance(
            Utterance(
                utterance_id=f"u{n}",
                transcript=f"line {n + 1}: {words}",
                speaker_role=SpeakerRole.CUSTOMER if n % 2 == 0 else SpeakerRole.ICR,
                languages=("en",),
                start_time=float(n),
                end_time=float(n) + 0.5,
            )
        )
    return call


# ---- The transcript a prompt carries -------------------------------------------


def test_a_short_call_is_sent_whole():
    assert fit_lines(["a", "b", "c"]) == "a\nb\nc"


def test_a_long_call_keeps_its_start_and_latest_lines():
    lines = [f"line {n} " + "x" * 90 for n in range(1000)]

    text = fit_lines(lines, max_chars=10_000)

    assert len(text) <= 10_000 + 80
    assert text.startswith("line 0 ")
    assert text.endswith(lines[-1])
    kept = text.count("\n")  # lines kept, plus the note
    assert f"[... {1000 - kept} lines from the middle of the call left out ...]" in text


def test_line_numbers_stay_those_of_the_call():
    text = numbered_transcript(_long_call())

    assert len(text) <= MAX_PROMPT_TRANSCRIPT_CHARS + 80
    assert text.startswith("[1] CUSTOMER: line 1:")
    assert "[300] ICR: line 300:" in text
    assert "left out" in text


class _Recording(LLMClient):
    def __init__(self) -> None:
        self.prompts: list[str] = []

    def complete(self, request: LLMRequest) -> LLMResponse:
        self.prompts.append(request.prompt)
        return LLMResponse(text="[]")


def test_the_complaint_prompt_of_a_padded_call_stays_bounded():
    llm = _Recording()

    LLMComplaintProvider(llm).detect(_long_call(lines=2000))

    (prompt,) = llm.prompts
    assert len(prompt) < MAX_PROMPT_TRANSCRIPT_CHARS + 10_000  # the instructions besides


def test_the_emerging_theme_prompt_stays_bounded_and_keeps_the_newest_calls():
    from app.ai.emerging_complaint.llm_provider import LLMEmergingComplaintDiscoveryProvider
    from app.ai.emerging_complaint.provider import (
        CallComplaintRecord,
        EmergingComplaintDiscoveryRequest,
    )

    def record(n: int) -> CallComplaintRecord:
        utterances = tuple(
            Utterance(f"c{n}-u{i}", "my brakes squeak " * 30, SpeakerRole.CUSTOMER, ("en",),
                      i * 5.0, i * 5.0 + 4.0, 0.9)
            for i in range(200)
        )
        return CallComplaintRecord(
            call_id=f"CALL-{n:06d}", utterances=utterances, complaint_coverages=()
        )

    llm = _Recording()
    LLMEmergingComplaintDiscoveryProvider(llm).discover(
        EmergingComplaintDiscoveryRequest(call_records=tuple(record(n) for n in range(50)))
    )

    (prompt,) = llm.prompts
    assert len(prompt) < MAX_PROMPT_TRANSCRIPT_CHARS + 10_000  # the instructions besides
    assert "CALL-000000" in prompt and "CALL-000001" in prompt  # the newest are kept
    assert "CALL-000049" not in prompt


# ---- Lines typed per person ----------------------------------------------------


def _user(user_id: str) -> User:
    return User(user_id, f"{user_id}@example.com", "unused", UserRole.ICR, True, time.time())


class _NoComplaints:
    def detect(self, conversation):
        return []


class _Neutral:
    def analyze(self, conversation):
        from app.ai.sentiment.provider import SentimentLabel, SentimentResult

        return SentimentResult(SentimentLabel.NEUTRAL, 0.5, "test")


class _NoQuestions:
    def generate(self, context):
        return None


@pytest.fixture()
def desk():
    settings = Settings(_env_file=None, hand_lines_per_minute=3)  # type: ignore[call-arg]
    services = build_api_services(_NoComplaints(), _Neutral(), _NoQuestions(), settings)
    app = create_app(services)
    people = {name: _user(name) for name in ("asha", "ravi")}
    clients = {}
    for name, person in people.items():
        services.user_repository.save(person)
        clients[name] = TestClient(
            app, headers={"Authorization": f"Bearer {create_access_token(person)}"}
        )
        clients[name].post(BASE, json={"call_id": f"{name}-call"})
    return clients, people


def _line(n: int) -> dict:
    return {
        "utterance_id": f"line-{n}",
        "transcript": "The brakes squeak.",
        "speaker_role": "CUSTOMER",
        "languages": ["en"],
        "start_time": n * 5.0,
        "end_time": n * 5.0 + 4.0,
    }


def test_typing_more_lines_than_the_limit_is_refused_for_a_minute(desk):
    clients, _ = desk
    answers = [
        clients["asha"].post(f"{BASE}/asha-call/utterances", json=_line(n)).status_code
        for n in range(4)
    ]

    assert answers == [200, 200, 200, 429]
    refused = clients["asha"].post(f"{BASE}/asha-call/utterances", json=_line(9))
    assert refused.headers["Retry-After"] == "60"
    assert "Too many lines" in refused.json()["detail"]
    # Someone else's limit is their own.
    assert clients["ravi"].post(f"{BASE}/ravi-call/utterances", json=_line(0)).status_code == 200


def test_the_live_view_counts_typed_lines_too(desk):
    clients, people = desk
    ticket = create_live_call_ticket(people["asha"].user_id, "asha-call").token

    with clients["asha"].websocket_connect(f"{BASE}/asha-call/live?ticket={ticket}") as ws:
        codes = []
        for n in range(4):
            ws.send_json({"type": "utterance", **_line(n)})
            answer = ws.receive_json()
            codes.append(answer.get("code", answer["type"]))

    assert codes == ["analysis", "analysis", "analysis", "rate_limited"]


# ---- Typed lines analysed in the background --------------------------------------------


class _CountingComplaints:
    def __init__(self) -> None:
        self.calls = 0

    def detect(self, conversation):
        self.calls += 1
        return []


def _background_desk(complaints):
    settings = Settings(  # type: ignore[call-arg]
        _env_file=None,
        hand_lines_per_minute=0,
        hand_lines_analysed_in_background=True,
        live_analysis_min_interval_seconds=30.0,
    )
    services = build_api_services(complaints, _Neutral(), _NoQuestions(), settings)
    person = _user("asha")
    services.user_repository.save(person)
    client = TestClient(
        create_app(services), headers={"Authorization": f"Bearer {create_access_token(person)}"}
    )
    client.post(BASE, json={"call_id": "asha-call"})
    return client, services


def _until(condition, seconds: float = 5.0) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.02)
    return condition()


def test_lines_typed_in_quick_succession_cost_one_analysis():
    complaints = _CountingComplaints()
    client, services = _background_desk(complaints)

    answers = [
        client.post(f"{BASE}/asha-call/utterances", json=_line(n)).status_code
        for n in range(5)
    ]

    assert answers == [200] * 5
    assert _until(lambda: complaints.calls >= 1)
    time.sleep(0.3)
    # The rest wait for the interval: one follow-up covers all four.
    assert complaints.calls == 1
    assert services.hand_line_scheduler is not None


def test_a_typed_line_is_stored_before_its_analysis():
    complaints = _CountingComplaints()
    client, _ = _background_desk(complaints)

    answer = client.post(f"{BASE}/asha-call/utterances", json=_line(0))

    assert answer.status_code == 200
    call = client.get(f"{BASE}/asha-call").json()
    assert [u["utterance_id"] for u in call["utterances"]] == ["line-0"]


def test_typed_lines_on_the_live_view_are_analysed_in_the_background_too():
    complaints = _CountingComplaints()
    client, services = _background_desk(complaints)
    person = services.user_repository.get_by_email("asha@example.com")
    ticket = create_live_call_ticket(person.user_id, "asha-call").token

    with client.websocket_connect(f"{BASE}/asha-call/live?ticket={ticket}") as ws:
        for n in range(3):
            ws.send_json({"type": "utterance", **_line(n)})
            assert ws.receive_json()["type"] == "analysis"

    assert _until(lambda: complaints.calls >= 1)
    time.sleep(0.3)
    assert complaints.calls == 1


def test_typed_lines_can_still_be_analysed_at_once():
    complaints = _CountingComplaints()
    settings = Settings(  # type: ignore[call-arg]
        _env_file=None, hand_lines_per_minute=0, hand_lines_analysed_in_background=False
    )
    services = build_api_services(complaints, _Neutral(), _NoQuestions(), settings)

    assert services.hand_line_scheduler is None


def test_the_limit_can_be_turned_off_and_survives_a_store_outage():
    assert all(LineRateLimit(InMemoryLiveStateStore(), 0).allow("u") for _ in range(100))

    class Down(InMemoryLiveStateStore):
        def increment(self, key, ttl_seconds):
            raise ConnectionError("redis down")

    assert LineRateLimit(Down(), 1).allow("u")


# ---- Groq waits only so long ----------------------------------------------------


def test_the_groq_client_is_given_the_timeout(monkeypatch):
    import app.ai.llm.groq_client as groq_client

    seen = {}

    class FakeGroq:
        def __init__(self, **kwargs):
            seen.update(kwargs)

    monkeypatch.setattr(groq_client, "Groq", FakeGroq)
    monkeypatch.setattr(groq_client.settings, "groq_timeout_seconds", 12.5)

    groq_client.GroqLLMClient(model="openai/gpt-oss-20b")

    assert seen["timeout"] == 12.5


# ---- Provider threads ------------------------------------------------------------


def test_provider_work_runs_on_its_own_threads_with_the_callers_context():
    request_id = contextvars.ContextVar("request_id", default="none")

    async def main():
        request_id.set("req-42")
        return await run_on_provider_pool(
            lambda: (threading.current_thread().name, request_id.get())
        )

    name, seen = asyncio.run(main())

    assert name.startswith("provider")
    assert seen == "req-42"


# ---- Audio waiting for transcription ---------------------------------------------


def test_audio_waiting_for_transcription_is_bounded_and_keeps_its_order():
    from app.api.v1.telephony_ws import MAX_PENDING_CHUNKS, _ChunkWorker

    release = threading.Event()
    processed: list[tuple[int, bool]] = []

    class Calls:
        def get_call(self, call_id):
            release.wait(10)
            return Conversation(call_id=call_id, start_time=0.0)

    class Processing:
        def process_chunk(self, call_id, chunk):
            processed.append((chunk.sequence, chunk.is_final))

        def stream_started(self, call_id):
            pass

    def chunk(n):
        return BufferedAudioChunk(audio=b"RIFF-test", start_time=float(n), end_time=n + 1.0)

    async def main():
        worker = _ChunkWorker("c1", Calls(), Processing())
        for n in range(MAX_PENDING_CHUNKS + 50):
            worker.submit(chunk(n), False)
        worker.submit(chunk(999), True)  # a final chunk is always kept
        release.set()
        await worker.close()

    asyncio.run(main())

    sequences = [sequence for sequence, _ in processed]
    assert len(processed) <= MAX_PENDING_CHUNKS + 2
    assert sequences == list(range(len(sequences)))  # no gaps for the order checks
    assert processed[-1][1] is True
