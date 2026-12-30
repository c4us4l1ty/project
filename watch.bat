@echo off
rem Pendrive AI -- ZERO-INSTALL watcher (Windows).
rem Double-click this ONCE per session. Nothing is installed anywhere:
rem a small watcher runs FROM the pendrive and answers any saved file
rem containing an unanswered "Q:" inside the watched folders
rem (Desktop/Documents/Downloads, or watch=... in config.txt).
rem Optional args: extra folders to watch, e.g.  watch.bat C:\school
rem Close the window (or Ctrl+C) to stop.
setlocal
cd /d "%~dp0"
title Pendrive AI watcher (zero-install) - close this window to stop
where py >nul 2>nul
if %errorlevel%==0 (
    py -3 chat.py --watch %*
    goto done
)
where python >nul 2>nul
if %errorlevel%==0 (
    python chat.py --watch %*
    goto done
)
echo No Python found - using the built-in PowerShell watcher instead...
powershell -ExecutionPolicy Bypass -File "%~dp0watch.ps1" %*
:done
pause
