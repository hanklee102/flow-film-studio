"""Flow Film Studio — CLI Entrypoint & Single-Instance App Launcher."""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser

import uvicorn

from studio.config import APP_NAME, APP_VERSION, DEFAULT_PORT, ensure_runtime_dirs
from studio.db import DB
from studio.events import hub
from studio.film_service import FilmStudioService
from studio.google_flow import GoogleFlowController
from studio.queue_service import StudioQueueService
from studio.series_service import SeriesStudioService
from studio.server import create_app


def find_available_port(host: str = "127.0.0.1", preferred_port: int = DEFAULT_PORT, max_tries: int = 50) -> int:
    """Return `preferred_port` if free on `host`, otherwise scan upward for an available port."""
    bind_host = "127.0.0.1" if host in ("0.0.0.0", "") else host
    for offset in range(max(1, max_tries)):
        candidate = preferred_port + offset
        if candidate > 65535:
            break
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            if os.name == "nt":
                if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            else:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                sock.bind((bind_host, candidate))
                return candidate
            except OSError:
                continue
    raise RuntimeError(f"Không tìm thấy cổng trống từ {preferred_port} trên {host}.")


def _is_existing_studio_alive(host: str, port: int, timeout: float = 1.2) -> bool:
    """Check if an instance of Flow Film Studio is already serving on host:port."""
    check_host = "127.0.0.1" if host in ("0.0.0.0", "") else host
    url = f"http://{check_host}:{port}/api/flow/status"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(url, timeout=timeout) as resp:
            return resp.status == 200
    except Exception:
        return False


def _find_chromium_app_binary() -> str | None:
    """Locate Chrome or Edge on Windows/cross-platform for sleek `--app=` window mode."""
    candidates: list[str] = []
    for cmd in ("chrome", "google-chrome", "msedge", "chromium"):
        found = shutil.which(cmd)
        if found:
            candidates.append(found)

    if os.name == "nt":
        env_roots = [
            os.environ.get("PROGRAMFILES", r"C:\Program Files"),
            os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)"),
            os.environ.get("LOCALAPPDATA", ""),
        ]
        rel_paths = [
            r"Google\Chrome\Application\chrome.exe",
            r"Microsoft\Edge\Application\msedge.exe",
        ]
        for root in env_roots:
            if not root:
                continue
            for rel in rel_paths:
                exe = Path(root) / rel
                if exe.is_file():
                    candidates.append(str(exe))

    for path in candidates:
        if Path(path).is_file():
            return path
    return None


def open_app_window(url: str) -> None:
    """Launch Chrome/Edge in standalone `--app=<url>` window, falling back to default browser."""
    exe = _find_chromium_app_binary()
    if exe:
        try:
            creationflags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(
                subprocess, "CREATE_NEW_PROCESS_GROUP", 0
            )
            subprocess.Popen(
                [exe, f"--app={url}", "--new-window"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=creationflags if os.name == "nt" else 0,
            )
            return
        except Exception:
            pass
    webbrowser.open(url)


def _wait_and_open_ui(host: str, port: int) -> None:
    """Wait until local uvicorn socket accepts HTTP requests, then open Studio UI."""
    target_host = "127.0.0.1" if host in ("0.0.0.0", "") else host
    url = f"http://{target_host}:{port}"
    deadline = time.monotonic() + 8.0
    while time.monotonic() < deadline:
        try:
            with socket.create_connection((target_host, port), timeout=0.3):
                break
        except OSError:
            time.sleep(0.15)
    open_app_window(url)


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="flow-film-studio",
        description=f"{APP_NAME} v{APP_VERSION} — Đài chế tác Phim Lẻ A–Z & Phim Bộ Nhiều Tập với Google Flow & Chrome DevTools MCP.",
    )
    parser.add_argument(
        "--host",
        default="127.0.0.1",
        help="Địa chỉ host lắng nghe (mặc định: 127.0.0.1)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=DEFAULT_PORT,
        help=f"Cổng HTTP ưu tiên (mặc định: {DEFAULT_PORT})",
    )
    parser.add_argument(
        "--no-ui",
        action="store_true",
        help="Chạy máy chủ headless không tự mở cửa sổ trình duyệt",
    )
    parser.add_argument(
        "--mock",
        action="store_true",
        help="Chuyển chế độ mặc định sang 'mock' (mô phỏng offline 100%% để kiểm thử)",
    )
    return parser


def _configure_utf8_console() -> None:
    for stream in (sys.stdout, sys.stderr):
        if stream is not None and hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def main(argv: list[str] | None = None) -> int:
    _configure_utf8_console()
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    ensure_runtime_dirs()

    # Single-instance check when launching interactive desktop UI on default port
    if not args.no_ui and not args.mock and _is_existing_studio_alive(args.host, args.port):
        existing_url = f"http://{'127.0.0.1' if args.host == '0.0.0.0' else args.host}:{args.port}"
        print(f"[{APP_NAME}] Phát hiện phiên Studio đang chạy tại {existing_url} — đang mở giao diện...")
        open_app_window(existing_url)
        return 0

    port = find_available_port(host=args.host, preferred_port=args.port)

    db = DB()
    if args.mock:
        db.set_settings({"mode": "mock"})
        hub.log("Khởi động ở chế độ Mô Phỏng Offline (--mock).", level="info")

    flow = GoogleFlowController(db=db, hub=hub)
    film_service = FilmStudioService(db=db, flow=flow, hub=hub)
    series_service = SeriesStudioService(db=db, flow=flow, film_service=film_service, hub=hub)
    queue_service = StudioQueueService(
        db=db,
        film_service=film_service,
        series_service=series_service,
        hub=hub,
    )
    app = create_app(
        db=db,
        flow=flow,
        film_service=film_service,
        series_service=series_service,
        queue_service=queue_service,
    )

    url = f"http://{'127.0.0.1' if args.host == '0.0.0.0' else args.host}:{port}"
    hub.log(f"{APP_NAME} v{APP_VERSION} sẵn sàng tại {url}", level="info")
    print(f"[{APP_NAME} v{APP_VERSION}] Listening on {url} (mode={db.get_settings().get('mode')})")

    if not args.no_ui:
        opener = threading.Thread(target=_wait_and_open_ui, args=(args.host, port), daemon=True)
        opener.start()

    uvicorn.run(app, host=args.host, port=port, log_level="info")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
