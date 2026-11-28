"""CLI Launcher & Controller for Muse Accounts via Playwright / Chrome.

Usage:
  python run_muse.py --account muse_1
  python run_muse.py --account muse_2
  python run_muse.py --account muse_3
  python run_muse.py --account muse_4
  python run_muse.py --account muse_main
  python run_muse.py --all            # Opens all 4 accounts tiled on screen (2x2)
  python run_muse.py --status         # Check login / cookie status for all accounts
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys
import time

STUDIO_ROOT = Path(__file__).resolve().parent
if str(STUDIO_ROOT) not in sys.path:
    sys.path.insert(0, str(STUDIO_ROOT))

from studio.browser import AccountBrowser, find_system_browser
from studio.config import MUSE_URL, PROFILES_DIR

QUADRANT_GEOMETRY = {
    "muse_1": {"pos": "0,0", "size": "960,540"},
    "muse_2": {"pos": "960,0", "size": "960,540"},
    "muse_3": {"pos": "0,540", "size": "960,540"},
    "muse_4": {"pos": "960,540", "size": "960,540"},
    "muse_main": {"pos": "80,50", "size": "1360,840"},
    "default": {"pos": "80,50", "size": "1360,840"},
}


def get_profile_path(account: str) -> Path:
    """Resolve the directory for a given account slug or ID."""
    acc_clean = account.strip().lower()
    if acc_clean in ("1", "acc_1", "slot_1"):
        acc_clean = "muse_1"
    elif acc_clean in ("2", "acc_2", "slot_2"):
        acc_clean = "muse_2"
    elif acc_clean in ("3", "acc_3", "slot_3"):
        acc_clean = "muse_3"
    elif acc_clean in ("4", "acc_4", "slot_4"):
        acc_clean = "muse_4"
    elif acc_clean in ("main", "slot_main"):
        acc_clean = "muse_main"
    elif acc_clean in ("0", "default", "chinh"):
        return STUDIO_ROOT / "data" / "chrome_profile"

    return PROFILES_DIR / acc_clean


def check_account_status(account: str) -> dict[str, str | int | bool]:
    """Inspect local cookies and session files for an account."""
    pdir = get_profile_path(account)
    cookie_file = pdir / "cookies.json"
    count = 0
    has_auth = False
    if cookie_file.is_file():
        try:
            cookies = json.loads(cookie_file.read_text(encoding="utf-8"))
            count = len(cookies)
            has_auth = any(
                c.get("name") in ("sessionid", "csrftoken", "c_user", "datr", "auth_token")
                or "muse.ai" in c.get("domain", "")
                for c in cookies
            )
        except Exception:
            pass
    return {
        "account": account,
        "profile_dir": str(pdir),
        "cookie_count": count,
        "logged_in": has_auth and count > 0,
        "exists": pdir.exists(),
    }


def launch_chrome_direct(account: str, tiled: bool = False) -> None:
    """Launch Chrome directly with user-data-dir."""
    pdir = get_profile_path(account)
    pdir.mkdir(parents=True, exist_ok=True)

    sys_b = find_system_browser()
    exe = sys_b.get("executable_path")
    if not exe:
        # Fallback candidates
        candidates = [
            r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
            os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"),
        ]
        for c in candidates:
            if Path(c).is_file():
                exe = c
                break
    if not exe:
        exe = "chrome.exe"

    geo = QUADRANT_GEOMETRY.get(account, {"pos": "80,50", "size": "1360,840"})
    if not tiled:
        pos_arg = "--window-position=80,50"
        size_arg = "--window-size=1360,840"
    else:
        pos_arg = f"--window-position={geo['pos']}"
        size_arg = f"--window-size={geo['size']}"

    cmd = [
        exe,
        f"--user-data-dir={str(pdir)}",
        "--no-first-run",
        "--no-default-browser-check",
        pos_arg,
        size_arg,
        MUSE_URL,
    ]
    print(f"[*] Mở Chrome cho [{account}]: {pdir.name} ({pos_arg} {size_arg})")
    subprocess.Popen(cmd)


async def open_playwright_session(account: str, timeout_sec: float = 300.0) -> None:
    """Open account in Playwright with cookie monitoring."""
    pdir = get_profile_path(account)
    pdir.mkdir(parents=True, exist_ok=True)
    geo = QUADRANT_GEOMETRY.get(account, {"pos": "80,50", "size": "1360,840"})
    extra_args = [f"--window-position={geo['pos']}", f"--window-size={geo['size']}"]

    print(f"[*] Khởi động Playwright AccountBrowser [{account}]...")
    b = AccountBrowser(
        account_id=account,
        profile_dir=pdir,
        headless=False,
        offscreen=False,
        extra_args=extra_args,
    )
    await b.start()
    page = await b.get_or_create_page()
    await page.goto(MUSE_URL, wait_until="domcontentloaded", timeout=45000)
    print(f"[+] Trình duyệt [{account}] đã mở. Vui lòng đăng nhập trên giao diện Muse.ai.")
    print("    Tool đang tự động lắng nghe và lưu cookie phiên...")

    start_t = time.monotonic()
    logged_in = False
    try:
        while time.monotonic() - start_t < timeout_sec:
            if not b.is_running or page.is_closed():
                break
            try:
                cookies = await b.context.cookies()
                muse_cookies = [
                    c for c in cookies
                    if "muse.ai" in c.get("domain", "") or "facebook.com" in c.get("domain", "")
                ]
                has_auth = any(
                    c.get("name") in ("sessionid", "csrftoken", "c_user", "datr", "auth_token")
                    for c in cookies
                ) or len(muse_cookies) >= 2

                if has_auth and len(cookies) >= 3 and not logged_in:
                    cookie_file = pdir / "cookies.json"
                    cookie_file.write_text(json.dumps(cookies, indent=2), encoding="utf-8")
                    logged_in = True
                    print(f"\n[SUCCESS] [{account}] Đăng nhập thành công! Đã lưu {len(cookies)} cookie.")
            except Exception:
                pass
            await asyncio.sleep(2.0)
    finally:
        try:
            await b.close()
        except Exception:
            pass


def main() -> int:
    parser = argparse.ArgumentParser(
        prog="run_muse",
        description="Mở trình duyệt và quản lý tài khoản Muse (muse.ai) đa phiên.",
    )
    parser.add_argument(
        "--account",
        "-a",
        default="muse_main",
        help="Tài khoản cần mở: muse_1, muse_2, muse_3, muse_4, muse_main, default (hoặc số 1..4)",
    )
    parser.add_argument(
        "--all",
        action="store_true",
        help="Mở toàn bộ 4 tài khoản cùng lúc chia 4 góc màn hình (2x2 grid).",
    )
    parser.add_argument(
        "--status",
        action="store_true",
        help="Xem trạng thái đăng nhập và số cookie của tất cả các tài khoản.",
    )
    parser.add_argument(
        "--playwright",
        action="store_true",
        help="Sử dụng Playwright persistent session để tự động bắt cookie đăng nhập.",
    )
    args = parser.parse_args()

    accounts = ["muse_main", "muse_1", "muse_2", "muse_3", "muse_4"]

    if args.status:
        print("\n=== TRẠNG THÁI TÀI KHOẢN MUSE ===")
        for acc in accounts:
            st = check_account_status(acc)
            icon = "✓ ĐÃ ĐĂNG NHẬP" if st["logged_in"] else "✗ CHƯA ĐĂNG NHẬP"
            print(f"  [{st['account']:<10}] {icon:<18} | Cookies: {st['cookie_count']:<3} | Thư mục: {Path(st['profile_dir']).name}")
        print()
        return 0

    if args.all:
        print("\n=== ĐANG MỞ 4 TÀI KHOẢN MUSE (GRID 2x2) ===")
        for acc in ["muse_1", "muse_2", "muse_3", "muse_4"]:
            launch_chrome_direct(acc, tiled=True)
            time.sleep(0.6)
        print("\n[+] Đã mở xong cả 4 cửa sổ Chrome. Vui lòng kiểm tra trên màn hình!\n")
        return 0

    target = args.account.strip()
    if args.playwright:
        asyncio.run(open_playwright_session(target))
    else:
        launch_chrome_direct(target, tiled=False)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
