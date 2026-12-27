# Keeps the app running on a Windows laptop, and starts it again if it stops.
# Tailscale Funnel gives it a public HTTPS address (see README).
Set-Location (Split-Path $PSScriptRoot)
New-Item -ItemType Directory -Force data\live | Out-Null
$env:DATA_DIR = "data\live"
while ($true) {
    & cmd /c ".venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 9000 --env-file .env >> data\live\app.log 2>&1"
    Start-Sleep 3
}
