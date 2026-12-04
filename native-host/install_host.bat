@echo off
rem Install the DownloadKit native messaging host (HKCU, no admin needed)
rem Purpose: lets the Chrome/Edge extension call chrome.runtime.connectNative()
rem          so the bridge host can silently start run.py --headless.
rem Usage: double-click, or run install_host.bat from a console.
chcp 65001 >nul
setlocal

rem Expand to a normalized absolute path for the browser (%~dp0.. is fine).
for %%I in ("%~dp0..") do set "ROOT=%%~fI"
set "HOST_EXE=%ROOT%\native-host\dist\bridge_host.exe"

rem The extension ID is pinned by the manifest "key" field:
rem mnggeflphfhnlfjaolkjegmnokcbgeij

if not exist "%HOST_EXE%" (
    echo NOT FOUND: %HOST_EXE%
    echo Run native-host\build_host.bat first to build the host.
    exit /b 1
)

rem Generate the host manifest next to the exe.
set "MANIFEST=%ROOT%\native-host\com.downloadkit.bridge.json"
(
echo {
echo   "name": "com.downloadkit.bridge",
echo   "description": "DownloadKit background service launcher",
echo   "path": "%HOST_EXE%",
echo   "type": "stdio",
echo   "allowed_origins": ["chrome-extension://mnggeflphfhnlfjaolkjegmnokcbgeij/"]
echo }
) > "%MANIFEST%"

reg add "HKCU\Software\Google\Chrome\NativeMessagingHosts\com.downloadkit.bridge" /ve /t REG_SZ /d "%MANIFEST%" /f >nul
reg add "HKCU\Software\Microsoft\Edge\NativeMessagingHosts\com.downloadkit.bridge" /ve /t REG_SZ /d "%MANIFEST%" /f >nul

echo.
echo Registered native messaging host:
echo   Chrome: HKCU\Software\Google\Chrome\NativeMessagingHosts\com.downloadkit.bridge
echo   Edge:   HKCU\Software\Microsoft\Edge\NativeMessagingHosts\com.downloadkit.bridge
echo   Manifest: %MANIFEST%
echo.
echo Note: fully restart the browser (including background processes) for it to take effect.
pause