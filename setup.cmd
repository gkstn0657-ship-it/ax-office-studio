@echo off
setlocal
cd /d "%~dp0" || exit /b 1
set "AX_VENV=%~dp0.venv\Scripts\python.exe"
if exist "%AX_VENV%" goto install
if defined AX_PYTHON goto custom_python
where py.exe >nul 2>&1
if errorlevel 1 goto path_python
py -3 -c "import sys, tkinter, venv; sys.exit(sys.version_info < (3, 10))" >nul 2>&1
if errorlevel 1 goto path_python
py -3 -m venv ".venv" || exit /b 1
goto install

:path_python
python.exe -c "import sys, tkinter, venv; sys.exit(sys.version_info < (3, 10))" >nul 2>&1
if errorlevel 1 goto missing_python
python.exe -m venv ".venv" || exit /b 1
goto install

:custom_python
"%AX_PYTHON%" -c "import sys, tkinter, venv; sys.exit(sys.version_info < (3, 10))" || goto missing_python
"%AX_PYTHON%" -m venv ".venv" || exit /b 1

:install
"%AX_VENV%" -X utf8 -m pip install --disable-pip-version-check --only-binary=:all: -r "%~dp0office\requirements.txt" || exit /b 1
"%AX_VENV%" -X utf8 -c "import tkinter, sqlite3, certifi; from cryptography.hazmat.primitives.asymmetric import rsa; assert rsa.generate_private_key(public_exponent=65537, key_size=2048).key_size == 2048" || exit /b 1
echo AX Office is ready. Open office.cmd to start it.
exit /b 0

:missing_python
echo Install Python 3.12 with Tk and pip, or set AX_PYTHON to its python.exe path.
exit /b 1
