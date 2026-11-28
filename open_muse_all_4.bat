@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
title Muse Studio - Mo 4 Tai Khoan Muse (Grid 2x2)

set "CHROME_EXE="
if exist "C:\Program Files\Google\Chrome\Application\chrome.exe" (
    set "CHROME_EXE=C:\Program Files\Google\Chrome\Application\chrome.exe"
) else if exist "C:\Program Files (x86)\Google\Chrome\Application\chrome.exe" (
    set "CHROME_EXE=C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"
) else if exist "%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe" (
    set "CHROME_EXE=%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"
) else (
    set "CHROME_EXE=chrome.exe"
)

echo ============================================================
echo   MUSE STUDIO - DANG MO DONG THOI 4 TAI KHOAN MUSE (GRID 2x2)
echo   [1] Top-Left     : muse_1 (0,0)
echo   [2] Top-Right    : muse_2 (960,0)
echo   [3] Bottom-Left  : muse_3 (0,540)
echo   [4] Bottom-Right : muse_4 (960,540)
echo ============================================================
echo.

start "" "%CHROME_EXE%" --user-data-dir="%~dp0data\profiles\muse_1" --no-first-run --no-default-browser-check --window-position=0,0 --window-size=960,540 "https://muse.ai/"
timeout /t 1 /nobreak >nul

start "" "%CHROME_EXE%" --user-data-dir="%~dp0data\profiles\muse_2" --no-first-run --no-default-browser-check --window-position=960,0 --window-size=960,540 "https://muse.ai/"
timeout /t 1 /nobreak >nul

start "" "%CHROME_EXE%" --user-data-dir="%~dp0data\profiles\muse_3" --no-first-run --no-default-browser-check --window-position=0,540 --window-size=960,540 "https://muse.ai/"
timeout /t 1 /nobreak >nul

start "" "%CHROME_EXE%" --user-data-dir="%~dp0data\profiles\muse_4" --no-first-run --no-default-browser-check --window-position=960,540 --window-size=960,540 "https://muse.ai/"

echo [+] Da khoi dong ca 4 cua so trinh duyet!
endlocal
