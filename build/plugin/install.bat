@echo off
chcp 65001 >nul
setlocal
set "RC=0"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0install.ps1" %*
set "RC=%ERRORLEVEL%"
if "%~1"=="" (
    echo.
    pause
)
exit /b %RC%
