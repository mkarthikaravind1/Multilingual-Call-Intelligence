"""How many lines one person may type into calls per minute.

A line typed by hand (POST /calls/{id}/utterances, or a message on the live
view) is analysed by the AI at once, with the whole call so far: unlimited,
one account could use up the AI provider's quota for every call. The count
is kept in the live state store, so it holds across API instances."""

import logging

from app.services.live_state_store import LiveStateStore

logger = logging.getLogger(__name__)

WINDOW_SECONDS = 60.0
TOO_MANY_LINES_DETAIL = "Too many lines typed in a minute. Wait a moment and try again."


class LineRateLimit:
    def __init__(self, store: LiveStateStore, per_minute: int) -> None:
        self._store = store
        self._per_minute = per_minute

    def allow(self, user_id: str) -> bool:
        """Count one more line for this user; False when it is over the
        limit. 0 or less turns the limit off. If the store cannot be reached
        the line is let through (and logged): an outage must not stop calls."""
        if self._per_minute <= 0:
            return True
        try:
            count = self._store.increment(f"hand_lines:{user_id}", WINDOW_SECONDS)
        except Exception:
            logger.exception("Could not count a typed line; allowing it")
            return True
        return count <= self._per_minute
