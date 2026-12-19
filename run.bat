@echo off
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\pythonw.exe" (
    echo Setting up roblox-session-launcher for first run...
    python -m venv .venv || goto :fail
    ".venv\Scripts\pip.exe" install -q -e . || goto :fail
)

start "" ".venv\Scripts\pythonw.exe" -m roblox_session_launcher
exit /b 0

:fail
echo.
echo Setup failed. Make sure Python 3.10+ is installed and on PATH.
pause
exit /b 1
