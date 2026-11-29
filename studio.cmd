@echo off
setlocal
cd /d "%~dp0studio" || exit /b 1
node -e "process.exit(Number(process.versions.node.split('.')[0]) >= 22 ? 0 : 1)" >nul 2>&1
if errorlevel 1 (
  echo Install Node.js 22 or later to run the local studio.
  exit /b 1
)
node build.mjs || exit /b 1
node preview.mjs
exit /b %errorlevel%
