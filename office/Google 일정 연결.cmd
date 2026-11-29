@echo off
setlocal
chcp 65001 >nul
set "PYTHONUTF8=1"
set "AX_CALENDAR_PYTHON=%USERPROFILE%\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe"
if not exist "%AX_CALENDAR_PYTHON%" (
  echo Codex Python 실행 환경을 확인해 주세요.
  pause
  exit /b 1
)
"%AX_CALENDAR_PYTHON%" -B "%~dp0google_calendar_setup.py"
if errorlevel 1 pause
