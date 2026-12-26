@echo off
setlocal
set "AICLI_ROOT=%~dp0"
set "PYTHONUTF8=1"
set "PYTHONUNBUFFERED=1"
if defined PYTHONPATH (
    set "PYTHONPATH=%AICLI_ROOT%src;%PYTHONPATH%"
) else (
    set "PYTHONPATH=%AICLI_ROOT%src"
)
python -P -u -X utf8 -m aicli mcp-serve %*
exit /b %ERRORLEVEL%
