"""End-to-End Integration, Static Import, Frontend Palette/JS Syntax & Live Uvicorn Server Smoke Tests."""

from __future__ import annotations

import importlib
import json
import os
import re
import socket
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

import pytest
from starlette.testclient import TestClient

from studio import config as cfg
from studio import film_service as film_svc_mod
from studio import series_service as series_svc_mod
from studio.db import DB
from studio.events import EventHub
from studio.film_service import FilmStudioService
from studio.google_flow import GoogleFlowController
from studio.postprod import find_ffmpeg
from studio.series_service import SeriesStudioService
from studio.server import create_app


def _probe_streams(media_path: Path) -> tuple[float, bool, bool]:
    ff = find_ffmpeg()
    proc = subprocess.run(
        [ff, "-hide_banner", "-i", str(media_path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="ignore",
    )
    info = proc.stderr + "\n" + proc.stdout
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", info)
    dur = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3)) if m else 0.0
    return dur, ("Video: h264" in info), ("Audio: aac" in info)


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


# ---------------------------------------------------------------------------
# 1. Static & Import Integrity Across Every Module
# ---------------------------------------------------------------------------


def test_static_and_import_integrity_all_modules() -> None:
    module_names = [
        "studio",
        "studio.config",
        "studio.events",
        "studio.db",
        "studio.mcp_devtools",
        "studio.google_flow",
        "studio.dramaturgy",
        "studio.postprod",
        "studio.film_service",
        "studio.series_service",
        "studio.server",
        "main",
    ]
    for mod_name in module_names:
        mod = importlib.import_module(mod_name)
        assert mod is not None, f"Failed to import {mod_name}"


# ---------------------------------------------------------------------------
# 2. Web UI Assets, Mandatory Emerald/Jade/Gold Palette & Node JS Check
# ---------------------------------------------------------------------------


def test_web_ui_html_css_palette_dom_ids_and_node_js_syntax() -> None:
    index_html = cfg.WEB_DIR / "index.html"
    style_css = cfg.WEB_DIR / "style.css"
    app_js = cfg.WEB_DIR / "app.js"

    assert index_html.is_file()
    assert style_css.is_file()
    assert app_js.is_file()

    html_txt = index_html.read_text(encoding="utf-8")
    css_txt = style_css.read_text(encoding="utf-8").upper()
    js_txt = app_js.read_text(encoding="utf-8")

    # Verify all 4 required Vietnamese Studio views & core controls exist in index.html
    for required_text in (
        "Làm Phim Lẻ A–Z",
        "Phim Bộ Nhiều Tập",
        "Google Flow · Chrome DevTools MCP",
        "Cài Đặt &amp; Nhật Ký Trực Tiếp",
        "Làm Cả Bộ Tự Động",
        "1. Mở Chrome Đăng Nhập Google Flow",
        "2. Kết Nối Chrome DevTools MCP",
        "3. Quét Snapshot Trang Flow (UID Inspector)",
    ):
        assert required_text in html_txt, f"Missing '{required_text}' in index.html"

    # Verify mandatory "Chưởng Thiên Huyền Lục" 3D palette hex colors in style.css
    for required_hex in ("#050E0B", "#081612", "#0C211B", "#112E25", "#10B981", "#14B8A6", "#F59E0B", "#EF4444"):
        assert required_hex in css_txt, f"Missing palette hex {required_hex} in style.css"

    # Verify node --check passes with zero syntax errors on app.js
    node_check = subprocess.run(
        ["node", "--check", str(app_js)],
        capture_output=True,
        text=True,
    )
    assert node_check.returncode == 0, f"node --check failed: {node_check.stderr}"

    # Verify every static $("#id") selector in app.js exists in index.html or JS-rendered templates
    html_ids = set(re.findall(r'\bid=["\']([^"\']+)["\']', html_txt))
    js_rendered_ids = set(re.findall(r'\bid=["\']([^"\']+)["\']', js_txt))
    js_ids = set(re.findall(r'\$\(\s*["\']#([A-Za-z0-9_-]+)["\']\s*\)', js_txt))
    missing_ids = js_ids - (html_ids | js_rendered_ids)
    assert not missing_ids, f"app.js references #ids missing in index.html: {sorted(missing_ids)}"


# ---------------------------------------------------------------------------
# 3. End-to-End Single Film A–Z & 2-Episode Series via Starlette TestClient
# ---------------------------------------------------------------------------


def _build_isolated_studio(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    out_dir = tmp_path / "output"
    data_dir = tmp_path / "data"
    out_dir.mkdir(parents=True, exist_ok=True)
    data_dir.mkdir(parents=True, exist_ok=True)

    monkeypatch.setattr(cfg, "OUTPUT_DIR", out_dir)
    monkeypatch.setattr(cfg, "DATA_DIR", data_dir)
    monkeypatch.setattr(film_svc_mod, "OUTPUT_DIR", out_dir)
    monkeypatch.setattr(series_svc_mod, "OUTPUT_DIR", out_dir)

    db = DB(data_dir / "e2e_studio.db")
    db.set_settings({"mode": "mock", "default_accent": "nam", "drama_speed": 1.05})
    hub = EventHub()
    flow = GoogleFlowController(db=db, hub=hub)
    film_svc = FilmStudioService(db=db, flow=flow, hub=hub)
    series_svc = SeriesStudioService(db=db, flow=flow, film_service=film_svc, hub=hub)
    app = create_app(db=db, flow=flow, film_service=film_svc, series_service=series_svc)
    return TestClient(app)


def test_e2e_single_film_a_to_z_and_media_security(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with _build_isolated_studio(tmp_path, monkeypatch) as client:
        # Root & static & SSE finite check
        r_root = client.get("/")
        assert r_root.status_code == 200 and "FLOW FILM STUDIO" in r_root.text

        r_sse = client.get("/api/events?once=1")
        assert r_sse.status_code == 200
        assert '"type": "connected"' in r_sse.text

        # Media path traversal guard must reject outside host files with 403
        r_traversal = client.get("/api/media", params={"path": "../../pyproject.toml"})
        assert r_traversal.status_code == 403

        outside_file = tmp_path / "secret.txt"
        outside_file.write_text("do-not-expose", encoding="utf-8")
        r_outside = client.get("/api/media", params={"path": str(outside_file)})
        assert r_outside.status_code == 403

        # Create Single Film (0.5 min -> 4 shots) and run step="all"
        r_create = client.post(
            "/api/films",
            json={
                "name": "Huyết Ngọc Khai Thiên",
                "idea": "Thiếu niên Hàn Lập nhặt được cổ bình ngọc bích giữa đêm mưa và đối mặt sư huynh Mặc Phong.",
                "minutes": 0.5,
                "aspect_ratio": "16:9",
                "accent": "nam",
                "bgm_mood": "warm",
                "drama_speed": 1.05,
                "cold_open": True,
            },
        )
        assert r_create.status_code == 200
        film_id = r_create.json()["id"]

        r_run = client.post(f"/api/films/{film_id}/run", json={"step": "all", "wait": True})
        assert r_run.status_code == 200

        detail = client.get(f"/api/films/{film_id}").json()
        assert detail["status"] == "completed"
        assert detail["has_video"] is True
        assert detail["has_srt"] is True
        assert len(detail["shots"]) >= 3

        mp4_path = Path(detail["final_video_path"])
        srt_path = Path(detail["srt_path"])
        assert mp4_path.is_file() and mp4_path.stat().st_size > 20_000
        assert srt_path.is_file() and srt_path.stat().st_size > 20

        dur, has_video, has_audio = _probe_streams(mp4_path)
        assert has_video and has_audio and dur > 6.0

        # Verify HTTP download endpoints & validated /api/media serving
        r_video = client.get(f"/api/films/{film_id}/video")
        assert r_video.status_code == 200 and len(r_video.content) == mp4_path.stat().st_size

        r_srt = client.get(f"/api/films/{film_id}/srt")
        assert r_srt.status_code == 200 and "-->" in r_srt.text

        first_frame_path = detail["shots"][0]["frame_path"]
        r_media_ok = client.get("/api/media", params={"path": first_frame_path})
        assert r_media_ok.status_code == 200 and r_media_ok.headers["content-type"] == "image/png"


def test_e2e_two_episode_series_shared_vault_recap_and_next_card(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with _build_isolated_studio(tmp_path, monkeypatch) as client:
        r_series = client.post(
            "/api/series",
            json={
                "name": "Bí Cảnh Thanh Vân",
                "idea": "Minh và Linh lần theo chiếc đồng hồ ngọc bích qua 2 tập phim kịch tính.",
                "episode_count": 2,
                "episode_minutes": 0.5,
                "aspect_ratio": "16:9",
                "accent": "bac",
                "bgm_mood": "tense",
                "drama_speed": 1.05,
            },
        )
        assert r_series.status_code == 200
        series_id = r_series.json()["id"]

        r_run = client.post(f"/api/series/{series_id}/run", json={"step": "all", "wait": True})
        assert r_run.status_code == 200

        s_detail = client.get(f"/api/series/{series_id}").json()
        assert s_detail["status"] == "completed"
        assert len(s_detail["episodes"]) == 2

        # 1) Verify shared character & prop reference images inside 00_nhan_vat_dao_cu
        vault_dir = Path(s_detail["shared_vault_dir"])
        assert vault_dir.name == "00_nhan_vat_dao_cu"
        assert vault_dir.is_dir()
        vault_pngs = list(vault_dir.glob("*.png"))
        assert len(vault_pngs) >= 2
        assert any(p.name.startswith("char_") for p in vault_pngs)
        assert any(p.name.startswith("prop_") for p in vault_pngs)

        # 2) Verify Episode 1 MP4/SRT + "Đón xem Tập 2..." next_episode config
        ep1_open = client.post(f"/api/series/{series_id}/open-episode", json={"episode_num": 1}).json()
        assert ep1_open["ok"] is True
        ep1_film = client.get(f"/api/films/{ep1_open['film_id']}").json()
        ep1_mp4 = Path(ep1_film["final_video_path"])
        ep1_srt = Path(ep1_film["srt_path"])
        assert ep1_mp4.is_file() and ep1_mp4.stat().st_size > 20_000
        assert ep1_srt.is_file() and ep1_srt.stat().st_size > 20
        assert ep1_film["settings"]["next_episode"]["episode_num"] == 2
        dur1, v1, a1 = _probe_streams(ep1_mp4)
        assert v1 and a1 and dur1 > 8.0

        # Both Episode 1 and Episode 2 share the exact same reference PNG paths in 00_nhan_vat_dao_cu
        ep2_open = client.post(f"/api/series/{series_id}/open-episode", json={"episode_num": 2}).json()
        ep2_film = client.get(f"/api/films/{ep2_open['film_id']}").json()
        ep1_ref_paths = {r["image_path"] for r in ep1_film["refs"]}
        ep2_ref_paths = {r["image_path"] for r in ep2_film["refs"]}
        assert ep1_ref_paths == ep2_ref_paths
        assert all("00_nhan_vat_dao_cu" in p for p in ep1_ref_paths)

        # 3) Verify Episode 2 MP4/SRT + "Tập trước…" recap clip & continuity injection
        ep2_mp4 = Path(ep2_film["final_video_path"])
        ep2_srt = Path(ep2_film["srt_path"])
        recap_mp4 = Path(ep2_film["recap_path"])
        assert ep2_mp4.is_file() and ep2_mp4.stat().st_size > 20_000
        assert ep2_srt.is_file() and ep2_srt.stat().st_size > 20
        assert recap_mp4.is_file() and recap_mp4.stat().st_size > 5_000
        assert ep2_film["settings"].get("next_episode") is None  # Final episode has no Tập 3 card
        assert len(ep2_film["settings"]["series_ctx"]["prior_summaries"]) == 1

        dur2, v2, a2 = _probe_streams(ep2_mp4)
        assert v2 and a2 and dur2 > 8.0


# ---------------------------------------------------------------------------
# 4. Live Uvicorn Subprocess (`main.py --no-ui --mock`) Smoke Test
# ---------------------------------------------------------------------------


def test_live_uvicorn_subprocess_no_ui_mock_mode(tmp_path: Path) -> None:
    port = _free_port()
    env = {
        **os.environ,
        "PYTHONUTF8": "1",
        "FLOW_STUDIO_DATA_DIR": str(tmp_path / "data"),
        "FLOW_STUDIO_OUTPUT_DIR": str(tmp_path / "output"),
    }
    proc = subprocess.Popen(
        [sys.executable, str(cfg.BASE_DIR / "main.py"), "--host", "127.0.0.1", "--port", str(port), "--no-ui", "--mock"],
        cwd=str(cfg.BASE_DIR),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="ignore",
    )
    base_url = f"http://127.0.0.1:{port}"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        ready = False
        for _ in range(40):
            try:
                with opener.open(f"{base_url}/api/flow/status", timeout=2.5) as resp:
                    if resp.status == 200:
                        st = json.loads(resp.read().decode("utf-8"))
                        assert st["mode"] == "mock"
                        ready = True
                        break
            except Exception:
                time.sleep(0.25)
        assert ready, "Live uvicorn server failed to start within 10s"

        with opener.open(f"{base_url}/api/state", timeout=2.5) as resp:
            state_data = json.loads(resp.read().decode("utf-8"))
            assert state_data["ok"] is True
            assert state_data["app"]["name"] == "Flow Film Studio"
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5.0)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=2.0)


def _make_phase2_test_client(tmp_path: Path, monkeypatch: Any) -> tuple[Any, Any, Path, Path]:
    """Create an isolated TestClient, DB, data_dir, and output_dir without touching repo state."""
    from starlette.testclient import TestClient
    import studio.config as cfg
    import studio.film_service as film_service_mod
    import studio.series_service as series_service_mod
    from studio.db import DB
    from studio.events import EventHub
    from studio.film_service import FilmStudioService
    from studio.google_flow import GoogleFlowController
    from studio.series_service import SeriesStudioService
    from studio.server import create_app

    data_dir = (tmp_path / "data").resolve()
    out_dir = (tmp_path / "output").resolve()
    data_dir.mkdir(parents=True, exist_ok=True)
    out_dir.mkdir(parents=True, exist_ok=True)
    db_path = data_dir / "flow_studio.db"

    monkeypatch.setattr(cfg, "DATA_DIR", data_dir)
    monkeypatch.setattr(cfg, "OUTPUT_DIR", out_dir)
    monkeypatch.setattr(cfg, "DB_PATH", db_path)
    monkeypatch.setattr(cfg, "CHROME_PROFILE_DIR", data_dir / "chrome_profile")
    monkeypatch.setattr(film_service_mod, "OUTPUT_DIR", out_dir)
    monkeypatch.setattr(series_service_mod, "OUTPUT_DIR", out_dir)

    db_inst = DB(db_path)
    db_inst.set_settings({"mode": "mock"})
    hub_inst = EventHub()
    flow_inst = GoogleFlowController(db=db_inst, hub=hub_inst)
    film_svc = FilmStudioService(db=db_inst, flow=flow_inst, hub=hub_inst)
    series_svc = SeriesStudioService(db=db_inst, flow=flow_inst, film_service=film_svc, hub=hub_inst)
    app = create_app(db=db_inst, flow=flow_inst, film_service=film_svc, series_service=series_svc)
    return TestClient(app), db_inst, data_dir, out_dir


def _make_wav_bytes(duration_sec: float = 1.2, freq: int = 440) -> bytes:
    import io
    import math
    import struct
    import wave

    sample_rate = 22050
    num_samples = int(sample_rate * duration_sec)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        frames = bytearray()
        for i in range(num_samples):
            val = int(12000 * math.sin(2.0 * math.pi * freq * i / sample_rate))
            frames.extend(struct.pack("<h", val))
        wf.writeframes(bytes(frames))
    return buf.getvalue()


def test_security_media_guards_origin_csrf_and_api_key_masking(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    client, db_inst, data_dir, out_dir = _make_phase2_test_client(tmp_path, monkeypatch)

    # Create dummy sensitive chrome cookies files in both DATA_DIR and OUTPUT_DIR
    cookies_data = data_dir / "chrome_profile" / "Default" / "Cookies"
    cookies_data.parent.mkdir(parents=True, exist_ok=True)
    cookies_data.write_bytes(b"SQLite format 3\x00secret-cookie")

    cookies_out = out_dir / "chrome_profile" / "Default" / "Cookies"
    cookies_out.parent.mkdir(parents=True, exist_ok=True)
    cookies_out.write_bytes(b"SQLite format 3\x00nested-cookie")

    # /api/media must strictly block DB and chrome profile paths with 403
    assert client.get("/api/media", params={"path": "flow_studio.db"}).status_code == 403
    assert client.get("/api/media", params={"path": "../data/flow_studio.db"}).status_code == 403
    assert client.get("/api/media", params={"path": "chrome_profile/Default/Cookies"}).status_code == 403

    # Cross-origin mutating requests and bad Host headers must return 403
    r_origin = client.post(
        "/api/films",
        json={"name": "Evil Film", "idea": "XSS"},
        headers={"Origin": "https://evil.example"},
    )
    assert r_origin.status_code == 403

    r_sec_fetch = client.post(
        "/api/films",
        json={"name": "Evil SecFetch", "idea": "CSRF"},
        headers={"Sec-Fetch-Site": "cross-site"},
    )
    assert r_sec_fetch.status_code == 403

    r_bad_host = client.get("/api/settings", headers={"Host": "evil.example"})
    assert r_bad_host.status_code == 403

    # gemini_api_key must be masked in GET /api/settings and GET /api/state and preserved across masked PUT
    secret_key = "AIzaSyVerifySecretKeyWXYZ"
    db_inst.set_settings({"gemini_api_key": secret_key})

    r_set = client.get("/api/settings")
    assert r_set.status_code == 200
    assert r_set.json()["gemini_api_key"] == "••••••••WXYZ"
    assert r_set.json()["has_gemini_api_key"] is True
    assert secret_key not in r_set.text

    r_state = client.get("/api/state")
    assert r_state.status_code == 200
    st_settings = r_state.json()["settings"]
    assert st_settings["gemini_api_key"] == "••••••••WXYZ"
    assert st_settings["has_gemini_api_key"] is True
    assert secret_key not in r_state.text

    r_put = client.put(
        "/api/settings",
        json={"gemini_api_key": "••••••••WXYZ", "chrome_debug_port": 9335},
    )
    assert r_put.status_code == 200
    assert r_put.json()["chrome_debug_port"] == 9335
    assert r_put.json()["gemini_api_key"] == "••••••••WXYZ"
    assert db_inst.get_settings()["gemini_api_key"] == secret_key


def test_storyboard_shot_sync_and_custom_ref_and_bgm_uploads_e2e(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    import base64
    import io
    from PIL import Image

    client, _db_inst, _data_dir, out_dir = _make_phase2_test_client(tmp_path, monkeypatch)

    r_create = client.post(
        "/api/films",
        json={
            "name": "Bức Thư Sông Hương",
            "idea": "Hai người bạn gặp lại trên cầu gỗ lúc hoàng hôn để trao kỷ vật.",
            "minutes": 1,
            "aspect_ratio": "16:9",
            "accent": "trung",
            "resolution": "720p",
            "drama_speed": 1.0,
            "cold_open": False,
        },
    )
    assert r_create.status_code == 200
    fid = r_create.json()["id"]

    # Run script stage (bible + cast + props + shots)
    r_script = client.post(f"/api/films/{fid}/run", json={"step": "script", "wait": True})
    assert r_script.status_code == 200, r_script.text

    detail = client.get(f"/api/films/{fid}").json()
    shots = detail["shots"]
    assert shots
    shot1 = shots[0]
    sid = shot1["id"]
    ref_list = detail.get("refs") or detail.get("cast") or []
    assert ref_list
    ref_id = str(ref_list[0]["id"])

    # 1. Updating dialogue_text with clip_prompt omitted rebuilds clip_prompt & veo_prompt
    new_line_1 = "Lời thoại mới đã đồng bộ tự động!"
    r_shot_1 = client.put(f"/api/films/{fid}/shots/{sid}", json={"dialogue_text": new_line_1})
    assert r_shot_1.status_code == 200
    up_shot_1 = r_shot_1.json()["shot"]
    assert new_line_1 in up_shot_1["clip_prompt"]
    assert new_line_1 in up_shot_1["veo_prompt"]

    # 2. Updating dialogue_text while passing unchanged previous clip_prompt STILL rebuilds veo_prompt
    new_line_2 = "Lời thoại thứ hai sau khi sửa tay!"
    r_shot_2 = client.put(
        f"/api/films/{fid}/shots/{sid}",
        json={"dialogue_text": new_line_2, "clip_prompt": up_shot_1["clip_prompt"]},
    )
    assert r_shot_2.status_code == 200
    up_shot_2 = r_shot_2.json()["shot"]
    assert new_line_2 in up_shot_2["clip_prompt"]
    assert new_line_2 in up_shot_2["veo_prompt"]

    # 3. Upload custom PNG reference image via /upload-ref
    png_buf = io.BytesIO()
    Image.new("RGB", (96, 96), color=(180, 90, 45)).save(png_buf, format="PNG")
    png_data_url = "data:image/png;base64," + base64.b64encode(png_buf.getvalue()).decode("ascii")

    r_ref = client.post(
        f"/api/films/{fid}/upload-ref",
        json={"ref_id": ref_id, "filename": "custom_actor.png", "data_base64": png_data_url},
    )
    assert r_ref.status_code == 200
    film_after_ref = r_ref.json()
    matched_refs = [r for r in film_after_ref["refs"] if str(r.get("id")) == ref_id]
    assert matched_refs and Path(matched_refs[0]["image_path"]).is_file()
    assert str(Path(matched_refs[0]["image_path"]).resolve()).startswith(str(out_dir.resolve()))
    assert client.get("/api/media", params={"path": matched_refs[0]["image_path"]}).status_code == 200

    # 4. Upload custom WAV BGM via /upload-bgm
    wav_b64 = base64.b64encode(_make_wav_bytes(1.2, 523)).decode("ascii")
    r_bgm = client.post(
        f"/api/films/{fid}/upload-bgm",
        json={"filename": "nhac_rieng.wav", "data_base64": wav_b64},
    )
    assert r_bgm.status_code == 200
    film_after_bgm = r_bgm.json()
    assert film_after_bgm["settings"]["music_mode"] == "custom"
    custom_bgm_path = Path(film_after_bgm["settings"]["custom_bgm_path"])
    assert custom_bgm_path.is_file()

    # Run remaining stages with custom assets wired in
    assert client.post(f"/api/films/{fid}/run", json={"step": "frames", "wait": True}).status_code == 200
    assert client.post(f"/api/films/{fid}/run", json={"step": "clips", "wait": True}).status_code == 200
    r_render = client.post(f"/api/films/{fid}/run", json={"step": "render", "wait": True})
    assert r_render.status_code == 200
    assert Path(r_render.json()["final_video_path"]).is_file()
    assert client.get(f"/api/films/{fid}/video").status_code == 200


def test_series_shared_bgm_uploads_and_skip_completed_episode_on_resume(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    import base64
    import io
    from PIL import Image

    client, db_inst, _data_dir, _out_dir = _make_phase2_test_client(tmp_path, monkeypatch)

    r_create = client.post(
        "/api/series",
        json={
            "name": "Hồ Sơ Đêm Mưa",
            "idea": "Hai thám tử lần theo chuỗi mật mã qua hai đêm mưa.",
            "episode_count": 2,
            "episode_minutes": 1,
            "aspect_ratio": "16:9",
            "accent": "nam",
            "resolution": "720p",
            "drama_speed": 1.0,
        },
    )
    assert r_create.status_code == 200
    sid = r_create.json()["id"]

    # Run bible stage first so we can verify series /upload-ref as well
    r_bible = client.post(f"/api/series/{sid}/run", json={"step": "bible", "wait": True})
    assert r_bible.status_code == 200, r_bible.text
    s_plan = client.get(f"/api/series/{sid}").json()
    first_char_id = str((s_plan.get("refs") or s_plan.get("cast"))[0]["id"])

    png_buf = io.BytesIO()
    Image.new("RGB", (64, 64), color=(30, 140, 120)).save(png_buf, format="PNG")
    r_sref = client.post(
        f"/api/series/{sid}/upload-ref",
        json={
            "ref_id": first_char_id,
            "filename": "series_lead.png",
            "data_base64": base64.b64encode(png_buf.getvalue()).decode("ascii"),
        },
    )
    assert r_sref.status_code == 200
    matched = [r for r in r_sref.json()["refs"] if str(r.get("id")) == first_char_id]
    assert matched and Path(matched[0]["image_path"]).is_file()

    # Run full 2-episode pipeline: Episode 1 generates/harvests theme BGM; Episode 2 inherits it
    r_run_all = client.post(f"/api/series/{sid}/run", json={"step": "all", "wait": True})
    assert r_run_all.status_code == 200
    s_done = client.get(f"/api/series/{sid}").json()
    shared_bgm = Path(s_done["settings"].get("shared_bgm_path") or "")
    assert shared_bgm.is_file(), f"Expected shared theme BGM from Episode 1, got {shared_bgm}"

    eps = {int(ep["episode_num"]): ep for ep in s_done["episodes"]}
    assert eps[1]["status"] == "completed" and eps[2]["status"] == "completed"
    ep1_film_id = int(eps[1]["film_id"])
    ep2_film_id = int(eps[2]["film_id"])
    ep1_film_before = client.get(f"/api/films/{ep1_film_id}").json()
    ep2_film_before = client.get(f"/api/films/{ep2_film_id}").json()
    assert Path(ep2_film_before["bgm_path"]).resolve() == shared_bgm.resolve()

    ep1_video = Path(ep1_film_before["final_video_path"])
    assert ep1_video.is_file()
    ep1_mtime_ns = ep1_video.stat().st_mtime_ns
    ep1_updated_at = ep1_film_before["updated_at"]

    # Simulate partial crash/resume by resetting Episode 2 while leaving Episode 1 completed
    ep2_video = Path(ep2_film_before["final_video_path"])
    if ep2_video.is_file():
        ep2_video.unlink()
    db_inst.update_film(ep2_film_id, status="stopped", final_video_path="")
    updated_eps = []
    for ep in s_done["episodes"]:
        ec = dict(ep)
        if int(ec["episode_num"]) == 2:
            ec["status"] = "stopped"
            ec["final_video_path"] = ""
        updated_eps.append(ec)
    db_inst.update_series(sid, status="stopped", episodes=updated_eps)

    # Non-forced resume must skip completed Episode 1 and rebuild Episode 2 cleanly
    r_resume = client.post(
        f"/api/series/{sid}/run",
        json={"step": "all", "force": False, "wait": True},
    )
    assert r_resume.status_code == 200
    ep1_film_after = client.get(f"/api/films/{ep1_film_id}").json()
    ep2_film_after = client.get(f"/api/films/{ep2_film_id}").json()

    assert ep1_video.stat().st_mtime_ns == ep1_mtime_ns
    assert ep1_film_after["updated_at"] == ep1_updated_at
    assert ep2_film_after["status"] == "completed"
    assert Path(ep2_film_after["final_video_path"]).is_file()

    # Verify series /upload-bgm endpoint as well
    wav_b64 = base64.b64encode(_make_wav_bytes(1.0, 392)).decode("ascii")
    r_sbgm = client.post(
        f"/api/series/{sid}/upload-bgm",
        json={"filename": "series_custom.wav", "data_base64": wav_b64},
    )
    assert r_sbgm.status_code == 200
    assert Path(r_sbgm.json()["settings"]["custom_bgm_path"]).is_file()
