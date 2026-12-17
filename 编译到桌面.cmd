@echo off
chcp 65001 >nul
setlocal
where pwsh >nul 2>nul
if errorlevel 1 (
    echo 需要 PowerShell 7（pwsh），请先安装：https://aka.ms/powershell
    pause
    exit /b 1
)
pwsh -NoProfile -STA -File "%~dp0build-to-desktop.ps1" %*
set "RC=%ERRORLEVEL%"
if "%~1"=="" pause
exit /b %RC%
