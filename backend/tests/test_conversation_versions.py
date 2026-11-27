"""Stage 6 of the security and quality fixes (audit-report/, BUG-03 and
BUG-07): a call saved from an out-of-date copy is refused instead of
deleting what another API instance saved, the change is made again on a
fresh copy, and the in-process maps stop growing."""

import gc

import pytest

from app.domain.conversation import Conversation, StaleConversationError
from app.domain.utterance import SpeakerRole, Utterance
from app.infrastructure.database.repositories.conversation_repository import (
    PostgresConversationRepository,
)
from app.services.conversation_service import SAVE_ATTEMPTS, ConversationService
from app.services.live_state_store import InMemoryLiveStateStore

from tests.test_postgresql_persistence import engine, session_factory  # noqa: F401  (fixtures)


def _line(index: int, who: str = "a") -> Utterance:
    return Utterance(
        utterance_id=f"{who}-{index}",
        transcript=f"{who} line {index}",
        speaker_role=SpeakerRole.CUSTOMER,
        languages=("en",),
        start_time=float(index),
        end_time=float(index) + 0.5,
    )


@pytest.fixture
def repo(session_factory):  # noqa: F811
    repo = PostgresConversationRepository(session_factory)
    repo.add(Conversation(call_id="c1", start_time=0.0))
    return repo


def test_a_save_from_an_out_of_date_copy_is_refused(repo):
    mine, theirs = repo.get("c1"), repo.get("c1")
    theirs.add_utterance(_line(1, "b"))
    repo.save(theirs)

    mine.add_utterance(_line(2))
    with pytest.raises(StaleConversationError):
        repo.save(mine)

    # Their line is still there; nothing of mine was written.
    assert [u.utterance_id for u in repo.get("c1").utterances] == ["b-1"]


def test_each_save_moves_the_version_on_and_the_copy_with_it(repo):
    call = repo.get("c1")
    assert call.version == 0

    call.add_utterance(_line(1))
    repo.save(call)
    call.add_utterance(_line(2))
    repo.save(call)  # the same copy, saved again: still current

    assert call.version == 2
    assert repo.get("c1").version == 2


class _ReadsEarlier:
    """A repository whose first `stale_reads` reads return the call as it
    was before - what another API instance would have read just before
    this one saved."""

    def __init__(self, repo, stale_copy, stale_reads=1):
        self._repo = repo
        self._stale = stale_copy
        self._left = stale_reads

    def get(self, call_id):
        if self._left > 0:
            self._left -= 1
            # A fresh object each time, as a real read gives.
            return _copy(self._stale)
        return self._repo.get(call_id)

    def save(self, conversation):
        self._repo.save(conversation)


def _copy(conversation: Conversation) -> Conversation:
    copy = Conversation(call_id=conversation.call_id, start_time=conversation.start_time)
    for utterance in conversation.utterances:
        copy.add_utterance(utterance)
    copy.version = conversation.version
    return copy


def test_two_instances_adding_lines_to_one_call_lose_none(repo):
    read_by_b_before_a_saved = repo.get("c1")
    instance_a = ConversationService(repo)
    instance_b = ConversationService(_ReadsEarlier(repo, read_by_b_before_a_saved))

    instance_a.add_utterance("c1", _line(1, "a"))
    instance_b.add_utterance("c1", _line(2, "b"))  # refused once, made again

    assert [u.utterance_id for u in repo.get("c1").utterances] == ["a-1", "b-2"]


def test_the_change_is_checked_again_on_the_fresh_copy(repo):
    # B read the call before A added a later line; B's line comes before A's
    # in time, so on the fresh copy it is out of order and refused, rather
    # than A's line being deleted.
    read_by_b = repo.get("c1")
    ConversationService(repo).add_utterance("c1", _line(5, "a"))

    with pytest.raises(ValueError):
        ConversationService(_ReadsEarlier(repo, read_by_b)).add_utterance("c1", _line(1, "b"))

    assert [u.utterance_id for u in repo.get("c1").utterances] == ["a-5"]


def test_it_gives_up_after_so_many_attempts(repo):
    stale = repo.get("c1")
    ConversationService(repo).add_utterance("c1", _line(1, "a"))
    always_stale = _ReadsEarlier(repo, stale, stale_reads=SAVE_ATTEMPTS)

    with pytest.raises(StaleConversationError):
        ConversationService(always_stale).add_utterance("c1", _line(2, "b"))


def test_completing_twice_from_two_instances_completes_once(repo):
    read_by_b = repo.get("c1")
    first = ConversationService(repo).complete_conversation("c1", 10.0)
    second = ConversationService(_ReadsEarlier(repo, read_by_b)).complete_conversation("c1", 20.0)

    assert first.completed_now and not second.completed_now
    assert repo.get("c1").end_time == 10.0


# ---- Maps that used to grow for ever ---------------------------------------------


def test_a_calls_lock_goes_once_nobody_uses_it(repo):
    service = ConversationService(repo)
    for index in range(3):
        service.add_utterance("c1", _line(index))

    gc.collect()

    assert len(service._locks) == 0


def test_expired_entries_are_cleared_out_without_being_read():
    now = [0.0]
    store = InMemoryLiveStateStore(clock=lambda: now[0])
    for n in range(100):
        store.increment(f"login_failures:email:{n}", 30)  # never read again
    assert len(store._values) == 100

    now[0] = 61.0
    store.set_json("something-new", 1)

    assert list(store._values) == ["something-new"]
