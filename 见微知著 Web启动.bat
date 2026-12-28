@echo off
chcp 65001 >nul
title 见微知著 Web 服务（双击即重启，关闭此窗口即停止服务）
cd /d "E:\贺欣龙存档文件\见微知著"
echo.
echo   正在重启见微知著 Web 服务：先结束旧进程，再启动新进程...
echo.
"%LOCALAPPDATA%\Python\pythoncore-3.14-64\python.exe" -u "Web应用\重启Web服务.py"
echo.
echo   服务已停止。按任意键关闭窗口。
pause >nul
