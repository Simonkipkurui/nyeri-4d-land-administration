@echo off
setlocal
cd /d "%~dp0"
where py >nul 2>nul
if %errorlevel% equ 0 (
  py -3 scripts\launch.py %*
) else (
  python scripts\launch.py %*
)
if errorlevel 1 (
  echo.
  echo See START_HERE.md. Python 3.10-3.12 is required.
  pause
)
