@echo off
rem Colonnade launcher for Windows
setlocal
set DIR=%~dp0..
if "%COLON_PYTHON%"=="" (set PY=python) else (set PY=%COLON_PYTHON%)
set PYTHONPATH=%DIR%;%PYTHONPATH%
"%PY%" -m colonnade.cli %*