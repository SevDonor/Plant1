@echo off
setlocal
cd /d "%~dp0"

set "PY=d:\A.Plant\prototype\.venv\Scripts\python.exe"
if not exist "%PY%" (
    set "PY=python"
)

echo [INFO] Tam ngat server prototype tren cong 8765 (neu dang giu COM9)...
powershell -NoProfile -Command "Get-NetTCPConnection -LocalPort 8765 -State Listen -ErrorAction SilentlyContinue | ForEach-Object { Stop-Process -Id $_.OwningProcess -Force -ErrorAction SilentlyContinue }"

echo [INFO] Khoi chay giao dien Test Micro va Speech-to-Text...
"%PY%" micro_stt_ui.py
if errorlevel 1 (
    pause
)
endlocal
