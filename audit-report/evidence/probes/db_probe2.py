import os, threading, itertools, time
assert os.environ["DATABASE_URL"].rstrip("/").endswith("/mci_audit_scratch")
os.environ["APP_ENV_FILE"] = ""
from app.core.config import get_settings
from app.composition.database import build_production_repositories
from app.domain.conversation import Conversation
from app.domain.utterance import Utterance, SpeakerRole
from app.services.conversation_service import ConversationService
repo = build_production_repositories(get_settings()).conversation
clock = itertools.count(1); lk = threading.Lock()
def t():
    with lk: return float(next(clock))
def run(call_id, services):
    repo.add(Conversation(call_id=call_id, start_time=0.0)); errs = []
    def w(svc, p):
        for i in range(25):
            try:
                with lk: st = float(next(clock))
                svc.add_utterance(call_id, Utterance(f"{call_id}-{p}-{i}", f"{p} {i}", SpeakerRole.CUSTOMER, ("en",), st, st + 0.5))
            except Exception as e: errs.append(type(e).__name__)
    ts = [threading.Thread(target=w, args=(s, p)) for s, p in zip(services, "AB")]
    [x.start() for x in ts]; [x.join() for x in ts]
    print(f"PROBE-DB {call_id}: 50 attempted, {len(repo.get(call_id).utterances)} kept, errors={errs[:3]} x{len(errs)}")
s = ConversationService(repo)
run("race-one-process", [s, s])
run("race-two-processes", [ConversationService(repo), ConversationService(repo)])
