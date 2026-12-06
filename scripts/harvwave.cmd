@echo off
REM Starts HarvWave and opens it in your browser.
cd /d "%~dp0.."
if not exist ".venv\Scripts\python.exe" (
  echo Run scripts\install.ps1 first.
  exit /b 1
)
".venv\Scripts\python.exe" -m harvwave %*
