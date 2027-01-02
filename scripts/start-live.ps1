# Start Jarvis and share it on the internet through Tailscale Funnel.
#
#   powershell -ExecutionPolicy Bypass -File scripts\start-live.ps1
#   powershell -ExecutionPolicy Bypass -File scripts\start-live.ps1 -HttpsPort 443
#
# What it does, in order:
#   1. finds Tailscale and checks you're signed in
#   2. starts the Jarvis server (port 8000) in its own window, if it isn't running
#   3. opens the public link with Tailscale Funnel (HTTPS, port 8443 by default)
#   4. safety check: opens the public link itself and confirms Jarvis treats it
#      as the internet (visitors can't reach your files or keys). If not, it
#      closes the link again.
# Keep the Jarvis window open; closing it takes the site offline.

param(
    [int]$HttpsPort = 8443,
    [int]$LocalPort = 8000,
    [switch]$Restart   # stop a running Jarvis first (after installing an update)
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

function Say($text, $color = "Cyan") { Write-Host $text -ForegroundColor $color }

# 1. Tailscale
$ts = Get-Command tailscale -ErrorAction SilentlyContinue
if (-not $ts) {
    $env:Path += ";C:\Program Files\Tailscale"
    $ts = Get-Command tailscale -ErrorAction SilentlyContinue
}
if (-not $ts) { Say "Tailscale isn't installed. Install it from https://tailscale.com/download and sign in." "Red"; exit 1 }
try { $status = tailscale status --json | ConvertFrom-Json } catch { Say "Tailscale isn't running. Open the Tailscale app and sign in." "Red"; exit 1 }
if ($status.BackendState -ne "Running") { Say "Tailscale is not connected. Open the Tailscale app and sign in." "Red"; exit 1 }
$dns = $status.Self.DNSName.TrimEnd(".")
$public = if ($HttpsPort -eq 443) { "https://$dns" } else { "https://${dns}:$HttpsPort" }

# 2. Jarvis server
function Test-Jarvis {
    try { Invoke-RestMethod "http://localhost:$LocalPort/v1/auth/config" -TimeoutSec 3 | Out-Null; return $true } catch { return $false }
}
if ($Restart) {
    Get-NetTCPConnection -LocalPort $LocalPort -State Listen -ErrorAction SilentlyContinue |
        Select-Object -ExpandProperty OwningProcess -Unique |
        ForEach-Object { Stop-Process -Id $_ -Force -ErrorAction SilentlyContinue }
    Start-Sleep -Seconds 2
}
if (-not (Test-Jarvis)) {
    Say "Starting Jarvis (a new window opens; keep it open)..."
    Start-Process powershell -ArgumentList "-NoExit", "-Command", "Set-Location '$root'; uv run --no-sync jarvis serve --port $LocalPort" -WindowStyle Minimized
    $ok = $false
    foreach ($i in 1..60) { Start-Sleep -Seconds 2; if (Test-Jarvis) { $ok = $true; break } }
    if (-not $ok) { Say "Jarvis didn't start. Open the minimized Jarvis window to see the error." "Red"; exit 1 }
}
Say "Jarvis is running on http://localhost:$LocalPort" "Green"

# 3. Public link
Say "Opening the public link..."
tailscale funnel --bg --https=$HttpsPort $LocalPort | Out-Null
if ($LASTEXITCODE -ne 0) {
    Say "Tailscale Funnel could not start. Enable HTTPS and Funnel for your tailnet at https://login.tailscale.com/admin/dns and try again." "Red"
    exit 1
}

# 4. Safety check through the public link
$cfg = $null
foreach ($i in 1..10) {
    try { $cfg = Invoke-RestMethod "$public/v1/auth/config" -TimeoutSec 8; break } catch { Start-Sleep -Seconds 3 }
}
if (-not $cfg) {
    Say "The public link doesn't answer yet. Wait a minute and open $public in your browser." "Yellow"
} elseif ($cfg.remote -ne $true) {
    tailscale funnel --https=$HttpsPort off | Out-Null
    Say "SAFETY STOP: visitors would look like this computer, so the public link was closed again. Nothing was shared; ask for help before trying again." "Red"
    exit 1
} else {
    Say "Safety check passed: visitors use the chat only." "Green"
}

Write-Host ""
Say "  Your live Jarvis link:  $public" "Green"
Write-Host ""
Say "Share that link. It works while this laptop is on, awake and online."
Say "To stop sharing:  tailscale funnel --https=$HttpsPort off"
