"""Audit probes (read-only against the repo; in-memory app; synthetic data).

Each test PRINTS what it observed (marker "PROBE") and asserts the observed
behaviour, so a pass means "the behaviour described in the report was seen".
"""
import os

os.environ["APP_ENV_FILE"] = ""
os.environ["AUTH_SECRET_KEY"] = "audit-probe-secret-key-0123456789abcdef-xyz"
os.environ["PLIVO_AUTH_TOKEN"] = "audit-probe-plivo-token-0123456789"
os.environ["PLIVO_PUBLIC_BASE_URL"] = "https://example.test"
os.environ["PLIVO_STREAM_BASE_URL"] = "wss://example.test"
os.environ["PLIVO_ICR_DIAL_TARGETS"] = "+910000000000"

import concurrent.futures
import time
import uuid

import jwt
import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.api.app_factory import create_app
from app.api.wiring import build_api_services
from app.domain.user import User, UserRole
from app.security.jwt import create_access_token
from app.security.password import hash_password
from app.telephony.plivo.signature import compute_signature

SECRET = os.environ["AUTH_SECRET_KEY"]


class _NoComplaints:
    def detect(self, conversation):
        return []


class _Sentiment:
    def analyze(self, conversation):
        from app.ai.sentiment.provider import SentimentLabel, SentimentResult

        return SentimentResult(SentimentLabel.NEUTRAL, 0.5, "probe")


class _NoQuestions:
    def generate(self, context):
        return None


def _user(role: UserRole, name: str, password: str = "probe-password-123") -> User:
    return User(
        user_id=f"{name}-id",
        email=f"{name}@example.com",
        password_hash=hash_password(password),
        role=role,
        is_active=True,
        created_at=time.time(),
    )


@pytest.fixture()
def env():
    services = build_api_services(_NoComplaints(), _Sentiment(), _NoQuestions())
    app = create_app(services)
    users = {
        "icr_a": _user(UserRole.ICR, "icr-a"),
        "icr_b": _user(UserRole.ICR, "icr-b"),
        "sup": _user(UserRole.SUPERVISOR, "sup"),
        "admin": _user(UserRole.ADMIN, "admin"),
    }
    for u in users.values():
        app.state.services.user_repository.save(u)
    clients = {
        k: TestClient(app, raise_server_exceptions=False,
                      headers={"Authorization": f"Bearer {create_access_token(u)}"})
        for k, u in users.items()
    }
    clients["anon"] = TestClient(app, raise_server_exceptions=False)
    return app, users, clients


def _utt(i, transcript="Customer says the brakes squeak.", **kw):
    d = {
        "utterance_id": f"u-{uuid.uuid4().hex}",
        "transcript": transcript,
        "speaker_role": "CUSTOMER",
        "languages": ["en"],
        "start_time": float(i),
        "end_time": float(i) + 1,
    }
    d.update(kw)
    return d


# ---------------------------------------------------------------- call ids
def test_call_id_squatting_blocks_next_server_number(env):
    app, users, c = env
    # ICR A creates a call with an id equal to the next server-generated number.
    r = c["icr_a"].post("/api/v1/calls", json={"call_id": "CALL-000001"})
    print("PROBE squat create", r.status_code)
    assert r.status_code == 201
    # ICR B starts a call normally: the server hands out CALL-000001 again.
    r2 = c["icr_b"].post("/api/v1/calls", json={})
    print("PROBE next normal call", r2.status_code, r2.text[:120])
    assert r2.status_code == 409


def test_call_id_unvalidated(env):
    app, users, c = env
    odd = ["x" * 20000, "../../etc/passwd", "CALL-கா", " ", "a?b#c"]
    out = {}
    for cid in odd:
        r = c["icr_a"].post("/api/v1/calls", json={"call_id": cid})
        out[cid[:20]] = r.status_code
    print("PROBE odd call ids", out)
    assert out["x" * 20] == 201 and out["../../etc/passwd"] == 201


def test_client_controlled_start_time(env):
    app, users, c = env
    r = c["icr_a"].post("/api/v1/calls", json={"call_id": "t-future", "start_time": 4102444800})
    r2 = c["icr_a"].post("/api/v1/calls", json={"call_id": "t-neg", "start_time": -1e12})
    print("PROBE start_time future/negative", r.status_code, r2.status_code)
    assert r.status_code == 201 and r2.status_code == 201


# ---------------------------------------------------------------- access control
def test_icr_b_can_act_on_icr_a_live_call(env):
    app, users, c = env
    assert c["icr_a"].post("/api/v1/calls", json={"call_id": "a-call"}).status_code == 201
    read = c["icr_b"].get("/api/v1/calls/a-call").status_code
    inject = c["icr_b"].post("/api/v1/calls/a-call/utterances", json=_utt(1)).status_code
    ticket = c["icr_b"].post("/api/v1/calls/a-call/live-token").status_code
    hold = c["icr_b"].post("/api/v1/calls/a-call/hold", json={}).status_code
    resume = c["icr_b"].post("/api/v1/calls/a-call/resume", json={}).status_code
    complete = c["icr_b"].post("/api/v1/calls/a-call/complete", json={}).status_code
    print("PROBE icr_b on icr_a call read/inject/ticket/hold/resume/complete",
          read, inject, ticket, hold, resume, complete)
    assert (read, inject, ticket, complete) == (200, 200, 200, 200)


def test_role_boundaries(env):
    app, users, c = env
    checks = {
        "icr->admin users": c["icr_a"].get("/api/v1/admin/users").status_code,
        "icr->audit log": c["icr_a"].get("/api/v1/admin/audit-log").status_code,
        "icr->reports": c["icr_a"].get("/api/v1/reports/complaints").status_code,
        "icr->escalations": c["icr_a"].get("/api/v1/escalations").status_code,
        "icr->price list": c["icr_a"].get("/api/v1/price-list").status_code,
        "sup->admin users": c["sup"].get("/api/v1/admin/users").status_code,
        "admin->start call": c["admin"].post("/api/v1/calls", json={}).status_code,
        "anon->calls": c["anon"].get("/api/v1/calls").status_code,
        "anon->metrics": c["anon"].get("/metrics").status_code,
        "anon->ready": c["anon"].get("/health/ready").status_code,
    }
    print("PROBE role boundaries", checks)
    assert checks["icr->admin users"] == 403 and checks["anon->calls"] == 401
    assert checks["admin->start call"] == 403
    assert checks["anon->metrics"] == 200  # open when METRICS_TOKEN is unset


def test_admin_reads_live_call_refused(env):
    app, users, c = env
    c["icr_a"].post("/api/v1/calls", json={"call_id": "live-x"})
    r = c["admin"].get("/api/v1/calls/live-x")
    print("PROBE admin reads live call", r.status_code)
    assert r.status_code == 403


# ---------------------------------------------------------------- tokens
def test_forged_and_misused_tokens(env):
    app, users, c = env
    now = int(time.time())
    a = users["icr_a"]
    cases = {
        "alg none": jwt.encode({"sub": a.user_id, "iat": now, "exp": now + 60}, key="", algorithm="none"),
        "wrong key": jwt.encode({"sub": a.user_id, "iat": now, "exp": now + 60}, "x" * 40, algorithm="HS256"),
        "expired": jwt.encode({"sub": a.user_id, "iat": now - 120, "exp": now - 60}, SECRET, algorithm="HS256"),
        "purpose stream": jwt.encode({"sub": a.user_id, "purpose": "telephony_stream", "iat": now, "exp": now + 60}, SECRET, algorithm="HS256"),
        "no exp": jwt.encode({"sub": a.user_id, "iat": now}, SECRET, algorithm="HS256"),
        "sub int": jwt.encode({"sub": 5, "iat": now, "exp": now + 60}, SECRET, algorithm="HS256"),
    }
    out = {}
    for name, tok in cases.items():
        r = c["anon"].get("/api/v1/calls", headers={"Authorization": f"Bearer {tok}"})
        out[name] = r.status_code
    print("PROBE forged tokens", out)
    assert all(v == 401 for k, v in out.items() if k != "no exp")
    # A token with no exp claim is accepted (PyJWT only checks exp when present);
    # only tokens signed with the server key can lack it.
    print("PROBE token without exp accepted:", out["no exp"])


def test_token_survives_logout_until_expiry(env):
    app, users, c = env
    # There is no server-side logout/revocation endpoint.
    r = c["icr_a"].post("/api/v1/auth/logout")
    print("PROBE logout endpoint", r.status_code)
    assert r.status_code in (404, 405)


# ---------------------------------------------------------------- input limits
def test_oversized_transcript_and_languages(env):
    app, users, c = env
    c["icr_a"].post("/api/v1/calls", json={"call_id": "big"})
    big = "brake " * (2 * 1024 * 1024 // 6)  # ~2 MB
    r = c["icr_a"].post("/api/v1/calls/big/utterances", json=_utt(1, transcript=big))
    langs = c["icr_a"].post("/api/v1/calls/big/utterances",
                            json=_utt(3, languages=["en"] * 5000))
    print("PROBE 2MB transcript", r.status_code, "5000 languages", langs.status_code)
    assert r.status_code == 200


def test_utterance_to_completed_call(env):
    app, users, c = env
    c["icr_a"].post("/api/v1/calls", json={"call_id": "done"})
    c["icr_a"].post("/api/v1/calls/done/complete", json={})
    r = c["icr_a"].post("/api/v1/calls/done/utterances", json=_utt(5))
    print("PROBE utterance to completed call", r.status_code, r.text[:100])


def test_complete_with_end_before_start(env):
    app, users, c = env
    c["icr_a"].post("/api/v1/calls", json={"call_id": "neg-dur", "start_time": 1000})
    r = c["icr_a"].post("/api/v1/calls/neg-dur/complete", json={"end_time": 10})
    print("PROBE end before start", r.status_code)
    assert r.status_code in (409, 422)


def test_unicode_and_control_characters(env):
    app, users, c = env
    c["icr_a"].post("/api/v1/calls", json={"call_id": "uni"})
    samples = {
        "tamil": "வணக்கம் brake problem iruku",
        "hindi": "नमस्ते gaadi ka brake",
        "zwj": "bra‍ke​",
        "emoji": "\U0001F697 brake",
        "nul": "brake\x00squeak",
        "rtl override": "‮brake",
    }
    out = {}
    for i, (k, v) in enumerate(samples.items()):
        r = c["icr_a"].post("/api/v1/calls/uni/utterances", json=_utt(i * 2, transcript=v))
        out[k] = r.status_code
    got = c["icr_a"].get("/api/v1/calls/uni").json()
    stored = [u["transcript"] for u in got["utterances"]]
    print("PROBE unicode statuses", out)
    print("PROBE tamil round-trip ok:", samples["tamil"] in stored, "nul stored:", any("\x00" in s for s in stored))


# ---------------------------------------------------------------- websockets
def test_live_ws_ticket_rules(env):
    app, users, c = env
    c["icr_a"].post("/api/v1/calls", json={"call_id": "ws-call"})
    c["icr_a"].post("/api/v1/calls", json={"call_id": "ws-other"})
    t = c["icr_b"].post("/api/v1/calls/ws-call/live-token").json()["token"]
    results = {}
    # no ticket
    with c["anon"].websocket_connect("/api/v1/calls/ws-call/live") as ws:
        try:
            ws.receive_text()
        except WebSocketDisconnect as e:
            results["no ticket"] = e.code
    # ticket for another call
    with c["anon"].websocket_connect(f"/api/v1/calls/ws-other/live?ticket={t}") as ws:
        try:
            ws.receive_text()
        except WebSocketDisconnect as e:
            results["other call"] = e.code
    # valid ticket (ICR B on ICR A's call), then reuse
    with c["anon"].websocket_connect(f"/api/v1/calls/ws-call/live?ticket={t}") as ws:
        ws.send_text('{"type":"utterance","utterance_id":"w1","transcript":"hello brake","speaker_role":"CUSTOMER","languages":["en"],"start_time":1,"end_time":2}')
        results["icr_b injects via ws"] = ws.receive_json().get("type")
    with c["anon"].websocket_connect(f"/api/v1/calls/ws-call/live?ticket={t}") as ws:
        try:
            ws.receive_text()
        except WebSocketDisconnect as e:
            results["reused ticket"] = e.code
    print("PROBE live ws", results)
    assert results["no ticket"] == 4401 and results["reused ticket"] == 4401
    assert results["icr_b injects via ws"] == "analysis"


def test_telephony_stream_token_rules(env):
    app, users, c = env
    from app.security.stream_token import create_stream_token

    c["icr_a"].post("/api/v1/calls", json={"call_id": "tel-1"})
    c["icr_a"].post("/api/v1/calls", json={"call_id": "tel-2"})
    good = create_stream_token("tel-1")
    out = {}
    for name, url in {
        "no token": "/api/v1/calls/tel-1/telephony-stream",
        "other call token": f"/api/v1/calls/tel-2/telephony-stream?token={good}",
    }.items():
        try:
            with c["anon"].websocket_connect(url) as ws:
                ws.receive_text()
        except WebSocketDisconnect as e:
            out[name] = e.code
    # The same token opens two simultaneous streams for one call.
    with c["anon"].websocket_connect(f"/api/v1/calls/tel-1/telephony-stream?token={good}") as ws1:
        with c["anon"].websocket_connect(f"/api/v1/calls/tel-1/telephony-stream?token={good}") as ws2:
            ws1.send_text("not json")
            ws2.send_text('{"event":"bogus"}')
            out["two streams same token"] = "both accepted"
    print("PROBE telephony stream", out)
    assert out["no token"] == 4401 and out["other call token"] == 4401


# ---------------------------------------------------------------- webhooks
def _signed(url, params, nonce="n1"):
    sig = compute_signature(os.environ["PLIVO_AUTH_TOKEN"], url, nonce, params)
    return {"X-Plivo-Signature-V3": sig, "X-Plivo-Signature-V3-Nonce": nonce}


def test_plivo_webhook_signature_and_replay(env):
    app, users, c = env
    url = "https://example.test/api/v1/telephony/plivo/answer"
    params = {"CallUUID": "uuid-probe-1", "From": "+919999900001", "To": "+910000000001",
              "Direction": "inbound", "CallStatus": "in-progress"}
    unsigned = c["anon"].post("/api/v1/telephony/plivo/answer", data=params)
    bad = c["anon"].post("/api/v1/telephony/plivo/answer", data=params,
                         headers={"X-Plivo-Signature-V3": "AAAA", "X-Plivo-Signature-V3-Nonce": "n1"})
    h = _signed(url, params)
    first = c["anon"].post("/api/v1/telephony/plivo/answer", data=params, headers=h)
    replay = c["anon"].post("/api/v1/telephony/plivo/answer", data=params, headers=h)
    tampered = dict(params, From="+910000000999")
    tamper = c["anon"].post("/api/v1/telephony/plivo/answer", data=tampered, headers=h)
    print("PROBE plivo unsigned/bad/first/replay/tampered",
          unsigned.status_code, bad.status_code, first.status_code, replay.status_code, tamper.status_code)
    print("PROBE replay response carries stream token:", "token=" in replay.text)
    assert unsigned.status_code == 403 and bad.status_code == 403 and tamper.status_code == 403
    assert first.status_code == 200 and replay.status_code == 200
    # Same nonce for a different CallUUID? (new call each time)
    p2 = dict(params, CallUUID="uuid-probe-2")
    second_call = c["anon"].post("/api/v1/telephony/plivo/answer", data=p2, headers=_signed(url, p2))
    print("PROBE same nonce, new CallUUID", second_call.status_code)


# ---------------------------------------------------------------- login throttle
def test_login_throttle_sequential_and_parallel(env):
    app, users, c = env
    email = users["icr_a"].email
    seq = [c["anon"].post("/api/v1/auth/login", json={"email": email, "password": "wrong-pass-1"}).status_code
           for _ in range(7)]
    print("PROBE sequential wrong logins", seq)
    assert seq[:5] == [401] * 5 and seq[5] == 429
    # parallel burst against a second account
    email2 = users["icr_b"].email

    def attempt(_):
        return c["anon"].post("/api/v1/auth/login",
                              json={"email": email2, "password": "wrong-pass-2"}).status_code

    with concurrent.futures.ThreadPoolExecutor(max_workers=20) as pool:
        par = list(pool.map(attempt, range(20)))
    print("PROBE parallel burst: 401s =", par.count(401), "429s =", par.count(429))


def test_login_lockout_blocks_real_user(env):
    app, users, c = env
    email = users["sup"].email
    for _ in range(5):
        c["anon"].post("/api/v1/auth/login", json={"email": email, "password": "attacker-guess"})
    ok = c["anon"].post("/api/v1/auth/login", json={"email": email, "password": "probe-password-123"})
    print("PROBE correct password after 5 attacker failures", ok.status_code)
    assert ok.status_code == 429


def test_password_policy(env):
    app, users, c = env
    r = c["admin"].post("/api/v1/admin/users", json={"email": "weak@example.com", "password": "password",
                                                     "role": "ICR"})
    r2 = c["admin"].post("/api/v1/admin/users", json={"email": "weak2@example.com", "password": "12345678",
                                                      "role": "ICR"})
    print("PROBE weak passwords accepted", r.status_code, r2.status_code)


# ---------------------------------------------------------------- headers / errors
def test_security_headers_and_cors(env):
    app, users, c = env
    r = c["anon"].get("/health/live")
    names = ["content-security-policy", "x-frame-options", "x-content-type-options",
             "referrer-policy", "strict-transport-security"]
    print("PROBE api security headers", {n: r.headers.get(n) for n in names})
    pre = c["anon"].options("/api/v1/calls", headers={"Origin": "https://evil.test",
                                                       "Access-Control-Request-Method": "GET"})
    print("PROBE CORS evil origin", pre.status_code, pre.headers.get("access-control-allow-origin"))
    assert pre.headers.get("access-control-allow-origin") is None


def test_unknown_error_does_not_leak(env):
    app, users, c = env
    r = c["icr_a"].post("/api/v1/calls", content=b"{bad json", headers={"Content-Type": "application/json"})
    print("PROBE malformed json", r.status_code, r.text[:160])
    assert r.status_code == 422
