# API server image. Python 3.12, the version the tests run on (audioop and
# passlib, which kept it off 3.13, are no longer used).
FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# pg_dump, for the automatic database backups (BACKUP_ENABLED). It must be
# at least as new as the database server: Debian 13 ships version 17, which
# backs up the PostgreSQL 16 of the compose file.
# The pinned base image is rebuilt upstream only now and then: the
# upgrade takes Debian's security fixes released since.
RUN apt-get update \
    && apt-get upgrade -y \
    && apt-get install -y --no-install-recommends postgresql-client \
    && rm -rf /var/lib/apt/lists/*

# The lock pins every package, its own dependencies included, to one file
# hash: a changed or substituted package on PyPI fails the build.
COPY requirements-api.lock ./
RUN pip install --no-cache-dir --require-hashes -r requirements-api.lock

# Local pyannote diarization needs the (large) ML stack; hosted providers
# don't. Build with --build-arg INSTALL_DIARIZATION=true to include it.
ARG INSTALL_DIARIZATION=false
COPY requirements-diarization.txt ./
RUN if [ "$INSTALL_DIARIZATION" = "true" ]; then pip install -r requirements-diarization.txt; fi

COPY alembic.ini main.py docker-entrypoint.sh ./
COPY alembic ./alembic
COPY app ./app
# For scripts/restore_backup.py (fetching a database backup back).
COPY scripts ./scripts

# /app/data is where recordings go: made here so that the volume mounted
# over it starts out owned by the user the server runs as.
RUN useradd --system --uid 10001 --home-dir /app appuser \
    && chmod +x docker-entrypoint.sh \
    && mkdir -p /app/data \
    && chown -R appuser /app
USER appuser

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health/live', timeout=4).status == 200 else 1)"

ENTRYPOINT ["./docker-entrypoint.sh"]
