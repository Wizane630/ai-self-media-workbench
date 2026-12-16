@echo off
setlocal
if "%~1"=="" (
  echo Drag a backup ZIP onto this script after closing Gaojian.
  pause
  exit /b 1
)
if exist "%~dp0Gaojian.exe" (
  "%~dp0Gaojian.exe" restore "%~1"
) else if exist "%~dp0Gaojian\Gaojian.exe" (
  "%~dp0Gaojian\Gaojian.exe" restore "%~1"
) else (
  cd /d "%~dp0"
  ".venv\Scripts\python.exe" -m workbench restore "%~1"
)
pause
