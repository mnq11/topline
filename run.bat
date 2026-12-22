@echo off
cd /d "%~dp0"
set TOPLINE_DEV=1
set TOPLINE_DEMO=1
where py >nul 2>nul && (set PY=py) || (set PY=python)
echo Starting Topline - the address is printed below (nearest free port from 8080).
%PY% server\app.py
pause
