@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  py -3.12 -m venv .venv || exit /b 1
  ".venv\Scripts\python.exe" -m pip install -r requirements.txt || exit /b 1
)
if not exist "dist\index.html" (
  if not exist "node_modules" call npm.cmd ci || exit /b 1
  call npm.cmd run build || exit /b 1
)
".venv\Scripts\python.exe" -m workbench serve --open %*
