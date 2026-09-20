@echo off
REM MemeSol - the dashboard and the hunt, together.
REM The dashboard is a separate process on purpose: it must never be the
REM reason the bot stops trading.
cd /d "%~dp0"
start "MemeSol dashboard" cmd /k python -m sol.web
start "MemeSol runner" cmd /k python -m sol.runner --loop
timeout /t 2 >nul
start http://127.0.0.1:8600
