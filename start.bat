@echo off
rem Windows launcher: finds Python (py launcher, then python) and runs chat.py.
rem Usage (from the pendrive folder):   start.bat chat.txt
setlocal
cd /d "%~dp0"
where py >nul 2>nul
if %errorlevel%==0 (
    py -3 chat.py %*
    exit /b %errorlevel%
)
where python >nul 2>nul
if %errorlevel%==0 (
    python chat.py %*
    exit /b %errorlevel%
)
echo ERROR: Python 3 was not found. One-time fix: install Python from https://www.python.org
echo ...or run the no-Python fallback instead:  powershell -ExecutionPolicy Bypass -File chat.ps1 chat.txt
exit /b 1
