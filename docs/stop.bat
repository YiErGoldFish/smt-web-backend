@echo off
chcp 65001 >nul
echo ============================================
echo   SMT_WEB 停止脚本
echo ============================================
echo.

:: 1. 停止 uvicorn 后端进程
echo [1/2] 停止后端服务 (uvicorn)...
taskkill /F /FI "WINDOWTITLE eq uvicorn*" /IM python.exe 2>nul
taskkill /F /FI "CMDLINE eq *uvicorn app.main:app*" /IM python.exe 2>nul
for /f "tokens=5" %%a in ('netstat -aon ^| findstr ":8000" ^| findstr "LISTENING"') do (
    taskkill /F /PID %%a 2>nul
)
echo       后端服务已停止。

:: 2. 停止 nginx
echo [2/2] 停止前端代理 (nginx)...
cd /d "D:\AA Passion web\nginx-1.21.6"
nginx -s stop 2>nul
if errorlevel 1 (
    echo       nginx -s stop 失败，尝试强制终止...
    taskkill /F /IM nginx.exe 2>nul
)
echo       nginx 已停止。

echo.
echo ============================================
echo   所有服务已停止！
echo ============================================
pause
