@echo off
setlocal
cd /d "%~dp0"

set "PY=python"
where python >nul 2>nul
if errorlevel 1 (
    if exist "d:\A.Plant\prototype\.venv\Scripts\python.exe" (
        set "PY=d:\A.Plant\prototype\.venv\Scripts\python.exe"
    ) else if exist "d:\A.Plant\desktop_app\.venv\Scripts\python.exe" (
        set "PY=d:\A.Plant\desktop_app\.venv\Scripts\python.exe"
    )
)

"%PY%" main.py %*
if errorlevel 1 (
    echo.
    echo [LOI] Khong chay duoc giao dien. Hay kiem tra Python va chay: pip install -r requirements.txt
    pause
)
endlocal
