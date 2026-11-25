# Project Security and Quality Audit

**Project:** Multilingual Call Intelligence (backend, frontend, telephony bridge, deployment files)
**Audited revision:** branch `call-log-rating`, commit `bbe6fbf` (25 Nov 2026), plus the two uncommitted files present at the start (`SRD-STATUS.md`, `call-log-sample.xlsx`), which were not changed.
**Audit date:** 25 Nov 2026
**Method:** OWASP ASVS 5.0 as the verification baseline and the OWASP Web Security Testing Guide as the method. Manual code review of every API route, the auth, WebSocket and telephony code, the database layer, the AI pipeline and the deployment files. Automated scans, the existing test suites, new probe tests against an in-memory copy of the app, probes against a throwaway PostgreSQL database, and the project's own isolated load test.
**Rules kept:** no application file was modified, nothing was fixed, no secret value is reproduced here, nothing was sent to Plivo, Sarvam, Groq, SMS gateways or AWS, and no test touched the real local database (only a throwaway `mci_audit_scratch` database, dropped afterwards).

Evidence is in `audit-report/evidence/`:
- `probes/`: the probe tests and their output (`probe-output.txt`).
- `scans/`: pip-audit, Bandit, npm audit, coverage, load-test and test-suite output.

---

## Part 1: Executive summary

### Overall quality

**Good, with specific gaps.** The code base is large (≈20,600 statements in `backend/app`) and unusually well tested:

- The backend suite passed in full: **3,038 passed, 0 failed**.
- Backend line coverage is **93%**.
- The telephony bridge suite passed: **96 passed**.
- Frontend lint and type-check are clean.
- Error handling around external services is deliberate: the live pipeline survives ASR failures, bad media frames and failed chunks.

The weaknesses are concentrated in a few places:

- **Concurrency across processes:** per-call locks exist only inside one process.
- **Input bounds:** transcripts, ids and lists have no maximum size.
- **A few unhandled error paths.**
- **No frontend tests at all.**

### Overall security

**Reasonable foundation, not yet production-hardened.** Several controls work and were verified by testing:

- Authentication.
- Role checks on every route.
- Webhook signature checks.
- Single-use, call-bound WebSocket tickets.
- Encrypted recordings.
- Formula-safe spreadsheet exports.
- A start-up guard that refuses unsafe production settings.

**No Critical or High vulnerability was found.**

The main exploitable weaknesses all need either a signed-in staff account or the capture of a signed request:

- Object-level authorisation between executives.
- A race in the login rate limit.
- Unlimited AI cost per request.
- Webhook replay.

Other weaknesses are configuration or compliance gaps:

- Vulnerable library versions.
- A database superuser account.
- No retention or erasure of customer transcripts.
- Missing security headers.

### Counts

| Item | Number |
|---|---|
| Confirmed functional bugs | **7** (BUG-01 … BUG-07) |
| Confirmed security vulnerabilities (exploitable, with evidence) | **8** (SEC-01 … SEC-05, SEC-09, SEC-12, SEC-15) |
| Confirmed security weaknesses (hardening, configuration, compliance) | **9** (SEC-06, SEC-07, SEC-08, SEC-10, SEC-14, SEC-17, SEC-18, SEC-20, SEC-21) |
| Potential vulnerabilities (plausible, not proven end-to-end) | **4** (SEC-11, SEC-13, SEC-16, SEC-19) |
| By severity (all 21 SEC findings) | Critical 0 · High 0 · Medium 6 · Low 9 · Informational 6 |
| Audit checks performed (Part 6, 65 rows) | **PASS 29 · FAIL 25 · NOT TESTED 11** |
| Existing automated tests | backend 3,038 passed / 0 failed; bridge 96 passed / 0 failed; frontend: no tests exist |

A PASS means the check was carried out and the control held for the inputs tried; it does not prove the control is free of defects.

---

## Part 0: Architecture and attack surface (summary)

### Components

| Component | Technology | Notes |
|---|---|---|
| Web app | React 19 + Vite, served by nginx (`frontend/nginx.conf`) | Access token kept in `sessionStorage`. No raw-HTML rendering (`dangerouslySetInnerHTML` is never used). |
| API | FastAPI 0.141 / Starlette 1.7 / uvicorn 0.54, one worker per container (`backend/main.py`, `app/api/app_factory.py`) | 18 routers under `/api/v1`, plus `/health/*` and `/metrics`. |
| Live audio | WebSocket `/api/v1/calls/{id}/telephony-stream` (Plivo or bridge media) and `/api/v1/calls/{id}/live` (browser) | Stream token (JWT, 1 h) or a single-use ticket (JWT, 60 s). |
| Telephony | Plivo XML webhooks `/telephony/plivo/{answer,dial,status}` (V3 HMAC signatures); or Asterisk + `telephony-bridge` (aiohttp) with HMAC and timestamp | Click-to-call through the bridge control API. |
| Speech | Sarvam REST (chunked) or streaming WebSocket; language ID; pyannote diarization (local torch) | 30 s httpx timeouts. |
| LLM | Groq SDK (`openai/gpt-oss-20b`, check model `gpt-oss-120b`) | SDK default timeout of 60 s per attempt, 4 retries. |
| Data | PostgreSQL 16 (SQLAlchemy 2 ORM, Alembic, 29 migrations); Redis for shared live state when scaled out | Encrypted recordings (AES-GCM) on disk; optional S3/local off-site copies, encrypted. |
| Messaging | SMS Gateway for Android (cloud relay by default) or MSG91 DLT templates | LLM-written customer summary sent by SMS. |
| Deployment | `deploy/docker-compose.prod.yml`: Caddy (TLS, HSTS) → nginx → API; Postgres, Redis, Prometheus, Alertmanager, Grafana; optional Asterisk (host network, SIP UDP 5060) | AWS EC2 single-host plan. **No access to the live environment was available.** |

### Roles

The roles are ICR (executive), SUPERVISOR, MANAGEMENT and ADMIN, defined in `app/api/security_dependencies.py`. Staff (ICR and supervisor) can open any call. Admin and management can open a call only after it has ended.

### Trust boundaries and entry points

**Internet to Caddy:**
- Browser API calls (Bearer JWT).
- Browser live WebSocket (ticket).
- Plivo webhooks (HMAC).
- Plivo media WebSocket (stream token).
- Sarvam and Groq responses coming back.

**Host network:**
- SIP and RTP to Asterisk.
- Bridge control API on `172.28.0.1` (HMAC and timestamp).

**Untrusted content that reaches the system:**
- **Caller speech:** it becomes transcript text, which goes into LLM prompts, the database, exports and customer SMS.
- **Uploaded price-list spreadsheets:** supervisor only.

---

## Part 2: Functional bugs

### BUG-01: Adding a line to a completed call returns HTTP 500

- **File:** `backend/app/api/v1/calls.py:280-288`. `ConversationAlreadyCompletedError` (`app/domain/conversation.py:61`, raised at `:132`) has no handler in `app/api/errors.py`.
- **Description:** `POST /api/v1/calls/{id}/utterances` on a completed call raises an unhandled exception. The WebSocket path hides the same error as "Analysis failed".
- **Steps to reproduce:**
  1. Start a call as an ICR.
  2. `POST /calls/{id}/complete`.
  3. `POST /calls/{id}/utterances` with any valid line.
  4. Probe `test_utterance_to_completed_call`.
- **Expected:** 409 "The call has already ended" (as `/hold` already returns).
- **Actual:** **500 Internal Server Error** (probe output: `PROBE utterance to completed call 500`).
- **Severity:** Low.
- **Recommended solution:** Register a 409 handler for `ConversationAlreadyCompletedError`. In the live WebSocket, return a specific error code instead of `INTERNAL_ERROR`.

### BUG-02: A client-chosen call id can block the next server-numbered call

- **Files:**
  - `backend/app/api/v1/schemas.py:25`: `call_id` has no format or length rule.
  - `backend/app/api/v1/calls.py:259-265`.
  - `backend/app/services/telephony_call_service.py:108-115`.
- **Description:** `POST /calls` accepts any `call_id`, including one shaped like a server number (`CALL-000123`). The number sequence (`call_number_seq`) does not know it was used. When the sequence reaches that number:
  - Any start of a call fails with 409.
  - On the telephony path, the answer webhook fails, so a real incoming call is not recorded or analysed.
- **Steps to reproduce:**
  1. ICR A: `POST /calls {"call_id":"CALL-000001"}` → 201.
  2. ICR B: `POST /calls {}`. The server picks CALL-000001 → **409** "A call already exists".
  3. Probe `test_call_id_squatting_blocks_next_server_number`.
- **Expected:** Server-numbered ids cannot be claimed by clients, or the server skips a taken number.
- **Actual:** 409 on the browser path. On the telephony path (code review), the same conflict makes the `/answer` webhook return 409 instead of the stream XML, so the phone call gets no stream and is not tracked.
- **Severity:** Medium. Any ICR can do it, and each squatted number costs one real call.
- **Recommended solution:** Stop accepting `call_id` from clients (the web app never sends it), or reject ids matching `^CALL-\d+$` and limit length and characters. In `start_call_from_provider`, retry with the next number on `ConversationAlreadyExistsError`.

### BUG-03: Transcript lines are silently lost when two API instances write the same call

- **Files:**
  - `backend/app/services/conversation_service.py:31-41`: the per-call lock is a `threading.Lock` in one process.
  - `backend/app/infrastructure/database/repositories/conversation_repository.py:139-160`: save deletes every stored line missing from the in-memory copy.
- **Description:** Each write is read → modify → save of the whole call, guarded only by an in-process lock. When two processes write the same call, the later save deletes lines the other one added. `DEPLOYMENT.md:150` documents scaling out by adding backend containers, and the media stream and the status webhook or browser can land on different instances.
- **Steps to reproduce:** `evidence/probes/db_probe2.py` against a throwaway PostgreSQL database. It runs two `ConversationService` objects (standing in for two processes) that each add 25 lines to one call.
- **Expected:** 50 lines kept, or a clear conflict error.
- **Actual:**
  - **Two processes:** 36 of 50 kept, **14 lost with no error**.
  - **One process:** all 50 accounted for (43 kept, 7 refused with an explicit ordering error, as designed).
- **Severity:** Medium today (single backend container). **High** as soon as more than one backend container serves calls.
- **Recommended solution:** Append lines with an `INSERT` per utterance instead of rewriting the call. Alternatively, use optimistic locking (a version column and `UPDATE … WHERE version = :v`) or `SELECT … FOR UPDATE` on the conversation row. Remove the delete-missing-children behaviour from the hot path.

### BUG-04: A NUL character in a transcript passes validation, then makes PostgreSQL fail

- **File:** `backend/app/api/v1/schemas.py:108` (no character rule); the save is in `conversation_repository.py`.
- **Description:** The API accepts `\x00` in a transcript. The in-memory store keeps it, but PostgreSQL rejects it (`DataError: PostgreSQL text fields cannot contain NUL (0x00) bytes`). The request then fails with 500, and the exception message logged includes the SQL statement and bound parameters (see SEC-18).
- **Steps to reproduce:** `db_probe.py`, check "NUL byte transcript". The API probe `test_unicode_and_control_characters` shows the API accepts it (200 in memory).
- **Expected:** 422 at the API boundary, or the character stripped.
- **Actual:** 500 from PostgreSQL.
- **Severity:** Low. A client must send it; ASR output will not contain it.
- **Recommended solution:** Reject or strip control characters other than tab and newline in `UtteranceRequest`. Also consider stripping bidi-override characters (U+202E is accepted today).

### BUG-05: An AI failure while saving a hand-entered line returns 500, but the line is saved

- **File:** `backend/app/services/call_workflow_service.py:192-206` (store, then analyse in one request).
- **Description:** When the LLM provider fails, `POST /utterances` returns 500 even though the line was stored. The client's natural retry then gets 409 "line sent twice".
- **Steps to reproduce:** `test_provider_failure_probe.py`. Output: `first 500 stored lines 1 retry 409`.
- **Expected:** 200 with the line stored and the analysis marked unavailable, or 503 with nothing stored.
- **Actual:** 500 with the line stored.
- **Severity:** Low.
- **Recommended solution:** Catch provider errors after the line is stored and return the stored state with an "analysis pending/failed" flag. Alternatively, make the endpoint idempotent so a resend of the same `utterance_id` returns 200.

### BUG-06: No bounds on identifiers, sizes and times from clients

- **Files:**
  - `backend/app/api/v1/schemas.py:25-28`: `call_id`, `start_time`.
  - `schemas.py:107-112`: `utterance_id`, `transcript`, `languages`.
  - `CompleteCallRequest`, `HoldRequest`.
- **Description:** The API accepts all of the following:
  - A 20,000-character `call_id`.
  - Path-like ids (`../../etc/passwd`).
  - A 2 MB transcript.
  - 5,000 language entries.
  - Start times in 2100 or at −10¹² seconds.

  PostgreSQL stores them all (`db_probe.py`). This feeds wrong data into reports (date ranges, durations), makes every later LLM request for that call huge (see SEC-03), and puts odd strings into URLs, logs and file names. The recording file name is sanitised, so this was not a path traversal.
- **Steps to reproduce:** Probes `test_call_id_unvalidated`, `test_client_controlled_start_time` and `test_oversized_transcript_and_languages`. All returned 201/200.
- **Expected:** 422 for values outside sensible bounds.
- **Actual:** Accepted and stored.
- **Severity:** Low–Medium.
- **Recommended solution:**
  - `call_id` / `utterance_id`: `max_length` 64 and `pattern ^[A-Za-z0-9._:-]+$`.
  - `transcript`: `max_length` around 4,000.
  - `languages`: `max_length` 5 and an allowed set.
  - `start_time` and `end_time`: within, say, ±1 day of server time. Better still, ignore client times (the web app already sends `null`).

### BUG-07: Unbounded in-process maps

- **Files:**
  - `backend/app/services/conversation_service.py:36-41`: `_locks` gains one entry per call id and is never pruned.
  - `backend/app/services/live_state_store.py:60-118`: `InMemoryLiveStateStore` removes expired keys only when the same key is read again.
- **Description:** Two maps grow for as long as the process runs:
  - The lock map, by one entry per call.
  - With `LIVE_STATE_STORE_PROVIDER=in_memory` (the default, used for single-host and demo setups), every distinct e-mail or IP that fails a login and every live-call ticket id. An attacker spraying random e-mails grows it without limit.
- **Steps to reproduce:** Code review. Not measured over a long run (see NOT TESTED).
- **Expected:** Bounded memory.
- **Actual:** Grows with calls handled and with sprayed logins.
- **Severity:** Low.
- **Recommended solution:** Remove the lock entry when a call completes, or use a `WeakValueDictionary`. Add a periodic sweep or max-size eviction to the in-memory store.

---

## Part 3: Security vulnerabilities

CVSS v3.1 is given only where the inputs are clear.

### SEC-01 (Medium): Any executive can read and alter any other executive's live call

- **Category:** Broken object-level authorisation (OWASP API1:2023; ASVS 5.0 V8 Authorization).
- **Affected:**
  - `backend/app/api/v1/calls.py:280-416`: utterances, hold, resume and complete use `get_current_user` only.
  - `backend/app/api/v1/live.py:27-36`: live ticket for any call.
  - `calls.py:379`: `phone_calls.hang_up(call_id)`.
- **Technical explanation:** Staff checks confirm the role but never that the call belongs to the user or their location. Any ICR can:
  - Inject transcript lines into another executive's live call (REST or WebSocket). Those lines feed AI analysis, escalations, the customer SMS summary and the audit trail.
  - Put that call on hold, resume it, or complete it.
  - Hang up the real phone call, with the Asterisk bridge.
- **Evidence:** Probe `test_icr_b_can_act_on_icr_a_live_call`: read / inject / ticket / hold / resume / complete → `200 200 200 200 200 200`. Probe `test_live_ws_ticket_rules`: ICR B's ticket for ICR A's call accepted, injected line answered with `analysis`.
- **Reproducible test:**
  1. Two ICR accounts.
  2. A starts a call.
  3. B calls the endpoints above with A's call id.
  4. Call ids are sequential (`CALL-000123`), so they are easy to guess.
- **Real-world impact:** An insider or a stolen ICR token can falsify call records, trigger false escalations, change what is texted to a customer, or cut off customers mid-call.
- **Remediation:** For mutating endpoints, require `call.executive_user_id == user.user_id`, a supervisor role, or the same location. Bind live tickets to the same rule. Decide and document whether ICRs may read other executives' calls. The SRD (item 100) says only "role-based access".
- **CVSS 3.1:** 6.3 (AV:N/AC:L/PR:L/UI:N/S:U/C:L/I:L/A:L).

### SEC-02 (Medium): The login rate limit can be bypassed by parallel requests, and lets anyone lock out any account

- **Category:** Authentication / brute force (ASVS 5.0 V6.3; WSTG-ATHN-03).
- **Affected:**
  - `backend/app/api/v1/auth.py:26-41`: check → bcrypt → record failure.
  - `backend/app/services/login_throttle.py:29-50`.
- **Technical explanation:** `locked()` is read before the slow bcrypt check, and the failure is counted after it. Requests sent together all pass the check. Separately, five wrong passwords for an e-mail lock that account for 15 minutes, whoever sends them.
- **Evidence:** Probe `test_login_throttle_sequential_and_parallel`:
  - Sequential: `[401×5, 429, 429]` (correct).
  - **Parallel burst of 20: 20× 401, 0× 429.** All 20 guesses were checked against a limit of 5.

  Probe `test_login_lockout_blocks_real_user`: after five attacker failures, the **correct** password gets 429.
- **Reproducible test:** Send N concurrent `POST /auth/login` requests with wrong passwords for one e-mail; count the 401s.
- **Impact:**
  - The guessing rate per window is multiplied by the attacker's concurrency.
  - An unauthenticated attacker who knows staff e-mails can keep them locked out, for example during shift start.
- **Remediation:**
  - Increment the counter atomically before verifying, and refuse when the new count exceeds the limit (`increment` already exists in both stores).
  - Use a progressive delay or CAPTCHA instead of a hard lock per e-mail.
  - Rate-limit at nginx or Caddy as well.

### SEC-03 (Medium): Unrestricted AI cost and resource use per request

- **Category:** Unrestricted resource consumption (OWASP API4:2023; ASVS 5.0 V2 Validation and Business Logic).
- **Affected:**
  - `backend/app/api/v1/schemas.py:108-110`: no `max_length`.
  - `backend/app/services/call_workflow_service.py:200-204`: each hand-entered line runs the full analysis synchronously.
  - No rate limiting on any endpoint except login.
- **Technical explanation:** Every `POST /calls/{id}/utterances` or live-WebSocket message runs the complete analysis (complaints, sentiment, questions, escalation; several LLM requests), each carrying the **whole transcript so far**. A single line may be megabytes long. The scheduler that limits live analysis to once every 30 s applies only to telephony audio, not to hand-entered lines.
- **Evidence:**
  - A 2 MB transcript and a 5,000-entry language list were accepted (probe `test_oversized_transcript_and_languages`).
  - The synchronous analysis per line was confirmed in code.
  - Not executed against Groq (no external calls were made).
- **Reproducible test:** As any ICR, loop `POST /utterances` with large lines on one call, and watch Groq token usage and 429s.
- **Impact:** One signed-in account (or stolen token) can use up the Groq quota (the free tier allows only a few dozen calls per day). That stops live analysis and summaries for every call, and raises costs on a paid key. It also adds memory and database load.
- **Remediation:**
  - Cap transcript length (see BUG-06).
  - Route hand-entered lines through the same `LiveAnalysisScheduler` throttle.
  - Add per-user and per-call rate limits (nginx `limit_req` or an app limiter).
  - Cap the transcript sent to the LLM (last N tokens plus summary).
- **CVSS 3.1:** 6.5 (AV:N/AC:L/PR:L/UI:N/S:U/C:N/I:N/A:H).

### SEC-04 (Low): Plivo webhooks can be replayed, and each replay hands out a fresh stream token

- **Category:** Replay / message integrity (ASVS 5.0 V4 API & Web Service; WSTG-BUSL).
- **Affected:**
  - `backend/app/telephony/plivo/signature.py:43-59`: the nonce is never remembered and there is no timestamp.
  - `backend/app/api/v1/telephony.py:68-104`.
- **Technical explanation:** The V3 signature is checked correctly: unsigned, wrong and tampered requests are rejected. But the same signed request is accepted any number of times. A repeated `/answer` returns the existing call with a **new 1-hour stream token** in the XML.
- **Evidence:** Probe `test_plivo_webhook_signature_and_replay`:
  - unsigned / bad / first / replay / tampered → `403 403 200 200 403`.
  - Replay response contains `token=`.
  - The same nonce was accepted again for a new CallUUID.
- **Precondition:** The attacker needs one signed request, for example from a proxy log, a debugging dump or a compromised intermediary. TLS prevents passive capture.
- **Impact:** With the token, audio can be streamed into that call (see SEC-05): false transcript and analysis.
- **Remediation:**
  - Remember nonces (Redis `SET NX` with TTL) and refuse repeats.
  - Do not issue a new stream token for a repeated answer of an already-streaming call.
  - Optionally restrict webhook source IPs to Plivo's ranges.

### SEC-05 (Low): Telephony stream tokens are reusable for an hour, and several streams per call are allowed

- **Category:** Session management for WebSockets (ASVS 5.0 V4.4).
- **Affected:**
  - `backend/app/security/stream_token.py:31-76`.
  - `backend/app/api/v1/telephony_ws.py:126-133`.
  - `backend/app/core/config.py:374` (`TELEPHONY_STREAM_TOKEN_TTL_SECONDS=3600`).
- **Technical explanation:** The token is bound to the call, but it is not single-use and not bound to a connection. It also travels in the URL query string, where proxy and provider logs can record it.
- **Evidence:** Probe `test_telephony_stream_token_rules`:
  - No token / wrong call → closed 4401 (good).
  - **Two simultaneous streams with the same token were both accepted.**
- **Impact:** A leaked token allows injecting audio into a live call for up to an hour.
- **Remediation:**
  - Refuse a second concurrent stream for a call (the store already tracks "stream opened").
  - Shorten the TTL to the expected time-to-connect, and keep the stream alive by the connection rather than the token.

### SEC-06 (Low): Missing HTTP security headers

- **Category:** Security misconfiguration (OWASP A05:2021; ASVS 5.0 V3 Web Frontend Security).
- **Affected:** `frontend/nginx.conf` (no `add_header` for security headers), `deploy/caddy/Caddyfile:16-20` (only HSTS), API responses.
- **Evidence:**
  - Probe `test_security_headers_and_cors`: no CSP, X-Frame-Options, X-Content-Type-Options or Referrer-Policy on API responses.
  - nginx and Caddy configs were read; the deployed site was not tested (see NOT TESTED).
- **Impact:**
  - The access token lives in `sessionStorage`, so any future XSS can steal it, and there is no CSP to limit that. **No XSS was found**: React escapes output and `dangerouslySetInnerHTML` is not used.
  - The app can be framed (clickjacking).
- **Remediation:** In nginx (or Caddy) add:
  - `Content-Security-Policy` (`default-src 'self'; connect-src 'self' wss:; frame-ancestors 'none'; object-src 'none'`).
  - `X-Content-Type-Options: nosniff`.
  - `Referrer-Policy: no-referrer`.
  - `Permissions-Policy`.
  - `server_tokens off`.

### SEC-07 (Medium): Known-vulnerable dependency versions

- **Category:** Vulnerable and outdated components (OWASP A06:2021).
- **Evidence:** `evidence/scans/pip-audit-*.json`, `npm-audit.json`.

| Package (where) | Version | Advisories | Fixed in | Applies here? |
|---|---|---|---|---|
| `cryptography` (API image, pinned) | 43.0.3 | 6 unique, incl. CVE-2024-12797 (bundled OpenSSL), CVE-2026-26007, CVE-2026-34073 | ≥ 46.0.6 (48.0.1 for the latest OpenSSL issue) | Partly. AES-GCM use is not affected by the X.509 issues, but the bundled OpenSSL is used by TLS clients (httpx to Sarvam, Groq, S3). **Upgrade.** |
| `PyJWT` (API image, pinned) | 2.10.1 | 17 unique | ≥ 2.15.0 | Mostly no: they concern JWK, PyJWKClient, asymmetric keys and detached payloads, and this app uses HS256 with a fixed algorithm list. The `crit` header not being rejected (CVE-2026-32597) applies but has low impact. **Upgrade anyway.** |
| `aiohttp` (telephony-bridge image, pinned) | 3.11.18 | ≈40 (HTTP parser, multipart, request smuggling, DoS) | ≥ 3.14.4 | **Yes.** The bridge runs an aiohttp **server** (control API, `network_mode: host`). It is reachable only from the Docker network, but parsing happens before the HMAC check. |
| `pillow`, `filelock`, `certifi`, `dnspython`, `multidict`, `setuptools`, `opentelemetry-api` (installed in local venv, unpinned transitive) | various | 79 in total | see JSON | Pillow (via reportlab) handles no untrusted images here. Unpinned transitive dependencies make image builds non-reproducible. |
| Frontend: `vite` 8.3.0, `source-map-js`, `zod`, `minimatch`, `typescript-eslint` | — | 3 high, 9 moderate (npm audit) | fixes available | Dev and build tools only; nothing runs in the browser bundle. The Vite issue affects only the dev server on Windows. |

- **Remediation:** Upgrade cryptography (≥ 48.0.1), PyJWT (≥ 2.15) and aiohttp in the bridge (≥ 3.14.4). Generate a fully pinned lock file (`pip-compile --generate-hashes`). Add `pip-audit` and `npm audit --omit=dev` to CI.

### SEC-08 (Medium): The application connects to PostgreSQL as a superuser

- **Category:** Least privilege (ASVS 5.0 V13 Configuration).
- **Affected:** Local `.env` `DATABASE_URL` uses role `postgres`; `deploy/docker-compose.prod.yml:47` connects as `POSTGRES_USER`, which the official image creates as a superuser.
- **Evidence:** Read-only query on the local server: the application role has `rolsuper = true` and `rolcreatedb = true`. The production setting was confirmed by reading the compose file; the production database itself was not accessed.
- **Impact:** No SQL injection was found (ORM throughout; raw SQL only with schema-derived identifiers in a CLI tool). But any future injection or code-execution bug would give full control of the database server, including `COPY … TO PROGRAM`, which runs shell commands as the database server's user.
- **Remediation:** Create a separate, non-superuser role for the app with only the privileges it needs (DML on its tables, `USAGE` on the sequence). Run migrations with a separate owner role.

### SEC-09 (Low): `/metrics` is open when `METRICS_TOKEN` is unset, and production does not require it

- **Affected:** `backend/app/api/v1/health.py:43-50`; `app/core/production_checks.py` (no check).
- **Evidence:** Probe `test_role_boundaries`: `anon->metrics 200`.
- **Mitigation present:** `frontend/nginx.conf` does not proxy `/metrics`. Deployments that expose the backend directly (for example the Render demo) are open.
- **Impact:** Leaks operational information (call volumes, provider error rates, stream counts). This can help with timing other attacks.
- **Remediation:** Make `METRICS_TOKEN` mandatory in `production_checks` when the backend is reachable, or bind metrics to a separate port.

### SEC-10 (Medium): Customer transcripts and phone numbers are kept forever, with no erasure path

- **Category:** Privacy / data retention (ASVS 5.0 V14 Data Protection; India DPDP Act 2023: storage limitation and erasure).
- **Affected:** Retention exists only for:
  - recordings (`RECORDING_RETENTION_DAYS`);
  - audit and AI logs;
  - backups.

  It does not exist for conversations, utterances, call customers (phone numbers), summaries, complaint wording or emerging themes. There is no delete route (`grep @router.delete` → none). The AI log in `full` mode stores whole prompts (transcripts) for 30 days.
- **Also noted:**
  - Five sample WAV files are tracked in git despite `.gitignore` (`Old.wav`, `sample_*.wav`).
  - `backend/data/crm_sample.json` holds realistic Indian mobile numbers and e-mails.

  **Confirm that these are synthetic or used with consent.** Audio was not played.
- **Remediation:**
  - Define retention per data type.
  - Add a scheduled purge (or anonymisation) of old calls.
  - Add an audited "erase customer" function.
  - Consider `AI_LOG_MODE=details` in production.
  - Remove real-person data from the repository and its history if it is not synthetic.

### SEC-11 (Low, Potential): Caller speech can steer the SMS the company sends

- **Category:** LLM prompt injection (OWASP LLM01:2025) leading to outbound content.
- **Affected:** `backend/app/ai/summary/llm_provider.py:264-274`. The LLM's `customer_summary` is sent as written. The only filter is a regex for third-person words; there is no check for URLs, numbers or amounts. The SMS Gateway path sends free text; the MSG91 path fills DLT templates.
- **Evidence:** Code review only. **Not tested against a real LLM**, so whether injection succeeds is unproven.
- **Impact:** A caller can try to make the company's number text them a link, phone number or written promise (for example "free service"). Today the impact falls on the caller themselves, but it carries business and legal risk. Transcript text is likewise placed verbatim in every analysis prompt; the outputs are schema-checked (`json_answer.py`, category allow-lists).
- **Remediation:**
  - Strip URLs and phone numbers from `customer_summary`, and block currency amounts not taken from the estimate.
  - Prefer the DLT-template path everywhere.
  - Delimit transcript text in prompts and tell the model it is data.

### SEC-12 (Low): SIP softphone passwords committed to a branch on the remote

- **Affected:** Commit `f15e28e` ("Add files via upload", on `team/elakiya-speech-server` / `origin/pr/1`): `pjsip.conf`, `SOFTPHONE_SETUP.md`. Values not reproduced here.
- **Evidence:** Git history pattern scan.
- **Impact:** If these passwords are or were used on any reachable Asterisk, anyone with repository access can register as those extensions and place calls.
- **Remediation:** Treat them as compromised: rotate them, never reuse them, and purge them from history if the repository is or becomes public.

### SEC-13 (Low, Potential): `--forwarded-allow-ips "*"` trusts any X-Forwarded-For

- **Affected:** `backend/docker-entrypoint.sh:16-18`. With `*`, uvicorn 0.54 takes the **leftmost** X-Forwarded-For entry (verified in the installed `proxy_headers.py`).
- **Analysis:** Behind the documented Caddy → nginx chain, Caddy replaces client-sent X-Forwarded-For, so the real address reaches the app. Behind platforms that append to it instead (Render, some load balancers), the client chooses its own "address". That bypasses the per-address login limit and falsifies IPs in the audit log.
- **Remediation:** Set `FORWARDED_ALLOW_IPS` to the proxy's address (for example nginx's container network) instead of `*`.

### SEC-14 (Informational): No server-side logout or token revocation

- **Details:**
  - `POST /auth/logout` does not exist (probe: 404); the web app's sign-out only clears `sessionStorage`.
  - An access token stays valid for 30 minutes and can be refreshed for up to 12 hours.
  - Deactivation and password reset do revoke tokens; this was verified in code.
  - Separately, `decode_access_token` accepts a server-signed token with no `exp` claim (probe). Only the server can mint tokens, but adding `options={"require": ["exp","iat","sub"]}` is cheap.
- **Remediation:** Add a `token_version` (or `jti` deny-list) and a logout endpoint.

### SEC-15 (Low): Weak password policy, and no MFA for admins

- **Affected:** `backend/app/api/v1/admin.py:57, 76`. The only rule is 8–128 characters.
- **Evidence:** Probe `test_password_policy`: `"password"` and `"12345678"` accepted (201).
- **Remediation:** Check new passwords against a breached or common-password list (ASVS 5.0 V6.2), raise the minimum length, and add TOTP for admin and supervisor accounts.

### SEC-16 (Low, Potential): Toll-fraud exposure on the Asterisk path

- **Affected:**
  - `backend/app/services/phone_call_service.py:58-84`: any normalisable number can be dialled, with no country or prefix allow-list and no per-user limit.
  - `deploy/asterisk/render-config.sh`: SIP UDP on `0.0.0.0:5060`; softphone passwords of at least 12 characters, no fail2ban or IP ACL.
- **Impact:** A compromised ICR account, or a brute-forced softphone, can dial premium or international numbers at the company's expense.
- **Remediation:**
  - Destination allow-list (for example +91 mobile and landline).
  - Per-user daily call cap.
  - SIP ACL to known networks, and fail2ban.
  - Use TLS/SRTP for softphones where possible.

### SEC-17 (Informational): Audit log gaps

- **Details:**
  - `/reports/call-log/export` (a bulk export of every call with executive ratings) is missing from `RECORDED_READS` (`backend/app/api/audit.py:41-52`), although the other exports are recorded.
  - Reads of transcripts (`GET /calls/{id}`) are not audited.
- **Remediation:** Add the export route; consider auditing transcript reads by non-owners.

### SEC-18 (Informational): Customer speech can end up in application logs

- **Details:**
  - `backend/app/ai/llm/json_answer.py:86-108` logs the first 300 characters of an unusable LLM answer, which can quote the customer.
  - SQLAlchemy exceptions logged with `logger.exception` include bound parameters (for example transcript text, as `db_probe.py` showed).
- **Remediation:** Log lengths or hashes instead of excerpts, and set `hide_parameters=True` on the engine.

### SEC-19 (Informational, Potential): Bridge control commands can be replayed within 5 minutes

- **Details:** `telephony-bridge/bridge/app.py:254-268` checks HMAC and a timestamp window of 300 s, but no nonce. A captured `place_call` could be replayed in that window. It is reachable only from the host and Docker network.
- **Remediation:** Add a nonce cache.

### SEC-20 (Informational): Unbounded in-memory state can be grown by unauthenticated requests

See BUG-07. Failed-login keys per e-mail and per address are never evicted in in-memory mode.

### SEC-21 (Informational): Supply-chain hygiene

- **Details:**
  - CI (`.github/workflows`) runs tests, lint and build but no dependency, secret or SAST scan.
  - Actions are pinned by tag, not by commit SHA.
  - Base images are pinned by tag, not by digest.
  - Transitive Python dependencies are unpinned.
  - `pyannote_provider.py:59` downloads a Hugging Face model without a pinned revision (Bandit B615).
- **Remediation:** Add the scans to CI, pin by digest or SHA, and pin `revision=` for the model.

### False positives and items checked and found safe

| Tool or claim | Verdict |
|---|---|
| Bandit B608 ×7 (`app/services/call_renumbering.py`) "SQL injection" | **False positive.** Table and column names come from the database's own schema (`inspect()`); it is reachable only from the admin CLI. |
| Bandit B104 (`main.py:105`, bind 0.0.0.0) | Expected inside a container; not published in production compose. |
| Bandit B404/B603/B607 (`database_backup.py` subprocess) | Safe. A fixed argv list without a shell; the password is passed by environment variable, not on the command line. |
| Secret-scan hits `sk_…` | **False positive.** Substrings of identifiers (`task_`, `risk_`); none were standalone keys. |
| `"a-very-secret-pw"` in `tests/test_audit_and_ai_logs.py` | A test fixture, checking that the audit log does **not** contain it. |
| `.env`, `.env.save*`, `secrets.txt` | Present locally, git-ignored, and **never committed** (checked across all 221 commits on all branches). |
| SQL injection (manual) | ORM with bound parameters everywhere; `LIKE` patterns escaped (`call_listing_query.py:132-140`). No injection found. |
| Path traversal in recordings | File names sanitised (`_SAFE_NAME`); AES-GCM AAD binds the call id. Not exploitable. |
| CSV/Excel formula injection | Mitigated in report and call-log exports (`report_export.py:241-245`). The price-list export does not escape, but its content is supervisor-entered. |
| XSS | No `dangerouslySetInnerHTML`, `innerHTML` or `eval`; React escaping. Not found. |
| Uploaded spreadsheets | 5 MB limit, 100 MB unpacked (zip-bomb) limit, row and column caps, read-only parsing. Safe. |

---

## Part 4: Performance and reliability

### Test environment

- Windows 11 laptop, WSL2 Ubuntu, Python 3.12.10, one uvicorn process.
- The project's own `backend/scripts/load_test.py`:
  - Stand-in ASR and LLM (fixed delays).
  - In-memory storage.
  - No `.env`, no external calls.
  - Each call is two-sided 16 kHz audio in real time, Plivo framing.

### Results

| Test | Concurrent load | Result |
|---|---|---|
| Baseline | 10 calls × 45 s, ASR 0.4 s, LLM 1.0 s | Kept up. 10/10 completed, 120/110 stretches transcribed. Finish 1.0 s median; first analysis 6.1 s median; Live Calls page ≤ 1.2 s. |
| Target load | 50 calls × 45 s, same delays | Kept up. 50/50 completed. Finish 1.0 s; first analysis 8.1 s median (9.3 s worst); Live Calls page ≤ 1.7 s; sender lag 0.5 s. |
| Slow providers | 50 calls, ASR 3 s, LLM 10 s per request | **Did not keep up.** All calls completed and all speech was transcribed, but finishing took 22.6 s median, **first analysis 73 s median (87 s worst)**, and **Live Calls page up to 13.3 s**. |
| PostgreSQL concurrency | Two writers on one call (throwaway DB) | **14 of 50 lines lost silently** across processes (BUG-03); none lost in one process. |
| Provider failure | LLM raising errors | Line kept, but 500 returned (BUG-05). The existing suite covers ASR failures, malformed provider replies and chunk failures (`test_telephony.py:775`, `test_live_chunk_processing_service.py`, `test_sarvam_asr_provider.py`): all pass. |

### Bottlenecks and weaknesses

1. **Slow AI hurts unrelated pages.** In the slow-provider run, the supervisor's Live Calls page slowed from about 0.1 s to 13 s.
   - Most API routes are synchronous (`def`) and share Starlette's default thread pool (40 threads) with `run_in_threadpool` calls for ASR, chunk processing and post-call work.
   - Slow external calls fill that pool.
   - The Groq client sets no timeout of its own: the SDK default is 60 s per attempt × (1 + 4 retries), plus waits on 429 (`app/ai/llm/groq_client.py:40-56`).
   - **Recommendation:** Set explicit Groq timeouts (for example 15 s for live analysis), use a bounded dedicated executor for provider calls, and raise or separate the AnyIO thread limit for request handlers.
2. **Unbounded per-stream queue.**
   - `_ChunkWorker` uses an unbounded `asyncio.Queue` (`telephony_ws.py:593`). If ASR stalls, audio chunks accumulate in memory for the rest of the call.
   - **Recommendation:** Bound the queue, and drop or merge the oldest chunks with a metric.
3. **In-memory recordings.**
   - With re-transcription or recording on, each active call keeps its full PCM in memory. That is up to about 115 MB per track-hour at 16 kHz, so about 230 MB for a one-hour two-track call. Up to 20 finished calls are also held for re-transcription.
   - 20 concurrent one-hour calls could need several GB.
   - **Recommendation:** Spill to a temporary file, or cap memory globally rather than per call.
4. **Multi-instance safety.**
   - Per-call locks are per process (BUG-03).
   - The duplicate-answer check is check-then-act (`telephony_call_service.py:100-107`).
   - The login throttle is not atomic (SEC-02).
   - Scaling out needs these fixed first.
5. **Restart behaviour (code review only).**
   - Media streams and in-memory buffers die with the process.
   - Stale calls are completed by a sweep after 10 minutes of silence (`STALE_CALL_IDLE_SECONDS`).
   - Post-call work missed during a restart is retried by the repair sweep.
   - This design is reasonable. It was not exercised.

---

## Part 5: Dependency and configuration findings

### Vulnerable packages

See SEC-07. Raw output is in `evidence/scans/`.

**pip-audit:**

| Scope | Advisories | Packages |
|---|---|---|
| API image pins | 32 | 2 (cryptography, PyJWT) |
| Telephony bridge | ≈80 entries (≈40 unique) | 1 (aiohttp) |
| Diarization pins | 0 | — |
| Installed venv | 113 | 10 |

**npm audit:** 12 issues (3 high, 9 moderate), all in development tooling.

### Exposed secrets

No secret value appears in any tracked file, or in history, for:
- Groq
- Sarvam
- Plivo
- AWS
- Hugging Face
- private keys

The scan used patterns over `git log -p` on all branches. Gitleaks itself could not run (see NOT TESTED).

One exception: **SIP softphone passwords in the teammate branch `team/elakiya-speech-server`** (SEC-12).

Local files `.env`, `.env.save`, `.env.save.1` and `secrets.txt` exist on disk and are correctly git-ignored. Their contents were not read.

### Configuration

**Good:** `APP_ENV=production` refuses to start when any of these are unsafe:
- short or placeholder secrets;
- `*` or `http://` CORS origins;
- disabled webhook signatures or stream auth;
- non-`wss`/`https` telephony URLs;
- missing encryption keys.

Containers run as non-root (API, bridge). Postgres, Redis and the API are not published to the host. ARI is bound to `127.0.0.1`.

**Weak:**
- SEC-06: security headers.
- SEC-08: database superuser.
- SEC-09: metrics token.
- SEC-13: forwarded IPs.
- Redis without a password, acceptable only while it stays on the private Docker network.
- `CUSTOMER_SUMMARY_DELIVERY_PROVIDER=sms_gate` uses a third-party **cloud relay** by default (`sms_gate_url`), so customer phone numbers and summaries pass through that service.
- The local `.env` has `CUSTOMER_SUMMARY_ENABLED=true`, which means starting the backend locally can text real customers. This was already known; noted for completeness.

---

## Part 6: Test coverage

| # | Category | Test performed | Result | Evidence | Remaining limitations |
|---|---|---|---|---|---|
| 1 | Regression | Existing backend suite (WSL, no `.env`) | PASS | 3,038 passed, 0 failed | Mostly in-memory repositories; PostgreSQL-specific behaviour is less covered |
| 2 | Regression | Telephony bridge suite | PASS | 96 passed | Ran with aiohttp 3.14.3 locally; the image pins 3.11.18 |
| 3 | Regression | Frontend lint + `tsc --noEmit` | PASS | exit 0 | — |
| 4 | Coverage | Backend line coverage | PASS (93%) | `coverage-report.txt` | Lowest: price-list repository 39%, CLI 53%, pyannote provider 54% |
| 5 | Coverage | Frontend unit and component tests | FAIL | No test files or runner exist | Every UI flow is untested automatically |
| 6 | AuthN | Forged JWTs (alg none, wrong key, expired, purpose token, non-string sub) | PASS | probe output | — |
| 7 | AuthN | Token without `exp` | FAIL (Info) | accepted (200) | Needs the server key to mint |
| 8 | AuthN | Sequential brute-force limit | PASS | 401×5 then 429 | — |
| 9 | AuthN | Parallel brute-force limit | FAIL | 20×401, 0×429 | SEC-02 |
| 10 | AuthN | Lockout of a real user by an attacker | FAIL | correct password → 429 | SEC-02 |
| 11 | AuthN | Password strength | FAIL | "password" accepted | SEC-15 |
| 12 | AuthN | Server-side logout | FAIL | no endpoint (404) | SEC-14 |
| 13 | AuthZ | Role boundaries (ICR → admin, audit, reports, escalations, price list; supervisor → admin; admin → start call; anonymous → calls) | PASS | 403/401 as expected | Not every route was probed; all routes were reviewed in code |
| 14 | AuthZ | Admin/management blocked from live calls | PASS | 403 | — |
| 15 | AuthZ | Object-level: ICR B on ICR A's call | FAIL | 200 on all six actions | SEC-01 |
| 16 | WebSocket | Live WS without, wrong-call and reused ticket | PASS | 4401 each | — |
| 17 | WebSocket | Live WS cross-user ticket | FAIL | accepted | SEC-01 |
| 18 | WebSocket | Telephony stream: no token, other call's token | PASS | 4401 | — |
| 19 | WebSocket | Telephony stream: concurrent reuse of token | FAIL | both accepted | SEC-05 |
| 20 | Webhooks | Plivo unsigned, bad and tampered signatures | PASS | 403 | Real Plivo traffic not tested |
| 21 | Webhooks | Plivo replay / nonce reuse | FAIL | 200, new token | SEC-04 |
| 22 | Webhooks | Asterisk bridge signature and timestamp | PASS (code + existing tests) | `test_asterisk_telephony.py` | Replay within 300 s possible (SEC-19) |
| 23 | Input validation | Oversized transcript / language list | FAIL | 2 MB and 5,000 accepted | BUG-06, SEC-03 |
| 24 | Input validation | call_id format and length | FAIL | 20k chars, `../../etc/passwd` accepted | BUG-06 |
| 25 | Input validation | Client-controlled times | FAIL | year 2100 and −10¹² accepted | BUG-06 |
| 26 | Input validation | Malformed JSON | PASS | 422, no stack trace | — |
| 27 | Input validation | end_time before start_time | PASS | 422 | — |
| 28 | Unicode | Tamil, Hindi, emoji, ZWJ round trip (API and PostgreSQL) | PASS | equal after round trip | ASR accuracy for Tanglish not evaluated (needs real audio and Sarvam) |
| 29 | Unicode | NUL, bidi override | FAIL | NUL → PostgreSQL 500; U+202E accepted | BUG-04 |
| 30 | Business logic | Call-id squatting | FAIL | 409 for the next call | BUG-02 |
| 31 | Error handling | Line on a completed call | FAIL | 500 | BUG-01 |
| 32 | Error handling | LLM failure during a line | FAIL | 500 with line saved; retry 409 | BUG-05 |
| 33 | Error handling | ASR, provider and chunk failures in the live pipeline | PASS | existing tests pass | — |
| 34 | Database | Duplicate call id insert | PASS | `ConversationAlreadyExistsError` | — |
| 35 | Database | Concurrent writers, two processes | FAIL | 14/50 lines lost | BUG-03 |
| 36 | Database | Parameterised queries (manual + Bandit) | PASS | ORM; B608 false positive | — |
| 37 | Database | Least privilege | FAIL | superuser | SEC-08 |
| 38 | Database | DB errors not shown to clients | PASS | generic 500 body | Errors are logged with parameters (SEC-18) |
| 39 | Config | CORS with a foreign origin | PASS | preflight refused, no ACAO | — |
| 40 | Config | Security headers | FAIL | none on API; nginx sets none | Deployed site not checked |
| 41 | Config | `/metrics` without token | FAIL (Low) | 200 | Hidden by nginx in production compose |
| 42 | Config | Production start-up guard | PASS (code + `test_production_readiness.py`) | — | — |
| 43 | Exports | Formula injection | PASS | `_safe()` applied | Price-list export unescaped (supervisor data) |
| 44 | Files | Upload size, zip-bomb, path traversal | PASS | code review | No fuzzing of openpyxl |
| 45 | Secrets | Tracked files and history (pattern scan) | PASS with 1 exception | SEC-12 | Gitleaks not run |
| 46 | SAST | Bandit | PASS (no true positives at Medium/High) | `bandit.json`: 0 high, 9 medium (all FP or expected), 19 low | — |
| 47 | SAST | Semgrep (p/python, owasp-top-ten, secrets, typescript, react, dockerfile) | PASS (no true positives) | 14 findings triaged; see "Semgrep result" | Two Dockerfiles only partly parsed |
| 48 | Dependencies | pip-audit (API, bridge, diarization, installed venv) | FAIL | SEC-07 | Transitive set of the Docker image not audited (no Docker) |
| 49 | Dependencies | npm audit | FAIL (dev only) | 3 high, 9 moderate | — |
| 50 | Performance | 10 and 50 concurrent calls | PASS | kept up | Stand-in AI and ASR; one process; in-memory storage |
| 51 | Performance | 50 calls with slow providers | FAIL | 73 s to first analysis; Live Calls page 13 s | — |
| 52 | Privacy | Retention and erasure of transcripts and phone numbers | FAIL | no mechanism | SEC-10 |
| 53 | Privacy | Recordings encrypted, retention enforced | PASS (code + `test_recording_archive.py`) | AES-GCM, AAD = call id | Key management on the server not reviewed |
| 54 | AI | LLM output schema validation and retry | PASS (code + `test_llm_json_answer.py`) | — | — |
| 55 | AI | Prompt injection through caller speech | NOT TESTED | — | Needs a real LLM; SEC-11 is from code review |
| 56 | Telephony | Real Plivo calls, signatures from Plivo, two-track audio | NOT TESTED | — | No Plivo account access; not authorised |
| 57 | ASR | Sarvam accuracy, language ID, Tanglish/code-mix, timeouts in practice | NOT TESTED | — | External service; not authorised |
| 58 | Diarization | pyannote accuracy and CPU under load | NOT TESTED | — | — |
| 59 | Deployment | AWS EC2, security groups, TLS, Caddy runtime headers | NOT TESTED | — | No infrastructure access |
| 60 | Containers | Trivy image and IaC scan | NOT TESTED | — | Docker daemon not running; images not built |
| 61 | DAST | OWASP ZAP or similar against a running stack | NOT TESTED | — | Probes used an in-process app instead |
| 62 | Reliability | Database down, Redis down, network cut, restart mid-call | NOT TESTED | — | Reviewed in code only |
| 63 | Reliability | Long soak for memory leaks | NOT TESTED | — | BUG-07 is from code review |
| 64 | Backups | Backup and restore drill | NOT TESTED | — | — |
| 65 | Multi-instance | Two backends with Redis | NOT TESTED end to end | — | BUG-03 shown at the repository level |

> **Semgrep note (row 47):** Semgrep 1.187 failed on native Windows (`semgrep-core rule validation failed`), so it was re-run inside WSL with metrics turned off.

Counted, rows 1–65: **PASS 29**, **FAIL 25** (including the informational and low-severity failures on rows 7, 41 and 49), **NOT TESTED 11** (rows 55–65).

### Semgrep result

**How it was run:**
- Semgrep 1.187, inside WSL, with `--metrics=off`.
- Rule sets: p/python, p/owasp-top-ten, p/secrets, p/typescript, p/react, p/dockerfile. **308 rules on 496 files.**
- Target: a copy of the source folders in the WSL filesystem.
- Raw output: `evidence/scans/semgrep.json`.

**Result: 14 findings, none a true vulnerability. 2 partial-parse warnings.**

| Rule | Where | Verdict |
|---|---|---|
| `avoid-sqlalchemy-text` ×11 | `cli.py:98,100`, `call_numbers.py:19`, `call_renumbering.py` ×8 | **False positive.** Table names come from a fixed list or the schema, and the sequence name is a constant. No user input reaches them. The `reset-data` CLI refuses to run with `APP_ENV=production`. |
| `python-logger-credential-disclosure` | `user_management_service.py:174` | **False positive.** It logs the two e-mail addresses ("X reset the password of Y"), not the password. |
| `possible-nginx-h2c-smuggling` | `frontend/nginx.conf:24` | **Informational.** nginx forwards any `Upgrade` header to `/api/`. uvicorn does not speak h2c, so there is no smuggling path today. Restricting forwarding to `Upgrade: websocket` would be tidier. |
| `request-host-used` | `frontend/nginx.conf:27` | **Informational.** The client's Host header is forwarded. Behind Caddy it is always the configured domain, and Plivo signature checks use `PLIVO_PUBLIC_BASE_URL`, which production requires. |
| Parse warnings | `backend/Dockerfile`, `deploy/asterisk/Dockerfile` | Semgrep could not fully parse multi-line `ENV`/`RUN`, so the Dockerfile rules covered those files only partly. |

Row 47 therefore counts as **PASS** (no true positives).

---

## Part 7: Prioritised remediation roadmap

### Immediate fixes (Critical and High)

None are rated Critical or High today. **BUG-03 becomes High the moment a second backend container is added.** Do not scale out before it is fixed.

### Important fixes (Medium)

Suggested order:

1. **SEC-01:** Ownership checks on call mutations, live tickets and hang-up.
2. **SEC-03 + BUG-06:** Size limits on transcript, ids and lists; throttle hand-entered analysis; per-user rate limits.
3. **SEC-02:** Atomic login counter before the bcrypt check; softer lockout; proxy rate limit.
4. **SEC-07:** Upgrade cryptography, PyJWT and the bridge's aiohttp; add a lock file and pip-audit in CI.
5. **SEC-08:** A non-superuser database role for the app.
6. **SEC-10:** Retention and erasure policy for transcripts and phone numbers; check the sample WAVs and CRM sample data.
7. **BUG-02:** Stop accepting client `call_id`, or reserve the `CALL-` form; retry on conflict.
8. **BUG-03:** Append-only line inserts or optimistic locking.
9. **Reliability:** Explicit Groq timeouts and a separate executor for provider calls (Part 4 item 1).

### Improvements (Low and Informational)

- **SEC-04 / SEC-05:** Nonce cache for Plivo; one stream per call; shorter token TTL.
- **SEC-06:** CSP and other security headers.
- **SEC-09:** Require `METRICS_TOKEN`.
- **SEC-11:** Filter URLs, numbers and amounts in customer SMS; delimit transcript text in prompts.
- **SEC-12:** Rotate or purge the softphone passwords.
- **SEC-13:** Narrow `FORWARDED_ALLOW_IPS`.
- **SEC-15:** Password blocklist and MFA for admins.
- **SEC-16:** Dial allow-list, call caps, SIP ACL and fail2ban.
- **BUG-01, BUG-04, BUG-05, BUG-07:** Error mapping, control-character filter, idempotent line resend, bounded maps.
- **SEC-14, SEC-17 to SEC-21:** Logout and revocation, audit the call-log export, log hygiene, bridge nonce, CI scans and pinning.
- **Frontend:** Add a test runner (Vitest + Testing Library) and cover login, the live-call page and role-based menus.

---

## Part 8: Final assessment

1. **Are any confirmed functional bugs present?**
   **Yes, seven.** The most important are:
   - BUG-03: silent loss of transcript lines when more than one backend process writes a call.
   - BUG-02: a client-chosen call id can make a later real call fail to be recorded.
   - BUG-01, BUG-04, BUG-05: avoidable 500 errors.
   - BUG-06: unbounded inputs.
   - BUG-07: in-process maps that grow without limit.

2. **Are any confirmed security vulnerabilities present?**
   **Yes, but none Critical or High.** Eight were confirmed with test evidence:
   - SEC-01: object-level authorisation between executives.
   - SEC-02: login-limit race and attacker lockout.
   - SEC-03: unlimited AI cost per request.
   - SEC-04: webhook replay.
   - SEC-05: reusable stream tokens.
   - SEC-09: open metrics.
   - SEC-12: committed SIP passwords.
   - SEC-15: weak passwords.

   Nine further confirmed weaknesses are configuration, dependency or compliance gaps.

3. **Are there security weaknesses that could be exploited?**
   **Yes.**
   - The most practical attacks need only a staff login: SEC-01, falsifying or ending another executive's calls, and SEC-03, burning the AI quota for everyone.
   - SEC-02's lockout needs nothing but a staff e-mail address.
   - The webhook and stream-token issues need a leaked signed request or URL first.

4. **Which areas were not adequately tested?**
   - Anything that needs the real external services: Plivo calls and webhooks, Sarvam ASR and language ID (including Tanglish accuracy), Groq behaviour and prompt injection, SMS delivery.
   - The AWS deployment, TLS and runtime headers.
   - Docker images (no Trivy; Docker was not running).
   - Gitleaks (a pattern scan was used instead).
   - DAST against a running stack.
   - Database and Redis outage and restart scenarios.
   - Long-running memory behaviour.
   - Backup and restore.
   - Two-instance operation end to end.
   - The whole frontend at runtime: there are no frontend tests.

5. **What are the biggest remaining risks?**
   1. Data integrity when scaling out (BUG-03).
   2. Insider or stolen-account misuse across calls (SEC-01).
   3. AI quota exhaustion stopping live analysis for all calls (SEC-03), made worse by slow providers tying up worker threads (Part 4).
   4. Customer personal data kept indefinitely with no erasure (SEC-10).
   5. Outdated cryptography and aiohttp builds (SEC-07).

6. **Is the application ready for controlled deployment?**
   **Yes for a controlled pilot, with conditions:**
   - **One backend container only.**
   - A small set of trusted staff accounts.
   - `METRICS_TOKEN` set.
   - The dependency upgrades in SEC-07 applied.
   - A database role that is not a superuser.
   - A written data-retention decision.

   It is **not ready for scaled-out or wider production use** until SEC-01, SEC-02, SEC-03, BUG-02 and BUG-03 are fixed and the NOT TESTED items in rows 56–62 have been exercised.

7. **What additional independent testing would you recommend?**
   - An authenticated DAST run (OWASP ZAP) against a staging deployment with Caddy and nginx in front.
   - A Trivy scan of the built images and the compose files.
   - Gitleaks on the full repository, including all remote branches.
   - A staging test with a Plivo test number: real webhooks, replay attempts, two-track audio, hang-up races.
   - A red-team prompt-injection exercise on recorded calls (English, Tamil, Tanglish) checking summaries and SMS content.
   - A two-backend, Redis-backed soak test of several hours with chaos: kill a backend mid-call, restart PostgreSQL and Redis, cut the network.
   - A backup restore drill.
   - A DPDP-focused privacy review of retention, consent and the SMS relay.
   - An external penetration test of the AWS host: SIP exposure, security groups, SSH.
