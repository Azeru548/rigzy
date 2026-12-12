# Start the Rigzy API and site for local testing.
# Both run detached and write logs to var/log/.

$root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
Set-Location $root

New-Item -ItemType Directory -Force -Path "var/log" | Out-Null

$env:DB_PATH = "var/soak/m8_soak.db"
Start-Process -FilePath "$root\.venv\Scripts\python.exe" `
  -ArgumentList "-m","uvicorn","backend.app:app","--host","127.0.0.1","--port","8010" `
  -WorkingDirectory $root -WindowStyle Hidden `
  -RedirectStandardOutput "$root\var\log\api.log" `
  -RedirectStandardError "$root\var\log\api.err.log"

Start-Sleep -Seconds 3

$env:API_BASE_URL = "http://127.0.0.1:8010"
Start-Process -FilePath "$root\frontend\node_modules\.bin\next.cmd" `
  -ArgumentList "start","--port","3002" `
  -WorkingDirectory "$root\frontend" -WindowStyle Hidden `
  -RedirectStandardOutput "$root\var\log\site.log" `
  -RedirectStandardError "$root\var\log\site.err.log"
