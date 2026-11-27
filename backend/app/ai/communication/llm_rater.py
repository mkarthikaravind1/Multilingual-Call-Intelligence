"""Asks an LLM how the executive spoke on a call: politeness, clarity and
empathy, each Good, Moderate or Bad, an overall grade and one line why.

Only the executive's way of speaking is judged, not the customer's mood or
whether the complaint was settled (the quality audit covers what the
executive did). The transcript may be in any language the call used.
"""

import logging
import time
from collections.abc import Callable
from typing import Any

from app.ai.llm.transcript import CALL_DATA_RULE, call_data
from app.ai.llm.client import LLMClient, LLMRequest
from app.ai.llm.json_answer import UnusableAnswer, ask_for_json, decode_json
from app.domain.communication_rating import CommunicationRating, Grade
from app.domain.conversation import Conversation
from app.domain.utterance import SpeakerRole

logger = logging.getLogger(__name__)

TASK = "communication_rating"
_ASPECTS = ("overall", "politeness", "clarity", "empathy")
# A transcript longer than this loses its middle, so a long call stays
# inside the model's limits; the start and end of the call are kept.
MAX_TRANSCRIPT_CHARS = 12_000
MAX_REASON_CHARS = 300
_SPEAKERS = {
    SpeakerRole.ICR: "EXECUTIVE",
    SpeakerRole.CUSTOMER: "CUSTOMER",
    SpeakerRole.UNKNOWN: "UNKNOWN",
}


class CommunicationRater:
    def __init__(
        self,
        llm_client: LLMClient,
        model: str = "",
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._llm_client = llm_client
        # Recorded with each rating, so a change of model can be seen.
        self._model = model
        self._clock = clock

    def rate(self, conversation: Conversation) -> CommunicationRating | None:
        """The rating; None when the call has no executive lines or the
        model's answer could not be used. A failing request (a rate limit,
        the network) raises."""
        if not any(u.speaker_role == SpeakerRole.ICR for u in conversation.utterances):
            logger.info(
                "Call %r has no executive lines; its communication is not rated",
                conversation.call_id,
            )
            return None
        request = LLMRequest(prompt=build_prompt(conversation), task=TASK)
        try:
            grades, reason = ask_for_json(self._llm_client, request, parse_answer, TASK)
        except UnusableAnswer:
            return None
        return CommunicationRating(
            call_id=conversation.call_id,
            overall=grades["overall"],
            politeness=grades["politeness"],
            clarity=grades["clarity"],
            empathy=grades["empathy"],
            reason=reason,
            rated_at=self._clock(),
            model=self._model,
        )


def transcript_text(conversation: Conversation) -> str:
    lines = [
        f"[{_SPEAKERS.get(u.speaker_role, 'UNKNOWN')}] {u.transcript.strip()}"
        for u in conversation.utterances
    ]
    text = "\n".join(lines)
    if len(text) <= MAX_TRANSCRIPT_CHARS:
        return text
    half = MAX_TRANSCRIPT_CHARS // 2
    return f"{text[:half]}\n[... middle of the call left out ...]\n{text[-half:]}"


def build_prompt(conversation: Conversation) -> str:
    return (
        "You are a quality auditor at a vehicle service centre's call centre. Rate how "
        "the EXECUTIVE (the service centre's staff member) communicated on this call. "
        "The transcript may be in English, an Indian language, or a mix; it comes from "
        "speech recognition, so ignore spelling and recognition errors.\n\n"
        "Judge only the executive's way of speaking, never the customer's mood:\n"
        "- politeness: greeting, courteous words, respectful tone, no rudeness or "
        "interrupting.\n"
        "- clarity: clear, correct information and next steps the customer can follow.\n"
        "- empathy: acknowledges the customer's problem and feelings, reassures them.\n"
        "Grades: \"good\", \"moderate\" or \"bad\". \"overall\" is your grade for the "
        "executive's communication as a whole. When the executive says very little, "
        "grade what there is and say so in the reason.\n\n"
        f"{CALL_DATA_RULE}\n"
        "Transcript:\n"
        f"{call_data(transcript_text(conversation))}\n\n"
        "Respond with ONLY a JSON object (no markdown, no commentary):\n"
        '{"overall": "...", "politeness": "...", "clarity": "...", "empathy": "...", '
        '"reason": "one sentence in English, at most 30 words, on what decided the grades"}'
    )


def parse_answer(text: Any) -> tuple[dict[str, Grade], str]:
    payload = decode_json(text)
    if not isinstance(payload, dict):
        raise UnusableAnswer("answer is not a JSON object")
    grades: dict[str, Grade] = {}
    for aspect in _ASPECTS:
        value = payload.get(aspect)
        try:
            grades[aspect] = Grade(str(value).strip().lower())
        except ValueError:
            raise UnusableAnswer(f"{aspect!r} is not good, moderate or bad: {value!r}") from None
    reason = payload.get("reason")
    reason = reason.strip() if isinstance(reason, str) else ""
    return grades, reason[:MAX_REASON_CHARS]
