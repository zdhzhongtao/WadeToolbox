@echo off
rem 缠论扫描工具 Windows 开发入口；%~dp0 定位脚本所在目录，避免依赖当前工作目录。
setlocal
set "SCRIPT_DIR=%~dp0"
set "PYTHONPATH=%SCRIPT_DIR%src;%PYTHONPATH%"
python "%SCRIPT_DIR%src\chanlunascan\cli.py" %*
endlocal
