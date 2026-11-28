@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
title Muse Studio - Tai khoan Muse #1 (Slot 1)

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

set "PROFILE_DIR=%~dp0data\profiles\muse_1"
if not exist "%PROFILE_DIR%" mkdir "%PROFILE_DIR%"

echo ============================================================
echo   MUSE STUDIO - TAI KHOAN MUSE #1 (SLOT 1)
echo   Profile: %PROFILE_DIR%
echo   Vi tri:  0,0 (960,540)
echo ============================================================
echo.
start "" "%CHROME_EXE%" --user-data-dir="%PROFILE_DIR%" --no-first-run --no-default-browser-check --window-position=0,0 --window-size=960,540 "https://muse.ai/"
endlocal
