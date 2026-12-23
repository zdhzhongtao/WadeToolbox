@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
where node >nul 2>nul
if errorlevel 1 (
  echo [错误] 未检测到 Node.js，请先安装 Node.js 22+。
  pause
  exit /b 1
)
node scripts\serve.mjs %*
if errorlevel 1 (
  echo.
  pause
)
