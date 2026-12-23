@echo off
if not exist ".venv\Scripts\pythonw.exe" goto find
fc /b requirements.txt ".venv\ready.txt" >nul 2>nul
if not errorlevel 1 exit /b 0
goto install
:find
set "PY=py -3"
%PY% -c "import sys; sys.exit(sys.version_info < (3,11))" >nul 2>nul
if not errorlevel 1 goto create
set "PY=python"
%PY% -c "import sys; sys.exit(sys.version_info < (3,11))" >nul 2>nul
if not errorlevel 1 goto create
echo.
echo Python 3.11 or newer is required. Please install it first, then run this again:
echo   https://www.python.org/ftp/python/3.13.17/python-3.13.17-amd64.exe
echo See readme.txt for details.
exit /b 1
:create
%PY% -m venv .venv
if errorlevel 1 exit /b 1
:install
echo Installing required packages, please wait...
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -r requirements.txt
if errorlevel 1 exit /b 1
copy /y requirements.txt ".venv\ready.txt" >nul
exit /b 0
