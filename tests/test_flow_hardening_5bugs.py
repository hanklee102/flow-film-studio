"""Hardening & anti-regression unit tests for all 5 Google Flow failure modes:
  1. Missing / dropped / truncated reference images (max 6, exact match, +1 chip verify & retry, chip-only Guard)
  2. Wrong model selected (in-popover verification + 2x retry + hard block)
  3. Wrong output count x1..x4 (dynamic outputs_count + hard block)
  4. Wrong resolution 360p/720p/1080p (hard block when unavailable or unchecked)
  5. Wrong reference mode Frames vs Ingredients (auto mode, conflict preflight, popover check)
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
from pathlib import Path
from typing import Any

import pytest

from studio.db import DB
from studio.events import EventHub
from studio.google_flow import FlowAuthRequiredError, FlowControllerError, GoogleFlowController


EXECUTOR_PATH = Path(
    r"C:\Users\Admin\.gemini\config\skills\google-flow-executor\scripts\flow_executor.py"
)


def _load_executor_module() -> Any:
    spec = importlib.util.spec_from_file_location("flow_executor_mod", EXECUTOR_PATH)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class _SimulatedFlowMcp:
    """Stateful fake Chrome DevTools MCP simulating real Google Flow popover & chip DOM."""

    def __init__(
        self,
        *,
        model_text: str = "Omni 1.2 Flash",
        checked_mode: str = "chrome_extension\nThành phần",
        checked_ratio: str = "crop_9_16\n9:16",
        checked_res: str = "720p",
        available_res: tuple[str, ...] = ("360p\ninfo", "720p"),
        checked_outputs: str = "x1",
        allow_model_change: bool = True,
        allow_outputs_change: bool = True,
        allow_mode_change: bool = True,
        upload_fail_attempts: int = 0,
        fake_avatar_imgs: int = 0,
    ) -> None:
        self.is_connected = True
        self.popover_open = False
        self.model_menu_open = False
        self.model_text = model_text
        self.checked_mode = checked_mode
        self.checked_ratio = checked_ratio
        self.checked_res = checked_res
        self.available_res = available_res
        self.checked_outputs = checked_outputs
        self.allow_model_change = allow_model_change
        self.allow_outputs_change = allow_outputs_change
        self.allow_mode_change = allow_mode_change
        self.upload_fail_attempts = upload_fail_attempts
        self.fake_avatar_imgs = fake_avatar_imgs

        self.chip_count = 0
        self.upload_calls: list[str] = []
        self.generate_clicked = False
        self.popover_read_calls = 0

    async def connect(self) -> dict[str, Any]:
        return {"serverInfo": {"name": "sim"}, "tools": []}

    async def close(self) -> None:
        self.is_connected = False

    async def list_pages(self) -> str:
        return json.dumps(
            [{"pageId": 1, "url": "https://flow.google.com/project/test-123", "selected": True}]
        )

    async def select_page(self, page_id: int) -> None:
        return None

    async def new_page(self, url: str) -> None:
        return None

    async def wait_for(self, text: str, timeout_ms: int = 10000) -> None:
        return None

    async def fill(self, uid: str, value: str) -> None:
        return None

    async def take_snapshot(self) -> str:
        lines = [
            'uid=1_0 RootWebArea "Google Flow" url="https://flow.google.com/project/test-123"',
            '  uid=1_10 textbox "Bạn muốn tạo những gì"',
            '  uid=1_11 button "Thêm thành phần vào ô nhập câu lệnh"',
            '  uid=1_12 button "Bắt đầu"',
            '  uid=1_20 button "Điều kiện kích hoạt cài đặt"',
            '  uid=1_30 button "Bắt đầu tạo"',
        ]
        if self.popover_open:
            lines.append('  uid=2_1 radio "Video" checked')
            lines.append(
                f'  uid=2_2 radio "Khung hình"{" checked" if "Khung hình" in self.checked_mode else ""}'
            )
            lines.append(
                f'  uid=2_3 radio "Thành phần"{" checked" if "Thành phần" in self.checked_mode else ""}'
            )
            lines.append(
                f'  uid=2_4 radio "16:9"{" checked" if "16:9" in self.checked_ratio else ""}'
            )
            lines.append(
                f'  uid=2_5 radio "9:16"{" checked" if "9:16" in self.checked_ratio else ""}'
            )
            lines.append(f'  uid=2_6 button "Chọn nhóm mô hình" value="{self.model_text}"')
            for idx, r in enumerate(self.available_res, start=10):
                chk = " checked" if self.checked_res in r else ""
                lines.append(f'  uid=2_{idx} radio "{r.splitlines()[0]}"{chk}')
            for idx, out_lbl in enumerate(("x1", "x2", "x3", "x4"), start=20):
                chk = " checked" if self.checked_outputs == out_lbl else ""
                lines.append(f'  uid=2_{idx} radio "{out_lbl}"{chk}')
            if self.model_menu_open:
                lines.append('  uid=3_1 menuitem "Omni 1.2 Flash"')
                lines.append('  uid=3_2 menuitem "Veo 3.1 - Fast"')
        return "\n".join(lines)

    async def click(self, uid: str) -> None:
        if uid == "1_20":
            self.popover_open = not self.popover_open
            self.model_menu_open = False
        elif uid == "2_2" and self.allow_mode_change:
            self.checked_mode = "crop_free\nKhung hình"
        elif uid == "2_3" and self.allow_mode_change:
            self.checked_mode = "chrome_extension\nThành phần"
        elif uid == "2_4":
            self.checked_ratio = "crop_16_9\n16:9"
        elif uid == "2_5":
            self.checked_ratio = "crop_9_16\n9:16"
        elif uid == "2_6":
            self.model_menu_open = True
        elif uid == "3_1":
            if self.allow_model_change:
                self.model_text = "Omni 1.2 Flash"
            self.model_menu_open = False
        elif uid == "3_2":
            if self.allow_model_change:
                self.model_text = "Veo 3.1 - Fast"
            self.model_menu_open = False
        elif uid == "2_10" and len(self.available_res) >= 1:
            self.checked_res = self.available_res[0].splitlines()[0]
        elif uid == "2_11" and len(self.available_res) >= 2:
            self.checked_res = self.available_res[1].splitlines()[0]
        elif uid in ("2_20", "2_21", "2_22", "2_23") and self.allow_outputs_change:
            idx = int(uid.split("_")[1]) - 20
            self.checked_outputs = ("x1", "x2", "x3", "x4")[idx]
        elif uid == "1_30":
            self.generate_clicked = True

    async def upload_file(self, uid: str, file_path: Any) -> None:
        self.upload_calls.append(Path(file_path).name)
        if self.upload_fail_attempts > 0:
            self.upload_fail_attempts -= 1
            return  # Simulates silent UI drop where chip did not appear
        self.chip_count += 1

    async def evaluate_script(self, function: str) -> str:
        # 1. Popover state reader
        if "modelText" in function and ".cdk-overlay-container" in function:
            self.popover_read_calls += 1
            if not self.popover_open:
                return json.dumps({"open": False})
            radios = [
                {"role": "radio", "text": "videocam\nVideo", "checked": True},
                {"role": "radio", "text": "crop_free\nKhung hình", "checked": "Khung hình" in self.checked_mode},
                {"role": "radio", "text": "chrome_extension\nThành phần", "checked": "Thành phần" in self.checked_mode},
                {"role": "radio", "text": "crop_16_9\n16:9", "checked": "16:9" in self.checked_ratio},
                {"role": "radio", "text": "crop_9_16\n9:16", "checked": "9:16" in self.checked_ratio},
            ]
            for r in self.available_res:
                radios.append({"role": "radio", "text": r, "checked": self.checked_res in r})
            for o in ("x1", "x2", "x3", "x4"):
                radios.append({"role": "radio", "text": o, "checked": self.checked_outputs == o})
            return json.dumps({"open": True, "radios": radios, "modelText": self.model_text})

        # 2. Per-file chip counter
        if "chipCount" in function and "hasEmptyFirst" in function:
            return json.dumps(
                {
                    "live": True,
                    "chipCount": self.chip_count,
                    "hasEmptyFirst": self.chip_count == 0,
                    "realImgs": self.chip_count + self.fake_avatar_imgs,
                }
            )

        # 3. Picker exact-match reuse
        if "exactStem" in function:
            return "NOT_FOUND"

        # 4. Pre-generate guard probe
        if "ingredientChipCount" in function and "triggerText" in function:
            ar_tok = "crop_9_16" if "9:16" in self.checked_ratio else "crop_16_9"
            trig = f"Video · {self.checked_res} · 8 giây\n{ar_tok}\n{self.checked_outputs}"
            return json.dumps(
                {
                    "hasComposer": True,
                    "emptyChips": ["bắt đầu"] if ("Khung hình" in self.checked_mode and self.chip_count == 0) else [],
                    "ingredientChipCount": self.chip_count,
                    "composerImgCount": self.chip_count + self.fake_avatar_imgs,
                    "triggerText": trig,
                }
            )

        # 5. Clear composer / sync PM / media URLs
        if "querySelectorAll('video" in function or "baseline" in function:
            return "[]"
        return "0"


def _make_dummy_pngs(tmp_path: Path, count: int) -> list[Path]:
    paths: list[Path] = []
    for i in range(1, count + 1):
        p = tmp_path / f"ref_{i:02d}.png"
        p.write_bytes(b"\x89PNG\r\n\x1a\n" + bytes([i]) * 32)
        paths.append(p)
    return paths


# ---------------------------------------------------------------------------
# Case 1: Reference Image Integrity (6 refs, +1 chip retry, hard-block on drop)
# ---------------------------------------------------------------------------


def test_case1_uploads_all_6_refs_without_truncating_to_4_and_retries_dropped_chip(tmp_path: Path) -> None:
    refs = _make_dummy_pngs(tmp_path, 6)
    sim = _SimulatedFlowMcp(upload_fail_attempts=1)  # First upload attempt silently drops -> must retry & succeed
    db = DB(tmp_path / "c1.db")
    db.set_settings(
        {
            "mode": "mcp",
            "video_ref_mode": "auto",
            "outputs_count": 1,
            "flow_selectors": {"veo_audio_model": "Omni 1.2 Flash", "video_resolution": "720p"},
        }
    )
    ctrl = GoogleFlowController(db=db, hub=EventHub(), mcp_client=sim)  # type: ignore[arg-type]

    async def _run() -> None:
        # Run upload directly through controller to verify all 6 images + retry
        await ctrl._upload_refs_to_flow(sim, refs, db.get_settings()["flow_selectors"], first_frame_slot=False)  # type: ignore[arg-type]
        assert sim.chip_count == 6
        assert len(sim.upload_calls) == 7  # 6 files + 1 automatic retry for the dropped file

    asyncio.run(_run())


def test_case1_blocks_generate_when_ref_drops_twice_and_ignores_fake_avatar_imgs(tmp_path: Path) -> None:
    refs = _make_dummy_pngs(tmp_path, 2)
    # 5 upload_fail_attempts -> both initial and retry fail to increment chip_count
    sim = _SimulatedFlowMcp(upload_fail_attempts=5, fake_avatar_imgs=3)
    db = DB(tmp_path / "c1b.db")
    db.set_settings(
        {
            "mode": "mcp",
            "video_ref_mode": "auto",
            "outputs_count": 1,
            "flow_selectors": {"veo_audio_model": "Omni 1.2 Flash", "video_resolution": "720p"},
        }
    )
    ctrl = GoogleFlowController(db=db, hub=EventHub(), mcp_client=sim)  # type: ignore[arg-type]

    async def _run() -> None:
        with pytest.raises(FlowControllerError, match="THIẾU ẢNH THAM CHIẾU"):
            await ctrl.generate_clip("Test prompt", tmp_path / "out.mp4", aspect_ratio="9:16", ref_images=refs)
        assert sim.generate_clicked is False

        # Also confirm Guard rejects when ingredientChipCount < expected even if fake_avatar_imgs=3
        sim.chip_count = 1
        with pytest.raises(FlowControllerError, match="chip ảnh thành phần"):
            await ctrl._verify_pre_generate_guard(
                sim,  # type: ignore[arg-type]
                kind="video",
                require_attachment=True,
                min_attachments=2,
                first_frame_slot=False,
                aspect_ratio="9:16",
                selectors=db.get_settings()["flow_selectors"],
                expected_outputs=1,
                target_mode_kind="ingredients",
            )

    asyncio.run(_run())


# ---------------------------------------------------------------------------
# Case 2: Wrong Model Selected -> Retry 2x then Hard Block (0 credits spent)
# ---------------------------------------------------------------------------


def test_case2_blocks_generate_when_model_mismatches_requested(tmp_path: Path) -> None:
    refs = _make_dummy_pngs(tmp_path, 1)
    sim = _SimulatedFlowMcp(model_text="Veo 2 - Legacy", allow_model_change=False)
    db = DB(tmp_path / "c2.db")
    db.set_settings(
        {
            "mode": "mcp",
            "video_ref_mode": "auto",
            "outputs_count": 1,
            "flow_selectors": {"veo_audio_model": "Omni 1.2 Flash|Omni 1.2", "video_resolution": "720p"},
        }
    )
    ctrl = GoogleFlowController(db=db, hub=EventHub(), mcp_client=sim)  # type: ignore[arg-type]

    async def _run() -> None:
        with pytest.raises(FlowControllerError, match="model="):
            await ctrl.generate_clip("Test prompt", tmp_path / "out.mp4", aspect_ratio="9:16", ref_images=refs)
        assert sim.generate_clicked is False
        assert sim.popover_open is False  # Popover always closed cleanly in finally

    asyncio.run(_run())


# ---------------------------------------------------------------------------
# Case 3: Wrong Outputs Count (x1 vs x2/x4) -> Block mismatch & Allow dynamic x2
# ---------------------------------------------------------------------------


def test_case3_blocks_wrong_outputs_and_allows_dynamic_x2(tmp_path: Path) -> None:
    refs = _make_dummy_pngs(tmp_path, 1)
    sim_stuck = _SimulatedFlowMcp(checked_outputs="x4", allow_outputs_change=False)
    db = DB(tmp_path / "c3.db")
    db.set_settings(
        {
            "mode": "mcp",
            "video_ref_mode": "auto",
            "outputs_count": 1,
            "flow_selectors": {"veo_audio_model": "Omni 1.2 Flash", "video_resolution": "720p"},
        }
    )
    ctrl = GoogleFlowController(db=db, hub=EventHub(), mcp_client=sim_stuck)  # type: ignore[arg-type]

    async def _run() -> None:
        with pytest.raises(FlowControllerError, match="outputs=x1"):
            await ctrl.generate_clip("Test prompt", tmp_path / "out.mp4", aspect_ratio="9:16", ref_images=refs)
        assert sim_stuck.generate_clicked is False

        # Now request outputs_count=2 on working popover -> popover + guard must BOTH pass!
        sim_ok = _SimulatedFlowMcp(checked_outputs="x1", allow_outputs_change=True)
        sim_ok.chip_count = 1
        ctrl_ok = GoogleFlowController(db=db, hub=EventHub(), mcp_client=sim_ok)  # type: ignore[arg-type]
        verified = await ctrl_ok._configure_and_verify_video_popover(
            sim_ok,  # type: ignore[arg-type]
            "1_20",
            db.get_settings()["flow_selectors"],
            target_mode_kind="ingredients",
            target_mode_hint="Ingredients to Video|Thành phần",
            aspect_ratio="9:16",
            expected_outputs=2,
        )
        assert verified["outputs_ok"] is True
        assert sim_ok.checked_outputs == "x2"
        await ctrl_ok._verify_pre_generate_guard(
            sim_ok,  # type: ignore[arg-type]
            kind="video",
            require_attachment=True,
            min_attachments=1,
            first_frame_slot=False,
            aspect_ratio="9:16",
            selectors=db.get_settings()["flow_selectors"],
            expected_outputs=2,
            target_mode_kind="ingredients",
            verified_popover=verified,
        )

    asyncio.run(_run())


# ---------------------------------------------------------------------------
# Case 4: Wrong / Unavailable Resolution (e.g. requesting 1080p on 360p/720p model)
# ---------------------------------------------------------------------------


def test_case4_blocks_unavailable_resolution_instead_of_silently_rendering_720p(tmp_path: Path) -> None:
    refs = _make_dummy_pngs(tmp_path, 1)
    sim = _SimulatedFlowMcp(available_res=("360p\ninfo", "720p"), checked_res="720p")
    db = DB(tmp_path / "c4.db")
    db.set_settings(
        {
            "mode": "mcp",
            "video_ref_mode": "auto",
            "outputs_count": 1,
            "flow_selectors": {"veo_audio_model": "Omni 1.2 Flash", "video_resolution": "1080p"},
        }
    )
    ctrl = GoogleFlowController(db=db, hub=EventHub(), mcp_client=sim)  # type: ignore[arg-type]

    async def _run() -> None:
        with pytest.raises(FlowControllerError, match="resolution=1080p"):
            await ctrl.generate_clip("Test prompt", tmp_path / "out.mp4", aspect_ratio="9:16", ref_images=refs)
        assert sim.generate_clicked is False

    asyncio.run(_run())


# ---------------------------------------------------------------------------
# Case 5: Reference Mode Conflicts & Popover Mode Mismatch
# ---------------------------------------------------------------------------


def test_case5_blocks_mode_mismatch_in_popover_and_preflight_conflicts(tmp_path: Path) -> None:
    refs = _make_dummy_pngs(tmp_path, 2)
    kf = refs[0]
    ref2 = refs[1]

    # 5a. Popover stuck on Khung hình while requesting Ingredients -> hard block
    sim = _SimulatedFlowMcp(checked_mode="crop_free\nKhung hình", allow_mode_change=False)
    db = DB(tmp_path / "c5.db")
    db.set_settings(
        {
            "mode": "mcp",
            "video_ref_mode": "auto",
            "outputs_count": 1,
            "flow_selectors": {"veo_audio_model": "Omni 1.2 Flash", "video_resolution": "720p"},
        }
    )
    ctrl = GoogleFlowController(db=db, hub=EventHub(), mcp_client=sim)  # type: ignore[arg-type]

    async def _run() -> None:
        with pytest.raises(FlowControllerError, match="ref_mode=ingredients"):
            await ctrl.generate_clip("Test prompt", tmp_path / "out.mp4", aspect_ratio="9:16", ref_images=[ref2])
        assert sim.generate_clicked is False

        # 5b. Auto mode with BOTH first_frame and ref_images -> hard block (no silent drop!)
        with pytest.raises(FlowControllerError, match="Xung đột chế độ tham chiếu"):
            await ctrl.generate_clip(
                "Test prompt",
                tmp_path / "out.mp4",
                aspect_ratio="9:16",
                first_frame=kf,
                ref_images=[ref2],
            )

    asyncio.run(_run())

    # 5c. flow_executor.py CLI preflight matrix
    fe = _load_executor_module()
    errs_both = fe.preflight_validate_video_args(
        engine="web",
        ref_mode="auto",
        outputs=1,
        first_frame=str(kf),
        last_frame=None,
        refs=[str(ref2)],
        video_refs=[],
        extend=None,
        prev_interaction_id=None,
        duration=8,
    )
    assert any("Web mode conflict" in e for e in errs_both)

    errs_frames_with_ref = fe.preflight_validate_video_args(
        engine="web",
        ref_mode="frames",
        outputs=1,
        first_frame=str(kf),
        last_frame=None,
        refs=[str(ref2)],
        video_refs=[],
        extend=None,
        prev_interaction_id=None,
        duration=8,
    )
    assert any("--ref-mode frames" in e for e in errs_frames_with_ref)

    errs_ing_with_ff = fe.preflight_validate_video_args(
        engine="web",
        ref_mode="ingredients",
        outputs=1,
        first_frame=str(kf),
        last_frame=None,
        refs=[str(ref2)],
        video_refs=[],
        extend=None,
        prev_interaction_id=None,
        duration=8,
    )
    assert any("--ref-mode ingredients" in e for e in errs_ing_with_ff)

    # 6 refs in auto mode on Web -> 0 errors!
    six_refs = _make_dummy_pngs(tmp_path / "six", 6) if (tmp_path / "six").mkdir(exist_ok=True) or True else []
    errs_six_ok = fe.preflight_validate_video_args(
        engine="web",
        ref_mode="auto",
        outputs=1,
        first_frame=None,
        last_frame=None,
        refs=[str(p) for p in six_refs],
        video_refs=[],
        extend=None,
        prev_interaction_id=None,
        duration=8,
    )
    assert errs_six_ok == []


# ---------------------------------------------------------------------------
# Case 6: Unusual-Activity Immediate Halt & Passive Tile-Menu Video Polling
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "alert_text",
    [
        "Không thành công — Chúng tôi nhận thấy có hoạt động bất thường nào đó. Xin lưu ý rằng các tiện ích trình duyệt sửa đổi trang có thể gây ra vấn đề.",
        "Something went wrong: unusual activity detected (PUBLIC_ERROR_UNUSUAL_ACTIVITY). Browser extensions that modify the page can cause issues.",
    ],
)
def test_unusual_activity_halts_immediately_with_flow_auth_required_error(
    tmp_path: Path,
    alert_text: str,
) -> None:
    db = DB(tmp_path / "unusual_halt.db")
    db.set_settings({"mode": "mcp"})
    ctrl = GoogleFlowController(db=db, hub=EventHub())

    with pytest.raises(FlowAuthRequiredError) as exc_info:
        ctrl.check_auth_or_challenge(snapshot_text=alert_text)

    assert "hoạt động bất thường" in str(exc_info.value).lower()
    assert ctrl._auth_required is True

    # Historical tile text on an existing project gallery snapshot must NOT false-trigger when include_unusual_activity=False
    ctrl.check_auth_or_challenge(
        url="https://flow.google.com/project/abc-123",
        snapshot_text=alert_text,
        include_unusual_activity=False,
    )
    assert ctrl._auth_required is False


def test_video_polling_detects_new_flow_video_tile_and_downloads_via_tile_menu_without_hover_spam(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_home = tmp_path / "fake_home"
    dl_dir = fake_home / "Downloads"
    dl_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: fake_home))

    recorded_sleeps: list[float] = []
    orig_sleep = asyncio.sleep

    async def _fast_sleep(delay: float, *args: Any, **kwargs: Any) -> Any:
        recorded_sleeps.append(float(delay))
        return await orig_sleep(0)

    monkeypatch.setattr(asyncio, "sleep", _fast_sleep)

    valid_mp4 = b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom" + b"V" * 2048

    class _TilePollingMcp:
        def __init__(self) -> None:
            self.snapshot_calls = 0
            self.dom_scripts: list[str] = []
            self.menu_scripts: list[str] = []

        async def take_snapshot(self) -> str:
            return 'uid=1_0 RootWebArea "Flow" url="https://flow.google.com/project/tile-test"'

        async def evaluate_script(self, function: str) -> str:
            if 'role="alert"' in function:
                return "[]"
            if "document.querySelectorAll('video')" in function:
                self.dom_scripts.append(function)
                return "[]"
            if "flow-grid-tile-container, flow-tile-container" in function and "isVideoTile" in function:
                self.snapshot_calls += 1
                if self.snapshot_calls == 1:
                    return json.dumps(
                        {
                            "total": 2,
                            "items": [
                                {
                                    "idx": 0,
                                    "isVideoTile": True,
                                    "mediaSrc": "",
                                    "baseMedia": "",
                                    "hasMoreBtn": False,
                                    "text": "Generating...",
                                    "status": "processing",
                                },
                                {
                                    "idx": 1,
                                    "isVideoTile": True,
                                    "mediaSrc": "https://flow.google.com/asb/old=w512",
                                    "baseMedia": "https://flow.google.com/asb/old",
                                    "hasMoreBtn": True,
                                    "text": "Old",
                                    "status": "ready",
                                },
                            ],
                        }
                    )
                return json.dumps(
                    {
                        "total": 2,
                        "items": [
                            {
                                "idx": 0,
                                "isVideoTile": True,
                                "mediaSrc": "https://flow.google.com/asb/new123=w512",
                                "baseMedia": "https://flow.google.com/asb/new123",
                                "hasMoreBtn": True,
                                "text": "New Rendered Shot",
                                "status": "ready",
                            },
                            {
                                "idx": 1,
                                "isVideoTile": True,
                                "mediaSrc": "https://flow.google.com/asb/old=w512",
                                "baseMedia": "https://flow.google.com/asb/old",
                                "hasMoreBtn": True,
                                "text": "Old",
                                "status": "ready",
                            },
                        ],
                    }
                )
            if "Tuỳ chọn khác" in function and "Tải xuống" in function:
                self.menu_scripts.append(function)
                (dl_dir / "flow_new123.mp4").write_bytes(valid_mp4)
                return '"TRIGGERED"'
            return "0"

    db = DB(tmp_path / "tile_poll.db")
    db.set_settings({"mode": "mcp"})
    ctrl = GoogleFlowController(db=db, hub=EventHub())
    sim = _TilePollingMcp()

    baseline_tiles = {
        "total": 1,
        "items": [
            {
                "idx": 0,
                "isVideoTile": True,
                "mediaSrc": "https://flow.google.com/asb/old=w512",
                "baseMedia": "https://flow.google.com/asb/old",
                "status": "ready",
                "text": "Old",
            }
        ],
    }

    async def _run() -> bytes:
        urls = await ctrl._collect_dom_media_urls(sim, kind="video")  # type: ignore[arg-type]
        assert urls == []
        return await ctrl._poll_new_media_bytes(
            sim,  # type: ignore[arg-type]
            kind="video",
            baseline_urls=[],
            timeout_sec=120.0,
            baseline_tiles=baseline_tiles,
        )

    out_bytes = asyncio.run(_run())
    assert out_bytes == valid_mp4
    assert not (dl_dir / "flow_new123.mp4").exists()
    assert sim.dom_scripts
    assert all("MouseEvent('mouseenter'" not in s for s in sim.dom_scripts)
    assert all("vidBtn.click()" not in s for s in sim.dom_scripts)
    assert sim.menu_scripts and sim.menu_scripts[0].lstrip().startswith("async () =>")
    assert recorded_sleeps[:2] == [3.5, 8.0]


def test_video_polling_fails_fast_when_new_top_tile_shows_failed_card(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    recorded_sleeps: list[float] = []
    orig_sleep = asyncio.sleep

    async def _fast_sleep(delay: float, *args: Any, **kwargs: Any) -> Any:
        recorded_sleeps.append(float(delay))
        return await orig_sleep(0)

    monkeypatch.setattr(asyncio, "sleep", _fast_sleep)

    class _FailedTileMcp:
        async def take_snapshot(self) -> str:
            return 'uid=1_0 RootWebArea "Flow" url="https://flow.google.com/project/tile-fail"'

        async def evaluate_script(self, function: str) -> str:
            if 'role="alert"' in function:
                return "[]"
            if "isVideoTile" in function:
                return json.dumps(
                    {
                        "total": 2,
                        "items": [
                            {
                                "idx": 0,
                                "isVideoTile": False,
                                "mediaSrc": "",
                                "baseMedia": "",
                                "hasMoreBtn": False,
                                "text": "Không thành công — Chúng tôi nhận thấy có hoạt động bất thường nào đó. Xin lưu ý rằng các tiện ích trình duyệt sửa đổi trang có thể gây ra vấn đề.",
                                "status": "failed",
                            }
                        ],
                    }
                )
            return "[]"

    db = DB(tmp_path / "tile_fail.db")
    db.set_settings({"mode": "mcp"})
    ctrl = GoogleFlowController(db=db, hub=EventHub())

    async def _run() -> None:
        with pytest.raises(FlowAuthRequiredError):
            await ctrl._poll_new_media_bytes(
                _FailedTileMcp(),  # type: ignore[arg-type]
                kind="video",
                baseline_urls=[],
                timeout_sec=120.0,
                baseline_tiles={"total": 1, "items": []},
            )

    asyncio.run(_run())
    assert recorded_sleeps == [3.5]
