# Adds the AI Lab icon to your desktop and Start menu, and starts the lab
# in the background whenever you sign in to Windows.
#
#   .\install-shortcuts.ps1           install (run once; no admin needed)
#   .\install-shortcuts.ps1 -Remove   remove all three
#
# To pause start-at-login without removing it:
#   Task Manager > Startup apps > AI Lab > Disable.
param([switch]$Remove)
$ErrorActionPreference = "Stop"

$here     = $PSScriptRoot
$launcher = Join-Path $here "launch.ps1"
$icon     = Join-Path $here "assets\ai-lab.ico"
$places = @{
    Desktop = Join-Path ([Environment]::GetFolderPath("Desktop"))  "AI Lab.lnk"
    Start   = Join-Path ([Environment]::GetFolderPath("Programs")) "AI Lab.lnk"
    Login   = Join-Path ([Environment]::GetFolderPath("Startup"))  "AI Lab.lnk"
}

if ($Remove) {
    $places.Values | ForEach-Object { Remove-Item $_ -ErrorAction SilentlyContinue }
    "Removed the AI Lab shortcuts. Stop a running server with .\launch.ps1 -Stop"
    exit
}

function New-Shortcut($path, $extraArgs) {
    $shell = New-Object -ComObject WScript.Shell
    $s = $shell.CreateShortcut($path)
    $s.TargetPath       = "powershell.exe"
    $s.Arguments        = "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$launcher`" $extraArgs"
    $s.WorkingDirectory = $here
    $s.IconLocation     = "$icon,0"
    $s.WindowStyle      = 7          # start minimized, so no console flashes up
    $s.Description      = "AI Lab: your model harness"
    $s.Save()
}

New-Shortcut $places.Desktop ""
New-Shortcut $places.Start   ""
New-Shortcut $places.Login   "-NoBrowser"
"Installed:"
$places.GetEnumerator() | ForEach-Object { "  {0,-8} {1}" -f $_.Key, $_.Value }
"Double-click 'AI Lab' on the desktop to open it. It also starts by itself when you sign in."
