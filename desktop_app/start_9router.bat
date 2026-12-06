@echo off
setlocal enabledelayedexpansion
title 9Router Server - A.Plant Desktop

where 9router >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Chua tim thay lenh 9router. Hay chay: npm install -g 9router@latest
    pause
    exit /b 1
)

set "PORT=20128"
powershell -NoProfile -Command "if (Get-NetTCPConnection -LocalPort 20128 -State Listen -ErrorAction SilentlyContinue) { exit 1 } else { exit 0 }"
if errorlevel 1 (
    set "PORT=20130"
    echo [INFO] Cong 20128 dang duoc su dung ^(vd: Docker container cu^).
    echo [INFO] Khoi chay ban 9Router moi cai tai cong %PORT%...
) else (
    echo [INFO] Khoi chay 9Router tai cong mac dinh %PORT%...
)

echo.
echo ============================================================
echo   9Router Dashboard : http://localhost:%PORT%
echo   OpenAI Base URL   : http://127.0.0.1:%PORT%/v1
echo   (Hay mo trinh duyet vao Dashboard de ket noi Provider AI)
echo ============================================================
echo.

9router --port %PORT% --skip-update
endlocal
