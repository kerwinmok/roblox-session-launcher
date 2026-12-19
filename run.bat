@echo off
setlocal
cd /d "%~dp0"

if exist ".venv\Scripts\pythonw.exe" goto :launch

set "PY_CMD="
python --version >nul 2>&1
if %errorlevel%==0 (
    set "PY_CMD=python"
) else (
    py -3 --version >nul 2>&1
    if %errorlevel%==0 (
        set "PY_CMD=py -3"
    )
)

if not defined PY_CMD goto :fail

echo Setting up roblox-session-launcher for first run...
%PY_CMD% -m venv .venv || goto :fail
".venv\Scripts\pip.exe" install -q -e . || goto :fail

:launch
start "" ".venv\Scripts\pythonw.exe" -m roblox_session_launcher
exit /b 0

:fail
echo.
echo Setup failed. Make sure Python 3.10+ is installed and available on PATH.
pause
exit /b 1
