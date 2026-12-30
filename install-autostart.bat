@echo off
rem OPTIONAL one-time setup (Windows, no admin):
rem After running this ONCE per PC, the Pendrive AI watcher starts by
rem itself at login and finds the pendrive whenever you plug it in --
rem no double-clicking watch.bat anymore.
rem Undo:  install-autostart.bat -Remove      (or delete the Startup shortcut)
setlocal
cd /d "%~dp0"
powershell -ExecutionPolicy Bypass -File "%~dp0install-autostart.ps1" %*
echo.
pause
