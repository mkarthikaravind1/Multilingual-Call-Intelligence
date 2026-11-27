from collections.abc import Iterable

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload, sessionmaker

from app.domain.sentiment import SentimentLabel
from app.domain.conversation import (
    CallDirection,
    Conversation,
    ConversationAlreadyExistsError,
    ConversationStatus,
    HoldPeriod,
    StaleConversationError,
    UtteranceIdInUseError,
)
from app.domain.utterance import SpeakerRole, Utterance
from app.domain.voice_tone import VoiceTone
from app.infrastructure.database.models import ConversationModel, UtteranceModel
from app.services.conversation_repository import ConversationRepository


def _utterance_to_domain(model: UtteranceModel) -> Utterance:
    return Utterance(
        utterance_id=model.utterance_id,
        transcript=model.transcript,
        speaker_role=SpeakerRole(model.speaker_role),
        languages=tuple(model.languages),
        start_time=model.start_time,
        end_time=model.end_time,
        confidence=model.confidence,
        sentiment=None if model.sentiment is None else SentimentLabel(model.sentiment),
        sentiment_confidence=model.sentiment_confidence,
        complaint_categories=tuple(model.complaint_categories or ()),
        voice_tone=VoiceTone.from_stored(model.voice_cue, model.voice_features),
        sentiment_voice_adjusted=bool(model.sentiment_voice_adjusted),
    )


def _conversation_to_domain(model: ConversationModel) -> Conversation:
    # Rebuild as ACTIVE so add_utterance() accepts the stored utterances,
    # then restore the persisted status (a completed call rejects new ones).
    conversation = Conversation(
        call_id=model.call_id,
        status=ConversationStatus.ACTIVE,
        start_time=model.start_time,
        end_time=model.end_time,
        direction=None if model.direction is None else CallDirection(model.direction),
        location_id=model.location_id,
        executive_user_id=model.executive_user_id,
        holds=holds_from_json(model.holds),
    )
    for utterance_model in model.utterances:
        conversation.add_utterance(_utterance_to_domain(utterance_model))
    conversation.status = ConversationStatus(model.status)
    conversation.version = model.version or 0
    return conversation


def _write_utterance(model: UtteranceModel, utterance: Utterance) -> UtteranceModel:
    model.transcript = utterance.transcript
    model.speaker_role = utterance.speaker_role.value
    model.languages = list(utterance.languages)
    model.start_time = utterance.start_time
    model.end_time = utterance.end_time
    model.confidence = utterance.confidence
    model.sentiment = None if utterance.sentiment is None else utterance.sentiment.value
    model.sentiment_confidence = utterance.sentiment_confidence
    # NULL rather than an empty list: most lines raise nothing.
    model.complaint_categories = list(utterance.complaint_categories) or None
    tone = utterance.voice_tone
    model.voice_cue = None if tone is None or tone.cue is None else tone.cue.value
    model.voice_features = None if tone is None else tone.to_dict()
    model.sentiment_voice_adjusted = utterance.sentiment_voice_adjusted
    return model


def _utterance_to_model(call_id: str, utterance: Utterance) -> UtteranceModel:
    return _write_utterance(
        UtteranceModel(utterance_id=utterance.utterance_id, call_id=call_id), utterance
    )


def _write_call_fields(model: ConversationModel, conversation: Conversation) -> None:
    model.status = conversation.status.value
    model.start_time = conversation.start_time
    model.end_time = conversation.end_time
    model.direction = None if conversation.direction is None else conversation.direction.value
    model.location_id = conversation.location_id
    model.executive_user_id = conversation.executive_user_id
    model.holds = [
        {"started_at": hold.started_at, "ended_at": hold.ended_at} for hold in conversation.holds
    ] or None


def holds_from_json(stored: list[dict] | None) -> tuple[HoldPeriod, ...]:
    return tuple(HoldPeriod(hold["started_at"], hold.get("ended_at")) for hold in stored or ())


def _conversation_to_model(conversation: Conversation) -> ConversationModel:
    model = ConversationModel(
        call_id=conversation.call_id,
        utterances=[
            _utterance_to_model(conversation.call_id, utterance)
            for utterance in conversation.utterances
        ],
    )
    _write_call_fields(model, conversation)
    return model


class PostgresConversationRepository(ConversationRepository):
    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory

    def add(self, conversation: Conversation) -> None:
        try:
            with self._session_factory() as session, session.begin():
                if session.get(ConversationModel, conversation.call_id) is not None:
                    raise ConversationAlreadyExistsError(conversation.call_id)
                session.add(_conversation_to_model(conversation))
        except IntegrityError as exc:
            # Another process inserted the same call_id between our read and write.
            raise ConversationAlreadyExistsError(conversation.call_id) from exc

    def save(self, conversation: Conversation) -> None:
        try:
            if self._save(conversation):
                # This copy now matches the stored call.
                conversation.version += 1
        except IntegrityError as exc:
            # Line ids are unique across all calls: a new line carries the
            # id of a line of another call.
            taken = self._ids_of_other_calls(conversation)
            if taken:
                raise UtteranceIdInUseError(taken[0]) from exc
            raise

    def _ids_of_other_calls(self, conversation: Conversation) -> list[str]:
        ids = [u.utterance_id for u in conversation.utterances]
        with self._session_factory() as session:
            return list(
                session.scalars(
                    select(UtteranceModel.utterance_id)
                    .where(UtteranceModel.utterance_id.in_(ids))
                    .where(UtteranceModel.call_id != conversation.call_id)
                ).all()
            )

    def _save(self, conversation: Conversation) -> bool:
        """True when an existing call was updated, False when it was new."""
        with self._session_factory() as session, session.begin():
            # Claim the next version first, in one statement: it succeeds
            # only if nobody saved the call since this copy was read, and
            # it locks the row until this save commits, so a second save
            # racing this one waits and then finds the version moved on.
            claimed = session.execute(
                update(ConversationModel)
                .where(ConversationModel.call_id == conversation.call_id)
                .where(ConversationModel.version == conversation.version)
                .values(version=conversation.version + 1)
                .execution_options(synchronize_session=False)
            ).rowcount
            existing = session.get(ConversationModel, conversation.call_id)
            if existing is None:
                session.add(_conversation_to_model(conversation))
                return False
            if claimed != 1:
                raise StaleConversationError(conversation.call_id)

            # Updated in place. A live call is saved on every utterance:
            # only what changed is written (deleting and re-inserting the
            # call rewrote its whole transcript each time), and the row
            # keeps its created_at.
            _write_call_fields(existing, conversation)
            stored = {model.utterance_id: model for model in existing.utterances}
            # Utterances no longer in the call (a revised transcript) are
            # deleted with this assignment.
            existing.utterances = [
                _write_utterance(stored[utterance.utterance_id], utterance)
                if utterance.utterance_id in stored
                else _utterance_to_model(conversation.call_id, utterance)
                for utterance in conversation.utterances
            ]
            return True

    def get(self, call_id: str) -> Conversation | None:
        with self._session_factory() as session:
            model = session.get(ConversationModel, call_id)
            return None if model is None else _conversation_to_domain(model)

    def get_many(self, call_ids: Iterable[str]) -> dict[str, Conversation]:
        ids = list(dict.fromkeys(call_ids))
        if not ids:
            return {}
        with self._session_factory() as session:
            models = session.scalars(
                select(ConversationModel)
                .options(selectinload(ConversationModel.utterances))
                .where(ConversationModel.call_id.in_(ids))
            ).all()
            return {model.call_id: _conversation_to_domain(model) for model in models}

    def list_page(self, limit: int, offset: int) -> tuple[Conversation, ...]:
        with self._session_factory() as session:
            models = session.scalars(
                select(ConversationModel)
                .options(selectinload(ConversationModel.utterances))
                .order_by(
                    ConversationModel.created_at.desc(),
                    ConversationModel.call_id,
                )
                .limit(limit)
                .offset(offset)
            ).all()
            return tuple(_conversation_to_domain(model) for model in models)

    def count(self) -> int:
        with self._session_factory() as session:
            return session.scalar(select(func.count()).select_from(ConversationModel)) or 0

    def count_by_status(self) -> dict[ConversationStatus, int]:
        counts = {status: 0 for status in ConversationStatus}
        with self._session_factory() as session:
            rows = session.execute(
                select(ConversationModel.status, func.count()).group_by(
                    ConversationModel.status
                )
            ).all()
        for status, total in rows:
            counts[ConversationStatus(status)] = total
        return counts