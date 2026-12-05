"""Limits password guessing. Counts are kept in the live state store (Redis
when several instances run), so every instance enforces the same limits.

Three counts of failed sign-ins, each for LOGIN_FAILURE_WINDOW_SECONDS
from its first failure:

- one email from one address (LOGIN_MAX_FAILURES_PER_EMAIL): someone
  guessing one account's password. It locks only that address out of that
  account, so whoever does it cannot lock the real user out from elsewhere;
- one email from any address (LOGIN_MAX_FAILURES_PER_ACCOUNT): guessing
  spread over many addresses. Higher, so it takes many addresses to lock
  the real user out;
- one address, any email (LOGIN_MAX_FAILURES_PER_ADDRESS): one address
  trying many accounts.

An address the user has signed in from (in the last
LOGIN_KNOWN_ADDRESS_DAYS) is a known address for that account: its attempts
skip the account-wide count. Someone who guesses from many addresses can
then lock the account only for addresses it was never used from; the real
user at their usual office or home still gets in. The other two counts
apply to known addresses as to any.

An attempt is counted BEFORE its password is checked, in one atomic step
per count, and refused when that goes over a limit: requests sent at the
same moment cannot all slip past a check that has not seen the others'
failures yet (the password check takes a while). A correct password then
takes its attempt back; a refused attempt never counts.
"""

import hashlib
import logging
from dataclasses import dataclass

from app.services.live_state_store import LiveStateStore

logger = logging.getLogger(__name__)

# What stands in for the address when a request has none.
_NO_ADDRESS = "unknown"


@dataclass(frozen=True)
class LoginLimits:
    max_failures_per_email: int = 5
    max_failures_per_address: int = 20
    max_failures_per_account: int = 30
    window_seconds: float = 900.0
    # How long an address the user signed in from stays known; 0: never.
    known_address_seconds: float = 30 * 86400.0


class LoginAttempt:
    """One sign-in attempt that was let through. Its failure is already
    counted; call succeeded() when the password was right."""

    def __init__(
        self,
        store: LiveStateStore | None,
        keys: tuple[str, ...] = (),
        known_key: str | None = None,
        known_seconds: float = 0.0,
    ) -> None:
        self._store = store
        self._keys = keys
        self._known_key = known_key
        self._known_seconds = known_seconds

    def succeeded(self) -> None:
        """A correct password: this attempt was no failure. The email's
        failures from this address are cleared too; those from other
        addresses, and the address's on other accounts, stay (one known
        password must not let anyone keep guessing others)."""
        if self._store is None:
            return
        try:
            pair, *others = self._keys
            self._store.delete(pair)
            for key in others:
                self._store.decrement(key)
        except Exception:
            logger.exception("Could not clear sign-in failures")
        if self._known_key is not None and self._known_seconds > 0:
            try:
                # Kept for known_seconds from the latest sign-in.
                self._store.set_json(self._known_key, True, ttl_seconds=self._known_seconds)
            except Exception:
                logger.exception("Could not remember a sign-in address")


class LoginThrottle:
    def __init__(self, store: LiveStateStore, limits: LoginLimits = LoginLimits()) -> None:
        self._store = store
        self._limits = limits

    def attempt(self, email: str, address: str | None) -> LoginAttempt | None:
        """Count a sign-in attempt; None when it must be refused (too many
        failures). If the store cannot be reached the attempt is let
        through (and logged): an outage must not lock everyone out."""
        known_key = None if address is None else _known_key(email, address)
        counted: list[str] = []
        try:
            counts = [(_pair_key(email, address), self._limits.max_failures_per_email)]
            if known_key is None or self._store.get_json(known_key) is None:
                counts.append((_email_key(email), self._limits.max_failures_per_account))
            if address is not None:
                counts.append((_address_key(address), self._limits.max_failures_per_address))
            over = False
            for key, limit in counts:
                count = self._store.increment(key, self._limits.window_seconds)
                counted.append(key)
                over = over or count > limit
            if over:
                for key in counted:
                    self._store.decrement(key)
                return None
        except Exception:
            logger.exception("Could not count a sign-in attempt; allowing it")
            return LoginAttempt(None)
        return LoginAttempt(
            self._store, tuple(counted), known_key, self._limits.known_address_seconds
        )

    @property
    def window_seconds(self) -> float:
        return self._limits.window_seconds


def _digest(email: str) -> str:
    # Hashed: the store never holds the address itself.
    return hashlib.sha256(email.strip().lower().encode("utf-8")).hexdigest()


def _pair_key(email: str, address: str | None) -> str:
    return f"login_failures:email_address:{_digest(email)}:{address or _NO_ADDRESS}"


def _email_key(email: str) -> str:
    return f"login_failures:email:{_digest(email)}"


def _known_key(email: str, address: str) -> str:
    return f"login_known:{_digest(email)}:{address}"


def _address_key(address: str) -> str:
    return f"login_failures:address:{address}"
