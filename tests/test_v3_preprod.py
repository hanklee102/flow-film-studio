"""Milestone 3 Tests: Stages 04, 05, 06 (Character & World Bible, Storyboard & QC, Reference & Frame Registry)."""

from __future__ import annotations

import hashlib
from pathlib import Path

from PIL import Image
import pytest

from studio.db import DB
from studio.dependency_graph import ArtifactManifest, add_dependency
from studio.preprod_engine import (
    STORYBOARD_MANDATORY_FIELDS,
    STORYBOARD_QC_CRITERIA,
    CharacterWorldManager,
    ImageHealthError,
    ReferenceFrameRegistry,
    StoryboardPlanner,
    evaluate_storyboard_qc,
    needs_regeneration,
    probe_image_health,
)
from studio.state_machine import InvalidTransitionError


def _write_image(path: Path, fmt: str = "PNG", size: tuple[int, int] = (64, 64), color: tuple[int, int, int] = (30, 90, 160)) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    im = Image.new("RGB", size, color=color)
    im.save(path, format=fmt)
    return path


def _setup_two_branch_film(tmp_path: Path, *, aspect_ratio: str = "16:9") -> dict[str, object]:
    db = DB(tmp_path / "preprod.db")
    film = db.create_film(
        "Phim Preprod V3",
        settings={
            "aspect_ratio": aspect_ratio,
            "visual_style": "Cinematic realistic Vietnamese drama, 35mm film lens",
            "accent": "nam",
            "minutes": 0.5,
        },
    )
    fid = int(film["id"])
    world = CharacterWorldManager(db)
    planner = StoryboardPlanner(db, world)
    registry = ReferenceFrameRegistry(db, world)

    char_a = world.register_character(
        fid,
        name="Nam",
        char_key="nam",
        role="Protagonist",
        gender="male",
        age=28,
        physical_appearance="28-year-old Vietnamese man, sharp eyes, small mole under left eye",
        costume_default="navy zip jacket",
        hairstyle_default="short neat black hair",
        identity_locked=True,
        costume_locked=True,
    )
    char_b = world.register_character(
        fid,
        name="Linh",
        char_key="linh",
        role="Co-lead",
        gender="female",
        age=25,
        physical_appearance="25-year-old Vietnamese woman, expressive dark eyes",
        costume_default="cream silk blouse",
        hairstyle_default="shoulder-length layered black hair",
        identity_locked=True,
        costume_locked=True,
    )

    loc_a = world.register_location(
        fid,
        name="Phòng Làm Việc Đêm",
        location_key="phong_lam_viec",
        description="Dark minimalist apartment office with two trading monitors",
        color_palette="cool midnight blue and slate",
        time_of_day_default="Đêm khuya",
        lighting_variants=[
            {
                "variant_key": "night_blue",
                "label": "Cold blue 2AM lighting",
                "time_of_day": "Đêm khuya",
                "mood": "dim nocturnal blue lighting",
            },
            {
                "variant_key": "crimson_alert",
                "label": "Crimson alert strobe",
                "time_of_day": "Đêm khuya",
                "mood": "crimson red alert lighting",
            },
        ],
    )
    loc_b = world.register_location(
        fid,
        name="Quán Trà Sáng",
        location_key="quan_tra",
        description="Sunlit wooden tea shop overlooking quiet street",
        color_palette="warm amber and soft cream",
        time_of_day_default="Hoàng hôn",
        lighting_variants=[
            {
                "variant_key": "golden_dusk",
                "label": "Warm golden dusk",
                "time_of_day": "Hoàng hôn",
                "mood": "warm golden sunset lighting",
            }
        ],
    )

    prop_a = world.register_prop(
        fid,
        name="Đồng hồ vỡ",
        prop_key="dong_ho_vo",
        description="Vintage brass pocket watch with cracked crystal fixed at 02:00",
        material_details="aged brass and cracked mineral glass",
        owner_character_id=int(char_a["id"]),
        continuity_rules="Always held in left hand or placed on desk",
    )
    prop_b = world.register_prop(
        fid,
        name="Phong thư niêm sáp",
        prop_key="phong_thu",
        description="Cream paper envelope with emerald wax seal",
        material_details="textured cotton paper and green wax",
        owner_character_id=int(char_b["id"]),
    )

    scene_1 = db.upsert_scene(
        fid,
        1,
        title="Cảnh 1: Phòng đêm",
        location_id=int(loc_a["id"]),
        location_name=loc_a["name"],
        time_of_day="Đêm khuya",
        lighting_mood="dim nocturnal blue lighting",
        color_palette="cool midnight blue",
        continuity_notes="Nam is alone with the cracked watch",
    )
    scene_2 = db.upsert_scene(
        fid,
        2,
        title="Cảnh 2: Quán trà hoàng hôn",
        location_id=int(loc_b["id"]),
        location_name=loc_b["name"],
        time_of_day="Hoàng hôn",
        lighting_mood="warm golden sunset lighting",
        color_palette="warm amber and gold",
        continuity_notes="Linh examines the sealed envelope",
    )

    shots = db.upsert_shots(
        fid,
        [
            {
                "idx": 0,
                "scene_num": 1,
                "scene_id": int(scene_1["id"]),
                "shot_order": 1,
                "intended_duration": 5.0,
                "duration_sec": 5.0,
                "shot_type": "medium close-up",
                "camera_level": "eye-level",
                "camera_angle": "low-angle",
                "camera_movement": "slow push-in",
                "camera": "slow push-in",
                "characters": ["Nam"],
                "character_ids": [int(char_a["id"])],
                "prop_ids": [int(prop_a["id"])],
                "location_id": int(loc_a["id"]),
                "sides": {"Nam": "left"},
                "action": "Nam lifts Đồng hồ vỡ toward the dim blue monitor glow",
                "movement_direction": "Nam raises left hand forward-right while camera pushes in",
                "lighting": "dim nocturnal blue lighting",
                "color_tone": "cool midnight blue",
                "lines": [{"speaker": "Nam", "to": "Nam", "text": "Còn đúng hai phút nữa thôi."}],
                "sound_requirements": ["watch ticking", "low monitor hum"],
            },
            {
                "idx": 1,
                "scene_num": 2,
                "scene_id": int(scene_2["id"]),
                "shot_order": 2,
                "intended_duration": 6.5,
                "duration_sec": 6.5,
                "shot_type": "medium shot",
                "camera_level": "eye-level",
                "camera_angle": "front-three-quarter",
                "camera_movement": "gentle pan right",
                "camera": "gentle pan right",
                "characters": ["Linh"],
                "character_ids": [int(char_b["id"])],
                "prop_ids": [int(prop_b["id"])],
                "location_id": int(loc_b["id"]),
                "sides": {"Linh": "right"},
                "action": "Linh turns Phong thư niêm sáp over near the sunlit tea table",
                "movement_direction": "Linh leans left toward table while camera pans right",
                "lighting": "warm golden sunset lighting",
                "color_tone": "warm amber gold",
                "lines": [{"speaker": "Linh", "to": "", "text": "Bức thư này gửi từ năm ngoái."}],
                "sound_requirements": ["paper rustle", "tea cup clink"],
            },
        ],
    )

    return {
        "db": db,
        "film": film,
        "fid": fid,
        "world": world,
        "planner": planner,
        "registry": registry,
        "char_a": char_a,
        "char_b": char_b,
        "loc_a": loc_a,
        "loc_b": loc_b,
        "prop_a": prop_a,
        "prop_b": prop_b,
        "scene_1": scene_1,
        "scene_2": scene_2,
        "shot_1": shots[0],
        "shot_2": shots[1],
    }


def test_stage04_dynamic_character_states_and_locks(tmp_path: Path) -> None:
    ctx = _setup_two_branch_film(tmp_path)
    db: DB = ctx["db"]  # type: ignore[assignment]
    fid: int = ctx["fid"]  # type: ignore[assignment]
    world: CharacterWorldManager = ctx["world"]  # type: ignore[assignment]
    char_a = ctx["char_a"]  # type: ignore[index]
    char_b = ctx["char_b"]  # type: ignore[index]
    scene_1 = ctx["scene_1"]  # type: ignore[index]
    scene_2 = ctx["scene_2"]  # type: ignore[index]
    shot_1 = ctx["shot_1"]  # type: ignore[index]
    shot_2 = ctx["shot_2"]  # type: ignore[index]

    # Identity & costume locks + voice contrast are persisted
    assert char_a["identity_locked"] is True
    assert char_a["costume_locked"] is True
    assert char_a["face_reference"]
    assert char_a["hairstyle_reference"]
    assert char_a["voice_reference"]
    assert char_a["voice_profile"]["accent"] == "Nam"
    assert char_a["voice_profile"]["pitch_timbre"] != char_b["voice_profile"]["pitch_timbre"]

    # Dynamic per-scene and per-shot character_states (never locked to one static outfit/expression)
    cs_sc1 = world.set_character_state(
        fid,
        int(char_a["id"]),
        scene_id=int(scene_1["id"]),
        costume="navy zip jacket",
        emotional_state="calm",
        expression="focused steady eyes",
        lighting_condition="dim nocturnal blue lighting",
        mark_downstream_dirty=False,
    )
    cs_sc2 = world.set_character_state(
        fid,
        int(char_a["id"]),
        scene_id=int(scene_2["id"]),
        costume="torn rain-soaked trench coat",
        hairstyle="wet disheveled hair",
        physical_state="bruised left cheek",
        injury_state="bandaged left wrist",
        emotional_state="panicked",
        expression="wide tense eyes",
        lighting_condition="crimson red alert lighting",
        mark_downstream_dirty=False,
    )
    cs_sh2 = world.set_character_state(
        fid,
        int(char_a["id"]),
        scene_id=int(scene_2["id"]),
        shot_id=int(shot_2["id"]),
        emotional_state="determined",
        expression="clenched jaw",
        props_carried=["dong_ho_vo"],
        mark_downstream_dirty=False,
    )
    assert cs_sc1["id"] != cs_sc2["id"] != cs_sh2["id"]

    # Resolve state for Scene 1 Shot 1 -> calm navy zip jacket
    resolved_1 = world.resolve_character_state(
        fid, int(char_a["id"]), scene_id=int(scene_1["id"]), shot_id=int(shot_1["id"])
    )
    assert resolved_1["identity_locked"] is True
    assert resolved_1["physical_appearance"] == char_a["physical_appearance"]
    assert resolved_1["costume"] == "navy zip jacket"
    assert resolved_1["emotional_state"] == "calm"
    assert resolved_1["injury_state"] == ""

    # Resolve state for Scene 2 Shot 2 -> inherits Scene 2 torn trench coat + injury, overrides shot expression/props!
    resolved_2 = world.resolve_character_state(
        fid, int(char_a["id"]), scene_id=int(scene_2["id"]), shot_id=int(shot_2["id"])
    )
    assert resolved_2["identity_locked"] is True
    assert resolved_2["physical_appearance"] == char_a["physical_appearance"]
    assert resolved_2["costume"] == "torn rain-soaked trench coat"
    assert resolved_2["hairstyle"] == "wet disheveled hair"
    assert resolved_2["injury_state"] == "bandaged left wrist"
    assert resolved_2["emotional_state"] == "determined"
    assert resolved_2["expression"] == "clenched jaw"
    assert resolved_2["lighting_condition"] == "crimson red alert lighting"
    assert resolved_2["props_carried"] == ["dong_ho_vo"]

    # Stage 04 technical completion vs human artistic approval
    st_done = world.complete_stage(fid, actor="system")
    assert st_done["status"] == "COMPLETED"
    with pytest.raises(InvalidTransitionError):
        world.approve_stage(fid, actor="system")
    st_app = world.approve_stage(fid, actor="director", reason="World bible locked")
    assert st_app["status"] == "APPROVED"
    assert len(db.list_approval_records(fid, stage_name="stage_04_world_bible")) == 1


def test_stage04_and_06_selective_downstream_dirty_marking(tmp_path: Path) -> None:
    ctx = _setup_two_branch_film(tmp_path)
    db: DB = ctx["db"]  # type: ignore[assignment]
    fid: int = ctx["fid"]  # type: ignore[assignment]
    world: CharacterWorldManager = ctx["world"]  # type: ignore[assignment]
    planner: StoryboardPlanner = ctx["planner"]  # type: ignore[assignment]
    registry: ReferenceFrameRegistry = ctx["registry"]  # type: ignore[assignment]

    char_a = ctx["char_a"]  # type: ignore[index]
    char_b = ctx["char_b"]  # type: ignore[index]
    loc_a = ctx["loc_a"]  # type: ignore[index]
    loc_b = ctx["loc_b"]  # type: ignore[index]
    prop_a = ctx["prop_a"]  # type: ignore[index]
    prop_b = ctx["prop_b"]  # type: ignore[index]
    scene_1 = ctx["scene_1"]  # type: ignore[index]
    scene_2 = ctx["scene_2"]  # type: ignore[index]
    shot_1 = ctx["shot_1"]  # type: ignore[index]
    shot_2 = ctx["shot_2"]  # type: ignore[index]

    # Add a 3rd shot in Scene 2 that only uses char_a (with a per-shot state) so we can verify
    # character_state & location isolation across shots cleanly.
    shots_all = db.upsert_shots(
        fid,
        [
            shot_1,
            shot_2,
            {
                "idx": 2,
                "scene_num": 2,
                "scene_id": int(scene_2["id"]),
                "shot_order": 3,
                "intended_duration": 4.0,
                "duration_sec": 4.0,
                "shot_type": "close-up reaction shot",
                "camera_level": "eye-level",
                "camera_angle": "eye-level straight-on",
                "camera_movement": "slow push-in",
                "camera": "slow push-in",
                "characters": ["Nam"],
                "character_ids": [int(char_a["id"])],
                "prop_ids": [],
                "location_id": int(loc_b["id"]),
                "sides": {"Nam": "left"},
                "action": "Nam steps into the tea shop doorway catching his breath",
                "movement_direction": "Nam enters frame-left toward center",
                "lighting": "warm golden sunset lighting",
                "color_tone": "warm amber gold",
                "lines": [],
                "sound_requirements": ["door chime"],
            },
        ],
    )
    shot_1_id = int(shots_all[0]["id"])
    shot_2_id = int(shots_all[1]["id"])
    shot_3_id = int(shots_all[2]["id"])

    # Create character_state for Nam ONLY in shot 3
    cs_sh3 = world.set_character_state(
        fid,
        int(char_a["id"]),
        scene_id=int(scene_2["id"]),
        shot_id=shot_3_id,
        costume="dusty overcoat",
        emotional_state="breathless",
        mark_downstream_dirty=False,
    )

    # Register & approve reference images for Branch A and Branch B
    ref_a = registry.register_reference(
        fid,
        entity_type="character",
        entity_id=int(char_a["id"]),
        ref_key="char_nam",
        file_path=_write_image(tmp_path / "refs" / "char_nam.png"),
        prompt_text="3-angle turnaround Nam",
    )
    ref_b = registry.register_reference(
        fid,
        entity_type="character",
        entity_id=int(char_b["id"]),
        ref_key="char_linh",
        file_path=_write_image(tmp_path / "refs" / "char_linh.png"),
        prompt_text="3-angle turnaround Linh",
    )
    ref_loc_a = registry.register_reference(
        fid,
        entity_type="location",
        entity_id=int(loc_a["id"]),
        ref_key="loc_a",
        file_path=_write_image(tmp_path / "refs" / "loc_a.png"),
        prompt_text="empty dark room",
    )
    ref_loc_b = registry.register_reference(
        fid,
        entity_type="location",
        entity_id=int(loc_b["id"]),
        ref_key="loc_b",
        file_path=_write_image(tmp_path / "refs" / "loc_b.png"),
        prompt_text="empty tea shop",
    )
    ref_prop_a = registry.register_reference(
        fid,
        entity_type="prop",
        entity_id=int(prop_a["id"]),
        ref_key="prop_watch",
        file_path=_write_image(tmp_path / "refs" / "prop_watch.png"),
        prompt_text="watch plate",
    )
    ref_prop_b = registry.register_reference(
        fid,
        entity_type="prop",
        entity_id=int(prop_b["id"]),
        ref_key="prop_letter",
        file_path=_write_image(tmp_path / "refs" / "prop_letter.png"),
        prompt_text="letter plate",
    )

    for ref_item in (ref_a, ref_b, ref_loc_a, ref_loc_b, ref_prop_a, ref_prop_b):
        registry.approve_reference(fid, int(ref_item["id"]), actor="director")

    # Build & approve storyboards for all 3 shots
    sb_res = planner.design_storyboard(fid, run_qc=True)
    assert sb_res["qc"]["passed"] is True  # type: ignore[index]
    sbs_by_shot = {int(s["shot_id"]): s for s in sb_res["storyboards"]}  # type: ignore[union-attr]
    for sb in sbs_by_shot.values():
        planner.approve_storyboard_shot(fid, storyboard_id=int(sb["id"]), actor="director")

    # Register & approve start frames + downstream mock clips for shots 1, 2, 3
    frame_plans = {p["shot_id"]: p for p in registry.plan_shot_frames(fid)}  # type: ignore[union-attr]
    frames = {}
    clips = {}
    for sh_id in (shot_1_id, shot_2_id, shot_3_id):
        fp = _write_image(tmp_path / "frames" / f"shot_{sh_id}.png")
        reg = registry.register_shot_frame(
            fid,
            sh_id,
            frame_role="start_frame",
            file_path=fp,
            prompt_text=frame_plans[sh_id]["start_frame"]["prompt_text"],
            settings=frame_plans[sh_id]["start_frame"]["settings"],
            input_hashes=frame_plans[sh_id]["input_hashes"],
        )
        registry.approve_reference(fid, int(reg["reference"]["id"]), actor="director")
        frames[sh_id] = reg
        clip_path = tmp_path / "clips" / f"shot_{sh_id}.mp4"
        clip_path.parent.mkdir(parents=True, exist_ok=True)
        clip_path.write_bytes(b"\x00\x00\x00\x18ftypmp42MOCK_CLIP_" + str(sh_id).encode())
        clip_art = ArtifactManifest.register(
            db,
            project_id=fid,
            file_path=clip_path,
            artifact_type="clip",
            validation_status="VALID",
            dependency_refs=[{"node_type": "artifact", "node_id": reg["manifest_uid"]}],
        )
        clips[sh_id] = clip_art

    # 1) Update Nam's shot-3 character_state -> ONLY shot 3's storyboard/shot/frame/clip become dirty!
    world.update_character_or_world(
        fid,
        "character_state",
        int(cs_sh3["id"]),
        costume="mud-stained trench coat",
        reason="shot_3_wardrobe_shift",
    )
    assert db.get_storyboard_asset(int(sbs_by_shot[shot_3_id]["id"]))["dirty"] is True  # type: ignore[index]
    assert db.get_shot(shot_3_id)["dirty"] is True  # type: ignore[index]
    assert db.get_reference_asset(int(frames[shot_3_id]["reference"]["id"]))["status"] == "NEEDS_REVIEW"  # type: ignore[index]
    assert db.get_artifact_manifest(clips[shot_3_id]["unique_id"])["validation_status"] == "STALE"  # type: ignore[index]

    # Shots 1 & 2 (even though shot 1 also stars Nam and shot 2 is in Scene 2!) stay COMPLETELY CLEAN!
    assert db.get_storyboard_asset(int(sbs_by_shot[shot_1_id]["id"]))["dirty"] is False  # type: ignore[index]
    assert db.get_storyboard_asset(int(sbs_by_shot[shot_1_id]["id"]))["approved"] is True  # type: ignore[index]
    assert db.get_storyboard_asset(int(sbs_by_shot[shot_2_id]["id"]))["dirty"] is False  # type: ignore[index]
    assert db.get_storyboard_asset(int(sbs_by_shot[shot_2_id]["id"]))["approved"] is True  # type: ignore[index]
    assert db.get_reference_asset(int(frames[shot_1_id]["reference"]["id"]))["status"] == "APPROVED"  # type: ignore[index]
    assert db.get_reference_asset(int(frames[shot_2_id]["reference"]["id"]))["status"] == "APPROVED"  # type: ignore[index]

    # 2) Update Character Nam upstream -> marks ref_a + shot 1 + shot 3 dirty, while Linh (shot 2) stays CLEAN!
    world.update_character_or_world(
        fid,
        "character",
        int(char_a["id"]),
        physical_appearance="28-year-old man with subtle eyebrow scar",
        reason="nam_appearance_changed",
    )
    assert db.get_reference_asset(int(ref_a["id"]))["dirty"] is True  # type: ignore[index]
    assert db.get_reference_asset(int(ref_a["id"]))["status"] == "NEEDS_REVIEW"  # type: ignore[index]
    assert db.get_storyboard_asset(int(sbs_by_shot[shot_1_id]["id"]))["dirty"] is True  # type: ignore[index]
    assert db.get_storyboard_asset(int(sbs_by_shot[shot_1_id]["id"]))["qc_status"] == "NEEDS_REVIEW"  # type: ignore[index]
    assert db.get_reference_asset(int(frames[shot_1_id]["reference"]["id"]))["status"] == "NEEDS_REVIEW"  # type: ignore[index]
    assert db.get_artifact_manifest(frames[shot_1_id]["manifest_uid"])["validation_status"] == "STALE"  # type: ignore[index]
    assert db.get_artifact_manifest(clips[shot_1_id]["unique_id"])["validation_status"] == "STALE"  # type: ignore[index]

    # Linh + Location B + Prop B + Shot 2 remain 100% untouched & APPROVED!
    assert db.get_reference_asset(int(ref_b["id"]))["dirty"] is False  # type: ignore[index]
    assert db.get_reference_asset(int(ref_b["id"]))["status"] == "APPROVED"  # type: ignore[index]
    assert db.get_reference_asset(int(ref_loc_b["id"]))["status"] == "APPROVED"  # type: ignore[index]
    assert db.get_reference_asset(int(ref_prop_b["id"]))["status"] == "APPROVED"  # type: ignore[index]
    assert db.get_storyboard_asset(int(sbs_by_shot[shot_2_id]["id"]))["dirty"] is False  # type: ignore[index]
    assert db.get_storyboard_asset(int(sbs_by_shot[shot_2_id]["id"]))["approved"] is True  # type: ignore[index]
    assert not db.get_shot(shot_2_id).get("dirty", False)  # type: ignore[union-attr]
    assert db.get_reference_asset(int(frames[shot_2_id]["reference"]["id"]))["status"] == "APPROVED"  # type: ignore[index]
    assert db.get_artifact_manifest(frames[shot_2_id]["manifest_uid"])["validation_status"] == "APPROVED"  # type: ignore[index]
    assert db.get_artifact_manifest(clips[shot_2_id]["unique_id"])["validation_status"] == "VALID"  # type: ignore[index]

    # 3) Update Location A upstream -> marks ref_loc_a and scene_1 dirty, still leaves scene_2/shot_2 clean!
    world.update_character_or_world(
        fid,
        "location",
        int(loc_a["id"]),
        description="Rain-streaked tall window behind trading desk",
        reason="loc_a_window_updated",
    )
    assert db.get_reference_asset(int(ref_loc_a["id"]))["status"] == "NEEDS_REVIEW"  # type: ignore[index]
    assert db.get_scene(int(scene_1["id"]))["dirty"] is True  # type: ignore[index]
    assert db.get_scene(int(scene_2["id"]))["dirty"] is False  # type: ignore[index]
    assert db.get_storyboard_asset(int(sbs_by_shot[shot_2_id]["id"]))["approved"] is True  # type: ignore[index]


def test_stage05_13_fields_aspect_ratio_and_single_shot_edit_approval(tmp_path: Path) -> None:
    ctx = _setup_two_branch_film(tmp_path, aspect_ratio="9:16")
    db: DB = ctx["db"]  # type: ignore[assignment]
    fid: int = ctx["fid"]  # type: ignore[assignment]
    planner: StoryboardPlanner = ctx["planner"]  # type: ignore[assignment]
    registry: ReferenceFrameRegistry = ctx["registry"]  # type: ignore[assignment]
    shot_1 = ctx["shot_1"]  # type: ignore[index]
    shot_2 = ctx["shot_2"]  # type: ignore[index]

    res = planner.design_storyboard(fid, run_qc=True)
    assert res["qc"]["passed"] is True  # type: ignore[index]
    assert res["qc"]["passed_count"] == 2  # type: ignore[index]
    sbs = res["storyboards"]
    assert len(sbs) == 2

    for sb in sbs:
        for field_name in STORYBOARD_MANDATORY_FIELDS:
            assert field_name in sb, f"Missing mandatory field {field_name}"
            val = sb[field_name]
            if field_name in ("dialogue_timing", "sound_cues"):
                assert isinstance(val, list) and len(val) >= 1
            else:
                assert isinstance(val, str) and val.strip() != ""

        prompt_txt = sb["storyboard_prompt"]
        assert "9:16" in prompt_txt
        assert "16:9" not in prompt_txt
        assert "NO borders" in prompt_txt
        assert "NO panel gridlines" in prompt_txt
        assert "NO text labels" in prompt_txt
        # Technical QC pass MUST NOT auto-grant artistic approval
        assert sb["qc_status"] == "PASS"
        assert sb["approved"] is False

    # Dialogue timing respects actual shot duration (5.0s / 6.5s)
    assert sbs[0]["dialogue_timing"][-1]["end_sec"] <= 5.0
    assert sbs[1]["dialogue_timing"][-1]["end_sec"] <= 6.5

    # Approve both shots as director (system actor rejected)
    with pytest.raises(InvalidTransitionError):
        planner.approve_storyboard_shot(fid, storyboard_id=int(sbs[0]["id"]), actor="system")

    app_1 = planner.approve_storyboard_shot(fid, storyboard_id=int(sbs[0]["id"]), actor="director", reason="Shot 1 framing crisp")
    app_2 = planner.approve_storyboard_shot(fid, storyboard_id=int(sbs[1]["id"]), actor="director", reason="Shot 2 warm balance")
    assert app_1["storyboard"]["approved"] is True
    assert app_2["storyboard"]["approved"] is True

    # Attach frames to both shots so we verify downstream dirty marking on single-shot edit
    f1 = registry.register_shot_frame(fid, int(shot_1["id"]), file_path=_write_image(tmp_path / "f1.png"))
    f2 = registry.register_shot_frame(fid, int(shot_2["id"]), file_path=_write_image(tmp_path / "f2.png"))
    registry.approve_reference(fid, int(f1["reference"]["id"]), actor="director")
    registry.approve_reference(fid, int(f2["reference"]["id"]), actor="director")

    # Edit ONLY shot 1 storyboard without regenerating shot 2
    edit_res = planner.edit_storyboard_shot(
        fid,
        storyboard_id=int(sbs[0]["id"]),
        composition="Single 9:16 tight dramatic close-up framing, Nam on LEFT, negative space right",
        movement_direction="Nam tilts Đồng hồ vỡ toward camera while camera performs slow push-in",
    )
    edited_sb1 = edit_res["storyboard"]
    untouched_sb2 = db.get_storyboard_asset(int(sbs[1]["id"]))
    assert edited_sb1["version"] == 2
    assert edited_sb1["approved"] is False
    assert edited_sb1["qc_status"] == "NEEDS_REVIEW"
    assert untouched_sb2 is not None
    assert untouched_sb2["version"] == 1
    assert untouched_sb2["approved"] is True
    assert untouched_sb2["qc_status"] == "PASS"

    # Shot 1 frame becomes stale while Shot 2 frame stays APPROVED
    assert db.get_reference_asset(int(f1["reference"]["id"]))["status"] == "NEEDS_REVIEW"  # type: ignore[index]
    assert db.get_reference_asset(int(f2["reference"]["id"]))["status"] == "APPROVED"  # type: ignore[index]

    # Re-QC and re-approve Shot 1 cleanly
    qc_after = evaluate_storyboard_qc(db, fid, storyboard_id=int(sbs[0]["id"]))
    assert qc_after["passed"] is True
    re_app = planner.approve_storyboard_shot(fid, storyboard_id=int(sbs[0]["id"]), actor="director")
    assert re_app["storyboard"]["approved"] is True


def test_stage05_storyboard_qc_failure_cases(tmp_path: Path) -> None:
    ctx = _setup_two_branch_film(tmp_path, aspect_ratio="16:9")
    db: DB = ctx["db"]  # type: ignore[assignment]
    fid: int = ctx["fid"]  # type: ignore[assignment]
    planner: StoryboardPlanner = ctx["planner"]  # type: ignore[assignment]

    res = planner.design_storyboard(fid, run_qc=True)
    sb1 = res["storyboards"][0]
    sb1_id = int(sb1["id"])
    orig_desc = sb1["shot_description"]
    orig_start = sb1["start_frame_desc"]
    orig_end = sb1["end_frame_desc"]
    orig_prompt = sb1["storyboard_prompt"]

    # 1. Missing prop failure
    planner.edit_storyboard_shot(
        fid,
        storyboard_id=sb1_id,
        shot_description="At Phòng Làm Việc Đêm (Đêm khuya): Nam looks toward empty monitor.",
        start_frame_description="Opening frame in Phòng Làm Việc Đêm: Nam on LEFT, lips closed, dim nocturnal blue lighting.",
        end_frame_description="Closing frame after movement: Nam gazes thoughtfully at desk, dim nocturnal blue lighting.",
    )
    qc_missing_prop = evaluate_storyboard_qc(db, fid, storyboard_id=sb1_id)
    assert qc_missing_prop["passed"] is False
    assert qc_missing_prop["verdict"] == "FAIL"
    assert qc_missing_prop["checks"]["props"]["passed"] is False
    assert any("Đồng hồ vỡ" in r for r in qc_missing_prop["failure_reasons"])
    # Approval without override must be blocked on FAIL
    with pytest.raises(InvalidTransitionError):
        planner.approve_storyboard_shot(fid, storyboard_id=sb1_id, actor="director")

    # Restore prop, test 2. Wrong camera angle failure (shot requires low-angle)
    planner.edit_storyboard_shot(
        fid,
        storyboard_id=sb1_id,
        shot_description=orig_desc,
        start_frame_description=orig_start,
        end_frame_description=orig_end,
        camera_angle="high-angle",
    )
    qc_wrong_angle = evaluate_storyboard_qc(db, fid, storyboard_id=sb1_id)
    assert qc_wrong_angle["passed"] is False
    assert qc_wrong_angle["checks"]["camera_angle"]["passed"] is False
    assert any("low-angle" in r for r in qc_wrong_angle["failure_reasons"])

    # Restore angle, test 3. Baked text / border / gridline rule violation
    planner.edit_storyboard_shot(
        fid,
        storyboard_id=sb1_id,
        camera_angle="low-angle",
        storyboard_prompt=orig_prompt + " Add 2x2 comic panel gridlines, white border, and text label 'SHOT 01'.",
    )
    qc_baked_text = evaluate_storyboard_qc(db, fid, storyboard_id=sb1_id)
    assert qc_baked_text["passed"] is False
    assert qc_baked_text["checks"]["composition"]["passed"] is False
    assert any("Baked text/border/panel-grid" in r for r in qc_baked_text["failure_reasons"])

    # Verify all 8 criteria keys exist and qc_reports logged every evaluation
    assert set(qc_baked_text["checks"].keys()) == set(STORYBOARD_QC_CRITERIA)
    reports = db.list_qc_reports(fid, stage_name="stage_05_storyboard", qc_domain="storyboard")
    assert len(reports) >= 4
    assert any(r["verdict"] == "FAIL" for r in reports)

    # 4. 180-degree axis flip failure & explicit human exception override requirement
    planner.edit_storyboard_shot(
        fid,
        storyboard_id=sb1_id,
        storyboard_prompt=orig_prompt,
        subject_position="Nam on RIGHT facing screen-left",
    )
    qc_flip = evaluate_storyboard_qc(db, fid, storyboard_id=sb1_id)
    assert qc_flip["passed"] is False
    assert qc_flip["checks"]["composition"]["passed"] is False
    assert qc_flip["checks"]["continuity"]["passed"] is False

    # Override without reason must fail; override with explicit human actor + reason logs EXCEPTION_OVERRIDE
    with pytest.raises(InvalidTransitionError):
        planner.approve_storyboard_shot(fid, storyboard_id=sb1_id, actor="director", allow_override=True, reason="")
    ovr = planner.approve_storyboard_shot(
        fid,
        storyboard_id=sb1_id,
        actor="director",
        allow_override=True,
        reason="Intentional axis crossing after beat cut",
    )
    assert ovr["approval"]["decision"] == "EXCEPTION_OVERRIDE"
    assert ovr["storyboard"]["approved"] is True


def test_stage06_skip_approved_unchanged_guard_and_versioning(tmp_path: Path) -> None:
    ctx = _setup_two_branch_film(tmp_path)
    db: DB = ctx["db"]  # type: ignore[assignment]
    fid: int = ctx["fid"]  # type: ignore[assignment]
    planner: StoryboardPlanner = ctx["planner"]  # type: ignore[assignment]
    registry: ReferenceFrameRegistry = ctx["registry"]  # type: ignore[assignment]
    char_a = ctx["char_a"]  # type: ignore[index]
    shot_1 = ctx["shot_1"]  # type: ignore[index]

    img_v1 = _write_image(tmp_path / "nam_v1.png", color=(40, 80, 120))
    prompt_v1 = "3-angle turnaround Nam, 16:9, no text"
    settings_v1 = {"aspect_ratio": "16:9", "model": "imagen"}
    inputs_v1 = {"char_version": 1, "char_hash": char_a["content_hash"]}

    # Unapproved COMPLETED asset still needs review/regeneration guard = True
    ref_v1 = registry.register_reference(
        fid,
        entity_type="character",
        entity_id=int(char_a["id"]),
        ref_key="char_nam_turnaround",
        file_path=img_v1,
        prompt_text=prompt_v1,
        settings=settings_v1,
        input_hashes=inputs_v1,
        status="COMPLETED",
        approved=False,
    )
    assert ref_v1["prompt_version"] == 1
    assert ref_v1["asset_version"] == 1
    assert ref_v1["content_hash"] == hashlib.sha256(img_v1.read_bytes()).hexdigest()
    assert needs_regeneration(ref_v1, prompt_v1, settings_v1, inputs_v1) is True

    # After human approval -> needs_regeneration MUST return False (skip!)
    approved_res = registry.approve_reference(fid, int(ref_v1["id"]), actor="director", reason="Turnaround matches")
    approved_ref = approved_res["reference"]
    assert needs_regeneration(approved_ref, prompt_v1, settings_v1, inputs_v1) is False

    # Any input/prompt/setting/file/hash change must flip needs_regeneration -> True
    assert needs_regeneration(approved_ref, prompt_v1 + " updated", settings_v1, inputs_v1) is True
    assert needs_regeneration(approved_ref, prompt_v1, {"aspect_ratio": "9:16", "model": "imagen"}, inputs_v1) is True
    assert needs_regeneration(approved_ref, prompt_v1, settings_v1, {"char_version": 2, "char_hash": "changed"}) is True

    # Tampered file on disk -> SHA-256 mismatch -> True
    img_v2 = _write_image(tmp_path / "nam_v2.png", color=(200, 30, 30))
    img_v1.write_bytes(img_v2.read_bytes())
    assert needs_regeneration(approved_ref, prompt_v1, settings_v1, inputs_v1) is True

    # Re-registering with new prompt & new image bumps prompt_version & asset_version
    ref_v2 = registry.register_reference(
        fid,
        entity_type="character",
        entity_id=int(char_a["id"]),
        ref_key="char_nam_turnaround",
        file_path=img_v2,
        prompt_text=prompt_v1 + " v2",
        settings=settings_v1,
        input_hashes=inputs_v1,
    )
    assert ref_v2["id"] == ref_v1["id"]
    assert ref_v2["prompt_version"] == 2
    assert ref_v2["asset_version"] == 2

    # Start/End frame planning skips approved unchanged start frame
    registry.approve_reference(fid, int(ref_v2["id"]), actor="director")
    planner.design_storyboard(fid, run_qc=True)
    plan_before = registry.plan_shot_frames(fid, int(shot_1["id"]))
    assert plan_before["start_frame"]["needs_regeneration"] is True  # type: ignore[index]
    assert plan_before["end_frame"]["planned"] is True  # type: ignore[index]

    frame_file = _write_image(tmp_path / "shot1_start.png")
    reg_frame = registry.register_shot_frame(
        fid,
        int(shot_1["id"]),
        frame_role="start_frame",
        file_path=frame_file,
        prompt_text=plan_before["start_frame"]["prompt_text"],  # type: ignore[index]
        settings=plan_before["start_frame"]["settings"],  # type: ignore[index]
        input_hashes=plan_before["input_hashes"],  # type: ignore[index]
    )
    registry.approve_reference(fid, int(reg_frame["reference"]["id"]), actor="director")

    plan_after = registry.plan_shot_frames(fid, int(shot_1["id"]))
    assert plan_after["start_frame"]["needs_regeneration"] is False  # type: ignore[index]
    assert plan_after["start_frame"]["skip_generation"] is True  # type: ignore[index]


def test_stage06_pillow_image_health_webp_in_png_and_corrupted_rejection(tmp_path: Path) -> None:
    ctx = _setup_two_branch_film(tmp_path)
    fid: int = ctx["fid"]  # type: ignore[assignment]
    registry: ReferenceFrameRegistry = ctx["registry"]  # type: ignore[assignment]
    char_a = ctx["char_a"]  # type: ignore[index]
    shot_1 = ctx["shot_1"]  # type: ignore[index]

    # 1. Real WEBP image saved with a .png filename (matching output/001_biet_truoc_gio_chay/ reality) -> MUST PASS!
    webp_as_png = _write_image(tmp_path / "webp_misnamed.png", fmt="WEBP", size=(128, 72))
    h_webp = probe_image_health(webp_as_png)
    assert h_webp["ok"] is True
    assert h_webp["detected_format"] == "WEBP"
    assert h_webp["mime_type"] == "image/webp"
    assert (h_webp["width"], h_webp["height"]) == (128, 72)

    ref_webp = registry.register_reference(
        fid,
        entity_type="face",
        entity_id=int(char_a["id"]),
        ref_key="face_webp_png",
        file_path=webp_as_png,
        prompt_text="face close-up",
    )
    assert ref_webp["mime_type"] == "image/webp"
    assert registry.approve_reference(fid, int(ref_webp["id"]), actor="director")["reference"]["approved"] is True

    # Also verify a real sample from output/001_biet_truoc_gio_chay/ if present on disk
    real_sample = Path("output/001_biet_truoc_gio_chay/01_khung_hinh_dau/shot_01_frame.png")
    if real_sample.is_file():
        h_real = probe_image_health(real_sample)
        assert h_real["ok"] is True
        assert h_real["detected_format"] == "WEBP"
        assert h_real["width"] > 0 and h_real["height"] > 0

    # 2. Missing file -> rejected
    missing_path = tmp_path / "does_not_exist.png"
    assert probe_image_health(missing_path)["error"] == "file_missing"
    with pytest.raises(ImageHealthError, match="file_missing"):
        registry.register_reference(
            fid, entity_type="character", entity_id=int(char_a["id"]), ref_key="bad_missing", file_path=missing_path
        )

    # 3. 0-byte file -> rejected
    empty_path = tmp_path / "empty.png"
    empty_path.write_bytes(b"")
    assert probe_image_health(empty_path)["error"] == "empty_file"
    with pytest.raises(ImageHealthError, match="empty_file"):
        registry.register_reference(
            fid, entity_type="character", entity_id=int(char_a["id"]), ref_key="bad_empty", file_path=empty_path
        )

    # 4. Garbage/corrupted bytes disguised as .png -> rejected
    garbage_path = tmp_path / "garbage.png"
    garbage_path.write_bytes(b"\x89PNG\r\n\x1a\nTHIS_IS_NOT_A_VALID_PNG_STREAM")
    assert probe_image_health(garbage_path)["ok"] is False
    with pytest.raises(ImageHealthError, match="corrupted_image"):
        registry.register_shot_frame(fid, int(shot_1["id"]), file_path=garbage_path)

    # 5. Truncated real PNG payload -> rejected cleanly!
    full_png = _write_image(tmp_path / "full.png", fmt="PNG", size=(256, 256))
    raw_png_bytes = full_png.read_bytes()
    trunc_png = tmp_path / "truncated.png"
    trunc_png.write_bytes(raw_png_bytes[: max(24, len(raw_png_bytes) // 2)])
    h_trunc = probe_image_health(trunc_png)
    assert h_trunc["ok"] is False
    assert h_trunc["error"] == "corrupted_image"
    with pytest.raises(ImageHealthError):
        registry.register_reference(
            fid, entity_type="character", entity_id=int(char_a["id"]), ref_key="bad_trunc", file_path=trunc_png
        )


def test_stage06_lighting_consistency_validation(tmp_path: Path) -> None:
    ctx = _setup_two_branch_film(tmp_path)
    db: DB = ctx["db"]  # type: ignore[assignment]
    fid: int = ctx["fid"]  # type: ignore[assignment]
    planner: StoryboardPlanner = ctx["planner"]  # type: ignore[assignment]
    registry: ReferenceFrameRegistry = ctx["registry"]  # type: ignore[assignment]
    shot_1 = ctx["shot_1"]  # type: ignore[index]

    planner.design_storyboard(fid, run_qc=True)
    ok_res = registry.validate_lighting_consistency(fid, persist_report=True)
    assert ok_res["passed"] is True
    assert ok_res["issues"] == []

    # Introduce conflicting daylight lighting inside a midnight scene
    planner.edit_storyboard_shot(
        fid,
        shot_id=int(shot_1["id"]),
        lighting="bright noon sunny daylight",
    )
    bad_res = registry.validate_lighting_consistency(fid, persist_report=True)
    assert bad_res["passed"] is False
    assert any(iss["type"] == "scene_lighting_mismatch" for iss in bad_res["issues"])
    reports = db.list_qc_reports(fid, stage_name="stage_06_refs_frames", qc_domain="lighting_consistency")
    assert len(reports) == 2 and reports[1]["verdict"] == "FAIL"


def test_bootstrap_from_film_bible_and_prop_invalidation(tmp_path: Path) -> None:
    db = DB(tmp_path / "bootstrap.db")
    bible = {
        "title": "Đêm Giao Dịch",
        "aspect_ratio": "16:9",
        "accent": "Bắc",
        "visual_style": "Cinematic 35mm realism",
        "characters": [
            {"id": "nam", "name": "Nam", "gender": "male", "age": 29, "appearance": "lean man", "wardrobe": "black hoodie"},
            {"id": "an", "name": "An", "gender": "female", "age": 26, "appearance": "sharp gaze", "wardrobe": "beige coat"},
        ],
        "locations": [
            {"id": "san_thuong", "name": "Sân thượng", "description": "Rainy city rooftop at night"},
        ],
        "props": [
            {"id": "chia_khoa", "name": "Chìa khóa đồng", "description": "Old tarnished brass key"},
        ],
        "scenes": [
            {
                "scene_num": 1,
                "title": "Gặp mặt trên sân thượng",
                "location_id": "san_thuong",
                "location_name": "Sân thượng",
                "time_of_day": "Đêm mưa",
                "characters": ["Nam", "An"],
            }
        ],
    }
    film = db.create_film("Đêm Giao Dịch", settings={"aspect_ratio": "16:9", "accent": "bac"})
    fid = int(film["id"])
    db.update_film(fid, bible=bible)
    shots = db.upsert_shots(
        fid,
        [
            {
                "idx": 0,
                "scene_num": 1,
                "characters": ["Nam"],
                "prop_ids": ["chia_khoa"],
                "sides": {"Nam": "left"},
                "action": "Nam holds Chìa khóa đồng under neon light",
                "lines": [{"speaker": "Nam", "to": "An", "text": "Anh tìm thấy rồi."}],
            },
            {
                "idx": 1,
                "scene_num": 1,
                "characters": ["An"],
                "prop_ids": [],
                "sides": {"An": "right"},
                "action": "An turns quietly in the rain",
                "lines": [],
            },
        ],
    )

    world = CharacterWorldManager(db)
    wb = world.bootstrap_from_film_bible(fid)
    assert len(wb["characters"]) == 2
    assert len(wb["locations"]) == 1
    assert len(wb["props"]) == 1
    assert len(wb["scenes"]) == 1

    planner = StoryboardPlanner(db, world)
    sb_res = planner.design_storyboard(fid, run_qc=True)
    assert sb_res["qc"]["passed"] is True  # type: ignore[index]
    sbs = sb_res["storyboards"]
    planner.approve_storyboard_shot(fid, storyboard_id=int(sbs[0]["id"]), actor="director")
    planner.approve_storyboard_shot(fid, storyboard_id=int(sbs[1]["id"]), actor="director")

    # Updating prop affects ONLY shot 0 storyboard, leaving shot 1 storyboard clean!
    prop_id = int(wb["props"][0]["id"])
    world.update_character_or_world(fid, "prop", prop_id, material_details="engraved antique silver key")
    assert db.get_storyboard_asset(int(sbs[0]["id"]))["dirty"] is True  # type: ignore[index]
    assert db.get_storyboard_asset(int(sbs[1]["id"]))["dirty"] is False  # type: ignore[index]
    assert db.get_storyboard_asset(int(sbs[1]["id"]))["approved"] is True  # type: ignore[index]
