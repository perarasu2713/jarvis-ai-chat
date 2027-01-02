# Copy the settings your cloud server needs to the clipboard, ready to paste
# into Render ("Add from .env"). Keys are never shown on screen.
#
#   powershell -ExecutionPolicy Bypass -File scripts\cloud-env.ps1

$ErrorActionPreference = "Stop"
$dir = Join-Path $env:USERPROFILE ".openjarvis"
$found = @{}
foreach ($name in "cloud-keys.env", "auth.env") {
    $file = Join-Path $dir $name
    if (Test-Path $file) {
        foreach ($line in Get-Content $file) {
            if ($line -match '^\s*([A-Z_]+)\s*=\s*(.+?)\s*$') { $found[$matches[1]] = $matches[2].Trim('"', "'") }
        }
    }
}
Write-Host ""
$db = (Read-Host "Paste your Neon connection string (starts with postgresql://)").Trim().Trim('"', "'")
if ($db -match '(postgres(ql)?://\S+)') { $db = $matches[1].Trim('"', "'") }
if ($db -notmatch '^postgres(ql)?://') { Write-Host "That isn't a Neon connection string. It must start with postgresql://" -ForegroundColor Red; exit 1 }
$owner = (Read-Host "Your Google email (the owner of Jarvis)").Trim().ToLower()
if ($owner -notmatch '^\S+@\S+\.\S+$') { Write-Host "That isn't an email address." -ForegroundColor Red; exit 1 }

$lines = @("DATABASE_URL=$db", "JARVIS_OWNER_EMAIL=$owner")
Write-Host ""
foreach ($k in "GEMINI_API_KEY", "NIM_API_KEY", "CLOUDFLARE_ACCOUNT_ID", "CLOUDFLARE_API_TOKEN", "GOOGLE_CLIENT_ID", "TAVILY_API_KEY", "POLLINATIONS_API_KEY") {
    if ($found[$k]) { $lines += "$k=$($found[$k])"; Write-Host "  found    $k" -ForegroundColor Green }
    elseif ($k -in "POLLINATIONS_API_KEY", "TAVILY_API_KEY") { Write-Host "  skipped  $k (optional)" }
    else { Write-Host "  MISSING  $k" -ForegroundColor Yellow }
}
if (-not $found["GEMINI_API_KEY"]) { Write-Host "Jarvis can't run online without GEMINI_API_KEY." -ForegroundColor Red; exit 1 }
($lines -join "`r`n") | Set-Clipboard
Write-Host ""
Write-Host "Copied. In Render, click 'Add from .env' and press Ctrl+V. Don't paste it anywhere else." -ForegroundColor Green
