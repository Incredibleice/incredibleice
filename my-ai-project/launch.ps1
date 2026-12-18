# Runs the AI lab in the background, with no window, and opens it.
# The desktop icon and the start-at-login entry both call this script.
#
#   .\launch.ps1              start the server if it isn't running, open the browser
#   .\launch.ps1 -NoBrowser   start the server only (used at login)
#   .\launch.ps1 -Stop        stop the background server
#
# Logs: %USERPROFILE%\.ailab\server.log and server.err.log
param([switch]$NoBrowser, [switch]$Stop)
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

$port = 8765
$url  = "http://127.0.0.1:$port"
$home_ = Join-Path $env:USERPROFILE ".ailab"
New-Item -ItemType Directory -Force $home_ | Out-Null
$out = Join-Path $home_ "server.log"
$err = Join-Path $home_ "server.err.log"

function Test-Lab {
    try { (Invoke-WebRequest "$url/" -UseBasicParsing -TimeoutSec 2).StatusCode -eq 200 } catch { $false }
}

# ---- stop --------------------------------------------------------------------
if ($Stop) {
    $conn = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue
    if ($conn) { $conn | ForEach-Object { Stop-Process -Id $_.OwningProcess -Force }; "AI lab stopped." }
    else { "AI lab was not running." }
    exit
}

# ---- start (only if it isn't already running) --------------------------------
if (-not (Test-Lab)) {
    if (-not (Test-Path .venv)) {        # first run: private Python environment
        py -3 -m venv .venv
        .\.venv\Scripts\python -m pip install --quiet -r requirements.txt
    }
    # A relative path, because "GIT Workspace" has a space in it.
    $py = ".venv\Scripts\python.exe"
    $hidden = @{ WindowStyle = "Hidden"; WorkingDirectory = $PSScriptRoot;
                 RedirectStandardOutput = $out; RedirectStandardError = $err }

    if ((Get-Command bws -ErrorAction SilentlyContinue) -and $env:BWS_ACCESS_TOKEN -and $env:BWS_PROJECT_ID) {
        # Keys from Bitwarden, injected into this one process. Nothing on disk.
        Start-Process bws -ArgumentList @("run", "--project-id", $env:BWS_PROJECT_ID, "--", "$py -m lab serve") @hidden
    }
    else {
        if (Test-Path .env) {            # quick-test fallback; .env is git-ignored
            Get-Content .env | Where-Object { $_ -match '^\s*([A-Z_]+)\s*=\s*(.+)$' } |
                ForEach-Object { [Environment]::SetEnvironmentVariable($Matches[1], $Matches[2].Trim()) }
        }
        if (-not $env:OPENROUTER_API_KEY -and -not $env:LAB_BACKEND) {
            $env:LAB_BACKEND = "mock"    # no key yet: still opens, on the free fake model
        }
        Start-Process $py -ArgumentList @("-m", "lab", "serve") @hidden
    }

    # Wait for it to answer (the first start after a reboot can take a few seconds).
    $deadline = (Get-Date).AddSeconds(30)
    while (-not (Test-Lab) -and (Get-Date) -lt $deadline) { Start-Sleep -Milliseconds 500 }
    if (-not (Test-Lab)) {
        if (-not $NoBrowser) {
            Add-Type -AssemblyName PresentationFramework
            [System.Windows.MessageBox]::Show("The AI lab didn't start. See $err", "AI Lab") | Out-Null
        }
        exit 1
    }
}

if (-not $NoBrowser) { Start-Process $url }
