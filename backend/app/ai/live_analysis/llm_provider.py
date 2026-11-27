"""One LLM request for a live call's complaints, sentiment and escalation.

During a call these were three requests, each sending the whole transcript
again. Here the transcript is sent once, followed by each task's own
instructions (built by its provider, so they match its separate request),
and the answer is checked section by section with each provider's own
checks. An answer that cannot be read at all is asked for once more. A
section that is missing or unusable comes back as None, and the caller asks
that provider on its own instead: a bad combined answer costs an extra
request, never a result.
"""

import logging
from dataclasses import dataclass
from typing import Any

from app.ai.complaint.llm_provider import LLMComplaintProvider
from app.ai.complaint.provider import ComplaintDetectionResult
from app.ai.escalation.llm_provider import LLMEscalationProvider
from app.ai.escalation.provider import EscalationContext
from app.ai.llm.client import LLMClient, LLMRequest
from app.ai.llm.json_answer import UnusableAnswer, ask_for_json, decode_json
from app.ai.llm.transcript import CALL_DATA_RULE, call_data, numbered_transcript
from app.ai.sentiment.llm_provider import LLMSentimentProvider
from app.ai.sentiment.provider import SentimentResult
from app.domain.conversation import Conversation
from app.domain.conversation_coverage import ConversationCoverage
from app.domain.escalation import EscalationSignal
from app.domain.runtime_improvement_context import RuntimeImprovementContext

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class LiveAnalysis:
    """Each section, or None when it has to be asked for separately."""

    complaints: list[ComplaintDetectionResult] | None
    sentiment: SentimentResult | None
    # None as well when no LLM escalation detector is configured.
    escalation_signals: tuple[EscalationSignal, ...] | None
    # The answer's "questions" as decoded, for the question provider to
    # check against the complaints this analysis leaves open; None when
    # they were not asked for or the answer has none.
    questions: Any = None


class LLMLiveAnalysisProvider:
    def __init__(
        self,
        llm_client: LLMClient,
        complaints: LLMComplaintProvider,
        sentiment: LLMSentimentProvider,
        escalation: LLMEscalationProvider | None = None,
    ) -> None:
        self._llm_client = llm_client
        self._complaints = complaints
        self._sentiment = sentiment
        self._escalation = escalation

    def analyze(
        self,
        conversation: Conversation,
        complaint_guidance: tuple[RuntimeImprovementContext, ...] = (),
        sentiment_guidance: tuple[RuntimeImprovementContext, ...] = (),
        question_task: str | None = None,
    ) -> LiveAnalysis:
        """question_task: the suggested questions' task (see
        LLMQuestionProvider.ranked_task), to have them written by this
        request too."""
        complaint_task, allowed = self._complaints.task_instructions(complaint_guidance)
        try:
            # An unreadable answer is asked for once more here: one more
            # combined request is cheaper than every part on its own.
            data = ask_for_json(
                self._llm_client,
                self._build_request(
                    conversation, complaint_task, sentiment_guidance, question_task
                ),
                _decode_sections,
                "live_analysis",
            )
        except Exception as exc:
            logger.warning(
                "Combined live analysis failed for call %r (%s); asking each part separately",
                conversation.call_id,
                exc,
            )
            return LiveAnalysis(None, None, None)

        escalation = None
        if self._escalation is not None:
            # The rules (run by the escalation service) use the analysis
            # results; the quote check needs only the conversation.
            context = EscalationContext(
                conversation, ConversationCoverage(call_id=conversation.call_id), None
            )
            escalation = self._escalation.parse_signals(data.get("escalation"), context)
        return LiveAnalysis(
            complaints=self._complaints.parse_items(data.get("complaints"), allowed),
            sentiment=self._sentiment.parse_object(data.get("sentiment"), conversation),
            escalation_signals=escalation,
            questions=None if question_task is None else data.get("questions"),
        )

    def _build_request(
        self,
        conversation: Conversation,
        complaint_task: str,
        sentiment_guidance: tuple[RuntimeImprovementContext, ...],
        question_task: str | None = None,
    ) -> LLMRequest:
        # Numbered: complaints name the lines that raise them, and the
        # sentiment task the lines it rates.
        transcript = numbered_transcript(conversation, voice_hints=self._sentiment.voice_hints)
        keys = '"complaints", "sentiment"'
        escalation_task = ""
        if self._escalation is not None:
            keys += ', "escalation"'
            escalation_task = (
                "TASK 3 - escalation. Flag signs that the call is escalating and needs a "
                "supervisor.\n\n"
                f"{self._escalation.task_instructions()}\n\n"
            )
        questions_task = ""
        if question_task is not None:
            keys += ', "questions"'
            questions_task = (
                "TASK 4 - questions. Suggest questions for the ICR to ask the customer "
                "next, about the complaints you report in TASK 1. You only suggest; the "
                "ICR decides whether to ask them.\n\n"
                f"{question_task}\n\n"
            )
        prompt = (
            "You analyse a transcript of a live automotive service call between an ICR "
            "(customer service representative) and a customer. The conversation may be "
            "in Tamil, Telugu, Kannada, Malayalam, English or a mix. Do each task below "
            "on the same conversation, following that task's own rules.\n\n"
            f"{CALL_DATA_RULE}\n"
            f"Conversation:\n{call_data(transcript)}\n\n"
            "TASK 1 - complaints. Identify the complaints the customer has raised.\n\n"
            f"{complaint_task}\n\n"
            "TASK 2 - sentiment. Determine the overall sentiment of the conversation.\n\n"
            f"{self._sentiment.task_instructions(sentiment_guidance, conversation)}\n\n"
            f"{escalation_task}"
            f"{questions_task}"
            f"Respond with ONLY one JSON object with the keys {keys} (each answer in the "
            "shape given in its task) and nothing else (no markdown, no commentary). "
            "Every confidence must be a number between 0.0 and 1.0, not text."
        )
        return LLMRequest(prompt=prompt)


_SECTIONS = ("complaints", "sentiment", "escalation", "questions")


def _decode_sections(text: Any) -> dict:
    data = decode_json(text)
    if not isinstance(data, dict):
        raise UnusableAnswer("the answer is not a JSON object")
    if not any(section in data for section in _SECTIONS):
        raise UnusableAnswer("the answer has none of the sections asked for")
    return data
