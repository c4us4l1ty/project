@echo off
rem Stop the QUIET Pendrive AI watcher: drops a stop file the watcher
rem checks every second; it deletes the file and exits by itself.
rem (Normal watch.bat windows: just close the window / Ctrl+C.)
setlocal
cd /d "%~dp0"
type nul > "%~dp0.watch-stop"
echo Stop signal sent - the background watcher will exit within a second or two.
timeout /t 3 /nobreak >nul
if exist "%~dp0.watch-stop" (
    echo Note: stop file still there - the quiet watcher may not be running.
    echo It will be cleaned up automatically next time watch-quiet.bat runs.
) else (
    echo Watcher stopped.
)
pause
