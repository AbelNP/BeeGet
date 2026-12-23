@echo off
cd /d "%~dp0"
call common.bat
if errorlevel 1 (
  pause
  exit /b 1
)
start "" ".venv\Scripts\pythonw.exe" main.py
