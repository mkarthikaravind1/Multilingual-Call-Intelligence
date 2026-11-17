# PowerShell Startup Script for Call Analysis LLM Server (CPU / Windows)
$ErrorActionPreference = "Stop"
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location (Join-Path $ScriptDir "..")

Write-Host "==========================================================" -ForegroundColor Cyan
Write-Host "Starting Call Analysis LLM Server (CPU / llama.cpp)" -ForegroundColor Cyan
Write-Host "==========================================================" -ForegroundColor Cyan

if (-not (Test-Path ".env")) {
    Write-Host "[!] .env not found. Copying .env.example to .env..." -ForegroundColor Yellow
    Copy-Item ".env.example" ".env"
}

# Parse .env file
Get-Content ".env" | ForEach-Object {
    $line = $_.Trim()
    if ($line -and -not $line.StartsWith("#")) {
        $parts = $line.Split("=", 2)
        if ($parts.Length -eq 2) {
            [System.Environment]::SetEnvironmentVariable($parts[0].Trim(), $parts[1].Trim(), "Process")
        }
    }
}

# Safety: mock fallback is disabled by default
if (-not $env:ALLOW_MOCK_FALLBACK) {
    $env:ALLOW_MOCK_FALLBACK = "false"
}

$ProxyPort = if ($env:PROXY_PORT) { $env:PROXY_PORT } else { "8091" }

if (-not $env:API_KEY -or $env:API_KEY -eq "replace-with-your-secure-api-key") {
    Write-Host "[!] WARNING: API_KEY is empty or set to placeholder. Please set a secure key in .env" -ForegroundColor Yellow
}

if (Get-Command docker -ErrorAction SilentlyContinue) {
    Write-Host "[+] Launching CPU containers via Docker Compose (llama-cpu + api-proxy-cpu)..." -ForegroundColor Green
    docker compose --profile cpu up -d --build
} else {
    Write-Host "[+] Starting Gateway Proxy on port $ProxyPort (requires upstream llama.cpp on port 8000)..." -ForegroundColor Green
    python proxy/main.py
}
