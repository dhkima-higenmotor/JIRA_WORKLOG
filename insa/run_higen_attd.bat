@echo off
rem HIGEN HR attendance one-click approval tool launcher
set "HERE=%~dp0"
set "PYW=%HERE%.venv\Scripts\pythonw.exe"
if not exist "%PYW%" (
    echo [ERROR] venv not found: %HERE%.venv
    echo         Recreate with:
    echo           uv venv .venv --python 3.12
    echo           uv pip install --python .venv\Scripts\python.exe pyodbc
    pause
    exit /b 1
)
start "" "%PYW%" "%HERE%higen_attd.py"
