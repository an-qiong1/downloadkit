@echo off
chcp 65001 >nul
cd /d "%~dp0"

rem 无窗口模式启动 DownloadKit：
rem 服务在后台常驻（127.0.0.1:8765），不显示主窗口，
rem 浏览器插件直接调用它下载，不需要打开软件。
rem 如需恢复主窗口：在任务栏托盘右键 DownloadKit 图标 → 显示主窗口。

if not exist ".venv\Scripts\pythonw.exe" (
    echo   [错误] 没找到虚拟环境 .venv
    echo   请改用「检查环境.bat」查看修复方法。
    timeout /t 10 >nul
    exit /b 1
)

".venv\Scripts\pythonw.exe" run.py --headless