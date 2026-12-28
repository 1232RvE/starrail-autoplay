@echo off
chcp 65001 >nul
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo [错误] 未找到虚拟环境 .venv，请先运行 py -3.11 -m venv .venv 并安装 requirements.txt
    pause
    exit /b 1
)
echo 正在启动 星穹瞬行 · StarRail FlashCUA ...
start "" ".venv\Scripts\pythonw.exe" "main.py"
