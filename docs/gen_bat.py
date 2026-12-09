import os

bat_path = os.path.join(os.path.dirname(__file__), 'restart_nginx.bat')

lines = [
    '@echo off',
    'echo ============================================',
    'echo   Restart Nginx',
    'echo ============================================',
    'echo.',
    '',
    'set NGINX_DIR=D:\\AA Passion web\\nginx-1.21.6',
    '',
    'if not exist "%NGINX_DIR%\\nginx.exe" (',
    '    echo [ERROR] nginx.exe not found: %NGINX_DIR%',
    '    pause',
    '    exit /b 1',
    ')',
    '',
    'echo [1/3] Stopping nginx...',
    'cd /d "%NGINX_DIR%"',
    'nginx -s stop 2>nul',
    'if errorlevel 1 (',
    '    echo       force kill...',
    '    taskkill /F /IM nginx.exe 2>nul',
    ')',
    'timeout /t 2 /nobreak >nul',
    '',
    'echo [2/3] Starting nginx...',
    'start "" "%NGINX_DIR%\\nginx.exe"',
    'timeout /t 1 /nobreak >nul',
    '',
    'echo [3/3] Checking...',
    'tasklist /FI "IMAGENAME eq nginx.exe" 2>nul | findstr /I "nginx.exe" >nul',
    'if errorlevel 1 (',
    '    echo       [FAIL] nginx not started',
    ') else (',
    '    echo       [OK] nginx started!',
    ')',
    '',
    'echo.',
    'echo ============================================',
    'pause',
]

with open(bat_path, 'wb') as f:
    f.write('\r\n'.join(lines).encode('ascii'))

print('Done - saved as pure ASCII (no BOM)')
