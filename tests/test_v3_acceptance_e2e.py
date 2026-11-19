"""Milestone 7 Acceptance E2E, Series Continuity & Security/Reliability Tests (100% Mock Mode, inside tmp_path)."""

from __future__ import annotations

import asyncio
import importlib
import json
import os
from pathlib import Path
import re
import subprocess
from typing import Any

from starlette.testclient import TestClient
import pytest

import main as app_main
from studio import config as cfg
from studio import film_service as film_service_mod
from studio import mcp_devtools as mcp_mod
from studio import multimodal_qc as mqc_mod
from studio import series_service as series_service_mod
from studio.db import DB, atomic_write_bytes, atomic_write_json
from studio.events import EventHub
from studio.film_service import FilmStudioService
from studio.generation_engine import GenerationJobRunner, find_ffprobe
from studio.google_flow import GoogleFlowController
from studio.master_validator import STAGE10_CHECK_NAMES
from studio.multimodal_qc import evaluate_dialogue_qc_v3
from studio.postprod import find_ffmpeg
from studio.preprod_engine import CharacterWorldManager, ReferenceFrameRegistry, evaluate_storyboard_qc, probe_image_health
from studio.queue_service import StudioQueueService
from studio.series_service import SeriesStudioService
from studio.server import create_app
from studio.story_engine import CONCEPT_REQUIRED_FIELDS, STORY_QC_CRITERIA


def _probe_with_real_ffprobe(media_path: Path, ffmpeg_bin: str) -> dict[str, Any]:
    ffprobe_bin = find_ffprobe(ffmpeg_bin)
    proc = subprocess.run(
        [ffprobe_bin, "-v", "error", "-show_format", "-show_streams", "-of", "json", str(media_path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="ignore",
        check=False,
    )
    assert proc.returncode == 0, f"ffprobe failed: {proc.stderr}"
    data = json.loads(proc.stdout)
    streams = data.get("streams") or []
    fmt = data.get("format") or {}
    v_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
    a_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)
    dec = subprocess.run(
        [ffmpeg_bin, "-hide_banner", "-v", "error", "-i", str(media_path), "-f", "null", "-"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="ignore",
        check=False,
    )
    return {
        "duration_sec": float(fmt.get("duration") or (v_stream or {}).get("duration") or 0.0),
        "size_bytes": int(fmt.get("size") or media_path.stat().st_size),
        "video_codec": str((v_stream or {}).get("codec_name") or ""),
        "width": int((v_stream or {}).get("width") or 0),
        "height": int((v_stream or {}).get("height") or 0),
        "pix_fmt": str((v_stream or {}).get("pix_fmt") or ""),
        "avg_frame_rate": str((v_stream or {}).get("avg_frame_rate") or ""),
        "audio_codec": str((a_stream or {}).get("codec_name") or ""),
        "sample_rate": int((a_stream or {}).get("sample_rate") or 0) if a_stream else 0,
        "channels": int((a_stream or {}).get("channels") or 0) if a_stream else 0,
        "decode_returncode": int(dec.returncode),
        "decode_stderr": (dec.stderr or "").strip(),
    }


@pytest.fixture()
def isolated_acceptance_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """Create fully isolated tmp_path workspace in Mock Mode (0 live Flow calls, 0 credits)."""
    out_dir = (tmp_path / "output").resolve()
    data_dir = (tmp_path / "data").resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    data_dir.mkdir(parents=True, exist_ok=True)

    monkeypatch.setattr(cfg, "OUTPUT_DIR", out_dir)
    monkeypatch.setattr(cfg, "DATA_DIR", data_dir)
    monkeypatch.setattr(cfg, "DB_PATH", data_dir / "flow_studio.db")
    monkeypatch.setattr(cfg, "CHROME_PROFILE_DIR", data_dir / "chrome_profile")
    monkeypatch.setattr(film_service_mod, "OUTPUT_DIR", out_dir)
    monkeypatch.setattr(series_service_mod, "OUTPUT_DIR", out_dir)

    secret_api_key = "AIzaSyAcceptanceSecretKey9876"
    db = DB(data_dir / "flow_studio.db")
    db.set_settings(
        {
            "mode": "mock",
            "gemini_api_key": secret_api_key,
            "qc_asr_mode": "faster_whisper",
        }
    )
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
        "secret_api_key": secret_api_key,
    }


def test_v3_acceptance_2min_short_film_full_journey_mock_e2e(
    isolated_acceptance_env: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app = isolated_acceptance_env["app"]
    db: DB = isolated_acceptance_env["db"]
    flow: GoogleFlowController = isolated_acceptance_env["flow"]
    out_dir: Path = isolated_acceptance_env["out_dir"]

    # Guard: live browser/MCP must NEVER be invoked in Mock Mode acceptance test
    async def _forbid_mcp(*_a: Any, **_kw: Any) -> Any:
        raise AssertionError("Live Chrome/MCP must never run in Mock Mode acceptance test")

    monkeypatch.setattr(flow, "launch_chrome", _forbid_mcp)
    monkeypatch.setattr(flow, "connect_mcp", _forbid_mcp)

    # Simulate faster_whisper package absent so Stage 08 explicitly records unverified_checks
    orig_find_spec = importlib.util.find_spec

    def _find_spec_no_fw(name: str, package: str | None = None) -> Any:
        if name == "faster_whisper":
            return None
        return orig_find_spec(name, package)

    monkeypatch.setattr(mqc_mod.importlib.util, "find_spec", _find_spec_no_fw)

    # Spy on flow.generate_image & flow.generate_clip for call count + allow_quota_rotation=False compliance
    image_calls = 0
    clip_calls = 0
    rotation_flags: list[bool] = []
    orig_gen_img = flow.generate_image
    orig_gen_clip = flow.generate_clip

    async def _spy_gen_img(*args: Any, **kwargs: Any) -> Path:
        nonlocal image_calls
        image_calls += 1
        assert kwargs.get("allow_quota_rotation") is False
        rotation_flags.append(bool(kwargs["allow_quota_rotation"]))
        return await orig_gen_img(*args, **kwargs)

    async def _spy_gen_clip(*args: Any, **kwargs: Any) -> Path:
        nonlocal clip_calls
        clip_calls += 1
        assert kwargs.get("allow_quota_rotation") is False
        rotation_flags.append(bool(kwargs["allow_quota_rotation"]))
        return await orig_gen_clip(*args, **kwargs)

    monkeypatch.setattr(flow, "generate_image", _spy_gen_img)
    monkeypatch.setattr(flow, "generate_clip", _spy_gen_clip)

    with TestClient(app) as client:
        # 0. Create 2-minute film & configure short_film mode + YouTube -14.0 LUFS + cards disabled
        r_create = client.post(
            "/api/films",
            json={
                "name": "Chiếc Đồng Hồ Giữa Cơn Mưa",
                "idea": "Hai người bạn cũ gặp lại trong tiệm đồng hồ lúc đêm mưa để đối chất về bí mật năm xưa.",
                "minutes": 2.0,
                "aspect_ratio": "16:9",
                "resolution": "720p",
                "accent": "nam",
                "drama_speed": 1.0,
                "cold_open": False,
                "burn_subtitles": False,
            },
        )
        assert r_create.status_code == 200, r_create.text
        fid = int(r_create.json()["id"])

        r_mode = client.post(
            f"/api/v3/films/{fid}/pipeline-mode",
            json={
                "mode": "short_film",
                "settings": {
                    "video_model": "omni_1_2_flash",
                    "image_model": "imagen_3",
                    "loudness_platform": "youtube",
                    "loudness_target_lufs": -14.0,
                    "include_title_card": False,
                    "include_narrative_cards": False,
                    "qc_asr_mode": "faster_whisper",
                },
            },
        )
        assert r_mode.status_code == 200, r_mode.text
        assert r_mode.json()["pipeline_mode"] == "short_film"

        # 1. Stage 01 Concept Design & explicit Human Lock
        r_concept = client.post(
            f"/api/v3/films/{fid}/concept",
            json={
                "idea": "Hai người bạn cũ gặp lại trong tiệm đồng hồ lúc đêm mưa để đối chất về bí mật năm xưa.",
                "duration_min": 2.0,
                "genre": "Chính kịch tâm lý",
                "region": "Nam",
                "video_model": "omni_1_2_flash",
                "loudness_platform": "youtube",
                "loudness_target_lufs": -14.0,
                "include_title_card": False,
                "include_narrative_cards": False,
                "lock": False,
            },
        )
        assert r_concept.status_code == 200, r_concept.text
        c_body = r_concept.json()
        assert c_body["concept_locked"] is False
        concept_dict = c_body["concept"]["concept"]
        for field_name in CONCEPT_REQUIRED_FIELDS:
            assert str(concept_dict.get(field_name) or "").strip(), f"Missing Stage 01 field {field_name}"

        # Downstream Stage 02 MUST be blocked (409) before explicit concept lock
        r_blocked_s2 = client.post(f"/api/v3/films/{fid}/stage/stage_02_script/run", json={})
        assert r_blocked_s2.status_code == 409
        assert r_blocked_s2.json()["error_code"] == "CONCEPT_NOT_LOCKED"

        # System actor cannot lock concept
        assert client.post(f"/api/v3/films/{fid}/concept/lock", json={"actor": "system"}).status_code in (400, 403)

        r_lock = client.post(
            f"/api/v3/films/{fid}/concept/lock",
            json={"actor": "director", "reason": "Director approved 2-minute concept"},
        )
        assert r_lock.status_code == 200, r_lock.text
        assert r_lock.json()["concept_locked"] is True
        assert db.get_stage_state(fid, "stage_01_concept")["status"] == "APPROVED"

        # 2. Stage 02 Script + 10-criteria Story QC (human approval, no single-score auto-approval)
        r_s2 = client.post(f"/api/v3/films/{fid}/stage/stage_02_script/run", json={})
        assert r_s2.status_code == 200, r_s2.text
        s2_body = r_s2.json()
        assert s2_body["ok"] is True
        assert s2_body["stage_status"] == "NEEDS_REVIEW"
        script_data = s2_body["script"]
        assert script_data["structure_mode"] == "compact_3beat"
        assert script_data["padded_three_act"] is False

        story_qc = s2_body["story_qc"]
        assert set(story_qc["criteria"].keys()) == set(STORY_QC_CRITERIA)
        assert len(story_qc["criteria"]) == 10
        assert story_qc["technical_passed"] is True
        assert story_qc["verdict"] == "NEEDS_REVIEW"
        assert story_qc["single_score_auto_decision"] is False
        assert story_qc["score"] is None
        assert story_qc["artistic_approved"] is False
        assert story_qc["requires_human_approval"] is True

        # System actor cannot auto-approve Stage 02
        assert (
            client.post(
                f"/api/v3/films/{fid}/approvals",
                json={"stage_name": "stage_02_script", "actor": "system", "reason": "auto"},
            ).status_code
            == 403
        )
        r_app_s2 = client.post(
            f"/api/v3/films/{fid}/approvals",
            json={"stage_name": "stage_02_script", "actor": "director", "reason": "Compact 2-min script approved"},
        )
        assert r_app_s2.status_code == 200, r_app_s2.text
        assert r_app_s2.json()["result"]["stage_state"]["status"] == "APPROVED"

        # 3. Stage 03 Breakdown (flexible shot durations, timeline totals)
        r_s3 = client.post(f"/api/v3/films/{fid}/stage/stage_03_breakdown/run", json={})
        assert r_s3.status_code == 200, r_s3.text
        bd = r_s3.json()["breakdown"]
        bd_shots = bd["shots"]
        assert len(bd_shots) >= 12
        durs = [float(s["intended_duration"]) for s in bd_shots]
        assert len(set(durs)) >= 2, f"Expected flexible non-uniform shot durations, got {durs}"
        assert any(d != 8.0 for d in durs)
        assert all(3.0 <= d <= 15.0 for d in durs)

        totals = bd["timeline_totals"]
        assert totals["dialogue_duration"] > 0.0
        assert totals["action_duration"] > 0.0
        assert totals["postprod_buffer"] >= 1.0
        assert totals["total_planned_duration"] == round(
            totals["dialogue_duration"]
            + totals["action_duration"]
            + totals["transition_duration"]
            + totals["postprod_buffer"],
            2,
        )
        assert 90.0 <= totals["total_planned_duration"] <= 160.0

        # 4. Stage 04 Character & World Bible + dynamic per-scene character_states
        r_s4 = client.post(f"/api/v3/films/{fid}/stage/stage_04_world_bible/run", json={})
        assert r_s4.status_code == 200, r_s4.text
        ov4 = client.get(f"/api/v3/films/{fid}/overview").json()
        chars = ov4["characters"]
        scenes = ov4["scenes"]
        assert len(chars) >= 2 and len(scenes) >= 2
        assert all(c.get("physical_appearance") and c.get("voice_profile") for c in chars)

        world_mgr = CharacterWorldManager(db)
        for ch in chars:
            locked_ch = world_mgr.lock_character_identity(
                fid,
                int(ch["id"]),
                identity_locked=True,
                costume_locked=True,
                face_reference={"description": ch.get("physical_appearance", "")},
                hairstyle_reference={"description": ch.get("hairstyle_default", "neat black hair")},
                voice_reference=ch.get("voice_profile") or {},
            )
            assert locked_ch["identity_locked"] is True
            assert locked_ch["costume_locked"] is True

        r_app_s4 = client.post(
            f"/api/v3/films/{fid}/approvals",
            json={"stage_name": "stage_04_world_bible", "actor": "director", "reason": "Character & world bible locked"},
        )
        assert r_app_s4.status_code == 200, r_app_s4.text
        assert r_app_s4.json()["result"]["status"] == "APPROVED"

        lead_char_id = int(chars[0]["id"])
        scene1_id = int(scenes[0]["id"])
        scene2_id = int(scenes[1]["id"])
        r_cs1 = client.post(
            f"/api/v3/films/{fid}/character-states",
            json={
                "character_id": lead_char_id,
                "scene_id": scene1_id,
                "costume": "Áo sơ mi trắng khô ráo",
                "emotional_state": "bình tĩnh dò xét",
                "lighting_condition": "warm tungsten",
                "mark_downstream_dirty": False,
            },
        )
        assert r_cs1.status_code == 200
        r_cs2 = client.post(
            f"/api/v3/films/{fid}/character-states",
            json={
                "character_id": lead_char_id,
                "scene_id": scene2_id,
                "costume": "Áo khoác sẫm ướt mưa",
                "emotional_state": "căng thẳng bộc phát",
                "injury_state": "vết xước nhẹ cổ tay",
                "lighting_condition": "low-key moody",
                "mark_downstream_dirty": False,
            },
        )
        assert r_cs2.status_code == 200

        cs_list = client.get(f"/api/v3/films/{fid}/character-states").json()["character_states"]
        assert len(cs_list) >= 2
        st_sc1 = world_mgr.resolve_character_state(fid, lead_char_id, scene_id=scene1_id)
        st_sc2 = world_mgr.resolve_character_state(fid, lead_char_id, scene_id=scene2_id)
        assert st_sc1["costume"] == "Áo sơ mi trắng khô ráo"
        assert st_sc2["costume"] == "Áo khoác sẫm ướt mưa"
        assert st_sc2["injury_state"] == "vết xước nhẹ cổ tay"

        # 5. Stage 05 Storyboard + single-shot edit & human approval
        r_s5 = client.post(f"/api/v3/films/{fid}/stage/stage_05_storyboard/run", json={})
        assert r_s5.status_code == 200, r_s5.text
        assert r_s5.json()["storyboard_qc"]["passed"] is True

        sb_data = client.get(f"/api/v3/films/{fid}/storyboard").json()["storyboard_assets"]
        assert len(sb_data) == len(bd_shots)
        assert all(sb["qc_status"] == "PASS" and sb["approved"] is False for sb in sb_data)

        shot0_id = int(sb_data[0]["shot_id"])
        shot1_id = int(sb_data[1]["shot_id"])
        r_sb_edit = client.put(
            f"/api/v3/films/{fid}/storyboard/{shot0_id}",
            json={"camera_angle": "low-angle", "mark_downstream_dirty": True},
        )
        assert r_sb_edit.status_code == 200, r_sb_edit.text
        assert r_sb_edit.json()["storyboard"]["version"] == 2
        assert r_sb_edit.json()["storyboard"]["camera_angle"] == "low-angle"

        # Untouched shot 1 remains at version 1
        sb_after_edit = client.get(f"/api/v3/films/{fid}/storyboard").json()["storyboard_assets"]
        sb_shot1 = next(s for s in sb_after_edit if int(s["shot_id"]) == shot1_id)
        assert sb_shot1["version"] == 1

        assert evaluate_storyboard_qc(db, fid, shot_id=shot0_id)["passed"] is True
        r_sb_app = client.post(
            f"/api/v3/films/{fid}/approvals",
            json={"stage_name": "stage_05_storyboard", "shot_id": shot0_id, "actor": "director", "reason": "Low-angle opener approved"},
        )
        assert r_sb_app.status_code == 200, r_sb_app.text
        assert r_sb_app.json()["result"]["storyboard"]["approved"] is True

        # 6. Stage 06 Ref/Frame Registry & skip-approved-unchanged verification
        r_s6 = client.post(f"/api/v3/films/{fid}/stage/stage_06_refs_frames/run", json={})
        assert r_s6.status_code == 200, r_s6.text
        assert image_calls > 0
        calls_after_first_s6 = image_calls

        reg = ReferenceFrameRegistry(db)
        ref_assets = db.list_reference_assets(film_id=fid)
        char_ref = next(r for r in ref_assets if r["entity_type"] == "character")
        frame_ref = next(r for r in ref_assets if r["entity_type"] == "start_frame" and int(r["entity_id"]) == shot0_id)
        assert probe_image_health(char_ref["file_path"])["ok"] is True
        assert probe_image_health(frame_ref["file_path"])["ok"] is True

        # Approve character ref & shot 0 start_frame via API -> needs_regeneration MUST return False
        assert (
            client.post(
                f"/api/v3/films/{fid}/approvals",
                json={"stage_name": "stage_06_refs_frames", "ref_id": int(char_ref["id"]), "actor": "director", "reason": "Character sheet matches"},
            ).status_code
            == 200
        )
        assert (
            client.post(
                f"/api/v3/films/{fid}/approvals",
                json={"stage_name": "stage_06_refs_frames", "ref_id": int(frame_ref["id"]), "actor": "director", "reason": "Shot 0 keyframe matches"},
            ).status_code
            == 200
        )
        approved_char_ref = db.get_reference_asset(int(char_ref["id"]))
        approved_frame_ref = db.get_reference_asset(int(frame_ref["id"]))
        assert (
            reg.needs_regeneration(
                approved_char_ref,
                str(approved_char_ref["prompt_text"]),  # type: ignore[index]
                approved_char_ref.get("settings"),  # type: ignore[union-attr]
                approved_char_ref.get("input_hashes"),  # type: ignore[union-attr]
            )
            is False
        )
        assert (
            reg.needs_regeneration(
                approved_frame_ref,
                str(approved_frame_ref["prompt_text"]),  # type: ignore[index]
                approved_frame_ref.get("settings"),  # type: ignore[union-attr]
                approved_frame_ref.get("input_hashes"),  # type: ignore[union-attr]
            )
            is False
        )
        assert (
            reg.needs_regeneration(
                approved_frame_ref,
                str(approved_frame_ref["prompt_text"]) + " [edited camera angle]",  # type: ignore[index]
                approved_frame_ref.get("settings"),  # type: ignore[union-attr]
                approved_frame_ref.get("input_hashes"),  # type: ignore[union-attr]
            )
            is True
        )

        # Re-run Stage 06 unchanged -> 0 new flow.generate_image calls!
        r_s6_again = client.post(f"/api/v3/films/{fid}/stage/stage_06_refs_frames/run", json={})
        assert r_s6_again.status_code == 200, r_s6_again.text
        assert image_calls == calls_after_first_s6

        # 7. Stage 07 Video Gen (idempotency + allow_quota_rotation=False)
        r_s7 = client.post(f"/api/v3/films/{fid}/stage/stage_07_video_gen/run", json={})
        assert r_s7.status_code == 200, r_s7.text
        assert r_s7.json()["ok"] is True
        assert clip_calls == len(bd_shots)
        assert rotation_flags and all(flag is False for flag in rotation_flags)

        # Re-run Stage 07 without force -> 100% deduplicated, 0 additional generate_clip calls!
        r_s7_dup = client.post(f"/api/v3/films/{fid}/stage/stage_07_video_gen/run", json={})
        assert r_s7_dup.status_code == 200, r_s7_dup.text
        assert clip_calls == len(bd_shots)
        assert all(j.get("deduplicated") is True for j in r_s7_dup.json()["jobs"])

        # 8. Stage 08 Multimodal QC (explicit unverified_checks when faster_whisper is absent)
        r_s8 = client.post(f"/api/v3/films/{fid}/stage/stage_08_multimodal_qc/run", json={})
        assert r_s8.status_code == 200, r_s8.text
        s8_body = r_s8.json()
        assert s8_body["all_eligible"] is True

        qc_data = client.get(f"/api/v3/films/{fid}/qc").json()
        assert all(e["eligible"] is True for e in qc_data["shot_eligibility"])
        stage8_reports = [r for r in qc_data["qc_reports"] if r["stage_name"] == "stage_08_multimodal_qc"]
        assert len(stage8_reports) == len(bd_shots)
        spoken_shot = next(s for s in db.get_shots(fid) if s.get("lines"))
        spoken_rep = next(r for r in stage8_reports if r.get("shot_id") == spoken_shot["id"])
        assert "wrong_dialogue" in spoken_rep["unverified_checks"]
        assert "pronunciation" in spoken_rep["unverified_checks"]
        assert "lip_synchronization" in spoken_rep["unverified_checks"]

        # Verify non-mock faster_whisper-absent branch explicitly names faster_whisper in unverified_details
        dlg_no_fw = evaluate_dialogue_qc_v3(
            spoken_shot["clip_path"],
            spoken_shot["lines"],
            asr_mode="faster_whisper",
            is_mock=False,
        )
        assert "wrong_dialogue" in dlg_no_fw["unverified_checks"]
        assert "pronunciation" in dlg_no_fw["unverified_checks"]
        assert "faster_whisper" in dlg_no_fw["unverified_details"]["wrong_dialogue"].lower()

        # 9. Stage 09 Post-Production (-14.0 LUFS YouTube, no forced cards, atomic write, manifest)
        r_s9 = client.post(
            f"/api/v3/films/{fid}/stage/stage_09_postprod/run",
            json={
                "loudness_platform": "youtube",
                "loudness_target_lufs": -14.0,
                "include_title_card": False,
                "include_narrative_cards": False,
            },
        )
        assert r_s9.status_code == 200, r_s9.text
        s9_body = r_s9.json()
        final_mp4 = Path(s9_body["final_video_path"])
        final_srt = Path(s9_body["srt_path"])
        manifest_path = Path(s9_body["manifest_path"])
        assert final_mp4.is_file()
        assert final_srt.is_file()
        assert manifest_path.is_file()
        assert str(final_mp4.resolve()).startswith(str(out_dir.resolve()))
        assert not list(final_mp4.parent.glob("*.tmp*"))

        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        assert manifest["settings"]["include_title_card"] is False
        assert manifest["settings"]["include_narrative_cards"] is False
        assert manifest["narrative_pacing"]["title_card_duration_sec"] == 0.0
        assert manifest["narrative_pacing"]["narrative_cards_injected"] == []
        assert manifest["loudness"]["platform"] == "youtube"
        assert manifest["loudness"]["target_lufs"] == -14.0
        assert manifest["loudness"]["two_pass_used"] is True
        assert manifest["scene_order_check"]["valid"] is True
        assert manifest["shot_coverage"]["complete"] is True
        assert manifest["subtitle_alignment"]["within_duration"] is True
        assert manifest["subtitle_alignment"]["cue_count"] >= 1

        # 10. Stage 10 Final Master Validation (16-check hard gate -> COMPLETED) + Separate Human Approval (APPROVED)
        r_s10 = client.post(f"/api/v3/films/{fid}/validate-master", json={})
        assert r_s10.status_code == 200, r_s10.text
        s10_body = r_s10.json()
        assert s10_body["passed"] is True
        assert s10_body["hard_gate_status"] == "COMPLETED"
        assert s10_body["stage_status"] == "COMPLETED"
        assert s10_body["approval_status"] == "PENDING_HUMAN_APPROVAL"

        rep10 = s10_body["report"]
        assert rep10["check_count"] == 16
        assert rep10["passed_count"] == 16
        assert set(rep10["checks"].keys()) == set(STAGE10_CHECK_NAMES)
        assert rep10["requires_human_approval"] is True

        # Stage 10 must be COMPLETED (NOT auto-APPROVED); system actor blocked; human director grants APPROVED
        ov_completed = client.get(f"/api/v3/films/{fid}/overview").json()
        st10_before = next(s for s in ov_completed["stage_states"] if s["stage_name"] == "stage_10_final_master")
        assert st10_before["status"] == "COMPLETED"
        assert (
            client.post(
                f"/api/v3/films/{fid}/approvals",
                json={"stage_name": "stage_10_final_master", "actor": "system", "reason": "auto"},
            ).status_code
            == 403
        )
        r_final_app = client.post(
            f"/api/v3/films/{fid}/approvals",
            json={
                "stage_name": "stage_10_final_master",
                "actor": "director",
                "reason": "2-minute mock master verified against all 16 FFprobe checks",
            },
        )
        assert r_final_app.status_code == 200, r_final_app.text
        assert r_final_app.json()["stage_state"]["status"] == "APPROVED"

        # 11. Real FFprobe & FFmpeg decode metrics + SRT + HTTP delivery verification
        ff = find_ffmpeg()
        metrics = _probe_with_real_ffprobe(final_mp4, ff)
        print(f"\n[2MIN_MOCK_MASTER_FFPROBE] {json.dumps(metrics, ensure_ascii=False)}")
        assert 90.0 <= metrics["duration_sec"] <= 155.0, f"Unexpected 2-min master duration: {metrics}"
        assert metrics["video_codec"] == "h264"
        assert metrics["width"] == 1280 and metrics["height"] == 720
        assert metrics["pix_fmt"] == "yuv420p"
        assert metrics["audio_codec"] == "aac"
        assert metrics["sample_rate"] == 44100
        assert metrics["channels"] == 2
        assert metrics["decode_returncode"] == 0
        assert metrics["decode_stderr"] == ""

        srt_text = final_srt.read_text(encoding="utf-8")
        assert "-->" in srt_text
        assert client.get(f"/api/films/{fid}/video").status_code == 200
        assert client.get(f"/api/films/{fid}/srt").status_code == 200


def test_v3_acceptance_series_mode_continuity_recap_and_cliffhanger(
    isolated_acceptance_env: dict[str, Any],
) -> None:
    app = isolated_acceptance_env["app"]
    db: DB = isolated_acceptance_env["db"]
    series_svc: SeriesStudioService = isolated_acceptance_env["series_svc"]

    with TestClient(app) as client:
        r_ser = client.post(
            "/api/series",
            json={
                "name": "Mật Mã Sông Hàn",
                "idea": "Hai điều tra viên lần theo dấu vết kiện hàng mất tích qua hai tập phim.",
                "episode_count": 2,
                "episode_minutes": 1.0,
                "accent": "trung",
            },
        )
        assert r_ser.status_code == 200, r_ser.text
        sid = int(r_ser.json()["id"])

        # Persistent character defined in series vault
        db.create_character(
            "An",
            series_id=sid,
            role="protagonist",
            gender="male",
            appearance="Áo khoác dạ xanh đậm",
            wardrobe="Áo khoác dạ xanh đậm",
        )
        db.create_character(
            "Bình",
            series_id=sid,
            role="partner",
            gender="female",
            appearance="Tóc buộc cao, áo trench be",
            wardrobe="Áo trench be",
        )

        # Episode 1 & 2 bibles + cliffhanger -> opening_recap inheritance
        r_b1 = client.post(
            f"/api/v3/series/{sid}/episodes/1/bible",
            json={
                "title": "Đêm Cảng Sông",
                "synopsis": "An phát hiện dấu vân tay trên kiện hàng.",
                "cliffhanger": "Cửa kho bất ngờ khóa chặt khi đèn tắt phụt.",
            },
        )
        assert r_b1.status_code == 200
        r_b2 = client.post(
            f"/api/v3/series/{sid}/episodes/2/bible",
            json={
                "title": "Ánh Đèn Bến Cũ",
                "synopsis": "Bình giải cứu An và tìm ra người chủ mưu.",
                "cliffhanger": "Bức ảnh cuối hé lộ manh mối mùa hai.",
            },
        )
        assert r_b2.status_code == 200
        assert "Cửa kho bất ngờ khóa chặt" in r_b2.json()["episode_bible"]["opening_recap"]

        ep1_link = client.post(f"/api/series/{sid}/open-episode", json={"episode_num": 1}).json()
        ep2_link = client.post(f"/api/series/{sid}/open-episode", json={"episode_num": 2}).json()
        assert ep1_link["ok"] and ep2_link["ok"]
        ep2_fid = int(ep2_link["film_id"])

        # Unresolved injury + unexplained trust jump -> flagged by continuity audit
        client.post(
            f"/api/v3/series/{sid}/character-states",
            json={"episode_num": 1, "character": "An", "costume": "Áo khoác dạ xanh đậm", "injury_state": "Bỏng nhẹ tay phải"},
        )
        client.post(
            f"/api/v3/series/{sid}/character-states",
            json={"episode_num": 2, "character": "An", "costume": "Áo khoác dạ xanh đậm", "injury_state": ""},
        )
        client.post(
            f"/api/v3/series/{sid}/relationships",
            json={"episode_num": 1, "char_a": "An", "char_b": "Bình", "stage_label": "nghi ngờ", "trust_level": 1},
        )
        client.post(
            f"/api/v3/series/{sid}/relationships",
            json={"episode_num": 2, "char_a": "An", "char_b": "Bình", "stage_label": "tin tưởng tuyệt đối", "trust_level": 9},
        )
        r_bad = client.post(f"/api/v3/series/{sid}/validate-continuity", json={})
        assert r_bad.status_code == 200
        issue_types = {i["type"] for i in r_bad.json()["issues"]}
        assert "unresolved_injury_continuity" in issue_types
        assert "unexplained_relationship_jump" in issue_types

        # Resolve continuity notes, relationship delta summary, cliffhanger resolution & recap metadata
        client.post(
            f"/api/v3/series/{sid}/character-states",
            json={
                "episode_num": 2,
                "character": "An",
                "costume": "Áo khoác dạ xanh đậm",
                "injury_state": "",
                "continuity_notes": "Vết bỏng tay phải đã lành (healed) sau hai tuần điều trị.",
            },
        )
        client.post(
            f"/api/v3/series/{sid}/relationships",
            json={
                "episode_num": 2,
                "char_a": "An",
                "char_b": "Bình",
                "stage_label": "đồng minh",
                "trust_level": 9,
                "delta_summary": "Bình liều mình phá cửa kho cứu An thoát nạn.",
            },
        )
        client.post(
            f"/api/v3/series/{sid}/cliffhangers",
            json={
                "episode_num": 1,
                "hook_text": "Cửa kho bất ngờ khóa chặt khi đèn tắt phụt.",
                "resolved": True,
                "resolution_episode_num": 2,
                "recap_summary": "An bị kẹt trong kho hàng tối ngay trước khi Bình ập tới.",
            },
        )

        # Persistent cast & state sync to Ep 2 film
        sync_res = series_svc.sync_persistent_cast_v3(sid, episode_num=2, film_id=ep2_fid)
        assert sync_res["ok"] is True
        ep2_chars = db.list_characters(film_id=ep2_fid)
        assert {"An", "Bình"}.issubset({c["name"] for c in ep2_chars})

        ov = client.get(f"/api/v3/series/{sid}/overview").json()
        assert ov["continuity_audit"]["passed"] is True
        assert len(ov["relationship_progression"]) == 2
        assert "1" in ov["episode_recaps"]
        assert any(c["resolved"] is True and c["resolution_episode_num"] == 2 for c in ov["cliffhangers"])


def test_v3_acceptance_security_and_reliability_matrix(
    isolated_acceptance_env: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app = isolated_acceptance_env["app"]
    db: DB = isolated_acceptance_env["db"]
    hub: EventHub = isolated_acceptance_env["hub"]
    flow: GoogleFlowController = isolated_acceptance_env["flow"]
    tmp_path: Path = isolated_acceptance_env["tmp_path"]
    data_dir: Path = isolated_acceptance_env["data_dir"]
    secret_key: str = isolated_acceptance_env["secret_api_key"]

    with TestClient(app) as client:
        # 1. Host / Origin / Sec-Fetch-Site CSRF protections
        assert client.get("/api/v3/models", headers={"host": "evil.attacker:8877"}).status_code == 403
        assert client.get("/api/settings", headers={"host": "0.0.0.0:8877"}).status_code == 403
        assert client.post("/api/v3/backup", json={"filename": "x.db"}, headers={"origin": "https://evil.attacker"}).status_code == 403
        assert client.post("/api/v3/backup", json={"filename": "x.db"}, headers={"origin": "null"}).status_code == 403
        assert client.post("/api/v3/backup", json={"filename": "x.db"}, headers={"sec-fetch-site": "cross-site"}).status_code == 403

        # 2. Masked gemini_api_key & zero raw secret leakage in APIs/logs
        r_set = client.get("/api/settings")
        r_state = client.get("/api/state")
        assert r_set.status_code == 200 and r_state.status_code == 200
        assert r_set.json()["gemini_api_key"] == "••••••••9876"
        assert secret_key not in r_set.text
        assert secret_key not in r_state.text

        fid = int(client.post("/api/films", json={"name": "Sec Check", "idea": "Kiểm tra bảo mật."}).json()["id"])
        r_ov = client.get(f"/api/v3/films/{fid}/overview")
        assert r_ov.status_code == 200
        assert r_ov.json()["global_settings"]["gemini_api_key"] == "••••••••9876"
        assert secret_key not in r_ov.text
        assert all(secret_key not in json.dumps(entry, ensure_ascii=False) for entry in hub.recent_logs(200))

        # 3. Path traversal rejection on /api/media, /api/open, /api/v3/backup, /api/v3/recovery/restore
        for bad_media in ("../../pyproject.toml", "../data/flow_studio.db", "chrome_profile/Default/Cookies"):
            assert client.get("/api/media", params={"path": bad_media}).status_code == 403
            assert client.post("/api/open", json={"path": bad_media, "dry_run": True}).status_code == 403
        for bad_bak in ("../escape.db", "backups/../../escape.db", "chrome_profile/cookies.db", str(db.path)):
            assert client.post("/api/v3/backup", json={"backup_path": bad_bak}).status_code == 403
            assert client.post("/api/v3/recovery/restore", json={"backup_path": bad_bak}).status_code == 403

    # 4. Chrome remote debugging binds strictly to 127.0.0.1 (never 0.0.0.0)
    captured_cmds: list[list[str]] = []

    class _DummyProc:
        pid = 99999

    with monkeypatch.context() as mp:
        mp.setattr(mcp_mod, "find_chrome_executable", lambda: "chrome-mock.exe")
        mp.setattr(mcp_mod.subprocess, "Popen", lambda args, **_kw: captured_cmds.append(list(args)) or _DummyProc())
        mcp_mod.launch_debug_chrome(port=9222, profile_dir=data_dir / "chrome_profile_test", visible=False)
    assert len(captured_cmds) == 1
    assert "--remote-debugging-address=127.0.0.1" in captured_cmds[0]
    assert not any("0.0.0.0" in arg for arg in captured_cmds[0])
    assert app_main.build_arg_parser().get_default("host") == "127.0.0.1"

    # 5. Atomic writes preserve original target on os.replace failure & leave zero .tmp files
    protected = tmp_path / "atomic_guard.json"
    atomic_write_json(protected, {"version": 1, "safe": True})
    with monkeypatch.context() as mp:
        mp.setattr("studio.db.os.replace", lambda _s, _d: (_ for _ in ()).throw(OSError("Simulated replace crash")))
        with pytest.raises(OSError, match="Simulated replace crash"):
            atomic_write_bytes(protected, b"CORRUPTED_PARTIAL")
    assert json.loads(protected.read_text(encoding="utf-8")) == {"version": 1, "safe": True}
    assert not list(tmp_path.glob("*.tmp*"))

    # 6. Duplicate job deduplication (GenerationJobRunner & render_jobs)
    shots = db.upsert_shots(fid, [{"idx": 0, "scene_num": 1, "action": "Walk"}])
    sid = int(shots[0]["id"])
    runner = GenerationJobRunner(db, flow, max_attempts=2)
    clip_out = tmp_path / "dedup_clip.mp4"
    r1 = asyncio.run(
        runner.run_job(
            film_id=fid,
            shot_id=sid,
            model_name="mock_veo",
            prompt_text="Same prompt",
            out_path=clip_out,
            duration_sec=3,
        )
    )
    r2 = asyncio.run(
        runner.run_job(
            film_id=fid,
            shot_id=sid,
            model_name="mock_veo",
            prompt_text="Same prompt",
            out_path=clip_out,
            duration_sec=3,
        )
    )
    assert r1["ok"] is True and r1["deduplicated"] is False
    assert r2["ok"] is True and r2["deduplicated"] is True
    assert r1["job"]["id"] == r2["job"]["id"]
    assert len(db.list_generation_jobs(film_id=fid)) == 1
    assert len(db.list_generation_attempts(int(r1["job"]["id"]))) == 1

    rj1 = db.create_render_job(fid, idempotency_key="render_dedup_key_1", loudness_platform="youtube", loudness_target_lufs=-14.0)
    rj2 = db.create_render_job(fid, idempotency_key="render_dedup_key_1")
    assert rj1["id"] == rj2["id"]
