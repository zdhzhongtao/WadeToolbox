@echo off
setlocal
set "WADEHUB_ROOT_DIR=%~dp0"
set "PYTHONUTF8=1"
if defined PYTHONPATH (
    set "PYTHONPATH=%WADEHUB_ROOT_DIR%src;%PYTHONPATH%"
) else (
    set "PYTHONPATH=%WADEHUB_ROOT_DIR%src"
)

set "USE_BG=0"
for %%A in (%*) do (
    if /I "%%~A"=="--background" set "USE_BG=1"
)

if "%USE_BG%"=="1" (
    where pythonw >nul 2>nul
    if errorlevel 1 (
        python -P -X utf8 -B -m wadehub %*
        exit /b %ERRORLEVEL%
    )
    start "" pythonw -P -X utf8 -B -m wadehub %*
    exit /b 0
)

python -P -X utf8 -B -m wadehub %*
exit /b %ERRORLEVEL%
