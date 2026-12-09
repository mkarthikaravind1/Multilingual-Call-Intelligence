# Speech-to-text server (Indic-Transcribe by default).
#
# One image for GPU and CPU: the torch wheels from PyPI carry their own CUDA
# libraries, so the GPU is used when the container is started with GPU access
# (docker run --gpus all, or the compose service's GPU reservation) on a host
# with the NVIDIA driver and NVIDIA Container Toolkit, such as an AWS
# g4dn.xlarge with the Deep Learning AMI.
#
# The model is NOT baked in: mount the folder made by
# scripts/download_model.py at /models (see deploy/docker-compose.prod.yml).
#
#   docker build -t speech-server .
#   docker run --gpus all -p 8090:8090 -v $PWD/../models:/models:ro \
#     -e SPEECH_SERVER_TOKEN=... speech-server
FROM python:3.12-slim

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONUNBUFFERED=1 \
    MODEL_BACKEND=indic-transcribe \
    MODEL_NAME_OR_PATH=/models/indic-transcribe-flex \
    HF_HUB_OFFLINE=1 \
    PIP_DEFAULT_TIMEOUT=120 \
    PIP_RETRIES=10

# --build-arg PREFER_IPV4=true: where Docker's IPv6 does not route (downloads
# from PyPI then hang), look up IPv4 addresses first. Off by default.
ARG PREFER_IPV4=false
RUN if [ "$PREFER_IPV4" = "true" ]; then echo "precedence ::ffff:0:0/96 100" >> /etc/gai.conf; fi

RUN apt-get update && apt-get upgrade -y && apt-get install -y --no-install-recommends \
    ffmpeg \
    libsndfile1 \
    curl \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# --build-arg TORCH_INDEX_URL=https://download.pytorch.org/whl/cpu: a CPU-only
# image (torch about 190 MB instead of about 3 GB of CUDA libraries), for a
# machine without an NVIDIA GPU. Empty (default): torch from PyPI, with CUDA.
ARG TORCH_INDEX_URL=""
COPY requirements.txt .
RUN pip install --no-cache-dir --upgrade pip && \
    if [ -n "$TORCH_INDEX_URL" ]; then \
      pip install --no-cache-dir --index-url "$TORCH_INDEX_URL" \
        "$(grep '^torch==' requirements.txt)" "$(grep '^torchaudio==' requirements.txt)"; \
    fi && \
    pip install --no-cache-dir -r requirements.txt

COPY app ./app
COPY scripts ./scripts

RUN useradd --create-home --uid 10001 speech && chown -R speech /app
USER speech

EXPOSE 8090

# Loading the model takes a minute or two; /health answers 503 until then.
HEALTHCHECK --interval=30s --timeout=5s --start-period=180s --retries=3 \
    CMD curl -f http://localhost:8090/health || exit 1

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8090"]
