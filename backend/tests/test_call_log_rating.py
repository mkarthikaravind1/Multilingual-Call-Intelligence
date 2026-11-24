"""The call log export and the AI's rating of how the executive spoke."""

import io
import json
import time

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from app.ai.communication.llm_rater import (
    MAX_TRANSCRIPT_CHARS,
    CommunicationRater,
    parse_answer,
    transcript_text,
)
from app.ai.complaint.provider import ComplaintDetectionProvider
from app.ai.llm.client import LLMClient, LLMRateLimitedError, LLMRequest, LLMResponse
from app.ai.llm.json_answer import UnusableAnswer
from app.ai.question.provider import QuestionSuggestionProvider
from app.ai.sentiment.provider import SentimentAnalysisProvider, SentimentLabel, SentimentResult
from app.api.app_factory import create_app
from app.api.wiring import build_api_services
from app.core.config import Settings
from app.domain.communication_rating import CommunicationRating, Grade
from app.domain.conversation import Conversation, ConversationStatus
from app.domain.escalation import EscalationLevel
from app.domain.user import User, UserRole
from app.domain.utterance import SpeakerRole, Utterance
from app.security.jwt import create_access_token
from app.services.call_log_export import CALL_LOG_COLUMNS, export_call_log
from app.services.communication_rating_service import (
    DEFAULT_RATE_LIMIT_PAUSE_SECONDS,
    CommunicationRatingService,
    InMemoryCommunicationRatingRepository,
)
from app.services.performance import (
    PerformanceService,
    handling_grade,
    worse_grade,
)
from app.services.reporting import ReportCall, ReportComplaint, ReportFilters, ReportSource

DAY = 86400.0
START = 1_000 * DAY
GOOD_ANSWER = {
    "overall": "good",
    "politeness": "Good",
    "clarity": "moderate",
    "empathy": "bad",
    "reason": "Polite and clear, but did not acknowledge the delay.",
}


class _LLM(LLMClient):
    def __init__(self, *answers) -> None:
        self.answers = list(answers)
        self.prompts: list[str] = []

    def complete(self, request: LLMRequest) -> LLMResponse:
        self.prompts.append(request.prompt)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return LLMResponse(text=answer if isinstance(answer, str) else json.dumps(answer))


def _line(n: int, role: SpeakerRole, text: str, call_id: str = "CALL-1") -> Utterance:
    return Utterance(f"{call_id}-u{n}", text, role, ("en",), float(n), float(n) + 1)


def _conversation(call_id: str = "CALL-1", *, executive: bool = True) -> Conversation:
    call = Conversation(call_id=call_id)
    call.add_utterance(_line(1, SpeakerRole.CUSTOMER, "My car is still not ready.", call_id))
    if executive:
        call.add_utterance(
            _line(2, SpeakerRole.ICR, "Sorry sir, it will be ready by 5 pm.", call_id)
        )
    return call


def _rating(call_id: str, overall: Grade = Grade.GOOD) -> CommunicationRating:
    return CommunicationRating(
        call_id, overall, Grade.GOOD, Grade.MODERATE, Grade.BAD, "Polite.", rated_at=1.0
    )


# ---- The AI rater ----


def test_the_rater_grades_the_executive_from_the_transcript():
    llm = _LLM(GOOD_ANSWER)

    rating = CommunicationRater(llm, "gpt-oss-120b", clock=lambda: 42.0).rate(_conversation())

    assert rating == CommunicationRating(
        "CALL-1",
        Grade.GOOD,
        Grade.GOOD,
        Grade.MODERATE,
        Grade.BAD,
        "Polite and clear, but did not acknowledge the delay.",
        rated_at=42.0,
        model="gpt-oss-120b",
    )
    assert "[EXECUTIVE] Sorry sir" in llm.prompts[0]
    assert "[CUSTOMER] My car" in llm.prompts[0]


def test_a_call_without_executive_lines_is_not_sent_to_the_model():
    llm = _LLM()

    assert CommunicationRater(llm).rate(_conversation(executive=False)) is None
    assert llm.prompts == []


def test_an_unusable_answer_is_asked_again_then_given_up():
    llm = _LLM("not json", {"overall": "excellent"})

    assert CommunicationRater(llm).rate(_conversation()) is None
    assert len(llm.prompts) == 2


def test_a_rate_limit_is_raised_for_the_caller_to_wait_out():
    llm = _LLM(LLMRateLimitedError("slow down", 30.0))

    with pytest.raises(LLMRateLimitedError):
        CommunicationRater(llm).rate(_conversation())


@pytest.mark.parametrize(
    "answer",
    ['["good"]', '{"overall": "good", "politeness": "good", "clarity": "good"}'],
)
def test_answers_without_every_grade_are_unusable(answer):
    with pytest.raises(UnusableAnswer):
        parse_answer(answer)


def test_a_long_transcript_keeps_its_start_and_end():
    call = Conversation(call_id="CALL-1")
    for n in range(2000):
        call.add_utterance(_line(n, SpeakerRole.ICR, f"line number {n}"))

    text = transcript_text(call)

    assert len(text) < MAX_TRANSCRIPT_CHARS + 100
    assert "line number 0" in text and "line number 1999" in text
    assert "middle of the call left out" in text


# ---- The rating job ----


def _completed(call_id: str, start: float, *, executive: bool = True) -> Conversation:
    call = _conversation(call_id, executive=executive)
    call.start_time = start
    call.end_time = start + 60
    call.status = ConversationStatus.COMPLETED
    return call


class _Job:
    def __init__(self, calls, answers, active: int = 0, now: float = 10_000.0) -> None:
        self.calls = {call.call_id: call for call in calls}
        self.repository = InMemoryCommunicationRatingRepository(lambda: self.calls.values())
        self.llm = _LLM(*answers)
        self.now = now
        self.active = active
        self.service = CommunicationRatingService(
            self.repository,
            self.calls.__getitem__,
            CommunicationRater(self.llm).rate,
            calls_in_progress=lambda: self.active,
            batch_size=2,
            min_age_seconds=120.0,
            clock=lambda: self.now,
        )


def test_the_job_rates_the_oldest_unrated_calls_a_few_at_a_time():
    job = _Job(
        [_completed("new", 5_000.0), _completed("old", 1_000.0), _completed("mid", 3_000.0)],
        [GOOD_ANSWER] * 3,
    )

    first = job.service.run()
    assert (first.rated, first.not_rated) == (2, 0)
    assert job.repository.get("old") and job.repository.get("mid")
    assert job.repository.get("new") is None

    assert job.service.run().rated == 1
    assert job.service.run().rated == 0
    assert len(job.llm.prompts) == 3


def test_a_call_that_just_ended_waits_for_its_post_call_processing():
    job = _Job([_completed("just-ended", 9_900.0)], [GOOD_ANSWER])

    assert job.service.run().rated == 0
    job.now += 120
    assert job.service.run().rated == 1


def test_the_job_waits_while_a_call_is_in_progress():
    job = _Job([_completed("old", 1_000.0)], [GOOD_ANSWER], active=1)

    assert job.service.run().stopped == "A call is in progress."
    job.active = 0
    assert job.service.run().rated == 1


def test_the_job_pauses_for_as_long_as_the_rate_limit_lasts():
    job = _Job(
        [_completed("a", 1_000.0), _completed("b", 2_000.0)],
        [LLMRateLimitedError("limited", 600.0), GOOD_ANSWER, GOOD_ANSWER],
    )

    assert job.service.run().stopped == "The LLM is rate limited."
    job.now += 599
    assert job.service.run().stopped == "The LLM is rate limited."
    assert len(job.llm.prompts) == 1
    job.now += 2
    assert job.service.run().rated == 2


def test_a_rate_limit_that_does_not_say_how_long_pauses_an_hour():
    job = _Job([_completed("a", 1_000.0)], [LLMRateLimitedError("limited")])

    job.service.run()

    assert job.service.paused_until == job.now + DEFAULT_RATE_LIMIT_PAUSE_SECONDS


def test_a_call_that_cannot_be_rated_is_not_asked_about_again():
    job = _Job(
        [_completed("silent-executive", 1_000.0, executive=False), _completed("b", 2_000.0)],
        [GOOD_ANSWER],
    )

    run = job.service.run()
    assert (run.rated, run.not_rated) == (1, 1)
    assert job.service.run().rated == 0
    assert len(job.llm.prompts) == 1


# ---- The call log ----


def test_handling_grades_follow_the_audit_score():
    assert [handling_grade(s) for s in (100, 75, 74.9, 50, 49.9, 0)] == [
        Grade.GOOD,
        Grade.GOOD,
        Grade.MODERATE,
        Grade.MODERATE,
        Grade.BAD,
        Grade.BAD,
    ]
    assert worse_grade(Grade.GOOD, Grade.BAD) is Grade.BAD
    assert worse_grade(None, Grade.MODERATE) is Grade.MODERATE
    assert worse_grade(None, None) is None


class _Calls(ReportSource):
    def __init__(self, *calls: ReportCall) -> None:
        self.all = calls

    def calls(self, filters, limit):
        return tuple(
            c for c in self.all if filters.started_from <= c.start_time < filters.started_to
        )[:limit]


def _log(*calls: ReportCall):
    service = PerformanceService(_Calls(*calls), clock=lambda: START + 60 * DAY)
    return service.call_log(ReportFilters(START, START + 30 * DAY))


def _report_call(call_id, day, complaints=(), communication=None, **fields) -> ReportCall:
    return ReportCall(
        call_id=call_id,
        start_time=START + day * DAY,
        end_time=START + day * DAY + 150,
        executive_user_id="asha",
        executive_name="Asha",
        sentiment=SentimentLabel.NEUTRAL,
        complaints=tuple(complaints),
        communication=communication,
        **fields,
    )


def test_each_call_gets_the_worse_of_its_handling_and_communication_grades():
    asked_and_resolved = ReportComplaint("Cost", "resolved", None, True)
    ignored = ReportComplaint("Hygiene", "detected", None, False)

    log = _log(
        _report_call("handled", 1, [asked_and_resolved], _rating("handled", Grade.MODERATE)),
        _report_call("ignored", 2, [ignored], _rating("ignored", Grade.GOOD)),
        _report_call("no-complaint", 3, [], _rating("no-complaint", Grade.GOOD)),
        _report_call("not-rated", 4, []),
    )

    rows = {row.call.call_id: row for row in log.rows}
    assert (rows["handled"].audit_score, rows["handled"].handling) == (100.0, Grade.GOOD)
    assert rows["handled"].rating is Grade.MODERATE
    assert (rows["ignored"].audit_score, rows["ignored"].rating) == (0.0, Grade.BAD)
    assert rows["no-complaint"].audit_score is None
    assert rows["no-complaint"].rating is Grade.GOOD
    assert rows["not-rated"].rating is None


def test_the_excel_call_log_has_a_row_per_call_and_says_how_it_is_rated():
    log = _log(
        _report_call(
            "CALL-1",
            1,
            [ReportComplaint("Cost", "detected", None, True)],
            _rating("CALL-1", Grade.MODERATE),
            languages=("ta", "en"),
            tone_start=SentimentLabel.NEGATIVE,
            tone_end=SentimentLabel.POSITIVE,
            escalation_level=EscalationLevel.HIGH,
        ),
        _report_call("CALL-2", 2),
    )

    content, media_type, filename = export_call_log(log, "xlsx", tz_offset_minutes=330)

    assert filename.startswith("call-log-") and filename.endswith(".xlsx")
    assert "spreadsheetml" in media_type
    workbook = load_workbook(io.BytesIO(content))
    assert workbook.sheetnames == ["Call log", "By executive", "How rated"]
    sheet = list(workbook["Call log"].iter_rows(values_only=True))
    assert sheet[0] == CALL_LOG_COLUMNS
    first = dict(zip(CALL_LOG_COLUMNS, sheet[1]))
    assert first["Call ID"] == "CALL-1"
    assert first["Duration (min)"] == 2.5
    assert first["Languages"] == "ta, en"
    assert first["Complaints still open"] == "Cost"
    assert (first["Customer tone at start"], first["Customer tone at end"]) == (
        "Negative",
        "Positive",
    )
    assert first["Escalation"] == "High"
    # Asked about (60 of 80) and the customer left milder (+5).
    assert first["Handling score 0-100 (estimate)"] == 80
    assert first["Handling rating"] == "Good"
    assert first["Communication rating (AI)"] == "Moderate"
    assert (first["Politeness (AI)"], first["Clarity (AI)"], first["Empathy (AI)"]) == (
        "Good",
        "Moderate",
        "Bad",
    )
    assert first["Call rating"] == "Moderate"
    second = dict(zip(CALL_LOG_COLUMNS, sheet[2]))
    assert second["Call rating"] is None and second["Communication rating (AI)"] is None

    executives = list(workbook["By executive"].iter_rows(values_only=True))
    assert [row[0] for row in executives[1:]] == ["Asha", "All executives"]
    assert executives[1][1:5] == (2, 0, 1, 0)
    assert [row[0] for row in workbook["How rated"].iter_rows(values_only=True)][1] == (
        "Call rating"
    )

    with pytest.raises(ValueError):
        export_call_log(log, "pdf")


# ---- The API ----


class _NoComplaints(ComplaintDetectionProvider):
    def detect(self, conversation, learning_context=()):
        return []


class _Neutral(SentimentAnalysisProvider):
    def analyze(self, conversation, learning_context=()):
        return SentimentResult(SentimentLabel.NEUTRAL, 0.9, "Calm.")


class _NoQuestions(QuestionSuggestionProvider):
    def generate(self, context):
        return None


def test_the_api_exports_the_call_log_with_its_ai_ratings_to_report_readers():
    ratings = InMemoryCommunicationRatingRepository()
    services = build_api_services(
        _NoComplaints(),
        _Neutral(),
        _NoQuestions(),
        Settings(_env_file=None),  # type: ignore[call-arg]
        communication_rating_repository=ratings,
    )
    client = TestClient(create_app(services))

    def sign_in(user_id: str, role: UserRole) -> dict[str, str]:
        user = User(user_id, f"{user_id}@example.com", "hash", role, True, time.time())
        services.user_repository.save(user)
        return {"Authorization": f"Bearer {create_access_token(user)}"}

    supervisor = sign_in("sup", UserRole.SUPERVISOR)
    client.post("/api/v1/calls", json={"call_id": "c1", "start_time": None}, headers=supervisor)
    ratings.save(_rating("c1", Grade.BAD))

    export = client.get(
        "/api/v1/reports/call-log/export", params={"format": "csv"}, headers=supervisor
    )

    assert export.status_code == 200
    assert 'filename="call-log-' in export.headers["content-disposition"]
    lines = export.content.decode("utf-8-sig").splitlines()
    assert lines[0].startswith("Call ID,Date,Time,Executive")
    assert lines[1].startswith("c1,") and ",Bad,Good,Moderate,Bad,Polite.," in lines[1]

    icr = sign_in("icr", UserRole.ICR)
    assert client.get("/api/v1/reports/call-log/export", headers=icr).status_code == 403
    assert client.get("/api/v1/reports/call-log/export").status_code == 401


# ---- The database ----


@pytest.fixture()
def session_factory():
    from sqlalchemy import create_engine
    from sqlalchemy.pool import StaticPool

    from app.infrastructure.database import models  # noqa: F401  (registers tables)
    from app.infrastructure.database.base import Base
    from app.infrastructure.database.engine import build_session_factory

    engine = create_engine(
        "sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    yield build_session_factory(engine)
    engine.dispose()


def test_the_database_keeps_ratings_and_reports_read_them(session_factory):
    from app.infrastructure.database.repositories.communication_rating_repository import (
        PostgresCommunicationRatingRepository,
    )
    from app.infrastructure.database.repositories.conversation_repository import (
        PostgresConversationRepository,
    )
    from app.infrastructure.database.repositories.report_source import PostgresReportSource

    conversations = PostgresConversationRepository(session_factory)
    for call in (
        _completed("old", 1_000.0),
        _completed("new", 2_000.0),
        _completed("silent", 500.0, executive=False),
    ):
        conversations.add(call)
    empty = Conversation(call_id="empty", start_time=100.0)
    empty.end_time, empty.status = 200.0, ConversationStatus.COMPLETED
    conversations.add(empty)
    active = _conversation("active")
    active.start_time = 50.0
    conversations.add(active)
    repository = PostgresCommunicationRatingRepository(session_factory)

    # Completed, something said, not rated: oldest first.
    assert repository.unrated_call_ids(ended_before=10_000.0, limit=10) == [
        "silent",
        "old",
        "new",
    ]
    assert repository.unrated_call_ids(ended_before=1_500.0, limit=10) == ["silent", "old"]

    repository.save(_rating("old", Grade.BAD))
    repository.save(_rating("old", Grade.MODERATE))
    assert repository.get("old").overall is Grade.MODERATE
    assert repository.unrated_call_ids(ended_before=10_000.0, limit=10) == ["silent", "new"]

    source = PostgresReportSource(session_factory)
    old = source.call("old")
    assert old.communication == _rating("old", Grade.MODERATE)
    assert (old.end_time, old.languages) == (1_060.0, ())
    assert source.call("new").communication is None
