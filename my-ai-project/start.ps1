# Start the AI lab on Windows.
#   .\start.ps1            web UI; keys from Infisical or .env, else mock mode
#   .\start.ps1 -Mock      web UI on the free fake model
#   .\start.ps1 -Chat      terminal chat instead of the web UI
param([switch]$Mock, [switch]$Chat)
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

# 1. A private Python environment for this project (first run only).
if (-not (Test-Path .venv)) {
    Write-Host "Creating .venv and installing requirements..."
    py -3 -m venv .venv
    .\.venv\Scripts\python -m pip install --quiet -r requirements.txt
}
$py = ".\.venv\Scripts\python.exe"
$cmd = if ($Chat) { "chat" } else { "serve" }

# 2. Pick where the key comes from.
if ($Mock) {
    $env:LAB_BACKEND = "mock"
    & $py -m lab $cmd
}
elseif ((& $py labsecrets.py OPENROUTER_API_KEY) -notmatch "missing") {
    # Keys from Infisical (or .env as the fallback), injected into this one process.
    & $py labsecrets.py OPENROUTER_API_KEY TAVILY_API_KEY     # where each comes from, never the value
    if (-not $Chat) { Start-Process "http://127.0.0.1:8765" }
    & $py labsecrets.py run -- $py -m lab $cmd
}
else {
    Write-Host "No key found (Infisical or .env). Starting in mock mode so you can try the UI."
    $env:LAB_BACKEND = "mock"
    if (-not $Chat) { Start-Process "http://127.0.0.1:8765" }
    & $py -m lab $cmd
}
