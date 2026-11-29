@echo off
setlocal
cd /d "%~dp0" || exit /b 1
set "AX_PY=%USERPROFILE%\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe"
if exist "%AX_PY%" (
  "%AX_PY%" -X utf8 launcher.py
) else (
  py -3 -X utf8 launcher.py
)
if errorlevel 1 pause
