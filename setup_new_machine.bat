@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"

echo ======================================================================
echo   MUSE STUDIO v1.12.0 - TỰ ĐỘNG THIẾT LẬP MÁY MỚI (1-CLICK SETUP)
echo ======================================================================
echo.

:: 1. Kiểm tra Python
where python >nul 2>&1
if errorlevel 1 (
    echo [LỖI] Máy tính này chưa cài đặt Python!
    echo Vui lòng tải và cài đặt Python 3.10, 3.11 hoặc 3.12 từ https://www.python.org/
    echo LƯU Ý: Nhớ tích chọn vào ô "Add Python to PATH" khi cài đặt!
    echo.
    pause
    exit /b 1
)

echo [1/3] Đang kiểm tra phiên bản Python...
python --version
echo.

:: 2. Cài đặt các thư viện Python
echo [2/3] Đang tự động cài đặt các thư viện lõi (Starlette, Playwright, Sherpa-ONNX, NumPy, Pillow)...
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
if errorlevel 1 (
    echo [CẢNH BÁO] Có lỗi khi cài đặt thư viện. Đang thử cài đặt lại các gói thiết yếu...
    python -m pip install starlette uvicorn numpy Pillow imageio-ffmpeg playwright httpx
)
echo.

:: 3. Tải trình duyệt Chromium cho Playwright
echo [3/3] Đang tải trình duyệt Chromium cho Playwright (để điều khiển muse.ai)...
python -m playwright install chromium
if errorlevel 1 (
    echo [CẢNH BÁO] Tải Chromium gặp sự cố. Bạn có thể thử chạy lại lệnh: python -m playwright install chromium
)
echo.

echo ======================================================================
echo   THIẾT LẬP HOÀN TẤT 100%! BÂY GIỜ BẠN CÓ THỂ SỬ DỤNG.
echo   Hãy nhấp đúp vào file 'run_studio.bat' để mở đài chế tác phim!
echo ======================================================================
echo.
pause
endlocal
