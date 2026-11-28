"""Regression tests locking the Pre-Production Red-Team v2.0 core engine fixes."""

from __future__ import annotations

from pathlib import Path

import pytest

from studio.cinematography.director import CinematographyDirector, build_visual_magnetism_spec
from studio.cinematography.prompt_compiler import (
    _trim_words,
    compile_cinematic_muse_prompt,
    compile_storyboard_magnetism_prompt,
    lint_compiled_full_prompt,
)
from studio.dialogue_timing import analyze_dialogue_feasibility
from studio.production_contract import (
    CharacterSpec,
    DialogueLineSpec,
    ProductionContract,
    SceneSpec,
    ShotContractSpec,
)


def test_trim_words_never_emits_unbalanced_parens_or_dangling_preps() -> None:
    s1 = "3-layer dirty foreground framing: soft out-of-focus foreground architectural or prop silhouette edge (dark wood frame) opening wide"
    out1 = _trim_words(s1, 13)
    assert out1.count("(") == out1.count(")")
    assert not out1.endswith((" in.", " into.", " with.", " of.", " (dark."))

    s2 = "Axis_B snowy Alder Street winter sidewalk looking outward past frost-rimmed wrought-iron streetlamp and icy brick storefronts in blowing snow"
    out2 = _trim_words(s2, 18)
    assert out2.count("(") == out2.count(")")
    assert not out2.endswith(" in.")


def test_exterior_magnetism_never_leaks_interior_table_or_sconce() -> None:
    mag = build_visual_magnetism_spec("urgent", "wide", crowd_state="empty", is_interior=False)
    blob = (mag["foreground_framing"] + " " + mag["lighting_contrast_ratio"]).lower()
    assert "table edge" not in blob
    assert "sconce" not in blob


def test_post_compaction_full_prompt_lint_and_urgent_valence() -> None:
    director = CinematographyDirector(provider="muse_video_default", cinematography_style="prestige_drama")
    shot = director.direct_shot(
        shot_id="SC05_SH010",
        scene_id="SC05",
        story_beat="EXT. CHICAGO RIVERFRONT BRIDGE - BLIZZARD NIGHT",
        emotion="urgent",
        emotion_intensity=0.8,
        duration_frames=96,
        active_speaker_id=None,
        visible_characters=["NATHAN"],
        scene_context="EXT. Snow-whipped Chicago steel riverfront bridge walkway at night in freezing blizzard.",
        acting_direction="Nathan staggers head-down against horizontal snow clutching a wool muffler.",
        costume_state={"NATHAN": "snow-damp white dress shirt with torn left forearm sleeve and dark wool trousers"},
    )
    compiled = compile_cinematic_muse_prompt(
        shot,
        character_registry={
            "NATHAN": {
                "visual_description": (
                    "35-year-old white American man with short dark brown hair, watchful slate-blue eyes; "
                    "State A (Blizzard): torn white dress shirt; State C (Suit): charcoal three-piece suit."
                )
            }
        },
        all_film_character_ids=["NATHAN"],
        crowd_state="empty",
        compact_muse_mode=True,
    )
    assert compiled.full_prompt.count("(") == compiled.full_prompt.count(")")
    assert "ICY_AUTHORITY" not in compiled.full_prompt
    assert "table edge" not in compiled.full_prompt.lower()
    assert "sconce" not in compiled.full_prompt.lower()
    assert "State C" not in compiled.sections["2_CHARACTER_REFERENCE_SPEC"]
    assert "torn left forearm sleeve" in compiled.full_prompt
    assert lint_compiled_full_prompt(compiled.full_prompt, is_interior=False) == []


def test_storyboard_diegetic_prop_text_does_not_self_contradict() -> None:
    res = compile_storyboard_magnetism_prompt(
        shot_id="SC19_SH180",
        subject_and_pre_action_pose="Macro insert of crimson-stamped Cook County Warranty Deed reading '418 ALDER STREET'",
        scene_context="INT. Warm oak bakery counter under amber pendant light",
        shot_size="insert",
        allow_diegetic_prop_text=True,
    )
    assert "Strictly NO text," not in res["prompt"]
    assert "NO burned-in subtitles" in res["prompt"]


def test_dialogue_feasibility_enforces_optional_max_shot_duration_ceiling() -> None:
    c = ProductionContract(
        production_id="test_ceiling",
        title="TEST",
        target_duration_frames=300,
        fps_num=24,
        fps_den=1,
        character_registry={"HANNAH": CharacterSpec(character_id="HANNAH", display_name="Hannah")},
        scene_registry=[SceneSpec(scene_id="SC01", scene_num=1, title="INT. BAKERY", target_frames=300, crowd_state="empty")],
        approved_dialogue_manifest=[
            DialogueLineSpec(
                line_id="DL001",
                scene_id="SC01",
                shot_id="SC01_SH001",
                speaker_id="HANNAH",
                approved_text="This is a very long uninterrupted speech that exceeds ten seconds in a single clip.",
                order_index=1,
            )
        ],
        shots=[
            ShotContractSpec(
                shot_id="SC01_SH001",
                shot_num=1,
                scene_id="SC01",
                planned_duration_frames=300,
                character_ids=("HANNAH",),
                dialogue_line_ids=("DL001",),
            )
        ],
    )
    rep_unbounded = analyze_dialogue_feasibility(c)
    assert rep_unbounded.status == "PASS"
    rep_capped = analyze_dialogue_feasibility(c, max_shot_duration_frames=240)
    assert rep_capped.status == "FAIL"
    assert len(rep_capped.impossible_shots) == 1


def test_director_respects_duration_bounds_and_avoids_random_blur_on_dialogue() -> None:
    director = CinematographyDirector(
        provider="muse_video_default",
        cinematography_style="prestige_drama",
        forbid_blur_on_locked_t0=True,
        prefer_static_dialogue=True,
    )
    # Short 56f (2.33s) shot must not pick slow_pan (min 72f) or slow_push_in (min 72f)
    sh_short = director.direct_shot(
        shot_id="SC01_SH003",
        scene_id="SC01",
        story_beat="INT. BAKERY DOOR",
        emotion="rising_tension",
        emotion_intensity=0.6,
        duration_frames=56,
        active_speaker_id=None,
        visible_characters=["HANNAH"],
        scene_context="INT. Warm bakery doorway at night",
        acting_direction="Hannah pauses as knuckles tap the frosted glass.",
    )
    from studio.cinematography.movement_registry import get_movement
    chosen_spec = get_movement(sh_short.camera_movement.movement_id)
    assert chosen_spec.min_duration_frames <= 56 <= chosen_spec.max_duration_frames
    assert sh_short.camera_movement.movement_id not in {"slow_pan", "slow_push_in", "dolly_in", "dolly_out", "tracking_sideways"}

    # Ordinary dialogue shot without explicit blur cue must NEVER pick reveal_from_blur
    sh_dlg = director.direct_shot(
        shot_id="SC06_SH075",
        scene_id="SC06",
        story_beat="INT. BAKERY KITCHEN",
        emotion="discovery_betrayal",
        emotion_intensity=0.7,
        duration_frames=144,
        active_speaker_id="NATHAN",
        visible_characters=["NATHAN"],
        dialogue_text="Did I get it? Tell me I didn't make it worse.",
        scene_context="INT. Warm amber bakery kitchen at dusk.",
        acting_direction="Nathan rubs flour off his jaw and laughs warmly.",
    )
    assert sh_dlg.camera_movement.movement_id != "reveal_from_blur"


def test_continuity_engine_unwraps_nested_costume_transition_pairs() -> None:
    from studio.cinematography.continuity import SpatialContinuityEngine
    from studio.cinematography.director import CinematographyDirector

    director = CinematographyDirector(provider="muse_video_default", cinematography_style="prestige_drama")
    s1 = director.direct_shot(
        shot_id="SC04_SH021",
        scene_id="SC04",
        story_beat="INT. PENTHOUSE STUDY",
        emotion="somber",
        emotion_intensity=0.6,
        duration_frames=96,
        active_speaker_id=None,
        visible_characters=["NATHAN"],
        costume_state={"NATHAN": "tailored charcoal three-piece suit"},
    )
    s2 = director.direct_shot(
        shot_id="SC04_SH025",
        scene_id="SC04",
        story_beat="INT. PENTHOUSE STUDY",
        emotion="somber",
        emotion_intensity=0.6,
        duration_frames=72,
        active_speaker_id=None,
        visible_characters=["NATHAN"],
        costume_state={"NATHAN": "unbuttoned white dress shirt and dark wool trousers"},
    )
    nested_ref_transitions = {
        "NATHAN": {
            "mode": "SCRIPTED_MULTI_STATE_WARDROBE_TRANSITION",
            "costume_transition_pairs": [
                ["tailored charcoal three-piece suit", "unbuttoned white dress shirt and dark wool trousers"],
            ],
        }
    }
    engine = SpatialContinuityEngine()
    rep = engine.validate_plan([s1, s2], allowed_costume_transitions=nested_ref_transitions)
    assert rep.error_count == 0, [i.to_dict() for i in rep.issues]


def test_compact_prompt_no_key_key_typo_no_sliced_quotes_no_insert_cheekbones() -> None:
    director = CinematographyDirector(provider="muse_video_default", cinematography_style="prestige_drama")
    sh = director.direct_shot(
        shot_id="SC19_SH180",
        scene_id="SC19",
        story_beat="INT. BAKERY COUNTER — PAID IN FULL DEED REVEAL",
        emotion="emotional",
        emotion_intensity=0.75,
        duration_frames=84,
        active_speaker_id=None,
        visible_characters=[],
        scene_context="INT. Warm sunlit oak bakery counter under amber pendant glass lamps.",
        acting_direction="Macro insert of cream parchment stamped in crimson ink reading 'PAID IN FULL — 418 ALDER'.",
        prop_state=["Crimson-stamped Warranty Deed reading 'PAID IN FULL — 418 ALDER'"],
    )
    compiled = compile_cinematic_muse_prompt(
        sh,
        all_film_character_ids=["HANNAH", "NATHAN"],
        crowd_state="empty",
        compact_muse_mode=True,
    )
    assert "key key" not in compiled.full_prompt.lower()
    assert "cheekbones" not in compiled.full_prompt.lower()
    assert "intensity to the eyes" not in compiled.full_prompt.lower()
    assert lint_compiled_full_prompt(compiled.full_prompt, is_interior=True, has_visible_faces=False) == []

    sb = compile_storyboard_magnetism_prompt(
        shot_id="SC19_SH180",
        subject_and_pre_action_pose="Macro insert of cream parchment deed reading 'PAID IN FULL — 418 ALDER'.",
        scene_context="INT. Warm sunlit oak bakery counter.",
        shot_size="insert",
        allow_diegetic_prop_text=True,
    )
    assert "cheekbones" not in sb["prompt"].lower()
    assert "intensity to the eyes" not in sb["prompt"].lower()
    # Verbatim double-quoted spoken dialogue ending in 'the quiet.' must never false-positive as truncated clause
    assert lint_compiled_full_prompt('Dialogue (NATHAN): "For the cider, the heat, and the quiet."') == []


def test_step2a_reference_spec_chain_validator_blocks_unanchored_drift() -> None:
    from studio.cinematography.muse_preflight import validate_step2a_reference_spec_chains

    bad_specs = {
        "character_references": [
            {"character_id": "NATHAN", "sanitized_filename": "REF_CHAR_NATHAN_SUIT.png", "prompt": "suit"},
            {"character_id": "NATHAN", "sanitized_filename": "REF_CHAR_NATHAN_SWEATER.png", "prompt": "sweater"},
        ],
        "location_references": [
            {"location_id": "LOC_BRIDGE", "axis": "AXIS_A", "sanitized_filename": "REF_LOC_BRIDGE_AXIS_A.png", "prompt": "a"},
            {"location_id": "LOC_BRIDGE", "axis": "AXIS_B", "sanitized_filename": "REF_LOC_BRIDGE_AXIS_B.png", "prompt": "b"},
            {"location_id": "LOC_BAKERY_EXT", "axis": "AXIS_A", "sanitized_filename": "REF_LOC_BAKERY_EXT_AXIS_A.png", "prompt": "w"},
            {"location_id": "LOC_BAKERY_EXT_SPRING", "axis": "AXIS_A", "sanitized_filename": "REF_LOC_BAKERY_EXT_SPRING_AXIS_A.png", "prompt": "s"},
        ],
    }
    bad_rep = validate_step2a_reference_spec_chains(
        bad_specs,
        contract={
            "metadata": {
                "wardrobe_states": {
                    "NATHAN_A0_SHIRT": {"char_id": "NATHAN", "ref_path": "00_references/REF_CHAR_NATHAN_BLIZZARD.png"},
                }
            }
        },
    )
    codes = {i["code"] for i in bad_rep["issues"]}
    assert not bad_rep["ok"]
    assert "UNANCHORED_CHAR_VARIANT" in codes
    assert "UNANCHORED_REVERSE_LOCATION" in codes
    assert "UNANCHORED_SEASON_LOCATION" in codes
    assert "CONFLICTING_WARDROBE_REF_REUSE" in codes

    good_specs = {
        "character_references": [
            {"character_id": "NATHAN", "sanitized_filename": "REF_CHAR_NATHAN_SUIT.png", "prompt": "suit"},
            {
                "character_id": "NATHAN",
                "sanitized_filename": "REF_CHAR_NATHAN_SWEATER.png",
                "anchor_ref": "00_references/REF_CHAR_NATHAN_SUIT.png",
                "prompt": "sweater",
            },
        ],
        "location_references": [
            {"location_id": "LOC_BRIDGE", "axis": "AXIS_A", "sanitized_filename": "REF_LOC_BRIDGE_AXIS_A.png", "prompt": "a"},
            {
                "location_id": "LOC_BRIDGE",
                "axis": "AXIS_B",
                "sanitized_filename": "REF_LOC_BRIDGE_AXIS_B.png",
                "anchor_ref": "00_references/REF_LOC_BRIDGE_AXIS_A.png",
                "prompt": "b",
            },
            {"location_id": "LOC_BAKERY_EXT", "axis": "AXIS_A", "sanitized_filename": "REF_LOC_BAKERY_EXT_AXIS_A.png", "prompt": "w"},
            {
                "location_id": "LOC_BAKERY_EXT_SPRING",
                "axis": "AXIS_A",
                "sanitized_filename": "REF_LOC_BAKERY_EXT_SPRING_AXIS_A.png",
                "anchor_ref": "00_references/REF_LOC_BAKERY_EXT_AXIS_A.png",
                "prompt": "s",
            },
        ],
    }
    good_rep = validate_step2a_reference_spec_chains(good_specs)
    assert good_rep["ok"], good_rep["issues"]


def test_muse_pool_step2a_topological_waves_and_fresh_job_isolation(tmp_path: Path) -> None:
    import asyncio
    import json
    from studio.muse import MusePage
    from studio.muse_pool import MultiAccountMusePool, PoolConsistencyError

    # 1. MusePage.build_hatch_image_prompt MUST enforce fresh-job workspace isolation
    img_prompt = MusePage.build_hatch_image_prompt("test shot", out_filename="SC03_SH020.png", ref_count=2)
    assert "CRITICAL FRESH-JOB ISOLATION" in img_prompt
    assert "IGNORE all older files in `/home/hatch/workspace/`" in img_prompt

    # 2. MultiAccountMusePool executes Wave 0 -> Wave 1 -> Wave 2 in strict topological order (NEVER drops future refs!)
    proj = tmp_path / "proj"
    (proj / "00_references").mkdir(parents=True)
    manifest = proj / "ref_manifest.json"
    manifest.write_text(
        json.dumps(
            {
                "aspect_ratio": "16:9",
                "location_references": [
                    {"sanitized_filename": "REF_LOC_A_AXIS_A.png", "prompt": "winter a"},
                    {
                        "sanitized_filename": "REF_LOC_A_AXIS_B.png",
                        "anchor_ref": "00_references/REF_LOC_A_AXIS_A.png",
                        "prompt": "winter b",
                    },
                    {
                        "sanitized_filename": "REF_LOC_A_SPRING_AXIS_A.png",
                        "anchor_ref": "00_references/REF_LOC_A_AXIS_A.png",
                        "prompt": "spring a",
                    },
                    {
                        "sanitized_filename": "REF_LOC_A_SPRING_AXIS_B.png",
                        "ref_images": ["00_references/REF_LOC_A_SPRING_AXIS_A.png", "00_references/REF_LOC_A_AXIS_B.png"],
                        "prompt": "spring b",
                    },
                ],
            }
        ),
        encoding="utf-8",
    )
    pool = MultiAccountMusePool(mock_mode=True, account_count=2, tabs_per_account=1, profiles_root=tmp_path / "profiles")
    res = asyncio.run(pool.run_manifest(manifest, proj, media_kind="ref"))
    assert res["ok"] and res["total"] == 4 and res["succeeded"] == 4
    assert res["consistency"]["dependency_waves"] == 3
    order = [r["shot_id"] for r in res["results"]]
    assert order.index("REF_LOC_A_AXIS_A") < order.index("REF_LOC_A_AXIS_B")
    assert order.index("REF_LOC_A_AXIS_A") < order.index("REF_LOC_A_SPRING_AXIS_A")
    assert order.index("REF_LOC_A_SPRING_AXIS_A") < order.index("REF_LOC_A_SPRING_AXIS_B")

    # 3. Missing external anchor ref MUST raise PoolConsistencyError (NEVER silently drop ref_images!)
    bad_manifest = proj / "bad_ref.json"
    bad_manifest.write_text(
        json.dumps(
            {
                "aspect_ratio": "16:9",
                "location_references": [
                    {
                        "sanitized_filename": "REF_LOC_X_AXIS_B.png",
                        "anchor_ref": "00_references/REF_LOC_MISSING_ANCHOR.png",
                        "prompt": "b",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(PoolConsistencyError):
        asyncio.run(pool.run_manifest(bad_manifest, proj, media_kind="ref"))
