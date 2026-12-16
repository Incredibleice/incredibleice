# Rotate the harness's OpenRouter key (Windows). Dry run unless -Apply.
#
#   .\scripts\rotate-openrouter-key.ps1           # show what would happen
#   .\scripts\rotate-openrouter-key.ps1 -Apply    # rotate now
#   .\scripts\rotate-openrouter-key.ps1 -Schedule # run -Apply at 9:00 on the 1st of each month
#
# Needs the Infisical settings from README "Secrets" (INFISICAL_PROJECT_ID as a
# user environment variable, the machine identity in Windows Credential Manager
# via `python harness\labsecrets.py store-identity`) and OPENROUTER_MANAGEMENT_KEY
# stored in Infisical.
param([switch]$Apply, [switch]$Schedule, [switch]$ScheduledRun)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$py = (Get-Command python).Source

if ($Schedule) {
    $action = New-ScheduledTaskAction -Execute "powershell.exe" `
        -Argument "-NoProfile -ExecutionPolicy Bypass -File `"$PSCommandPath`" -Apply -ScheduledRun" -WorkingDirectory $root
    # Task Scheduler has no "monthly" in New-ScheduledTaskTrigger, so use a
    # daily trigger and let the script skip every day except the 1st.
    $trigger = New-ScheduledTaskTrigger -Daily -At 9am
    $settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -RunOnlyIfNetworkAvailable
    Register-ScheduledTask -TaskName "AI lab - rotate OpenRouter key" -Action $action `
        -Trigger $trigger -Settings $settings -Force | Out-Null
    Write-Host "Scheduled: daily check at 9:00, rotates only on the 1st of the month."
    exit 0
}

$log = Join-Path $env:USERPROFILE ".ailab\rotation.log"
New-Item -ItemType Directory -Force -Path (Split-Path $log) | Out-Null
if ($ScheduledRun -and (Get-Date).Day -ne 1) { exit 0 }   # only rotate on the 1st
$pyArgs = @("$root\harness\rotate_openrouter_key.py")
if ($Apply) { $pyArgs += "--apply" }
"=== $(Get-Date -Format s)" | Out-File -FilePath $log -Append
& $py @pyArgs 2>&1 | Tee-Object -FilePath $log -Append
exit $LASTEXITCODE
