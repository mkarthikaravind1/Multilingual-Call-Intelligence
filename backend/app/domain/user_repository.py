from abc import ABC, abstractmethod
from dataclasses import replace

from app.domain.user import User


class UserRepository(ABC):
    @abstractmethod
    def save(self, user: User) -> None:
        raise NotImplementedError

    @abstractmethod
    def get_by_id(self, user_id: str) -> User | None:
        raise NotImplementedError

    @abstractmethod
    def get_by_email(self, email: str) -> User | None:
        raise NotImplementedError

    @abstractmethod
    def list_all(self) -> tuple[User, ...]:
        """Every user, oldest first."""
        raise NotImplementedError

    @abstractmethod
    def end_sessions(self, user_id: str) -> None:
        """Raise the user's token_version by one, in one step: every token
        issued before stops working. save() never changes token_version of
        a stored user, so saving an older copy cannot undo a sign-out."""
        raise NotImplementedError


class InMemoryUserRepository(UserRepository):
    def __init__(self) -> None:
        self._by_id: dict[str, User] = {}

    def save(self, user: User) -> None:
        stored = self._by_id.get(user.user_id)
        if stored is not None:
            # Only end_sessions changes it (see UserRepository.end_sessions).
            user = replace(user, token_version=stored.token_version)
        self._by_id[user.user_id] = user

    def get_by_id(self, user_id: str) -> User | None:
        return self._by_id.get(user_id)

    def get_by_email(self, email: str) -> User | None:
        for user in self._by_id.values():
            if user.email == email:
                return user
        return None

    def list_all(self) -> tuple[User, ...]:
        return tuple(sorted(self._by_id.values(), key=lambda user: user.created_at))

    def end_sessions(self, user_id: str) -> None:
        stored = self._by_id.get(user_id)
        if stored is not None:
            self._by_id[user_id] = replace(stored, token_version=stored.token_version + 1)
