import json
from pathlib import Path

from studio.cinematography.prompt_compiler import compile_pure_step3_i2v_prompt
from studio.lipsync_qa import SpeakerOwnershipSpec, validate_speaker_ownership


def test_compile_pure_step3_offscreen_zero_face_insert_forbids_lip_sync():
    prompt = compile_pure_step3_i2v_prompt(
        movement_id="rack_focus",
        duration_sec=6,
        acting_direction="Macro insert of recipe cards inside brass tin.",
        dialogue_text="Taught me to knead rye standing on a milk crate.",
        active_speaker_id="HANNAH",
        visible_characters=[],
        delivery_mode="OFFSCREEN_DIALOGUE",
    )
    assert "speaks off-screen (voice only)" in prompt
    assert "Strictly ZERO people or faces visible in frame" in prompt
    assert "with natural lip-sync" not in prompt


def test_compile_pure_step3_offscreen_visible_listener_seals_lips():
    prompt = compile_pure_step3_i2v_prompt(
        movement_id="slow_pan",
        duration_sec=8,
        acting_direction="Nathan listens still.",
        dialogue_text="Feed them first and ask questions never.",
        active_speaker_id="HANNAH",
        visible_characters=["NATHAN"],
        delivery_mode="OFFSCREEN_DIALOGUE",
    )
    assert "HANNAH speaks off-screen (voice only)" in prompt
    assert "lips completely sealed shut" in prompt
    assert "with natural lip-sync" not in prompt


def test_speaker_ownership_offscreen_insert_passes_validation():
    from studio.production_contract import DialogueLineSpec

    spec = SpeakerOwnershipSpec(
        shot_id="SC04_SH023",
        shot_type="OFFSCREEN_DIALOGUE",
        active_speaker_id="NATHAN",
        visible_character_ids=(),
        silent_character_ids=(),
        dialogue_line_ids=("DL011",),
        speaker_lip_sync_required=False,
    )
    char_reg = {"NATHAN": {"character_id": "NATHAN", "display_name": "Nathaniel Hale"}}
    lines = {
        "DL011": DialogueLineSpec(
            line_id="DL011",
            scene_id="SC04",
            shot_id="SC04_SH023",
            speaker_id="NATHAN",
            approved_text="Five years, Mom.",
            order_index=1,
            planned_speaking_frames=48,
        )
    }
    res = validate_speaker_ownership(spec, character_registry=char_reg, dialogue_lines_by_id=lines)
    assert res.valid is True
    assert not res.errors
