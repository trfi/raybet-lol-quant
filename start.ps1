# One-command launcher for Raybet LOL Quant Backend (FastAPI) & Frontend (Vite)
param(
    [int]$BackendPort = 8000,
    [int]$FrontendPort = 5173,
    [switch]$BackendOnly
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$PythonExe = Join-Path $Root ".venv\Scripts\python.exe"
$FrontendDir = Join-Path $Root "frontend"

if (-not (Test-Path $PythonExe)) {
    Write-Error "Virtual environment not found at $PythonExe. Run: python -m venv .venv; .venv\Scripts\pip install -r requirements.txt"
    exit 1
}

Write-Host "[Raybet Desk] Starting FastAPI backend on http://127.0.0.1:$BackendPort ..." -ForegroundColor Cyan
$BackendProc = Start-Process -FilePath $PythonExe `
    -ArgumentList "-m", "uvicorn", "backend.app.main:app", "--host", "127.0.0.1", "--port", "$BackendPort" `
    -WorkingDirectory $Root `
    -PassThru -NoNewWindow

$FrontendProc = $null
if (-not $BackendOnly -and (Test-Path (Join-Path $FrontendDir "package.json"))) {
    Write-Host "[Raybet Desk] Starting Vite frontend on http://127.0.0.1:$FrontendPort ..." -ForegroundColor Green
    $NpmCmd = if (Get-Command npm.cmd -ErrorAction SilentlyContinue) { "npm.cmd" } else { "npm" }
    $FrontendProc = Start-Process -FilePath $NpmCmd `
        -ArgumentList "run", "dev", "--", "--host", "127.0.0.1", "--port", "$FrontendPort" `
        -WorkingDirectory $FrontendDir `
        -PassThru -NoNewWindow
}

Write-Host "[Raybet Desk] Running. Press Ctrl+C to stop both services." -ForegroundColor Yellow
try {
    Wait-Process -Id $BackendProc.Id
} finally {
    if ($BackendProc -and -not $BackendProc.HasExited) {
        Stop-Process -Id $BackendProc.Id -Force -ErrorAction SilentlyContinue
    }
    if ($FrontendProc -and -not $FrontendProc.HasExited) {
        Stop-Process -Id $FrontendProc.Id -Force -ErrorAction SilentlyContinue
    }
    Write-Host "[Raybet Desk] Stopped." -ForegroundColor DarkGray
}
