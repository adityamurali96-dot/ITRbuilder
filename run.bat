@echo off
REM ============================================================================
REM  ITR JSON Builder - Windows launcher
REM  Double-click this file. On first run it sets up a local Python environment
REM  (one-time, needs internet); after that it starts the app and opens it in
REM  your browser. Keep THIS window open while you use the app; close it (or
REM  press Ctrl-C) to stop the app.
REM ============================================================================
setlocal EnableExtensions
cd /d "%~dp0"

set "PORT=8765"
set "URL=http://127.0.0.1:%PORT%"

REM --- 1. locate Python 3 -----------------------------------------------------
set "PY="
where py >nul 2>nul && set "PY=py -3"
if not defined PY where python >nul 2>nul && set "PY=python"
if not defined PY goto :no_python

REM --- 2. create the virtual environment + install deps on first run ----------
if exist ".venv\Scripts\python.exe" goto :run

echo Setting up the environment for the first time. This can take a minute...
%PY% -m venv .venv
if errorlevel 1 goto :venv_failed
".venv\Scripts\python.exe" -m pip install --upgrade pip
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 goto :deps_failed

REM --- 3. (optional) point at the OneDrive data folder for schemas -------------
REM  Not required: the app ships bundled schemas under .\schemas. Uncomment and
REM  edit the next line only if you want it to read schemas from OneDrive instead.
REM set "ITR_DATA_ROOT=%USERPROFILE%\OneDrive\Income tax computation"

:run
echo.
echo   Starting the ITR JSON Builder at %URL%
echo   Your browser should open in a moment. If it does not, open this address:
echo       %URL%
echo.
echo   Keep THIS window open while you use the app. Close it (or press Ctrl-C)
echo   to stop the app.
echo.

REM open the browser after a short delay, without blocking the server
start "" /b powershell -NoProfile -WindowStyle Hidden -Command "Start-Sleep -Seconds 3; Start-Process '%URL%'" >nul 2>nul

REM run the server in THIS window so any startup error stays visible
".venv\Scripts\python.exe" -m uvicorn backend.api.app:app --host 127.0.0.1 --port %PORT%

echo.
echo   The server has stopped.
pause
exit /b 0

:no_python
echo.
echo   Python 3 was not found. Please install it from https://www.python.org/downloads/
echo   IMPORTANT: tick "Add python.exe to PATH" during installation, then re-run this file.
echo.
pause
exit /b 1

:venv_failed
echo.
echo   Failed to create the virtual environment.
echo.
pause
exit /b 1

:deps_failed
echo.
echo   Failed to install dependencies. Please check your internet connection and re-run.
echo.
pause
exit /b 1
