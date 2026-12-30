@echo off
rem One-time Pendrive AI installer for Windows (VSCode anywhere-mode + Zed global tasks).
powershell -ExecutionPolicy Bypass -File "%~dp0install.ps1" %*
echo.
pause
