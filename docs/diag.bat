@echo off
echo === 诊断 nginx 路径问题 ===
echo.

echo [1] 检查目录是否存在:
if exist "D:\AA Passion web\nginx-1.21.6\" (
    echo     目录存在
) else (
    echo     目录不存在！
)

echo.
echo [2] 检查 nginx.exe 是否存在:
if exist "D:\AA Passion web\nginx-1.21.6\nginx.exe" (
    echo     nginx.exe 存在
) else (
    echo     nginx.exe 不存在！
)

echo.
echo [3] 列出 D:\ 下 "AA" 开头的文件夹:
dir D:\AA* /b /ad 2>nul

echo.
echo [4] 列出 "D:\AA Passion web\" 下的内容:
dir "D:\AA Passion web\" /b 2>nul

echo.
echo [5] 用短路径名检查:
for %%I in ("D:\AA Passion web\nginx-1.21.6") do echo     短路径: %%~sI

echo.
echo [6] 检查文件夹名是否有特殊字符（hex）:
powershell -Command "[BitConverter]::ToString([Text.Encoding]::UTF8.GetBytes('AA Passion web'))"

echo.
echo === 诊断完成 ===
pause
