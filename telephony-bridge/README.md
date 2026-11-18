# Telephony bridge

Connects an Asterisk server to the Call Intelligence backend, in place of
Plivo. Setup is in [deploy/asterisk/README.md](../deploy/asterisk/README.md).

```text
Phone → Asterisk ─ARI events→ bridge ─signed form posts→ backend
           └──── RTP audio ──→ bridge ─media WebSocket─→ backend
```

| Module | Job |
|---|---|
| `bridge/call.py` | One call: ringing, connecting, audio taps, ending |
| `bridge/app.py` | Sends Asterisk's events to the right call; recovers after a restart |
| `bridge/ari.py` | Asterisk's REST interface and event stream |
| `bridge/backend.py` | Signed requests to `/api/v1/telephony/asterisk/*` |
| `bridge/media.py` | RTP in; the backend's media-stream frames out |
| `bridge/targets.py` | Backend addresses to Asterisk dial strings |
| `bridge/config.py` | Settings from the environment |

## Settings

| Setting | Required | Meaning |
|---|---|---|
| `ARI_URL`, `ARI_USERNAME`, `ARI_PASSWORD` | Yes | Asterisk's REST interface |
| `BACKEND_URL` | Yes | The backend's address |
| `ASTERISK_BRIDGE_SECRET` | Yes | Same value as the backend's |
| `SIP_DOMAIN` | Yes | Host in executives' dial targets, `sip:1002@<SIP_DOMAIN>` |
| `TRUNK_ENDPOINT` | No | PJSIP endpoint of the SIP trunk |
| `FALLBACK_TARGETS` | No | Rung when the backend cannot be reached |
| `TEST_PHONE_MAP` | No | Phone numbers answered by softphones: `+919800000001=1001` |
| `RTP_PORT_START`, `RTP_PORT_COUNT` | No | Local UDP ports for call audio (40000, 200) |
| `HEALTH_PORT` | No | `GET /health` on 127.0.0.1 (8099) |

## Tests

```bash
python -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest -q tests
```
