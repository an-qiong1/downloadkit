@echo off
rem Build the native messaging host executable (bridge_host.exe)
rem Output: native-host\dist\bridge_host.exe (gitignored, run build_host.bat to rebuild)
chcp 65001 >nul
cd /d "%~dp0\.."

set "PY=.venv\Scripts\python.exe"
set "PYI=.venv\Scripts\pyinstaller.exe"

if not exist "%PYI%" (
    echo Installing PyInstaller into .venv...
    "%PY%" -m pip install --disable-pip-version-check pyinstaller
    if errorlevel 1 (echo PyInstaller install failed & exit /b 1)
)

echo Building bridge_host.exe ...
"%PYI%" --noconsole --onefile --name bridge_host ^
    --distpath native-host\dist ^
    native-host\bridge_host.py
if errorlevel 1 (echo Build failed & exit /b 1)

echo Done: native-host\dist\bridge_host.exe