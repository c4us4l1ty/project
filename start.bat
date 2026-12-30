@echo off
rem Windows launcher: finds Python (py launcher, then python) and runs chat.py.
rem Usage (from the pendrive folder):   start.bat chat.txt
rem NOTE: no parenthesized blocks around the python invocation -- %errorlevel%
rem inside a block expands when the block is PARSED (before python runs),
rem which would make the exit code always 0. goto labels avoid that.
setlocal
cd /d "%~dp0"
where py >nul 2>nul
if %errorlevel%==0 goto run_py
where python >nul 2>nul
if %errorlevel%==0 goto run_python
echo ERROR: Python 3 was not found. One-time fix: install Python from https://www.python.org
echo ...or run the no-Python fallback instead:  powershell -ExecutionPolicy Bypass -File chat.ps1 chat.txt
exit /b 1
:run_py
py -3 chat.py %*
goto done
:run_python
python chat.py %*
goto done
:done
exit /b %errorlevel%
