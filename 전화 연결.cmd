@echo off
setlocal
cd /d "%~dp0"
set "ax_python=%USERPROFILE%\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe"
if not exist "%ax_python%" (
  echo The bundled Python runtime was not found. Open this folder in Codex first.
  pause
  exit /b 1
)
"%ax_python%" -X utf8 "%~dp0business_setup_ui.py"
if errorlevel 1 pause
endlocal
