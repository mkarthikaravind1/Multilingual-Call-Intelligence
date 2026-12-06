FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016

WORKDIR /app
# The pinned base image is rebuilt upstream only now and then: the upgrade
# takes Debian's security fixes released since.
RUN apt-get update && apt-get upgrade -y && rm -rf /var/lib/apt/lists/*
# Every package pinned to its file hash (see requirements.lock).
COPY requirements.lock .
RUN pip install --no-cache-dir --require-hashes -r requirements.lock
COPY bridge ./bridge

RUN useradd --system --no-create-home bridge
USER bridge

CMD ["python", "-m", "bridge"]
