@echo off
chcp 65001 >nul
cd /d "%~dp0"

rem MuseBridge one-click launcher. No command-line parameters needed.
rem Installs dependencies only when the venv is missing, then starts the
rem resident control panel and opens its HTML page. Closing the page does
rem not stop anything; run open-panel.bat to control it again.

if not exist ".venv\Scripts\python.exe" (
  echo First run: installing dependencies and registering clients...
  powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0install.ps1"
  if errorlevel 1 goto :fail
)

if exist ".venv\Scripts\pythonw.exe" (
  start "" "%~dp0.venv\Scripts\pythonw.exe" "%~dp0bridge_ctl.py"
) else (
  start "" /min "%~dp0.venv\Scripts\python.exe" "%~dp0bridge_ctl.py"
)

timeout /t 2 >nul
start "" http://127.0.0.1:18612/
echo.
echo Control panel: http://127.0.0.1:18612/
echo Use open-panel.bat to reopen it later.
timeout /t 3 >nul
exit /b 0

:fail
echo Installation failed. Please run install.ps1 manually.
pause
exit /b 1
