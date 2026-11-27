"""Removing calls for good: when they are older than CALL_RETENTION_DAYS (a
background job), or because a customer asked for their data to be erased
(`python -m app.cli erase-customer`).

Everything stored about a call goes (see
app.infrastructure.database.repositories.call_erasure): its transcript,
the customer and number it was linked to, summaries and texts sent, alerts,
ratings, escalation, complaints, learning records, AI-log prompts, its
encrypted recording on this server and the copies off the server. What is
not reached: database backups already taken (they expire after
BACKUP_RETENTION_DAYS) and the CRM, which is another system.
"""

import logging
import time
from collections.abc import Callable, Iterable, Sequence
from pathlib import Path
from typing import Protocol

from app.infrastructure.database.repositories.call_erasure import ErasedCalls
from app.services.object_storage import ObjectStorage

logger = logging.getLogger(__name__)

SECONDS_PER_DAY = 86400.0
# Calls removed per retention run; the rest wait for the next one.
RETENTION_BATCH = 200


class CallErasureStore(Protocol):
    def completed_before(self, cutoff: float, limit: int) -> list[str]: ...

    def calls_of_customer(
        self, caller_numbers: Sequence[str] = (), customer_id: str | None = None
    ) -> list[str]: ...

    def erase(self, call_ids: Iterable[str]) -> ErasedCalls: ...


class CallErasureService:
    def __init__(
        self,
        store: CallErasureStore,
        recording_dir: str | Path | None = None,
        storage: ObjectStorage | None = None,
        retention_days: float = 0.0,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._store = store
        self._recording_dir = None if recording_dir is None else Path(recording_dir)
        self._storage = storage
        self._retention_days = retention_days
        self._clock = clock

    @property
    def retention_days(self) -> float:
        return self._retention_days

    def calls_of_customer(
        self, caller_numbers: Sequence[str] = (), customer_id: str | None = None
    ) -> list[str]:
        return self._store.calls_of_customer(caller_numbers, customer_id)

    def erase_calls(self, call_ids: Iterable[str]) -> ErasedCalls:
        """Remove the calls from the database, then their recording files
        and off-site copies. A file or copy that cannot be removed is
        logged; the database rows are gone either way."""
        erased = self._store.erase(call_ids)
        for file_name in erased.recording_files:
            if self._recording_dir is None:
                break
            # The bare name only: never a path out of the recordings folder.
            path = self._recording_dir / Path(file_name).name
            try:
                path.unlink(missing_ok=True)
            except OSError:
                logger.exception("Could not remove the recording file of an erased call")
        for key in erased.archive_keys:
            if self._storage is None:
                logger.warning(
                    "An erased call has a copy off the server, but no storage is configured "
                    "to remove it from"
                )
                break
            try:
                self._storage.delete(key)
            except Exception:
                logger.exception("Could not remove an off-site copy of an erased call")
        if erased.call_ids:
            logger.info(
                "Erased %d calls (%d recordings, %d off-site copies)",
                len(erased.call_ids),
                len(erased.recording_files),
                len(erased.archive_keys),
            )
        return erased

    def purge_expired(self) -> int:
        """Erase the completed calls older than the retention period, at
        most RETENTION_BATCH per run. Does nothing when retention is off."""
        if self._retention_days <= 0:
            return 0
        cutoff = self._clock() - self._retention_days * SECONDS_PER_DAY
        call_ids = self._store.completed_before(cutoff, RETENTION_BATCH)
        return len(self.erase_calls(call_ids).call_ids)
