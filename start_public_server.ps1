# Katya public server launcher.
# Starts the FastAPI proxy and a free Cloudflare quick tunnel (no account),
# then publishes the current public URL to server_url.txt so the app finds it.
$ErrorActionPreference = "Stop"
$proj = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $proj

if (-not (Test-Path ".env")) {
    Write-Host "[Katya] .env with GIGACHAT_CREDENTIALS not found next to server.py"
    exit 1
}

$python = "python"
if (-not (Get-Command python -ErrorAction SilentlyContinue)) {
    $candidates = @(
        "$env:LOCALAPPDATA\Python\pythoncore-3.15-64\python.exe",
        "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe",
        "$env:LOCALAPPDATA\Programs\Python\Python311\python.exe"
    )
    $found = $candidates | Where-Object { Test-Path $_ } | Select-Object -First 1
    if (-not $found) {
        Write-Host "[Katya] Python not found"
        exit 1
    }
    $python = $found
}

$data = Join-Path $env:LOCALAPPDATA "KatyaProxy"
New-Item -ItemType Directory -Force -Path $data | Out-Null
$cf = Join-Path $data "cloudflared.exe"
if (-not (Test-Path $cf)) {
    Write-Host "[Katya] Downloading cloudflared..."
    Invoke-WebRequest "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-windows-amd64.exe" -OutFile $cf -UseBasicParsing
}

$serverUp = $false
try {
    $r = Invoke-WebRequest "http://127.0.0.1:8000/" -UseBasicParsing -TimeoutSec 3
    if ($r.StatusCode -eq 200) { $serverUp = $true }
} catch {}
if (-not $serverUp) {
    Write-Host "[Katya] Starting API server..."
    Start-Process -FilePath $python -ArgumentList @("-m", "uvicorn", "server:app", "--host", "127.0.0.1", "--port", "8000") -WorkingDirectory $proj -WindowStyle Hidden -RedirectStandardOutput (Join-Path $data "server.log") -RedirectStandardError (Join-Path $data "server.err") | Out-Null
    Start-Sleep -Seconds 5
}

$cfLog = Join-Path $data "tunnel.log"
Get-Process cloudflared -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
Start-Sleep -Milliseconds 600
Remove-Item $cfLog -ErrorAction SilentlyContinue
Write-Host "[Katya] Starting public tunnel..."
Start-Process -FilePath $cf -ArgumentList @("tunnel", "--url", "http://127.0.0.1:8000", "--no-autoupdate") -WindowStyle Hidden -RedirectStandardOutput $cfLog -RedirectStandardError "$cfLog.err" | Out-Null

$url = $null
for ($i = 0; $i -lt 40; $i++) {
    Start-Sleep -Milliseconds 750
    foreach ($f in @($cfLog, "$cfLog.err")) {
        if (Test-Path $f) {
            $m = Select-String -Path $f -Pattern "https://[a-z0-9-]+\.trycloudflare\.com" -AllMatches | Select-Object -First 1
            if ($m) { $url = $m.Matches[0].Value; break }
        }
    }
    if ($url) { break }
}
if (-not $url) {
    Write-Host "[Katya] Could not obtain tunnel URL. See $cfLog"
    exit 1
}
Write-Host "[Katya] Public URL: $url"

$previous = ""
if (Test-Path "server_url.txt") { $previous = (Get-Content "server_url.txt" -Raw).Trim() }
Set-Content -Path "server_url.txt" -Value $url -Encoding ASCII -NoNewline

if ($previous -ne $url) {
    $git = "git"
    if (-not (Get-Command git -ErrorAction SilentlyContinue)) {
        $git = "C:\Program Files\Microsoft Visual Studio\2022\Community\Common7\IDE\CommonExtensions\Microsoft\TeamFoundation\Team Explorer\Git\cmd\git.exe"
    }
    & $git add server_url.txt
    & $git commit -m "Update public server URL" | Out-Null
    $env:GIT_TERMINAL_PROMPT = "0"
    $env:GCM_INTERACTIVE = "never"
    & $git push origin main | Out-Null
    Write-Host "[Katya] Published new URL to GitHub."
}

Write-Host "[Katya] Ready. Keep this PC on so buyers can reach the Pro server."
