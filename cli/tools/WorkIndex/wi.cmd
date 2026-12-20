@echo off
setlocal
if defined PYTHONPATH (
  set "PYTHONPATH=%~dp0src;%PYTHONPATH%"
) else (
  set "PYTHONPATH=%~dp0src"
)
python -X utf8 -m workindex %*
exit /b %ERRORLEVEL%
