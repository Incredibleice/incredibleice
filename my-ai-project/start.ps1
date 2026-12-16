# Start the AI lab on Windows.
#   .\start.ps1            web UI; key from Bitwarden if set up, else mock mode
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
elseif ((Get-Command bws -ErrorAction SilentlyContinue) -and $env:BWS_ACCESS_TOKEN -and $env:BWS_PROJECT_ID) {
    Write-Host "Keys from Bitwarden Secrets Manager (nothing written to disk)."
    if (-not $Chat) { Start-Process "http://127.0.0.1:8765" }
    bws run --project-id $env:BWS_PROJECT_ID -- "$py -m lab $cmd"
}
elseif ($env:OPENROUTER_API_KEY -or (Test-Path .env)) {
    if (Test-Path .env) {   # quick-test fallback; .env is git-ignored
        Get-Content .env | Where-Object { $_ -match '^\s*([A-Z_]+)\s*=\s*(.+)$' } |
            ForEach-Object { [Environment]::SetEnvironmentVariable($Matches[1], $Matches[2].Trim()) }
    }
    if (-not $Chat) { Start-Process "http://127.0.0.1:8765" }
    & $py -m lab $cmd
}
else {
    Write-Host "No key found (Bitwarden or .env). Starting in mock mode so you can try the UI."
    $env:LAB_BACKEND = "mock"
    if (-not $Chat) { Start-Process "http://127.0.0.1:8765" }
    & $py -m lab $cmd
}
