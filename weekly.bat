@echo off
setlocal
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" weekly\weekly.py
) else (
    uv run weekly\weekly.py
)
exit /b %ERRORLEVEL%
