# Deploying Multilingual Call Intelligence

## What runs

| Service    | Image                  | Role                                                           |
|------------|------------------------|----------------------------------------------------------------|
| `caddy`    | `caddy:2.11.9`         | HTTPS front door on 80/443: Let's Encrypt certificates, forwards to `web` and Grafana |
| `web`      | `frontend/Dockerfile`  | nginx: serves the web app, proxies `/api` (incl. WebSockets)    |
| `backend`  | `backend/Dockerfile`   | FastAPI API, telephony webhooks + media streams, background jobs |
| `postgres` | `postgres:16`          | All business data                                              |
| `redis`    | `redis:7`              | Live state shared by API instances, telephony call mapping      |

The browser, Plivo's webhooks and Plivo's media stream all reach the API
through `caddy` and then `web`, so one public host name (`PUBLIC_DOMAIN`)
serves everything; Grafana has its own (`GRAFANA_DOMAIN`). Only `caddy` is
open to the internet. `web` and Grafana listen on the server's 127.0.0.1
(`WEB_PORT`, `GRAFANA_PORT`) for checks from the server itself.

## First deployment

Before the first start:

1. **DNS:** point A records for `PUBLIC_DOMAIN` (e.g. `calls.example.in`) and
   `GRAFANA_DOMAIN` (e.g. `grafana.example.in`) at the server's Elastic IP.
   Caddy asks Let's Encrypt for certificates as it starts; if the names do
   not lead to this server yet, that fails and Caddy retries less and less
   often.
2. **Firewall (AWS security group):** open 80 and 443 (TCP, and UDP 443 for
   HTTP/3) to everyone. Port 80 is needed for Let's Encrypt and redirects to
   https. Keep 8080 and 3000 closed, and 22 open only to your own address.

Then run these from the repository root:

```bash
cp deploy/.env.production.example deploy/.env.production
# Replace every "replace-with-..." value: POSTGRES_PASSWORD, AUTH_SECRET_KEY,
# BOOTSTRAP_ADMIN_EMAIL/PASSWORD, ACME_EMAIL and your provider keys. Set
# PUBLIC_DOMAIN and GRAFANA_DOMAIN, and the same names in CORS_ALLOWED_ORIGINS,
# PLIVO_PUBLIC_BASE_URL, PLIVO_STREAM_BASE_URL and GRAFANA_URL.
docker compose -f deploy/docker-compose.prod.yml --env-file deploy/.env.production config --quiet
docker compose -f deploy/docker-compose.prod.yml --env-file deploy/.env.production up -d --build
```

`deploy/.env.production` is git-ignored; only the example (placeholders) is
committed. The file is used twice: `--env-file` fills in the compose file's
own variables (`POSTGRES_*`, `PUBLIC_DOMAIN`, `GRAFANA_DOMAIN`, `ACME_EMAIL`,
`WEB_PORT`, `INSTALL_DIARIZATION`), and the
backend service loads it as its environment (`env_file`). The compose file
itself sets `APP_ENV=production`, `DATABASE_URL`, `REDIS_URL` and the Redis
store providers, so those need not be in the file.

The root `docker-compose.yml` is for local development only (a database
with a default password); never use it in production.

- **Migrations** run automatically when the backend container starts
  (`alembic upgrade head`). Set `RUN_MIGRATIONS=false` to run them yourself.
- **Database roles**: the API connects as `APP_DB_USER` (default
  `calls_app`), which can read and write rows but cannot create, change or
  drop tables and is not a superuser; so a bug that let someone run SQL
  could not take over the database server. Migrations run as the owner
  (`POSTGRES_USER`, through `MIGRATION_DATABASE_URL`, which the compose file
  sets). A new database gets the role by itself
  (`deploy/postgres/create-app-role.sh`). On a database created before
  this, set `APP_DB_PASSWORD` and run once:

  ```bash
  docker compose -f deploy/docker-compose.prod.yml --env-file deploy/.env.production \
    exec postgres sh /docker-entrypoint-initdb.d/05-app-role.sh
  ```

  `python -m app.cli reset-data` and `renumber-calls` change tables: run them
  with `DATABASE_URL` set to the owner's address (`MIGRATION_DATABASE_URL`).
  The backend logs a warning at start when it is connected as a superuser.
- **First admin**: with `BOOTSTRAP_ADMIN_EMAIL`/`BOOTSTRAP_ADMIN_PASSWORD`
  set, an admin is created while the user table is empty. Sign in, create
  the real accounts under **Administration**, then clear both variables.
  An admin sets the system up and takes no calls: create a **Supervisor**
  first (live calls, escalations, the price list, recordings) and then the
  executives (ICR). Administration shows a notice until a Supervisor exists.
  Alternatively, from the backend container:

  ```bash
  docker compose -f deploy/docker-compose.prod.yml exec backend python -m app.cli create-user --email you@dealer.com --role ADMIN
  ```

  (`reset-password` and `list-users` work the same way.)
- **Call ids**: every call is named `CALL-` and a running number
  (`CALL-000123`), whichever way it started. A database sequence (migration
  0027) hands the numbers out, so several backend instances never clash.
  Calls made before that keep their older ids until you run, with the
  backend stopped, `python -m app.cli renumber-calls` (a dry run that lists
  what would change) and then the same with `--yes`. Take a backup first:
  links to the old ids stop working.
- **HTTPS**: `caddy` (`deploy/caddy/Caddyfile`) gets and renews the
  certificates by itself and keeps them in the `caddy_data` volume; never
  delete it, or every start asks Let's Encrypt again (it limits that).
  Check the first start with `docker compose ... logs caddy` ("certificate
  obtained successfully" for both names), then open
  `https://<PUBLIC_DOMAIN>/health/ready`. Reloading the Caddyfile keeps open
  media streams for up to 30 minutes, so live calls are not cut.

With `APP_ENV=production` the API refuses to start on unsafe settings (weak
`AUTH_SECRET_KEY` or `METRICS_TOKEN`, missing database, wildcard CORS, telephony without
webhook signatures or stream tokens, a Redis live-state store with an
in-memory call mapping, any `replace-with-...` placeholder left from the
example file) and lists what to fix.

## Plivo

In the Plivo application, set:

- Answer URL: `https://<host>/api/v1/telephony/plivo/answer` (POST)
- Hangup/status URL: `https://<host>/api/v1/telephony/plivo/status` (POST)

`PLIVO_PUBLIC_BASE_URL=https://<host>` must match exactly, because webhook
signatures (Plivo's V3 scheme) are computed over that URL and the form
fields. `PLIVO_STREAM_BASE_URL=wss://<host>`.

Set `PLIVO_ICR_DIAL_TARGETS` to the ICR's phone number (E.164) or SIP
endpoint (`sip:icr@...`). Several, comma-separated, ring together. The answer
XML then starts a background stream of both sides of the call
(`audioTrack="both"`, 16 kHz linear PCM by default, see `PLIVO_STREAM_AUDIO`)
and dials the ICR. The customer and the
ICR arrive as separate tracks, which makes speaker roles exact.
`PLIVO_ICR_CALLER_ID` sets the number the ICR sees (by default, the
caller's). Production refuses to start with telephony on and no dial target.

### Locations and executives

Every call records its location, its executive and its direction. Set them
up in Administration:

- **Locations**: one per service centre, each with the Plivo number its
  customers dial. A call is recorded under the location whose number was
  dialled.
- **Users**: give each executive a name, a location and a dial target (the
  phone number or `sip:` address of their phone). An incoming call rings the
  active users of its location that have a dial target; whoever picks up
  becomes the call's executive. Plivo reports this to
  `https://<host>/api/v1/telephony/plivo/dial` (set by the answer XML; no
  Plivo setting needed). `PLIVO_ICR_DIAL_TARGETS` is rung only for a call
  whose location has nobody to ring.
- **Outgoing calls**: a call an executive places through Plivo from their
  dial target (to a number that is not a location's) is recorded as an
  outgoing call of theirs. The customer is rung and sees the location's
  number, and the speaker roles are swapped (the caller is the executive).

A call started in the web app, or a test call, is recorded under the
signed-in user and their location.

Plivo's docs do not state the byte order of 16 kHz linear PCM (`l16_16k`);
the backend reads it as little-endian. Check the first real call's transcript:
if it is empty or nonsense, set `PLIVO_STREAM_AUDIO=mulaw_8k` and report it.

With `POST_CALL_RETRANSCRIPTION_ENABLED=true`, the call's audio is kept in
memory until post-call processing transcribes it again in long windows and
replaces the live transcript (about double the ASR cost). The recording lives
on the API instance that served the media stream; if post-call processing runs
on another instance, the live transcript is kept.

Every media stream URL carries a signed token for that one call
(`TELEPHONY_STREAM_TOKEN_TTL_SECONDS`, default one hour to connect); the
stream endpoint refuses connections without it.

## Scaling

Run **one uvicorn worker per container** and scale by adding backend
containers. Everything that must be shared between instances is:

- persistent data in PostgreSQL (calls, transcripts, complaint coverage,
  escalations, summaries, learning data);
- in Redis (`LIVE_STATE_STORE_PROVIDER=redis`): open media streams, speaker
  roles, job locks and job status, and each active call's latest live
  analysis (sentiment, next-question suggestion, service estimate) with a
  revision number. The live analysis expires after
  `LIVE_ANALYSIS_TTL_SECONDS` without new speech (default 4 hours) and is
  dropped when the call completes; transcripts and audio are never put in
  Redis;
- the Plivo call mapping in Redis (`CALL_MAPPING_STORE_PROVIDER=redis`).

So a browser's poll or WebSocket can land on any instance and still see the
analysis produced by the instance that processed the speech. Each open
live-call WebSocket checks the call's revision in Redis every
`LIVE_CALL_PUSH_INTERVAL_SECONDS` (one small `GET`) and pushes the new
analysis when it changes. If Redis is briefly unavailable, calls continue
and reads fall back to what PostgreSQL holds (coverage and escalations,
without the live sentiment/suggestion) until it is back.

Browser live-call WebSockets do not carry the access token in the URL. The
web app first calls `POST /api/v1/calls/{call_id}/live-token` (with the
normal `Authorization` header) and connects with the returned ticket, which
is bound to the user and the call, expires after
`LIVE_CALL_WS_TOKEN_TTL_SECONDS` (default 60) and works once (enforced
through Redis across instances).

A status webhook that lands on a different instance than the call's media
stream waits (up to 30 s) for that stream to finish its final audio before
completing the call. A media stream that reconnects to another instance
keeps its speaker roles.

The load balancer should keep WebSocket connections open for the length of
a call (the bundled nginx allows 3 hours).

## Post-call repair

Post-call processing (summary, complaint close-out, customer message,
emerging-complaint discovery) normally runs right after a call ends.
Emerging-complaint discovery runs in the background, never blocks call
completion, starts at most every
`EMERGING_COMPLAINT_DISCOVERY_MIN_INTERVAL_SECONDS` (default 300), runs on
one instance at a time, reads at most `EMERGING_COMPLAINT_DISCOVERY_MAX_CALLS`
recent calls, and is skipped when no completed call changed since the last
run, so an LLM discovery provider is not asked the same question twice. If it
doesn't finish (a crash, a provider outage), the repair sweep retries it:

- every `POST_CALL_REPAIR_INTERVAL_SECONDS` (default 300; `0` disables it),
- once a call has been waiting `POST_CALL_REPAIR_MIN_AGE_SECONDS`,
- with exponential backoff, up to `POST_CALL_REPAIR_MAX_ATTEMPTS` times.

A call stopped by the LLM's rate limit does not use up an attempt. All
repairs then wait until the LLM said the limit clears, at the latest
`POST_CALL_REPAIR_RATE_LIMIT_RETRY_SECONDS` (default 3600), and a call is
given up on once it has waited `POST_CALL_REPAIR_RATE_LIMIT_GIVE_UP_SECONDS`
(default 86400). So calls made after the day's LLM quota is used get their
summary when the quota returns.

A Redis lock ensures that only one instance sweeps at a time. Admins see
the waiting calls and retry them under **Administration → Post-call
processing**; supervisors and admins can also retry one from the call's
post-call analysis page.

## Customer file (CRM)

With `CRM_PROVIDER=json_file`, production refuses to start if
`CRM_JSON_PATH` is missing or the file cannot be read.

- An invalid customer in the file is skipped and logged as a warning; the
  other customers still load.
- A phone number shared by two customers matches neither automatically: the
  ICR identifies the caller by hand.
- The file is read again within a few seconds of being changed (for example
  when a customer withdraws consent). If the new version cannot be read, the
  previous one stays in use and an error is logged.
- Setting a call's customer by hand is logged with the user, the call and the
  customer ids (phone numbers show their last four digits only). On a
  completed call only a supervisor can change the customer.

## Customer summary texts

With `CUSTOMER_SUMMARY_ENABLED=true` the app refuses to start in production
unless a real delivery provider is set (`sms_gate` with `SMS_GATE_USERNAME`
and `SMS_GATE_PASSWORD`).

- Each call's text is recorded before it is sent, so two runs for the same
  call (a retry overlapping the first attempt) send it once.
- A text that failed, or whose customer could not be looked up because the
  CRM was unreachable, is tried again every
  `CUSTOMER_SUMMARY_RETRY_INTERVAL_SECONDS` (default 300), up to
  `CUSTOMER_SUMMARY_MAX_ATTEMPTS` attempts (default 5), and only within 24
  hours of the call.
- An SMS longer than `CUSTOMER_SUMMARY_SMS_MAX_PARTS` parts (default 3: about
  450 English or 200 Tamil characters) is sent without its greeting line if
  that makes it fit, otherwise replaced by a short standard message.
- "Sent" means the SMS gateway accepted the text; the phone sends it
  afterwards, and its delivery reports are not read.

## Stale calls

A phone call is completed by Plivo's hangup webhook. If that webhook is
missed (the backend was restarting, or the hangup URL is not set in Plivo),
a sweep completes the call instead, so it still gets its summary:

- every `STALE_CALL_SWEEP_INTERVAL_SECONDS` (default 120; `0` disables it),
- once the call's media stream is closed and nothing has been said for
  `STALE_CALL_IDLE_SECONDS` (default 600).

Only calls started by Plivo are swept, never manual ones. Each completion is
logged as a warning, as is a hangup webhook that matches no call.

## Monitoring

| Endpoint        | Use                                                                 |
|-----------------|----------------------------------------------------------------------|
| `/health/live`  | Liveness: the process answers. Used by the container `HEALTHCHECK`. |
| `/health/ready` | Readiness: database and Redis answer; `503` otherwise.              |
| `/metrics`      | Prometheus text format. Protect it with `METRICS_TOKEN`.            |

`/metrics` is not proxied by `web`; scrape the backend on port 8000 from
your monitoring network. It includes:

- `http_requests_total{method,route,status}` and `http_request_duration_seconds`;
- `calls{status}`, `escalations_open{level}`, `complaints_open{kind}`;
- `telephony_streams_open`, `post_call_unprocessed_calls`, `post_call_repairs_total{outcome}`.
- `background_job_overdue_intervals{name}`: time since each background job's last
  run ended, in its own intervals (about 1 when it runs on time).

- `dependency_up{dependency}` (the `/health/ready` checks);
- live calls: `live_audio_chunks_total{stream,outcome}`,
  `live_audio_chunk_processing_seconds`,
  `ai_provider_request_duration_seconds{provider}` and
  `ai_provider_errors_total{provider}` (asr, language, diarization, llm), and
  `speaker_roles_decided_total{method}` (track, content, llm, other_speaker).

### Prometheus, Grafana and e-mail alerts

`deploy/docker-compose.prod.yml` also runs the monitoring stack, configured
in `deploy/monitoring/`:

| Service      | What it does                                                     |
|--------------|------------------------------------------------------------------|
| prometheus   | Scrapes the backend every 15 s (sends `METRICS_TOKEN`); keeps 30 days (`PROMETHEUS_RETENTION`). |
| alertmanager | E-mails alerts to `ALERT_EMAIL_TO` through `SMTP_SMARTHOST` (STARTTLS), critical ones repeated hourly, others every 4 h, plus a "resolved" mail. See [E-mail alerts](#e-mail-alerts). |
| grafana      | At `https://<GRAFANA_DOMAIN>` through caddy (and `127.0.0.1:GRAFANA_PORT` on the server). Sign in with `GRAFANA_ADMIN_USER` / `GRAFANA_ADMIN_PASSWORD`. Opens on the **Multilingual Call Intelligence** dashboard. |

Set the monitoring values in `deploy/.env.production` (see the example
file).

Upgrading a server that already ran Prometheus 2 and Grafana 11: both
upgrade their stored data on first start, with nothing to do by hand. There
is no simple way back: Prometheus 3's data opens only in Prometheus 2.55 or
later, and Grafana does not go back a major version. Take a backup of the
`prometheus_data` and `grafana_data` volumes before pulling the new images
if the history matters.

Alert rules (`deploy/monitoring/prometheus/alerts.yml`):

| Alert | Fires when |
|---|---|
| BackendDown (critical) | `/metrics` cannot be scraped for 2 min |
| DependencyDown (critical) | a `/health/ready` dependency fails for 2 min |
| AsrFailing (critical) | more than 20% of speech-to-text calls fail for 10 min |
| HighServerErrorRate | more than 5% of requests return 5xx for 10 min |
| SlowApi | API p95 above 2 s for 15 min |
| AsrSlow / DiarizationSlow | ASR p95 above 5 s / diarization p95 above 3 s |
| LlmFailing | more than 20% of LLM calls fail (usually Groq 429s: a call uses about 13,000 tokens; see "LLM usage and Groq limits" in the README) |
| LiveChunksFailing / LiveTranscriptLagging | more than 20% of chunks fail / chunk-to-transcript p95 above 8 s |
| PostCallProcessingStuck | calls without a post-call summary for 30 min |
| PostCallRepairGaveUp | the repair sweep gave up on a call |
| BackgroundJobNotRunning | a background job (repair, stale calls, summary texts) has not finished a run for 3 of its intervals, for 10 min |
| CriticalEscalationOpen | a critical escalation is unacknowledged for 15 min |

The thresholds are starting points. Tune them once you know real call
volumes.

#### E-mail alerts

Each e-mail's subject names the alert and its severity, e.g.
`[Call Intelligence] FIRING CRITICAL: BackendDown - The backend is not
answering /metrics`. The body lists every firing alert with its "what to
check" description and start time (UTC), and links to the Grafana dashboard
when `GRAFANA_URL` is set. When the alert clears, a "RESOLVED" e-mail
follows. The layout is in `deploy/monitoring/alertmanager/templates/email.tmpl`.

SMTP settings in `deploy/.env.production`:

| Provider | `SMTP_SMARTHOST` | `SMTP_USERNAME` / `ALERT_EMAIL_FROM` | `SMTP_PASSWORD` |
|---|---|---|---|
| Gmail | `smtp.gmail.com:587` | your Gmail address | an App Password (myaccount.google.com/apppasswords; needs 2-Step Verification), without spaces |
| Yahoo | `smtp.mail.yahoo.com:587` | your Yahoo address | an app password (login.yahoo.com/account/security → Generate app password) |
| Other | `host:587` | as your provider says | as your provider says |

Your normal account password does not work for Gmail or Yahoo. Keep
`SMTP_REQUIRE_TLS=true` for any real mail server.

**Try it locally first (no real e-mail).** The local monitoring stack runs
the same Alertmanager config and template but sends to
[Mailpit](https://mailpit.axllent.org/), a mail catcher that keeps every
message and relays nothing:

```bash
docker compose -f deploy/monitoring/local/docker-compose.yml up -d
```

```bash
sh deploy/monitoring/send-test-alert.sh
```

Open http://localhost:8025. The test e-mail arrives in about 30 s.
`send-test-alert.sh critical` fires a critical one, and
`send-test-alert.sh --resolve` (or `--resolve critical`) clears it, which
sends the "resolved" e-mail. The script only talks to an Alertmanager on
this machine. The real rules also fire locally: stop the backend for 2
minutes and a `BackendDown` e-mail appears in Mailpit.

**Test production on purpose.** This sends a real e-mail to `ALERT_EMAIL_TO`:

```bash
docker compose -f deploy/docker-compose.prod.yml --env-file deploy/.env.production exec alertmanager amtool alert add alertname=TestAlert severity=warning test=true --annotation=summary="Test alert: ignore this message" --annotation=description="Checking that alert e-mails arrive." --alertmanager.url=http://localhost:9093
```

If nothing arrives, the reason is in the Alertmanager log (look for
`Notify for alerts failed`; `535` means a wrong username or app password):

```bash
docker compose -f deploy/docker-compose.prod.yml --env-file deploy/.env.production logs alertmanager
```

#### Checking the configuration

CI runs these checks on every push. Run them yourself after editing the
monitoring files. They only read the files and send nothing.

Prometheus config and alert rules:

```bash
docker run --rm --entrypoint /bin/sh -v "$PWD/deploy/monitoring/prometheus/prometheus.yml:/etc/prometheus/prometheus.yml:ro" -v "$PWD/deploy/monitoring/prometheus/alerts.yml:/etc/prometheus/alerts.yml:ro" prom/prometheus:v3.16.0 -c "touch /tmp/metrics_token && promtool check config /etc/prometheus/prometheus.yml"
```

Alertmanager config and e-mail template, rendered as at start-up:

```bash
docker run --rm --entrypoint /bin/sh -e ALERT_EMAIL_TO=oncall@example.com -e SMTP_SMARTHOST=smtp.example.com:587 -v "$PWD/deploy/monitoring/alertmanager/alertmanager.yml:/etc/alertmanager/alertmanager.template.yml:ro" -v "$PWD/deploy/monitoring/alertmanager/templates:/etc/alertmanager/templates:ro" -v "$PWD/deploy/monitoring/alertmanager/entrypoint.sh:/etc/alertmanager/entrypoint.sh:ro" prom/alertmanager:v0.35.1 /etc/alertmanager/entrypoint.sh --check
```

Logs go to stdout. `LOG_FORMAT=json` writes one JSON object per line. Each
request logs method, path, status and duration, and every log line carries
a `request_id`. It is returned to clients as `X-Request-ID` (an incoming
`X-Request-ID` is reused), so a user's error report can be traced in the
logs.

## Keeping and erasing customer data

Calls hold personal data: what the customer said, their number, name and
vehicle, the texts sent to them. Keep them no longer than needed:

- **Retention**: `CALL_RETENTION_DAYS` erases completed calls that many
  days after they ended, with everything stored about them (transcript,
  customer link, summaries, texts, alerts, ratings, escalations, complaints,
  learning records, AI-log prompts, the recording and the off-site copies).
  0 (the default) keeps them. The check runs every
  `LOG_RETENTION_SWEEP_SECONDS`, up to 200 calls at a time. Recordings and
  the logs keep their own, usually shorter, periods.
- **A customer asks to be erased**: from the backend container, first a dry
  run that lists their calls, then the same with `--yes`:

  ```bash
  docker compose -f deploy/docker-compose.prod.yml exec backend \
    python -m app.cli erase-customer --phone 9845000001
  docker compose -f deploy/docker-compose.prod.yml exec backend \
    python -m app.cli erase-customer --phone 9845000001 --yes
  ```

  (`--customer-id` takes the CRM id instead.) The audit log records that an
  erasure was done, with a fingerprint of the number, never the number.

Neither reaches database backups already taken (they expire after
`BACKUP_RETENTION_DAYS`) or the CRM, which is another system. Accepted
complaint themes keep their name but lose the erased calls and their
example wording; themes still waiting for review are dropped and found
again from the calls that remain.

## Backups

Redis holds only live, reconstructible state. What must survive the server
is the database, the recordings and the keys.

### Copies off the server

Set `ARCHIVE_STORAGE_PROVIDER=s3` with the bucket, its keys and an
`ARCHIVE_ENCRYPTION_KEY` (see `deploy/.env.production.example`). Then, every
five minutes, the backend copies to the bucket:

- each kept recording, exactly as it is stored (already encrypted with
  `RECORDING_ENCRYPTION_KEY`), under `recordings/<year>/<month>/`;
- each finished call's transcript, fifteen minutes after the call ends,
  encrypted with `ARCHIVE_ENCRYPTION_KEY`, under `transcripts/<year>/<month>/`.

When retention removes a recording its copy is removed too. Transcript
copies are kept. A copy that fails is tried again at the next sweep and
counted in `offsite_copies_total{outcome="failed"}`.

Once a day each stored recording is compared with the SHA-256 noted when it
was written. A file that is missing or changed is restored from its copy; a
copy that is missing is sent again; a recording with no good copy left is
marked lost, listed under Administration > Data safety and logged as an
error (`recording_integrity_checks_total{result="lost"}`). The daily check
compares the copy's size, not its content: the content is read only when a
file has to be restored.

**Keep both keys somewhere else** (a password manager, a printed copy in a
safe). The bucket without `RECORDING_ENCRYPTION_KEY` and
`ARCHIVE_ENCRYPTION_KEY` is unreadable, to you as much as to anyone else.

### Database backups

With `BACKUP_ENABLED=true` the backend runs `pg_dump` once a day, encrypts
the dump with `ARCHIVE_ENCRYPTION_KEY` and puts it in the same storage under
`backups/`. Backups older than `BACKUP_RETENTION_DAYS` (14) are removed, but
never the newest good one. Each attempt is listed under Administration >
Data safety, failed ones with the reason, and "Back up now" makes one at
once. With several backend containers only one of them makes each backup.

`pg_dump` must be at least as new as the database server. The Docker image
installs it; elsewhere install the PostgreSQL client and, if it is not on
the path, set `BACKUP_PG_DUMP_PATH`.

### Restoring

From `backend/` (or `docker compose exec backend`), with the same
`ARCHIVE_*` settings the backups were made with:

```bash
python -m scripts.restore_backup --list
python -m scripts.restore_backup --latest --out restore.dump
pg_restore --list restore.dump          # look inside before using it
createdb -h HOST -U USER restored_calls
pg_restore --no-owner -h HOST -U USER -d restored_calls restore.dump
```

Always restore into an **empty** database, check it, and then point
`DATABASE_URL` at it. Never restore over the live one. Practise this once
before you need it: a backup nobody has restored is a hope, not a backup.

A recording whose file is lost comes back by itself at the next check.
A transcript copy is a JSON file encrypted like a backup; it is for
keeping, and nothing reads it back into the application.

## Replication

`deploy/docker-compose.replica.yml` adds a second PostgreSQL server that
follows the first continuously, a few moments behind at most. It is
read-only until you switch over to it.

```bash
# REPLICATION_PASSWORD must be set in deploy/.env.production
docker compose -f deploy/docker-compose.prod.yml -f deploy/docker-compose.replica.yml \
  --env-file deploy/.env.production up -d
```

On a database that already holds data, allow the replica in once (a new
database does this by itself):

```bash
docker compose -f deploy/docker-compose.prod.yml -f deploy/docker-compose.replica.yml \
  --env-file deploy/.env.production exec postgres sh /docker-entrypoint-initdb.d/10-replication.sh
```

Adding the replica restarts the primary once (it needs `wal_level=replica`),
so do it outside calling hours.

Check that it follows:

```bash
docker compose ... exec postgres psql -U calls -d multilingual_call_intelligence \
  -c "SELECT client_addr, state, replay_lag FROM pg_stat_replication"
```

One row with `state = streaming` means it is in step.

**Where the replica runs matters.** On the same machine it protects against
a damaged database, not against losing the machine. For that, run the
`postgres-replica` service on a second machine with `REPLICA_PRIMARY_HOST`
set to the first one's address, and open port 5432 between the two only.

### Switching over

When the primary is lost:

1. Make sure the old primary is really stopped and stays stopped
   (`docker compose ... stop postgres`). Two servers taking writes at once
   cannot be merged afterwards.
2. Promote the replica:
   `docker compose ... exec postgres-replica psql -U calls -d multilingual_call_intelligence -c "SELECT pg_promote()"`
3. Point the backend at it: set `DATABASE_URL` to the replica's host
   (`postgres-replica` in the compose network) and restart the backend
   containers.
4. Whatever the old primary had not yet sent is lost: normally nothing, at
   worst the last moments before it failed.
5. Before the old primary is started again, empty its data volume and bring
   it back as a replica of the new primary. Do not start it as it was.

This is a manual switch. Nothing promotes the replica by itself, and
nothing here spreads reads over the two servers.
