@echo off
setlocal
cd /d "%~dp0"

if not exist ".env" (
  echo [Katya] .env with GIGACHAT_CREDENTIALS not found.
  echo Create .env next to server.py and run again.
  pause
  exit /b 1
)

rem --- Find a real Python with uvicorn (skip the Microsoft Store stub) ---
set "PY="
py -3 -c "import uvicorn" >nul 2>nul && set "PY=py -3"
if not defined PY (
  for /d %%D in ("%LocalAppData%\Python\pythoncore-*") do (
    if exist "%%D\python.exe" (
      "%%D\python.exe" -c "import uvicorn" >nul 2>nul && set "PY=%%D\python.exe"
    )
  )
)
if not defined PY (
  python -c "import uvicorn" >nul 2>nul && set "PY=python"
)

if not defined PY (
  echo [Katya] Python with uvicorn was not found.
  echo Install Python 3.11+ and run: pip install -r requirements.txt
  pause
  exit /b 1
)

echo [Katya] Python: %PY%
echo [Katya] Starting license/Pro server on 0.0.0.0:8000 ...
echo [Katya] Keep this window open. For public access run start_tunnel.bat
%PY% -m uvicorn server:app --host 0.0.0.0 --port 8000
pause
