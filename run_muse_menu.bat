@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
title Muse Studio - Trinh Quan Ly & Mo Tai Khoan Muse

:MENU
cls
echo ======================================================================
echo          MUSE STUDIO - TRINH DIEU KHIEN DANG NHAP MUSE.AI
echo ======================================================================
echo.
echo   [1] Mo Tai khoan Muse #1 (Slot 1 - goc tren trai)
echo   [2] Mo Tai khoan Muse #2 (Slot 2 - goc tren phai)
echo   [3] Mo Tai khoan Muse #3 (Slot 3 - goc duoi trai)
echo   [4] Mo Tai khoan Muse #4 (Slot 4 - goc duoi phai)
echo   [5] Mo Tai khoan Muse Main (Slot Chinh)
echo   [6] Mo TOAN BO 4 Tai khoan cung luc (chia 4 goc man hinh 2x2)
echo   [7] Kiem tra trang thai dang nhap / cookie cua cac tai khoan
echo   [0] Thoat
echo.
echo ======================================================================
set /p opt="Nhap lua chon cua ban [0-7]: "

if "%opt%"=="1" call run_muse_1.bat & goto MENU
if "%opt%"=="2" call run_muse_2.bat & goto MENU
if "%opt%"=="3" call run_muse_3.bat & goto MENU
if "%opt%"=="4" call run_muse_4.bat & goto MENU
if "%opt%"=="5" call run_muse_main.bat & goto MENU
if "%opt%"=="6" call run_muse_all_4.bat & goto MENU
if "%opt%"=="7" (
    echo.
    python run_muse.py --status
    echo.
    pause
    goto MENU
)
if "%opt%"=="0" exit /b 0

echo Lua chon khong hop le!
pause
goto MENU
