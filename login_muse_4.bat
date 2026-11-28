@echo off
chcp 65001 >nul
cd /d "%~dp0"
title Dang nhap 4 Tai khoan Muse.ai (Playwright Pool)

echo ======================================================================
echo   FLOW FILM STUDIO - MO CUA SO DANG NHAP MUSE.AI (PLAYWRIGHT 4-ACC)
echo   - Tu dong giu nguyen Slot #1 (muse_main) neu da dang nhap san
echo   - Mo cac cua so con thieu (muse_2, muse_3, muse_4) de dang nhap
echo   - Sau khi dang nhap xong & thay o chat "Nhan tin", cua so tu luu & dong
echo ======================================================================
echo.

set "PY_EXE=C:\Users\Admin\AppData\Local\Programs\Python\Python312\python.exe"
if not exist "%PY_EXE%" set "PY_EXE=python"

"%PY_EXE%" main.py --muse-login-4
echo.
echo --- Kiem tra trang thai 4 tai khoan sau khi dang nhap ---
"%PY_EXE%" main.py --muse-pool-status
echo.
pause
