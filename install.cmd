@echo off
rem Double-click to install. Runs install.ps1 for this one time without changing Windows settings.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0install.ps1" %*
pause
