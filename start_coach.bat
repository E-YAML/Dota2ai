@echo off
cd /d "%~dp0"

if not exist ".venv\Scripts\uvicorn.exe" (
    echo [ERROR] Virtual environment not found at .venv\Scripts\uvicorn.exe
    pause
    exit /b 1
)

for /f "usebackq delims=" %%I in (`".venv\Scripts\python.exe" -c "import socket; s=socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.connect(('8.8.8.8', 80)); print(s.getsockname()[0]); s.close()" 2^>nul`) do set LAN_IP=%%I
if "%LAN_IP%"=="" set LAN_IP=127.0.0.1

echo ============================================================
echo   Dota 2 AI Live Coach
echo   PC Browser : http://127.0.0.1:8000/coach
echo   Phone URL  : http://%LAN_IP%:8000/coach  (same Wi-Fi)
echo   GSI Target : http://127.0.0.1:8000/gsi
echo ============================================================
echo.

start "" cmd /c "timeout /t 2 /nobreak >nul & start http://127.0.0.1:8000/coach"
".venv\Scripts\uvicorn.exe" src.interfaces.api:app --host 0.0.0.0 --port 8000
