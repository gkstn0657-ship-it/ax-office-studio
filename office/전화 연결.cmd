@echo off
call "%~dp0run.cmd" business_setup_ui.py %*
exit /b %errorlevel%
