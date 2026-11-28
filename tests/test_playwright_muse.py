"""Unit and integration tests for Playwright Chromium AccountBrowser and Meta Muse (muse.ai) MusePage."""

from __future__ import annotations

import asyncio
import base64
import json
import subprocess
from pathlib import Path
from typing import Any

import pytest

from studio import config as cfg
from studio.browser import AccountBrowser, find_system_browser, patch_chrome_preferences
from studio.events import EventHub
from studio.muse import MuseAuthRequiredError, MuseError, MusePage, extract_json_object


def test_config_muse_studio_identity() -> None:
    assert cfg.APP_NAME == "Muse Studio"
    assert cfg.APP_SLUG == "HanhTrinhStudio"
    assert cfg.MUSE_URL == "https://muse.ai/"
    assert "[data-hatch-composer-root]" in cfg.DEFAULT_MUSE_SELECTORS["composer_root"]


def test_patch_chrome_preferences_marks_clean_exit(tmp_path: Path) -> None:
    prof_dir = tmp_path / "profiles" / "acc_01"
    patch_chrome_preferences(prof_dir)
    prefs_file = prof_dir / "Default" / "Preferences"
    assert prefs_file.is_file()
    data = json.loads(prefs_file.read_text(encoding="utf-8"))
    assert data["exited_cleanly"] is True
    assert data["profile"]["exited_cleanly"] is True
    assert data["profile"]["exit_type"] == "Normal"


def test_account_browser_initialization_and_options(tmp_path: Path) -> None:
    prof = tmp_path / "custom_prof"
    proxy = {"host": "127.0.0.1", "port": 8080, "protocol": "http"}
    ab = AccountBrowser(
        account_id="acc_test",
        profile_dir=prof,
        proxy=proxy,
        headless=True,
        offscreen=True,
    )
    assert ab.account_id == "acc_test"
    assert ab.profile_dir == prof.resolve()
    assert ab.proxy == proxy
    assert ab.headless is True
    assert ab.offscreen is True
    assert ab.is_running is False

    info = find_system_browser()
    assert isinstance(info, dict)
    assert "executable_path" in info and "channel" in info


def test_muse_page_mock_mode_json_image_and_video(tmp_path: Path) -> None:
    hub = EventHub()
    muse = MusePage(hub=hub, mock_mode=True)

    async def _run() -> None:
        st = await muse.status()
        assert st["mock_mode"] is True
        assert st["muse_url"] == "https://muse.ai/"

        txt = await muse.ask("Xin chào Muse")
        assert "Mock Response" in txt

        # Travel Bible JSON
        travel_json = await muse.ask_json("Destination: Sapa, Lào Cai\nCreate travel bible", schema_hint="travel_bible")
        assert "Sapa" in travel_json["destination"]
        assert "coordinates" in travel_json
        assert len(travel_json["chapters"]) >= 2
        assert len(travel_json["scenes"]) >= 2

        # Specialty War / Farm / Affiliate JSON
        war_json = await muse.ask_json("Kịch bản chiến sử trận đánh lịch sử", schema_hint="war")
        assert war_json["genre"] == "war" and len(war_json["acts"]) >= 2

        farm_json = await muse.ask_json("Kịch bản nông trại mùa gặt đồng quê", schema_hint="farm")
        assert farm_json["genre"] == "farm"

        aff_json = await muse.ask_json("Kịch bản affiliate bán hàng shopee", schema_hint="affiliate")
        assert aff_json["genre"] == "affiliate" and "cta" in aff_json

        # Series & Film Bible JSON
        series_json = await muse.ask_json("Create series bible with 2 episodes", schema_hint="series_bible")
        assert len(series_json["episodes"]) == 2

        film_json = await muse.ask_json("Create film storyboard", schema_hint="film_bible")
        assert len(film_json["shots"]) >= 2

        # Mock image generation
        img_out = tmp_path / "muse_frame.png"
        await muse.generate_image("Aerial drone shot of Sapa terraces at sunrise", img_out, aspect_ratio="16:9")
        assert img_out.is_file() and img_out.stat().st_size > 1000

        # Mock video generation (and generate_clip alias)
        vid_out = tmp_path / "muse_clip.mp4"
        await muse.generate_clip(
            "Slow push-in with Vietnamese dialogue",
            vid_out,
            aspect_ratio="16:9",
            first_frame=img_out,
            duration_sec=3,
        )
        assert vid_out.is_file() and vid_out.stat().st_size > 2000

        probe = subprocess.run(
            ["ffmpeg", "-hide_banner", "-i", str(vid_out)],
            capture_output=True,
            text=True,
        )
        assert "Video: h264" in probe.stderr
        assert "Audio: aac" in probe.stderr

    asyncio.run(_run())


class _FakeElement:
    def __init__(self, text: str = "", attrs: dict[str, str] | None = None, enabled: bool = True) -> None:
        self._text = text
        self._attrs = attrs or {}
        self._enabled = enabled
        self.filled: list[str] = []
        self.clicked = False
        self.pressed: list[str] = []

    async def fill(self, val: str) -> None:
        self.filled.append(val)

    async def is_enabled(self) -> bool:
        return self._enabled

    async def click(self) -> None:
        self.clicked = True

    async def press(self, key: str) -> None:
        self.pressed.append(key)

    async def inner_text(self) -> str:
        return self._text

    async def get_attribute(self, name: str) -> str | None:
        return self._attrs.get(name)


class _FakePlaywrightPage:
    def __init__(self, url: str = "https://muse.ai/", html: str = "<html><body>Muse Composer</body></html>") -> None:
        self.url = url
        self._html = html
        self.uploaded_files: list[tuple[str, list[str]]] = []
        self.composer = _FakeElement()
        self.send_btn = _FakeElement()
        self.reply_el = _FakeElement(text='```json\n{"title": "Phim Từ Muse", "ok": true}\n```')
        self.media_el = _FakeElement(attrs={"src": "blob:https://muse.ai/fake-video"})

    async def goto(self, url: str, **_kwargs: Any) -> None:
        self.url = url

    async def content(self) -> str:
        return self._html

    async def set_input_files(self, selector: str, files: list[str]) -> None:
        self.uploaded_files.append((selector, files))

    async def wait_for_selector(self, _selector: str, **_kwargs: Any) -> _FakeElement:
        return self.composer

    async def query_selector(self, selector: str) -> _FakeElement | None:
        if "button" in selector or "Send" in selector:
            return self.send_btn
        if "video" in selector or "img" in selector:
            return self.media_el
        return None

    async def query_selector_all(self, _selector: str) -> list[_FakeElement]:
        return [self.reply_el]

    async def evaluate(self, _script: str) -> str:
        return base64.b64encode(b"FAKE_MP4_BYTES").decode("ascii")

    async def close(self) -> None:
        pass


@pytest.mark.parametrize(
    ("bad_url", "bad_html"),
    [
        ("https://muse.ai/login", "<html>Sign in</html>"),
        ("https://accounts.google.com/v3/signin", "<html>Google Sign-In</html>"),
        ("https://muse.ai/", "<html><div class='g-recaptcha'>Verify you are human</div></html>"),
    ],
)
def test_muse_page_ensure_auth_halts_on_login_or_captcha_without_bypass(bad_url: str, bad_html: str) -> None:
    fake_page = _FakePlaywrightPage(url=bad_url, html=bad_html)
    muse = MusePage(page=fake_page, mock_mode=False)  # type: ignore[arg-type]

    async def _run() -> None:
        with pytest.raises(MuseAuthRequiredError):
            await muse.ensure_auth()
        assert muse.auth_required is True
        assert fake_page.composer.filled == []
        assert fake_page.send_btn.clicked is False

    asyncio.run(_run())


def test_muse_page_live_dom_flow_with_fake_playwright_page(tmp_path: Path) -> None:
    fake_page = _FakePlaywrightPage(url="https://muse.ai/")
    muse = MusePage(page=fake_page, mock_mode=False)  # type: ignore[arg-type]
    ref_img = tmp_path / "ref.png"
    ref_img.write_bytes(b"\x89PNG\r\n\x1a\n")

    async def _run() -> None:
        await muse.send("Tạo phân cảnh mở đầu", files=[ref_img])
        assert len(fake_page.uploaded_files) == 1
        assert fake_page.composer.filled == ["Tạo phân cảnh mở đầu"]
        assert fake_page.send_btn.clicked is True

        res_json = await muse.ask_json("Tạo JSON kịch bản")
        assert res_json == {"title": "Phim Từ Muse", "ok": True}

        media_bytes = await muse.wait_media(timeout_sec=10.0, kind="video")
        assert media_bytes == b"FAKE_MP4_BYTES"
        await muse.close()

    asyncio.run(_run())
