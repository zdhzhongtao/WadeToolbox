@echo off
setlocal
set "PYTHONPATH=%~dp0src;%PYTHONPATH%"
python -X utf8 -m vaultjanitor %*
exit /b %ERRORLEVEL%
