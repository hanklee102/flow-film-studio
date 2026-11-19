"""Milestone 4 Tests: Stage 07 Generation Engine, Stage 08 Multimodal QC & Safe Compliance."""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import subprocess
import time
from typing import Any

import numpy as np
from PIL import Image
import pytest

from studio.db import DB
from studio.dependency_graph import verify_artifact_integrity
from studio.events import EventHub
from studio.generation_engine import (
    MODEL_CAPABILITIES,
    GenerationJobRunner,
    ModelCapabilityError,
    compute_idempotency_key,
    validate_clip_metadata,
    validate_model_capability,
)
from studio.google_flow import (
    FlowAuthRequiredError,
    FlowControllerError,
    FlowQuotaLimitError,
    GoogleFlowController,
)
from studio.mcp_devtools import _mark_preferences_clean_exit
from studio.multimodal_qc import (
    DIALOGUE_CRITERIA,
    VISUAL_CRITERIA,
    QCDecisionEngine,
    QCMasterGateError,
    can_include_in_master,
    evaluate_dialogue_qc_v3,
    evaluate_visual_qc_v3,
    filter_clips_for_master,
    grant_qc_override,
)
from studio.postprod import _popen_kwargs, find_ffmpeg
from studio.visual_qc import evaluate_clip_motion_qc


def _make_synthetic_clip(
    ffmpeg_bin: str,
    out_path: Path,
    *,
    duration_sec: float = 2.6,
    width: int = 640,
    height: int = 360,
    kind: str = "dynamic",
    voiced: bool = True,
    f0_hz: float = 140.0,
) -> Path:
    """Create deterministic synthetic MP4 test clips (dynamic, flicker, black, jumpcut, static)."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fps = 24
    total_frames = max(12, int(round(duration_sec * fps)))
    tmp_dir = out_path.parent / f"_synth_{out_path.stem}"
    tmp_dir.mkdir(parents=True, exist_ok=True)

    # 1. Generate video frames with rich gradient/grain texture (>50KB H.264 output for visual_qc)
    rng_tex = np.random.default_rng(7)
    base_tex = rng_tex.integers(0, 32, size=(height, width, 3), dtype=np.uint8)
    for i in range(total_frames):
        arr = base_tex.copy()
        if kind == "black":
            if i < total_frames // 3:
                arr[:, :, 0] += 35
                arr[:, :, 1] += 85
                arr[:, :, 2] += 70
            elif i < (2 * total_frames) // 3:
                arr[:, :] = (0, 0, 0)  # unintentional black span
            else:
                arr[:, :, 0] += 35
                arr[:, :, 1] += 85
                arr[:, :, 2] += 70
        elif kind == "flicker":
            val = 215 if (i // 2) % 2 == 0 else 18
            arr[:, :] = np.clip(arr.astype(np.int16) + val, 0, 255).astype(np.uint8)
            x0 = (i * 22) % max(40, width - 90)
            arr[40 : height - 40, x0 : x0 + 80] = (20, 180, 130)
        elif kind == "jumpcut":
            if i == total_frames // 2:
                # Severe sudden deformation / mid-clip glitch frame
                rng = np.random.default_rng(999)
                arr = rng.integers(0, 255, size=(height, width, 3), dtype=np.uint8)
            else:
                arr[:, :, 0] += 18
                arr[:, :, 1] += 50
                arr[:, :, 2] += 42
                x0 = 20 + int((width - 140) * (i / max(1, total_frames - 1)))
                arr[50 : height - 50, x0 : x0 + 110] = (45, 205, 165)
        elif kind == "static":
            arr[:, :, 0] += 22
            arr[:, :, 1] += 65
            arr[:, :, 2] += 55
            arr[80:220, 200:360] = (200, 170, 90)
        else:
            # Clean smooth dynamic motion across textured frame
            shift = int((i * 14) % width)
            arr = np.roll(base_tex, shift, axis=1)
            arr[:, :, 0] += 18
            arr[:, :, 1] += 55
            arr[:, :, 2] += 46
            cx = int(20 + (width - 180) * (i / max(1, total_frames - 1)))
            arr[40 : height - 40, cx : cx + 150] = (35, 205, 155)
            cy = int(30 + (height - 120) * (i / max(1, total_frames - 1)))
            arr[cy : cy + 80, max(0, width - cx - 120) : max(80, width - cx)] = (230, 175, 45)
        Image.fromarray(arr, mode="RGB").save(tmp_dir / f"f_{i:04d}.png", format="PNG")

    # 2. Generate matching WAV audio
    sr = 16000
    n_samples = int(round(duration_sec * sr))
    t = np.arange(n_samples, dtype=np.float32) / float(sr)
    if voiced:
        syll = np.clip(np.sin(2.0 * np.pi * 4.0 * t) * 0.65 + 0.35, 0.0, 1.0)
        gate = ((t >= 0.25) & (t <= max(0.5, duration_sec - 0.25))).astype(np.float32)
        sig = 0.28 * syll * gate * (
            0.6 * np.sin(2.0 * np.pi * f0_hz * t)
            + 0.3 * np.sin(2.0 * np.pi * 2.0 * f0_hz * t)
            + 0.1 * np.sin(2.0 * np.pi * 3.0 * f0_hz * t)
        )
    else:
        sig = np.zeros(n_samples, dtype=np.float32)

    import wave

    wav_path = tmp_dir / "audio.wav"
    pcm16 = np.clip(sig * 32767.0, -32768, 32767).astype(np.int16)
    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm16.tobytes())

    cmd = [
        ffmpeg_bin,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-framerate",
        str(fps),
        "-i",
        str(tmp_dir / "f_%04d.png"),
        "-i",
        str(wav_path),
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
    proc = subprocess.run(cmd, check=False, **_popen_kwargs())
    assert proc.returncode == 0 and out_path.is_file() and out_path.stat().st_size > 1000
    return out_path


# ---------------------------------------------------------------------------
# 1. Model Capability Registry & Pre-Submission Enforcement
# ---------------------------------------------------------------------------


def test_model_capability_registry_and_validation_enforcement(tmp_path: Path) -> None:
    for required in ("veo_3_1", "omni_1_2_flash", "imagen_3", "mock_veo"):
        assert required in MODEL_CAPABILITIES
        cap = MODEL_CAPABILITIES[required]
        for field in (
            "supported_durations_sec",
            "max_duration_sec",
            "min_duration_sec",
            "max_refs",
            "supports_native_audio",
            "supports_first_last_frame",
            "supports_ingredients",
        ):
            assert field in cap

    # Valid cases
    assert validate_model_capability("veo_3_1", target_type="clip", duration_sec=8, ref_count=3).model_id == "veo_3_1"
    assert validate_model_capability("omni_1_2_flash", target_type="clip", duration_sec=12, ref_count=6, use_ingredients=True).model_id == "omni_1_2_flash"
    assert validate_model_capability("imagen_3", target_type="image", duration_sec=None, ref_count=4).model_id == "imagen_3"

    # Mismatches
    with pytest.raises(ModelCapabilityError, match="discrete durations"):
        validate_model_capability("veo_3_1", target_type="clip", duration_sec=5)
    with pytest.raises(ModelCapabilityError, match="supports durations"):
        validate_model_capability("veo_3_1", target_type="clip", duration_sec=12)
    with pytest.raises(ModelCapabilityError, match="at most 3"):
        validate_model_capability("veo_3_1", target_type="clip", duration_sec=8, ref_count=4)
    with pytest.raises(ModelCapabilityError, match="at most 6"):
        validate_model_capability("omni_1_2_flash", target_type="clip", duration_sec=10, ref_count=7)
    with pytest.raises(ModelCapabilityError, match="does not support video"):
        validate_model_capability("imagen_3", target_type="clip", duration_sec=4)
    with pytest.raises(ModelCapabilityError, match="native synchronized dialogue audio"):
        validate_model_capability("imagen_3", target_type="image", require_native_audio=True)
    with pytest.raises(ModelCapabilityError, match="first/last frame"):
        validate_model_capability("imagen_3", target_type="image", has_first_frame=True)
    with pytest.raises(ModelCapabilityError, match="Unknown model"):
        validate_model_capability("nonexistent_model_v9", target_type="clip", duration_sec=8)

    # GenerationJobRunner MUST reject capability mismatch BEFORE touching controller or DB
    db = DB(tmp_path / "cap_guard.db")
    film = db.create_film("Cap Test")

    class _NeverCalledFlow:
        called = False

        async def generate_clip(self, *args: Any, **kwargs: Any) -> Path:
            self.called = True
            raise AssertionError("Controller must not be called on capability error")

    flow = _NeverCalledFlow()
    runner = GenerationJobRunner(db, flow)

    with pytest.raises(ModelCapabilityError):
        asyncio.run(
            runner.run_job(
                film_id=film["id"],
                model_name="veo_3_1",
                prompt_text="Test 12s on 8s-max model",
                out_path=tmp_path / "nope.mp4",
                duration_sec=12,
            )
        )
    assert flow.called is False
    assert db.list_generation_jobs(film_id=film["id"]) == []


# ---------------------------------------------------------------------------
# 2. Idempotent Job Deduplication, Provenance, Verification & Exponential Backoff
# ---------------------------------------------------------------------------


def test_idempotent_job_deduplication_provenance_and_manifest(tmp_path: Path) -> None:
    db = DB(tmp_path / "idem.db")
    db.set_settings({"mode": "mock"})
    film = db.create_film("Idempotency Film")
    shots = db.upsert_shots(film["id"], [{"idx": 0, "scene_num": 1, "action": "Walk"}])
    shot_id = int(shots[0]["id"])

    ref_img = tmp_path / "ref_char.png"
    Image.new("RGB", (128, 128), color=(30, 120, 90)).save(ref_img, format="PNG")

    flow = GoogleFlowController(db=db, hub=EventHub())
    call_count = {"n": 0}
    orig_generate_clip = flow.generate_clip

    async def _wrapped_generate_clip(*args: Any, **kwargs: Any) -> Path:
        call_count["n"] += 1
        assert kwargs.get("allow_quota_rotation") is False
        return await orig_generate_clip(*args, **kwargs)

    flow.generate_clip = _wrapped_generate_clip  # type: ignore[method-assign]

    runner = GenerationJobRunner(db, flow, max_attempts=3, base_backoff_sec=0.1)
    out_mp4 = tmp_path / "shot_01.mp4"

    res1 = asyncio.run(
        runner.run_job(
            film_id=film["id"],
            shot_id=shot_id,
            model_name="mock_veo",
            prompt_text="Minh steps into rain, female voice? No, male voice speaks",
            prompt_version=2,
            out_path=out_mp4,
            aspect_ratio="16:9",
            duration_sec=3,
            ref_images=[ref_img],
            require_native_audio=True,
        )
    )
    assert res1["ok"] is True
    assert res1["status"] == "COMPLETED"
    assert res1["deduplicated"] is False
    assert call_count["n"] == 1
    assert out_mp4.is_file()
    assert res1["probe"]["valid"] is True
    assert res1["probe"]["has_video"] is True
    assert res1["probe"]["has_audio"] is True

    # Artifact manifest SHA-256 integrity verified
    art_uid = res1["artifact"]["unique_id"]
    integrity = verify_artifact_integrity(db, art_uid)
    assert integrity["ok"] is True
    assert res1["artifact"]["generation_settings"]["prompt_version"] == 2
    assert res1["artifact"]["generation_settings"]["ref_hashes"]["refs"][0]["sha256"]

    # Second run with identical parameters -> deduplicated, 0 new jobs/attempts/controller calls
    res2 = asyncio.run(
        runner.run_job(
            film_id=film["id"],
            shot_id=shot_id,
            model_name="mock_veo",
            prompt_text="Minh steps into rain, female voice? No, male voice speaks",
            prompt_version=2,
            out_path=out_mp4,
            aspect_ratio="16:9",
            duration_sec=3,
            ref_images=[ref_img],
            require_native_audio=True,
        )
    )
    assert res2["ok"] is True
    assert res2["deduplicated"] is True
    assert res2["job"]["id"] == res1["job"]["id"]
    assert call_count["n"] == 1
    assert len(db.list_generation_jobs(film_id=film["id"])) == 1
    assert len(db.list_generation_attempts(res1["job"]["id"])) == 1

    # Different prompt_version produces distinct idempotency key
    k_v2 = compute_idempotency_key(film_id=film["id"], shot_id=shot_id, model_name="mock_veo", prompt_text="x", prompt_version=2)
    k_v3 = compute_idempotency_key(film_id=film["id"], shot_id=shot_id, model_name="mock_veo", prompt_text="x", prompt_version=3)
    assert k_v2 != k_v3


def test_exponential_backoff_retry_recovers_and_exhaustion_moves_to_needs_review(tmp_path: Path) -> None:
    ff = find_ffmpeg()
    db = DB(tmp_path / "retry.db")
    film = db.create_film("Retry Film")
    shots = db.upsert_shots(film["id"], [{"idx": 0, "scene_num": 1, "action": "Run"}])
    shot_id = int(shots[0]["id"])

    # Case A: Transient corrupt HTML payload -> Timeout -> Valid MP4 on attempt 3
    sleep_delays_a: list[float] = []

    class _FlakyRecoverFlow:
        def __init__(self) -> None:
            self.attempts = 0
            self.rotation_flags: list[Any] = []

        async def generate_clip(
            self,
            prompt: str,
            out_path: Path,
            aspect_ratio: str = "16:9",
            ref_images: list[Path] | None = None,
            duration_sec: int = 8,
            allow_quota_rotation: bool = True,
        ) -> Path:
            self.attempts += 1
            self.rotation_flags.append(allow_quota_rotation)
            if self.attempts == 1:
                Path(out_path).write_bytes(b"<html>502 Bad Gateway</html>")
                return Path(out_path)
            if self.attempts == 2:
                raise asyncio.TimeoutError("simulated timeout")
            return _make_synthetic_clip(ff, Path(out_path), duration_sec=2.4)

    flaky_flow = _FlakyRecoverFlow()
    runner_a = GenerationJobRunner(
        db,
        flaky_flow,
        max_attempts=3,
        base_backoff_sec=0.5,
        max_backoff_sec=4.0,
        sleep_fn=sleep_delays_a.append,
    )
    res_a = asyncio.run(
        runner_a.run_job(
            film_id=film["id"],
            shot_id=shot_id,
            model_name="mock_veo",
            prompt_text="Recover on 3rd attempt",
            out_path=tmp_path / "recovered.mp4",
            duration_sec=3,
        )
    )
    assert res_a["ok"] is True
    assert res_a["status"] == "COMPLETED"
    assert flaky_flow.attempts == 3
    assert flaky_flow.rotation_flags == [False, False, False]
    assert sleep_delays_a == [0.5, 1.0]
    assert [a["status"] for a in res_a["attempts"]] == ["FAILED", "FAILED", "COMPLETED"]
    assert res_a["attempts"][0]["error_code"] == "DOWNLOAD_VERIFICATION_FAILED"
    assert res_a["attempts"][1]["error_code"] == "TIMEOUT"

    # Case B: All 3 attempts fail -> moves to NEEDS_REVIEW (error preserved, never dropped)
    sleep_delays_b: list[float] = []

    class _AlwaysFailsFlow:
        async def generate_clip(
            self,
            prompt: str,
            out_path: Path,
            aspect_ratio: str = "16:9",
            ref_images: list[Path] | None = None,
            duration_sec: int = 8,
            allow_quota_rotation: bool = True,
        ) -> Path:
            raise FlowControllerError("Transient rendering node error 503")

    runner_b = GenerationJobRunner(
        db,
        _AlwaysFailsFlow(),
        max_attempts=3,
        base_backoff_sec=0.25,
        max_backoff_sec=2.0,
        sleep_fn=sleep_delays_b.append,
    )
    out_fail = tmp_path / "exhausted.mp4"
    res_b = asyncio.run(
        runner_b.run_job(
            film_id=film["id"],
            shot_id=shot_id,
            model_name="mock_veo",
            prompt_text="Exhausted retries",
            out_path=out_fail,
            duration_sec=3,
        )
    )
    assert res_b["ok"] is False
    assert res_b["status"] == "NEEDS_REVIEW"
    assert sleep_delays_b == [0.25, 0.5]
    assert len(res_b["attempts"]) == 3
    assert "503" in res_b["error_message"]
    assert db.get_generation_job(res_b["job"]["id"])["status"] == "NEEDS_REVIEW"  # type: ignore[index]
    assert db.get_stage_state(film["id"], "stage_07_video_gen")["status"] == "NEEDS_REVIEW"  # type: ignore[index]
    assert db.get_shot(shot_id)["status"] == "needs_review"  # type: ignore[index]


# ---------------------------------------------------------------------------
# 3. Safe Compliance: No Quota Rotation (allow_quota_rotation=False), Auth Halt, Clean Exit No-Op
# ---------------------------------------------------------------------------


def test_allow_quota_rotation_false_and_auth_halt_mark_blocked(tmp_path: Path) -> None:
    db = DB(tmp_path / "compliance.db")
    db.set_settings({"mode": "mcp"})
    # Add a healthy second account that MUST NEVER be used when allow_quota_rotation=False
    acc2 = db.create_account({"name": "Backup #2", "debug_port": 9223, "enabled": True, "daily_limit": 100})
    film = db.create_film("Compliance Film")
    shots = db.upsert_shots(film["id"], [{"idx": 0, "scene_num": 1, "action": "Talk"}])
    shot_id = int(shots[0]["id"])

    class _QuotaOrAuthMcp:
        def __init__(self, *, mode: str) -> None:
            self.is_connected = True
            self.mode = mode  # "quota" | "auth" | "healthy"
            self.generated = False
            self.call_count = 0
            self._custom_command = None

        async def connect(self) -> dict[str, Any]:
            self.is_connected = True
            return {"serverInfo": {"name": "fake"}, "tools": []}

        async def close(self) -> None:
            self.is_connected = False

        async def list_pages(self) -> str:
            if self.mode == "auth":
                return json.dumps([{"pageId": 1, "url": "https://accounts.google.com/v3/signin", "selected": True}])
            return json.dumps([{"pageId": 1, "url": "https://labs.google/fx/tools/flow", "selected": True}])

        async def select_page(self, _pid: int) -> None:
            return None

        async def new_page(self, _url: str) -> None:
            return None

        async def take_snapshot(self) -> str:
            self.call_count += 1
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
            if self.generated and "role=\"alert\"" in function and self.mode == "quota":
                return json.dumps(["Quota exceeded - daily limit reached"])
            if "role=\"alert\"" in function or "querySelectorAll" in function:
                return "[]"
            return "0"

    # A. Quota error with allow_quota_rotation=False halts immediately with FlowQuotaLimitError and never touches acc2
    ctrl = GoogleFlowController(db=db, hub=EventHub())
    slot1_mcp = _QuotaOrAuthMcp(mode="quota")
    slot2_mcp = _QuotaOrAuthMcp(mode="healthy")
    ctrl._get_slot(1).mcp = slot1_mcp  # type: ignore[assignment]
    ctrl._get_slot(acc2["id"]).mcp = slot2_mcp  # type: ignore[assignment]

    sleep_calls: list[float] = []
    runner = GenerationJobRunner(db, ctrl, max_attempts=3, base_backoff_sec=0.5, sleep_fn=sleep_calls.append)
    res_quota = asyncio.run(
        runner.run_job(
            film_id=film["id"],
            shot_id=shot_id,
            model_name="omni_1_2_flash",
            prompt_text="Quota check shot",
            out_path=tmp_path / "quota_blocked.mp4",
            duration_sec=5,
        )
    )
    assert res_quota["ok"] is False
    assert res_quota["status"] == "BLOCKED"
    assert res_quota["halted"] is True
    assert res_quota["error_code"] == "QUOTA_LIMIT"
    assert len(res_quota["attempts"]) == 1  # zero retries on quota halt
    assert sleep_calls == []
    assert slot2_mcp.call_count == 0  # Account #2 NEVER touched!
    assert db.get_account(acc2["id"])["used_24h"] == 0  # type: ignore[index]
    assert db.get_stage_state(film["id"], "stage_07_video_gen")["status"] == "BLOCKED"  # type: ignore[index]

    # Direct controller call with allow_quota_rotation=False also raises FlowQuotaLimitError immediately
    with pytest.raises(FlowQuotaLimitError):
        asyncio.run(
            ctrl.generate_clip(
                "Second quota check",
                tmp_path / "quota_direct.mp4",
                allow_quota_rotation=False,
            )
        )
    assert slot2_mcp.call_count == 0

    # B. Auth / CAPTCHA wall always halts immediately and marks job/stage BLOCKED
    film2 = db.create_film("Auth Film")
    ctrl_auth = GoogleFlowController(db=db, hub=EventHub())
    ctrl_auth._get_slot(1).mcp = _QuotaOrAuthMcp(mode="auth")  # type: ignore[assignment]
    ctrl_auth._get_slot(acc2["id"]).mcp = slot2_mcp  # type: ignore[assignment]
    runner_auth = GenerationJobRunner(db, ctrl_auth, max_attempts=3, sleep_fn=sleep_calls.append)
    res_auth = asyncio.run(
        runner_auth.run_job(
            film_id=film2["id"],
            model_name="omni_1_2_flash",
            prompt_text="Auth gated shot",
            out_path=tmp_path / "auth_blocked.mp4",
            duration_sec=5,
        )
    )
    assert res_auth["status"] == "BLOCKED"
    assert res_auth["halted"] is True
    assert res_auth["error_code"] == "AUTH_REQUIRED"
    assert len(res_auth["attempts"]) == 1
    assert slot2_mcp.call_count == 0
    assert db.get_stage_state(film2["id"], "stage_07_video_gen")["status"] == "BLOCKED"  # type: ignore[index]


def test_mark_preferences_clean_exit_skips_clean_and_locked_profiles(tmp_path: Path) -> None:
    # 1. Fresh uninitialized profile -> creates Preferences cleanly
    fresh_prof = tmp_path / "fresh_profile"
    assert _mark_preferences_clean_exit(fresh_prof) is True
    prefs = json.loads((fresh_prof / "Default" / "Preferences").read_text(encoding="utf-8"))
    assert prefs["profile"]["exit_type"] == "Normal"
    assert prefs["profile"]["exited_cleanly"] is True
    assert prefs["exited_cleanly"] is True

    # 2. Already clean profile with extra custom formatting/keys -> skipped without rewriting!
    clean_prof = tmp_path / "clean_profile"
    (clean_prof / "Default").mkdir(parents=True)
    clean_prefs_file = clean_prof / "Default" / "Preferences"
    original_text = json.dumps(
        {
            "custom_keep": "exact_formatting",
            "exited_cleanly": True,
            "profile": {"exit_type": "Normal", "exited_cleanly": True, "name": "Person 1"},
        },
        indent=4,
    )
    clean_prefs_file.write_text(original_text, encoding="utf-8")
    fixed_time = time.time() - 120.0
    os.utime(clean_prefs_file, (fixed_time, fixed_time))
    before_mtime = clean_prefs_file.stat().st_mtime_ns

    assert _mark_preferences_clean_exit(clean_prof) is False
    assert clean_prefs_file.read_text(encoding="utf-8") == original_text
    assert clean_prefs_file.stat().st_mtime_ns == before_mtime

    # 3. Live locked profile (Chrome lockfile present) with Crashed status -> skipped!
    locked_prof = tmp_path / "locked_profile"
    (locked_prof / "Default").mkdir(parents=True)
    locked_prefs = locked_prof / "Default" / "Preferences"
    crashed_json = json.dumps({"exited_cleanly": False, "profile": {"exit_type": "Crashed"}})
    locked_prefs.write_text(crashed_json, encoding="utf-8")
    (locked_prof / "lockfile").write_text("1234", encoding="utf-8")

    assert _mark_preferences_clean_exit(locked_prof) is False
    assert locked_prefs.read_text(encoding="utf-8") == crashed_json

    # 4. Crashed profile WITHOUT lockfile -> repaired to Normal cleanly
    (locked_prof / "lockfile").unlink()
    assert _mark_preferences_clean_exit(locked_prof) is True
    repaired = json.loads(locked_prefs.read_text(encoding="utf-8"))
    assert repaired["profile"]["exit_type"] == "Normal"
    assert repaired["profile"]["exited_cleanly"] is True
    assert repaired["exited_cleanly"] is True


# ---------------------------------------------------------------------------
# 4. Stage 08 Layered Multimodal QC + Master Gate & Override Exception
# ---------------------------------------------------------------------------


def test_visual_qc_v3_preserves_motion_signal_and_catches_flicker_black_jumpcut_aspect(tmp_path: Path) -> None:
    ff = find_ffmpeg()

    clean_mp4 = _make_synthetic_clip(ff, tmp_path / "clean.mp4", kind="dynamic", duration_sec=2.5)
    flicker_mp4 = _make_synthetic_clip(ff, tmp_path / "flicker.mp4", kind="flicker", duration_sec=2.5)
    black_mp4 = _make_synthetic_clip(ff, tmp_path / "black.mp4", kind="black", duration_sec=2.5)
    jump_mp4 = _make_synthetic_clip(ff, tmp_path / "jumpcut.mp4", kind="jumpcut", duration_sec=2.5)
    portrait_mp4 = _make_synthetic_clip(ff, tmp_path / "portrait.mp4", kind="dynamic", width=360, height=640, duration_sec=2.5)

    # Clean clip: measurable technical checks pass, semantic checks transparently listed in unverified_checks
    vis_clean = evaluate_visual_qc_v3(
        clean_mp4,
        expected_duration_sec=2.5,
        expected_aspect_ratio="16:9",
        expected_action="Character walks forward",
        ffmpeg_bin=ff,
    )
    assert vis_clean["technical_passed"] is True
    assert vis_clean["motion_signal"]["passed"] is True
    assert vis_clean["checks"]["temporal_flicker"]["status"] == "pass"
    assert vis_clean["checks"]["black_frames"]["status"] == "pass"
    assert vis_clean["checks"]["unwanted_deformation"]["status"] == "pass"
    for sem in ("character_identity", "facial_stability", "costume_consistency", "object_consistency", "scene_continuity", "shot_composition"):
        assert sem in vis_clean["unverified_checks"]
        assert vis_clean["checks"][sem]["status"] == "unverified"

    # Flicker clip: legacy motion QC ALONE thinks it's fine (high pixel delta), but V3 catches temporal_flicker!
    legacy_flicker = evaluate_clip_motion_qc(flicker_mp4, ffmpeg_bin=ff)
    assert legacy_flicker["passed"] is True
    vis_flicker = evaluate_visual_qc_v3(flicker_mp4, expected_duration_sec=2.5, expected_aspect_ratio="16:9", ffmpeg_bin=ff)
    assert vis_flicker["technical_passed"] is False
    assert vis_flicker["checks"]["temporal_flicker"]["status"] == "fail"
    assert any("temporal_flicker" in r for r in vis_flicker["objective_failures"])

    # Black frame defect caught
    vis_black = evaluate_visual_qc_v3(black_mp4, expected_duration_sec=2.5, ffmpeg_bin=ff)
    assert vis_black["technical_passed"] is False
    assert vis_black["checks"]["black_frames"]["status"] == "fail"

    # Inter-frame deformation / jump cut spike caught
    vis_jump = evaluate_visual_qc_v3(jump_mp4, expected_duration_sec=2.5, ffmpeg_bin=ff)
    assert vis_jump["technical_passed"] is False
    assert vis_jump["checks"]["unwanted_deformation"]["status"] == "fail"

    # Aspect ratio mismatch caught
    vis_ratio = evaluate_visual_qc_v3(portrait_mp4, expected_duration_sec=2.5, expected_aspect_ratio="16:9", ffmpeg_bin=ff)
    assert vis_ratio["technical_passed"] is False
    assert vis_ratio["checks"]["resolution_aspect_match"]["status"] == "fail"


def test_dialogue_qc_v3_all_criteria_and_unverified_checks_reporting(tmp_path: Path) -> None:
    ff = find_ffmpeg()
    spoken_mp4 = _make_synthetic_clip(ff, tmp_path / "spoken_male.mp4", kind="dynamic", voiced=True, f0_hz=135.0)
    mute_mp4 = _make_synthetic_clip(ff, tmp_path / "mute_clip.mp4", kind="dynamic", voiced=False)
    lines = [{"speaker": "Minh", "to": "Linh", "text": "Chúng ta phải đi ngay bây giờ."}]

    # Acoustic-only mode (ASR & lip-sync unavailable) MUST explicitly report unverified_checks
    dlg = evaluate_dialogue_qc_v3(
        spoken_mp4,
        lines,
        expected_gender="male",
        speaker_name="Minh",
        asr_mode="acoustic",
        expected_duration_sec=2.6,
        ffmpeg_bin=ff,
    )
    assert set(DIALOGUE_CRITERIA).issubset(set(dlg["checks"].keys()))
    assert dlg["technical_passed"] is True
    assert dlg["checks"]["missing_dialogue"]["status"] == "pass"
    assert dlg["checks"]["speaker_identity"]["status"] == "pass"
    assert "wrong_dialogue" in dlg["unverified_checks"]
    assert "pronunciation" in dlg["unverified_checks"]
    assert "lip_synchronization" in dlg["unverified_checks"]
    assert "voice_consistency" in dlg["unverified_checks"]
    assert "faster_whisper" in dlg["unverified_details"]["wrong_dialogue"].lower()

    # Mute clip on spoken shot -> missing_dialogue FAIL
    dlg_mute = evaluate_dialogue_qc_v3(
        mute_mp4,
        lines,
        expected_gender="male",
        speaker_name="Minh",
        asr_mode="acoustic",
        ffmpeg_bin=ff,
    )
    assert dlg_mute["technical_passed"] is False
    assert dlg_mute["checks"]["missing_dialogue"]["status"] == "fail"

    # Full verified PASS when VLM + ASR + LipSync verifiers + reference voiceprint are provided
    vp = list(dlg["speech_qc"]["voiceprint"])
    dlg_full = evaluate_dialogue_qc_v3(
        spoken_mp4,
        lines,
        expected_gender="male",
        speaker_name="Minh",
        character_voiceprints={"Minh": vp},
        asr_mode="faster_whisper",
        asr_transcriber=lambda _p: ("Chúng ta phải đi ngay bây giờ", True),
        lip_sync_verifier=lambda _p, **_kw: {"passed": True, "reason": "Mouth cadence synced"},
        ffmpeg_bin=ff,
    )
    assert dlg_full["technical_passed"] is True
    assert dlg_full["unverified_checks"] == []
    assert dlg_full["checks"]["wrong_dialogue"]["status"] == "pass"
    assert dlg_full["checks"]["lip_synchronization"]["status"] == "pass"
    assert dlg_full["checks"]["voice_consistency"]["status"] == "pass"


def test_qc_decision_engine_persists_reports_blocks_fail_clips_and_allows_exception_override(
    tmp_path: Path,
) -> None:
    ff = find_ffmpeg()
    db = DB(tmp_path / "qc_gate.db")
    film = db.create_film("QC Master Gate Film")
    fid = int(film["id"])
    shots = db.upsert_shots(
        fid,
        [
            {"idx": 0, "scene_num": 1, "action": "Walk", "lines": [{"speaker": "Minh", "text": "Đi thôi em."}]},
            {"idx": 1, "scene_num": 1, "action": "Flicker defect", "lines": []},
            {"idx": 2, "scene_num": 1, "action": "Retry exhausted", "lines": [{"speaker": "Minh", "text": "Alo?"}]},
        ],
    )
    shot_ok_id = int(shots[0]["id"])
    shot_fail_id = int(shots[1]["id"])
    shot_exhaust_id = int(shots[2]["id"])

    clean_mp4 = _make_synthetic_clip(ff, tmp_path / "ok.mp4", kind="dynamic", voiced=True, f0_hz=135.0)
    flicker_mp4 = _make_synthetic_clip(ff, tmp_path / "bad_flicker.mp4", kind="flicker", voiced=False)
    mute_mp4 = _make_synthetic_clip(ff, tmp_path / "bad_mute.mp4", kind="dynamic", voiced=False)

    engine = QCDecisionEngine(db)

    # 1. All-verified PASS verdict
    vis_pass = evaluate_visual_qc_v3(
        clean_mp4,
        expected_duration_sec=2.6,
        expected_aspect_ratio="16:9",
        vlm_inspector=lambda **_kw: {
            k: {"passed": True, "reason": "Verified OK"}
            for k in VISUAL_CRITERIA
        },
        ffmpeg_bin=ff,
    )
    dlg_pass = evaluate_dialogue_qc_v3(
        clean_mp4,
        [{"speaker": "Minh", "text": "Đi thôi em."}],
        expected_gender="male",
        speaker_name="Minh",
        character_voiceprints={"Minh": evaluate_dialogue_qc_v3(clean_mp4, [{"speaker": "Minh", "text": "Đi thôi em."}], ffmpeg_bin=ff)["speech_qc"]["voiceprint"]},
        asr_mode="faster_whisper",
        asr_transcriber=lambda _p: ("Đi thôi em", True),
        lip_sync_verifier=lambda _p, **_kw: {"passed": True, "reason": "Synced"},
        ffmpeg_bin=ff,
    )
    dec_pass = engine.decide(vis_pass, dlg_pass)
    assert dec_pass["verdict"] == "PASS"
    assert dec_pass["technical_passed"] is True
    assert dec_pass["blocked_from_master"] is False

    # Persist WARN on shot 0 (offline without VLM/ASR)
    rec_warn = engine.evaluate_and_record(
        film_id=fid,
        shot_id=shot_ok_id,
        clip_path=clean_mp4,
        expected_lines=[{"speaker": "Minh", "text": "Đi thôi em."}],
        expected_gender="male",
        speaker_name="Minh",
        expected_duration_sec=2.6,
        expected_aspect_ratio="16:9",
        ffmpeg_bin=ff,
    )
    assert rec_warn["verdict"] == "WARN"
    assert rec_warn["technical_passed"] is True
    assert "lip_synchronization" in rec_warn["unverified_checks"]
    assert rec_warn["report"] is not None

    # 2. FAIL verdict on flicker defect -> persisted to qc_reports & HARD-BLOCKED from master
    rec_fail = engine.evaluate_and_record(
        film_id=fid,
        shot_id=shot_fail_id,
        clip_path=flicker_mp4,
        expected_lines=[],
        expected_duration_sec=2.6,
        ffmpeg_bin=ff,
    )
    assert rec_fail["verdict"] == "FAIL"
    assert rec_fail["technical_passed"] is False
    assert any("temporal_flicker" in r for r in rec_fail["failure_reasons"])
    assert db.list_qc_reports(fid, shot_id=shot_fail_id)[0]["verdict"] == "FAIL"

    # 3. Retry-exhausted failure -> NEEDS_REVIEW (errors preserved, NOT dropped!) & blocked from master
    rec_exhaust = engine.evaluate_and_record(
        film_id=fid,
        shot_id=shot_exhaust_id,
        clip_path=mute_mp4,
        expected_lines=[{"speaker": "Minh", "text": "Alo?"}],
        expected_gender="male",
        speaker_name="Minh",
        retries_exhausted=True,
        ffmpeg_bin=ff,
    )
    assert rec_exhaust["verdict"] == "NEEDS_REVIEW"
    assert rec_exhaust["technical_passed"] is False
    assert any("missing_dialogue" in r for r in rec_exhaust["failure_reasons"])
    assert "retry_exhausted_escalated_to_needs_review" in rec_exhaust["failure_reasons"]

    # Master assembly hard-blocks FAIL & failed NEEDS_REVIEW shots
    gate_fail = can_include_in_master(db, fid, shot_fail_id)
    assert gate_fail["allowed"] is False
    with pytest.raises(QCMasterGateError, match="blocked by Stage 08 QC gate"):
        filter_clips_for_master(db, fid, [shots[0], shots[1]], raise_on_blocked=True)

    # Automated/system actor or empty reason cannot grant override
    with pytest.raises(ValueError, match="non-system human actor"):
        grant_qc_override(db, fid, shot_fail_id, actor="system", reason="Auto bypass")
    with pytest.raises(ValueError, match="non-empty reason"):
        grant_qc_override(db, fid, shot_fail_id, actor="director", reason="")

    # Explicit human approval_records exception unlocks master inclusion for shot_fail_id
    override_rec = grant_qc_override(
        db,
        fid,
        shot_fail_id,
        actor="director",
        reason="Intentional strobe effect for flashback sequence",
        report_id=rec_fail["report"]["id"],
    )
    assert override_rec["decision"] == "EXCEPTION_OVERRIDE"

    gate_after = can_include_in_master(db, fid, shot_fail_id)
    assert gate_after["allowed"] is True
    assert gate_after["overridden"] is True

    filtered = filter_clips_for_master(db, fid, [shots[0], shots[1]], raise_on_blocked=True)
    assert filtered["ok"] is True
    assert len(filtered["allowed_shots"]) == 2
    assert len(filtered["overridden_shots"]) == 1
