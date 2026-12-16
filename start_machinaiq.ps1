param(
    [switch]$NoBrowser
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $root

Write-Host "MachinaIQ startup" -ForegroundColor Cyan

$python = Join-Path $root "backend\.venv\Scripts\python.exe"
$uvicorn = Join-Path $root "backend\.venv\Scripts\uvicorn.exe"
if (-not (Test-Path $python) -or -not (Test-Path $uvicorn)) {
    throw "Backend virtual environment is missing. Run setup under backend/.venv."
}
if (-not (Get-Command npm -ErrorAction SilentlyContinue)) {
    throw "npm is not available on PATH."
}

foreach ($port in @(8000, 5173)) {
    $listeners = Get-NetTCPConnection -State Listen -LocalPort $port -ErrorAction SilentlyContinue
    if ($listeners) {
        Write-Host "Port $port is already listening. MachinaIQ may already be running." -ForegroundColor Yellow
    }
}

Push-Location (Join-Path $root "backend")
try {
    & (Join-Path $root "backend\.venv\Scripts\alembic.exe") upgrade head
} finally {
    Pop-Location
}

if (-not (Get-NetTCPConnection -State Listen -LocalPort 8000 -ErrorAction SilentlyContinue)) {
    Start-Process -FilePath $uvicorn -ArgumentList "app.main:app --host 0.0.0.0 --port 8000 --reload" -WorkingDirectory (Join-Path $root "backend")
}
if (-not (Get-NetTCPConnection -State Listen -LocalPort 5173 -ErrorAction SilentlyContinue)) {
    Start-Process -FilePath "npm" -ArgumentList "run dev -- --host 0.0.0.0" -WorkingDirectory (Join-Path $root "frontend")
}

$ready = $false
for ($i = 0; $i -lt 30; $i++) {
    try {
        $response = Invoke-RestMethod -Uri "http://127.0.0.1:8000/api/ready" -TimeoutSec 2
        if ($response.status -eq "ready") {
            $ready = $true
            break
        }
    } catch {}
    Start-Sleep -Seconds 1
}

if (-not $ready) {
    throw "Backend did not become ready. Check backend startup output."
}

Write-Host "Backend:  http://127.0.0.1:8000" -ForegroundColor Green
Write-Host "Frontend: http://localhost:5173" -ForegroundColor Green
if (-not $NoBrowser) {
    Start-Process "http://localhost:5173"
}
