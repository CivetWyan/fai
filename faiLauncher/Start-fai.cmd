@echo off
setlocal
cd /d "%~dp0.."
where py >nul 2>&1
if errorlevel 1 (
    python -X utf8 start.py demo --open
) else (
    py -3 -X utf8 start.py demo --open
)
if errorlevel 1 pause
