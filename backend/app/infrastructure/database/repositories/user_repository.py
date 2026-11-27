from sqlalchemy import select, update
from sqlalchemy.orm import Session, sessionmaker

from app.domain.user import User, UserRole
from app.domain.user_repository import UserRepository
from app.infrastructure.database.models import UserModel
from app.infrastructure.database.repositories._saving import save_row


def _to_domain(model: UserModel) -> User:
    return User(
        user_id=model.user_id,
        email=model.email,
        password_hash=model.password_hash,
        role=UserRole(model.role),
        is_active=model.is_active,
        created_at=model.created_at,
        password_changed_at=model.password_changed_at,
        display_name=model.display_name,
        location_id=model.location_id,
        dial_target=model.dial_target,
        token_version=model.token_version,
    )


def _to_model(user: User) -> UserModel:
    return UserModel(
        user_id=user.user_id,
        email=user.email,
        password_hash=user.password_hash,
        role=user.role.value,
        is_active=user.is_active,
        created_at=user.created_at,
        password_changed_at=user.password_changed_at,
        display_name=user.display_name,
        location_id=user.location_id,
        dial_target=user.dial_target,
        # token_version is left out on purpose: merge() then leaves the
        # stored value alone, so saving an older copy of the user cannot
        # undo a sign-out. Only end_sessions() changes it; a new row gets 0.
    )


class PostgresUserRepository(UserRepository):
    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory

    def save(self, user: User) -> None:
        save_row(self._session_factory, _to_model(user))

    def get_by_id(self, user_id: str) -> User | None:
        with self._session_factory() as session:
            model = session.get(UserModel, user_id)
            return None if model is None else _to_domain(model)

    def get_by_email(self, email: str) -> User | None:
        with self._session_factory() as session:
            model = session.scalar(select(UserModel).where(UserModel.email == email))
            return None if model is None else _to_domain(model)

    def list_all(self) -> tuple[User, ...]:
        with self._session_factory() as session:
            models = session.scalars(select(UserModel).order_by(UserModel.created_at)).all()
            return tuple(_to_domain(model) for model in models)

    def end_sessions(self, user_id: str) -> None:
        with self._session_factory() as session, session.begin():
            session.execute(
                update(UserModel)
                .where(UserModel.user_id == user_id)
                .values(token_version=UserModel.token_version + 1)
            )
