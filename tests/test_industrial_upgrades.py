"""Phase 3 Industrial QA & E2E verification tests for Flow Film Studio."""

from __future__ import annotations

import asyncio
import base64
import io
import json
import math
import os
import re
import subprocess
import tempfile
import time
import wave
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from PIL import Image
from starlette.testclient import TestClient

import studio.config as cfg
import studio.film_service as film_service_mod
import studio.mcp_devtools as mcp_mod
import studio.series_service as series_service_mod
from studio.db import DB
from studio.dramaturgy import sanitize_shot_for_policy
from studio.events import EventHub
from studio.film_service import FilmStudioService
from studio.google_flow import FlowControllerError, GoogleFlowController
from studio.postprod import _normalize_clip_segment, assemble_film_mp4, compose_bgm_wav, find_ffmpeg
from studio.queue_service import clean_temp_cache
from studio.series_service import SeriesStudioService
from studio.server import create_app
from studio.speech_qc import evaluate_clip_speech_qc


# ---------------------------------------------------------------------------
# Local Media & Studio Helpers
# ---------------------------------------------------------------------------


def _make_harmonic_voiced_mp4(
    ffmpeg_bin: str,
    out_path: Path,
    *,
    f0_hz: float = 135.0,
    duration_sec: float = 2.6,
    amplitude: float = 0.55,
    mute: bool = False,
    stray_hz: float | None = None,
) -> Path:
    """Create a real H.264+AAC clip (mute, stray high-band vocal tone, or voiced harmonic wave)."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    if mute:
        cmd = [
            ffmpeg_bin,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            f"color=c=darkslategray:s=640x360:r=24:d={duration_sec}",
            "-f",
            "lavfi",
            "-i",
            f"anullsrc=r=48000:cl=stereo:d={duration_sec}",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-shortest",
            str(out_path),
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True)
        assert proc.returncode == 0, proc.stderr
        return out_path

    sr = 16000
    n = int(sr * duration_sec)
    t = np.arange(n, dtype=np.float32) / float(sr)
    if stray_hz is not None:
        sig = amplitude * (0.7 * np.sin(2.0 * np.pi * stray_hz * t) + 0.3 * np.sin(2.0 * np.pi * (stray_hz * 1.5) * t))
    else:
        # Glottal-like harmonic series so YIN locks onto exact f0_hz and 24-band voiceprint is rich
        sig = np.zeros(n, dtype=np.float32)
        for k, weight in ((1, 0.55), (2, 0.40), (3, 0.25), (4, 0.15), (5, 0.08)):
            sig += (amplitude * weight) * np.sin(2.0 * np.pi * (f0_hz * k) * t)
        # Mild syllable envelope starting cleanly at 0.05s
        env = np.where((t >= 0.05) & (t <= duration_sec - 0.1), 1.0, 0.05).astype(np.float32)
        sig *= env

    sig = np.clip(sig, -0.95, 0.95)
    pcm16 = (sig * 32767.0).astype("<i2").tobytes()
    wav_tmp = out_path.with_suffix(".tmp.wav")
    with wave.open(str(wav_tmp), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm16)

    cmd = [
        ffmpeg_bin,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        "lavfi",
        "-i",
        f"color=c=teal:s=640x360:r=24:d={duration_sec}",
        "-i",
        str(wav_tmp),
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-ar",
        "44100",
        "-ac",
        "2",
        "-shortest",
        str(out_path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    wav_tmp.unlink(missing_ok=True)
    assert proc.returncode == 0, proc.stderr
    return out_path


def _measure_volumedetect_max_db(ffmpeg_bin: str, media_path: Path) -> float:
    proc = subprocess.run(
        [ffmpeg_bin, "-hide_banner", "-i", str(media_path), "-af", "volumedetect", "-f", "null", "-"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="ignore",
        check=False,
    )
    m = re.search(r"max_volume:\s*(-?[0-9.]+)\s*dB", proc.stderr)
    assert m, f"Missing max_volume in volumedetect output: {proc.stderr[-400:]}"
    return float(m.group(1))


def _make_isolated_studio_context(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[Any, DB, EventHub, GoogleFlowController, FilmStudioService, Path, Path]:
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
    return app, db_inst, hub_inst, flow_inst, film_svc, data_dir, out_dir


# ---------------------------------------------------------------------------
# Upgrade 1: Crop and Save Modal Auto-Confirmation + Offscreen/Proxy Chrome
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("crop_label", ["Crop and Save", "Cắt và lưu"])
def test_crop_and_save_modal_auto_confirmed_and_proxy_offscreen_chrome_flags(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    crop_label: str,
) -> None:
    captured: dict[str, Any] = {}

    class _FakeProc:
        pid = 7777

    monkeypatch.setattr(mcp_mod, "find_chrome_executable", lambda: "C:/FakeChrome/chrome.exe")
    monkeypatch.setattr(
        mcp_mod.subprocess,
        "Popen",
        lambda args, **kwargs: (captured.update({"args": list(args)}) or _FakeProc()),
    )

    mcp_mod.launch_debug_chrome(
        port=9225,
        profile_dir=tmp_path / "chrome_offscreen",
        visible=True,
        proxy_server="http://127.0.0.1:8080",
        offscreen=True,
    )
    argv = captured["args"]
    assert "--remote-debugging-port=9225" in argv
    assert "--proxy-server=http://127.0.0.1:8080" in argv
    assert "--window-position=-32000,-32000" in argv
    assert "--window-size=1366,900" in argv
    assert "--headless=new" not in argv

    ref_img = tmp_path / "hero_ref.png"
    Image.new("RGB", (64, 64), color=(15, 110, 95)).save(ref_img, format="PNG")

    class _CropModalMcpClient:
        def __init__(self) -> None:
            self.is_connected = True
            self.modal_open = False
            self.uploads: list[tuple[str, str]] = []
            self.clicks: list[str] = []

        async def connect(self) -> dict[str, Any]:
            return {"serverInfo": {"name": "fake"}, "tools": []}

        async def close(self) -> None:
            return None

        async def take_snapshot(self) -> str:
            if self.modal_open:
                return (
                    'uid=2_0 dialog "Crop image"\n'
                    f' uid=2_1 button "{crop_label}"\n'
                    ' uid=2_2 button "Cancel"\n'
                )
            return (
                'uid=1_0 RootWebArea "Flow - Google Labs"\n'
                ' uid=1_5 button "Add image"\n'
                ' uid=1_10 textbox "Describe your video"\n'
                ' uid=1_20 button "Generate"\n'
            )

        async def upload_file(self, uid: str, file_path: Path | str) -> None:
            self.uploads.append((uid, str(file_path)))
            self.modal_open = True

        async def click(self, uid: str) -> None:
            self.clicks.append(uid)
            if uid == "2_1":
                self.modal_open = False

    db_inst = DB(tmp_path / f"crop_{crop_label}.db")
    hub_inst = EventHub()
    fake_mcp = _CropModalMcpClient()
    ctrl = GoogleFlowController(db=db_inst, hub=hub_inst, mcp_client=fake_mcp)  # type: ignore[arg-type]

    async def _run() -> None:
        await ctrl._upload_refs_to_flow(fake_mcp, [ref_img], cfg.DEFAULT_FLOW_SELECTORS)  # type: ignore[arg-type]

    asyncio.run(_run())
    assert fake_mcp.uploads == [("1_5", str(ref_img))]
    assert "2_1" in fake_mcp.clicks
    assert "1_20" not in fake_mcp.clicks
    assert fake_mcp.modal_open is False


# ---------------------------------------------------------------------------
# Upgrade 2: Offline speech_qc + Auto-Retake + Stray Burial + Multi-Inst BGM
# ---------------------------------------------------------------------------


def test_speech_qc_mute_gender_f0_stray_speech_and_voiceprint_checks(tmp_path: Path) -> None:
    ff = find_ffmpeg()

    mute_mp4 = _make_harmonic_voiced_mp4(ff, tmp_path / "mute.mp4", mute=True)
    qc_mute = evaluate_clip_speech_qc(
        mute_mp4,
        [{"speaker": "Minh", "text": "Anh đến đón em đây."}],
        expected_gender="male",
        speaker_name="Minh",
        is_mock=False,
        ffmpeg_bin=ff,
    )
    assert qc_mute["passed"] is False
    assert qc_mute["reason"] == "no_speech"
    assert qc_mute["qa_score"] <= 25.0

    female_pitch_mp4 = _make_harmonic_voiced_mp4(ff, tmp_path / "female_260.mp4", f0_hz=260.0)
    qc_mismatch = evaluate_clip_speech_qc(
        female_pitch_mp4,
        [{"speaker": "Minh", "text": "Hôm nay trời mưa to quá."}],
        expected_gender="male",
        speaker_name="Minh",
        is_mock=False,
        ffmpeg_bin=ff,
    )
    assert qc_mismatch["passed"] is False
    assert qc_mismatch["reason"] == "gender_pitch_mismatch"
    assert qc_mismatch["qa_score"] <= 42.0
    assert qc_mismatch["f0_hz"] > 215.0

    quiet_silent = _make_harmonic_voiced_mp4(ff, tmp_path / "quiet_silent.mp4", mute=True)
    qc_ok_silent = evaluate_clip_speech_qc(quiet_silent, [], is_mock=False, ffmpeg_bin=ff)
    assert qc_ok_silent["passed"] is True
    assert qc_ok_silent["stray_speech"] is False
    assert qc_ok_silent["reason"] == "ok_silent"
    assert qc_ok_silent["qa_score"] == 98.0

    stray_mp4 = _make_harmonic_voiced_mp4(ff, tmp_path / "stray_vocal.mp4", amplitude=0.65, stray_hz=920.0)
    qc_stray = evaluate_clip_speech_qc(stray_mp4, [], is_mock=False, ffmpeg_bin=ff)
    assert qc_stray["passed"] is True
    assert qc_stray["stray_speech"] is True
    assert qc_stray["reason"] == "stray_speech"
    assert qc_stray["qa_score"] == 82.0

    male_mp4 = _make_harmonic_voiced_mp4(ff, tmp_path / "male_135.mp4", f0_hz=135.0)
    qc_male = evaluate_clip_speech_qc(
        male_mp4,
        [{"speaker": "Minh", "text": "Chúng ta phải rời khỏi sân ga ngay."}],
        expected_gender="male",
        speaker_name="Minh",
        is_mock=False,
        ffmpeg_bin=ff,
    )
    assert qc_male["passed"] is True
    assert 110.0 <= qc_male["f0_hz"] <= 165.0
    vp = qc_male["voiceprint"]
    assert isinstance(vp, list) and len(vp) == 24
    l2_norm = math.sqrt(sum(x * x for x in vp))
    assert 0.98 <= l2_norm <= 1.02

    # Orthogonal voiceprint drift should trigger voice_drift when is_mock=False
    bad_vp = [0.0] * 24
    bad_vp[-1] = 1.0
    qc_drift = evaluate_clip_speech_qc(
        male_mp4,
        [{"speaker": "Minh", "text": "Chúng ta phải rời khỏi sân ga ngay."}],
        expected_gender="male",
        speaker_name="Minh",
        character_voiceprints={"Minh": bad_vp},
        is_mock=False,
        ffmpeg_bin=ff,
    )
    assert qc_drift["passed"] is False
    assert qc_drift["reason"] == "voice_drift"
    assert qc_drift["voice_sim"] < 0.65


def test_film_stage_clips_auto_retake_records_voiceprints_and_stray_burial_and_bgm(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app, db_inst, hub_inst, flow_inst, film_svc, _data_dir, _out_dir = _make_isolated_studio_context(
        tmp_path, monkeypatch
    )
    ff = find_ffmpeg()

    # Multi-instrument Karplus-Strong / FM Rhodes / Reverb BGM check with ducking
    bgm_wav = tmp_path / "multi_inst_bgm.wav"
    compose_bgm_wav(bgm_wav, duration_sec=6.0, mood="tense", dialogue_windows=[(1.8, 3.6)])
    assert bgm_wav.is_file() and bgm_wav.stat().st_size > 100_000
    with wave.open(str(bgm_wav), "rb") as wf:
        assert wf.getnchannels() == 2
        assert wf.getframerate() == 44100
        raw_frames = wf.readframes(wf.getnframes())
    pcm_bgm = np.frombuffer(raw_frames, dtype=np.int16).astype(np.float32) / 32768.0
    pcm_bgm = pcm_bgm.reshape(-1, 2)
    rms_unducked = float(np.sqrt(np.mean(pcm_bgm[int(0.3 * 44100) : int(1.3 * 44100)] ** 2)))
    rms_ducked = float(np.sqrt(np.mean(pcm_bgm[int(2.1 * 44100) : int(3.3 * 44100)] ** 2)))
    assert rms_ducked < rms_unducked * 0.72

    # Stray-speech burial check on silent beat
    stray_src = _make_harmonic_voiced_mp4(ff, tmp_path / "silent_stray.mp4", amplitude=0.75, stray_hz=1100.0)
    raw_max_db = _measure_volumedetect_max_db(ff, stray_src)
    assert raw_max_db > -12.0
    buried_seg = tmp_path / "buried_seg.mp4"
    _normalize_clip_segment(ff, stray_src, buried_seg, 1280, 720, max_duration_sec=2.4, is_silent_beat=True)
    buried_max_db = _measure_volumedetect_max_db(ff, buried_seg)
    assert buried_max_db < raw_max_db - 18.0

    # Auto-Retake in FilmStudioService._stage_clips: Take 1 mute -> rejected -> Take 2 voiced -> passed
    film = film_svc.create(
        {
            "name": "Kiểm Thử Tự Quay Lại",
            "idea": "Hai người bạn bàn kế hoạch giữa ga tàu.",
            "minutes": 1,
            "speech_qc_enabled": True,
            "max_clip_takes": 3,
            "parallel_workers": 1,
            "cold_open": False,
            "drama_speed": 1.0,
        }
    )
    fid = int(film["id"])

    async def _run_retake() -> dict[str, Any]:
        await film_svc.run_pipeline(fid, step="script")
        shots = db_inst.get_shots(fid)
        assert shots
        # Keep only Shot #1 with dialogue so auto-retake executes fast and deterministically
        s1 = dict(shots[0])
        s1["lines"] = [{"speaker": "Minh", "to": "Linh", "text": "Chúng ta phải lên tàu ngay!"}]
        db_inst.upsert_shots(fid, [s1])

        calls = {"n": 0}

        async def _fake_generate_clip(
            prompt: str,
            out_path: Path,
            aspect_ratio: str = "16:9",
            first_frame: Path | None = None,
            ref_images: list[Path] | None = None,
            duration_sec: int = 8,
        ) -> Path:
            calls["n"] += 1
            if calls["n"] == 1:
                return _make_harmonic_voiced_mp4(ff, Path(out_path), mute=True, duration_sec=2.4)
            return _make_harmonic_voiced_mp4(ff, Path(out_path), f0_hz=135.0, duration_sec=2.4)

        monkeypatch.setattr(flow_inst, "generate_clip", _fake_generate_clip)
        monkeypatch.setattr(film_svc, "_generate_clip", _fake_generate_clip)
        await film_svc.run_pipeline(fid, step="clips", force=True)
        detail = film_svc.get_detail(fid)
        assert detail is not None
        assert calls["n"] == 2
        return detail

    detail_done = asyncio.run(_run_retake())
    shot_done = detail_done["shots"][0]
    assert shot_done["qc"]["passed"] is True
    assert shot_done["qc"]["reason"] in ("ok", "passed")
    assert len(shot_done["qc"]["voiceprint"]) == 24
    assert detail_done["voiceprints"]
    clips_dir = Path(shot_done["clip_path"]).parent
    assert not list(clips_dir.glob("*_take_*.mp4"))
    logs_txt = "\n".join(str(x.get("message", "")) for x in hub_inst.recent_logs(60))
    assert "[QC Auto-Retake]" in logs_txt


def test_batch_regen_ai_rewrite_policy_sanitization_e2e(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app, db_inst, _hub_inst, _flow_inst, _film_svc, _data_dir, _out_dir = _make_isolated_studio_context(
        tmp_path, monkeypatch
    )
    with TestClient(app) as client:
        r_c = client.post(
            "/api/films",
            json={
                "name": "Phim Sửa Né Lỗi",
                "idea": "Điều tra vụ mất tích trong biệt thự cổ.",
                "minutes": 1,
                "speech_qc_enabled": True,
                "max_clip_takes": 1,
                "cold_open": False,
                "drama_speed": 1.0,
            },
        )
        assert r_c.status_code == 200
        fid = r_c.json()["id"]
        assert client.post(f"/api/films/{fid}/run", json={"step": "script", "wait": True}).status_code == 200
        assert client.post(f"/api/films/{fid}/run", json={"step": "frames", "wait": True}).status_code == 200

        shots = client.get(f"/api/films/{fid}").json()["shots"]
        assert shots
        target_sid = int(shots[0]["id"])
        db_inst.update_shot(
            target_sid,
            action="Nhân vật vung con dao đâm chém với máu me khắp sàn phòng tối.",
            error="Content policy rejected",
        )

        # Verify pure sanitizer and HTTP batch-regen endpoint
        r_batch = client.post(
            f"/api/films/{fid}/shots/batch-regen",
            json={"shot_ids": [target_sid], "stage": "clips", "ai_rewrite": True},
        )
        assert r_batch.status_code == 200, r_batch.text
        updated_shot = next(s for s in r_batch.json()["shots"] if int(s["id"]) == target_sid)
        assert updated_shot["error"] == ""
        assert "con dao" not in updated_shot["action"].lower()
        assert "đâm chém" not in updated_shot["action"].lower()
        assert "máu me" not in updated_shot["action"].lower()
        assert Path(updated_shot["clip_path"]).is_file()
        assert updated_shot["qc"]["passed"] is True

        # Direct deterministic sanitizer sanity check
        sanitized = sanitize_shot_for_policy(
            {"shot_num": 1, "scene_num": 1, "action": "Cầm súng bắn thẳng làm vũng máu lan rộng.", "lines": []},
            {"characters": [], "scenes": []},
        )
        assert "vũng máu" not in sanitized["action"].lower()


# ---------------------------------------------------------------------------
# Upgrade 3: Multi-Profile Chrome Pool + Quota Failover + Overnight Queue & Health
# ---------------------------------------------------------------------------


def test_accounts_crud_quota_failover_bulk_queue_and_health_e2e(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app, db_inst, hub_inst, flow_inst, _film_svc, _data_dir, _out_dir = _make_isolated_studio_context(
        tmp_path, monkeypatch
    )

    with TestClient(app) as client:
        # 1. Health & Clean Temp
        r_health = client.get("/api/system/health")
        assert r_health.status_code == 200
        health = r_health.json()
        assert health["ok"] is True
        assert health["free_gb"] > 0.0
        assert health["network_online"] is True

        stale_dir = Path(tempfile.gettempdir()) / f"flow_mock_clip_test_clean_{os.getpid()}"
        stale_dir.mkdir(parents=True, exist_ok=True)
        (stale_dir / "dummy.mp4").write_bytes(b"tempdata")
        r_clean = client.post("/api/system/clean-temp", json={"min_age_sec": 0})
        assert r_clean.status_code == 200
        assert r_clean.json()["ok"] is True
        assert not stale_dir.exists()

        # 2. Accounts CRUD (default protected, create #2, update #2)
        r_accs = client.get("/api/accounts")
        assert r_accs.status_code == 200
        accs0 = r_accs.json()
        assert len(accs0) >= 1 and accs0[0]["id"] == 1
        assert client.delete("/api/accounts/1").status_code == 400

        r_new_acc = client.post(
            "/api/accounts",
            json={
                "name": "Tài khoản dự phòng #2",
                "debug_port": 9223,
                "daily_limit": 100,
                "enabled": True,
                "proxy_server": "http://127.0.0.1:8888",
                "offscreen": True,
            },
        )
        assert r_new_acc.status_code == 200
        acc2_id = int(r_new_acc.json()["id"])
        assert acc2_id == 2
        assert r_new_acc.json()["proxy_server"] == "http://127.0.0.1:8888"

        r_upd_acc = client.put(f"/api/accounts/{acc2_id}", json={"daily_limit": 125})
        assert r_upd_acc.status_code == 200
        assert int(r_upd_acc.json()["daily_limit"]) == 125

        # 3. GET /api/state includes accounts, queue, and health
        r_state = client.get("/api/state")
        assert r_state.status_code == 200
        st_json = r_state.json()
        assert "accounts" in st_json and len(st_json["accounts"]) >= 2
        assert "queue" in st_json and st_json["queue"]["ok"] is True
        assert "health" in st_json and st_json["health"]["ok"] is True

    # 4. Real Hedger Quota Failover across Account #1 -> Account #2 via GoogleFlowController pool
    png_arr = np.random.default_rng(42).integers(0, 255, size=(128, 128, 3), dtype=np.uint8)
    png_buf = io.BytesIO()
    Image.fromarray(png_arr, mode="RGB").save(png_buf, format="PNG")
    big_png_bytes = png_buf.getvalue()
    assert len(big_png_bytes) > 1024
    data_url = "data:image/png;base64," + base64.b64encode(big_png_bytes).decode("ascii")

    class _FakePoolMcp:
        def __init__(self, *, quota_fail: bool) -> None:
            self.is_connected = True
            self.quota_fail = quota_fail
            self.generated = False
            self._custom_command = None

        async def connect(self) -> dict[str, Any]:
            self.is_connected = True
            return {"serverInfo": {"name": "fake-pool"}, "tools": []}

        async def close(self) -> None:
            self.is_connected = False

        async def list_pages(self) -> str:
            return json.dumps([{"pageId": 1, "url": "https://labs.google/fx/tools/flow", "selected": True}])

        async def select_page(self, _pid: int) -> None:
            return None

        async def new_page(self, _url: str) -> None:
            return None

        async def take_snapshot(self) -> str:
            return (
                'uid=1_0 RootWebArea "Flow - Google Labs"\n'
                ' uid=1_10 textbox "Prompt"\n'
                ' uid=1_20 button "Generate"\n'
            )

        async def click(self, uid: str) -> None:
            if uid == "1_20":
                self.generated = True

        async def fill(self, _uid: str, _val: str) -> None:
            return None

        async def upload_file(self, _uid: str, _fp: Any) -> None:
            return None

        async def wait_for(self, _txt: str, timeout_ms: int = 10000) -> None:
            return None

        async def evaluate_script(self, function: str) -> str:
            if self.generated and "role=\"alert\"" in function:
                if self.quota_fail:
                    return json.dumps(["Quota exceeded - daily limit reached"])
                return "[]"
            if "role=\"alert\"" in function:
                return "[]"
            if "img" in function and "querySelectorAll" in function:
                return json.dumps([data_url] if (self.generated and not self.quota_fail) else [])
            if "querySelectorAll" in function:
                return "[]"
            return "0"

    db_inst.set_settings({"mode": "mcp"})
    flow_inst._get_slot(1).mcp = _FakePoolMcp(quota_fail=True)  # type: ignore[assignment]
    flow_inst._get_slot(2).mcp = _FakePoolMcp(quota_fail=False)  # type: ignore[assignment]

    failover_img = tmp_path / "failover_result.png"
    res_path = asyncio.run(flow_inst.generate_image("Failover night cafe", failover_img, aspect_ratio="16:9"))
    assert Path(res_path).is_file() and Path(res_path).read_bytes() == big_png_bytes

    db_inst.set_settings({"mode": "mock"})
    with TestClient(app) as client:
        accs_after = {int(a["id"]): a for a in client.get("/api/accounts").json()}
        assert accs_after[1]["cooldown_remaining_sec"] > 0
        assert accs_after[2]["used_24h"] == 1
        logs_joined = "\n".join(str(x.get("message", "")) for x in hub_inst.recent_logs(60))
        assert "[Hedger Failover]" in logs_joined

        # 5. Bulk Film Creation -> Overnight StudioQueue execution to completed MP4s
        r_bulk = client.post(
            "/api/films/bulk",
            json={
                "ideas": "Chuyến Tàu Đêm | Hai người bạn cũ tình cờ hội ngộ.\nCà Phê Sáng | Bản nhạc cũ gợi lại ký ức.",
                "settings": {
                    "minutes": 1,
                    "aspect_ratio": "16:9",
                    "drama_speed": 1.0,
                    "cold_open": False,
                    "parallel_workers": 2,
                    "speech_qc_enabled": True,
                    "max_clip_takes": 1,
                },
                "auto_start": True,
            },
        )
        assert r_bulk.status_code == 200, r_bulk.text
        bulk_data = r_bulk.json()
        assert bulk_data["ok"] is True
        assert bulk_data["created_count"] == 2
        created_fids = [int(f["id"]) for f in bulk_data["films"]]

        # Wait cleanly via polling GET /api/queue while TestClient portal executes _worker_loop
        deadline = time.monotonic() + 60.0
        q_state: dict[str, Any] = {}
        while time.monotonic() < deadline:
            q_state = client.get("/api/queue").json()
            c = q_state["counts"]
            if not q_state["running"] and c["queued"] == 0 and c["running"] == 0:
                break
            time.sleep(0.25)

        assert q_state["counts"]["completed"] == 2, f"Queue did not complete both items: {q_state}"
        assert q_state["counts"]["error"] == 0

        for fid in created_fids:
            f_detail = client.get(f"/api/films/{fid}").json()
            assert f_detail["status"] == "completed"
            mp4 = Path(f_detail["final_video_path"])
            assert mp4.is_file() and mp4.stat().st_size > 20_000

        r_qclear = client.post("/api/queue/clear")
        assert r_qclear.status_code == 200
        assert r_qclear.json()["removed"] >= 2

        assert client.delete(f"/api/accounts/{acc2_id}").status_code == 200
