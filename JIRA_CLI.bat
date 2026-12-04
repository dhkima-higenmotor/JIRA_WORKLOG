@echo off
setlocal
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" atlassian_cli.py %*
) else (
    uv run atlassian_cli.py %*
)
exit /b %ERRORLEVEL%
