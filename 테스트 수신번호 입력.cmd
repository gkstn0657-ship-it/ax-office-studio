@echo off
setlocal
set "ax_intake_python=%USERPROFILE%\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\pythonw.exe"
if not exist "%ax_intake_python%" exit /b 1
start "" "%ax_intake_python%" -X utf8 "%~dp0call_intake.py" form
