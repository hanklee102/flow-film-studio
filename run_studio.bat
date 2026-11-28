@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
set PYTHONUTF8=1
echo ============================================================
echo   Muse Studio v1.12.0 - Playwright Chromium x Meta Muse (muse.ai)
echo   Bản Quyền Vĩnh Viễn · Mở Khóa Toàn Phần 10 Phân Khu
echo ============================================================
python main.py %*
if errorlevel 1 (
    echo.
    echo [ERROR] Flow Film Studio exited with code %errorlevel%.
    pause
)
endlocal
