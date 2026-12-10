@echo off
setlocal
title Stock Announcer
cd /d "%~dp0"

rem ---- find server.py (also handles a nested folder after unzip) ----
if not exist "server.py" (
  if exist "stock-announcer\server.py" cd /d "%~dp0stock-announcer"
)
if not exist "server.py" (
  echo [ERROR] server.py not found in: %cd%
  echo Put start.bat in the same folder as server.py and the "static" folder.
  goto :fail
)

rem ---- find a real Python (skips the Microsoft Store stub) ----
set "PY="
py -3 -c "import sys" >nul 2>nul && set "PY=py -3"
if not defined PY python -c "import sys" >nul 2>nul && set "PY=python"
if not defined PY python3 -c "import sys" >nul 2>nul && set "PY=python3"
if not defined PY (
  echo [ERROR] Python is not installed, or it is not on PATH.
  echo.
  echo  1. Download Python 3: https://www.python.org/downloads/
  echo  2. On the first install screen, CHECK "Add python.exe to PATH".
  echo  3. Close this window and run start.bat again.
  echo.
  echo  Tip: if "python" opens the Microsoft Store, turn off
  echo  Settings - Apps - Advanced app settings - App execution aliases - python.exe
  start "" "https://www.python.org/downloads/"
  goto :fail
)

echo Using: %PY%
%PY% --version
echo Starting server... browser will open http://localhost:8765
echo Close this window (or press Ctrl+C) to stop.
echo.
%PY% server.py
echo.
echo [INFO] Server stopped. If you saw an error above, send a screenshot of this window.
goto :fail

:fail
echo.
pause
exit /b 1
