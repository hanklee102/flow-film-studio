"""Offline deterministic tests for Master-DP Persistent 3D Blocking & QA_02C_DP_CONTINUITY Gate."""

from __future__ import annotations

import pytest

from studio.blender_previz import (
    build_muse_pa3_storyboard_prompt,
    build_scene_blocking_map,
    compile_plan_to_3d_specs,
    compile_shot_3d_spec,
)
from studio.cinematography.dp_continuity_audit import evaluate_dp_and_continuity_plan
from studio.production_contract import ProductionContract
from studio.qa_engine import CentralQAEngine


def test_persistent_scene_blocking_prevents_180_left_right_character_swap() -> None:
    """Alternating active_speaker_id MUST keep CLARA screen-left and MARGOT screen-right across cuts."""
    shots = [
        {
            "shot_id": "SC16_SH210",
            "scene_id": "SC16",
            "shot_size": "two_shot",
            "camera_level": "eye_level",
            "active_speaker_id": "CLARA",
            "visible_characters": ["CLARA", "MARGOT"],
            "camera_movement": {"movement_id": "locked_off_static", "duration_frames": 96},
            "lens": {"focal_length_feel": "35mm_story"},
            "camera_continuity": {"axis_side": "left_of_axis", "eyeline_direction": "camera_right"},
            "scene_context": "INT. EAST TOWER CHAMBER",
        },
        {
            "shot_id": "SC16_SH211",
            "scene_id": "SC16",
            "shot_size": "two_shot",
            "camera_level": "eye_level",
            "active_speaker_id": "MARGOT",
            "visible_characters": ["MARGOT", "CLARA"],  # reversed order when Margot speaks!
            "camera_movement": {"movement_id": "rack_focus", "duration_frames": 96},
            "lens": {"focal_length_feel": "50mm_natural"},
            "camera_continuity": {"axis_side": "left_of_axis", "eyeline_direction": "camera_left"},
            "scene_context": "INT. EAST TOWER CHAMBER",
        },
        {
            "shot_id": "SC16_SH212",
            "scene_id": "SC16",
            "shot_size": "over_the_shoulder",
            "camera_level": "eye_level",
            "active_speaker_id": "CLARA",
            "visible_characters": ["CLARA", "MARGOT"],
            "camera_movement": {"movement_id": "micro_slider_right", "duration_frames": 96},
            "lens": {"focal_length_feel": "50mm_natural"},
            "camera_continuity": {"axis_side": "left_of_axis", "eyeline_direction": "camera_right"},
            "scene_context": "INT. EAST TOWER CHAMBER",
        },
        {
            "shot_id": "SC16_SH213",
            "scene_id": "SC16",
            "shot_size": "over_the_shoulder",
            "camera_level": "eye_level",
            "active_speaker_id": "MARGOT",
            "visible_characters": ["MARGOT", "CLARA"],
            "camera_movement": {"movement_id": "micro_slider_left", "duration_frames": 96},
            "lens": {"focal_length_feel": "50mm_natural"},
            "camera_continuity": {"axis_side": "left_of_axis", "eyeline_direction": "camera_left"},
            "scene_context": "INT. EAST TOWER CHAMBER",
        },
    ]

    bmap = build_scene_blocking_map(shots)
    assert bmap["SC16"]["CLARA"].world_x < bmap["SC16"]["MARGOT"].world_x

    specs = compile_plan_to_3d_specs(shots, use_persistent_scene_blocking=True)
    pos_210 = {m.char_id: m.start_pos[0] for m in specs[0].mannequins}
    pos_211 = {m.char_id: m.start_pos[0] for m in specs[1].mannequins}
    # CLARA MUST remain strictly left of MARGOT in BOTH shots!
    assert pos_210["CLARA"] < pos_210["MARGOT"]
    assert pos_211["CLARA"] < pos_211["MARGOT"]

    # True Directional OTS:
    # SH212 (CLARA speaks looking right) -> FG MARGOT occluded shoulder sits on SCREEN-RIGHT (> 0)
    fg_212 = next(m for m in specs[2].mannequins if m.mouth_occluded_fm18)
    assert fg_212.char_id == "MARGOT" and fg_212.start_pos[0] > 0.0
    # SH213 (MARGOT speaks looking left) -> FG CLARA occluded shoulder sits on SCREEN-LEFT (< 0)
    fg_213 = next(m for m in specs[3].mannequins if m.mouth_occluded_fm18)
    assert fg_213.char_id == "CLARA" and fg_213.start_pos[0] < 0.0

    # PA3 prompt MUST carry explicit left-to-right spatial order lock
    pa3 = build_muse_pa3_storyboard_prompt(
        specs[1],
        blender_still_filename="SC16_SH211_clean_t0.png",
        location_ref_filename="REF_LOC_EAST_TOWER_INT_AXIS_B.png",
        character_ref_map={"CLARA": "REF_CHAR_CLARA.png", "MARGOT": "REF_CHAR_MARGOT.png"},
        scene_action_description="Margot answers Clara in the East Tower.",
    )
    assert "LEFT-TO-RIGHT" in pa3 and "CLARA" in pa3.split("LEFT-TO-RIGHT")[1].split("\n")[0]


def test_auto_ext_detection_and_smart_foreground_parallax() -> None:
    """EXT shots auto-detect is_interior=False and do NOT get unmotivated indoor foreground pillars."""
    ext_shot = {
        "shot_id": "SC01_SH001",
        "scene_id": "SC01",
        "shot_size": "wide",
        "camera_level": "high_angle",
        "visible_characters": ["CLARA", "MARGOT"],
        "visible_reference_paths": ["00_references/REF_LOC_ALPENFELD_STREET_EXT_AXIS_A.png"],
        "camera_movement": {"movement_id": "micro_slider_right", "duration_frames": 120},
        "lens": {"focal_length_feel": "24mm_wide"},
        "camera_continuity": {"axis_side": "left_of_axis"},
        "scene_context": "EXT. ALPENFELD SNOWY STREET",
    }
    sp = compile_shot_3d_spec(ext_shot)
    assert sp.is_interior is False
    assert sp.has_foreground_parallax is False

    # Explicit foreground_reveal STILL creates foreground occluder when intended
    ext_reveal = dict(ext_shot, camera_movement={"movement_id": "foreground_reveal", "duration_frames": 120})
    sp_rev = compile_shot_3d_spec(ext_reveal)
    assert sp_rev.has_foreground_parallax is True


def test_qa_02c_dp_continuity_catches_all_defects_and_passes_clean_plan() -> None:
    bad_cp = [
        {
            "shot_id": "SC01_SH001",
            "scene_id": "SC01",
            "shot_size": "medium_close_up",
            "camera_level": "eye_level",
            "visible_characters": ["CLARA", "MARGOT"],
            "camera_movement": {"movement_id": "foreground_reveal"},  # FAKE_FOREGROUND_REVEAL on MCU
            "lens": {"focal_length_feel": "85mm_portrait"},
            "camera_continuity": {"axis_side": "left_of_axis"},
        },
        {
            "shot_id": "SC01_SH002",
            "scene_id": "SC01",
            "shot_size": "medium_close_up",  # CONSECUTIVE_JUMP_CUT
            "camera_level": "eye_level",
            "visible_characters": ["CLARA", "MARGOT"],
            "camera_movement": {"movement_id": "slow_push_in"},  # OPTICAL_COUPLING_VIOLATION (85mm + push)
            "lens": {"focal_length_feel": "85mm_portrait"},
            "camera_continuity": {"axis_side": "left_of_axis"},
        },
        {
            "shot_id": "SC01_SH003",
            "scene_id": "SC01",
            "shot_size": "two_shot",
            "camera_level": "eye_level",
            "visible_characters": ["MARGOT", "CLARA"],
            "camera_movement": {"movement_id": "over_the_shoulder_tracking"},  # MOVEMENT_SHOT_SIZE_CONFLICT
            "lens": {"focal_length_feel": "35mm_story"},
            "camera_continuity": {"axis_side": "left_of_axis"},
        },
        {
            "shot_id": "SC01_SH004",
            "scene_id": "SC01",
            "shot_size": "two_shot",
            "camera_level": "eye_level",
            "visible_characters": ["CLARA", "MARGOT"],
            "camera_movement": {"movement_id": "micro_slider_left"},
            "lens": {"focal_length_feel": "35mm_story"},
            "camera_continuity": {"axis_side": "left_of_axis"},
        },
        {
            "shot_id": "SC01_SH005",
            "scene_id": "SC01",
            "shot_size": "full_shot",
            "camera_level": "eye_level",
            "visible_characters": ["CLARA", "MARGOT"],
            "camera_movement": {"movement_id": "micro_slider_right"},  # LATERAL_DIRECTION_WHIPSAW
            "lens": {"focal_length_feel": "24mm_wide"},
            "camera_continuity": {"axis_side": "left_of_axis"},
        },
    ]
    bad_sb = [
        {
            "shot_id": "SC01_SH001",
            "shot_size": "medium_close_up",
            "visible_characters": ["CLARA", "MARGOT"],
            "screen_order": ["CLARA", "MARGOT"],
            "visible_reference_paths": ["00_references/REF_CHAR_CLARA_A.png", "00_references/REF_PROP_DOLL.png", "00_references/REF_LOC_ST_EXT_AXIS_A.png"],
        },
        {
            "shot_id": "SC01_SH002",
            "shot_size": "medium_close_up",
            "visible_characters": ["CLARA", "MARGOT"],
            "screen_order": ["MARGOT", "CLARA"],  # SCREEN_ORDER_FLIP!
            "visible_reference_paths": ["00_references/REF_CHAR_CLARA_B.png", "00_references/REF_LOC_ST_EXT_AXIS_A.png"],
        },
        {
            "shot_id": "SC01_SH003",
            "shot_size": "two_shot",
            "visible_characters": ["MARGOT", "CLARA"],
            "screen_order": ["CLARA", "MARGOT"],
            "visible_reference_paths": ["00_references/REF_CHAR_CLARA_A.png", "00_references/REF_LOC_ST_EXT_AXIS_B.png"],  # WARDROBE_FLIP_FLOP!
        },
        {"shot_id": "SC01_SH004", "shot_size": "two_shot", "visible_characters": ["CLARA", "MARGOT"], "visible_reference_paths": []},
        {"shot_id": "SC01_SH005", "shot_size": "full_shot", "visible_characters": ["CLARA", "MARGOT"], "visible_reference_paths": []},
    ]
    bad_comp = [{"shot_id": "SC01_SH001", "movement_id": "dolly_out", "visible_characters": ["CLARA"]}]
    bad_ps = [{"shot_id": "SC01_SH001", "is_interior": True, "mannequins": [{"char_id": "CLARA"}, {"char_id": "MARGOT"}]}]

    rep = evaluate_dp_and_continuity_plan(
        bad_cp,
        bad_sb,
        compiled_prompts=bad_comp,
        previz_render_spec_shots=bad_ps,
        prop_unlock_shot_index={"REF_PROP_DOLL.png": 3},
        enforce_feature_variety=False,
    )
    codes = {i.code for i in rep.issues}
    assert rep.status == "FAIL"
    assert "FAKE_FOREGROUND_REVEAL" in codes
    assert "CONSECUTIVE_JUMP_CUT" in codes
    assert "OPTICAL_COUPLING_VIOLATION" in codes
    assert "MOVEMENT_SHOT_SIZE_CONFLICT" in codes
    assert "LATERAL_DIRECTION_WHIPSAW" in codes
    assert "SCREEN_ORDER_FLIP" in codes
    assert "WARDROBE_FLIP_FLOP" in codes
    assert "PREMATURE_PROP_LEAK" in codes
    assert "COMPILED_PROMPTS_DRIFT" in codes
    assert "EXT_PREVIZ_INDOOR_BOX" in codes

    # Verify CentralQAEngine.gate_02c_dp_continuity wraps PASS/FAIL cleanly
    clean_cp = [
        {
            "shot_id": "SC01_SH001", "scene_id": "SC01", "shot_size": "wide", "camera_level": "high_angle",
            "visible_characters": ["CLARA", "MARGOT"], "camera_movement": {"movement_id": "locked_off_static"},
            "lens": {"focal_length_feel": "24mm_wide"}, "camera_continuity": {"axis_side": "left_of_axis"},
        },
        {
            "shot_id": "SC01_SH002", "scene_id": "SC01", "shot_size": "insert", "camera_level": "eye_level",
            "visible_characters": [], "camera_movement": {"movement_id": "rack_focus"},
            "lens": {"focal_length_feel": "85mm_portrait"}, "camera_continuity": {"axis_side": "left_of_axis"},
        },
        {
            "shot_id": "SC01_SH003", "scene_id": "SC01", "shot_size": "two_shot", "camera_level": "slightly_low",
            "visible_characters": ["CLARA", "MARGOT"], "camera_movement": {"movement_id": "slow_push_in"},
            "lens": {"focal_length_feel": "35mm_story"}, "camera_continuity": {"axis_side": "left_of_axis"},
        },
    ]
    clean_sb = [
        {"shot_id": "SC01_SH001", "shot_size": "wide", "visible_characters": ["CLARA", "MARGOT"], "screen_order": ["CLARA", "MARGOT"], "visible_reference_paths": ["00_references/REF_LOC_A_EXT_AXIS_A.png"]},
        {"shot_id": "SC01_SH002", "shot_size": "insert", "visible_characters": [], "visible_reference_paths": ["00_references/REF_LOC_A_EXT_AXIS_A.png"]},
        {"shot_id": "SC01_SH003", "shot_size": "two_shot", "visible_characters": ["CLARA", "MARGOT"], "screen_order": ["CLARA", "MARGOT"], "visible_reference_paths": ["00_references/REF_LOC_A_EXT_AXIS_B.png"]},
    ]
    clean_rep = evaluate_dp_and_continuity_plan(clean_cp, clean_sb, compiled_prompts=clean_cp, enforce_feature_variety=True)
    assert clean_rep.ok is True and clean_rep.status == "PASS"

    qa = CentralQAEngine()
    dummy_contract = ProductionContract(production_id="test_dp", title="Test DP")
    g_pass = qa.gate_02c_dp_continuity(dummy_contract, clean_rep.to_dict())
    g_fail = qa.gate_02c_dp_continuity(dummy_contract, rep.to_dict())
    assert g_pass.status == "PASS" and g_pass.blocks_release is False
    assert g_fail.status == "FAIL" and g_fail.blocks_release is True
