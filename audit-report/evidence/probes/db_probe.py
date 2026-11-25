"""PostgreSQL probes against the throwaway database mci_audit_scratch only.

DATABASE_URL must point at mci_audit_scratch (checked below)."""
import os
import sys
import threading
import time
import traceback

assert os.environ["DATABASE_URL"].rstrip("/").endswith("/mci_audit_scratch"), "refusing: not the scratch DB"
os.environ["APP_ENV_FILE"] = ""
os.environ.setdefault("AUTH_SECRET_KEY", "audit-probe-secret-key-0123456789abcdef-xyz")

from app.core.config import get_settings  # noqa: E402
from app.composition.database import build_production_repositories  # noqa: E402
from app.domain.conversation import Conversation  # noqa: E402
from app.domain.utterance import Utterance  # noqa: E402
from app.services.conversation_service import ConversationService  # noqa: E402

repos = build_production_repositories(get_settings())
conv_repo = repos.conversation


def utt(uid, text, t, role="CUSTOMER"):
    from app.domain.utterance import SpeakerRole

    return Utterance(utterance_id=uid, transcript=text, speaker_role=SpeakerRole(role),
                     languages=("en",), start_time=t, end_time=t + 1)


def attempt(name, fn):
    try:
        out = fn()
        print(f"PROBE-DB {name}: OK {out if out is not None else ''}")
    except Exception as exc:
        print(f"PROBE-DB {name}: {type(exc).__name__}: {str(exc).splitlines()[0][:160]}")


# 1. NUL byte in a transcript (accepted by the API's validation).
def nul():
    c = Conversation(call_id="db-nul", start_time=time.time())
    conv_repo.add(c)
    c.add_utterance(utt("db-nul-1", "brake\x00squeak", 1.0))
    conv_repo.save(c)


attempt("NUL byte transcript", nul)


# 2. Very long call id (20,000 chars) and path-like id.
def long_id():
    conv_repo.add(Conversation(call_id="x" * 20000, start_time=time.time()))
    return len(conv_repo.get("x" * 20000).call_id)


attempt("20k-char call_id", long_id)
attempt("path-like call_id", lambda: conv_repo.add(Conversation(call_id="../../etc/passwd", start_time=0.0)))


# 3. Large transcript (2 MB) round trip.
def big():
    c = Conversation(call_id="db-big", start_time=time.time())
    conv_repo.add(c)
    c.add_utterance(utt("db-big-1", "brake " * 350000, 1.0))
    conv_repo.save(c)
    return len(conv_repo.get("db-big").utterances[0].transcript)


attempt("2MB transcript", big)

# 4. Tamil / Hindi / emoji round trip.
def uni():
    text = "வணக்கம் नमस्ते \U0001F697 brake"
    c = Conversation(call_id="db-uni", start_time=time.time())
    conv_repo.add(c)
    c.add_utterance(utt("db-uni-1", text, 1.0))
    conv_repo.save(c)
    return conv_repo.get("db-uni").utterances[0].transcript == text


attempt("Unicode round trip equal", uni)


# 5. Lost update across two service instances (= two API processes):
# each has its own per-call lock, so concurrent writers can overwrite each other.
def lost_update():
    conv_repo.add(Conversation(call_id="db-race", start_time=0.0))
    s1 = ConversationService(conv_repo)
    s2 = ConversationService(conv_repo)
    errors = []

    def writer(svc, prefix):
        for i in range(25):
            try:
                svc.add_utterance("db-race", utt(f"{prefix}-{i}", f"{prefix} line {i}", float(i)))
            except Exception as exc:  # noqa: BLE001
                errors.append(type(exc).__name__)

    a = threading.Thread(target=writer, args=(s1, "A"))
    b = threading.Thread(target=writer, args=(s2, "B"))
    a.start(); b.start(); a.join(); b.join()
    kept = len(conv_repo.get("db-race").utterances)
    return f"50 written, {kept} kept, errors={sorted(set(errors))} x{len(errors)}"


attempt("two instances writing one call", lost_update)


# 6. Same, one service instance (one process): per-call lock should hold.
def single_instance():
    conv_repo.add(Conversation(call_id="db-race-1", start_time=0.0))
    s = ConversationService(conv_repo)

    def writer(prefix):
        for i in range(25):
            s.add_utterance("db-race-1", utt(f"{prefix}x-{i}", f"{prefix} line {i}", float(i)))

    ts = [threading.Thread(target=writer, args=(p,)) for p in "CD"]
    [t.start() for t in ts]; [t.join() for t in ts]
    return f"50 written, {len(conv_repo.get('db-race-1').utterances)} kept"


attempt("one instance writing one call", single_instance)

# 7. Duplicate create (insert-only) is rejected.
attempt("duplicate call_id insert", lambda: conv_repo.add(Conversation(call_id="db-race", start_time=0.0)))

# 8. Error text from the DB for a bad insert (does it carry SQL/params?).
try:
    c = Conversation(call_id="db-nul2", start_time=0.0)
    conv_repo.add(c)
    c.add_utterance(utt("db-nul2-1", "a\x00b", 1.0))
    conv_repo.save(c)
except Exception as exc:  # noqa: BLE001
    print("PROBE-DB error text sample:", repr(str(exc)[:200]))
