"""The final analysis of a call has the last word on its complaints."""

import json
from types import SimpleNamespace

import pytest

from app.ai.complaint.llm_provider import LLMComplaintProvider
from app.ai.complaint.provider import (
    CheckedDetections,
    ComplaintDetectionResult,
    line_categories,
)
from app.ai.llm.client import LLMClient, LLMRequest, LLMResponse
from app.ai.llm.transcript import MAX_PROMPT_TRANSCRIPT_CHARS, fits_whole, numbered_transcript
from app.domain.complaint_coverage import ComplaintCoverageStatus as C
from app.domain.complaint_lifecycle import ComplaintLifecycleStatus as S
from app.domain.complaint_lifecycle_repository import InMemoryComplaintLifecycleRepository
from app.domain.conversation_coverage import ConversationCoverage
from app.domain.utterance import SpeakerRole, Utterance
from app.services.complaint_analysis_service import agreed, settle_coverage, would_settle
from app.services.complaint_lifecycle_service import ComplaintLifecycleService, complaint_id_for
from app.services.post_call_processor import PostCallProcessor

CALL = "CALL-1"
ALL = ("Cost", "Service Quality", "Turnaround Time")


def found(category, probed=False, covered=False):
    return ComplaintDetectionResult(category, 0.9, "evidence", probed, covered)


def coverage(**statuses):
    result = ConversationCoverage(call_id=CALL)
    for name, status in statuses.items():
        complaint = result.add(name.replace("_", " "))
        complaint.correct_to(status)
    return result


def status_of(cov):
    return {c.category: c.status for c in cov.complaints}


def test_a_complaint_the_final_check_rejects_is_removed():
    cov = coverage(Cost=C.DETECTED, Service_Quality=C.PROBED)
    removed = settle_coverage(cov, CheckedDetections([found("Cost")], ALL))
    assert removed == ("Service Quality",)
    assert status_of(cov) == {"Cost": C.DETECTED}


@pytest.mark.parametrize("detections", [[], CheckedDetections([], ())])
def test_an_answer_that_checked_nothing_removes_nothing(detections):
    cov = coverage(Cost=C.PROBED)
    assert settle_coverage(cov, detections) == ()
    assert status_of(cov) == {"Cost": C.PROBED}


def test_a_category_that_was_not_checked_stays():
    cov = coverage(Retired=C.DETECTED)
    assert settle_coverage(cov, CheckedDetections([], ALL)) == ()
    assert status_of(cov) == {"Retired": C.DETECTED}


def test_a_complaint_a_person_acted_on_stays_as_it_is():
    cov = coverage(Cost=C.PROBED)
    assert settle_coverage(cov, CheckedDetections([], ALL), frozenset({"Cost"})) == ()
    assert status_of(cov) == {"Cost": C.PROBED}


@pytest.mark.parametrize(
    ("before", "probed", "covered", "after"),
    [
        (C.PROBED, False, False, C.DETECTED),
        (C.COVERED, True, False, C.PROBED),
        (C.COVERED, False, False, C.DETECTED),
        (C.PROBED, True, False, C.PROBED),
        (C.COVERED, True, True, C.COVERED),
        (C.RESOLVED, False, False, C.RESOLVED),
    ],
)
def test_the_final_check_decides_what_was_done(before, probed, covered, after):
    cov = coverage(Cost=before)
    settle_coverage(cov, CheckedDetections([found("Cost", probed, covered)], ALL))
    assert status_of(cov) == {"Cost": after}


# ---- The provider says what it checked ----


class FakeLLM(LLMClient):
    def __init__(self, *answers):
        self.answers = list(answers)
        self.prompt = ""

    def complete(self, request: LLMRequest) -> LLMResponse:
        self.prompt = request.prompt
        return LLMResponse(text=self.answers.pop(0))


def conversation(*texts):
    return SimpleNamespace(
        utterances=tuple(
            Utterance(
                utterance_id=str(i),
                transcript=text,
                speaker_role=SpeakerRole.CUSTOMER,
                languages=("en",),
                start_time=float(i),
                end_time=float(i) + 1,
            )
            for i, text in enumerate(texts)
        )
    )


def item(category="Cost", **changes):
    return {"category": category, "confidence": 0.9, "evidence": "x", **changes}


def detect(*answers, call=None):
    return LLMComplaintProvider(FakeLLM(*answers)).detect(call or conversation("The bill was high."))


def test_a_complete_answer_checks_every_category():
    for answer in ("[]", json.dumps([item()])):
        assert {"Cost", "Service Quality"} <= detect(answer).checked


@pytest.mark.parametrize(
    "items",
    [
        [item(), item("Service Quality", confidence="high")],
        [item(), item("No Such Category")],
        [item(), "oops"],
    ],
)
def test_an_answer_that_lost_an_item_checks_nothing(items):
    result = detect(json.dumps(items))
    assert [d.category for d in result] == ["Cost"]
    assert result.checked == frozenset()


@pytest.mark.parametrize("kind", ["repair_request", "Repair Request", "repair-request", "repair"])
def test_a_repair_request_is_not_a_complaint_and_still_checks_everything(kind):
    result = detect(json.dumps([item("Service Quality", kind=kind), item(kind="complaint")]))
    assert [d.category for d in result] == ["Cost"]
    # Left out on purpose: the answer still decided on every category, so
    # the final check can remove a live complaint that was only a repair.
    assert "Service Quality" in result.checked


def test_an_answer_of_only_repair_requests_finds_no_complaint():
    result = detect(json.dumps([item("Service Quality", kind="repair_request")]))
    assert list(result) == []
    assert "Service Quality" in result.checked


@pytest.mark.parametrize("kind", [None, "", "complaint", "something else", 3])
def test_an_item_without_a_repair_kind_stays_a_complaint(kind):
    changes = {} if kind is None else {"kind": kind}
    result = detect(json.dumps([item(**changes)]))
    assert [d.category for d in result] == ["Cost"]


@pytest.mark.parametrize("category", ["Turnaround Time", "Cost", "Staff Behaviour"])
def test_a_service_centre_category_is_never_a_repair_request(category):
    result = detect(json.dumps([item(category, kind="repair_request")]))
    assert [d.category for d in result] == [category]


def test_an_answer_stuck_repeating_one_category_is_asked_for_again():
    stuck = json.dumps([item("Service Quality", kind="repair_request")] * 4)
    result = detect(stuck, json.dumps([item("Turnaround Time")]))
    assert [d.category for d in result] == ["Turnaround Time"]


def test_a_category_named_up_to_three_times_is_still_read():
    result = detect(json.dumps([item()] * 3))
    assert [d.category for d in result] == ["Cost"]


def test_the_combined_live_analysis_leaves_repair_requests_out_too():
    provider = LLMComplaintProvider(FakeLLM())
    instructions, allowed = provider.task_instructions()
    assert '"kind": "<complaint or repair_request>"' in instructions
    parsed = provider.parse_items([item("Service Quality", kind="repair_request"), item()], allowed)
    assert [d.category for d in parsed] == ["Cost"]


def test_an_unusable_answer_checks_nothing():
    assert not getattr(detect("nonsense", "nonsense"), "checked", ())


def test_a_call_too_long_to_send_whole_checks_nothing():
    call = conversation(*["word " * 1000] * 10)
    assert detect("[]", call=call).checked == frozenset()


@pytest.mark.parametrize("extra", [0, 1])
def test_fits_whole_matches_what_is_sent(extra):
    prefix = len("[1] CUSTOMER: ")
    call = conversation("x" * (MAX_PROMPT_TRANSCRIPT_CHARS - prefix + extra))
    assert fits_whole(call) is (extra == 0)
    assert ("left out" in numbered_transcript(call)) is (extra == 1)


def test_the_prompt_tells_a_repair_request_from_a_complaint():
    llm = FakeLLM("[]")
    LLMComplaintProvider(llm).detect(conversation("My wiper does not work."))
    assert '"repair_request": a fault in the vehicle' in llm.prompt
    assert '"kind": "<complaint or repair_request>"' in llm.prompt
    assert "handled well" in llm.prompt
    assert "answer is in the same line" in llm.prompt


def test_a_checked_answer_without_complaints_clears_the_lines():
    call = conversation("a", "b")
    cleared = line_categories(call, CheckedDetections([], ALL))
    assert [line.categories for line in cleared] == [(), ()]
    assert line_categories(call, CheckedDetections([], ())) is None
    assert line_categories(call, []) is None


# ---- The tracked complaints follow ----


def lifecycle(cov):
    service = ComplaintLifecycleService(InMemoryComplaintLifecycleRepository(), clock=lambda: 5.0)
    service.sync_from_coverage(cov)
    return service


def test_tracked_complaints_are_removed_and_corrected():
    cov = coverage(Cost=C.PROBED, Service_Quality=C.DETECTED)
    service = lifecycle(cov)
    removed = settle_coverage(cov, CheckedDetections([found("Cost")], ALL))
    service.settle(cov, removed)
    (view,) = service.list_for_call(CALL)
    assert (view.record.category, view.record.status) == ("Cost", S.DETECTED)
    assert view.events[-1].status is S.DETECTED
    assert "corrected" in view.events[-1].note


def test_a_complaint_someone_closed_is_never_removed():
    cov = coverage(Cost=C.DETECTED)
    service = lifecycle(cov)
    service.apply_action(complaint_id_for(CALL, "Cost"), S.RESOLVED, actor="supervisor")
    assert service.worked_by_people(CALL) == {"Cost"}
    service.settle(ConversationCoverage(call_id=CALL), ["Cost"])
    assert [v.record.status for v in service.list_for_call(CALL)] == [S.RESOLVED]


class SecondOpinion:
    def __init__(self, answer):
        self.answer = answer
        self.asked = 0

    def detect_complaints_again(self, conversation):
        self.asked += 1
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


def processor(service, accepted=lambda c: frozenset(), second=None):
    made = object.__new__(PostCallProcessor)
    made._complaint_lifecycle_service = service
    made._accepted_question_categories = accepted
    made._analysis_service = SecondOpinion(CheckedDetections([], ALL) if second is None else second)
    return made


def boom(call_id):
    raise RuntimeError("database down")


@pytest.mark.parametrize(
    ("accepted", "left"),
    [(lambda c: frozenset(), []), (lambda c: frozenset({"Cost"}), ["Cost"]), (boom, ["Cost"])],
)
def test_the_processor_settles_unless_the_executive_acted(accepted, left):
    cov = coverage(Cost=C.DETECTED)
    service = lifecycle(cov)
    analysis = SimpleNamespace(coverage=cov, detections=CheckedDetections([], ALL))
    processor(service, accepted)._settle_complaints(None, analysis)
    assert [c.category for c in cov.complaints] == left
    assert [v.record.category for v in service.list_for_call(CALL)] == left


@pytest.mark.parametrize(
    "second",
    [
        CheckedDetections([found("Cost")], ALL),
        CheckedDetections([], ()),
        RuntimeError("rate limited"),
    ],
)
def test_nothing_is_removed_unless_a_second_answer_agrees(second):
    cov = coverage(Cost=C.DETECTED)
    service = lifecycle(cov)
    analysis = SimpleNamespace(coverage=cov, detections=CheckedDetections([], ALL))
    processor(service, second=second)._settle_complaints(None, analysis)
    assert status_of(cov) == {"Cost": C.DETECTED}
    assert len(service.list_for_call(CALL)) == 1


def test_no_second_answer_is_asked_for_when_nothing_would_change():
    cov = coverage(Cost=C.DETECTED)
    made = processor(lifecycle(cov))
    analysis = SimpleNamespace(coverage=cov, detections=CheckedDetections([found("Cost")], ALL))
    made._settle_complaints(None, analysis)
    assert made._analysis_service.asked == 0


def test_two_answers_count_the_most_either_says():
    both = agreed(
        CheckedDetections([found("Cost")], ALL),
        CheckedDetections([found("Cost", probed=True)], ("Cost",)),
    )
    assert [(d.category, d.probed) for d in both] == [("Cost", True)]
    assert both.checked == {"Cost"}


def test_would_settle_changes_nothing_itself():
    cov = coverage(Cost=C.PROBED)
    assert would_settle(cov, CheckedDetections([], ALL))
    assert status_of(cov) == {"Cost": C.PROBED}


# ---- An unknown category is asked about once more (L2) ----


def test_an_unknown_category_is_asked_for_again_and_a_complete_answer_checks_all():
    llm = FakeLLM(json.dumps([item(), item("No Such Category")]), json.dumps([item()]))
    result = LLMComplaintProvider(llm).detect(conversation("The bill was high."))
    assert [d.category for d in result] == ["Cost"]
    assert "Service Quality" in result.checked
    assert "not in the list above" in llm.prompt


@pytest.mark.parametrize(
    "second",
    [json.dumps([item(), item("Still Unknown")]), "nonsense"],
    ids=["unknown-again", "unusable"],
)
def test_the_first_answer_stands_unchecked_when_asking_again_does_not_help(second):
    result = detect(json.dumps([item(), item("No Such Category")]), second, second)
    assert [d.category for d in result] == ["Cost"]
    assert result.checked == frozenset()


def test_a_failing_second_request_keeps_the_first_answer():
    # FakeLLM has no second answer: the request fails.
    result = detect(json.dumps([item(), item("No Such Category")]))
    assert [d.category for d in result] == ["Cost"]
    assert result.checked == frozenset()


# ---- A long finished call is checked in parts (L7) ----


def finished(*texts):
    from app.domain.conversation import ConversationStatus

    call = conversation(*texts)
    call.status = ConversationStatus.COMPLETED
    call.call_id = "CALL-LONG"
    return call


def test_a_long_finished_call_is_checked_part_by_part_and_merged():
    lines = [f"line {n} " + "word " * 400 for n in range(30)]
    call = finished(*lines)
    assert not fits_whole(call)
    from app.ai.llm.transcript import transcript_parts

    parts = transcript_parts(call)
    answers = [json.dumps([item("Cost", lines=[1])])] + ["[]"] * (len(parts) - 2)
    answers.append(json.dumps([item("Turnaround Time", lines=[30], probed=True)]))
    llm = FakeLLM(*answers)

    result = LLMComplaintProvider(llm).detect(call)

    assert sorted(d.category for d in result) == ["Cost", "Turnaround Time"]
    assert "Service Quality" in result.checked
    assert llm.answers == []
    assert f"part {len(parts)} of {len(parts)}" in llm.prompt
    assert "[30] CUSTOMER: line 29" in llm.prompt


def test_a_part_that_cannot_be_read_leaves_the_long_call_unchecked():
    call = finished(*[f"line {n} " + "word " * 400 for n in range(30)])
    from app.ai.llm.transcript import transcript_parts

    count = len(transcript_parts(call))
    answers = [json.dumps([item()]), "nonsense", "nonsense"] + ["[]"] * (count - 2)
    result = LLMComplaintProvider(FakeLLM(*answers)).detect(call)
    assert [d.category for d in result] == ["Cost"]
    assert result.checked == frozenset()


def test_transcript_parts_overlap_keep_numbers_and_cover_every_line():
    from app.ai.llm.transcript import transcript_parts

    call = conversation(*[f"line {n} " + "word " * 400 for n in range(30)])
    parts = transcript_parts(call)
    assert len(parts) > 1
    assert all(len(p) <= MAX_PROMPT_TRANSCRIPT_CHARS for p in parts)
    seen = {line.split("]")[0] for p in parts for line in p.splitlines()}
    assert seen == {f"[{n}" for n in range(1, 31)}
    first_lines = [p.splitlines() for p in parts]
    assert first_lines[0][-1] in first_lines[1]


def test_a_short_call_is_one_part():
    from app.ai.llm.transcript import transcript_parts

    assert transcript_parts(conversation("hello", "hi")) == ["[1] CUSTOMER: hello\n[2] CUSTOMER: hi"]


# ---- Lines keep their tags from both answers (L1) ----


def test_two_answers_keep_the_lines_either_names():
    both = agreed(
        CheckedDetections([found("Cost")], ALL),
        CheckedDetections(
            [ComplaintDetectionResult("Cost", 0.9, "x", lines=(2,)),
             ComplaintDetectionResult("Hygiene", 0.9, "x", lines=(3,))],
            ALL,
        ),
    )
    assert {d.category: d.lines for d in both} == {"Cost": (2,), "Hygiene": (3,)}


def test_settling_returns_the_merged_answers_for_tagging_lines():
    # The first answer drops Turnaround Time; the second keeps it, naming line 1.
    cov = coverage(**{"Cost": C.DETECTED, "Turnaround Time": C.DETECTED})
    second = CheckedDetections(
        [ComplaintDetectionResult("Turnaround Time", 0.9, "x", lines=(1,))], ALL
    )
    analysis = SimpleNamespace(
        coverage=cov,
        detections=CheckedDetections([found("Cost")], ALL),
    )
    merged = processor(lifecycle(cov), second=second)._settle_complaints(None, analysis)
    assert {d.category for d in merged} == {"Cost", "Turnaround Time"}
    assert {d.category: d.lines for d in merged}["Turnaround Time"] == (1,)
    assert set(status_of(cov)) == {"Cost", "Turnaround Time"}
