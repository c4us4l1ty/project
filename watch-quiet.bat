@echo off
rem Pendrive AI -- QUIET background watcher (Windows).
rem Same watcher as watch.bat, but with NO window at all (pythonw):
rem it just runs in the background and answers saved "Q:" files.
rem Logs go to .watch.log beside chat.py. Stop it with stop-watch.bat
rem (or Task Manager). Nothing is hidden from the OS -- the pythonw
rem process is right there in Task Manager like any background app.
rem Optional args: extra folders, e.g.  watch-quiet.bat C:\school
setlocal
cd /d "%~dp0"
if exist "%~dp0.watch-stop" del /f /q "%~dp0.watch-stop" >nul 2>nul
where pyw >nul 2>nul
if %errorlevel%==0 (
    start "" /min pyw -3 chat.py --watch --quiet %*
    exit /b 0
)
where pythonw >nul 2>nul
if %errorlevel%==0 (
    start "" /min pythonw chat.py --watch --quiet %*
    exit /b 0
)
rem No windowless Python: minimized console is the best available.
where py >nul 2>nul
if %errorlevel%==0 (
    start "Pendrive AI watcher (quiet)" /min py -3 chat.py --watch --quiet %*
    exit /b 0
)
where python >nul 2>nul
if %errorlevel%==0 (
    start "Pendrive AI watcher (quiet)" /min python chat.py --watch --quiet %*
    exit /b 0
)
echo No Python found. Run watch.ps1 instead (visible window), or install Python 3.
pause
exit /b 1
