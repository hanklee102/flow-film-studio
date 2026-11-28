"""Offline deterministic tests for Blender 3D Previz, Q4 Routing, Q6 Locks & A/B Probe."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import cv2
import numpy as np
from PIL import Image
import pytest

from studio.blender_previz import (
    BlenderPrevizConfig,
    CLIP_DECISION_OPTIONS,
    LOCKED_FRAME_CHECKLIST_ITEMS,
    PrevizRoutingReport,
    ShotRouteDecision,
    audit_previz_geometry_safety,
    build_ab_probe_manifest,
    build_blender_render_script,
    build_contained_blender_env,
    build_geometry_rescue_spec,
    build_locked_frame_i2v_prompt,
    build_locked_frame_qc_checklist,
    build_muse_pa3_storyboard_prompt,
    classify_selective_blender_routes,
    classify_storyboard_routes,
    compile_blender_camera_motion_prose,
    compile_plan_to_3d_specs,
    compile_shot_3d_spec,
    evaluate_blender_video_ref_adherence,
    inspect_locked_frame_video_clip,
    shot_requires_blender,
    validate_locked_frame_i2v_payload,
)
from studio.cinematography.movement_registry import CAMERA_MOVEMENT_REGISTRY
from studio.dept_handoff import (
    HandoffIntegrityError,
    check_single_writer_permission,
    save_storyboard_qa_report,
    verify_storyboard_qa_report,
)
from studio.muse_pool import (
    MultiAccountMusePool,
    MuseAccountSlot,
    MusePoolJob,
    PoolConsistencyError,
    load_manifest_jobs,
)


def _make_png(path: Path, rgb: tuple[int, int, int] = (45, 115, 85), noisy: bool = False) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    if noisy:
        rng = np.random.default_rng(42)
        arr = np.clip(
            np.asarray(rgb, dtype=np.int16)[None, None, :] + rng.integers(-35, 36, size=(180, 320, 3)),
            0,
            255,
        ).astype(np.uint8)
        Image.fromarray(arr, mode="RGB").save(path, format="PNG")
    else:
        Image.new("RGB", (320, 180), color=rgb).save(path, format="PNG")
    return path


def _make_synthetic_pan_mp4(path: Path, *, shift_x: float = 4.0, monochrome: bool = False, n_frames: int = 24) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    fourcc = cv2.VideoWriter_fourcc(*"mp4v")
    writer = cv2.VideoWriter(str(path), fourcc, 24.0, (320, 180))
    rng = np.random.default_rng(7)
    base = np.zeros((180, 480, 3), dtype=np.uint8)
    if monochrome:
        base[:, :] = (110, 110, 110)
        cv2.rectangle(base, (120, 40), (200, 140), (130, 130, 130), -1)
    else:
        base[:, :, 0] = rng.integers(30, 120, size=(180, 480))
        base[:, :, 1] = rng.integers(70, 190, size=(180, 480))
        base[:, :, 2] = rng.integers(120, 230, size=(180, 480))
        for x in range(20, 460, 40):
            cv2.rectangle(base, (x, 20), (x + 18, 160), (25, 160, 220), -1)
    for i in range(n_frames):
        ox = int(max(0, min(159, round(i * shift_x))))
        frame = base[:, ox : ox + 320].copy()
        writer.write(frame)
    writer.release()
    assert path.is_file() and path.stat().st_size > 256
    return path


def test_contained_blender_env_stays_inside_cache_root(tmp_path: Path) -> None:
    cache = tmp_path / "d_blender_cache"
    env = build_contained_blender_env(cache, base_env={"PATH": "X"})
    for key in ("TEMP", "TMP", "TMPDIR", "BLENDER_USER_CONFIG", "BLENDER_USER_SCRIPTS", "BLENDER_USER_DATAFILES"):
        assert str(cache.resolve()) in env[key]
        assert Path(env[key]).is_dir()


def test_q4_aggressive_storyboard_cut_and_pa3_fallback() -> None:
    shots = []
    for sc_idx in (1, 2):
        for k in range(1, 11):
            shots.append(
                {
                    "shot_id": f"SC0{sc_idx}_SH{k:03d}",
                    "scene_id": f"SC0{sc_idx}",
                    "shot_size": "insert" if k == 6 else ("dirty_ots" if k % 2 == 0 else "medium_close_up"),
                    "story_beat": "Close look at phone screen timestamp 01:14 AM" if k == 6 else "Heated family negotiation",
                    "camera_continuity": {
                        "axis_side": "right_of_axis" if k in (4, 8) else "left_of_axis",
                    },
                }
            )

    pa1 = classify_storyboard_routes(shots, pa1_enabled=True, preferred_guide_pass="clean")
    assert pa1.mode == "PA1_BLENDER_VIDEO_REF"
    assert pa1.total_shots == 20
    # Per scene: 1 Axis A + 1 Axis B + 1 insert = 3 anchors/scene -> 6/20 photoreal, 14/20 (70%) blender_video_ref
    assert pa1.photoreal_storyboard_shots == 6
    assert pa1.blender_video_ref_shots == 14
    assert pa1.storyboard_cut_ratio == pytest.approx(0.70, abs=1e-3)

    pa3 = classify_storyboard_routes(shots, pa1_enabled=False)
    assert pa3.mode == "PA3_BLENDER_GUIDED_STORYBOARD"
    assert pa3.blender_video_ref_shots == 0
    assert pa3.photoreal_storyboard_shots == 20
    assert any(d.route == "blender_guided_storyboard" for d in pa3.decisions)


def test_compile_shot_3d_spec_covers_all_74_movements_and_fm18_ots() -> None:
    for mid in sorted(CAMERA_MOVEMENT_REGISTRY.keys()):
        sp = compile_shot_3d_spec(
            {
                "shot_id": f"TEST_{mid}",
                "scene_id": "SC01",
                "shot_size": "dirty_ots" if mid == "slow_push_in" else "medium_wide",
                "camera_level": "slightly_low",
                "emotion": "power_shift",
                "emotion_intensity": 0.85,
                "active_speaker_id": "JULIAN",
                "visible_characters": ["JULIAN", "NAOMI"],
                "camera_movement": {"movement_id": mid, "duration_frames": 96},
                "lens": {"focal_length_feel": "24mm_wide"},
                "camera_continuity": {
                    "axis_side": "left_of_axis",
                    "staging_pattern": "L",
                    "staging_position": 4,
                    "mobile_staging": (mid == "micro_slider_right"),
                },
                "scene_context": "Oak Bluffs dining room table evening",
            }
        )
        assert sp.camera.movement_id == mid
        assert sp.duration_frames == 96
        assert sp.has_table_block is True
        if mid == "slow_push_in":
            assert any(m.mouth_occluded_fm18 for m in sp.mannequins)
            assert sp.has_foreground_parallax is True
        if mid == "micro_slider_right":
            # Active hero moves in mobile_staging
            assert sp.mannequins[0].start_pos != sp.mannequins[0].end_pos

    script_src = build_blender_render_script()
    assert "BLENDER_EEVEE_NEXT" in script_src
    assert "use_pass_mist" in script_src


def test_q6_muse_pool_triple_lock_and_mock_dispatch(tmp_path: Path) -> None:
    guide_mp4 = _make_synthetic_pan_mp4(tmp_path / "00_previz" / "clean" / "SC02_SH012_clean.mp4")
    anchor_png = _make_png(tmp_path / "00_references" / "REF_LOC_DINING_ROOM_AXIS_A.png", noisy=True)
    char_png = _make_png(tmp_path / "00_references" / "REF_CHAR_JULIAN.png", noisy=True)

    slots = [
        MuseAccountSlot(slot_id=f"muse_{i}", name=f"M{i}", profile_dir=str(tmp_path / f"p{i}"))
        for i in range(1, 5)
    ]
    pool = MultiAccountMusePool(slots=slots, mock_mode=True, require_first_frame_for_i2v=True)

    # Missing scene_anchor_image MUST be blocked by Q6 consistency guard
    bad_job = MusePoolJob(
        shot_id="SC02_SH012",
        media_kind="video",
        prompt="Dirty OTS test",
        out_path=str(tmp_path / "03_raw_clips" / "SC02_SH012.mp4"),
        video_ref_mode="blender_clean_mp4",
        video_ref=str(guide_mp4),
        scene_anchor_image=None,
        ref_images=[str(char_png)],
        duration_sec=2,
    )
    with pytest.raises(PoolConsistencyError, match="Scene Anchor"):
        pool.validate_pool_consistency([bad_job], stage="2c_video")

    # Complete triple lock [Guide MP4 + Scene Anchor PNG + Char Ref PNG] passes & runs cleanly
    good_job = MusePoolJob(
        shot_id="SC02_SH012",
        media_kind="video",
        prompt="Dirty OTS test",
        out_path=str(tmp_path / "03_raw_clips" / "SC02_SH012.mp4"),
        video_ref_mode="blender_clean_mp4",
        video_ref=str(guide_mp4),
        scene_anchor_image=str(anchor_png),
        ref_images=[str(char_png)],
        duration_sec=2,
    )
    chk = pool.validate_pool_consistency([good_job], stage="2c_video")
    assert chk["ok"] is True
    assert chk["video_ref_locks"] == 1

    res = asyncio.run(pool.run_jobs([good_job], project_dir=tmp_path, stage="2c_video", build_contact_strip=False))
    assert res["ok"] is True
    assert res["succeeded"] == 1
    assert Path(good_job.out_path).is_file()


def test_q6_dept_handoff_single_writer_and_dual_layer_gate2(tmp_path: Path) -> None:
    # Single-writer ownership: 1.5 previz-artist owns 00_previz/* exclusively; 1.2, 2.2, 4.1 & legacy qa-inspector cannot write it
    ok_previz, _ = check_single_writer_permission("previz-artist", "00_previz/previz_manifest.json")
    ok_dp, _ = check_single_writer_permission("director-dp", "00_previz/previz_manifest.json")
    ok_gen, _ = check_single_writer_permission("gen-operator", "00_previz/previz_manifest.json")
    ok_vqa, _ = check_single_writer_permission("visual-qa", "00_previz/previz_manifest.json")
    ok_qa_legacy, _ = check_single_writer_permission("qa-inspector", "00_previz/previz_manifest.json")
    assert ok_previz is True
    assert ok_dp is False
    assert ok_gen is False
    assert ok_vqa is False
    assert ok_qa_legacy is False

    # Setup 2 photoreal anchors in 01_storyboard/frames + 5 previz shots in 00_previz/previz_manifest.json
    _make_png(tmp_path / "01_storyboard" / "frames" / "SC01_SH001.png")
    _make_png(tmp_path / "01_storyboard" / "frames" / "SC01_SH004.png")
    previz_manifest = tmp_path / "00_previz" / "previz_manifest.json"
    previz_manifest.parent.mkdir(parents=True, exist_ok=True)
    previz_shots = [{"shot_id": f"SC01_SH{i:03d}"} for i in range(1, 6)]
    previz_manifest.write_text(json.dumps({"shots": previz_shots}), encoding="utf-8")

    # Partial previz inspection blocked
    with pytest.raises(HandoffIntegrityError, match="GATE2_PREVIZ_BLIND_QA_BLOCKED"):
        save_storyboard_qa_report(
            tmp_path,
            status="PASS",
            inspected_shot_ids=["SC01_SH001", "SC01_SH004"],
            previz_inspected_shot_ids=["SC01_SH001", "SC01_SH002"],
            reviewer_model="gemini-4-hydrogen-xhigh",
        )

    # Full 2-layer inspection passes and satisfies expected_shot_count=5 (full film shot count!)
    rep = save_storyboard_qa_report(
        tmp_path,
        status="PASS",
        inspected_shot_ids=["SC01_SH001", "SC01_SH004"],
        previz_inspected_shot_ids=[f"SC01_SH{i:03d}" for i in range(1, 6)],
        reviewer_model="gemini-4-hydrogen-xhigh",
    )
    assert rep["gate2_mode"] == "previz_hybrid_dual_layer"
    ok, reason, _ = verify_storyboard_qa_report(tmp_path, expected_shot_count=5)
    assert ok is True and reason == "PASS"

    # Mutating previz_manifest.json immediately invalidates Gate 2 PASS!
    previz_manifest.write_text(json.dumps({"shots": previz_shots, "edited": True}), encoding="utf-8")
    ok2, reason2, _ = verify_storyboard_qa_report(tmp_path, expected_shot_count=5)
    assert ok2 is False and reason2 == "GATE2_PREVIZ_QA_STALE_MANIFEST"


def test_adherence_evaluator_and_ab_probe_manifest(tmp_path: Path) -> None:
    guide = _make_synthetic_pan_mp4(tmp_path / "guide.mp4", shift_x=4.0, monochrome=True)
    good_render = _make_synthetic_pan_mp4(tmp_path / "good.mp4", shift_x=4.0, monochrome=False)
    grey_bleed = _make_synthetic_pan_mp4(tmp_path / "bleed.mp4", shift_x=4.0, monochrome=True)
    anchor = _make_png(tmp_path / "anchor.png", rgb=(175, 130, 75), noisy=True)

    r_good = evaluate_blender_video_ref_adherence(good_render, guide, anchor)
    assert r_good["ok"] is True
    assert r_good["camera_flow_cosine"] >= 0.80
    assert r_good["greybox_bleed_risk"] == "LOW"

    r_bleed = evaluate_blender_video_ref_adherence(grey_bleed, guide, anchor)
    assert r_bleed["greybox_bleed_risk"] == "HIGH"
    assert r_bleed["adherence_pass"] is False

    # Build Q7 3x2=6-run A/B manifest and confirm `load_manifest_jobs` ingests all 6 runs cleanly
    c_vid = _make_synthetic_pan_mp4(tmp_path / "c.mp4", monochrome=True)
    d_vid = _make_synthetic_pan_mp4(tmp_path / "d.mp4", monochrome=True)
    char_png = _make_png(tmp_path / "char.png")
    previz = {
        "shots": [
            {"shot_id": f"P{i}", "scene_id": "SC02", "duration_sec": 4.0, "videos": {"clean": str(c_vid), "depth": str(d_vid)}}
            for i in (1, 2, 3)
        ]
    }
    shot_cfgs = [
        {"shot_id": f"P{i}", "scene_id": "SC02", "scene_anchor_image": str(anchor), "character_refs": [str(char_png)], "prompt": f"Shot {i}"}
        for i in (1, 2, 3)
    ]
    ab = build_ab_probe_manifest(previz, shot_cfgs, tmp_path / "probe")
    assert ab["total_runs"] == 6
    loaded = load_manifest_jobs(tmp_path / "probe" / "probe_6run_manifest.json", tmp_path, media_kind="video")
    assert len(loaded) == 6
    assert {j.video_ref_mode for j in loaded} == {"blender_clean_mp4", "blender_depth_mp4"}


def test_pa3_stills_only_default_and_role_separated_storyboard_prompt() -> None:
    cfg = BlenderPrevizConfig()
    assert cfg.enabled is False  # Opt-in only for flow_film_studio (disabled by default)
    assert cfg.pa3_stills_only is True
    assert cfg.render_depth is False

    sp = compile_shot_3d_spec(
        {
            "shot_id": "SC02_SH009",
            "scene_id": "SC02",
            "shot_size": "medium_wide",
            "camera_level": "eye_level",
            "emotion": "rising_tension",
            "emotion_intensity": 0.78,
            "visible_characters": ["ARTHUR", "NAOMI"],
            "camera_movement": {"movement_id": "foreground_reveal", "duration_frames": 144},
            "lens": {"focal_length_feel": "24mm_wide"},
            "camera_continuity": {"axis_side": "left_of_axis", "lighting_direction": "key_left_soft_warm"},
            "scene_context": "Oak Bluffs dining room table evening",
        }
    )
    # True Reveal geometry: controlled <= 0.80m lateral travel (no excessive 1.40m occlusion sweep)
    lateral_travel_m = abs(sp.camera.end_loc[0] - sp.camera.start_loc[0])
    assert 0.50 <= lateral_travel_m <= 0.80

    prose = compile_blender_camera_motion_prose(sp)
    assert "24mm" in prose
    assert "lateral dolly reveal" in prose
    assert "warm amber tungsten" in prose
    # 2D screen-space parallax & true-reveal rules enforced; 3D world vectors strictly removed
    assert "screen-left" in prose.lower()
    assert "out of frame" in prose.lower()
    assert "preserve exact frame-0" in prose.lower()
    assert "no pan, no tilt, no zoom" in prose.lower()
    for forbidden_tok in ("dx=", "dy=", "dz=", "Blender vector", "->"):
        assert forbidden_tok not in prose

    sb_prompt = build_muse_pa3_storyboard_prompt(
        sp,
        blender_still_filename="SC02_SH009_clean_t0.png",
        location_ref_filename="REF_LOC_DINING_ROOM_AXIS_A.png",
        character_ref_map={"ARTHUR": "REF_CHAR_ARTHUR.png", "NAOMI": "REF_CHAR_NAOMI.png"},
        scene_action_description="Arthur and Naomi sit across the mahogany dining table.",
    )
    assert "MANDATORY PER-IMAGE ROLE SEPARATION" in sb_prompt
    assert "SC02_SH009_clean_t0.png" in sb_prompt
    assert "REF_LOC_DINING_ROOM_AXIS_A.png" in sb_prompt
    assert "REF_CHAR_ARTHUR.png" in sb_prompt
    assert "REF_CHAR_NAOMI.png" in sb_prompt
    assert "STRICTLY FORBIDDEN to copy its grey clay" in sb_prompt

    from studio.muse import MusePage

    wrapped = MusePage.build_hatch_image_prompt(
        sb_prompt,
        out_filename="SC02_SH009.png",
        ref_count=4,
        has_blender_layout_ref=True,
    )
    assert "CRITICAL ROLE SEPARATION" in wrapped
    assert "NEVER copy its grey clay/mannequin/3D look" in wrapped


def test_screenspace_parallax_and_true_reveal_grammar_in_prompt_compiler() -> None:
    from studio.cinematography import (
        CameraContinuitySpec,
        CameraMovementInstruction,
        CinematicShotSpec,
        GenerationPolicySpec,
        LensSpec,
        ShotAudioSpec,
        compile_cinematic_muse_prompt,
        compile_screenspace_parallax_clause,
    )

    def _mk_shot(mid: str, *, shot_size: str = "medium_wide", screen_dir: str = "left_to_right") -> CinematicShotSpec:
        return CinematicShotSpec(
            shot_id=f"SC02_{mid.upper()}",
            scene_id="SC02",
            story_beat="Quiet dinner table realization",
            scene_context="INT. Warm mahogany coastal dining room with framed maritime painting.",
            acting_direction="Arthur sits composed while Naomi listens silently.",
            emotion="rising_tension",
            emotion_intensity=0.65,
            active_speaker_id=None,
            visible_characters=["ARTHUR", "NAOMI"],
            silent_characters=["ARTHUR", "NAOMI"],
            dialogue_line_ids=[],
            shot_size=shot_size,
            camera_level="eye_level",
            camera_movement=CameraMovementInstruction.from_registry(mid, duration_frames=144),
            lens=LensSpec(focal_length_feel="24mm_wide" if shot_size == "medium_wide" else "50mm_natural", focus_target="ARTHUR"),
            camera_continuity=CameraContinuitySpec(
                axis_side="left_of_axis",
                eyeline_direction="camera_right",
                screen_direction=screen_dir,
                lighting_direction="warm_sconce_key_left",
                background_landmark="framed sailing ship painting on wood paneling",
            ),
            audio=ShotAudioSpec(audio_mode="reaction_silent", dialogue_text=""),
            generation_policy=GenerationPolicySpec(provider="muse_video_default"),
        )

    # 1. Foreground Reveal -> True Reveal (clears OUT of frame in screen-space, opposite camera side)
    sh_fg_r = _mk_shot("foreground_reveal", screen_dir="left_to_right")
    cl_fg_r_compact = compile_screenspace_parallax_clause(sh_fg_r, compact=True)
    cl_fg_r_full = compile_screenspace_parallax_clause(sh_fg_r, compact=False)
    assert "camera-right" in cl_fg_r_compact and "screen-left" in cl_fg_r_compact
    assert "out of frame" in cl_fg_r_compact and "no pan/tilt/zoom" in cl_fg_r_compact
    assert len(cl_fg_r_compact.split()) <= 34
    assert "true reveal" in cl_fg_r_full.lower() and "never spawn a second foreground column" in cl_fg_r_full.lower()

    # Reverse screen direction -> mirrors cleanly to camera-left / screen-right!
    sh_fg_l = _mk_shot("foreground_reveal", screen_dir="right_to_left")
    cl_fg_l = compile_screenspace_parallax_clause(sh_fg_l, compact=True)
    assert "camera-left" in cl_fg_l and "screen-right" in cl_fg_l and "right edge" in cl_fg_l

    # 2. Lateral sliders & trucks enforce explicit camera/background opposite directions
    assert "camera-right" in compile_screenspace_parallax_clause(_mk_shot("micro_slider_right"), compact=True)
    assert "screen-left" in compile_screenspace_parallax_clause(_mk_shot("micro_slider_right"), compact=True)
    assert "camera-left" in compile_screenspace_parallax_clause(_mk_shot("truck_left"), compact=True)
    assert "screen-right" in compile_screenspace_parallax_clause(_mk_shot("truck_left"), compact=True)

    # 3. End-to-end compile_cinematic_muse_prompt (both compact <300 words and 13-section full mode)
    for mid, sz in (
        ("foreground_reveal", "medium_wide"),
        ("depth_reveal", "medium_wide"),
        ("micro_slider_right", "medium_close_up"),
        ("truck_left", "medium"),
        ("slow_push_in", "medium"),
        ("locked_off_static", "medium_close_up"),
        ("over_the_shoulder_tracking", "over_the_shoulder"),
    ):
        shot = _mk_shot(mid, shot_size=sz)
        comp_full = compile_cinematic_muse_prompt(shot, compact_muse_mode=False)
        comp_compact = compile_cinematic_muse_prompt(shot, compact_muse_mode=True)

        assert comp_full.contradictions == [], f"{mid} full contradictions: {comp_full.contradictions}"
        assert comp_compact.contradictions == [], f"{mid} compact contradictions: {comp_compact.contradictions}"
        assert comp_compact.word_count < 300, f"{mid} compact prompt exceeded 300 words: {comp_compact.word_count}"
        assert "Screen-Space Parallax Lock:" in comp_full.sections["7_CAMERA_MOVEMENT_GEOMETRY"]
        assert "Screen-Space Motion:" in comp_compact.full_prompt

        # First 80 words of compact prompt MUST preserve all 4 high-attention visual lead markers
        first_80 = " ".join(comp_compact.full_prompt.split()[:80]).lower()
        assert "camera movement:" in first_80
        assert "shot size & angle:" in first_80
        assert "3-layer depth:" in first_80
        assert "chiaroscuro lighting:" in first_80

        # Zero unreadable 3D vectors or raw arrows leaked into I2V prompts
        for bad in ("dx=", "dy=", "dz=", "->"):
            assert bad not in comp_compact.full_prompt
            assert bad not in comp_full.sections["7_CAMERA_MOVEMENT_GEOMETRY"]

    # Negative constraints include anti-crop-in & anti-duplicate-column lock on reveal/lateral moves
    comp_fg = compile_cinematic_muse_prompt(sh_fg_r, compact_muse_mode=False)
    assert "no unexpected Frame-0 crop-in" in comp_fg.negative_prompt
    assert "no duplicate foreground columns" in comp_fg.negative_prompt


# =============================================================================
# Selective Blender Pre-Production Routing & Geometry Rescue Loop Tests
# =============================================================================


def test_selective_blender_use_cases_all_4_triggers() -> None:
    # Case 1A: Complex perspective environments (streets, cities, historic stone buildings, corridors, plazas)
    for sz in ("wide", "establishing", "full_shot", "two_shot", "three_shot", "medium_wide", "dirty_ots"):
        needs, reason = shot_requires_blender(
            {
                "shot_id": f"SC01_{sz.upper()}",
                "scene_id": "SC01",
                "shot_size": sz,
                "scene_context": "EXT. Rainy city street with historic stone buildings",
                "camera_movement": "locked_off_static",
            }
        )
        assert needs is True, f"Expected Blender=True for complex street shot_size={sz}, got reason={reason}"
        assert "complex_perspective_shot" in reason

    # Ordinary indoor dialogue room with static camera (even wide/two_shot/dirty_ots!) MUST SKIP Blender -> muse_pure_direct!
    for sz in ("wide", "medium_wide", "full_shot", "two_shot", "dirty_ots", "medium"):
        needs_ord, reason_ord = shot_requires_blender(
            {
                "shot_id": f"ORD_{sz.upper()}",
                "scene_id": "SC99",
                "shot_size": sz,
                "scene_context": "INT. Warm mahogany dining room with family seated at table",
                "visible_characters": ["ARTHUR", "NAOMI"],
                "camera_movement": "locked_off_static",
            },
            scene_shot_counts={"SC99": 8},
        )
        assert needs_ord is False, f"Ordinary static indoor {sz} must skip Blender, got True ({reason_ord})"

    # Case 1B: Precision 3D camera motions (even on close-up / medium framing)
    for mv in (
        "slow_push_in",
        "push-in",
        "dolly_in",
        "dolly_out",
        "orbit_180",
        "partial_orbit",
        "arc_shot",
        "tracking_forward",
        "truck_left",
        "crane_up",
        "parallax_movement",
        "pedestal_up",
        "steadicam_follow",
        "foreground_reveal",
        "whip_pan",
        "boom_up",
        "jib_reveal",
    ):
        needs, reason = shot_requires_blender(
            {
                "shot_id": f"SC02_{mv}",
                "scene_id": "SC02",
                "shot_size": "medium_close_up",
                "camera_movement": {"movement_id": mv},
            }
        )
        assert needs is True, f"Expected Blender=True for precision movement={mv}, got reason={reason}"
        assert "precision_camera_motion" in reason

    # Case 2: Explicit complex blocking (`mobile_staging=True`)
    needs_mob, reason_mob = shot_requires_blender(
        {
            "shot_id": "SC03_MOB",
            "scene_id": "SC03",
            "shot_size": "medium",
            "camera_movement": "locked_off_static",
            "visible_characters": ["ARTHUR"],
            "camera_continuity": {"mobile_staging": True},
        }
    )
    assert needs_mob is True and "mobile_staging" in reason_mob

    # Case 3: Multi-shot spatial consistency (>= 3 shots in complex street/corridor/hallway/ballroom architecture)
    needs_multi, reason_multi = shot_requires_blender(
        {
            "shot_id": "SC04_SH003",
            "scene_id": "SC04",
            "shot_size": "medium",
            "scene_context": "INT. Grand oak hallway leading to arched ballroom",
            "camera_movement": "locked_off_static",
            "visible_characters": ["JULIAN"],
        },
        scene_shot_counts={"SC04": 5},
    )
    assert needs_multi is True and "multi_shot_spatial_consistency" in reason_multi

    # Same 5-shot architectural scene, but pure portrait close-up without perspective motion -> SKIP!
    needs_cu_same_scene, reason_cu = shot_requires_blender(
        {
            "shot_id": "SC04_SH004",
            "scene_id": "SC04",
            "shot_size": "close_up",
            "scene_context": "INT. Grand oak hallway leading to arched ballroom",
            "camera_movement": "locked_off_static",
            "visible_characters": ["JULIAN"],
        },
        scene_shot_counts={"SC04": 5},
    )
    assert needs_cu_same_scene is False, f"Pure static close_up should skip Blender, got {reason_cu}"

    # Case 4: Explicit override & Muse geometry rescue lock override even static close-up
    needs_force, reason_force = shot_requires_blender(
        {
            "shot_id": "SC05_FORCE",
            "scene_id": "SC05",
            "shot_size": "close_up",
            "camera_movement": "locked_off_static",
            "force_blender_previz": True,
        }
    )
    assert needs_force is True and reason_force == "force_blender_previz"

    needs_rescue, reason_rescue = shot_requires_blender(
        {
            "shot_id": "SC05_RESCUE",
            "scene_id": "SC05",
            "shot_size": "close_up",
            "camera_movement": "locked_off_static",
            "geometry_rework_lock": True,
        }
    )
    assert needs_rescue is True and "geometry_rework_lock" in reason_rescue


def test_selective_blender_skip_portraits_closeups_and_abstract_nature() -> None:
    # Skip (a): Static / micro-motion portraits, close-ups, inserts, and single-subject mediums
    for sz in ("close_up", "medium_close_up", "extreme_close_up", "insert", "medium"):
        for mv in ("locked_off_static", "static", "static_hold", "rack_focus", "subtle_breathing", "micro_handheld", ""):
            needs, reason = shot_requires_blender(
                {
                    "shot_id": f"SKIP_{sz}_{mv or 'empty'}",
                    "scene_id": "SC10",
                    "shot_size": sz,
                    "camera_movement": mv,
                    "visible_characters": ["NAOMI"],
                    "story_beat": "Quiet emotional pause",
                }
            )
            assert needs is False, f"Expected SKIP for ({sz}, {mv!r}), got True ({reason})"

    # Skip (b): Abstract nature / sky / clouds / water surface / short non-perspective clips
    abstract_shots = [
        {
            "shot_id": "NAT_01",
            "scene_id": "SC11",
            "shot_size": "wide",
            "scene_context": "EXT. Drifting golden clouds across twilight sky",
            "camera_movement": "locked_off_static",
        },
        {
            "shot_id": "NAT_02",
            "scene_id": "SC11",
            "shot_size": "extreme_wide",
            "scene_context": "EXT. Calm ocean surface with shimmering ripples at sunrise",
            "camera_movement": "static",
        },
        {
            "shot_id": "NAT_03",
            "scene_id": "SC11",
            "shot_size": "medium",
            "story_beat": "Abstract nature mist and soft bokeh light rays",
            "camera_movement": "",
            "duration_sec": 2.0,
        },
    ]
    for sh in abstract_shots:
        needs, reason = shot_requires_blender(sh)
        assert needs is False, f"Expected SKIP for abstract shot {sh['shot_id']}, got True ({reason})"
        assert "skip_abstract_nature" in reason


def test_classify_selective_blender_routes_mixed_storyboard_and_backcompat() -> None:
    shots = [
        # 1. Programmatic insert -> always uses_blender=False
        {
            "shot_id": "SC01_SH001",
            "scene_id": "SC01",
            "execution_route": "screen_insert",
            "shot_size": "insert",
            "story_beat": "SMS notification overlay",
        },
        # 2. Pure static close-up portrait -> muse_pure_direct, uses_blender=False, requires_storyboard_png=True
        {
            "shot_id": "SC01_SH002",
            "scene_id": "SC01",
            "shot_size": "close_up",
            "camera_movement": "locked_off_static",
            "visible_characters": ["NAOMI"],
            "scene_context": "INT. Dining room",
            "camera_continuity": {"axis_side": "left_of_axis"},
        },
        # 3. Complex street/courthouse wide Axis-A anchor -> photoreal_anchor_axis_a, uses_blender=True
        {
            "shot_id": "SC01_SH003",
            "scene_id": "SC01",
            "shot_size": "wide",
            "camera_movement": "locked_off_static",
            "visible_characters": ["ARTHUR", "NAOMI"],
            "scene_context": "EXT. Rainy city street outside stone courthouse colonnade",
            "camera_continuity": {"axis_side": "left_of_axis"},
        },
        # 4. Complex street corridor Dirty OTS Axis-B reverse anchor -> photoreal_anchor_axis_b, uses_blender=True
        {
            "shot_id": "SC01_SH004",
            "scene_id": "SC01",
            "shot_size": "dirty_ots",
            "camera_movement": "locked_off_static",
            "visible_characters": ["NAOMI", "ARTHUR"],
            "scene_context": "EXT. Rainy city street outside stone courthouse colonnade",
            "camera_continuity": {"axis_side": "right_of_axis"},
        },
        # 5. Precision slow_push_in on MCU -> blender_guided_storyboard (PA3) / blender_video_ref (PA1), uses_blender=True
        {
            "shot_id": "SC01_SH005",
            "scene_id": "SC01",
            "shot_size": "medium_close_up",
            "camera_movement": {"movement_id": "slow_push_in"},
            "visible_characters": ["ARTHUR"],
            "camera_continuity": {"axis_side": "left_of_axis"},
        },
        # 6. Abstract nature sky/clouds -> muse_pure_direct, uses_blender=False
        {
            "shot_id": "SC02_SH001",
            "scene_id": "SC02",
            "shot_size": "wide",
            "scene_context": "EXT. Sunset sky and drifting clouds over calm water surface",
            "camera_movement": "static",
        },
    ]

    # Selective PA3 (recommended production mode)
    rep_sel = classify_selective_blender_routes(shots, pa1_enabled=False)
    assert rep_sel.mode == "SELECTIVE_PA3_BLENDER_GUIDED_STORYBOARD"
    assert rep_sel.total_shots == 6
    assert rep_sel.programmatic_insert_shots == 1
    assert rep_sel.muse_pure_direct_shots == 2
    assert rep_sel.blender_used_shots == 3
    assert rep_sel.blender_used_shots + rep_sel.muse_pure_direct_shots + rep_sel.programmatic_insert_shots == 6

    by_id = {d.shot_id: d for d in rep_sel.decisions}
    assert by_id["SC01_SH001"].route == "programmatic_insert" and by_id["SC01_SH001"].uses_blender is False
    assert by_id["SC01_SH002"].route == "muse_pure_direct" and by_id["SC01_SH002"].uses_blender is False
    assert by_id["SC01_SH002"].requires_storyboard_png is True
    assert by_id["SC01_SH003"].route == "photoreal_anchor_axis_a" and by_id["SC01_SH003"].uses_blender is True
    assert by_id["SC01_SH004"].route == "photoreal_anchor_axis_b" and by_id["SC01_SH004"].uses_blender is True
    assert by_id["SC01_SH005"].route == "blender_guided_storyboard" and by_id["SC01_SH005"].uses_blender is True
    assert by_id["SC02_SH001"].route == "muse_pure_direct" and by_id["SC02_SH001"].uses_blender is False

    # Verify serialized report includes new selective metrics
    as_json = rep_sel.to_dict()
    assert as_json["muse_pure_direct_shots"] == 2
    assert as_json["blender_used_shots"] == 3
    assert all("uses_blender" in d for d in as_json["decisions"])

    # Selective PA1 mode routes non-anchor Blender shot to blender_video_ref while still skipping pure portraits
    rep_sel_pa1 = classify_storyboard_routes(shots, pa1_enabled=True, selective_blender=True)
    assert rep_sel_pa1.mode == "SELECTIVE_PA1_BLENDER_VIDEO_REF"
    assert rep_sel_pa1.blender_video_ref_shots == 1
    assert rep_sel_pa1.muse_pure_direct_shots == 2
    assert rep_sel_pa1.blender_used_shots == 3

    # Backwards-compatible default (selective_blender=False): all non-programmatic shots use Blender
    rep_legacy = classify_storyboard_routes(shots, pa1_enabled=False)
    assert rep_legacy.mode == "PA3_BLENDER_GUIDED_STORYBOARD"
    assert rep_legacy.muse_pure_direct_shots == 0
    assert rep_legacy.blender_used_shots == 5
    assert rep_legacy.programmatic_insert_shots == 1
    assert ShotRouteDecision("X", "SC01", "blender_guided_storyboard", True, "axis_a", "legacy").uses_blender is True
    assert PrevizRoutingReport("PA3_BLENDER_GUIDED_STORYBOARD", 0, 0, 0, 0, 0.0).muse_pure_direct_shots == 0


def test_build_geometry_rescue_spec_locks_blender_base_image_without_mutating_input() -> None:
    orig_shot = {
        "shot_id": "SC07_SH003",
        "scene_id": "SC07",
        "shot_size": "close_up",
        "camera_movement": "locked_off_static",
        "visible_characters": ["ARTHUR"],
        "scene_context": "EXT. City avenue outside stone courthouse",
    }
    # Before rescue, static close-up would skip Blender
    needs_before, _ = shot_requires_blender(orig_shot)
    assert needs_before is False

    rescue = build_geometry_rescue_spec(orig_shot, defect_reason="bent courthouse pillars and warped road perspective")
    # Input dict untouched
    assert "geometry_rework_lock" not in orig_shot
    assert "force_blender_previz" not in orig_shot

    # Rescue spec carries exact geometry lock fields & compiled 3D spec
    assert rescue["geometry_rework_lock"] is True
    assert rescue["force_blender_previz"] is True
    assert rescue["recommended_output"] == "clean_t0.png"
    assert rescue["recommended_still_filename"] == "SC07_SH003_clean_t0.png"
    assert rescue["defect_reason"] == "bent courthouse pillars and warped road perspective"
    assert rescue["owner_employee_id"] == "previz-artist"
    assert rescue["owner_dept_id"] == "d1"
    assert rescue["return_to_dept_id"] == "d2"
    assert rescue["spec_3d"]["shot_id"] == "SC07_SH003"

    # Passing rescue spec into selective router MUST now enforce Blender!
    needs_after, reason_after = shot_requires_blender(rescue)
    assert needs_after is True
    assert "geometry_rework_lock" in reason_after

    rep = classify_selective_blender_routes([rescue], pa1_enabled=False)
    assert rep.blender_used_shots == 1
    assert rep.muse_pure_direct_shots == 0
    assert rep.decisions[0].uses_blender is True


def test_four_step_golden_sop_previz_locked_frame_i2v_and_inspect(tmp_path: Path) -> None:
    # Step 1A: Static camera fast-path skip (`skip_static_cameras=True`) skips locked-off wide shots
    # unless force_blender_previz / geometry_rework_lock is set
    static_wide = {
        "shot_id": "SC03_SH001",
        "scene_id": "SC03",
        "shot_size": "wide",
        "camera_movement": "locked_off_static",
        "scene_context": "INT. Boardroom with marble table",
    }
    needs_fast, reason_fast = shot_requires_blender(static_wide, skip_static_cameras=True)
    assert needs_fast is False and "skip_static_camera_fast_path" in reason_fast

    # Step 1B: Previz geometry safety audit verifies 16:9, 24fps, focal/height, dolly limit, FG clearance, & t100 face clear
    sp_good = compile_shot_3d_spec(
        {
            "shot_id": "SC02_SH010",
            "scene_id": "SC02",
            "shot_size": "medium_wide",
            "camera_level": "eye_level",
            "visible_characters": ["ARTHUR", "NAOMI"],
            "camera_movement": {"movement_id": "foreground_reveal", "duration_frames": 120},
            "lens": {"focal_length_feel": "35mm_story"},
            "scene_context": "INT. Oak dining room",
        }
    )
    safety_good = audit_previz_geometry_safety(sp_good)
    assert safety_good["ok"] is True
    assert safety_good["required_inspection_frames"] == ["t0", "t50", "t100"]
    assert safety_good["scene_set_id"] == "SC02_SET"
    assert safety_good["metrics"]["aspect_16_9_ok"] is True
    assert safety_good["metrics"]["fps_24_ok"] is True
    assert safety_good["metrics"]["dolly_ok"] is True
    assert safety_good["metrics"]["foreground_clearance_ok"] is True
    assert safety_good["metrics"]["end_frame_face_clear_ok"] is True

    # Excessive dolly & wrong aspect/fps are flagged cleanly by Step 1 audit
    sp_bad = compile_shot_3d_spec(
        {
            "shot_id": "SC02_SH011",
            "scene_id": "SC02",
            "shot_size": "medium_wide",
            "camera_movement": {"movement_id": "foreground_reveal", "duration_frames": 120},
        },
        fps=30,
        width=1000,
        height=1000,
    )
    sp_bad.camera.end_loc = (sp_bad.camera.start_loc[0] + 2.4, sp_bad.camera.start_loc[1], sp_bad.camera.start_loc[2])
    safety_bad = audit_previz_geometry_safety(sp_bad)
    assert safety_bad["ok"] is False
    assert any("ASPECT_NOT_16_9" in x for x in safety_bad["issues"])
    assert any("FPS_NOT_24" in x for x in safety_bad["issues"])
    assert any("EXCESSIVE_DOLLY_TRAVEL" in x for x in safety_bad["issues"])

    # Step 2: Single-pass locked-frame prompt + Step 2 QC checklist (fix frame BEFORE video!)
    locked_png = _make_png(tmp_path / "01_storyboard" / "frames" / "SC02_SH010.png", noisy=True)
    sb_prompt = build_muse_pa3_storyboard_prompt(
        sp_good,
        blender_still_filename="SC02_SH010_clean_t0.png",
        location_ref_filename="REF_LOC_DINING_AXIS_A.png",
        character_ref_map={"ARTHUR": "REF_CHAR_ARTHUR.png", "NAOMI": "REF_CHAR_NAOMI.png"},
        scene_action_description="Arthur faces Naomi across the dining table with quiet resolve.",
        eyeline_note="Arthur looks camera-right toward Naomi",
    )
    assert "1920x1080" in sb_prompt
    assert "SINGLE-PASS LOCKED OPENING FRAME" in sb_prompt
    assert "lips completely closed" in sb_prompt.lower()
    assert "eyeline lock" in sb_prompt.lower()

    chk = build_locked_frame_qc_checklist(sp_good, locked_frame_path=locked_png)
    assert chk["file_exists"] is True
    assert chk["block_step3_i2v_on_any_fail"] is True
    assert tuple(chk["checklist"].keys()) == LOCKED_FRAME_CHECKLIST_ITEMS

    # Step 3: Strictly 1 locked frame ONLY -> I2V prompt & guard (blocks extra refs, Blender video_ref, raw t0, dx/dy/dz)
    i2v_prompt = build_locked_frame_i2v_prompt(
        sp_good,
        locked_frame_filename="SC02_SH010.png",
        action_and_dialogue="Arthur speaks calmly while keeping steady posture.",
        speaker_id="ARTHUR",
        foreground_element="dark walnut doorway pillar",
        foreground_edge="right edge",
        foreground_width_pct="12% to 15%",
        forbidden_edge="left edge",
    )
    assert "1920x1080" in i2v_prompt
    assert "strictly 5 seconds (strictly five seconds)" in i2v_prompt
    assert "0%:" in i2v_prompt and "50%:" in i2v_prompt and "100%:" in i2v_prompt
    assert "12% to 15%" in i2v_prompt
    assert "never crossing to the left edge" in i2v_prompt
    assert "never blocking any character face" in i2v_prompt
    assert "no pan, no tilt, no zoom" in i2v_prompt
    assert "no music" in i2v_prompt.lower() and "no on-screen text" in i2v_prompt.lower()
    for bad_tok in ("dx=", "dy=", "dz=", "Blender vector", "->"):
        assert bad_tok not in i2v_prompt

    val_ok = validate_locked_frame_i2v_payload(locked_png, prompt=i2v_prompt)
    assert val_ok["ok"] is True and val_ok["locked_frame_count"] == 1 and val_ok["extra_ref_count"] == 0

    # Extra character/location refs or direct Blender MP4 MUST be rejected
    val_extra = validate_locked_frame_i2v_payload(
        locked_png,
        extra_ref_images=[tmp_path / "REF_CHAR_ARTHUR.png"],
        video_ref=tmp_path / "00_previz" / "clean" / "SC02_SH010_clean.mp4",
        prompt="16:9 clip with dx=0.5m",
    )
    assert val_extra["ok"] is False
    joined_err = " ".join(val_extra["errors"])
    assert "STEP3_EXTRA_REFS_FORBIDDEN" in joined_err
    assert "STEP3_DIRECT_BLENDER_VIDEO_FORBIDDEN" in joined_err
    assert "STEP3_MISSING_EXPLICIT_1920X1080" in joined_err
    assert "STEP3_MISSING_STRICTLY_DURATION" in joined_err
    assert "STEP3_FORBIDDEN_BLENDER_VECTOR:dx=" in joined_err

    # Raw Blender greybox still MUST NOT be used directly as Step 3 locked frame
    val_raw = validate_locked_frame_i2v_payload(tmp_path / "00_previz" / "stills" / "SC02_SH010_clean_t0.png", prompt=i2v_prompt)
    assert val_raw["ok"] is False
    assert any("STEP3_RAW_BLENDER_FRAME_FORBIDDEN" in e for e in val_raw["errors"])

    # Step 4: Non-destructive ffprobe + 0% / 50% / 90% inspection -> preserves original file & reports deviations bluntly
    raw_clip = _make_synthetic_pan_mp4(tmp_path / "03_raw_clips" / "SC02_SH010.mp4", n_frames=48)
    orig_bytes = raw_clip.read_bytes()
    inspect_dir = tmp_path / "06_qa_reports" / "clip_inspect"
    rep4 = inspect_locked_frame_video_clip(
        raw_clip,
        expected_duration_sec=5.0,
        expected_width=1920,
        expected_height=1080,
        expected_fps=24.0,
        inspect_out_dir=inspect_dir,
    )
    # File MUST remain 100% untouched byte-for-byte
    assert raw_clip.read_bytes() == orig_bytes
    assert rep4["source_preserved"] is True
    assert rep4["decision_required"] is True
    assert tuple(rep4["decision_options"]) == CLIP_DECISION_OPTIONS
    # Synthetic clip is 320x180 & 2.0s vs expected 1920x1080 & 5.0s -> blunt deviations reported
    assert rep4["ok"] is False
    assert any("RESOLUTION_MISMATCH" in d for d in rep4["deviations"])
    assert any("DURATION_MISMATCH" in d for d in rep4["deviations"])
    # All 3 inspection frames (0%, 50%, 90%) + combined strip extracted cleanly
    for pct in ("0%", "50%", "90%"):
        assert Path(rep4["inspection_frames"][pct]).is_file()
    assert Path(rep4["inspection_strip"]).is_file()


def test_offscreen_active_speaker_never_leaks_extra_mannequin() -> None:
    """Reaction/L-cut shots with an off-screen active_speaker_id MUST NOT spawn an unscripted extra mannequin."""
    sp = compile_shot_3d_spec(
        {
            "shot_id": "SC02_SH017",
            "scene_id": "SC02",
            "shot_size": "two_shot",
            "camera_level": "eye_level",
            "emotion": "suspicion",
            "emotion_intensity": 0.6,
            "active_speaker_id": "CLARA",  # off-screen speaker!
            "visible_characters": ["MARGOT", "OTTO"],
            "silent_characters": ["MARGOT", "OTTO"],
            "camera_movement": {"movement_id": "micro_slider_left", "duration_frames": 120},
            "lens": {"focal_length_feel": "50mm_natural"},
            "camera_continuity": {"axis_side": "right_of_axis", "staging_pattern": "L"},
            "scene_context": "EXT snowy lane at dusk",
        }
    )
    char_ids = [m.char_id for m in sp.mannequins]
    assert char_ids == ["MARGOT", "OTTO"]
    assert "CLARA" not in char_ids
    prose = compile_blender_camera_motion_prose(sp)
    assert "CLARA" not in prose




