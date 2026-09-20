@echo off
REM MemeSol - the dashboard and the runner, together.
REM Two processes on purpose: the dashboard must never be the reason the
REM engine stops trading.
cd /d "%~dp0"

REM Refuse to start a second copy. Every extra process shares this machine's
REM IP with the others, and GMGN bans the IP rather than the process - a
REM duplicate runner does not double the work, it doubles the bans and then
REM extends them for everybody.
netstat -ano | findstr /R /C:"127.0.0.1:8600 .*LISTENING" >nul
if not errorlevel 1 (
  echo MemeSol is already running on http://127.0.0.1:8600
  echo Opening the dashboard instead of starting a second copy.
  start http://127.0.0.1:8600
  ping -n 4 127.0.0.1 >nul 2>&1
  exit /b 0
)

start "MemeSol dashboard" cmd /k python -m sol.web
start "MemeSol runner" cmd /k python -m sol.runner --loop
ping -n 4 127.0.0.1 >nul 2>&1
start http://127.0.0.1:8600
