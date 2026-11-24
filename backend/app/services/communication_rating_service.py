"""Rates how the executive spoke on each completed call (see
app.ai.communication.llm_rater) and keeps the rating.

One background job rates the calls that have no rating yet, a few at a
time, oldest first: calls just finished and calls from before this feature
alike. It stays out of the way of live calls, which need the LLM more:
it does nothing while a call is in progress, and when the LLM is rate
limited it waits for as long as the LLM asked (an hour when it did not say).
"""

import logging
import time
from abc import ABC, abstractmethod
from collections.abc import Callable, Iterable
from dataclasses import dataclass

from app.ai.llm.client import rate_limit_in
from app.domain.communication_rating import CommunicationRating
from app.domain.conversation import Conversation, ConversationStatus

logger = logging.getLogger(__name__)

# A rate limit that did not say how long it lasts is waited out this long.
DEFAULT_RATE_LIMIT_PAUSE_SECONDS = 3600.0


class CommunicationRatingRepository(ABC):
    @abstractmethod
    def get(self, call_id: str) -> CommunicationRating | None:
        raise NotImplementedError

    @abstractmethod
    def save(self, rating: CommunicationRating) -> None:
        """Store it, replacing the call's earlier rating if there is one."""
        raise NotImplementedError

    @abstractmethod
    def unrated_call_ids(self, ended_before: float, limit: int) -> list[str]:
        """Up to `limit` completed calls that ended before `ended_before`,
        have something said on them and have no rating; oldest first."""
        raise NotImplementedError


class InMemoryCommunicationRatingRepository(CommunicationRatingRepository):
    """calls: the calls there are (for unrated_call_ids); none without it."""

    def __init__(self, calls: Callable[[], Iterable[Conversation]] | None = None) -> None:
        self._ratings: dict[str, CommunicationRating] = {}
        self._calls = calls

    def get(self, call_id: str) -> CommunicationRating | None:
        return self._ratings.get(call_id)

    def save(self, rating: CommunicationRating) -> None:
        self._ratings[rating.call_id] = rating

    def unrated_call_ids(self, ended_before: float, limit: int) -> list[str]:
        if self._calls is None:
            return []
        found = sorted(
            (call.start_time, call.call_id)
            for call in self._calls()
            if call.status == ConversationStatus.COMPLETED
            and call.end_time is not None
            and call.end_time < ended_before
            and call.utterance_count > 0
            and call.call_id not in self._ratings
        )
        return [call_id for _, call_id in found[:limit]]


@dataclass(frozen=True)
class RatingRun:
    rated: int
    # Calls the model could not rate (no executive lines, an unusable answer).
    not_rated: int
    # Why the run stopped early or did nothing, if it did.
    stopped: str | None = None


class CommunicationRatingService:
    def __init__(
        self,
        repository: CommunicationRatingRepository,
        get_call: Callable[[str], Conversation],
        rate: Callable[[Conversation], CommunicationRating | None],
        calls_in_progress: Callable[[], int] = lambda: 0,
        batch_size: int = 3,
        min_age_seconds: float = 120.0,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._repository = repository
        self._get_call = get_call
        self._rate = rate
        self._calls_in_progress = calls_in_progress
        self._batch_size = batch_size
        # A call is left this long after it ends, for its post-call
        # processing (the revised transcript) to finish first.
        self._min_age_seconds = min_age_seconds
        self._clock = clock
        self._paused_until = 0.0
        # Calls the model could not rate, not asked about again until the
        # process restarts (each try costs tokens).
        self._skipped: set[str] = set()

    def get(self, call_id: str) -> CommunicationRating | None:
        return self._repository.get(call_id)

    @property
    def paused_until(self) -> float:
        """Until when (epoch seconds) the LLM is known to be rate limited."""
        return self._paused_until

    def run(self) -> RatingRun:
        """The background job: rate the next few unrated calls."""
        now = self._clock()
        if now < self._paused_until:
            return RatingRun(0, 0, "The LLM is rate limited.")
        if self._calls_in_progress() > 0:
            return RatingRun(0, 0, "A call is in progress.")
        return self.rate_pending(self._batch_size)

    def rate_pending(self, limit: int) -> RatingRun:
        """Rate up to `limit` unrated calls, oldest first. Stops at the
        first rate limit (and pauses the background job)."""
        ended_before = self._clock() - self._min_age_seconds
        candidates = self._repository.unrated_call_ids(
            ended_before, limit + len(self._skipped)
        )
        rated = not_rated = 0
        for call_id in [c for c in candidates if c not in self._skipped][:limit]:
            try:
                rating = self._rate(self._get_call(call_id))
            except Exception as exc:
                limited = rate_limit_in(exc)
                if limited is None:
                    logger.exception("Rating the communication on call %r failed", call_id)
                    self._skipped.add(call_id)
                    not_rated += 1
                    continue
                wait = limited.retry_after_seconds
                self._paused_until = self._clock() + (
                    DEFAULT_RATE_LIMIT_PAUSE_SECONDS if wait is None else wait
                )
                logger.info(
                    "LLM rate limited while rating call communication; pausing until %.0f",
                    self._paused_until,
                )
                return RatingRun(rated, not_rated, "The LLM is rate limited.")
            if rating is None:
                self._skipped.add(call_id)
                not_rated += 1
                continue
            self._repository.save(rating)
            rated += 1
        return RatingRun(rated, not_rated)
