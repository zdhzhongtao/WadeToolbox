@echo off
setlocal
set "AICLI_ROOT=%~dp0"
set "PYTHONUTF8=1"
if defined PYTHONPATH (
    set "PYTHONPATH=%AICLI_ROOT%src;%PYTHONPATH%"
) else (
    set "PYTHONPATH=%AICLI_ROOT%src"
)
python -P -X utf8 -m aicli chat %*
exit /b %ERRORLEVEL%
