@echo off
chcp 65001 >nul
cd /d "%~dp0"

echo.
echo   Stopping Junzhi AI Assistant services...
echo.

set "FOUND="

for /f "tokens=5" %%a in ('netstat -ano ^| findstr ":8077" ^| findstr "LISTENING"') do (
  echo   [backend]  killing PID %%a
  taskkill /F /PID %%a >nul 2>nul
  set "FOUND=1"
)

for /f "tokens=5" %%a in ('netstat -ano ^| findstr ":5173" ^| findstr "LISTENING"') do (
  echo   [frontend] killing PID %%a
  taskkill /F /PID %%a >nul 2>nul
  set "FOUND=1"
)

if not defined FOUND (
  echo   No running service found on ports 8077 / 5173.
) else (
  echo.
  echo   Stopped.
)

echo.
pause
