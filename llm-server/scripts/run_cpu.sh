#!/usr/bin/env bash
set -e

DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )/.." >/dev/null 2>&1 && pwd )"
cd "$DIR"

echo "=========================================================="
echo "Starting Call Analysis LLM Server (CPU / llama.cpp Stack)"
echo "=========================================================="

if [ ! -f .env ]; then
    echo "[!] .env not found. Copying .env.example to .env..."
    cp .env.example .env
fi

set -a
source .env
set +a

# Safety: mock fallback is disabled by default
export ALLOW_MOCK_FALLBACK="${ALLOW_MOCK_FALLBACK:-false}"

if [ -z "$API_KEY" ] || [ "$API_KEY" = "replace-with-your-secure-api-key" ]; then
    echo "[!] WARNING: API_KEY is empty or set to placeholder. Please set a secure key in .env"
fi

if command -v docker &> /dev/null && docker compose version &> /dev/null; then
    echo "[+] Launching CPU profile with Docker Compose (llama-cpu + api-proxy-cpu)..."
    docker compose --profile cpu up -d --build
    echo "[+] CPU Service running on port ${PROXY_PORT:-8091}"
else
    echo "[!] Docker not found. Starting Gateway Proxy in production mode (requires upstream llama.cpp on ${UPSTREAM_ENGINE_URL:-http://localhost:8000})..."
    python3 proxy/main.py
fi
