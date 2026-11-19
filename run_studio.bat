@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
set PYTHONUTF8=1
echo ============================================================
echo   Flow Film Studio v1.0.0 - Google Flow x Chrome DevTools MCP
echo ============================================================
python main.py %*
if errorlevel 1 (
    echo.
    echo [ERROR] Flow Film Studio exited with code %errorlevel%.
    pause
)
endlocal
