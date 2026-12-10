@echo off
cd /d "%~dp0"
if not exist ".env" (
  echo [Katya] .env with GIGACHAT_CREDENTIALS not found.
  echo Create .env next to server.py and run again.
  pause
  exit /b 1
)
set "PY=python"
where python >nul 2>nul
if errorlevel 1 set "PY=py"
%PY% -m uvicorn server:app --host 0.0.0.0 --port 8000
pause
