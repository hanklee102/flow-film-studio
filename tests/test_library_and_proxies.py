"""Unit and integration tests for ProxyManager, Media Library Indexing & Server REST APIs."""

from __future__ import annotations

import socket
import threading
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from studio import config as cfg
from studio.db import DB
from studio.proxy_manager import ProxyManager
from studio.server import create_app


# ---------------------------------------------------------------------------
# 1. ProxyManager Unit Tests (Ping Test, Chrome Arg Formatting & Rotation)
# ---------------------------------------------------------------------------


def test_proxy_manager_ping_chrome_arg_and_healthy_rotation(tmp_path: Path) -> None:
    db = DB(tmp_path / "proxy_test.db")
    pm = ProxyManager(db)

    # Start a local ephemeral TCP socket to test live proxy connectivity & latency_ms
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.bind(("127.0.0.1", 0))
    srv.listen(4)
    port = int(srv.getsockname()[1])

    stop_flag = threading.Event()

    def _accept_loop() -> None:
        srv.settimeout(0.2)
        while not stop_flag.is_set():
            try:
                conn, _ = srv.accept()
                conn.close()
            except Exception:
                pass

    th = threading.Thread(target=_accept_loop, daemon=True)
    th.start()

    try:
        ping_ok = pm.test_proxy("127.0.0.1", port, protocol="http", timeout=2.0)
        assert ping_ok["ok"] is True
        assert ping_ok["port"] == port
        assert ping_ok["latency_ms"] >= 0.0

        # Formatting Chrome argument
        p1 = db.create_proxy("127.0.0.1", port, protocol="http")
        p2 = db.create_proxy("127.0.0.1", port, protocol="socks5")
        p_bad = db.create_proxy("127.0.0.1", 1, protocol="http")

        assert pm.format_chrome_arg(p1) == f"--proxy-server=http://127.0.0.1:{port}"
        assert pm.format_chrome_arg(p2) == f"--proxy-server=socks5://127.0.0.1:{port}"
        assert pm.format_chrome_arg(None) == ""

        # Record healthy ping for p1 and p2, and 3 failures for p_bad
        res1 = pm.test_and_record(int(p1["id"]), timeout=2.0)
        assert res1["ok"] is True
        for _ in range(3):
            db.log_proxy_result(int(p_bad["id"]), success=False, latency_ms=0.0)

        # Round-robin rotation across healthy proxies must skip p_bad (fail_count >= 3)
        chosen_ids = {int(pm.get_next_healthy_proxy()["id"]) for _ in range(4)}  # type: ignore[index]
        assert int(p1["id"]) in chosen_ids
        assert int(p2["id"]) in chosen_ids
        assert int(p_bad["id"]) not in chosen_ids
    finally:
        stop_flag.set()
        srv.close()


# ---------------------------------------------------------------------------
# 2. Media Library & Proxy Server REST Endpoints + Path Security
# ---------------------------------------------------------------------------


def test_media_library_and_proxies_rest_endpoints_and_path_security(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    data_dir = (tmp_path / "data").resolve()
    out_dir = (tmp_path / "output").resolve()
    data_dir.mkdir(parents=True, exist_ok=True)
    out_dir.mkdir(parents=True, exist_ok=True)

    monkeypatch.setattr(cfg, "DATA_DIR", data_dir)
    monkeypatch.setattr(cfg, "OUTPUT_DIR", out_dir)

    db = DB(data_dir / "lib_proxy_e2e.db")
    db.set_settings({"mode": "mock"})
    app = create_app(db=db)

    # Create a sample MP4 file inside OUTPUT_DIR
    sample_mp4 = out_dir / "travel_sapa_master.mp4"
    sample_mp4.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 2048)

    with TestClient(app) as client:
        # 1. Index & list media library items
        item = db.index_media_item(
            project_type="travel",
            project_id=1,
            title="Hành Trình Sapa 4K",
            media_type="video/mp4",
            file_path=str(sample_mp4),
            duration_sec=24.0,
            resolution="1280x720",
            file_size_bytes=sample_mp4.stat().st_size,
        )
        item_id = int(item["id"])

        r_lib = client.get("/api/library/items", params={"project_type": "travel"})
        assert r_lib.status_code == 200
        items = r_lib.json()
        assert any(int(i["id"]) == item_id and i["title"] == "Hành Trình Sapa 4K" for i in items)

        # Serve the indexed media file via /api/media
        r_media = client.get("/api/media", params={"path": str(sample_mp4)})
        assert r_media.status_code == 200

        # Path security checks: outside paths and SQLite DB must return 403
        r_outside = client.get("/api/media", params={"path": "../../main.py"})
        assert r_outside.status_code == 403
        r_db_block = client.get("/api/media", params={"path": str(data_dir / "lib_proxy_e2e.db")})
        assert r_db_block.status_code == 403

        # Open folder endpoint constrains path inside allowed roots
        monkeypatch.setattr("subprocess.Popen", lambda *_a, **_kw: None)
        r_folder = client.post("/api/library/open-folder", json={"path": str(sample_mp4)})
        assert r_folder.status_code == 200
        assert Path(r_folder.json()["folder"]).resolve() == out_dir.resolve()

        # Delete library item
        r_del_lib = client.delete(f"/api/library/items/{item_id}")
        assert r_del_lib.status_code == 200

        # 2. Proxies REST Endpoints
        r_p_create = client.post(
            "/api/proxies",
            json={"host": "127.0.0.1", "port": 8899, "protocol": "http", "username": "u1"},
        )
        assert r_p_create.status_code == 200
        pid = int(r_p_create.json()["id"])

        r_p_list = client.get("/api/proxies")
        assert r_p_list.status_code == 200
        assert any(int(p["id"]) == pid for p in r_p_list.json())

        r_p_upd = client.put(f"/api/proxies/{pid}", json={"port": 8900, "status": "active"})
        assert r_p_upd.status_code == 200
        assert int(r_p_upd.json()["port"]) == 8900

        r_p_test = client.post("/api/proxies/test", json={"host": "127.0.0.1", "port": 1, "protocol": "http"})
        assert r_p_test.status_code == 200
        assert "ok" in r_p_test.json()

        r_p_del = client.delete(f"/api/proxies/{pid}")
        assert r_p_del.status_code == 200
