@echo off
setlocal
cd /d "%~dp0"
where py >nul 2>nul
if %errorlevel% equ 0 (
  py -3 scripts\launch.py --create-user researcher --role reviewer
) else (
  python scripts\launch.py --create-user researcher --role reviewer
)
pause
