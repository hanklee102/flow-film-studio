@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
title Muse Studio - Tai khoan Muse Main (Slot Chinh)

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

set "PROFILE_DIR=%~dp0data\profiles\muse_main"
if not exist "%PROFILE_DIR%" mkdir "%PROFILE_DIR%"

echo ============================================================
echo   MUSE STUDIO - TAI KHOAN MUSE MAIN (SLOT CHINH)
echo   Profile: %PROFILE_DIR%
echo   Vi tri:  80,50 (1360,840)
echo ============================================================
echo.
start "" "%CHROME_EXE%" --user-data-dir="%PROFILE_DIR%" --no-first-run --no-default-browser-check --window-position=80,50 --window-size=1360,840 "https://muse.ai/"
endlocal
