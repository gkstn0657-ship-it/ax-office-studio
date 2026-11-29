@echo off
setlocal
set "AX_VENV=%~dp0..\.venv\Scripts\python.exe"
if not exist "%AX_VENV%" (
  echo Run setup.cmd in the repository root first.
  exit /b 1
)
cd /d "%~dp0" || exit /b 1
"%AX_VENV%" -X utf8 %*
exit /b %errorlevel%
