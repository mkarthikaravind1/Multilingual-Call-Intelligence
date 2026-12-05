from dataclasses import dataclass, field
from typing import Any

from app.ai.complaint.provider import UtteranceCategories, line_categories
from app.ai.live_analysis.llm_provider import LLMLiveAnalysisProvider
from app.ai.sentiment.provider import SentimentResult
from app.domain.conversation import Conversation
from app.domain.conversation_coverage import ConversationCoverage
from app.domain.escalation import EscalationSignal
from app.services.complaint_analysis_service import ComplaintAnalysisService
from app.services.sentiment_analysis_service import SentimentAnalysisService


@dataclass(frozen=True)
class ConversationAnalysisResult:
    coverage: ConversationCoverage
    sentiment: SentimentResult
    # The LLM's escalation signals when a combined live-analysis request
    # found them; None: the escalation detector asks on its own.
    escalation_signals: tuple[EscalationSignal, ...] | None = None
    # The complaint categories each line raises; None when the complaint
    # detection did not say (the lines keep what they have).
    line_categories: tuple[UtteranceCategories, ...] | None = None
    # The suggested questions a combined live-analysis request wrote, as
    # decoded from its answer (see NextQuestionService.drafted_questions);
    # None when it wrote none, and they are asked for on their own.
    question_answer: Any = None
    # What complaint detection found, for settling the final coverage (see
    # settle_coverage); empty for a combined live analysis.
    detections: list = field(default_factory=list)


class ConversationAnalysisService:
    def __init__(
        self,
        complaint_service: ComplaintAnalysisService,
        sentiment_service: SentimentAnalysisService,
        live_analyzer: LLMLiveAnalysisProvider | None = None,
    ) -> None:
        self._complaint_service = complaint_service
        self._sentiment_service = sentiment_service
        # LIVE_ANALYSIS_MODE=combined: one request during a call (None:
        # separate requests). A call's final analysis is always separate.
        self._live_analyzer = live_analyzer

    def analyze(
        self,
        conversation: Conversation,
        coverage: ConversationCoverage,
        *,
        live: bool = False,
        question_task: str | None = None,
    ) -> ConversationAnalysisResult:
        """question_task: the suggested questions' task, for a combined
        live request to write them too (ignored when the analysis is made
        with separate requests)."""
        if conversation.call_id != coverage.call_id:
            raise ValueError(
                "conversation.call_id must match coverage.call_id."
            )
        if live and self._live_analyzer is not None and conversation.utterances:
            return self._analyze_together(conversation, coverage, question_task)

        updated_coverage, detections = self._complaint_service.analyze_with_detections(
            conversation,
            coverage,
        )

        sentiment = self._sentiment_service.analyze(conversation)

        return ConversationAnalysisResult(
            coverage=updated_coverage,
            sentiment=sentiment,
            line_categories=line_categories(conversation, detections),
            detections=detections,
        )

    def detect_complaints_again(self, conversation: Conversation) -> list:
        """A second opinion on the call's complaints; nothing is recorded."""
        return self._complaint_service.detect_again(conversation)

    def _analyze_together(
        self,
        conversation: Conversation,
        coverage: ConversationCoverage,
        question_task: str | None = None,
    ) -> ConversationAnalysisResult:
        complaint_guidance = self._complaint_service.guidance()
        sentiment_guidance = self._sentiment_service.guidance()
        together = (
            self._live_analyzer.analyze(conversation, complaint_guidance, sentiment_guidance)
            if question_task is None
            else self._live_analyzer.analyze(
                conversation, complaint_guidance, sentiment_guidance, question_task
            )
        )
        # A section the combined answer lacks is asked for on its own.
        if together.complaints is None:
            updated_coverage, detections = self._complaint_service.analyze_with_detections(
                conversation, coverage
            )
        else:
            detections = together.complaints
            updated_coverage = self._complaint_service.apply(
                conversation, coverage, detections, complaint_guidance
            )
        sentiment = (
            self._sentiment_service.analyze(conversation)
            if together.sentiment is None
            else self._sentiment_service.accept(
                conversation, together.sentiment, sentiment_guidance
            )
        )
        return ConversationAnalysisResult(
            coverage=updated_coverage,
            sentiment=sentiment,
            escalation_signals=together.escalation_signals,
            line_categories=line_categories(conversation, detections),
            # Questions written against complaints the answer got wrong
            # would be wrong too: they are asked for again with the rest.
            question_answer=None if together.complaints is None else together.questions,
        )