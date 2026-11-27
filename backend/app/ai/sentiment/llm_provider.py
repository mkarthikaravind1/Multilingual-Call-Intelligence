import logging
from typing import Any

from app.ai.learning_guidance import format_learning_guidance
from app.ai.llm.client import LLMClient, LLMRequest
from app.ai.llm.json_answer import UnusableAnswer, ask_for_json, decode_json
from app.ai.llm.transcript import (
    CALL_DATA_RULE,
    call_data,
    fit_lines,
    numbered_transcript,
    voice_tag,
)
from app.ai.sentiment.provider import (
    SentimentAnalysisProvider,
    SentimentLabel,
    SentimentResult,
    UtteranceSentiment,
)
from app.domain.conversation import Conversation
from app.domain.utterance import SpeakerRole, Utterance
from app.domain.runtime_improvement_context import RuntimeImprovementContext
from app.domain.voice_tone import VoiceCue
from app.observability.metrics import VOICE_SENTIMENT_ADJUSTMENTS

logger = logging.getLogger(__name__)

_REQUIRED_FIELDS = ("label", "confidence", "evidence")

_NO_CONTENT_EVIDENCE = "No conversation content is available to determine sentiment."
_UNDETERMINED_EVIDENCE = "Sentiment could not be determined from the model response."

_GUARDRAILS = (
    "Analyse only the conversation provided; do not invent facts.",
    "Determine the customer's overall sentiment across the whole conversation.",
    "Do not let a single positive or negative sentence decide the label when the "
    "complete conversation suggests otherwise.",
    "Use exactly one label: POSITIVE, NEUTRAL, NEGATIVE, FRUSTRATED or ESCALATING.",
    "NEGATIVE: the customer is unhappy or dissatisfied. FRUSTRATED: the customer is "
    "annoyed or fed up (repeating themselves, losing patience). ESCALATING: the "
    "customer's anger is rising (threats, demands for a manager or a refund, legal or "
    "public complaints, refusing to go on). Choose the strongest that clearly applies.",
    "evidence must be one concise sentence explaining the sentiment using only "
    "information present in the conversation; it must not contain invented information.",
)

# With voice hints: what the tag on a line means.
_VOICE_RULE = (
    'A line ending in "[voice: raised]" or "[voice: agitated]" is one where the '
    "customer's voice was measured as higher or louder (or faster) than their own "
    "usual in this call. Use it only as a hint: the words decide the tone, and a "
    "raised voice alone does not make a line negative."
)

_LABELS = "POSITIVE | NEUTRAL | NEGATIVE | FRUSTRATED | ESCALATING"
_RESPONSE_SHAPE = (
    f'{{"label": "<{_LABELS}>", '
    '"confidence": <number between 0.0 and 1.0>, '
    '"evidence": "<short evidence from the conversation>"}'
)
# With lines to rate, the same object carries their tones too.
_LINES_SHAPE = (
    f'"lines": [{{"line": <line number>, "label": "<{_LABELS}>", '
    '"confidence": <number between 0.0 and 1.0>}, ...]'
)
# Lines rated in one request; a longer backlog (a whole call rated after
# it ended) keeps its most recent ones.
MAX_LINES_PER_REQUEST = 40
# The ICR's lines are not rated: the tone that matters is the customer's.
_RATED_ROLES = frozenset({SpeakerRole.CUSTOMER, SpeakerRole.UNKNOWN})


def lines_to_rate(conversation: Conversation) -> dict[int, Utterance]:
    """The customer's lines that have no tone yet, by their number in the
    conversation (1 is its first line)."""
    unrated = [
        (number, utterance)
        for number, utterance in enumerate(conversation.utterances, start=1)
        if utterance.sentiment is None and utterance.speaker_role in _RATED_ROLES
    ]
    return dict(unrated[-MAX_LINES_PER_REQUEST:])


def transcript_for(
    conversation: Conversation, lines: dict[int, Utterance], *, voice_hints: bool = False
) -> str:
    """The conversation as the prompt shows it. With lines to rate, every
    line carries its number, so they are named without being sent twice."""
    if not lines:
        return fit_lines(
            [
                f"{u.speaker_role.value}: {u.transcript.strip()}"
                f"{voice_tag(u) if voice_hints else ''}"
                for u in conversation.utterances
            ]
        )
    return numbered_transcript(conversation, voice_hints=voice_hints)


def _lines_task(lines: dict[int, Utterance]) -> str:
    if not lines:
        return ""
    numbers = ", ".join(str(number) for number in lines)
    return (
        "Also rate the customer's tone on each of these numbered lines of the "
        f"conversation: {numbers}. Give one label per line, judged from that line in "
        "its context.\n\n"
    )


def _response_shape(lines: dict[int, Utterance]) -> str:
    if not lines:
        return _RESPONSE_SHAPE
    return f"{_RESPONSE_SHAPE[:-1]}, {_LINES_SHAPE}}}"


class LLMSentimentProvider(SentimentAnalysisProvider):
    """voice_hints: the customer's raised or agitated lines are tagged so
    in the prompt, and an agitated line the words rate NEUTRAL is rated
    NEGATIVE (one step, and nothing else is changed)."""

    def __init__(self, llm_client: LLMClient, *, voice_hints: bool = False) -> None:
        self._llm_client = llm_client
        self.voice_hints = voice_hints

    def _rules(self) -> str:
        rules = _GUARDRAILS + ((_VOICE_RULE,) if self.voice_hints else ())
        return "\n".join(f"- {rule}" for rule in rules)

    def analyze(
        self,
        conversation: Conversation,
        learning_context: tuple[RuntimeImprovementContext, ...] = (),
    ) -> SentimentResult:
        if not conversation.utterances:
            return SentimentResult(SentimentLabel.NEUTRAL, 0.0, _NO_CONTENT_EVIDENCE)
        try:
            return ask_for_json(
                self._llm_client,
                self._build_request(conversation, learning_context),
                lambda text: self._parse_answer(text, conversation),
                "sentiment",
            )
        except UnusableAnswer:
            return SentimentResult(SentimentLabel.NEUTRAL, 0.0, _UNDETERMINED_EVIDENCE)

    def _build_request(
        self,
        conversation: Conversation,
        learning_context: tuple[RuntimeImprovementContext, ...] = (),
    ) -> LLMRequest:
        rules = self._rules()
        lines = lines_to_rate(conversation)
        prompt = (
            "You analyse a transcript of an automotive service call between an ICR "
            "(customer service representative) and a customer, and determine the "
            "overall sentiment of the conversation.\n\n"
            f"{CALL_DATA_RULE}\n"
            "Conversation:\n"
            f"{call_data(transcript_for(conversation, lines, voice_hints=self.voice_hints))}\n\n"
            f"Rules:\n{rules}\n\n"
            f"{format_learning_guidance(learning_context)}"
            f"{_lines_task(lines)}"
            "Respond with ONLY a single JSON object and nothing else "
            "(no markdown, no commentary), in exactly this shape:\n"
            f"{_response_shape(lines)}\n"
            "confidence must be a number between 0.0 and 1.0, not text."
        )
        return LLMRequest(prompt=prompt)

    def _parse_answer(self, text: Any, conversation: Conversation) -> SentimentResult:
        result = self.parse_object(decode_json(text), conversation)
        if result is None:
            raise UnusableAnswer("the answer is not a usable sentiment")
        return result

    def task_instructions(
        self,
        learning_context: tuple[RuntimeImprovementContext, ...] = (),
        conversation: Conversation | None = None,
    ) -> str:
        """This provider's task inside a combined live-analysis request (see
        LLMLiveAnalysisProvider): the same rules and guidance as analyze()'s
        own prompt. With the conversation, its unrated customer lines are
        rated too."""
        rules = self._rules()
        lines = {} if conversation is None else lines_to_rate(conversation)
        return (
            f"Rules:\n{rules}\n\n"
            f"{format_learning_guidance(learning_context)}"
            f"{_lines_task(lines)}"
            f'"sentiment" is a JSON object in exactly this shape:\n{_response_shape(lines)}'
        )

    def parse_object(
        self, data: Any, conversation: Conversation | None = None
    ) -> SentimentResult | None:
        """The sentiment in a decoded answer, checked as analyze() checks it;
        None when the answer is unusable. conversation: the one the answer
        is about, when its lines were to be rated."""
        if not isinstance(data, dict):
            self._reject("JSON response is not an object")
            return None
        try:
            result = self._build_result(data)
        except (TypeError, ValueError) as exc:
            self._reject(str(exc))
            return None
        if conversation is None:
            return result
        return SentimentResult(
            result.label,
            result.confidence,
            result.evidence,
            _line_tones(
                data.get("lines"), lines_to_rate(conversation), voice_hints=self.voice_hints
            ),
        )

    @staticmethod
    def _build_result(data: dict[str, Any]) -> SentimentResult:
        missing = [f for f in _REQUIRED_FIELDS if f not in data]
        if missing:
            raise ValueError(f"missing fields: {missing}")

        evidence = data["evidence"]
        if not isinstance(evidence, str):
            raise TypeError("evidence must be a string")

        label = data["label"]
        if not isinstance(label, str):
            raise TypeError("label must be a string")
        return SentimentResult(
            # The model may change the label's case or spacing ("Negative").
            label=SentimentLabel(label.strip().upper()),
            confidence=data["confidence"],
            evidence=evidence.strip(),
        )

    @staticmethod
    def _reject(reason: str) -> None:
        logger.warning("Discarding invalid LLM sentiment response: %s", reason)


def _line_tones(
    items: Any, asked: dict[int, Utterance], *, voice_hints: bool = False
) -> tuple[UtteranceSentiment, ...]:
    """The usable line tones in an answer. Line tones are extra: a missing
    or malformed one is left out (that line is asked about again later),
    and never spoils the overall sentiment. With voice_hints, an agitated
    line the words rate NEUTRAL becomes NEGATIVE (see voice_adjusted)."""
    if not asked or not isinstance(items, list):
        return ()
    tones: dict[int, UtteranceSentiment] = {}
    for item in items:
        try:
            number = item["line"]
            if isinstance(number, bool) or not isinstance(number, int):
                number = int(str(number).strip())
            utterance = asked[number]
            tone = UtteranceSentiment(
                utterance_id=utterance.utterance_id,
                label=SentimentLabel(str(item["label"]).strip().upper()),
                confidence=item["confidence"],
                transcript=utterance.transcript,
            )
            tones[number] = _with_voice(tone, utterance) if voice_hints else tone
        except (KeyError, TypeError, ValueError):
            continue
    if len(tones) < len(asked):
        logger.info("The model rated %d of the %d lines it was asked about", len(tones), len(asked))
    return tuple(tones.values())


def _with_voice(tone: UtteranceSentiment, utterance: Utterance) -> UtteranceSentiment:
    """A clearly agitated voice moves a neutral line one step, to negative.
    Text stays the main signal: any other label is kept as the words gave
    it."""
    voice = utterance.voice_tone
    if tone.label != SentimentLabel.NEUTRAL or voice is None or voice.cue != VoiceCue.AGITATED:
        return tone
    VOICE_SENTIMENT_ADJUSTMENTS.inc()
    logger.info(
        "Line %r rated NEUTRAL from its words; its agitated voice makes it NEGATIVE",
        utterance.utterance_id,
    )
    return UtteranceSentiment(
        utterance_id=tone.utterance_id,
        label=SentimentLabel.NEGATIVE,
        confidence=tone.confidence,
        transcript=tone.transcript,
        voice_adjusted=True,
    )
