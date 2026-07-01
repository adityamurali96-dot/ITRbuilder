@echo off
REM ============================================================================
REM  ITR JSON Builder - Windows launcher
REM  Double-click this file. On first run it sets up a local Python environment
REM  (one-time, needs internet); after that it just starts the app and opens it
REM  in your browser. Close the black server window to stop the app.
REM ============================================================================
setlocal EnableExtensions
cd /d "%~dp0"

set "PORT=8765"
set "URL=http://127.0.0.1:%PORT%"

REM --- 1. locate Python 3 -----------------------------------------------------
set "PY="
where py        >nul 2>nul && set "PY=py -3"
if not defined PY where python >nul 2>nul && set "PY=python"
if not defined PY (
  echo.
  echo   Python 3 was not found. Please install it from https://www.python.org/downloads/
  echo   IMPORTANT: tick "Add python.exe to PATH" during installation, then re-run this file.
  echo.
  pause
  exit /b 1
)

REM --- 2. create the virtual environment + install deps on first run ----------
if not exist ".venv\Scripts\python.exe" (
  echo Setting up the environment for the first time. This can take a minute...
  %PY% -m venv .venv
  if errorlevel 1 ( echo Failed to create the virtual environment. & pause & exit /b 1 )
  ".venv\Scripts\python.exe" -m pip install --upgrade pip
  ".venv\Scripts\python.exe" -m pip install -r requirements.txt
  if errorlevel 1 ( echo Failed to install dependencies (check your internet connection). & pause & exit /b 1 )
)

REM --- 3. (optional) point at the OneDrive data folder for schemas -------------
REM  Not required: the app ships bundled schemas under .\schemas. Uncomment and
REM  edit the next line only if you want it to read schemas from OneDrive instead.
REM set "ITR_DATA_ROOT=%USERPROFILE%\OneDrive - V.RAGHAVENDRAN&CO.,CHARTEREDACCOUNTANTS\VR And Co_ Income tax - Salit 25\Income tax computation"

REM --- 4. start the server (new window) and open the browser ------------------
echo Starting the ITR JSON Builder at %URL% ...
start "ITR JSON Builder - server (close to stop)" ".venv\Scripts\python.exe" -m uvicorn backend.api.app:app --host 127.0.0.1 --port %PORT%
REM give the server a moment to come up, then open the browser
timeout /t 3 /nobreak >nul
start "" "%URL%"

echo.
echo   The app is opening in your browser at %URL%
echo   Keep the server window open while you use it; close it to stop.
echo.
endlocal
