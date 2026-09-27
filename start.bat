@echo off
chcp 65001 >nul
cd /d "%~dp0"

echo.
echo   Junzhi AI Assistant - Launcher
echo   ================================
echo.

set "PY="
where python >nul 2>nul && set "PY=python"
if not defined PY (
  where py >nul 2>nul && set "PY=py -3"
)

if not defined PY (
  echo   [ERROR] Python not found.
  echo   Please install Python 3.10+ from https://www.python.org/downloads/
  echo   Remember to check "Add Python to PATH" during installation.
  echo.
  pause
  exit /b 1
)

%PY% "scripts\start.py" %*
if errorlevel 1 (
  echo.
  echo   Startup failed. See messages above.
)
echo.
pause
