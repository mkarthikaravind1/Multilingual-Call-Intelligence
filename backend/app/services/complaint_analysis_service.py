import copy
import dataclasses
import time
from collections.abc import Callable

from app.ai.complaint.provider import (
    CheckedDetections,
    ComplaintDetectionProvider,
    ComplaintDetectionResult,
)
from app.domain.complaint_coverage import ComplaintCoverageStatus
from app.domain.conversation import Conversation
from app.domain.conversation_coverage import ConversationCoverage
from app.services.runtime_improvement_service import ComponentLearning

NO_COMPLAINTS_OUTPUT = "No complaints"

_IN_CALL_ORDER = (
    ComplaintCoverageStatus.DETECTED,
    ComplaintCoverageStatus.PROBED,
    ComplaintCoverageStatus.COVERED,
)


def would_settle(
    coverage: ConversationCoverage, detections: list, keep: frozenset[str] = frozenset()
) -> bool:
    """Whether settle_coverage() would change anything."""
    tried = copy.deepcopy(coverage)
    settle_coverage(tried, detections, keep)
    return tried != coverage


def agreed(first: list, second: list) -> CheckedDetections:
    """Two final answers as one: a complaint either found, with the most
    either says was done about it, and only what both checked. One answer
    now and then misses a real complaint; two rarely miss the same one."""
    merged: dict[str, ComplaintDetectionResult] = {}
    for detection in [*first, *second]:
        known = merged.get(detection.category)
        merged[detection.category] = (
            detection
            if known is None
            else dataclasses.replace(
                known,
                probed=known.probed or detection.probed,
                covered=known.covered or detection.covered,
                # The lines either answer names, so a line keeps its tag
                # when only the second answer pointed at it.
                lines=tuple(dict.fromkeys((*known.lines, *detection.lines))),
            )
        )
    checked = getattr(first, "checked", frozenset()) & getattr(second, "checked", frozenset())
    return CheckedDetections(merged.values(), checked)


def settle_coverage(
    coverage: ConversationCoverage,
    detections: list,
    keep: frozenset[str] = frozenset(),
) -> tuple[str, ...]:
    """The final analysis has the last word. A complaint it checked and did
    not find (a live analysis did, on part of the call) is removed, and one
    it found is set back to what it says was done about it. Nothing changes
    for categories it did not check, nor for those in `keep` (a person acted
    on them). Returns the categories removed."""
    checked = getattr(detections, "checked", frozenset()) - keep
    found = {d.category: d for d in detections}
    removed = []
    for complaint in coverage.complaints:
        if complaint.category not in checked or complaint.status not in _IN_CALL_ORDER:
            continue
        detection = found.get(complaint.category)
        if detection is None:
            coverage.remove(complaint.category)
            removed.append(complaint.category)
            continue
        said = (
            ComplaintCoverageStatus.COVERED
            if detection.covered
            else ComplaintCoverageStatus.PROBED
            if detection.probed
            else ComplaintCoverageStatus.DETECTED
        )
        if _IN_CALL_ORDER.index(said) < _IN_CALL_ORDER.index(complaint.status):
            complaint.correct_to(said)
    return tuple(removed)


class ComplaintAnalysisService:
    def __init__(
        self,
        provider: ComplaintDetectionProvider,
        learning: ComponentLearning | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._provider = provider
        self._learning = learning
        self._clock = clock

    def analyze(
        self, conversation: Conversation, coverage: ConversationCoverage
    ) -> ConversationCoverage:
        return self.analyze_with_detections(conversation, coverage)[0]

    def analyze_with_detections(
        self, conversation: Conversation, coverage: ConversationCoverage
    ) -> tuple[ConversationCoverage, list]:
        """analyze(), also returning what the provider detected (which
        says more than the coverage keeps, e.g. the lines behind each
        complaint)."""
        if conversation.call_id != coverage.call_id:
            raise ValueError(
                f"Coverage for call {coverage.call_id!r} cannot be updated from "
                f"conversation {conversation.call_id!r}."
            )

        contexts = self.guidance()
        # Approved guidance is passed only when there is some, so providers
        # written against the one-argument form keep working unchanged.
        detections = (
            self._provider.detect(conversation, contexts)
            if contexts
            else self._provider.detect(conversation)
        )
        return self.apply(conversation, coverage, detections, contexts), detections

    def detect_again(self, conversation: Conversation) -> list:
        """A second opinion on the call; nothing is recorded."""
        contexts = self.guidance()
        return (
            self._provider.detect(conversation, contexts)
            if contexts
            else self._provider.detect(conversation)
        )

    def guidance(self) -> tuple:
        """The approved learning guidance for complaint detection."""
        return self._learning.contexts() if self._learning is not None else ()

    def apply(
        self,
        conversation: Conversation,
        coverage: ConversationCoverage,
        detections: list,
        contexts: tuple = (),
    ) -> ConversationCoverage:
        """Record detections made with `contexts` (here or in a combined
        live-analysis request) on the call's coverage."""
        for detection in detections:
            complaint = coverage.get_or_add(detection.category)
            # detect() is only valid from NOT_RAISED; any other status means the
            # complaint has already progressed and must be left as it is.
            if complaint.status is ComplaintCoverageStatus.NOT_RAISED:
                complaint.detect()
                complaint.detected_at = self._clock()
            confidence = getattr(detection, "confidence", None)
            if isinstance(confidence, (int, float)) and not isinstance(confidence, bool):
                complaint.confidence = float(confidence)
            # Once the ICR has asked about it, it stays probed; once the ICR
            # has also said what will be done, it stays covered. Covered
            # implies probed, so a covered detection walks through both.
            covered = getattr(detection, "covered", False)
            if (
                (getattr(detection, "probed", False) or covered)
                and complaint.status is ComplaintCoverageStatus.DETECTED
            ):
                complaint.probe()
            if covered and complaint.status is ComplaintCoverageStatus.PROBED:
                complaint.cover()

        if self._learning is not None:
            self._learning.record_usage(
                conversation.call_id,
                contexts,
                ", ".join(sorted(d.category for d in detections)) or NO_COMPLAINTS_OUTPUT,
            )
        return coverage
