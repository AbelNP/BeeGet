@echo off
cd /d "%~dp0"
call common.bat
if errorlevel 1 goto failed
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -r requirements-dev.txt
if errorlevel 1 goto failed
".venv\Scripts\python.exe" build.py
if errorlevel 1 goto failed
echo.
explorer dist
pause
exit /b 0
:failed
echo Build failed. Please send the messages above.
pause
