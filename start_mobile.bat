@echo off
title Local Personal AI Agent (Mobile + PC)
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" server.py --lan --open
) else (
    python server.py --lan --open
)
pause
