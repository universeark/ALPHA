@echo off
title ALPHA - Neural Interface (Native Windows)
cd /d "%~dp0"
set PYTHONPATH=%~dp0backend

echo ========================================================
echo   Starting ALPHA Neural Interface directly on Windows
echo   Zero Docker required!
echo ========================================================
echo.

:: Launch a background helper that waits for ALPHA to be ready, then opens browser
start "" /b powershell -NoProfile -Command "for (`$i=0; `$i -lt 30; `$i++) { Start-Sleep -Milliseconds 500; try { if ((Invoke-WebRequest -Uri 'http://127.0.0.1:8000/healthz' -TimeoutSec 1 -UseBasicParsing -ErrorAction Stop).StatusCode -eq 200) { Start-Process 'http://localhost:8000'; break } } catch {} }"

echo Initializing ALPHA neural services and HUD...
python -m uvicorn app.main:app --app-dir "%~dp0backend" --host 127.0.0.1 --port 8000 --reload

if %ERRORLEVEL% NEQ 0 (
    echo.
    echo [ERROR] ALPHA exited with error code %ERRORLEVEL%.
    pause
)
