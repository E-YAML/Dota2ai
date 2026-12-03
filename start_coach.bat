@echo off
cd /d "%~dp0"

if not exist ".venv\Scripts\uvicorn.exe" (
    echo [ERROR] Virtual environment not found at .venv\Scripts\uvicorn.exe
    pause
    exit /b 1
)

echo Starting Dota 2 AI Live Coach on http://127.0.0.1:8000/coach ...
start "" cmd /c "timeout /t 2 /nobreak >nul & start http://127.0.0.1:8000/coach"
".venv\Scripts\uvicorn.exe" src.interfaces.api:app --host 127.0.0.1 --port 8000
