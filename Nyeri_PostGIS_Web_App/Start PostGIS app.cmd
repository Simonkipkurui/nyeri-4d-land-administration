@echo off
setlocal
cd /d "%~dp0"
set APP_MODE=local
set DATA_BACKEND=postgis
set REQUIRE_LOGIN=true
set NYERI_SECURE_COOKIE=false
if not defined DATABASE_URL (
  echo Configure DATABASE_URL privately in this terminal first. Do not paste it in chat.
  echo Read docs\LOCAL_POSTGIS.md for database provisioning and account creation.
  pause
  exit /b 1
)
if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" -I scripts\serve_postgis.py
) else (
  echo Create .venv and install requirements-hosted.txt first. See docs\LOCAL_POSTGIS.md.
  pause
  exit /b 1
)
if errorlevel 1 pause
