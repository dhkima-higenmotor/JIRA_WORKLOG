@echo off
rem HIGEN HR attendance one-click approval CUI / CLI launcher
setlocal
chcp 65001 >nul 2>&1
set "PYTHONUTF8=1"
set "HERE=%~dp0"
set "PY=%HERE%.venv\Scripts\python.exe"
if not exist "%PY%" (
    echo [ERROR] venv not found: %HERE%.venv
    echo         Recreate with:
    echo           uv venv .venv --python 3.12
    echo           uv pip install --python .venv\Scripts\python.exe pyodbc
    pause
    exit /b 1
)
if "%~1"=="" (
    "%PY%" "%HERE%higen_attd.py" cui
) else (
    "%PY%" "%HERE%higen_attd.py" %*
)
exit /b %ERRORLEVEL%
