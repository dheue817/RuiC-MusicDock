@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0.."
set "PYTHONUTF8=1"

if defined MUSICDOCK_PYTHON (
  set "PY=%MUSICDOCK_PYTHON%"
) else if exist ".venv\Scripts\python.exe" (
  set "PY=.venv\Scripts\python.exe"
) else (
  set "PY=python"
)

"%PY%" -m musicdock serve %*
if errorlevel 1 pause
