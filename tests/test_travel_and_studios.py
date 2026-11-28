"""Unit and integration tests for Travel Studio, Procedural 3D Globe, Documentary Overlays, Specialty Studios (War/Farm/Affiliate) & Server APIs."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from PIL import Image
import pytest
from starlette.testclient import TestClient

from studio import config as cfg
from studio import specialty_studios as spec_mod
from studio import travel_service as travel_mod
from studio.db import DB
from studio.events import EventHub
from studio.muse import MusePage
from studio.postprod import (
    find_ffmpeg,
    render_chapter_header_png,
    render_globe_spin_mp4,
    render_large_destination_title_png,
    render_subscribe_callout_png,
)
from studio.server import create_app
from studio.specialty_studios import SpecialtyStudioService
from studio.travel_service import TravelStudioService


def _setup_isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[DB, EventHub, MusePage, Path]:
    data_dir = (tmp_path / "data").resolve()
    out_dir = (tmp_path / "output").resolve()
    data_dir.mkdir(parents=True, exist_ok=True)
    out_dir.mkdir(parents=True, exist_ok=True)

    monkeypatch.setattr(cfg, "DATA_DIR", data_dir)
    monkeypatch.setattr(cfg, "OUTPUT_DIR", out_dir)
    monkeypatch.setattr(travel_mod, "OUTPUT_DIR", out_dir)
    monkeypatch.setattr(spec_mod, "OUTPUT_DIR", out_dir)

    db = DB(data_dir / "travel_spec.db")
    db.set_settings({"mode": "mock"})
    hub = EventHub()
    muse = MusePage(hub=hub, mock_mode=True)
    return db, hub, muse, out_dir


# ---------------------------------------------------------------------------
# 1. Documentary Overlays & Procedural 3D Globe Unit Tests
# ---------------------------------------------------------------------------


def test_documentary_overlays_and_procedural_3d_globe_mp4(tmp_path: Path) -> None:
    dest_png = render_large_destination_title_png(
        "Đà Lạt",
        width=1280,
        height=720,
        out_path=tmp_path / "dest_title.png",
        subtitle="Thành phố ngàn thông trong sương sớm",
        country="Việt Nam",
    )
    chap_png = render_chapter_header_png(
        "Chương 1: Bình Minh Trên Đỉnh Đèo",
        width=1280,
        height=720,
        out_path=tmp_path / "chap.png",
    )
    sub_png = render_subscribe_callout_png(
        out_path=tmp_path / "sub.png",
        channel_name="Hành Trình Studio",
        width=1280,
        height=720,
    )

    for png in (dest_png, chap_png, sub_png):
        assert png.is_file() and png.stat().st_size > 1000
        with Image.open(png) as im:
            assert im.size == (1280, 720)

    globe_mp4 = render_globe_spin_mp4(
        destination="Sa Pa",
        lat=22.3364,
        lon=103.8438,
        duration_sec=1.5,
        fps=12,
        resolution="720p",
        out_path=tmp_path / "globe_spin.mp4",
    )
    assert globe_mp4.is_file() and globe_mp4.stat().st_size > 5_000


# ---------------------------------------------------------------------------
# 2. TravelStudioService Pipeline & YouTube Packaging Tests
# ---------------------------------------------------------------------------


def test_travel_studio_service_bible_scenes_globe_youtube_and_master(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db, hub, muse, _out_dir = _setup_isolated_env(tmp_path, monkeypatch)
    travel_svc = TravelStudioService(db=db, hub=hub, muse=muse)

    proj = travel_svc.create_project(
        name="Khám Phá Đà Lạt",
        destination="Đà Lạt",
        duration_min=0.4,
        style="Cinematic 4K Documentary",
        voiceover_text="Hành trình qua đồi thông và hồ Tuyền Lâm mờ sương.",
    )
    pid = int(proj["id"])
    assert proj["destination"] == "Đà Lạt"

    async def _run() -> None:
        bible = await travel_svc.generate_travel_bible(pid)
        assert "coordinates" in bible
        assert len(bible.get("chapters", [])) >= 2

        scenes = await travel_svc.generate_scenes(pid)
        assert len(scenes) >= 3

        globe_path = await travel_svc.render_procedural_globe(pid)
        assert globe_path.is_file() and globe_path.stat().st_size > 5_000

        yt_pkg = await travel_svc.export_youtube_package(pid)
        assert len(yt_pkg["titles"]) == 5
        assert len(yt_pkg["thumbnail_prompts"]) == 3
        assert len(yt_pkg["timestamps"]) >= 2
        assert len(yt_pkg["tags"]) >= 4

        completed = await travel_svc.run_pipeline(pid, step="all")
        assert completed["status"] == "completed"
        master_mp4 = Path(completed["final_video_path"])
        assert master_mp4.is_file() and master_mp4.stat().st_size > 15_000

    asyncio.run(_run())


# ---------------------------------------------------------------------------
# 3. SpecialtyStudioService (War, Farm, Affiliate) Pipeline Tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("genre", "topic"),
    [
        ("war", "Đại thắng Bạch Đằng Giang"),
        ("farm", "Mùa lúa chín vùng cao Tây Bắc"),
        ("affiliate", "Tai nghe chống ồn không dây thế hệ mới"),
    ],
)
def test_specialty_studios_war_farm_affiliate_pipelines(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    genre: str,
    topic: str,
) -> None:
    db, hub, muse, _out_dir = _setup_isolated_env(tmp_path, monkeypatch)
    spec_svc = SpecialtyStudioService(db=db, hub=hub, muse=muse)

    proj = spec_svc.create_project(
        genre=genre,
        name=f"Dự án {genre.upper()}",
        topic=topic,
        settings={"duration_sec": 16.0},
    )
    pid = int(proj["id"])
    assert proj["genre"] == genre

    async def _run() -> None:
        script = await spec_svc.generate_script(pid)
        assert isinstance(script, dict)
        assert len(script.get("shots", [])) >= 2

        done = await spec_svc.run_pipeline(pid, step="all")
        assert done["status"] == "completed"
        final_mp4 = Path(done["final_video_path"])
        assert final_mp4.is_file() and final_mp4.stat().st_size > 15_000

    asyncio.run(_run())


# ---------------------------------------------------------------------------
# 4. Server REST Endpoints for Travel, Specialty, War, Affiliate & License
# ---------------------------------------------------------------------------


def test_server_rest_endpoints_travel_specialty_and_unlocked_license(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db, hub, muse, _out_dir = _setup_isolated_env(tmp_path, monkeypatch)
    app = create_app(db=db)

    with TestClient(app) as client:
        # 1. Commercial License Endpoint (Zero DRM / Permanent Unlocked)
        r_lic = client.get("/api/license/status")
        assert r_lic.status_code == 200
        lic_data = r_lic.json()
        assert lic_data["valid"] is True
        assert "Bản Thương Mại Vĩnh Viễn · Mở Khóa Đầy Đủ" in lic_data["plan_name"]

        # 2. Travel REST Endpoints
        r_tr_create = client.post(
            "/api/travel/projects",
            json={
                "name": "Hành Trình Hội An",
                "destination": "Hội An",
                "duration_min": 0.4,
                "style": "Cinematic 4K Documentary",
            },
        )
        assert r_tr_create.status_code == 200
        tr_id = r_tr_create.json()["id"]

        r_tr_list = client.get("/api/travel/projects")
        assert r_tr_list.status_code == 200
        assert any(int(p["id"]) == tr_id for p in r_tr_list.json())

        r_tr_get = client.get(f"/api/travel/projects/{tr_id}")
        assert r_tr_get.status_code == 200 and r_tr_get.json()["destination"] == "Hội An"

        r_tr_run = client.post(f"/api/travel/projects/{tr_id}/run", json={"step": "bible", "wait": True})
        assert r_tr_run.status_code == 200

        r_tr_yt = client.get(f"/api/travel/projects/{tr_id}/youtube-package")
        assert r_tr_yt.status_code == 200
        assert len(r_tr_yt.json()["titles"]) == 5

        r_tr_del = client.delete(f"/api/travel/projects/{tr_id}")
        assert r_tr_del.status_code == 200

        # 3. Specialty REST Endpoints
        r_sp_create = client.post(
            "/api/specialty/projects",
            json={
                "genre": "war",
                "name": "Chiến Dịch Điện Biên",
                "topic": "56 ngày đêm lịch sử",
                "settings": {"duration_sec": 16.0},
            },
        )
        assert r_sp_create.status_code == 200
        sp_id = r_sp_create.json()["id"]

        r_sp_list = client.get("/api/specialty/projects", params={"genre": "war"})
        assert r_sp_list.status_code == 200
        assert any(int(p["id"]) == sp_id for p in r_sp_list.json())

        r_sp_run = client.post(f"/api/specialty/projects/{sp_id}/run", json={"step": "script", "wait": True})
        assert r_sp_run.status_code == 200

        r_sp_del = client.delete(f"/api/specialty/projects/{sp_id}")
        assert r_sp_del.status_code == 200
