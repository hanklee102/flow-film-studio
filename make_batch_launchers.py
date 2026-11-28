import os
from pathlib import Path

studio_dir = Path(__file__).resolve().parent
root_dir = studio_dir.parent

accounts = [
    ("1", "muse_1", "Tai khoan Muse #1 (Slot 1)", "0,0", "960,540"),
    ("2", "muse_2", "Tai khoan Muse #2 (Slot 2)", "960,0", "960,540"),
    ("3", "muse_3", "Tai khoan Muse #3 (Slot 3)", "0,540", "960,540"),
    ("4", "muse_4", "Tai khoan Muse #4 (Slot 4)", "960,540", "960,540"),
    ("main", "muse_main", "Tai khoan Muse Main (Slot Chinh)", "80,50", "1360,840"),
    ("default", "chrome_profile", "Tai khoan Chrome Default", "80,50", "1360,840"),
]

# 1. Create individual batch files inside flow_film_studio
for acc_key, prof_slug, title_desc, pos, size in accounts:
    if prof_slug == "chrome_profile":
        prof_rel = r"data\chrome_profile"
    else:
        prof_rel = rf"data\profiles\{prof_slug}"

    content = f"""@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
title Muse Studio - {title_desc}

set "CHROME_EXE="
if exist "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe" (
    set "CHROME_EXE=C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe"
) else if exist "C:\\Program Files (x86)\\Google\\Chrome\\Application\\chrome.exe" (
    set "CHROME_EXE=C:\\Program Files (x86)\\Google\\Chrome\\Application\\chrome.exe"
) else if exist "%LOCALAPPDATA%\\Google\\Chrome\\Application\\chrome.exe" (
    set "CHROME_EXE=%LOCALAPPDATA%\\Google\\Chrome\\Application\\chrome.exe"
) else (
    set "CHROME_EXE=chrome.exe"
)

set "PROFILE_DIR=%~dp0{prof_rel}"
if not exist "%PROFILE_DIR%" mkdir "%PROFILE_DIR%"

echo ============================================================
echo   MUSE STUDIO - {title_desc.upper()}
echo   Profile: %PROFILE_DIR%
echo   Vi tri:  {pos} ({size})
echo ============================================================
echo.
start "" "%CHROME_EXE%" --user-data-dir="%PROFILE_DIR%" --no-first-run --no-default-browser-check --window-position={pos} --window-size={size} "https://muse.ai/"
endlocal
"""
    p_run = studio_dir / f"run_muse_{acc_key}.bat"
    p_run.write_text(content, encoding="utf-8")

    p_open = studio_dir / f"open_muse_{acc_key}.bat"
    p_open.write_text(content, encoding="utf-8")
    print(f"Created: {p_run.name} & {p_open.name}")

# 2. Create run_muse_all_4.bat inside flow_film_studio
all_content = """@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
title Muse Studio - Mo 4 Tai Khoan Muse (Grid 2x2)

set "CHROME_EXE="
if exist "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe" (
    set "CHROME_EXE=C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe"
) else if exist "C:\\Program Files (x86)\\Google\\Chrome\\Application\\chrome.exe" (
    set "CHROME_EXE=C:\\Program Files (x86)\\Google\\Chrome\\Application\\chrome.exe"
) else if exist "%LOCALAPPDATA%\\Google\\Chrome\\Application\\chrome.exe" (
    set "CHROME_EXE=%LOCALAPPDATA%\\Google\\Chrome\\Application\\chrome.exe"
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

start "" "%CHROME_EXE%" --user-data-dir="%~dp0data\\profiles\\muse_1" --no-first-run --no-default-browser-check --window-position=0,0 --window-size=960,540 "https://muse.ai/"
timeout /t 1 /nobreak >nul

start "" "%CHROME_EXE%" --user-data-dir="%~dp0data\\profiles\\muse_2" --no-first-run --no-default-browser-check --window-position=960,0 --window-size=960,540 "https://muse.ai/"
timeout /t 1 /nobreak >nul

start "" "%CHROME_EXE%" --user-data-dir="%~dp0data\\profiles\\muse_3" --no-first-run --no-default-browser-check --window-position=0,540 --window-size=960,540 "https://muse.ai/"
timeout /t 1 /nobreak >nul

start "" "%CHROME_EXE%" --user-data-dir="%~dp0data\\profiles\\muse_4" --no-first-run --no-default-browser-check --window-position=960,540 --window-size=960,540 "https://muse.ai/"

echo [+] Da khoi dong ca 4 cua so trinh duyet!
endlocal
"""
(studio_dir / "run_muse_all_4.bat").write_text(all_content, encoding="utf-8")
(studio_dir / "open_muse_all_4.bat").write_text(all_content, encoding="utf-8")
print("Created: run_muse_all_4.bat & open_muse_all_4.bat")

# 3. Create run_muse_menu.bat
menu_content = """@echo off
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
"""
(studio_dir / "run_muse_menu.bat").write_text(menu_content, encoding="utf-8")
(studio_dir / "open_muse_menu.bat").write_text(menu_content, encoding="utf-8")
print("Created: run_muse_menu.bat & open_muse_menu.bat")

# 4. Also create top-level batch files in clone app root
for fname in [
    "run_muse_1.bat",
    "run_muse_2.bat",
    "run_muse_3.bat",
    "run_muse_4.bat",
    "run_muse_main.bat",
    "run_muse_all_4.bat",
    "run_muse_menu.bat",
]:
    fcontent = f"""@echo off
cd /d "%~dp0flow_film_studio"
call {fname}
"""
    (root_dir / fname).write_text(fcontent, encoding="utf-8")
    open_fname = fname.replace("run_muse", "open_muse")
    fcontent_open = f"""@echo off
cd /d "%~dp0flow_film_studio"
call {open_fname}
"""
    (root_dir / open_fname).write_text(fcontent_open, encoding="utf-8")

print("All root batch files created!")

# 5. Also create scripts inside output/the_cost_of_respect/scripts/
cor_scripts = studio_dir / "output" / "the_cost_of_respect" / "scripts"
if cor_scripts.exists():
    for acc in ["1", "2", "3", "4", "main"]:
        slug = f"muse_{acc}"
        c = f"""@echo off
chcp 65001 >nul
cd /d "%~dp0..\\..\\.."
call run_muse_{acc}.bat
"""
        (cor_scripts / f"run_muse_{acc}.bat").write_text(c, encoding="utf-8")
    print("Created scripts in output/the_cost_of_respect/scripts!")
