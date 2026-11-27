import threading
import weakref
from collections.abc import Callable
from dataclasses import dataclass
from typing import TypeVar

from app.domain.conversation import (
    CallDirection,
    CallOnHoldError,
    Conversation,
    ConversationStatus,
    StaleConversationError,
)
from app.domain.utterance import Utterance
from app.services.conversation_repository import ConversationRepository

T = TypeVar("T")

# How many times a change is made again on a fresh copy when another API
# instance saved the call in between (see _change).
SAVE_ATTEMPTS = 5


class ConversationNotFoundError(Exception):
    def __init__(self, call_id: str) -> None:
        self.call_id = call_id
        super().__init__(f"No conversation found with id: {call_id!r}")


@dataclass(frozen=True)
class ConversationCompletion:
    conversation: Conversation
    completed_now: bool


class ConversationService:
    def __init__(self, repository: ConversationRepository) -> None:
        self._repository = repository
        self._locks_guard = threading.Lock()
        # Weak: a call's lock goes once nobody holds or waits for it, so
        # the map does not grow with every call ever handled.
        self._locks: weakref.WeakValueDictionary[str, threading.Lock] = (
            weakref.WeakValueDictionary()
        )

    def _lock_for(self, call_id: str) -> threading.Lock:
        # Guards the read -> mutate -> save sequence in add_utterance() and
        # complete_conversation() so two near-simultaneous writes for the
        # same call (e.g. streamed audio and the status webhook landing
        # close together) can't silently overwrite one another. Across API
        # instances the stored version does the same (see _change).
        with self._locks_guard:
            lock = self._locks.get(call_id)
            if lock is None:
                lock = threading.Lock()
                self._locks[call_id] = lock
            return lock

    def _change(self, call_id: str, change: Callable[[Conversation], tuple[bool, T]]) -> T:
        """Read the call, apply change (which says whether to save, and what
        to return) and save it. When another API instance saved the call in
        between, the save is refused rather than undoing theirs, and the
        change is made again on a fresh copy - so its own checks (lines in
        order, call still open) see what the other instance did."""
        with self._lock_for(call_id):
            for attempt in range(SAVE_ATTEMPTS):
                conversation = self.get_conversation(call_id)
                save, result = change(conversation)
                if not save:
                    return result
                try:
                    self._repository.save(conversation)
                except StaleConversationError:
                    if attempt == SAVE_ATTEMPTS - 1:
                        raise
                    continue
                return result
        raise AssertionError("unreachable")

    def create_conversation(
        self,
        call_id: str,
        start_time: float = 0.0,
        direction: CallDirection | None = None,
        location_id: str | None = None,
        executive_user_id: str | None = None,
    ) -> Conversation:
        # Insert-only: an existing call_id raises ConversationAlreadyExistsError
        # instead of resetting that call.
        conversation = Conversation(
            call_id=call_id,
            start_time=start_time,
            direction=direction,
            location_id=location_id,
            executive_user_id=executive_user_id,
        )
        self._repository.add(conversation)
        return conversation

    def assign_executive(
        self, call_id: str, executive_user_id: str, location_id: str | None = None
    ) -> Conversation:
        """Record who took the call (see Conversation.assign). Allowed on a
        completed call: the provider can report who answered late."""

        def change(conversation: Conversation):
            conversation.assign(executive_user_id, location_id)
            return True, conversation

        return self._change(call_id, change)

    def get_conversation(self, call_id: str) -> Conversation:
        conversation = self._repository.get(call_id)
        if conversation is None:
            raise ConversationNotFoundError(call_id)
        return conversation

    def get_conversations(self, call_ids) -> dict[str, Conversation]:
        """The calls that exist among call_ids, by call_id."""
        return self._repository.get_many(call_ids)

    def list_conversations(self, limit: int, offset: int) -> tuple[Conversation, ...]:
        return self._repository.list_page(limit, offset)

    def count_conversations(self) -> int:
        return self._repository.count()

    def count_conversations_by_status(self) -> dict[ConversationStatus, int]:
        return self._repository.count_by_status()

    def add_utterance(
        self, call_id: str, utterance: Utterance, by_hand: bool = False
    ) -> Conversation:
        """by_hand: the line was entered by a person rather than
        transcribed from the call's audio; refused while the call is on
        hold (CallOnHoldError). Speech already being transcribed when a
        hold began is still stored."""

        def change(conversation: Conversation):
            if by_hand and conversation.on_hold:
                raise CallOnHoldError(call_id)
            conversation.add_utterance(utterance)
            return True, conversation

        return self._change(call_id, change)

    def update_latest_utterance(self, call_id: str, utterance: Utterance) -> Conversation:
        def change(conversation: Conversation):
            conversation.replace_latest_utterance(utterance)
            return True, conversation

        return self._change(call_id, change)

    def replace_transcript(
        self, call_id: str, utterances: tuple[Utterance, ...]
    ) -> Conversation:
        def change(conversation: Conversation):
            conversation.replace_transcript(utterances)
            return True, conversation

        return self._change(call_id, change)

    def rate_utterances(self, call_id: str, ratings) -> Conversation:
        """Store the tone of the lines an analysis rated (see
        Conversation.rate_utterances)."""
        return self.annotate_utterances(call_id, ratings=ratings)

    def annotate_utterances(self, call_id: str, ratings=(), categories=()) -> Conversation:
        """Store what an analysis found on the call's lines, in one save
        (see Conversation.annotate_utterances); nothing is saved when no
        line changed."""

        def change(conversation: Conversation):
            return bool(conversation.annotate_utterances(ratings, categories)), conversation

        return self._change(call_id, change)

    def name_speakers(self, call_id: str, roles_by_words) -> int:
        """Give a speaker to the call's lines stored without one (see
        Conversation.name_speakers). Returns how many lines changed."""

        def change(conversation: Conversation):
            changed = conversation.name_speakers(roles_by_words)
            return bool(changed), changed

        return self._change(call_id, change)

    def hold(self, call_id: str, at: float) -> Conversation:
        """Put the call on hold (see Conversation.hold); a call already on
        hold stays as it is."""

        def change(conversation: Conversation):
            return bool(conversation.hold(at)), conversation

        return self._change(call_id, change)

    def resume(self, call_id: str, at: float) -> Conversation:
        """Take the call off hold; a call not on hold stays as it is."""

        def change(conversation: Conversation):
            return bool(conversation.resume(at)), conversation

        return self._change(call_id, change)

    def complete_conversation(self, call_id: str, end_time: float) -> ConversationCompletion:
        # ACTIVE -> COMPLETED happens once; repeats return the call unchanged,
        # keeping the original end_time.
        def change(conversation: Conversation):
            if conversation.status == ConversationStatus.COMPLETED:
                return False, ConversationCompletion(conversation, completed_now=False)
            conversation.complete(end_time)
            return True, ConversationCompletion(conversation, completed_now=True)

        return self._change(call_id, change)
