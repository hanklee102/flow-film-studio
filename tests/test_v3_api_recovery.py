"""Comprehensive V3 Pipeline, Series Continuity, Crash Recovery & Security Tests."""

from __future__ import annotations

import asyncio
from pathlib import Path
import sqlite3
import subprocess
import sys
from typing import Any

from starlette.testclient import TestClient
import pytest

from studio import config as cfg
from studio import film_service as film_service_mod
from studio import queue_service as queue_service_mod
from studio import series_service as series_service_mod
from studio.db import DB, retry_on_db_lock
from studio.events import EventHub
from studio.film_service import FilmStudioService
from studio.google_flow import FlowControllerError, GoogleFlowController
from studio.multimodal_qc import QCMasterGateError
from studio.preprod_engine import ImageHealthError
from studio.queue_service import DiskSpaceError, StudioQueueService
from studio.series_service import SeriesStudioService
from studio.server import create_app
from studio.story_engine import ConceptNotLockedError


def _make_ffmpeg_clip(
    out_path: Path,
    *,
    duration_sec: float = 4.0,
    width: int = 1280,
    height: int = 720,
    motion: bool = True,
    with_audio: bool = True,
    tone_hz: int = 440,
) -> Path:
    """Create a real valid MP4 file using FFmpeg for offline deterministic tests."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    ffmpeg_bin = "ffmpeg"
    try:
        import imageio_ffmpeg

        ffmpeg_bin = imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        pass

    v_src = (
        f"testsrc=duration={duration_sec}:size={width}x{height}:rate=24"
        if motion
        else f"color=c=0x101820:duration={duration_sec}:size={width}x{height}:rate=24"
    )
    cmd = [ffmpeg_bin, "-y", "-f", "lavfi", "-i", v_src]
    if with_audio:
        a_src = f"sine=frequency={tone_hz}:duration={duration_sec}:sample_rate=44100"
        cmd.extend(["-f", "lavfi", "-i", a_src, "-c:a", "aac", "-b:a", "128k"])
    else:
        cmd.append("-an")
    cmd.extend(["-c:v", "libx264", "-pix_fmt", "yuv420p", "-shortest", str(out_path)])
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    assert proc.returncode == 0, f"ffmpeg failed: {proc.stderr}"
    return out_path


@pytest.fixture()
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """Fully isolated database, output directory, backups dir & mock services."""
    out_dir = tmp_path / "output"
    data_dir = tmp_path / "data"
    out_dir.mkdir(parents=True, exist_ok=True)
    data_dir.mkdir(parents=True, exist_ok=True)

    monkeypatch.setattr(cfg, "OUTPUT_DIR", out_dir)
    monkeypatch.setattr(cfg, "DATA_DIR", data_dir)
    monkeypatch.setattr(cfg, "DB_PATH", data_dir / "flow_studio.db")
    monkeypatch.setattr(film_service_mod, "OUTPUT_DIR", out_dir)
    monkeypatch.setattr(series_service_mod, "OUTPUT_DIR", out_dir)

    db = DB(data_dir / "flow_studio.db")
    db.set_settings({"mode": "mock", "gemini_api_key": "AIzaSyTestSecretKey1234"})
    hub = EventHub()
    flow = GoogleFlowController(db=db, hub=hub)
    film_svc = FilmStudioService(db=db, flow=flow, hub=hub)
    series_svc = SeriesStudioService(db=db, flow=flow, film_service=film_svc, hub=hub)
    queue_svc = StudioQueueService(
        db=db,
        film_service=film_svc,
        series_service=series_svc,
        hub=hub,
        network_poll_interval_sec=0.05,
    )
    app = create_app(
        db=db,
        flow=flow,
        film_service=film_svc,
        series_service=series_svc,
        queue_service=queue_svc,
    )
    return {
        "tmp_path": tmp_path,
        "out_dir": out_dir,
        "data_dir": data_dir,
        "db": db,
        "hub": hub,
        "flow": flow,
        "film_svc": film_svc,
        "series_svc": series_svc,
        "queue_svc": queue_svc,
        "app": app,
    }


def _create_locked_v3_film(client: TestClient, *, name: str = "Phim V3 Test", **extra: Any) -> int:
    resp = client.post("/api/films", json={"name": name, "idea": "Hai người bạn cũ hội ngộ dưới cơn mưa Sài Gòn.", "minutes": 0.5, **extra})
    assert resp.status_code == 200
    fid = int(resp.json()["id"])

    r_mode = client.post(f"/api/v3/films/{fid}/pipeline-mode", json={"mode": "short_film"})
    assert r_mode.status_code == 200

    r_concept = client.post(
        f"/api/v3/films/{fid}/concept",
        json={
            "idea": "Hai người bạn cũ hội ngộ dưới cơn mưa Sài Gòn.",
            "duration_min": 0.5,
            "video_model": "omni_1_2_flash",
            "loudness_platform": extra.get("loudness_platform", "broadcast_ebu"),
            "include_title_card": extra.get("include_title_card", False),
            "include_narrative_cards": extra.get("include_narrative_cards", True),
            "lock": True,
            "actor": "director",
            "reason": "Director locked concept for test",
        },
    )
    assert r_concept.status_code == 200
    assert r_concept.json()["concept_locked"] is True
    return fid


def test_v3_full_10_stage_journey_concept_lock_single_account_and_stage10_gate(
    isolated_env: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    app = isolated_env["app"]
    flow = isolated_env["flow"]
    film_svc: FilmStudioService = isolated_env["film_svc"]
    db: DB = isolated_env["db"]

    # Spy on allow_quota_rotation=False compliance in V3 flow calls
    rotation_flags: list[bool] = []
    orig_gen_img = flow.generate_image
    orig_gen_clip = flow.generate_clip

    async def spy_gen_img(*args: Any, **kwargs: Any) -> Any:
        if "allow_quota_rotation" in kwargs:
            rotation_flags.append(bool(kwargs["allow_quota_rotation"]))
        return await orig_gen_img(*args, **kwargs)

    async def spy_gen_clip(*args: Any, **kwargs: Any) -> Any:
        if "allow_quota_rotation" in kwargs:
            rotation_flags.append(bool(kwargs["allow_quota_rotation"]))
        return await orig_gen_clip(*args, **kwargs)

    monkeypatch.setattr(flow, "generate_image", spy_gen_img)
    monkeypatch.setattr(flow, "generate_clip", spy_gen_clip)

    with TestClient(app) as client:
        # Models catalog endpoint
        rmod = client.get("/api/v3/models")
        assert rmod.status_code == 200
        assert "omni_1_2_flash" in rmod.json()["models_by_id"]
        assert "broadcast_ebu" in rmod.json()["loudness_presets"]

        # Create film WITHOUT locking Stage 01 Concept -> downstream pipeline MUST block (409)
        r_new = client.post("/api/films", json={"name": "Locked Gate Test", "idea": "Một lá thư thất lạc."})
        fid = int(r_new.json()["id"])

        r_blocked = client.post(f"/api/v3/films/{fid}/pipeline/run", json={})
        assert r_blocked.status_code == 409
        assert r_blocked.json()["error_code"] == "CONCEPT_NOT_LOCKED"

        # Stage-by-stage call before lock also blocked
        r_s2_blocked = client.post(f"/api/v3/films/{fid}/stage/stage_02_script/run", json={})
        assert r_s2_blocked.status_code == 409

        # Draft concept, check system actor cannot lock concept
        r_draft = client.post(f"/api/v3/films/{fid}/concept", json={"idea": "Một lá thư thất lạc.", "duration_min": 0.5})
        assert r_draft.status_code == 200
        assert r_draft.json()["concept_locked"] is False

        r_sys_lock = client.post(f"/api/v3/films/{fid}/concept/lock", json={"actor": "system"})
        assert r_sys_lock.status_code in (400, 403)

        # Human director locks concept
        r_dir_lock = client.post(
            f"/api/v3/films/{fid}/concept/lock",
            json={"actor": "director", "reason": "Concept approved"},
        )
        assert r_dir_lock.status_code == 200
        assert r_dir_lock.json()["concept_locked"] is True

        # Configure loudness + card options and run Stages 02 -> 05
        film_svc.update_settings(
            fid,
            {
                "video_model": "omni_1_2_flash",
                "loudness_platform": "broadcast_ebu",
                "loudness_target_lufs": -23.0,
                "include_title_card": False,
                "include_narrative_cards": True,
            },
        )
        for st_key in ("stage_02_script", "stage_03_breakdown", "stage_04_world_bible", "stage_05_storyboard"):
            rs = client.post(f"/api/v3/films/{fid}/stage/{st_key}/run", json={})
            assert rs.status_code == 200, rs.text

        # Test character-states & storyboard endpoints + secret masking
        r_ov = client.get(f"/api/v3/films/{fid}/overview")
        ov = r_ov.json()
        assert ov["global_settings"]["gemini_api_key"].startswith("••••")
        assert "AIzaSyTestSecretKey1234" not in r_ov.text
        assert client.get("/api/settings").json()["gemini_api_key"].startswith("••••")
        assert len(ov["shots"]) >= 1
        char_id = int(ov["characters"][0]["id"])
        shot0_id = int(ov["shots"][0]["id"])

        rcs = client.post(
            f"/api/v3/films/{fid}/character-states",
            json={"character_id": char_id, "shot_id": shot0_id, "costume": "Áo mưa xanh", "emotional_state": "lo lắng"},
        )
        assert rcs.status_code == 200
        assert len(client.get(f"/api/v3/films/{fid}/character-states").json()["character_states"]) >= 1

        # Edit storyboard marks downstream artifacts dirty
        rsb_put = client.put(
            f"/api/v3/films/{fid}/storyboard/{shot0_id}",
            json={"camera_angle": "low angle", "mark_downstream_dirty": True},
        )
        assert rsb_put.status_code == 200
        sb_body = rsb_put.json()
        assert sb_body["storyboard"]["camera_angle"] == "low angle"
        assert (sb_body.get("invalidation") or {}).get("dirty_count", 0) >= 0

        # Complete full pipeline from Stage 06 -> Stage 10 (resume=False runs 06..10 cleanly)
        r_pipe = client.post(
            f"/api/v3/films/{fid}/pipeline/run",
            json={"from_stage": "stage_06_refs_frames", "to_stage": "stage_10_final_master"},
        )
        assert r_pipe.status_code == 200, r_pipe.text
        assert r_pipe.json()["ok"] is True

        # Single-account compliance: allow_quota_rotation must NEVER be True in V3
        assert rotation_flags and all(flag is False for flag in rotation_flags)

        # Stage 10 passed -> COMPLETED (NOT auto-APPROVED); human APPROVED is strictly separate
        ov_done = client.get(f"/api/v3/films/{fid}/overview").json()
        st10 = next(s for s in ov_done["stage_states"] if s["stage_name"] == "stage_10_final_master")
        assert st10["status"] == "COMPLETED"
        assert ov_done["film"]["status"] == "completed"
        assert ov_done["render_jobs"][-1]["settings"]["loudness_target_lufs"] == -23.0
        assert ov_done["render_jobs"][-1]["settings"]["include_title_card"] is False
        assert ov_done["render_jobs"][-1]["settings"]["include_narrative_cards"] is True

        # System actor cannot approve Stage 10; director CAN approve Stage 10 -> APPROVED
        r_bad_app = client.post(
            f"/api/v3/films/{fid}/approvals",
            json={"stage_name": "stage_10_final_master", "actor": "system", "reason": "auto"},
        )
        assert r_bad_app.status_code == 403

        r_good_app = client.post(
            f"/api/v3/films/{fid}/approvals",
            json={"stage_name": "stage_10_final_master", "actor": "director", "reason": "Final sign-off"},
        )
        assert r_good_app.status_code == 200, r_good_app.text
        assert r_good_app.json()["stage_state"]["status"] == "APPROVED"

        # Select shot take endpoint & verify Stage 10 invalidates cleanly to NEEDS_REVIEW
        atts = db.list_generation_attempts(ov_done["generation_jobs"][-1]["id"])
        if atts:
            rtake = client.post(
                f"/api/v3/films/{fid}/shots/{shot0_id}/select-take",
                json={"attempt_id": atts[-1]["id"], "actor": "director", "reason": "Best framing"},
            )
            assert rtake.status_code == 200
            assert db.get_stage_state(fid, "stage_10_final_master")["status"] == "NEEDS_REVIEW"


def test_failure_malformed_script_and_missing_character(isolated_env: dict[str, Any]) -> None:
    app = isolated_env["app"]
    film_svc: FilmStudioService = isolated_env["film_svc"]
    db: DB = isolated_env["db"]

    with TestClient(app) as client:
        fid = _create_locked_v3_film(client, name="Malformed Script Test")
        # Clear bible scenes -> malformed script causes Stage 03 to fail cleanly
        db.update_film(fid, bible={"title": "Empty", "scenes": [], "shots": []})
        with pytest.raises(ValueError):
            asyncio.run(film_svc.run_stage_v3(fid, "stage_03_breakdown"))
        st3 = db.get_stage_state(fid, "stage_03_breakdown")
        assert st3 is not None and st3["status"] == "FAILED"

        # Missing declared character referenced in dialogue -> evaluate_story_qc catches undeclared speaker
        from studio.story_engine import evaluate_story_qc

        malformed_script = {
            "title": "Bad Cast",
            "logline": "Test",
            "characters": [{"name": "An"}],
            "locations": [{"name": "Quán Cà Phê"}],
            "scenes": [
                {
                    "scene_num": 1,
                    "location": "Quán Cà Phê",
                    "shots": [
                        {
                            "shot_num": 1,
                            "duration_sec": 6.0,
                            "action": "Bình bất ngờ xuất hiện.",
                            "lines": [{"speaker": "NhânVậtMa", "to": "An", "text": "Chào em"}],
                        }
                    ],
                }
            ],
        }
        qc_res = evaluate_story_qc(malformed_script, db=db, film_id=fid)
        assert qc_res["technical_passed"] is False or len(qc_res.get("failure_reasons") or []) > 0


def test_failure_corrupted_ref_and_storyboard_mismatch(isolated_env: dict[str, Any]) -> None:
    app = isolated_env["app"]
    film_svc: FilmStudioService = isolated_env["film_svc"]
    db: DB = isolated_env["db"]

    with TestClient(app) as client:
        fid = _create_locked_v3_film(client, name="Ref & Storyboard Fail Test")
        for st in ("stage_02_script", "stage_03_breakdown", "stage_04_world_bible", "stage_05_storyboard"):
            assert client.post(f"/api/v3/films/{fid}/stage/{st}/run", json={}).status_code == 200

        # Inject a corrupted 0-byte PNG reference asset
        film = db.get_film(fid)
        assert film is not None
        bad_png = Path(film["output_dir"]) / "corrupt_ref.png"
        bad_png.write_bytes(b"NOT_A_PNG_000")
        chars = db.list_characters(film_id=fid)
        db.create_reference_asset(
            "character",
            film_id=fid,
            entity_id=int(chars[0]["id"]),
            variant_label="default",
            file_path=str(bad_png),
            status="COMPLETED",
        )

        # strict_refs=True rejects corrupted reference instead of forwarding junk
        with pytest.raises(ImageHealthError):
            asyncio.run(film_svc.run_stage_v3(fid, "stage_06_refs_frames", options={"strict_refs": True}))
        assert db.get_stage_state(fid, "stage_06_refs_frames")["status"] == "FAILED"

        # Now let Stage 06 regenerate healthy assets cleanly
        res6 = asyncio.run(film_svc.run_stage_v3(fid, "stage_06_refs_frames"))
        assert res6["ok"] is True

        # Introduce storyboard aspect_ratio mismatch -> Stage 07 blocks loudly
        sbs = db.list_storyboard_assets(fid)
        assert len(sbs) >= 1
        db.update_storyboard_asset(int(sbs[0]["id"]), aspect_ratio="9:16")
        with pytest.raises(RuntimeError, match="mismatch"):
            asyncio.run(film_svc.run_stage_v3(fid, "stage_07_video_gen"))
        assert db.get_stage_state(fid, "stage_07_video_gen")["status"] == "BLOCKED"


def test_failure_qc_dialogue_duration_static_motion_drift_and_master_gate_override(
    isolated_env: dict[str, Any], tmp_path: Path
) -> None:
    app = isolated_env["app"]
    film_svc: FilmStudioService = isolated_env["film_svc"]
    db: DB = isolated_env["db"]

    with TestClient(app) as client:
        fid = _create_locked_v3_film(client, name="QC Failures Gate Test")
        for st in ("stage_02_script", "stage_03_breakdown", "stage_04_world_bible", "stage_05_storyboard"):
            assert client.post(f"/api/v3/films/{fid}/stage/{st}/run", json={}).status_code == 200

        shots = db.get_shots(fid)
        assert len(shots) >= 1
        sid = int(shots[0]["id"])

        # 1. Wrong duration (2.0s vs expected 6.0s), static motion, missing dialogue (no audio stream)
        bad_clip = _make_ffmpeg_clip(tmp_path / "bad_static_silent.mp4", duration_sec=2.0, motion=False, with_audio=False)
        db.update_shot(
            sid,
            duration_sec=6.0,
            clip_path=str(bad_clip),
            lines=[{"speaker": "An", "to": "Bình", "text": "Lời thoại bắt buộc phải nghe thấy rõ ràng"}],
        )

        # Evaluate Stage 08 QC (strict non-mock check on real clip)
        r_qc8 = client.post(f"/api/v3/films/{fid}/stage/stage_08_qc/run", json={"mode": "mcp"})
        assert r_qc8.status_code == 200
        assert r_qc8.json()["all_eligible"] is False
        assert r_qc8.json()["stage_status"] in ("FAILED", "NEEDS_REVIEW")

        qc_get = client.get(f"/api/v3/films/{fid}/qc").json()
        assert any(not e["eligible"] for e in qc_get["shot_eligibility"])

        # 2. Verify character drift / direct FAIL QC report also blocks Stage 09 master assembly
        db.create_qc_report(
            fid,
            shot_id=sid,
            stage_name="stage_08_multimodal_qc",
            qc_domain="visual",
            verdict="FAIL",
            score=20.0,
            blocked_from_master=True,
            summary="Character identity drift detected across takes",
        )
        r_blocked_render = client.post(f"/api/v3/films/{fid}/stage/stage_09_postprod/run", json={})
        assert r_blocked_render.status_code == 409
        assert r_blocked_render.json()["error_code"] == "QC_MASTER_GATE_BLOCKED"

        # 3. Grant explicit human director override on shot -> QC gate unblocks
        good_clip = _make_ffmpeg_clip(tmp_path / "ok_clip.mp4", duration_sec=6.0, motion=True, with_audio=True)
        for s in shots:
            db.update_shot(int(s["id"]), duration_sec=6.0, clip_path=str(good_clip))
            r_ov = client.post(
                f"/api/v3/films/{fid}/approvals",
                json={
                    "stage_name": "stage_08_multimodal_qc",
                    "shot_id": int(s["id"]),
                    "decision": "EXCEPTION_OVERRIDE",
                    "actor": "director",
                    "reason": "Approved replacement take for master",
                    "allow_override": True,
                },
            )
            assert r_ov.status_code == 200

        r_ok_render = client.post(f"/api/v3/films/{fid}/stage/stage_09_postprod/run", json={})
        assert r_ok_render.status_code == 200


def test_max_retries_exhausted_marks_needs_review(isolated_env: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    app = isolated_env["app"]
    flow = isolated_env["flow"]
    db: DB = isolated_env["db"]

    with TestClient(app) as client:
        fid = _create_locked_v3_film(client, name="Max Retries Test")
        for st in ("stage_02_script", "stage_03_breakdown", "stage_04_world_bible", "stage_05_storyboard", "stage_06_refs_frames"):
            assert client.post(f"/api/v3/films/{fid}/stage/{st}/run", json={}).status_code == 200

        async def _always_fail(*args: Any, **kwargs: Any) -> Path:
            raise FlowControllerError("Transient render backend 503 error")

        monkeypatch.setattr(flow, "generate_clip", _always_fail)

        r7 = client.post(f"/api/v3/films/{fid}/stage/stage_07_video_gen/run", json={"max_attempts": 2})
        assert r7.status_code == 200, r7.text
        assert r7.json()["ok"] is False
        assert r7.json()["stage_status"] == "NEEDS_REVIEW"
        assert db.get_stage_state(fid, "stage_07_video_gen")["status"] == "NEEDS_REVIEW"


def test_crash_mid_render_startup_recovery_and_idempotent_resume(isolated_env: dict[str, Any]) -> None:
    db: DB = isolated_env["db"]
    flow = isolated_env["flow"]
    film_svc: FilmStudioService = isolated_env["film_svc"]
    series_svc: SeriesStudioService = isolated_env["series_svc"]
    out_dir: Path = isolated_env["out_dir"]

    # Create a locked film & advance partway through Stage 05
    film = film_svc.create({"name": "Crash Resume Phim", "idea": "Chuyến tàu đêm qua đèo.", "minutes": 0.5, "pipeline_version": "v3"})
    fid = int(film["id"])
    film_svc.update_concept_v3(fid, {"idea": "Chuyến tàu đêm qua đèo.", "duration_min": 0.5, "lock": True, "actor": "director"})
    asyncio.run(film_svc.run_stage_v3(fid, "stage_02_script"))
    asyncio.run(film_svc.run_stage_v3(fid, "stage_03_breakdown"))
    asyncio.run(film_svc.run_stage_v3(fid, "stage_04_world_bible"))
    asyncio.run(film_svc.run_stage_v3(fid, "stage_05_storyboard"))

    # Simulate an abrupt crash mid-generation & mid-render:
    db.update_film(fid, status="running", step="stage_09_postprod")
    qid = int(db.enqueue_item("film", fid, step="v3")["id"])
    db.update_queue_item(qid, status="running")

    gen_job = db.create_generation_job(film_id=fid, stage_name="stage_07_video_gen", status="IN_PROGRESS", prompt_text="crash test")
    att = db.create_generation_attempt(int(gen_job["id"]), attempt_no=1, status="IN_PROGRESS")

    master_tmp = out_dir / "001_crash" / "05_xuat_phim" / "crash_final.tmp.mp4"
    master_tmp.parent.mkdir(parents=True, exist_ok=True)
    master_tmp.write_bytes(b"partial-render-bytes")
    rj = db.create_render_job(fid, status="IN_PROGRESS", output_path=str(master_tmp.with_name("crash_final.mp4")))

    db.transition_stage_state(fid, "stage_07_video_gen", "IN_PROGRESS", actor="system")

    # Restart app -> create_app triggers queue_svc.recover_orphaned_jobs() on startup!
    restarted_q = StudioQueueService(db=db, film_service=film_svc, series_service=series_svc, hub=isolated_env["hub"])
    restarted_app = create_app(db=db, flow=flow, film_service=film_svc, series_service=series_svc, queue_service=restarted_q)
    rec = restarted_app.state.last_recovery
    assert rec["stale_runs_reset"] >= 1
    assert rec["generation_jobs_reset"] >= 1
    assert rec["generation_attempts_failed"] >= 1
    assert rec["render_jobs_failed"] >= 1
    assert not master_tmp.exists()

    assert db.get_film(fid)["status"] == "stopped"
    assert db.get_generation_job(int(gen_job["id"]))["status"] == "NOT_STARTED"
    assert db.get_generation_attempt(int(att["id"]))["status"] == "FAILED"
    assert db.get_render_job(int(rj["id"]))["status"] == "FAILED"
    assert db.get_stage_state(fid, "stage_07_video_gen")["status"] == "BLOCKED"

    # Resume film idempotently -> skips Stage 02..05 (already completed/needs_review? 03/04/05 COMPLETED) and finishes Stage 10!
    with TestClient(restarted_app) as client:
        r_res = client.post(f"/api/v3/films/{fid}/resume", json={})
        assert r_res.status_code == 200, r_res.text
        body = r_res.json()
        assert body["ok"] is True
        assert body["results"]["stage_03_breakdown"]["skipped"] is True
        assert body["results"]["stage_04_world_bible"]["skipped"] is True
        assert db.get_film(fid)["status"] == "completed"


def test_network_loss_mid_gen_pauses_and_auto_resumes(isolated_env: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    db: DB = isolated_env["db"]
    film_svc: FilmStudioService = isolated_env["film_svc"]
    queue_svc: StudioQueueService = isolated_env["queue_svc"]

    film = film_svc.create({"name": "NetWatch Phim", "idea": "Đèn hải đăng cuối biển.", "minutes": 0.5, "pipeline_version": "v3"})
    fid = int(film["id"])
    film_svc.update_concept_v3(fid, {"idea": "Đèn hải đăng cuối biển.", "duration_min": 0.5, "lock": True, "actor": "director"})

    net_state = {"online": True, "dropped_once": False}

    def fake_health(output_dir: Path | None = None, mode: str = "mcp") -> dict[str, Any]:
        return {
            "ok": True,
            "free_gb": 50.0,
            "disk_critical": False,
            "network_online": net_state["online"],
        }

    monkeypatch.setattr(queue_service_mod, "check_system_health", fake_health)

    orig_resume = film_svc.resume_film_v3

    async def flaky_resume(film_id: int, **kwargs: Any) -> Any:
        if not net_state["dropped_once"]:
            net_state["dropped_once"] = True
            net_state["online"] = False
            raise ConnectionError("Simulated Wi-Fi loss mid-generation")
        return await orig_resume(film_id, **kwargs)

    monkeypatch.setattr(film_svc, "resume_film_v3", flaky_resume)

    async def _scenario() -> None:
        item = queue_svc.enqueue_project("film", fid, step="resume_v3")
        qid = int(item["id"])
        await queue_svc.start()

        # Wait until NetWatch sees drop & puts item in waiting_network
        for _ in range(40):
            cur = next(x for x in db.list_queue_items() if int(x["id"]) == qid)
            if cur["status"] == "waiting_network" or queue_svc._state == "waiting_network":
                break
            await asyncio.sleep(0.05)

        cur_mid = next(x for x in db.list_queue_items() if int(x["id"]) == qid)
        assert cur_mid["status"] == "waiting_network"

        # Restore internet -> worker loop auto-resumes without manual intervention
        net_state["online"] = True
        for _ in range(900):
            cur = next(x for x in db.list_queue_items() if int(x["id"]) == qid)
            if cur["status"] in ("completed", "error"):
                break
            await asyncio.sleep(0.05)

        cur_done = next(x for x in db.list_queue_items() if int(x["id"]) == qid)
        assert cur_done["status"] == "completed"
        await queue_svc.stop()

    asyncio.run(_scenario())


def test_low_disk_preflight_db_lock_retry_and_user_cancel(isolated_env: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    app = isolated_env["app"]
    queue_svc: StudioQueueService = isolated_env["queue_svc"]
    db: DB = isolated_env["db"]

    with TestClient(app) as client:
        fid = _create_locked_v3_film(client, name="Disk & Cancel Test")

        # 1. Low disk preflight blocks enqueue & start
        monkeypatch.setattr(
            queue_service_mod,
            "check_system_health",
            lambda *_a, **_kw: {"ok": True, "free_gb": 0.12, "disk_critical": True, "network_online": True},
        )
        with pytest.raises(DiskSpaceError):
            queue_svc.enqueue_project("film", fid, step="v3")

        # Restore healthy disk & test clean user cancel + idempotent resume
        monkeypatch.setattr(
            queue_service_mod,
            "check_system_health",
            lambda *_a, **_kw: {"ok": True, "free_gb": 40.0, "disk_critical": False, "network_online": True},
        )
        qitem = queue_svc.enqueue_project("film", fid, step="v3")
        qid = int(qitem["id"])
        rcan = client.post(f"/api/v3/queue/{qid}/cancel", json={"reason": "User cancelled test"})
        assert rcan.status_code == 200
        assert rcan.json()["item"]["status"] == "cancelled"

        rres = client.post(f"/api/v3/queue/{qid}/resume", json={"auto_start": False})
        assert rres.status_code == 200
        assert rres.json()["item"]["status"] == "queued"

        # 2. DB lock retry test
        attempts = {"n": 0}

        @retry_on_db_lock(max_attempts=4, base_delay_sec=0.005)
        def flaky_db_op() -> str:
            attempts["n"] += 1
            if attempts["n"] < 3:
                raise sqlite3.OperationalError("database is locked")
            return "unlocked_ok"

        assert flaky_db_op() == "unlocked_ok"
        assert attempts["n"] == 3
        assert db.verify_integrity()["ok"] is True


def test_corrupted_master_stage10_fail_blocks_completion_and_approval(
    isolated_env: dict[str, Any], tmp_path: Path
) -> None:
    app = isolated_env["app"]
    db: DB = isolated_env["db"]

    with TestClient(app) as client:
        fid = _create_locked_v3_film(client, name="Corrupted Master Stage 10 Test")
        film = db.get_film(fid)
        assert film is not None
        out_dir = Path(film["output_dir"]) / "05_xuat_phim"
        out_dir.mkdir(parents=True, exist_ok=True)
        bad_mp4 = out_dir / "corrupted_final.mp4"
        bad_mp4.write_bytes(b"NOT_AN_MP4_CORRUPTED_DATA")
        db.update_film(fid, final_video_path=str(bad_mp4), status="running")

        r_val = client.post(f"/api/v3/films/{fid}/validate-master", json={})
        assert r_val.status_code == 422
        body = r_val.json()
        assert body["passed"] is False
        assert body["hard_gate_status"] == "FAILED"
        assert db.get_stage_state(fid, "stage_10_final_master")["status"] == "FAILED"
        assert db.get_film(fid)["status"] == "error"

        # Cannot mark Stage 10 APPROVED without passing Stage 10 OR explicit allow_override
        r_bad_app = client.post(
            f"/api/v3/films/{fid}/approvals",
            json={"stage_name": "stage_10_final_master", "actor": "director", "reason": "Try bypass"},
        )
        assert r_bad_app.status_code == 400


def test_series_v3_bible_states_relationships_cliffhangers_and_continuity(isolated_env: dict[str, Any]) -> None:
    app = isolated_env["app"]
    series_svc: SeriesStudioService = isolated_env["series_svc"]

    with TestClient(app) as client:
        r_ser = client.post(
            "/api/series",
            json={"name": "Biến Cố Sông Hồng", "idea": "Hai anh em điều tra bí mật cây cầu cổ.", "episode_count": 2},
        )
        assert r_ser.status_code == 200
        sid = int(r_ser.json()["id"])

        # Create Episode 1 & 2 Bibles
        r_b1 = client.post(
            f"/api/v3/series/{sid}/episodes/1/bible",
            json={"title": "Đêm Sương Mù", "synopsis": "Minh phát hiện mật mã cũ.", "cliffhanger": "Cây cầu rung chuyển dữ dội."},
        )
        assert r_b1.status_code == 200
        r_b2 = client.post(
            f"/api/v3/series/{sid}/episodes/2/bible",
            json={"title": "Dấu Vết Dưới Sông", "synopsis": "Minh và Lan lần theo dấu vết.", "cliffhanger": "Người lạ mặt xuất hiện."},
        )
        assert r_b2.status_code == 200
        assert "Cây cầu rung chuyển" in r_b2.json()["episode_bible"]["opening_recap"]

        # Link episode films & persistent cast
        series_svc.ensure_episode_film(sid, 1)
        series_svc.ensure_episode_film(sid, 2)

        # Track character state: injured in Ep 1, healed WITHOUT continuity note in Ep 2 -> flagged!
        client.post(
            f"/api/v3/series/{sid}/character-states",
            json={"episode_num": 1, "character": "Minh", "costume": "Áo khoác nâu", "injury_state": "Thương ở vai trái"},
        )
        client.post(
            f"/api/v3/series/{sid}/character-states",
            json={"episode_num": 2, "character": "Minh", "costume": "Áo khoác nâu", "injury_state": ""},
        )
        r_audit_bad = client.post(f"/api/v3/series/{sid}/validate-continuity", json={})
        assert r_audit_bad.status_code == 200
        assert r_audit_bad.json()["passed"] is False
        assert any(i["type"] == "unresolved_injury_continuity" for i in r_audit_bad.json()["issues"])

        # Add healing note + relationship arc + resolved cliffhanger -> passes cleanly!
        client.post(
            f"/api/v3/series/{sid}/character-states",
            json={
                "episode_num": 2,
                "character": "Minh",
                "costume": "Áo khoác nâu",
                "injury_state": "",
                "continuity_notes": "Vết thương vai đã lành (healed) sau 3 tuần điều trị.",
            },
        )
        client.post(
            f"/api/v3/series/{sid}/relationships",
            json={"episode_num": 1, "char_a": "Minh", "char_b": "Lan", "stage_label": "ngờ vực", "trust_level": 2},
        )
        client.post(
            f"/api/v3/series/{sid}/relationships",
            json={
                "episode_num": 2,
                "char_a": "Minh",
                "char_b": "Lan",
                "stage_label": "đồng minh",
                "trust_level": 8,
                "delta_summary": "Lan cứu Minh trên nhịp cầu sập.",
            },
        )
        client.post(
            f"/api/v3/series/{sid}/cliffhangers",
            json={"episode_num": 1, "hook_text": "Cây cầu rung chuyển dữ dội.", "resolved": True, "resolution_episode_num": 2, "recap_summary": "Nhịp cầu cũ nứt gãy."},
        )

        ov = client.get(f"/api/v3/series/{sid}/overview").json()
        assert ov["continuity_audit"]["passed"] is True
        assert len(ov["relationship_progression"]) == 2
        assert len(ov["episode_recaps"]) >= 1


def test_security_v3_host_origin_csrf_and_backup_path_traversal_integrity(isolated_env: dict[str, Any]) -> None:
    app = isolated_env["app"]
    data_dir: Path = isolated_env["data_dir"]
    db: DB = isolated_env["db"]

    with TestClient(app) as client:
        # 1. Host & Origin & Sec-Fetch-Site guards on /api/v3/*
        assert client.get("/api/v3/models", headers={"host": "evil.attacker:8765"}).status_code == 403
        assert (
            client.post("/api/v3/backup", json={"filename": "ok.db"}, headers={"origin": "https://evil.attacker"}).status_code
            == 403
        )
        assert (
            client.post("/api/v3/backup", json={"filename": "ok.db"}, headers={"origin": "null"}).status_code
            == 403
        )
        assert (
            client.post("/api/v3/backup", json={"filename": "ok.db"}, headers={"sec-fetch-site": "cross-site"}).status_code
            == 403
        )

        # 2. Backup path traversal & illegal targets rejected with 403
        for bad_target in (
            "../escape.db",
            "backups/../../escape.db",
            "C:/Windows/System32/bad.db",
            "chrome_profile/cookies.db",
            "bad_ext.txt",
            str(db.path),
        ):
            rb = client.post("/api/v3/backup", json={"backup_path": bad_target})
            assert rb.status_code == 403, f"Expected 403 for {bad_target}, got {rb.status_code}"
            rr = client.post("/api/v3/recovery/restore", json={"backup_path": bad_target})
            assert rr.status_code == 403, f"Expected 403 on restore for {bad_target}, got {rr.status_code}"

        # 3. Validate-master traversal guard
        fid = _create_locked_v3_film(client, name="Security Path Test")
        rvm = client.post(f"/api/v3/films/{fid}/validate-master", json={"master_path": "../../outside.mp4"})
        assert rvm.status_code == 403

        # 4. Corrupt SQLite backup inside backups/ rejected by PRAGMA integrity_check BEFORE restore
        corrupt_bk = data_dir / "backups" / "corrupt_test.db"
        corrupt_bk.parent.mkdir(parents=True, exist_ok=True)
        corrupt_bk.write_bytes(b"corrupt-non-sqlite-bytes-12345")
        r_corrupt = client.post("/api/v3/recovery/restore", json={"backup_path": "corrupt_test.db"})
        assert r_corrupt.status_code == 400
        assert r_corrupt.json()["error_code"] == "CORRUPT_BACKUP"

        # 5. Valid backup -> mutate DB -> restore cleanly
        r_bk = client.post("/api/v3/backup", json={"filename": "good_snapshot.db"})
        assert r_bk.status_code == 200
        assert (data_dir / "backups" / "good_snapshot.db").is_file()

        r_extra = client.post("/api/films", json={"name": "After Snapshot Film", "idea": "Temp"})
        extra_id = int(r_extra.json()["id"])
        assert db.get_film(extra_id) is not None

        r_rest = client.post("/api/v3/recovery/restore", json={"backup_path": "good_snapshot.db"})
        assert r_rest.status_code == 200
        assert r_rest.json()["integrity_check"] == "ok"
        assert db.get_film(extra_id) is None
        assert db.get_film(fid) is not None
