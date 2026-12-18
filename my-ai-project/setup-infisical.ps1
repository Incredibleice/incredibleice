# One-time: let the lab read its keys from Infisical.
#
#   .\setup-infisical.ps1
#
# You'll paste three things (from app.infisical.com):
#   1. Project ID      ai-lab > Project settings          (not secret; saved as a user setting)
#   2. Client ID       Organization > Identities > ai-lab-laptop > Universal Auth
#   3. Client secret   same place (hidden while you type)
# The client ID and secret go into Windows Credential Manager, never a file.
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$py = ".\.venv\Scripts\python.exe"

& $py -m pip install --quiet -r requirements.txt          # adds keyring if missing

$project = Read-Host "Infisical project ID for ai-lab"
[Environment]::SetEnvironmentVariable("INFISICAL_PROJECT_ID", $project.Trim(), "User")
[Environment]::SetEnvironmentVariable("INFISICAL_ENV", "dev", "User")
$env:INFISICAL_PROJECT_ID = $project.Trim(); $env:INFISICAL_ENV = "dev"

& $py labsecrets.py store-identity

Write-Host "`nWhere each key now comes from (values are never shown):"
& $py labsecrets.py OPENROUTER_API_KEY TAVILY_API_KEY
Write-Host "`nIf both say 'infisical', you can delete the keys from .env. Restart the lab:"
Write-Host "  .\launch.ps1 -Stop; .\launch.ps1"
