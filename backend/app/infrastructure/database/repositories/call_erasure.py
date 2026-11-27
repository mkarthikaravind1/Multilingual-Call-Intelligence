"""Removing calls from the database: everything stored about them, in one
transaction (see app.services.call_erasure for the files and copies
outside it).

Kept on purpose: the audit log (who did what and when, by id; it has its
own retention), and accepted or rejected complaint themes, which are only
stripped of the erased calls and their example wording.
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from sqlalchemy import Table, and_, delete, func, or_, select, update
from sqlalchemy.orm import Session, sessionmaker

from app.domain.conversation import ConversationStatus
from app.domain.emerging_complaint_candidate import EmergingComplaintReviewStatus
from app.infrastructure.database import models as _models  # noqa: F401  (registers tables)
from app.infrastructure.database.base import Base

# The tables keyed by call_id, children before their parents. A call's own
# row (conversations) goes last.
CALL_TABLES = (
    "utterances",
    "complaint_coverages",
    "conversation_coverages",
    "post_call_summaries",
    "call_customers",
    "customer_summary_deliveries",
    "call_alerts",
    "communication_ratings",
    "escalations",
    "question_outcomes",
    "learning_feedback",
    "learning_evidence",
    "improvement_usages",
    "learning_observations",
    "recording_plays",
    "call_recordings",
    "transcript_archives",
    "ai_inference_log",
    "complaint_lifecycle_records",
    "conversations",
)
# What a kept complaint theme says instead of example wording that may have
# come from an erased call.
REMOVED_EVIDENCE = "(examples removed when a customer's data was erased)"
# Ids are deleted this many at a time (a long IN list is slow).
_CHUNK = 500


@dataclass(frozen=True)
class ErasedCalls:
    call_ids: tuple[str, ...] = ()
    # Encrypted recording files on this server, by file name.
    recording_files: tuple[str, ...] = ()
    # Copies off the server (recordings and transcripts), by object key.
    archive_keys: tuple[str, ...] = ()


def _table(name: str) -> Table:
    return Base.metadata.tables[name]


class PostgresCallErasure:
    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory

    def completed_before(self, cutoff: float, limit: int) -> list[str]:
        """Completed calls that ended (or, without an end, started) before
        cutoff, oldest first."""
        calls = _table("conversations")
        ended = func.coalesce(calls.c.end_time, calls.c.start_time)
        with self._session_factory() as session:
            return list(
                session.scalars(
                    select(calls.c.call_id)
                    .where(calls.c.status == ConversationStatus.COMPLETED.value)
                    .where(ended < cutoff)
                    .order_by(ended, calls.c.call_id)
                    .limit(limit)
                )
            )

    def calls_of_customer(
        self, caller_numbers: Sequence[str] = (), customer_id: str | None = None
    ) -> list[str]:
        """Every call linked to the customer: by the number they called
        from or were called on, or by their CRM customer id."""
        customers = _table("call_customers")
        deliveries = _table("customer_summary_deliveries")
        complaints = _table("complaint_lifecycle_records")
        found: set[str] = set()
        with self._session_factory() as session:
            if caller_numbers:
                found.update(
                    session.scalars(
                        select(customers.c.call_id).where(
                            customers.c.caller_number.in_(list(caller_numbers))
                        )
                    )
                )
            if customer_id:
                for table in (customers, deliveries, complaints):
                    found.update(
                        session.scalars(
                            select(table.c.call_id).where(table.c.customer_id == customer_id)
                        )
                    )
        return sorted(found)

    def erase(self, call_ids: Iterable[str]) -> ErasedCalls:
        ids = list(dict.fromkeys(call_ids))
        if not ids:
            return ErasedCalls()
        recordings = _table("call_recordings")
        transcripts = _table("transcript_archives")
        with self._session_factory() as session, session.begin():
            files: list[str] = []
            keys: list[str] = []
            for chunk in _chunks(ids):
                for file_name, archive_key in session.execute(
                    select(recordings.c.file_name, recordings.c.archive_key).where(
                        recordings.c.call_id.in_(chunk)
                    )
                ):
                    files.append(file_name)
                    if archive_key:
                        keys.append(archive_key)
                keys.extend(
                    key
                    for key in session.scalars(
                        select(transcripts.c.archive_key).where(transcripts.c.call_id.in_(chunk))
                    )
                    if key
                )
                self._delete_rows(session, chunk)
            self._strip_themes(session, set(ids))
        return ErasedCalls(tuple(ids), tuple(files), tuple(keys))

    @staticmethod
    def _delete_rows(session: Session, chunk: list[str]) -> None:
        records = _table("complaint_lifecycle_records")
        events = _table("complaint_lifecycle_events")
        observations = _table("learning_observations")
        feedback = _table("learning_feedback")
        session.execute(
            delete(events).where(
                events.c.complaint_id.in_(
                    select(records.c.complaint_id).where(records.c.call_id.in_(chunk))
                )
            )
        )
        session.execute(
            delete(feedback).where(
                or_(
                    feedback.c.call_id.in_(chunk),
                    feedback.c.observation_id.in_(
                        select(observations.c.observation_id).where(
                            observations.c.call_id.in_(chunk)
                        )
                    ),
                )
            )
        )
        for name in CALL_TABLES:
            table = _table(name)
            session.execute(delete(table).where(table.c.call_id.in_(chunk)))

    @staticmethod
    def _strip_themes(session: Session, erased: set[str]) -> None:
        """Complaint themes list the calls they were found in and quote
        them. One still waiting for review is dropped (a later search finds
        it again from the calls that remain); a reviewed one keeps its name
        but loses the erased calls and its example wording."""
        themes = _table("emerging_complaint_candidates")
        for candidate_id, call_ids, status in session.execute(
            select(themes.c.candidate_id, themes.c.call_ids, themes.c.status)
        ).all():
            if not erased.intersection(call_ids or ()):
                continue
            if status == EmergingComplaintReviewStatus.PENDING_REVIEW.value:
                session.execute(delete(themes).where(themes.c.candidate_id == candidate_id))
                continue
            session.execute(
                update(themes)
                .where(and_(themes.c.candidate_id == candidate_id))
                .values(
                    call_ids=[call_id for call_id in call_ids if call_id not in erased],
                    evidence=[REMOVED_EVIDENCE],
                )
            )


def _chunks(ids: list[str]) -> Iterable[list[str]]:
    for start in range(0, len(ids), _CHUNK):
        yield ids[start : start + _CHUNK]
