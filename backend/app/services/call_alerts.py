"""Alerts on live calls, beyond escalation: a complaint not asked about, a
severe category, a detection the model was unsure of, poor audio, and a
customer whose tone has turned negative.

Each is a fixed rule over what the call already stores. They are shown on
screen (the supervisor's live view and the executive's own call); nothing is
sent anywhere.
"""

import dataclasses
import logging
import statistics
import time
from abc import ABC, abstractmethod
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass

from app.domain.call_alert import (
    CallAlert,
    CallAlertType,
    QuestionOutcome,
    QuestionOutcomeChoice,
)
from app.domain.complaint_coverage import ComplaintCoverageStatus
from app.domain.conversation import Conversation
from app.domain.conversation_coverage import ConversationCoverage
from app.domain.sentiment import SentimentLabel
from app.services.live_state_store import InMemoryLiveStateStore, LiveStateStore

logger = logging.getLogger(__name__)

# How many of a call's latest audio chunks (with someone speaking in them)
# are remembered, and how many lines' transcription confidence is averaged.
AUDIO_CHUNKS_REMEMBERED = 6
AUDIO_LINES_AVERAGED = 5
_AUDIO_TTL_SECONDS = 4 * 3600.0
# A noisy line is judged from at least this many of the remembered chunks
# whose signal-to-noise ratio was measured.
_MIN_SNR_CHUNKS = 3
# The subject of a poor-audio alert raised from the lines' transcription
# confidence (the one raised from unrecognised speech has none). Kept
# apart because only the second can be judged without the transcript.
LOW_TRANSCRIPTION_CONFIDENCE = "transcription confidence"
# One per call: it follows the call's tone as the analysis last found it.
_NEGATIVE_SENTIMENT = (CallAlertType.NEGATIVE_SENTIMENT, "")
_TONE_MESSAGES = {
    SentimentLabel.NEGATIVE: "The customer's tone is negative.",
    SentimentLabel.FRUSTRATED: "The customer sounds frustrated.",
    SentimentLabel.ESCALATING: "The customer's tone is escalating.",
}


@dataclass(frozen=True)
class AlertRules:
    # A complaint not asked about this long after it was detected.
    uncovered_after_seconds: float = 60.0
    # Categories that always alert (compared without regard to case), and
    # any category whose name contains one of the words.
    high_severity_categories: frozenset[str] = frozenset({"hygiene"})
    high_severity_words: tuple[str, ...] = ("safety",)
    # A complaint detected with less confidence than this.
    low_confidence_below: float = 0.6
    # Poor audio: this many of the remembered chunks had speech nothing
    # could be made of, or the latest lines' average transcription
    # confidence (when the speech recogniser gives one) is below this.
    unrecognised_chunks: int = 3
    transcription_confidence_below: float = 0.6
    # Poor audio: the median signal-to-noise ratio (dB) of the remembered
    # chunks is below this; 0 turns the rule off.
    snr_below_db: float = 8.0
    # A negative tone the analysis is at least this sure of.
    negative_sentiment_min_confidence: float = 0.6

    @staticmethod
    def from_settings(settings) -> "AlertRules":
        return AlertRules(
            uncovered_after_seconds=settings.alert_uncovered_after_seconds,
            high_severity_categories=frozenset(
                name.strip().casefold()
                for name in settings.alert_high_severity_categories.split(",")
                if name.strip()
            ),
            low_confidence_below=settings.alert_low_confidence_below,
            unrecognised_chunks=settings.alert_poor_audio_unrecognised_chunks,
            transcription_confidence_below=settings.alert_poor_audio_confidence_below,
            snr_below_db=settings.alert_poor_audio_snr_below_db,
            negative_sentiment_min_confidence=settings.alert_negative_sentiment_min_confidence,
        )


class CallAlertRepository(ABC):
    @abstractmethod
    def save(self, alert: CallAlert) -> None:
        """Insert the alert, or replace the one for its call, type and subject."""
        raise NotImplementedError

    @abstractmethod
    def list_for_calls(self, call_ids: Iterable[str]) -> dict[str, tuple[CallAlert, ...]]:
        """Every alert of each call (standing or cleared), oldest first.
        Calls without alerts are left out."""
        raise NotImplementedError


class InMemoryCallAlertRepository(CallAlertRepository):
    def __init__(self) -> None:
        self._alerts: dict[tuple[str, CallAlertType, str], CallAlert] = {}

    def save(self, alert: CallAlert) -> None:
        self._alerts[alert.call_id, alert.alert_type, alert.subject] = alert

    def list_for_calls(self, call_ids: Iterable[str]) -> dict[str, tuple[CallAlert, ...]]:
        wanted = set(call_ids)
        found: dict[str, list[CallAlert]] = {}
        for alert in sorted(self._alerts.values(), key=lambda a: a.raised_at):
            if alert.call_id in wanted:
                found.setdefault(alert.call_id, []).append(alert)
        return {call_id: tuple(alerts) for call_id, alerts in found.items()}


class CallAlertService:
    def __init__(
        self,
        repository: CallAlertRepository,
        live_state: LiveStateStore | None = None,
        rules: AlertRules = AlertRules(),
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._repository = repository
        self._live_state = live_state or InMemoryLiveStateStore()
        self._rules = rules
        self._clock = clock

    # --- Audio quality, as the stream reports it ---

    def note_audio(self, call_id: str, recognised: bool, snr_db: float | None = None) -> None:
        """A chunk of audio with someone speaking in it was transcribed
        (recognised) or nothing could be made of it; snr_db is its
        signal-to-noise ratio, when it was measured."""
        try:
            recent = list(self._live_state.get_json(_audio_key(call_id)) or [])
            entry = [bool(recognised), None if snr_db is None else round(float(snr_db), 1)]
            recent = (recent + [entry])[-AUDIO_CHUNKS_REMEMBERED:]
            self._live_state.set_json(_audio_key(call_id), recent, _AUDIO_TTL_SECONDS)
        except Exception:
            logger.exception("Could not note the audio quality of call %r", call_id)

    def _audio_quality(self, call_id: str) -> "_AudioQuality":
        try:
            recent = self._live_state.get_json(_audio_key(call_id)) or []
        except Exception:
            logger.exception("Could not read the audio quality of call %r", call_id)
            return _AudioQuality()
        return _AudioQuality.of(recent)

    def _audio_quality_of(self, call_ids: list[str]) -> dict[str, "_AudioQuality"]:
        """_audio_quality for many calls, in one read."""
        try:
            values = self._live_state.get_many_json([_audio_key(c) for c in call_ids])
        except Exception:
            logger.exception("Could not read the audio quality of %d calls", len(call_ids))
            return {}
        return {
            call_id: _AudioQuality.of(recent or [])
            for call_id, recent in zip(call_ids, values)
        }

    # --- The alerts ---

    def refresh(
        self,
        conversation: Conversation,
        coverage: ConversationCoverage | None,
        sentiment=None,
    ) -> tuple[CallAlert, ...]:
        """Bring the call's alerts up to what is true now: raise the new
        ones, clear the ones that no longer hold. Returns all of them.
        sentiment: the call's tone as just analysed (a SentimentResult);
        None when it is not known, which leaves a tone alert as it is."""
        now = self._clock()
        call_id = conversation.call_id
        true_now = self._complaint_conditions(coverage, now)
        true_now.update(self._poor_audio(conversation))
        message = self._tone_message(sentiment)
        if message is not None:
            true_now[_NEGATIVE_SENTIMENT] = message
        stored = {
            (alert.alert_type, alert.subject): alert
            for alert in self._repository.list_for_calls([call_id]).get(call_id, ())
        }
        self._settle(
            call_id, true_now, stored, now, leave=() if sentiment is not None else (_NEGATIVE_SENTIMENT,)
        )
        return tuple(sorted(stored.values(), key=lambda a: a.raised_at))

    def _tone_message(self, sentiment) -> str | None:
        if sentiment is None or sentiment.confidence < self._rules.negative_sentiment_min_confidence:
            return None
        return _TONE_MESSAGES.get(sentiment.label)

    def sweep(
        self, call_ids: Iterable[str], coverages: Mapping[str, ConversationCoverage]
    ) -> set[str]:
        """refresh() for many active calls at once, from what a few batched
        reads give: their coverage (passed in) and their audio quality.
        Some alerts become true just by time passing, or while nothing is
        being transcribed, so no analysis would raise them. The transcript
        is not read: an alert judged from it (LOW_TRANSCRIPTION_CONFIDENCE)
        is left as it is, and so is the tone alert, which only an analysis
        can judge. Returns the calls whose alerts changed."""
        ids = list(call_ids)
        if not ids:
            return set()
        now = self._clock()
        stored_alerts = self._repository.list_for_calls(ids)
        quality = self._audio_quality_of(ids)
        leave = {(CallAlertType.POOR_AUDIO, LOW_TRANSCRIPTION_CONFIDENCE), _NEGATIVE_SENTIMENT}
        changed = set()
        for call_id in ids:
            true_now = self._complaint_conditions(coverages.get(call_id), now)
            message = self._audio_message(quality.get(call_id, _AudioQuality()))
            if message is not None:
                true_now[CallAlertType.POOR_AUDIO, ""] = message
            stored = {
                (alert.alert_type, alert.subject): alert
                for alert in stored_alerts.get(call_id, ())
            }
            if self._settle(call_id, true_now, stored, now, leave):
                changed.add(call_id)
        return changed

    def _settle(
        self,
        call_id: str,
        true_now: dict[tuple[CallAlertType, str], str],
        stored: dict[tuple[CallAlertType, str], CallAlert],
        now: float,
        leave: Iterable[tuple[CallAlertType, str]] = (),
    ) -> bool:
        """Raise what is true and not standing, and clear what stands and is
        no longer true (except `leave`), in `stored` and the repository.
        True when anything changed."""
        changed = False
        for key, message in true_now.items():
            alert = stored.get(key)
            if alert is None or not alert.is_open:
                stored[key] = CallAlert(call_id, key[0], key[1], message, raised_at=now)
            elif alert.message != message:
                stored[key] = dataclasses.replace(alert, message=message)
            else:
                continue
            self._repository.save(stored[key])
            changed = True
        leave = set(leave)
        for key, alert in stored.items():
            if alert.is_open and key not in true_now and key not in leave:
                stored[key] = dataclasses.replace(alert, cleared_at=now)
                self._repository.save(stored[key])
                changed = True
        return changed

    def list_for_call(self, call_id: str) -> tuple[CallAlert, ...]:
        return self._repository.list_for_calls([call_id]).get(call_id, ())

    def list_for_calls(self, call_ids: Iterable[str]) -> dict[str, tuple[CallAlert, ...]]:
        return self._repository.list_for_calls(call_ids)

    def _complaint_conditions(
        self, coverage: ConversationCoverage | None, now: float
    ) -> dict[tuple[CallAlertType, str], str]:
        rules = self._rules
        found: dict[tuple[CallAlertType, str], str] = {}
        for complaint in () if coverage is None else coverage.complaints:
            if complaint.status is ComplaintCoverageStatus.NOT_RAISED:
                continue
            category = complaint.category
            if (
                complaint.status is ComplaintCoverageStatus.DETECTED
                and complaint.detected_at is not None
                and now - complaint.detected_at >= rules.uncovered_after_seconds
            ):
                found[CallAlertType.UNCOVERED_CATEGORY, category] = (
                    f"The {category} complaint has not been asked about yet."
                )
            name = category.casefold()
            if name in rules.high_severity_categories or any(
                word in name for word in rules.high_severity_words
            ):
                found[CallAlertType.HIGH_SEVERITY_CATEGORY, category] = (
                    f"{category} is a high-severity complaint."
                )
            if (
                complaint.confidence is not None
                and complaint.confidence < rules.low_confidence_below
            ):
                found[CallAlertType.LOW_CONFIDENCE, category] = (
                    f"The {category} complaint was detected with low confidence "
                    f"({round(complaint.confidence * 100)}%)."
                )
        return found

    def _audio_message(self, quality: "_AudioQuality") -> str | None:
        """Unrecognised speech first, then a noisy line."""
        if quality.unrecognised >= self._rules.unrecognised_chunks:
            return (
                f"Poor audio: nothing could be made of {quality.unrecognised} of the last "
                f"{AUDIO_CHUNKS_REMEMBERED} stretches of speech."
            )
        snr = quality.median_snr
        if self._rules.snr_below_db > 0 and snr is not None and snr < self._rules.snr_below_db:
            return (
                "Poor audio: heavy background noise "
                f"(speech only about {max(round(snr), 0)} dB above it)."
            )
        return None

    def _poor_audio(self, conversation: Conversation) -> dict[tuple[CallAlertType, str], str]:
        """At most one poor-audio alert: unrecognised speech first, then
        background noise, then low transcription confidence."""
        message = self._audio_message(self._audio_quality(conversation.call_id))
        if message is not None:
            return {(CallAlertType.POOR_AUDIO, ""): message}
        confidences = [
            u.confidence for u in conversation.utterances[-AUDIO_LINES_AVERAGED:]
            if u.confidence is not None
        ]
        if len(confidences) >= 3:
            average = sum(confidences) / len(confidences)
            if average < self._rules.transcription_confidence_below:
                return {
                    (CallAlertType.POOR_AUDIO, LOW_TRANSCRIPTION_CONFIDENCE): (
                        f"Poor audio: the last lines were transcribed with low confidence "
                        f"({round(average * 100)}%)."
                    )
                }
        return {}


@dataclass(frozen=True)
class _AudioQuality:
    """What the remembered chunks of a call say about its audio."""

    unrecognised: int = 0
    median_snr: float | None = None

    @staticmethod
    def of(recent: list) -> "_AudioQuality":
        # Entries are [recognised, snr_db or None]; a plain bool is one
        # noted before signal-to-noise was measured.
        unrecognised = 0
        snrs: list[float] = []
        for entry in recent:
            if isinstance(entry, list) and entry:
                recognised = bool(entry[0])
                snr = entry[1] if len(entry) > 1 else None
            else:
                recognised, snr = bool(entry), None
            if not recognised:
                unrecognised += 1
            if isinstance(snr, (int, float)) and not isinstance(snr, bool):
                snrs.append(float(snr))
        median = statistics.median(snrs) if len(snrs) >= _MIN_SNR_CHUNKS else None
        return _AudioQuality(unrecognised, median)


def _audio_key(call_id: str) -> str:
    return f"audio_quality:{call_id}"


# ---- What executives do with suggested questions ----


class QuestionOutcomeRepository(ABC):
    @abstractmethod
    def save(self, outcome: QuestionOutcome) -> None:
        """Insert the outcome, or replace the one for its call and question."""
        raise NotImplementedError

    @abstractmethod
    def list_for_calls(self, call_ids: Iterable[str]) -> dict[str, tuple[QuestionOutcome, ...]]:
        """Each call's outcomes, oldest first; calls without any are left out."""
        raise NotImplementedError

    @abstractmethod
    def totals(self) -> tuple[int, int]:
        """(accepted, skipped) over every call."""
        raise NotImplementedError


class InMemoryQuestionOutcomeRepository(QuestionOutcomeRepository):
    def __init__(self) -> None:
        self._outcomes: dict[tuple[str, str], QuestionOutcome] = {}

    def save(self, outcome: QuestionOutcome) -> None:
        self._outcomes[outcome.call_id, outcome.question] = outcome

    def list_for_calls(self, call_ids: Iterable[str]) -> dict[str, tuple[QuestionOutcome, ...]]:
        wanted = set(call_ids)
        found: dict[str, list[QuestionOutcome]] = {}
        for outcome in sorted(self._outcomes.values(), key=lambda o: o.created_at):
            if outcome.call_id in wanted:
                found.setdefault(outcome.call_id, []).append(outcome)
        return {call_id: tuple(outcomes) for call_id, outcomes in found.items()}

    def totals(self) -> tuple[int, int]:
        return count_outcomes(self._outcomes.values())


def count_outcomes(outcomes: Iterable[QuestionOutcome]) -> tuple[int, int]:
    """(accepted, skipped)."""
    outcomes = tuple(outcomes)
    accepted = sum(1 for o in outcomes if o.outcome is QuestionOutcomeChoice.ACCEPTED)
    return accepted, len(outcomes) - accepted
