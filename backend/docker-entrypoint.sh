#!/bin/sh
# Applies database migrations (unless RUN_MIGRATIONS=false), then starts the
# API. One worker per container: live telephony streams and background jobs
# live in the process, so scale by running more containers with
# LIVE_STATE_STORE_PROVIDER=redis rather than more workers.
set -e

if [ "${RUN_MIGRATIONS:-true}" = "true" ]; then
    echo "Applying database migrations..."
    alembic upgrade head
fi

# X-Forwarded-For is believed only from the proxies in front of the API (nginx
# and caddy on the private container network), so a client cannot name its
# own address: the per-address sign-in limit and the audit log rely on it.
# "*" would trust anyone. Set FORWARDED_ALLOW_IPS to the proxy's address when
# it is not on a private network.
exec uvicorn main:app \
    --host 0.0.0.0 \
    --port "${PORT:-8000}" \
    --proxy-headers \
    --forwarded-allow-ips "${FORWARDED_ALLOW_IPS:-127.0.0.1,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16}" \
    --no-access-log
