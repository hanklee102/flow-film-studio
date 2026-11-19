"""Milestone 2 Tests: Stage 01 Concept Lock, Stage 02 Adaptive Scripts & Story QC, Stage 03 Flexible Breakdown."""

from __future__ import annotations

import copy
from pathlib import Path

import pytest

from studio.db import DB
from studio.dramaturgy import (
    adaptive_story_budget,
    count_speech_words,
    estimate_speech_duration_sec,
    lint_vietnamese_dialogue_naturalness,
    suggest_shot_camera_specs,
)
from studio.state_machine import InvalidTransitionError
from studio.story_engine import (
    CHARACTER_BIBLE_FIELDS,
    CONCEPT_REQUIRED_FIELDS,
    SHOT_V3_FIELDS,
    STORY_BEATS,
    STORY_QC_CRITERIA,
    ConceptDesigner,
    ConceptNotLockedError,
    ScriptBreakdownEngine,
    ScriptDeveloper,
    allocate_shot_durations,
    approve_breakdown,
    approve_story_qc,
    breakdown_script,
    build_character_bible,
    design_concept,
    develop_script,
    edit_concept,
    evaluate_story_qc,
    is_concept_locked,
    lock_concept,
    require_concept_locked,
)


def test_stage01_concept_design_edit_and_explicit_lock_gate(tmp_path: Path) -> None:
    db = DB(tmp_path / "stage01.db")
    film = db.create_film("Đêm Phố Cổ", {"minutes": 2.0})
    fid = int(film["id"])

    designer = ConceptDesigner(db=db)
    concept = designer.design(
        "Hai người bạn cũ đối chất về chiếc đồng hồ bị đánh tráo trong đêm mưa",
        film_id=fid,
        genre="Thriller tâm lý",
        duration_min=2.0,
        audience="Khán giả 18+",
        visual_style="Cinematic 35mm neo-noir Vietnamese drama",
        complexity="medium",
        language="vi",
        region="Bắc",
        pipeline_mode="short_film",
    )

    # All 12 mandatory fields must be present and non-empty
    for field_name in CONCEPT_REQUIRED_FIELDS:
        assert str(concept.get(field_name) or "").strip(), f"Missing Stage 01 field: {field_name}"

    assert concept["accent"] == "Bắc"
    assert concept["locked"] is False
    assert is_concept_locked(db, fid) is False

    # Production / script enforcement blocked before explicit user lock
    with pytest.raises(ConceptNotLockedError):
        require_concept_locked(db, fid)
    with pytest.raises(ConceptNotLockedError):
        develop_script(concept, db=db, film_id=fid, enforce_concept_lock=True)

    # Automated/system actors cannot lock concept
    with pytest.raises(InvalidTransitionError):
        designer.lock(fid, actor="system", reason="Auto-lock disallowed")

    # Edit draft before locking (updates v1 in place)
    edited = designer.edit(
        fid,
        {"title": "Mật Mã Đồng Hồ Cũ", "stakes": "Nếu sự thật lộ ra, cả hai mất toàn bộ sự nghiệp."},
        actor="director",
        reason="Sharpen stakes",
    )
    assert edited["title"] == "Mật Mã Đồng Hồ Cũ"
    assert edited["version_num"] == 1
    assert is_concept_locked(db, fid) is False

    # Explicit human lock persists across film_versions, stage_states, and approval_records
    lock_res = designer.lock(fid, actor="director", reason="Approved for script development")
    assert lock_res["locked"] is True
    assert is_concept_locked(db, fid) is True
    require_concept_locked(db, fid)  # Should pass cleanly now

    ver = db.get_active_film_version(fid)
    assert ver is not None and ver["locked"] is True
    assert ver["concept"]["title"] == "Mật Mã Đồng Hồ Cũ"

    st = db.get_stage_state(fid, "stage_01_concept")
    assert st is not None and st["status"] == "APPROVED"

    approvals = db.list_approval_records(fid, stage_name="stage_01_concept")
    assert any(a["decision"] == "LOCKED" and a["target_type"] == "concept" for a in approvals)
    assert any(a["decision"] == "APPROVED" and a["target_type"] == "stage" for a in approvals)

    # Editing an already-locked concept creates v2 unlocked and requires re-locking
    re_edited = edit_concept(db, fid, {"tone": "Lạnh lẽo, kịch tính cao độ"}, actor="director")
    assert re_edited["version_num"] == 2
    assert re_edited["locked"] is False
    assert is_concept_locked(db, fid) is False
    assert db.get_stage_state(fid, "stage_01_concept")["status"] == "NEEDS_REVIEW"  # type: ignore[index]


def test_stage02_adaptive_short_vs_feature_vs_series_and_character_bible(tmp_path: Path) -> None:
    db = DB(tmp_path / "stage02_modes.db")

    # 1. Short Film (2 minutes): compact structure, NEVER 90-min 3-act padding
    short_film = db.create_film("Ngắn 2 Phút", {"minutes": 2.0})
    short_fid = int(short_film["id"])
    short_concept = design_concept(
        "Lá thư nặc danh để lại trên bàn làm việc lúc nửa đêm",
        duration_min=2.0,
        pipeline_mode="short_film",
        region="Nam",
        db=db,
        film_id=short_fid,
    )
    lock_concept(db, short_fid, actor="director")

    short_script = develop_script(
        short_concept,
        characters=[
            {"name": "Minh", "gender": "male", "age": 28, "role": "protagonist"},
            {"name": "Khải", "gender": "male", "age": 29, "role": "antagonist"},
            {"name": "Linh", "gender": "female", "age": 25, "role": "foil"},
        ],
        db=db,
        film_id=short_fid,
        enforce_concept_lock=True,
    )
    assert short_script["pipeline_mode"] == "short_film"
    assert short_script["structure_mode"] == "compact_3beat"
    assert short_script["padded_three_act"] is False
    assert len(short_script["acts"]) == 1
    assert 2 <= len(short_script["scenes"]) <= 4
    assert short_script["prioritizes_hook"] is True
    assert short_script["prioritizes_payoff"] is True

    # Verify all 11 narrative beats supported
    for beat_key in STORY_BEATS:
        assert beat_key in short_script["beats"], f"Missing beat '{beat_key}'"

    # Verify all 13 Character Bible fields + voice contrast between colliding male adults
    assert len(short_script["characters"]) == 3
    for ch in short_script["characters"]:
        for cf in CHARACTER_BIBLE_FIELDS:
            assert cf in ch, f"Character '{ch.get('name')}' missing field '{cf}'"
            if cf not in ("relationships", "voice_profile"):
                assert str(ch[cf]).strip(), f"Character '{ch.get('name')}' has empty '{cf}'"
        assert isinstance(ch["relationships"], list) and len(ch["relationships"]) >= 1
        assert isinstance(ch["voice_profile"], dict) and ch["voice_profile"].get("voice_brief")
        assert ch["voice_profile"]["accent"] == "Nam"

    male_timbres = [c["voice_profile"]["pitch_timbre"] for c in short_script["characters"] if c["voice_profile"]["gender"] == "male"]
    assert len(set(male_timbres)) == 2, f"Expected contrasted timbres for colliding male adults, got {male_timbres}"

    # Persisted to DB characters table
    db_chars = db.list_characters(film_id=short_fid)
    assert len(db_chars) == 3
    assert all(c["ghost"] and c["lie"] and c["want"] and c["need"] for c in db_chars)

    # 2. Feature Film (90 minutes): 3 acts -> sequences -> scenes + production_batches + character arcs
    feat_concept = design_concept(
        "Cuộc điều tra đường dây giả mạo ký ức kéo dài suốt ba thập kỷ",
        duration_min=90.0,
        pipeline_mode="feature_film",
        genre="Mystery Thriller",
        region="Bắc",
    )
    feat_script = develop_script(feat_concept)
    assert feat_script["pipeline_mode"] == "feature_film"
    assert feat_script["structure_mode"] == "three_act"
    assert feat_script["padded_three_act"] is True
    assert len(feat_script["acts"]) == 3
    assert len(feat_script["sequences"]) >= 6
    assert len(feat_script["scenes"]) >= 12
    assert len(feat_script["production_batches"]) >= 6
    assert abs(feat_script["estimated_duration_sec"] - 5400.0) < 5.0

    # 3. Series Mode (Episode 2 of 3): Episode Bible, cross-episode arc, relationship progression, cliffhanger & recap
    ep_concept = design_concept(
        "Manh mối chiếc đồng hồ dẫn tới căn phòng bí mật dưới hầm nhà hát",
        duration_min=3.0,
        pipeline_mode="series",
        region="Trung",
        episode_num=2,
    )
    series_ctx = {
        "title": "Bóng Tối Sông Hương",
        "central_question": "Ai đã đánh tráo bản di chúc cổ?",
        "episode_num": 2,
        "episode_count": 3,
        "episodes": [
            {"episode_num": 1, "title": "Đêm Sương", "synopsis": "Phát hiện đồng hồ cổ.", "hook": "Tên Khải xuất hiện trên bản vẽ."},
            {"episode_num": 2, "title": "Mật Thất", "synopsis": "Minh và Linh đột nhập hầm nhà hát.", "hook": "Cánh cửa mật thất sập xuống."},
            {"episode_num": 3, "title": "Bình Minh", "synopsis": "Đối chất cuối cùng.", "hook": "Sự thật phơi bày."},
        ],
    }
    ep_script = develop_script(ep_concept, series_context=series_ctx)
    assert ep_script["pipeline_mode"] == "series"
    assert ep_script["structure_mode"] == "episodic_arc"
    ep_bible = ep_script["episode_bible"]
    assert ep_bible is not None
    assert ep_bible["episode_num"] == 2
    assert ep_bible["cross_episode_arc"]["next_episode_num"] == 3
    assert len(ep_bible["relationship_progression"]) >= 1
    assert ep_bible["cliffhanger"]["has_cliffhanger"] is True
    assert "Cánh cửa mật thất" in ep_bible["cliffhanger"]["hook_text"]
    assert ep_bible["recap_metadata"]["required"] is True
    assert len(ep_bible["recap_metadata"]["prior_episodes"]) == 1
    assert len(ep_bible["persistent_character_ids"]) == len(ep_script["characters"])


def test_stage02_story_qc_catches_causal_address_setup_payoff_without_auto_approving_art(tmp_path: Path) -> None:
    db = DB(tmp_path / "story_qc.db")
    film = db.create_film("Phim Kiểm Định QC", {"minutes": 2.0})
    fid = int(film["id"])

    concept = design_concept(
        "Bí mật hợp đồng bị tráo đổi trước giờ ký kết",
        duration_min=2.0,
        pipeline_mode="short_film",
        region="Nam",
        db=db,
        film_id=fid,
    )
    lock_concept(db, fid, actor="director")

    dev = ScriptDeveloper(db=db)
    clean_script = dev.develop(
        concept,
        film_id=fid,
        characters=[
            {"name": "Minh", "gender": "male", "age": 28, "role": "protagonist"},
            {"name": "Linh", "gender": "female", "age": 25, "role": "foil"},
        ],
        address_table=[
            {"from": "Minh", "to": "Linh", "self": "tôi", "other": "cô", "from_scene": 1},
            {"from": "Linh", "to": "Minh", "self": "tôi", "other": "anh", "from_scene": 1},
        ],
    )

    # 1. Clean script passes technical checks, NEVER auto-approves artistic quality
    clean_qc = dev.evaluate_qc(clean_script, film_id=fid)
    assert set(clean_qc["criteria"].keys()) == set(STORY_QC_CRITERIA)
    assert clean_qc["technical_passed"] is True
    assert clean_qc["verdict"] == "NEEDS_REVIEW"
    assert clean_qc["artistic_approved"] is False
    assert clean_qc["single_score_auto_decision"] is False
    assert clean_qc["score"] is None
    assert clean_qc["needs_user_approval"] is True
    assert len(clean_qc["subjective_observations"]) >= 3
    assert all(obs["needs_user_approval"] is True and obs["auto_approved"] is False for obs in clean_qc["subjective_observations"])
    assert db.get_stage_state(fid, "stage_02_script")["status"] == "NEEDS_REVIEW"  # type: ignore[index]

    qc_rows = db.list_qc_reports(fid, stage_name="stage_02_script", qc_domain="story")
    assert len(qc_rows) == 1 and qc_rows[0]["verdict"] == "NEEDS_REVIEW"

    # System cannot approve subjective quality; human actor can
    with pytest.raises(InvalidTransitionError):
        dev.approve_qc(fid, actor="system")
    approved = dev.approve_qc(fid, actor="director", reason="Emotional arc and dialogue work well")
    assert approved["stage_state"]["status"] == "APPROVED"

    # 2. Bad causal logic + bad Vietnamese address + unresolved setup without payoff + unforeshadowed twist
    bad_script = copy.deepcopy(clean_script)
    # Causal error: reverse inciting_incident after climax + missing precondition
    bad_script["beats"]["inciting_incident"]["scene_num"] = 3
    bad_script["beats"]["climax"]["scene_num"] = 1
    bad_script["scenes"][1]["requires"] = ["chìa_khóa_bí_mật_chưa_từng_xuất_hiện"]
    # Setup without payoff
    bad_script["beats"]["setup_payoff"].append(
        {
            "setup_id": "hop_go_bi_an",
            "setup_scene": 1,
            "setup_detail": "Minh giấu chiếc hộp gỗ dưới gầm bàn.",
            "payoff_scene": None,
            "payoff_detail": "",
            "resolved": False,
        }
    )
    # Twist without foreshadowing or logic
    bad_script["beats"]["plot_twist"] = [
        {
            "twist_id": "twist_sudden",
            "scene_num": 1,
            "revelation": "Người lạ đột nhiên là anh sinh đôi.",
            "logical_basis": "",
            "foreshadowed_by": [],
        }
    ]
    # Vietnamese address violation: Minh uses "mày/tao" instead of "tôi/cô"
    bad_script["scenes"][0]["shots"][2]["lines"] = [
        {"speaker": "Minh", "to": "Linh", "text": "Mày đừng có nói dối tao thêm một giây nào nữa!"}
    ]
    bad_script["scenes"][0]["shots"][2]["dialogue"] = bad_script["scenes"][0]["shots"][2]["lines"]

    bad_qc = evaluate_story_qc(bad_script, db=db, film_id=fid)
    assert bad_qc["technical_passed"] is False
    assert bad_qc["verdict"] == "FAIL"
    assert bad_qc["criteria"]["causal_logic"]["passed"] is False
    assert bad_qc["criteria"]["setup_payoff_balance"]["passed"] is False
    assert bad_qc["criteria"]["twist_logic"]["passed"] is False
    assert bad_qc["criteria"]["natural_vietnamese_dialogue"]["passed"] is False
    assert len(bad_qc["failure_reasons"]) >= 4
    assert db.get_stage_state(fid, "stage_02_script")["status"] == "FAILED"  # type: ignore[index]

    # Human approval cannot bypass failed objective technical gate on stage 02
    with pytest.raises(InvalidTransitionError):
        approve_story_qc(db, fid, actor="director")

    # 3. Forcing 3-act 90-min bloat onto a 2-minute short_film fails pacing & duration_match
    bloated_short = copy.deepcopy(clean_script)
    bloated_short["acts"] = [{"act_num": 1}, {"act_num": 2}, {"act_num": 3}]
    bloated_short["scenes"] = [
        {"scene_num": i + 1, "summary": f"Cảnh thừa {i + 1}", "target_duration_sec": 300.0, "shots": []}
        for i in range(15)
    ]
    bloat_qc = evaluate_story_qc(bloated_short)
    assert bloat_qc["technical_passed"] is False
    assert bloat_qc["criteria"]["pacing"]["passed"] is False
    assert bloat_qc["criteria"]["duration_match"]["passed"] is False


def test_stage03_hierarchical_breakdown_19_fields_and_flexible_non_8s_durations(tmp_path: Path) -> None:
    # 1. Direct flexible duration allocator check across varied shots (never forced to 8s)
    sample_shots = [
        {
            "shot_order": 1,
            "scene_num": 1,
            "beat_type": "establishing",
            "action": "Wide opening of quiet rain-swept workshop.",
            "lines": [],
        },
        {
            "shot_order": 2,
            "scene_num": 1,
            "beat_type": "insert",
            "action": "Close-up on brass watch dial.",
            "lines": [],
        },
        {
            "shot_order": 3,
            "scene_num": 1,
            "beat_type": "dialogue",
            "action": "Minh slides the watch forward.",
            "lines": [{"speaker": "Minh", "to": "Linh", "text": "Cô nhìn kỹ đi."}],  # 4 syllables
        },
        {
            "shot_order": 4,
            "scene_num": 2,
            "beat_type": "dialogue",
            "action": "Linh responds firmly.",
            "lines": [
                {
                    "speaker": "Linh",
                    "to": "Minh",
                    "text": "Tôi đã tìm kiếm chiếc đồng hồ này suốt ba năm qua mà không có manh mối nào.",  # 18 syllables
                }
            ],
            "transition": "white_flash",
        },
    ]

    alloc_8 = allocate_shot_durations(sample_shots, model_max_sec=8.0, model_min_sec=2.0)
    durs_8 = [s["intended_duration"] for s in alloc_8["shots"]]
    assert len(set(durs_8)) >= 3, f"Durations should vary dynamically, not all 8s: {durs_8}"
    assert any(d != 8.0 for d in durs_8)
    assert all(2.0 <= d <= 8.0 for d in durs_8)
    assert durs_8[1] < durs_8[0]  # insert < establishing
    assert durs_8[2] < durs_8[3]  # 4-word line < 18-word line

    # Totals reconciliation check
    expected_sum = round(
        alloc_8["dialogue_duration"]
        + alloc_8["action_duration"]
        + alloc_8["transition_duration"]
        + alloc_8["postprod_buffer"],
        2,
    )
    assert alloc_8["total_planned_duration"] == expected_sum
    assert alloc_8["dialogue_duration"] > 0.0
    assert alloc_8["action_duration"] > 0.0
    assert alloc_8["transition_duration"] > 0.0
    assert alloc_8["postprod_buffer"] >= 1.0

    # Respect tighter model limits (e.g. model_max_sec=5.0)
    alloc_5 = allocate_shot_durations(sample_shots, model_max_sec=5.0, model_min_sec=2.0)
    assert all(2.0 <= s["intended_duration"] <= 5.0 for s in alloc_5["shots"])
    assert 4 in alloc_5["needs_split_shots"]  # 18 syllables overflows 5s max

    # 2. Full Stage 03 Breakdown + SQLite Persistence (Film -> Acts -> Sequences -> Scenes -> Shots)
    db = DB(tmp_path / "stage03.db")
    film = db.create_film("Phân Rã Kịch Bản V3", {"minutes": 2.0})
    fid = int(film["id"])

    concept = design_concept(
        "Cuộc gặp bất ngờ tại tiệm sửa đồng hồ cổ",
        duration_min=2.0,
        pipeline_mode="short_film",
        region="Nam",
        db=db,
        film_id=fid,
    )
    lock_concept(db, fid, actor="director")
    script = develop_script(concept, db=db, film_id=fid, enforce_concept_lock=True)

    engine = ScriptBreakdownEngine(db=db)
    bd = engine.breakdown(script, film_id=fid, model_max_sec=8.0, model_min_sec=2.0, require_concept_lock=True)

    assert len(bd["acts"]) >= 1
    assert len(bd["sequences"]) >= 1
    assert len(bd["scenes"]) == len(script["scenes"])
    assert len(bd["shots"]) >= 6

    # Not all shots forced to 8.0s
    bd_durs = [s["intended_duration"] for s in bd["shots"]]
    assert all(2.0 <= d <= 8.0 for d in bd_durs)
    assert any(d < 8.0 for d in bd_durs)
    assert len(set(bd_durs)) >= 2

    # Every shot contains all 19 V3 fields AND legacy shot columns
    for sh in bd["shots"]:
        for f19 in SHOT_V3_FIELDS:
            assert f19 in sh, f"Shot missing V3 field '{f19}'"
        assert sh["shot_id"]
        assert sh["scene_id"] is not None
        assert isinstance(sh["shot_order"], int) and sh["shot_order"] >= 1
        assert isinstance(sh["character_ids"], list)
        assert isinstance(sh["prop_ids"], list)
        assert sh["location_id"]
        assert sh["shot_type"] and sh["camera_level"] and sh["camera_angle"] and sh["lens"] and sh["camera_movement"]
        assert sh["lighting"] and sh["color_palette"]
        assert sh["sound_requirements"] and sh["continuity_requirements"]
        # Legacy compatibility
        assert sh["duration_sec"] == sh["intended_duration"]
        assert "frame_prompt" in sh and "clip_prompt" in sh

    # DB hierarchy & legacy shots queries match
    db_acts = db.list_acts(fid)
    db_seqs = db.list_sequences(fid)
    db_scenes = db.list_scenes(fid)
    db_shots = db.get_shots(fid)
    assert len(db_acts) == len(bd["acts"])
    assert len(db_seqs) == len(bd["sequences"])
    assert len(db_scenes) == len(bd["scenes"])
    assert len(db_shots) == len(bd["shots"])
    assert all(sc["act_id"] is not None and sc["sequence_id"] is not None and sc["location_id"] is not None for sc in db_scenes)

    # Re-running breakdown is idempotent (no UNIQUE constraint crashes)
    bd2 = engine.breakdown(script, film_id=fid, model_max_sec=8.0, model_min_sec=2.0)
    assert len(db.get_shots(fid)) == len(bd2["shots"])

    # Human breakdown approval works
    app_bd = approve_breakdown(db, fid, actor="director")
    assert app_bd["stage_state"]["status"] == "APPROVED"

    # Integrity check confirms zero FK violations
    integrity = db.verify_integrity()
    assert integrity["ok"] is True
    assert integrity["foreign_key_violations"] == []


def test_additive_dramaturgy_helpers_behavior() -> None:
    assert count_speech_words("Cô nhìn con đường kia đi.") == 6
    est = estimate_speech_duration_sec([{"text": "Cô nhìn con đường kia đi."}])
    assert est["word_count"] == 6
    assert est["speech_sec"] == 2.4
    assert est["recommended_shot_sec"] == 3.2

    b_short = adaptive_story_budget(2.0, "short_film")
    b_feat = adaptive_story_budget(90.0, "feature_film")
    assert b_short["act_count"] == 1
    assert b_feat["act_count"] == 3 and b_feat["sequence_count"] >= 6

    cam_spec = suggest_shot_camera_specs("insert", shot_index=1, total_shots=4)
    assert cam_spec["shot_type"] == "extreme_close_up_insert"
    assert cam_spec["lens"] == "100mm_macro"

    chars = [{"name": "Minh", "gender": "male", "age": 28}, {"name": "Linh", "gender": "female", "age": 25}]
    table = [{"from": "Minh", "to": "Linh", "self": "tôi", "other": "cô", "from_scene": 1}]
    bad_lint = lint_vietnamese_dialogue_naturalness(
        [{"shot_num": 1, "scene_num": 1, "duration_sec": 3.0, "lines": [{"speaker": "Minh", "to": "Linh", "text": "May noi gi voi toi day ha em?"}]}],
        table=table,
        characters=chars,
        language="vi",
    )
    assert bad_lint["ok"] is False
    assert len(bad_lint["pronoun_violations"]) >= 1
    assert len(bad_lint["diacritic_or_placeholder_issues"]) >= 1


def test_story_qc_contradictions_motivation_speech_budget_and_feature_db_breakdown(tmp_path: Path) -> None:
    db = DB(tmp_path / "extra_v3_story.db")

    # 1. Story QC catches internal contradictions, missing character/motivation, and speech overflow
    base_concept = design_concept("Cuộc đối chất trong thư viện cổ", duration_min=2.0, pipeline_mode="short_film")
    base_script = develop_script(base_concept)

    flawed = copy.deepcopy(base_script)
    # Remove want on first character
    flawed["characters"][0]["want"] = ""
    # Mark prop destroyed in scene 1, then used in scene 2 + undeclared speaker + speech overflow
    flawed["scenes"][0]["destroyed_props"] = ["ky_vat_chung_cu"]
    flawed["scenes"][1]["used_props"] = ["ky_vat_chung_cu"]
    flawed["scenes"][1]["shots"][0]["intended_duration"] = 3.0
    flawed["scenes"][1]["shots"][0]["duration_sec"] = 3.0
    flawed["scenes"][1]["shots"][0]["lines"] = [
        {
            "speaker": "Nhân Vật Lạ",
            "to": "Linh",
            "text": "Một hai ba bốn năm sáu bảy tám chín mười mười một mười hai mười ba mười bốn mười lăm.",
        }
    ]
    flawed["scenes"][1]["shots"][0]["dialogue"] = flawed["scenes"][1]["shots"][0]["lines"]

    qc = evaluate_story_qc(flawed)
    assert qc["technical_passed"] is False
    assert qc["verdict"] == "FAIL"
    assert qc["criteria"]["motivation"]["passed"] is False
    assert qc["criteria"]["internal_contradictions"]["passed"] is False
    assert qc["criteria"]["character_consistency"]["passed"] is False
    assert qc["criteria"]["natural_vietnamese_dialogue"]["passed"] is False

    # 2. Feature film DB breakdown persists 3 acts -> >=6 sequences -> >=12 scenes -> shots
    feat_film = db.create_film("Phim Dài 90 Phút", {"minutes": 90.0})
    feat_fid = int(feat_film["id"])
    feat_concept = design_concept(
        "Hành trình truy tìm ký ức thất lạc",
        duration_min=90.0,
        pipeline_mode="feature_film",
        db=db,
        film_id=feat_fid,
    )
    lock_concept(db, feat_fid, actor="director")
    feat_script = develop_script(feat_concept, db=db, film_id=feat_fid, enforce_concept_lock=True)
    feat_bd = breakdown_script(feat_script, db=db, film_id=feat_fid, require_concept_lock=True)
    assert len(db.list_acts(feat_fid)) == 3
    assert len(db.list_sequences(feat_fid)) >= 6
    assert len(db.list_scenes(feat_fid)) >= 12
    assert len(db.get_shots(feat_fid)) == len(feat_bd["shots"])

    # Editing locked concept invalidates downstream script & breakdown stage states
    edit_concept(db, feat_fid, {"stakes": "Thay đổi mức đánh đổi cao hơn"}, actor="director")
    assert db.get_stage_state(feat_fid, "stage_01_concept")["status"] == "NEEDS_REVIEW"  # type: ignore[index]
    assert db.get_stage_state(feat_fid, "stage_02_script")["dirty"] is True  # type: ignore[index]
    assert db.get_stage_state(feat_fid, "stage_03_breakdown")["status"] == "NEEDS_REVIEW"  # type: ignore[index]
    assert db.get_stage_state(feat_fid, "stage_03_breakdown")["dirty"] is True  # type: ignore[index]

