@echo off
setlocal
cd /d "%~dp0"
where python >nul 2>nul
if errorlevel 1 (
    echo Python not found. Install it from https://python.org and enable "Add to PATH".
    pause
    exit /b 1
)
python main.py
echo.
echo Bot stopped.
pause