"""Offline End-to-End Verification Suite for Unified Production Workflow Wiring.

Covers every newly wired production link without any paid API calls or touching protected outputs:
1. Pre-Production Compiler (`compile_preprod_from_contract`):
   - Wave 5 Dramaturgy -> P5 Steven Katz Staging -> 74-Movement Director -> Hero Visual Hooks
   - Camera-Level Variety (<=65%) -> FM-18 Multi-Char Safety -> Spatial Continuity
   - Selective Blender Routing -> Storyboard t=0 (with CAMERA_LEVEL_OPTICS_CUES + katz_staging)
   - Locked-Frame Step-3 Video Prompts (`1920x1080`, `strictly`, `0%/50%/100%`, `ref_images=[]`)
   - Step 2A 3-Wave Reference Chain Audit
2. Wave 1C Selective Blender Previz (`run_selective_previz` dry-run + all-static skip)
3. 4-Account Muse Pool Hardened Guards (`muse_pool.py`):
   - `strict_aspect_ratio_lock: True` boolean bug fix
   - Step 2A unanchored `AXIS_B` block
   - Step 2C EP Gate 2 (`storyboard_approved` + Dept 4 `gate2_storyboard_qa.json`) block/pass
   - Step 2C Locked-Frame Policy (`validate_locked_frame_i2v_payload`) block/pass
   - Step 4 automatic read-only video inspection (`inspect_locked_frame_video_clip`)
4. Dept 3 Audio Pipeline + Master Render (`run_audio_master_pipeline`, `render_cinema_master`, protected master guard)
5. Dept 4 Strict Release Evaluation (`evaluate_project_release` + real atomic visual scores)
6. Canonical CLI (`main.py`) & `auto_dispatch.py` command synchronization.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
import subprocess

from PIL import Image
import pytest

import main as cli_main
from studio.auto_dispatch import compute_next_department_dispatch
from studio.blender_previz import validate_locked_frame_i2v_payload
from studio.dept_handoff import approve_ep_gate, load_sound_blueprint, save_storyboard_qa_report
from studio.muse_pool import (
    MultiAccountMusePool,
    MusePoolJob,
    PoolConsistencyError,
    load_manifest_jobs,
    provision_pool_accounts,
)
from studio.production_contract import (
    AudioDeliverySpec,
    CharacterSpec,
    DialogueLineSpec,
    ProductionContract,
    PropSpec,
    ResolutionSpec,
    SceneSpec,
    ShotContractSpec,
    compute_screenplay_hash,
)
from studio.workflow_runner import (
    compile_preprod_from_contract,
    evaluate_project_release,
    prepare_gate2_storyboard_pack,
    render_cinema_master,
    run_audio_master_pipeline,
    run_dept2_preflight,
    run_gate4_clip_qc,
    run_selective_previz,
    run_vfx_triage_from_gate4,
    sign_human_inspection_receipt,
    sign_project_handoff,
)


def _make_png(path: Path, size: tuple[int, int] = (640, 360), color: tuple[int, int, int] = (32, 96, 80)) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", size, color=color).save(path, format="PNG")
    return path


def _make_synth_clip(path: Path, duration_sec: float = 2.0, freq_hz: int = 240) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        "ffmpeg",
        "-y",
        "-f",
        "lavfi",
        "-i",
        f"testsrc=duration={duration_sec}:size=640x360:rate=24",
        "-f",
        "lavfi",
        "-i",
        f"sine=frequency={freq_hz}:sample_rate=48000:duration={duration_sec}",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-ac",
        "2",
        "-ar",
        "48000",
        "-shortest",
        str(path),
    ]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return path


def _build_multi_char_contract(num_shots: int = 8, dur_f: int = 96) -> ProductionContract:
    fps = 24
    chars = [
        CharacterSpec(
            character_id="ELENA",
            display_name="Elena Vance",
            role="lead",
            visual_description="35yo Caucasian woman, dark braided hair, warm hazel eyes, navy wool coat over cream sweater",
            voice_profile="en-US warm contralto, crisp diction",
            reference_asset_path="00_references/REF_CHAR_ELENA.png",
        ),
        CharacterSpec(
            character_id="NATHAN",
            display_name="Nathan Cole",
            role="supporting",
            visual_description="42yo man, salt-and-pepper beard, rectangular glasses, charcoal overcoat and grey scarf",
            voice_profile="en-US baritone, measured courtroom cadence",
            reference_asset_path="00_references/REF_CHAR_NATHAN.png",
        ),
        CharacterSpec(
            character_id="MARCUS",
            display_name="Marcus Reed",
            role="antagonist",
            visual_description="58yo silver-haired executive in bespoke obsidian double-breasted suit and steel watch",
            voice_profile="en-US deep commanding bass",
            reference_asset_path="00_references/REF_CHAR_MARCUS.png",
        ),
    ]
    half = max(1, num_shots // 2)
    scenes = [
        SceneSpec(
            scene_id="SC01",
            scene_num=1,
            title="INT. ALDER BAKERY - NIGHT warm timber bakery interior with brass lamps",
            location_id="BAKERY_INT",
            target_frames=half * dur_f,
            crowd_state="empty",
        ),
        SceneSpec(
            scene_id="SC02",
            scene_num=2,
            title="EXT. ALDER STREET PLAZA - NIGHT wet cobblestone downtown architectural street facades",
            location_id="ALDER_STREET",
            target_frames=(num_shots - half) * dur_f,
            crowd_state="empty",
        ),
    ]
    props = [
        PropSpec(
            prop_id="BRASS_LEDGER",
            name="Brass-Sealed Ledger",
            description="Leather-bound brass-sealed property ledger",
            reference_asset_path="00_references/REF_PROP_LEDGER.png",
            required=True,
        )
    ]

    emotions = [
        "suspicion",
        "rising_tension",
        "confrontation",
        "discovery_betrayal",
        "power_shift",
        "shock",
        "emotional_vulnerability",
        "emotional_resolution",
    ]

    lines: list[DialogueLineSpec] = []
    shots: list[ShotContractSpec] = []
    order_idx = 0
    for i in range(1, num_shots + 1):
        sc_id = "SC01" if i <= half else "SC02"
        sh_id = f"{sc_id}_SH{i:03d}"
        emo = emotions[(i - 1) % len(emotions)]
        sh_chars = ["ELENA", "NATHAN"] if sc_id == "SC01" else ["ELENA", "NATHAN", "MARCUS"]

        line_ids: list[str] = []
        if i % 2 == 1:
            spk = "ELENA" if (i % 4 == 1) else "NATHAN"
            lid = f"L{i:03d}"
            lines.append(
                DialogueLineSpec(
                    line_id=lid,
                    scene_id=sc_id,
                    shot_id=sh_id,
                    speaker_id=spk,
                    approved_text=(
                        f"Wait until dawn, witness {i}."
                        if dur_f >= 72
                        else "Wait until dawn."
                    ),
                    order_index=order_idx,
                    planned_speaking_frames=min(60, max(28, dur_f - 12)),
                    emotion=emo,
                )
            )
            order_idx += 1
            line_ids.append(lid)

        shots.append(
            ShotContractSpec(
                shot_id=sh_id,
                shot_num=i,
                scene_id=sc_id,
                planned_duration_frames=dur_f,
                action=(
                    "Elena steps across the threshold holding the folded brass-sealed ledger."
                    if i % 2 == 1
                    else "Silent tense reaction across the cobblestone street facade as snow drifts."
                ),
                character_ids=tuple(sh_chars),
                dialogue_line_ids=tuple(line_ids),
                prop_ids=("BRASS_LEDGER",) if i == 1 else (),
            )
        )

    contract = ProductionContract(
        production_id="wired_test_film",
        title="The Wired Frame",
        fps_num=fps,
        fps_den=1,
        resolution=ResolutionSpec(width=1920, height=1080, aspect_ratio="16:9"),
        target_duration_frames=num_shots * dur_f,
        screenplay_hash=compute_screenplay_hash(lines),
        character_registry={c.character_id: c for c in chars},
        prop_registry={p.prop_id: p for p in props},
        scene_registry=scenes,
        approved_dialogue_manifest=lines,
        shots=shots,
        audio_delivery_spec=AudioDeliverySpec(),
    )
    return contract


def test_compile_preprod_wires_katz_angles_74moves_hooks_blender_and_locked_frame_step3(tmp_path: Path) -> None:
    proj = tmp_path / "wired_film"
    proj.mkdir(parents=True)
    contract = _build_multi_char_contract(num_shots=8)
    (proj / "production_contract.json").write_text(
        json.dumps(contract.to_dict(), indent=2), encoding="utf-8"
    )

    # Include a valid 3-wave reference_specs.json to confirm Step 2A chain audit runs automatically
    ref_specs = {
        "aspect_ratio": "16:9",
        "character_references": [
            {"character_id": "ELENA", "filename": "REF_CHAR_ELENA.png", "prompt": "Portrait of Elena."},
            {
                "character_id": "ELENA",
                "filename": "REF_CHAR_ELENA_COAT.png",
                "anchor_ref": "00_references/REF_CHAR_ELENA.png",
                "prompt": "Elena in winter coat.",
            },
        ],
        "location_references": [
            {"location_id": "BAKERY_INT", "filename": "REF_LOC_BAKERY_INT_AXIS_A.png", "axis": "AXIS_A", "prompt": "Bakery A."},
            {
                "location_id": "BAKERY_INT",
                "filename": "REF_LOC_BAKERY_INT_AXIS_B.png",
                "axis": "AXIS_B",
                "anchor_ref": "00_references/REF_LOC_BAKERY_INT_AXIS_A.png",
                "prompt": "Bakery B.",
            },
        ],
    }
    (proj / "reference_specs.json").write_text(json.dumps(ref_specs, indent=2), encoding="utf-8")

    res = compile_preprod_from_contract(proj)
    assert res["ok"] is True
    assert res["shot_count"] == 8
    assert res["fm18_ok"] is True
    assert res["continuity_ok"] is True
    assert res["crowd_continuity_ok"] is True
    assert res["reverse_loc_ref_ok"] is True
    assert res["speaker_isolation_ok"] is True
    assert res["pacing_status"] in ("PASS", "REVIEW_REQUIRED", "WARNING")
    assert res["hero_hooks_scenes"] == 2
    assert res["step2a_ref_chain_report"]["ok"] is True
    assert (proj / "cinematography_plan.json").is_file()
    assert (proj / "cinematography_plan_v4.json").is_file()
    assert (proj / "storyboard_specs.json").is_file()
    assert (proj / "compiled_prompts.json").is_file()
    assert (proj / "speaker_isolation_plan.json").is_file()
    assert (proj / "sound_blueprint.json").is_file()
    # Verify sealed SoundBlueprint SHA-256 matches production_contract.json
    loaded_bp = load_sound_blueprint(proj, expected_contract_hash=contract.contract_hash(), verify_digest=True)
    assert loaded_bp.production_id == contract.production_id

    # Verify Dept 1 SHA-256 Handoff signing works cleanly
    h1 = sign_project_handoff(proj, "d1", signed_by="director-dp", require_previous=False, require_ep_gate=False)
    assert h1["ok"] is True
    assert h1["deliverable_count"] >= 6

    plan_data = json.loads((proj / "cinematography_plan.json").read_text(encoding="utf-8"))
    assert len(plan_data["hero_visual_hooks"]) == 2
    assert all(len(v) >= 3 for v in plan_data["hero_visual_hooks"].values())
    assert "blender_previz_routing" in plan_data

    # Verify Storyboard specs contain Katz staging + CAMERA_LEVEL_OPTICS_CUES + locked_frame_qc_checklist
    sb_data = json.loads((proj / "storyboard_specs.json").read_text(encoding="utf-8"))
    assert len(sb_data["shots"]) == 8
    assert any(s.get("katz_staging", {}).get("mode") in ("dirty_ots", "depth_two_shot", "depth_three_shot", "indirection", "silent_master") for s in sb_data["shots"])
    assert all(s.get("camera_level") for s in sb_data["shots"])
    assert all(s.get("locked_frame_qc_checklist") for s in sb_data["shots"])
    blender_sb_shots = [s for s in sb_data["shots"] if s.get("uses_blender_previz")]
    if blender_sb_shots:
        assert all(s.get("pa3_storyboard_prompt") for s in blender_sb_shots)

    # Verify 100% of compiled_prompts.json pass Step 3 Locked-Frame I2V policy!
    cp_data = json.loads((proj / "compiled_prompts.json").read_text(encoding="utf-8"))
    assert cp_data["locked_frame_step3_enforced"] is True
    assert cp_data["output_resolution"] == "1920x1080"
    for item in cp_data["shots"]:
        assert item["ref_images"] == []
        assert item["video_ref_mode"] == "i2v_first_frame"
        ff = _make_png(proj / item["first_frame"])
        val = validate_locked_frame_i2v_payload(
            ff,
            extra_ref_images=item["ref_images"],
            video_ref=None,
            prompt=item["prompt"],
        )
        assert val["ok"] is True, f"Shot {item['shot_id']} failed Locked-Frame Step-3 check: {val['errors']}"


def test_selective_previz_dry_run_separates_static_portraits_from_3d_shots(tmp_path: Path) -> None:
    proj = tmp_path / "previz_film"
    proj.mkdir(parents=True)
    contract = _build_multi_char_contract(num_shots=6)
    (proj / "production_contract.json").write_text(json.dumps(contract.to_dict(), indent=2), encoding="utf-8")
    compile_preprod_from_contract(proj)

    res = run_selective_previz(proj, dry_run=True)
    assert res["dry_run"] is True or res.get("skipped_all") is True
    if not res.get("skipped_all"):
        assert res["blender_shot_count"] >= 1
        assert "geometry_safety" in res
        assert len(res["geometry_safety"]) == res["blender_shot_count"]

    # Static close-up only plan -> skips Blender cleanly (`muse_pure_direct_all_skipped`)
    static_proj = tmp_path / "static_only"
    static_proj.mkdir(parents=True)
    static_plan = {
        "production_id": "static_only",
        "fps": 24,
        "shots": [
            {
                "shot_id": "SC01_SH001",
                "scene_id": "SC01",
                "shot_size": "close_up",
                "camera_movement": {"movement_id": "locked_off_static", "duration_frames": 96},
                "scene_context": "Quiet interior close-up portrait",
            }
        ],
    }
    (static_proj / "cinematography_plan.json").write_text(json.dumps(static_plan), encoding="utf-8")
    skip_res = run_selective_previz(static_proj, dry_run=False)
    assert skip_res["ok"] is True
    assert skip_res["skipped_all"] is True
    assert (static_proj / "00_previz" / "previz_manifest.json").is_file()


def test_muse_pool_wires_step2a_chains_aspect_ratio_bugfix_gate2_locked_frame_and_step4_inspect(tmp_path: Path) -> None:
    proj = tmp_path / "pool_guard_film"
    proj.mkdir(parents=True)

    # 1. Verify strict_aspect_ratio_lock: True no longer turns aspect_ratio into "True"
    ff = _make_png(proj / "01_storyboard" / "frames" / "SC01_SH001.png")
    cp_p = proj / "compiled_prompts.json"
    cp_p.write_text(
        json.dumps(
            {
                "strict_aspect_ratio_lock": True,
                "shots": [
                    {
                        "shot_id": "SC01_SH001",
                        "scene_id": "SC01",
                        "duration_sec": 4,
                        "first_frame": "01_storyboard/frames/SC01_SH001.png",
                        "prompt": (
                            "Animate strictly from this single locked start frame. "
                            "0% start balanced frame, 50% steady subject motion, 100% clean end frame. "
                            "Duration strictly 4 seconds, output resolution 1920x1080, ambient audio only."
                        ),
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    vid_jobs = load_manifest_jobs(cp_p, proj, media_kind="video")
    assert len(vid_jobs) == 1
    assert vid_jobs[0].aspect_ratio == "16:9"

    slots = provision_pool_accounts(count=2, profiles_root=tmp_path / "profiles", tabs_per_account=1)

    # 2. Step 2A unanchored AXIS_B MUST be blocked by validate_step2a_reference_spec_chains()
    bad_refs_p = proj / "bad_refs.json"
    bad_refs_p.write_text(
        json.dumps(
            {
                "location_references": [
                    {"location_id": "HALL", "filename": "REF_LOC_HALL_AXIS_A.png", "axis": "AXIS_A", "prompt": "Hall A."},
                    {"location_id": "HALL", "filename": "REF_LOC_HALL_AXIS_B.png", "axis": "AXIS_B", "prompt": "Hall B unanchored!"},
                ]
            }
        ),
        encoding="utf-8",
    )
    pool_basic = MultiAccountMusePool(slots=slots, mock_mode=True)
    with pytest.raises(PoolConsistencyError, match="validate_step2a_reference_spec_chains"):
        asyncio.run(pool_basic.run_manifest(bad_refs_p, proj, media_kind="ref"))

    # 3. Step 2C EP Gate 2 + Dept 4 QA guard
    strict_pool = MultiAccountMusePool(
        slots=slots,
        mock_mode=True,
        enforce_ep_gate2=True,
        enforce_locked_frame_policy=True,
        auto_inspect_step4=True,
    )
    with pytest.raises(PoolConsistencyError, match="STEP2C_BLOCKED_DEPT4_QA"):
        asyncio.run(strict_pool.run_manifest(cp_p, proj, media_kind="video"))

    # Seal Dept 4 Storyboard QA PASS -> still blocked until EP signs Gate 2
    save_storyboard_qa_report(
        proj,
        status="PASS",
        inspected_shot_ids=["SC01_SH001"],
        defects=[],
        reviewer_model="gemini-4-hydrogen-xhigh",
        authored_by="visual-qa",
        summary="PASS",
    )
    with pytest.raises(PoolConsistencyError, match="STEP2C_BLOCKED_EP_GATE2"):
        asyncio.run(strict_pool.run_manifest(cp_p, proj, media_kind="video"))

    # Sign EP Gate 2 -> Locked-Frame policy blocks bad prompt / extra ref, passes valid Step-3 prompt
    approve_ep_gate(proj, "storyboard_approved", approved_by="Producer Minh")
    bad_vid_job = MusePoolJob(
        shot_id="SC01_SH001",
        media_kind="video",
        prompt="Missing resolution and timeline markers.",
        out_path=str(proj / "03_raw_clips" / "SC01_SH001.mp4"),
        first_frame=str(ff),
        ref_images=[str(ff)],  # Forbidden extra ref in Step 3!
        duration_sec=4,
    )
    with pytest.raises(PoolConsistencyError, match="STEP2C_BLOCKED_LOCKED_FRAME_POLICY"):
        strict_pool.validate_pool_consistency([bad_vid_job], stage="2c_video", project_dir=proj)

    # Valid run succeeds AND triggers Step 4 automatic read-only inspection (`0%/50%/90%` frames)!
    ok_res = asyncio.run(strict_pool.run_manifest(cp_p, proj, media_kind="video"))
    assert ok_res["ok"] is True
    assert "SC01_SH001" in ok_res["step4_inspections"]
    insp = ok_res["step4_inspections"]["SC01_SH001"]
    assert insp.get("probe_source") == "ffprobe"
    assert insp.get("source_sha256")
    # Mock clip is 640x360 so Step 4 accurately flags deviation & extracts 0%/50%/90% frames without mutating source
    assert len(insp.get("inspection_frames") or {}) == 3
    assert Path(insp["video_path"]).is_file()


def test_audio_pipeline_render_master_protected_guard_and_strict_release_eval(tmp_path: Path) -> None:
    proj = tmp_path / "postprod_film"
    proj.mkdir(parents=True)
    contract = _build_multi_char_contract(num_shots=2, dur_f=48)
    (proj / "production_contract.json").write_text(json.dumps(contract.to_dict(), indent=2), encoding="utf-8")

    # Generate real offline 2.0s synthetic clips via FFmpeg
    for idx, sh in enumerate(contract.shots, start=1):
        _make_synth_clip(proj / "03_raw_clips" / f"{sh.shot_id}.mp4", duration_sec=2.0, freq_hz=220 + idx * 40)

    # 1. Dept 3.1 Audio Pipeline (loads SoundBlueprint + runs audit_cast_voice_consistency + syncs EDL!)
    compile_preprod_from_contract(proj)
    # Create an approved BGM WAV to prove Dept 3.1 -> 3.4 binds real approved BGM instead of synth fallback
    bgm_wav = proj / "04_audio" / "bgm_master.wav"
    bgm_wav.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            "ffmpeg", "-y", "-f", "lavfi", "-i",
            "aevalsrc=0.12*sin(2*PI*110*t)+0.06*sin(2*PI*220*t)*(0.5+0.5*sin(2*PI*0.18*t)):s=48000:d=4.5",
            "-ac", "2", "-c:a", "pcm_s16le", str(bgm_wav),
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    audio_res = run_audio_master_pipeline(proj, prefer_demucs=False, enable_seed_vc=False, strict_bgm=False)
    assert audio_res["ok"] is True
    assert audio_res["sound_blueprint_loaded"] is True
    assert audio_res["isolated_dialogue_count"] == 2
    assert audio_res["room_reverb_count"] == 2
    assert audio_res["edl_audio_sync"]["external_dialogue_tracks_used"] >= 1
    assert audio_res["edl_audio_sync"]["explicit_bgm_bound"] is True
    assert (proj / "04_audio" / "audio_pipeline_receipt.json").is_file()
    assert (proj / "04_audio" / "cast_voice_report.json").is_file()

    # 2. Dept 3.2 + 3.4 Master Render (SoundBlueprint + Dept 3.1 Room IR & BGM bound in EDL + spectral_ducking + OTIO/FCPXML/DCTL + Kodak 2383 Prestige)
    render_res = render_cinema_master(proj)
    assert render_res["ok"] is True
    assert render_res["sound_blueprint_applied"] is True
    assert render_res["external_dialogue_tracks_used"] >= 1
    assert render_res["explicit_bgm_bound"] is True
    assert render_res["spectral_ducking"] is True
    assert render_res["cinema_look_profile"] == "kodak_2383_prestige"
    # Verify EDL on disk genuinely binds processed Room-IR dialogue WAV + bgm_master.wav
    edl_json = json.loads(Path(render_res["edl_path"]).read_text(encoding="utf-8"))
    dlg_items = edl_json["tracks"]["dialogue"]["items"]
    assert any(it["metadata"].get("external_audio_overlay") and "dialogue_room_ir" in it["source_path"] for it in dlg_items)
    assert "bgm_master.wav" in edl_json["tracks"]["music"]["items"][0]["source_path"]
    master_p = Path(render_res["master_path"])
    assert master_p.is_file()
    assert Path(render_res["srt_path"]).is_file()
    assert Path(render_res["edl_path"]).is_file()
    assert Path(render_res["otio_path"]).is_file()
    assert Path(render_res["fcpxml_path"]).is_file()
    assert Path(render_res["resolve_grade_plan_path"]).is_file()

    # 3. Protected Master Immutability Guard
    protected_p = proj / "05_master" / "THE_DATE_THAT_CHANGED_EVERYTHING_MASTER.mp4"
    protected_p.write_bytes(b"protected")
    with pytest.raises(PermissionError, match="Refusing to overwrite protected approved master"):
        render_cinema_master(proj, out_path=protected_p)

    # 4. Dept 4A Strict Mode (Gate-4 Raw-Clip QC before Dept 3) & Dept 3.3 VFX Triage
    g4_strict = compute_next_department_dispatch(proj, strict_gate4_before_dept3=True)
    # Since master already exists here, test strict_gate4_before_dept3 on fresh raw-clips-only dir
    raw_only = tmp_path / "raw_only_strict"
    raw_only.mkdir()
    for fn in ("production_contract.json", "cinematography_plan.json", "compiled_prompts.json", "reference_specs.json", "storyboard_specs.json", "sound_blueprint.json"):
        (raw_only / fn).write_text((proj / fn).read_text(encoding="utf-8"), encoding="utf-8")
    approve_ep_gate(raw_only, "concept_approved", approved_by="Producer Minh")
    (raw_only / "00_references").mkdir()
    (raw_only / "00_references" / "REF_CHAR_ELENA.png").write_bytes(b"ref")
    (raw_only / "01_storyboard" / "frames").mkdir(parents=True)
    for sh in contract.shots:
        (raw_only / "01_storyboard" / "frames" / f"{sh.shot_id}.png").write_bytes(b"sb")
    save_storyboard_qa_report(raw_only, status="PASS", inspected_shot_ids=[s.shot_id for s in contract.shots])
    approve_ep_gate(raw_only, "storyboard_approved", approved_by="Producer Minh")
    (raw_only / "03_raw_clips").mkdir()
    (raw_only / "03_raw_clips" / "SC01_SH001.mp4").write_bytes(b"clip")
    assert compute_next_department_dispatch(raw_only, strict_gate4_before_dept3=True)["stage"] == "dept4_gate4_raw_qc"

    g4_res = run_gate4_clip_qc(proj, is_mock=True)
    assert g4_res["ok"] is True
    assert g4_res["clips_checked"] == 2
    assert Path(g4_res["visual_report_path"]).is_file()
    assert Path(g4_res["audio_report_path"]).is_file()
    vfx_res = run_vfx_triage_from_gate4(proj)
    assert vfx_res["ok"] is True
    assert vfx_res["gate4_report_present"] is True
    assert (proj / "03_repaired_clips" / "vfx_triage_receipt.json").is_file()
    vis_rep = json.loads(Path(g4_res["visual_report_path"]).read_text(encoding="utf-8"))
    aud_rep = json.loads(Path(g4_res["audio_report_path"]).read_text(encoding="utf-8"))
    assert len(vis_rep["atomic_clip_reports"]) == 2
    assert len(vis_rep["motion_qc_reports"]) == 2
    assert len(vis_rep["cinematography_reports"]) == 2
    assert len(vis_rep["lipsync_reports"]) == 2
    assert len(aud_rep["strict_audio_reports"]) == 2
    assert len(aud_rep["speech_qc_reports"]) == 2
    assert aud_rep["cast_voice_report"] is not None

    # 5. Dept 4 Strict Release Evaluation loads all Gate-4 reports + Master Validator & blocks blind approval
    rel_res = evaluate_project_release(proj, run_blackbox_if_missing=True)
    assert (proj / "06_qa_reports" / "release_decision.json").is_file()
    assert rel_res["master_conformance"] is not None
    # Must NOT be approved without human InspectionProofReceipt (`BLIND_APPROVAL_BLOCKED`)
    assert rel_res["approved"] is False

    # 6. Human-Only EP Gate 3 Inspection Receipt (rejects AI actor, accepts human EP)
    aud_ev = next((proj / "04_audio" / "dialogue_clean_48k").glob("*.wav"))
    vis_ev = _make_png(proj / "06_qa_reports" / "keyframe_strip.png")
    rec_res = sign_human_inspection_receipt(
        proj,
        inspected_by="Producer Minh",
        audio_files=[aud_ev],
        visual_files=[vis_ev],
    )
    assert rec_res["ok"] is True
    assert Path(rec_res["receipt_path"]).is_file()

    # Also verify CLI --evaluate-release-project works end-to-end
    rc_rel = cli_main.main(["--evaluate-release-project", str(proj)])
    assert rc_rel in (0, 2)


def test_dept2_preflight_and_gate2_storyboard_pack_end_to_end(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    proj = tmp_path / "dept2_pack_film"
    proj.mkdir(parents=True)
    contract = _build_multi_char_contract(num_shots=4)
    (proj / "production_contract.json").write_text(json.dumps(contract.to_dict(), indent=2), encoding="utf-8")
    compile_preprod_from_contract(proj)

    # Create distinct 16:9 character & location reference PNGs (so cast visual separation passes cleanly)
    _make_png(proj / "00_references" / "REF_CHAR_ELENA.png", size=(640, 360), color=(180, 40, 40))
    _make_png(proj / "00_references" / "REF_CHAR_NATHAN.png", size=(640, 360), color=(30, 140, 50))
    _make_png(proj / "00_references" / "REF_CHAR_MARCUS.png", size=(640, 360), color=(35, 60, 190))
    _make_png(proj / "00_references" / "REF_PROP_LEDGER.png", size=(640, 360), color=(190, 160, 50))
    _make_png(proj / "00_references" / "REF_LOC_BAKERY_INT_AXIS_A.png", size=(640, 360), color=(110, 80, 45))
    _make_png(proj / "00_references" / "REF_LOC_ALDER_STREET_AXIS_A.png", size=(640, 360), color=(40, 55, 95))

    # 1. Dept 2.1 5-Pillar Preflight (`--dept2-preflight`) MUST resolve relative paths -> APPROVED_FOR_BATCH
    # Use high-texture distinct images so sharpness >= 12.0 & cast visual separation both pass genuinely
    import numpy as np

    def _make_textured_png(path: Path, seed: int, rgb_bias: tuple[int, int, int]) -> Path:
        rng = np.random.default_rng(seed)
        arr = rng.integers(0, 90, size=(360, 640, 3), dtype=np.uint8)
        for ch_i, b in enumerate(rgb_bias):
            arr[:, :, ch_i] = np.clip(arr[:, :, ch_i].astype(np.int32) + b, 0, 255).astype(np.uint8)
        # Draw distinct high-contrast geometric signature per entity
        arr[40 + (seed * 25) % 180 : 120 + (seed * 25) % 180, 60 + (seed * 45) % 360 : 220 + (seed * 45) % 360] = [
            255 - rgb_bias[0],
            255 - rgb_bias[1],
            255 - rgb_bias[2],
        ]
        path.parent.mkdir(parents=True, exist_ok=True)
        Image.fromarray(arr, mode="RGB").save(path, format="PNG")
        return path

    _make_textured_png(proj / "00_references" / "REF_CHAR_ELENA.png", 1, (165, 25, 25))
    _make_textured_png(proj / "00_references" / "REF_CHAR_NATHAN.png", 2, (20, 155, 45))
    _make_textured_png(proj / "00_references" / "REF_CHAR_MARCUS.png", 3, (25, 45, 175))
    _make_textured_png(proj / "00_references" / "REF_PROP_LEDGER.png", 4, (170, 140, 35))
    _make_textured_png(proj / "00_references" / "REF_LOC_BAKERY_INT_AXIS_A.png", 5, (110, 75, 40))
    _make_textured_png(proj / "00_references" / "REF_LOC_ALDER_STREET_AXIS_A.png", 6, (40, 65, 110))

    pf = run_dept2_preflight(proj)
    assert Path(pf["decision_path"]).is_file()
    assert pf["decision"] == "APPROVED_FOR_BATCH", f"Preflight failed unexpectedly: {pf}"
    assert pf["ok"] is True

    # 2. Verify Step 2B auto-attaches Blender clean_t0.png + pa3_storyboard_prompt when 00_previz exists!
    sb_data = json.loads((proj / "storyboard_specs.json").read_text(encoding="utf-8"))
    blender_entry = next((s for s in sb_data["shots"] if s.get("uses_blender_previz")), None)
    if blender_entry is not None:
        t0_p = _make_png(proj / "00_previz" / "stills" / f"{blender_entry['shot_id']}_clean_t0.png")
        sb_jobs = load_manifest_jobs(proj / "storyboard_specs.json", proj, media_kind="image")
        b_job = next(j for j in sb_jobs if j.shot_id == blender_entry["shot_id"])
        assert b_job.metadata["blender_pa3_active"] is True
        assert Path(b_job.ref_images[0]).resolve() == t0_p.resolve()
        assert b_job.prompt == blender_entry["pa3_storyboard_prompt"]

    # 3. Verify EP Gate 1 (`concept_approved`) blocks Step 2A/2B when enforce_ep_gate1=True
    slots = provision_pool_accounts(count=2, profiles_root=tmp_path / "g1_profiles", tabs_per_account=1)
    g1_pool = MultiAccountMusePool(slots=slots, mock_mode=True, enforce_ep_gate1=True)
    with pytest.raises(PoolConsistencyError, match="STEP2AB_BLOCKED_EP_GATE1"):
        asyncio.run(g1_pool.run_manifest(proj / "reference_specs.json", proj, media_kind="ref"))
    approve_ep_gate(proj, "concept_approved", approved_by="Producer Minh")
    g1_res = asyncio.run(g1_pool.run_manifest(proj / "reference_specs.json", proj, media_kind="ref"))
    assert g1_res["ok"] is True

    # 4. Create 4 storyboard frames -> run Dept 2.1 -> 4.1 Gate-2 Prep (`--prepare-gate2`)
    for idx, sh in enumerate(contract.shots, start=1):
        _make_png(
            proj / "01_storyboard" / "frames" / f"{sh.shot_id}.png",
            size=(640, 360),
            color=(30 + idx * 35, 70 + idx * 15, 90),
        )
    rc_g2 = cli_main.main(["--prepare-gate2", "--project-dir", str(proj)])
    g2_out = json.loads(capsys.readouterr().out)
    assert rc_g2 in (0, 2)
    assert g2_out["frames_found"] == 4
    assert g2_out["camera_fit_checked"] == 4
    assert g2_out["pairwise_raccord_count"] == 3
    assert (proj / "01_storyboard" / "raccord_manifest.json").is_file()


def test_cli_end_to_end_smoke_and_auto_dispatch_commands(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    proj = tmp_path / "cli_film"
    proj.mkdir(parents=True)
    contract = _build_multi_char_contract(num_shots=4)
    cpath = proj / "production_contract.json"
    cpath.write_text(json.dumps(contract.to_dict(), indent=2), encoding="utf-8")

    # 1. Auto-dispatch wave1b prompt points to --compile-preprod
    d1b = compute_next_department_dispatch(proj)
    assert d1b["stage"] == "wave1b"
    assert "--compile-preprod" in d1b["auto_prompt"]

    # 2. CLI --validate-contract outputs Wave 5 dramaturgy audit
    rc_val = cli_main.main(["--validate-contract", str(cpath)])
    val_out = json.loads(capsys.readouterr().out)
    assert rc_val == 0
    assert "dramaturgy_audit" in val_out

    # 3. CLI --compile-preprod creates cinematography_plan + storyboard_specs + compiled_prompts
    rc_pre = cli_main.main(["--compile-preprod", "--project-dir", str(proj)])
    pre_out = json.loads(capsys.readouterr().out)
    assert rc_pre == 0
    assert pre_out["ok"] is True
    assert pre_out["shot_count"] == 4

    # 4. CLI --run-previz --dry-run
    rc_pv = cli_main.main(["--run-previz", "--project-dir", str(proj), "--dry-run"])
    pv_out = json.loads(capsys.readouterr().out)
    assert rc_pv == 0
    assert pv_out["ok"] is True

    # 5. CLI --validate-contract --plan-json runs variety + FM-18 audits
    rc_val2 = cli_main.main(["--validate-contract", str(cpath), "--plan-json", str(proj / "cinematography_plan.json")])
    val2_out = json.loads(capsys.readouterr().out)
    assert rc_val2 == 0
    assert val2_out["variety_audit"] is not None
    assert val2_out["fm18_audit"]["ok"] is True


def test_16_shot_director_auto_balances_camera_angles_scale_extremes_and_3wave_refs(tmp_path: Path) -> None:
    """Proves Conflict #3 & #6 fixes: 16-shot multi-char film passes <=65% eye_level, wide+CU extremes, 180-deg Axis A/B, and auto-bootstrapped 3-wave reference_specs.json."""
    proj = tmp_path / "sixteen_shot_film"
    proj.mkdir(parents=True)
    contract = _build_multi_char_contract(num_shots=16)
    (proj / "production_contract.json").write_text(json.dumps(contract.to_dict(), indent=2), encoding="utf-8")

    res = compile_preprod_from_contract(proj)
    assert res["ok"] is True
    assert res["variety_status"] == "PASS", f"Expected PASS variety on 16-shot film, got {res['variety_status']} {res['variety_issue_codes']}"
    assert res["reference_specs_auto_bootstrapped"] is True
    assert res["step2a_ref_chain_report"]["ok"] is True
    assert (proj / "reference_specs.json").is_file()

    plan = json.loads((proj / "cinematography_plan.json").read_text(encoding="utf-8"))
    eye_ratio = sum(1 for s in plan["shots"] if s["camera_level"] == "eye_level") / len(plan["shots"])
    assert eye_ratio <= 0.65, f"eye_level ratio {eye_ratio:.2%} exceeded 65%"
    sizes = {s["shot_size"] for s in plan["shots"]}
    assert sizes & {"wide", "extreme_wide", "establishing"}, f"Missing wide scale anchor: {sizes}"
    assert sizes & {"close_up", "extreme_close_up", "insert"}, f"Missing close-up scale anchor: {sizes}"

    # Verify alternating 180-degree Axis A / Axis B location refs across dialogue turns
    sb = json.loads((proj / "storyboard_specs.json").read_text(encoding="utf-8"))
    loc_refs_used = {rp for s in sb["shots"] for rp in s.get("visible_reference_paths", []) if "REF_LOC_" in rp}
    assert any("_AXIS_A.png" in r for r in loc_refs_used)
    assert any("_AXIS_B.png" in r for r in loc_refs_used)
    assert not any("REF_LOC_LOC_" in r for r in loc_refs_used)

    # Verify Round-2 fixes: screen_insert skipped by muse_pool, zero UNCLOSED_QUOTE on ['DL001'] + contractions
    si_manifest = proj / "screen_insert_manifest.json"
    si_manifest.write_text(
        json.dumps(
            {
                "shots": [
                    {"shot_id": "SC01_SH001", "prompt": "Phone SMS close-up", "execution_route": "screen_insert"},
                    {"shot_id": "SC01_SH002", "prompt": "Live action shot", "execution_route": "ai_video"},
                ]
            }
        ),
        encoding="utf-8",
    )
    loaded_si = load_manifest_jobs(si_manifest, proj, media_kind="video")
    assert [j.shot_id for j in loaded_si] == ["SC01_SH002"]

    from studio.cinematography.prompt_compiler import _has_unclosed_quote

    assert _has_unclosed_quote("Active speaker ['DL001']. \"Please—don't lock it, you're 5'10\" tall.\"") is False
    assert _has_unclosed_quote("Active speaker ['DL001']. Sign reads 'ALDER BAKERY") is True


def test_round3_screen_insert_auto_synthesis_vfx_defect_mapping_and_sound_blueprint_pockets(tmp_path: Path) -> None:
    """Proves Round-3 fixes:
    1. `sound_blueprint.json` auto-generated in Dept 1 carries pre-computed dramatic silence pockets.
    2. `execution_route == 'screen_insert'` shots skipped by Muse AI are auto-synthesized cleanly via `screen_inserts.py` before EDL/Master.
    3. `run_vfx_triage_from_gate4()` expands each Gate-4 `issue_codes` entry into canonical `defect_code` mapped to real repair engines (never UNKNOWN_DEFECT).
    """
    proj = tmp_path / "round3_film"
    proj.mkdir(parents=True)
    contract = _build_multi_char_contract(num_shots=8)
    (proj / "production_contract.json").write_text(json.dumps(contract.to_dict(), indent=2), encoding="utf-8")

    # 1. SoundBlueprint sealed at Dept 1 already carries dramatic silence pockets
    compile_preprod_from_contract(proj)
    bp = load_sound_blueprint(proj, expected_contract_hash=contract.contract_hash(), verify_digest=True)
    assert len(bp.silence_pockets) >= 1, "Expected pre-computed dramatic silence pocket in Dept 1 SoundBlueprint"

    # 2. Mark SC01_SH001 as `screen_insert` in compiled_prompts.json -> `_load_or_build_edl` auto-renders MP4 cleanly!
    cp_p = proj / "compiled_prompts.json"
    cp_raw = json.loads(cp_p.read_text(encoding="utf-8"))
    cp_raw["shots"][0]["execution_route"] = "screen_insert"
    cp_raw["shots"][0]["screen_insert"] = {
        "kind": "phone_notification",
        "title": "INCOMING MESSAGE",
        "body": "DO NOT SIGN BEFORE DAWN",
        "duration_sec": 2.0,
    }
    cp_p.write_text(json.dumps(cp_raw, indent=2), encoding="utf-8")

    from studio.workflow_runner import _ensure_screen_insert_clips

    rendered = _ensure_screen_insert_clips(proj, contract)
    assert rendered == ["SC01_SH001"]
    assert (proj / "03_raw_clips" / "SC01_SH001.mp4").is_file()

    # 3. Gate-4 findings with FROZEN_SHOT_DETECTED + SPLICE_JUMPCUT_DETECTED map to real repair actions (zero UNKNOWN_DEFECT)
    qa_dir = proj / "06_qa_reports"
    qa_dir.mkdir(parents=True, exist_ok=True)
    (qa_dir / "atomic_clip_reports.json").write_text(
        json.dumps(
            {
                "atomic_clip_reports": {
                    "SC01_SH001": {"ok": False, "issue_codes": ["FROZEN_SHOT_DETECTED", "SPLICE_JUMPCUT_DETECTED"]},
                },
                "lipsync_reports": {
                    "SC01_SH001": {"status": "FAIL", "findings": ["mouth drift"]},
                },
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    triage = run_vfx_triage_from_gate4(proj)
    assert triage["ok"] is True
    assert triage["status"] == "REPAIRS_PLANNED"
    actions = triage["repair_plan"].get("actions") or []
    codes_mapped = {a.get("defect_code") for a in actions}
    assert {"FROZEN_SHOT_DETECTED", "SPLICE_JUMPCUT_DETECTED", "LIPSYNC_MISMATCH"}.issubset(codes_mapped)
    assert all(a.get("defect_code") != "UNKNOWN_DEFECT" for a in actions)
    # Confirm real engines routed (unfreeze/rife/lipsync), NOT generic manual fallback!
    action_names = {a.get("action") for a in actions}
    assert "REGEN_REQUIRED" not in action_names



