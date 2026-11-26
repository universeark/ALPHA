@echo off
title ALPHA - Hands-Free Voice Assistant (Native Windows)
cd /d "%~dp0"
set PYTHONPATH=%~dp0backend

echo ========================================================
echo   Starting ALPHA Local Voice Assistant directly on Windows
echo   Zero Docker required!
echo ========================================================
echo.
python backend\voice_runner.py
pause
