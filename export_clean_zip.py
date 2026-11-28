"""Tạo tệp zip sạch, tinh gọn để chuyển sang máy khác sử dụng ngay."""
import os
import zipfile
from pathlib import Path
from datetime import datetime

BASE_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = BASE_DIR

# Những thư mục/tệp bỏ qua để file zip nhẹ và an toàn (không lộ cookie/token cá nhân)
EXCLUDE_DIRS = {
    "__pycache__",
    ".pytest_cache",
    "output",          # Video đã xuất (rất nặng)
    "profiles",        # Cookie, session đăng nhập tài khoản Muse cá nhân
    "chrome_profile",  # Dữ liệu cache trình duyệt cục bộ
    "node_modules",
    ".git",
    "tmp",
    "backups",
}

EXCLUDE_EXTS = {
    ".pyc",
    ".pyo",
    ".pyd",
    ".tmp",
    ".log",
}

def make_clean_zip(out_zip_path: Path = None):
    if out_zip_path is None:
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        out_zip_path = PROJECT_ROOT.parent / f"MuseStudio-v1.12.0-Portable-Clean-{timestamp}.zip"
    
    print(f"[*] Đang đóng gói thư mục: {PROJECT_ROOT}")
    print(f"[*] Tệp xuất ra: {out_zip_path}")
    
    file_count = 0
    total_bytes = 0
    
    with zipfile.ZipFile(out_zip_path, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for root, dirs, files in os.walk(PROJECT_ROOT):
            # Bỏ qua các thư mục không cần thiết
            dirs[:] = [d for d in dirs if d not in EXCLUDE_DIRS and not d.startswith(".")]
            
            for f in files:
                ext = os.path.splitext(f)[1].lower()
                if ext in EXCLUDE_EXTS:
                    continue
                if f.endswith(".db-journal") or f.endswith(".db-wal") or f.endswith(".db-shm"):
                    continue
                
                full_path = Path(root) / f
                rel_path = full_path.relative_to(PROJECT_ROOT)
                
                # Bỏ qua nếu nằm trong data/profiles/ (bảo mật tài khoản)
                if "profiles" in rel_path.parts:
                    continue
                # Bỏ qua các file video mp4 lớn trong output
                if "output" in rel_path.parts:
                    continue
                
                zf.write(full_path, arcname=str(Path("flow_film_studio") / rel_path))
                file_count += 1
                total_bytes += full_path.stat().st_size
                
        # Thêm các tệp batch khởi chạy tiện lợi ở thư mục gốc nếu có
        for root_bat in PROJECT_ROOT.parent.glob("*.bat"):
            zf.write(root_bat, arcname=root_bat.name)
            file_count += 1
                
    zip_size_mb = out_zip_path.stat().st_size / (1024 * 1024)
    print(f"[+] Hoàn thành! Đã nén {file_count} tệp.")
    print(f"[+] Kích thước tệp ZIP: {zip_size_mb:.2f} MB")
    print(f"[+] Đường dẫn tệp ZIP: {out_zip_path}")
    return out_zip_path

if __name__ == "__main__":
    make_clean_zip()
