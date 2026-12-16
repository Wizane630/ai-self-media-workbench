@echo off
setlocal
"%~dp0Gaojian\Gaojian.exe" install %*
if errorlevel 1 pause
