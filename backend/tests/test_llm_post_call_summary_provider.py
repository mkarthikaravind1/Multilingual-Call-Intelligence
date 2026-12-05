import json
from decimal import Decimal

import pytest

from app.ai.llm.client import LLMClient, LLMRequest, LLMResponse
from app.ai.sentiment.provider import SentimentLabel, SentimentResult
from app.ai.summary.llm_provider import LLMPostCallSummaryProvider
from app.ai.summary.provider import PostCallSummaryRequest
from app.domain.complaint_coverage import ComplaintCoverage, ComplaintCoverageStatus
from app.domain.conversation import Conversation
from app.domain.post_call_summary import PostCallSummary
from app.domain.service_estimate import CallServiceEstimate, LabourEstimate, ServiceEstimate
from app.domain.utterance import SpeakerRole, Utterance

CALL_ID = "call-1"

VALID_PAYLOAD = {
    "overall_summary": "Customer reported a turnaround time delay.",
    "complaints": [
        {
            "category": "Turnaround Time",
            "description": "Vehicle was not ready on time.",
            "status": "detected",
            "evidence": "The vehicle was not ready on time.",
            "confidence": 0.85,
        }
    ],
    "unresolved_issues": ["Vehicle was not ready on time."],
    "actions_promised": ["Technician will call back tomorrow."],
    "follow_up_required": True,
    "customer_summary": "Thanks for calling, we'll follow up on the delay.",
}


class FakeLLMClient(LLMClient):
    def __init__(self, response_text: str = "", error: Exception | None = None) -> None:
        self._response_text = response_text
        self._error = error
        self.requests: list[LLMRequest] = []

    def complete(self, request: LLMRequest) -> LLMResponse:
        self.requests.append(request)
        if self._error is not None:
            raise self._error
        return LLMResponse(text=self._response_text)


def _conversation(call_id: str = CALL_ID) -> Conversation:
    conversation = Conversation(call_id=call_id)
    conversation.add_utterance(
        Utterance(
            utterance_id="1",
            transcript="The vehicle was not ready on time.",
            speaker_role=SpeakerRole.CUSTOMER,
            languages=("en",),
            start_time=0.0,
            end_time=4.0,
        )
    )
    return conversation


def _sentiment() -> SentimentResult:
    return SentimentResult(SentimentLabel.NEGATIVE, 0.9, "Customer reported a delay.")


def _service_estimate() -> CallServiceEstimate:
    return CallServiceEstimate(
        currency="INR",
        services=(
            ServiceEstimate(
                service_name="Oil Change",
                currency="INR",
                parts=(),
                labour=LabourEstimate(hours=1.0, hourly_rate=Decimal("500")),
                estimated_duration_hours=1.0,
            ),
        ),
    )


def _request(
    conversation: Conversation | None = None,
    complaint_coverages: tuple = (),
    sentiment: SentimentResult | None = None,
    service_estimate: ServiceEstimate | None = None,
) -> PostCallSummaryRequest:
    conversation = conversation or _conversation()
    return PostCallSummaryRequest(
        call_id=conversation.call_id,
        conversation=conversation,
        complaint_coverages=complaint_coverages,
        sentiment=sentiment or _sentiment(),
        service_estimate=service_estimate,
    )


def _detected(category: str, status=ComplaintCoverageStatus.DETECTED) -> ComplaintCoverage:
    return ComplaintCoverage(category=category, status=status)


def test_generates_summary_from_valid_llm_response():
    provider = LLMPostCallSummaryProvider(FakeLLMClient(json.dumps(VALID_PAYLOAD)))
    request = _request(complaint_coverages=(_detected("Turnaround Time"),))

    summary = provider.generate_summary(request)

    assert isinstance(summary, PostCallSummary)
    assert summary.call_id == request.call_id
    assert summary.languages == ("en",)
    assert summary.sentiment is request.sentiment
    assert summary.overall_summary == VALID_PAYLOAD["overall_summary"]
    assert summary.customer_summary == VALID_PAYLOAD["customer_summary"]
    assert summary.follow_up_required is True
    assert summary.actions_promised == ("Technician will call back tomorrow.",)
    assert len(summary.complaints) == 1
    assert summary.complaints[0].category == "Turnaround Time"
    assert summary.complaints[0].status == ComplaintCoverageStatus.DETECTED
    assert summary.complaints[0].confidence == 0.85
    assert summary.service_estimate is None


def test_preserves_service_estimate_from_request():
    estimate = _service_estimate()
    provider = LLMPostCallSummaryProvider(FakeLLMClient(json.dumps(VALID_PAYLOAD)))

    summary = provider.generate_summary(_request(service_estimate=estimate))

    assert summary is not None
    assert summary.service_estimate is estimate


def test_keeps_the_short_sms_phrases():
    payload = {
        **VALID_PAYLOAD,
        "sms_concern": " Vehicle not ready on time ",
        "sms_next_step": "Call back tomorrow",
    }
    client = FakeLLMClient(json.dumps(payload))

    summary = LLMPostCallSummaryProvider(client).generate_summary(_request())

    assert summary is not None
    assert summary.sms_concern == "Vehicle not ready on time"
    assert summary.sms_next_step == "Call back tomorrow"
    assert '"sms_concern"' in client.requests[0].prompt


def test_short_sms_phrases_are_optional():
    payload = {**VALID_PAYLOAD, "sms_concern": 42}

    summary = LLMPostCallSummaryProvider(FakeLLMClient(json.dumps(payload))).generate_summary(
        _request()
    )

    assert summary is not None
    assert summary.sms_concern == ""
    assert summary.sms_next_step == ""


def test_returns_none_when_llm_returns_invalid_json():
    provider = LLMPostCallSummaryProvider(FakeLLMClient("not json"))

    assert provider.generate_summary(_request()) is None


def test_returns_none_when_response_is_json_but_not_an_object():
    provider = LLMPostCallSummaryProvider(FakeLLMClient(json.dumps(["a", "list"])))

    assert provider.generate_summary(_request()) is None


def test_returns_none_when_required_key_is_missing():
    payload = {key: value for key, value in VALID_PAYLOAD.items() if key != "customer_summary"}
    provider = LLMPostCallSummaryProvider(FakeLLMClient(json.dumps(payload)))

    assert provider.generate_summary(_request()) is None


def test_returns_none_when_complaint_status_is_invalid():
    payload = dict(VALID_PAYLOAD)
    payload["complaints"] = [{**VALID_PAYLOAD["complaints"][0], "status": "not_a_status"}]
    provider = LLMPostCallSummaryProvider(FakeLLMClient(json.dumps(payload)))

    assert provider.generate_summary(_request()) is None


def test_returns_none_when_complaint_category_is_unsupported():
    payload = dict(VALID_PAYLOAD)
    payload["complaints"] = [{**VALID_PAYLOAD["complaints"][0], "category": "Not A Real Category"}]
    provider = LLMPostCallSummaryProvider(FakeLLMClient(json.dumps(payload)))

    assert provider.generate_summary(_request()) is None


def test_returns_none_when_follow_up_required_is_not_boolean():
    payload = dict(VALID_PAYLOAD)
    payload["follow_up_required"] = "yes"
    provider = LLMPostCallSummaryProvider(FakeLLMClient(json.dumps(payload)))

    assert provider.generate_summary(_request()) is None


def test_returns_none_when_unresolved_issues_is_not_a_string_list():
    payload = dict(VALID_PAYLOAD)
    payload["unresolved_issues"] = [1, 2, 3]
    provider = LLMPostCallSummaryProvider(FakeLLMClient(json.dumps(payload)))

    assert provider.generate_summary(_request()) is None


def test_returns_none_when_llm_client_raises():
    provider = LLMPostCallSummaryProvider(FakeLLMClient(error=RuntimeError("boom")))

    assert provider.generate_summary(_request()) is None


def test_handles_empty_complaints_list():
    payload = dict(VALID_PAYLOAD)
    payload["complaints"] = []
    payload["unresolved_issues"] = []
    provider = LLMPostCallSummaryProvider(FakeLLMClient(json.dumps(payload)))

    summary = provider.generate_summary(_request())

    assert summary is not None
    assert summary.complaints == ()
    assert summary.unresolved_issues == ()


def test_prompt_includes_call_id_and_transcript():
    fake_client = FakeLLMClient(json.dumps(VALID_PAYLOAD))
    provider = LLMPostCallSummaryProvider(fake_client)
    request = _request()

    provider.generate_summary(request)

    assert len(fake_client.requests) == 1
    prompt = fake_client.requests[0].prompt
    assert request.call_id in prompt
    assert "not ready on time" in prompt.lower()

# ---- The customer_summary is texted to the customer ----


def test_prompt_says_the_customer_summary_is_a_message_to_the_customer():
    client = FakeLLMClient(json.dumps(VALID_PAYLOAD))
    LLMPostCallSummaryProvider(client).generate_summary(_request())

    prompt = client.requests[0].prompt
    assert "sent to the customer as an SMS or WhatsApp message" in prompt
    assert "Never describe the customer" in prompt


@pytest.mark.parametrize(
    "note",
    [
        "Rohit Kulkarni is dissatisfied due to repeat AC failure and threatens to post negative reviews.",
        "The customer is satisfied with the resolution.",
        "He wants a refund for the last repair.",
        "   ",
    ],
)
def test_a_note_about_the_customer_is_replaced_by_the_standard_message(note):
    from app.ai.summary.llm_provider import SAFE_CUSTOMER_MESSAGE

    payload = {**VALID_PAYLOAD, "customer_summary": note}
    summary = LLMPostCallSummaryProvider(FakeLLMClient(json.dumps(payload))).generate_summary(
        _request()
    )

    assert summary is not None
    assert summary.customer_summary == SAFE_CUSTOMER_MESSAGE


def test_a_message_to_the_customer_is_kept():
    message = "Your brake pad replacement is booked for tomorrow at 10 AM. We will call you before any extra work."
    payload = {**VALID_PAYLOAD, "customer_summary": f"  {message} "}
    summary = LLMPostCallSummaryProvider(FakeLLMClient(json.dumps(payload))).generate_summary(
        _request()
    )

    assert summary is not None
    assert summary.customer_summary == message


def _summary_with(complaints, coverages):
    payload = {**VALID_PAYLOAD, "complaints": complaints}
    return LLMPostCallSummaryProvider(FakeLLMClient(json.dumps(payload))).generate_summary(
        _request(complaint_coverages=coverages)
    )


def _entry(category, description, status="resolved", evidence="said so", confidence=0.8):
    return {
        "category": category,
        "description": description,
        "status": status,
        "evidence": evidence,
        "confidence": confidence,
    }


def test_a_category_listed_twice_becomes_one_complaint():
    summary = _summary_with(
        [
            _entry("Service Quality", "Wiper does not clean.", evidence="wiper", confidence=0.8),
            _entry("Service Quality", "Trunk drops.", evidence="trunk", confidence=0.9),
        ],
        (_detected("Service Quality"),),
    )

    assert summary is not None
    assert len(summary.complaints) == 1
    complaint = summary.complaints[0]
    assert complaint.description == "Wiper does not clean. Trunk drops."
    assert complaint.evidence == "trunk"
    assert complaint.confidence == 0.9


def test_the_status_comes_from_the_complaint_check_not_the_summary():
    summary = _summary_with(
        [_entry("Turnaround Time", "Late delivery.", status="resolved")],
        (_detected("Turnaround Time", ComplaintCoverageStatus.PROBED),),
    )

    assert summary is not None
    assert summary.complaints[0].status == ComplaintCoverageStatus.PROBED


def test_a_category_the_complaint_check_did_not_find_is_left_out():
    summary = _summary_with(
        [
            _entry("Service Quality", "Wiper fault."),
            _entry("Turnaround Time", "Late delivery."),
        ],
        (
            _detected("Turnaround Time"),
            _detected("Cost", ComplaintCoverageStatus.NOT_RAISED),
        ),
    )

    assert summary is not None
    assert [c.category for c in summary.complaints] == ["Turnaround Time"]


def test_no_complaints_found_means_none_in_the_summary():
    summary = _summary_with([_entry("Service Quality", "Wiper fault.")], ())

    assert summary is not None
    assert summary.complaints == ()
