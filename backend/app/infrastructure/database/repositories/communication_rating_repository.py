from sqlalchemy import exists, select
from sqlalchemy.orm import Session, sessionmaker

from app.domain.communication_rating import CommunicationRating, Grade
from app.domain.conversation import ConversationStatus
from app.infrastructure.database.models import (
    CommunicationRatingModel,
    ConversationModel,
    UtteranceModel,
)
from app.infrastructure.database.repositories._saving import save_row
from app.services.communication_rating_service import CommunicationRatingRepository


def rating_from_row(model: CommunicationRatingModel) -> CommunicationRating:
    return CommunicationRating(
        call_id=model.call_id,
        overall=Grade(model.overall),
        politeness=Grade(model.politeness),
        clarity=Grade(model.clarity),
        empathy=Grade(model.empathy),
        reason=model.reason,
        rated_at=model.rated_at,
        model=model.model,
    )


class PostgresCommunicationRatingRepository(CommunicationRatingRepository):
    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory

    def get(self, call_id: str) -> CommunicationRating | None:
        with self._session_factory() as session:
            model = session.get(CommunicationRatingModel, call_id)
            return None if model is None else rating_from_row(model)

    def save(self, rating: CommunicationRating) -> None:
        save_row(
            self._session_factory,
            CommunicationRatingModel(
                call_id=rating.call_id,
                overall=rating.overall.value,
                politeness=rating.politeness.value,
                clarity=rating.clarity.value,
                empathy=rating.empathy.value,
                reason=rating.reason,
                model=rating.model,
                rated_at=rating.rated_at,
            ),
        )

    def unrated_call_ids(self, ended_before: float, limit: int) -> list[str]:
        conversation = ConversationModel
        query = (
            select(conversation.call_id)
            .where(conversation.status == ConversationStatus.COMPLETED.value)
            .where(conversation.end_time.is_not(None))
            .where(conversation.end_time < ended_before)
            .where(exists().where(UtteranceModel.call_id == conversation.call_id))
            .where(
                ~exists().where(CommunicationRatingModel.call_id == conversation.call_id)
            )
            .order_by(conversation.start_time, conversation.call_id)
            .limit(limit)
        )
        with self._session_factory() as session:
            return list(session.scalars(query))
