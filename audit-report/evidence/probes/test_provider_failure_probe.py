import os
os.environ["APP_ENV_FILE"] = ""
os.environ["AUTH_SECRET_KEY"] = "audit-probe-secret-key-0123456789abcdef-xyz"
import time
from fastapi.testclient import TestClient
from app.api.app_factory import create_app
from app.api.wiring import build_api_services
from app.domain.user import User, UserRole
from app.security.jwt import create_access_token

class Boom:
    def detect(self, c): raise RuntimeError("LLM down")
class S:
    def analyze(self, c):
        from app.ai.sentiment.provider import SentimentLabel, SentimentResult
        return SentimentResult(SentimentLabel.NEUTRAL, 0.5, "x")
class Q:
    def generate(self, c): return None

def test_llm_failure_mid_utterance():
    app = create_app(build_api_services(Boom(), S(), Q()))
    u = User("i", "i@example.com", "h", UserRole.ICR, True, time.time())
    app.state.services.user_repository.save(u)
    c = TestClient(app, raise_server_exceptions=False, headers={"Authorization": f"Bearer {create_access_token(u)}"})
    c.post("/api/v1/calls", json={"call_id": "f1"})
    body = {"utterance_id": "x1", "transcript": "brake noise", "speaker_role": "CUSTOMER", "languages": ["en"], "start_time": 1, "end_time": 2}
    r1 = c.post("/api/v1/calls/f1/utterances", json=body)
    stored = len(c.get("/api/v1/calls/f1").json()["utterances"])
    r2 = c.post("/api/v1/calls/f1/utterances", json=body)
    comp = c.post("/api/v1/calls/f1/complete", json={})
    print("PROBE llm down: first", r1.status_code, "stored lines", stored, "retry", r2.status_code, "complete", comp.status_code)
