from app.domain.call_number import CallNumbers, InMemoryCallNumbers, format_call_id
from app.domain.conversation import (
    CallDirection,
    Conversation,
    ConversationAlreadyExistsError,
    ConversationStatus,
)
from app.domain.utterance import Utterance
from app.services.conversation_service import ConversationCompletion, ConversationService

# How many taken call numbers in a row are skipped before giving up.
_NUMBER_ATTEMPTS = 20


class CallService:
    def __init__(
        self,
        conversation_service: ConversationService,
        call_numbers: CallNumbers | None = None,
    ) -> None:
        self._conversation_service = conversation_service
        self._call_numbers = call_numbers or InMemoryCallNumbers()

    def new_call_id(self) -> str:
        """The id for a call about to start: "CALL-" and the next number."""
        return format_call_id(self._call_numbers.next())

    def start_numbered_call(
        self,
        start_time: float = 0.0,
        direction: CallDirection | None = None,
        location_id: str | None = None,
        executive_user_id: str | None = None,
    ) -> Conversation:
        """Start a call under the next call number. A number some call
        already has (a client could choose such ids before they were
        refused) is skipped rather than failing the new call."""
        for attempt in range(_NUMBER_ATTEMPTS):
            try:
                return self.start_call(
                    self.new_call_id(),
                    start_time,
                    direction=direction,
                    location_id=location_id,
                    executive_user_id=executive_user_id,
                )
            except ConversationAlreadyExistsError:
                if attempt == _NUMBER_ATTEMPTS - 1:
                    raise
        raise AssertionError("unreachable")

    def start_call(
        self,
        call_id: str,
        start_time: float = 0.0,
        direction: CallDirection | None = None,
        location_id: str | None = None,
        executive_user_id: str | None = None,
    ) -> Conversation:
        return self._conversation_service.create_conversation(
            call_id=call_id,
            start_time=start_time,
            direction=direction,
            location_id=location_id,
            executive_user_id=executive_user_id,
        )

    def assign_executive(
        self, call_id: str, executive_user_id: str, location_id: str | None = None
    ) -> Conversation:
        return self._conversation_service.assign_executive(
            call_id, executive_user_id, location_id
        )

    def get_call(self, call_id: str) -> Conversation:
        return self._conversation_service.get_conversation(call_id)

    def get_calls(self, call_ids) -> dict[str, Conversation]:
        """The calls that exist among call_ids, by call_id; unknown ids are left out."""
        return self._conversation_service.get_conversations(call_ids)

    def list_calls(self, limit: int, offset: int) -> tuple[Conversation, ...]:
        return self._conversation_service.list_conversations(limit, offset)

    def count_calls(self) -> int:
        return self._conversation_service.count_conversations()

    def count_calls_by_status(self) -> dict[ConversationStatus, int]:
        return self._conversation_service.count_conversations_by_status()

    def add_utterance(
        self,
        call_id: str,
        utterance: Utterance,
        by_hand: bool = False,
    ) -> Conversation:
        if not by_hand:
            return self._conversation_service.add_utterance(
                call_id=call_id,
                utterance=utterance,
            )
        return self._conversation_service.add_utterance(call_id, utterance, by_hand=True)

    def update_latest_utterance(
        self,
        call_id: str,
        utterance: Utterance,
    ) -> Conversation:
        return self._conversation_service.update_latest_utterance(
            call_id=call_id,
            utterance=utterance,
        )

    def replace_transcript(
        self,
        call_id: str,
        utterances: tuple[Utterance, ...],
    ) -> Conversation:
        return self._conversation_service.replace_transcript(call_id, utterances)

    def hold_call(self, call_id: str, at: float) -> Conversation:
        return self._conversation_service.hold(call_id, at)

    def resume_call(self, call_id: str, at: float) -> Conversation:
        return self._conversation_service.resume(call_id, at)

    def name_speakers(self, call_id: str, roles_by_words) -> int:
        return self._conversation_service.name_speakers(call_id, roles_by_words)

    def rate_utterances(self, call_id: str, ratings) -> Conversation:
        return self._conversation_service.rate_utterances(call_id, ratings)

    def annotate_utterances(self, call_id: str, ratings=(), categories=()) -> Conversation:
        return self._conversation_service.annotate_utterances(call_id, ratings, categories)

    def end_call(
        self,
        call_id: str,
        end_time: float,
    ) -> ConversationCompletion:
        return self._conversation_service.complete_conversation(
            call_id=call_id,
            end_time=end_time,
        )