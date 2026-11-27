from dataclasses import dataclass
from enum import Enum


class UserRole(str, Enum):
    ICR = "ICR"
    SUPERVISOR = "SUPERVISOR"
    ADMIN = "ADMIN"
    # Reads reports and the finished calls behind them; takes no part in
    # calls and changes nothing.
    MANAGEMENT = "MANAGEMENT"


# Who takes calls and works on them. An admin sets the system up and a
# management user reads reports: neither answers a customer, so neither
# has a service centre or a phone to ring.
CALL_TAKING_ROLES = (UserRole.ICR, UserRole.SUPERVISOR)


@dataclass(frozen=True)
class User:
    user_id: str
    email: str
    password_hash: str
    role: UserRole
    is_active: bool
    created_at: float
    # When the password was last set by a reset; sessions signed in before
    # it no longer count. None: never reset.
    password_changed_at: float | None = None
    # The name shown on calls and reports; None: the email is shown.
    display_name: str | None = None
    # The service centre the user works at (see Location).
    location_id: str | None = None
    # Where the telephony provider reaches the user: a phone number as
    # "+<digits>", or a SIP address ("sip:name@host").
    dial_target: str | None = None
    # Raised by one when the user signs out: every token carries the number
    # it was issued under ("ver"), and one with an older number is refused,
    # so signing out ends the user's sessions on every device.
    token_version: int = 0

    @property
    def name(self) -> str:
        return self.display_name or self.email

    def __post_init__(self) -> None:
        if not self.user_id.strip():
            raise ValueError("user_id must not be empty.")

        if not self.email.strip() or "@" not in self.email:
            raise ValueError("email must be a valid, non-empty address.")

        if not self.password_hash.strip():
            raise ValueError("password_hash must not be empty.")

        if not isinstance(self.role, UserRole):
            raise TypeError(f"role must be a UserRole, got {type(self.role).__name__}.")

        if not isinstance(self.is_active, bool):
            raise TypeError(f"is_active must be a bool, got {type(self.is_active).__name__}.")

        if isinstance(self.created_at, bool) or not isinstance(self.created_at, (int, float)):
            raise TypeError(f"created_at must be a number, got {type(self.created_at).__name__}.")
        if self.created_at < 0:
            raise ValueError("created_at must not be negative.")