"""Milestone 1 Foundation Tests: Migrations, Rollback, State Machine, Dependency Graph, Atomic Writes & Lock Retry."""

from __future__ import annotations

import hashlib
from pathlib import Path
import sqlite3
import threading
import time
from typing import Any

import pytest

from studio import config as cfg
from studio.db import (
    DB,
    atomic_write_bytes,
    atomic_write_json,
    atomic_write_text,
    retry_on_db_lock,
    run_with_db_lock_retry,
)
from studio.dependency_graph import (
    ArtifactManifest,
    add_dependency,
    clear_dirty,
    compute_file_sha256,
    get_dependencies,
    get_dependents,
    mark_dirty_downstream,
    verify_artifact_integrity,
)
from studio.migrations import (
    LEGACY_TABLES,
    V3_TABLES,
    apply_migrations,
    backup_sqlite_db,
    get_applied_migrations,
    get_schema_version,
    migrate_database,
    rollback_migration,
    verify_schema_integrity,
)
from studio.state_machine import (
    LEGACY_STEPS,
    V3_STAGES,
    V3_STATUSES,
    InvalidTransitionError,
    can_transition,
    compute_film_progress_from_stages,
    evaluate_stage_outcome,
    get_pipeline_mode_config,
    is_artistically_approved,
    is_technically_complete,
    legacy_status_to_v3,
    legacy_step_to_stages,
    stage_to_legacy_step,
    v3_status_to_legacy,
    validate_transition,
)

BASELINE_DB_PATH = Path("backups/pre_v3_baseline/flow_studio_baseline.db")


def test_config_preserves_legacy_defaults_and_adds_v3_settings(tmp_path: Path) -> None:
    expected_legacy = {
        "mode": "mcp",
        "chrome_debug_port": 9222,
        "npx_command": "npx",
        "mcp_package": "chrome-devtools-mcp@latest",
        "gemini_api_key": "",
        "gemini_model": "gemini-2.5-flash",
        "default_ratio": "16:9",
        "default_accent": "nam",
        "drama_speed": 1.05,
        "music_mode": "procedural",
        "cold_open": True,
        "resolution": "720p",
        "burn_subtitles": False,
        "tight_cut": False,
        "speech_qc_enabled": True,
        "max_clip_takes": 3,
        "qc_asr_mode": "acoustic",
        "parallel_workers": 2,
    }
    for k, v in expected_legacy.items():
        assert cfg.DEFAULT_SETTINGS[k] == v
    assert "composer_textarea" in cfg.DEFAULT_FLOW_SELECTORS
    assert cfg.DEFAULT_FLOW_SELECTORS["video_resolution"] == "360p"

    # Additive V3 defaults
    assert cfg.DEFAULT_SETTINGS["pipeline_mode"] == "short_film"
    assert cfg.DEFAULT_SETTINGS["loudness_platform"] == "youtube"
    assert cfg.DEFAULT_SETTINGS["loudness_target_lufs"] == -16.0
    assert cfg.DEFAULT_SETTINGS["include_title_card"] is True
    assert cfg.DEFAULT_SETTINGS["include_narrative_cards"] is False
    assert cfg.DEFAULT_SETTINGS["strict_v3_single_account"] is True
    assert len(cfg.V3_STAGES) == 10
    assert len(cfg.V3_STATUSES) == 7

    db = DB(tmp_path / "settings.db")
    updated = db.set_settings(
        {
            "pipeline_mode": "feature_film",
            "loudness_platform": "cinema",
            "loudness_target_lufs": -24.0,
            "include_title_card": False,
            "include_narrative_cards": True,
            "strict_v3_single_account": True,
        }
    )
    assert updated["pipeline_mode"] == "feature_film"
    assert updated["loudness_platform"] == "cinema"
    assert updated["loudness_target_lufs"] == -24.0
    assert updated["include_title_card"] is False
    assert updated["include_narrative_cards"] is True
    assert db.get_settings()["pipeline_mode"] == "feature_film"


def test_fresh_db_migration_creates_all_v3_tables_and_crud_roundtrip(tmp_path: Path) -> None:
    db_path = tmp_path / "fresh_v3.db"
    db = DB(db_path)

    assert get_schema_version(db_path) == 1
    applied = get_applied_migrations(db_path)
    assert len(applied) == 1
    assert applied[0]["name"] == "V001_v3_foundation"
    assert applied[0]["checksum"]
    assert "DROP TABLE" in applied[0]["rollback_sql"]

    integrity = db.verify_integrity()
    assert integrity["ok"] is True
    assert integrity["integrity_check"] == "ok"
    assert integrity["foreign_key_violations"] == []
    assert integrity["legacy_tables_ok"] is True
    assert set(V3_TABLES).issubset(set(integrity["v3_tables_present"]))
    assert integrity["v3_tables_missing"] == []

    # Creating a film seeds all 10 stage_states
    film = db.create_film("Dự Án Kiểm Thử V3", {"minutes": 2.0})
    fid = int(film["id"])
    stages = db.list_stage_states(fid)
    assert [s["stage_name"] for s in stages] == list(V3_STAGES)
    assert all(s["status"] == "NOT_STARTED" for s in stages)

    # Film versions
    v1 = db.create_film_version(
        fid,
        pipeline_mode="feature_film",
        concept={"title": "Test", "logline": "A hero faces time."},
        treatment={"midpoint": "Clock reverses"},
        script_text="INT. ROOM - NIGHT",
    )
    v2 = db.create_film_version(fid, label="v2_rewrite")
    assert v1["version_num"] == 1 and v2["version_num"] == 2
    assert db.get_active_film_version(fid)["id"] == v2["id"]  # type: ignore[index]

    # Acts -> Sequences -> Locations -> Scenes -> Shots
    act = db.create_act(fid, version_id=v2["id"], act_num=1, title="Act I", target_duration_sec=120.0)
    seq = db.create_sequence(fid, act_id=act["id"], sequence_num=1, title="Seq 1")
    loc = db.create_location("Phòng 2 Giờ Sáng", film_id=fid, lighting_variants=[{"id": "blue_2am"}])
    scene = db.upsert_scene(
        fid,
        1,
        act_id=act["id"],
        sequence_id=seq["id"],
        location_id=loc["id"],
        title="Mở màn",
    )
    assert scene["location_id"] == loc["id"]
    assert db.list_acts(fid)[0]["title"] == "Act I"
    assert db.list_sequences(fid, act_id=act["id"])[0]["title"] == "Seq 1"

    shots = db.upsert_shots(fid, [{"idx": 0, "scene_num": 1, "action": "Nam looks at watch"}])
    shot_id = int(shots[0]["id"])

    # Characters, Character States, Props
    char = db.create_character(
        "Nam",
        film_id=fid,
        role="Protagonist",
        physical_appearance="Young man, dark jacket",
        voice_profile={"accent": "nam", "gender": "male"},
        identity_locked=True,
    )
    assert char["identity_locked"] is True
    cstate = db.create_character_state(
        fid,
        char["id"],
        scene_id=scene["id"],
        shot_id=shot_id,
        costume="Black hoodie",
        emotional_state="anxious",
        props_carried=["watch"],
    )
    assert cstate["props_carried"] == ["watch"]
    prop = db.create_prop("Đồng hồ vỡ", film_id=fid, owner_character_id=char["id"])
    assert prop["owner_character_id"] == char["id"]

    # Reference Assets & Storyboard Assets
    ref = db.create_reference_asset(
        "character",
        film_id=fid,
        entity_id=char["id"],
        ref_key="char_nam",
        status="COMPLETED",
        approved=True,
    )
    sb = db.create_storyboard_asset(
        fid,
        scene_id=scene["id"],
        shot_id=shot_id,
        shot_order=1,
        shot_type="MS",
        dialogue_timing=[{"start": 0.5, "end": 2.1}],
        sound_cues=[{"name": "tick"}],
    )
    assert ref["approved"] is True
    assert sb["dialogue_timing"] == [{"start": 0.5, "end": 2.1}]

    # Generation Jobs (with idempotency) & Attempts
    j1 = db.create_generation_job(
        film_id=fid,
        shot_id=shot_id,
        idempotency_key="clip-shot-1-v1",
        target_type="clip",
        settings={"duration_sec": 5},
    )
    j1_dup = db.create_generation_job(
        film_id=fid,
        shot_id=shot_id,
        idempotency_key="clip-shot-1-v1",
    )
    assert j1["id"] == j1_dup["id"]
    att = db.create_generation_attempt(j1["id"], prompt_text="Nam speaks", status="COMPLETED", download_verified=True)
    assert att["attempt_num"] == 1
    assert att["download_verified"] is True
    assert db.get_generation_job(j1["id"])["attempt_count"] == 1  # type: ignore[index]

    # QC Reports & Approval Records & Render Jobs
    qc = db.create_qc_report(
        fid,
        shot_id=shot_id,
        attempt_id=att["id"],
        verdict="WARN",
        technical_passed=True,
        unverified_checks=["asr_transcript"],
        summary="ASR skipped",
    )
    assert qc["unverified_checks"] == ["asr_transcript"]
    app = db.create_approval_record(fid, "stage_05_storyboard", "APPROVED", actor="director", reason="Looks sharp")
    assert app["decision"] == "APPROVED"

    rj1 = db.create_render_job(fid, idempotency_key="render-yt-1", loudness_platform="youtube", loudness_target_lufs=-16.0)
    rj2 = db.create_render_job(fid, idempotency_key="render-yt-1")
    assert rj1["id"] == rj2["id"]

    # Cascade delete check
    db.delete_film(fid)
    assert db.list_stage_states(fid) == []
    assert db.list_characters(film_id=fid) == []
    assert db.list_generation_jobs(film_id=fid) == []


def test_baseline_db_migration_preserves_all_legacy_data_and_creates_backup(tmp_path: Path) -> None:
    if not BASELINE_DB_PATH.is_file():
        pytest.skip("Pre-V3 baseline backup not present")

    copy_path = tmp_path / "flow_studio_baseline_copy.db"
    bak_info = backup_sqlite_db(BASELINE_DB_PATH, copy_path, write_manifest=False)
    assert bak_info["integrity_check"] == "ok"

    # Snapshot original counts & film #1 fields before migrating
    pre_conn = sqlite3.connect(str(copy_path))
    pre_conn.row_factory = sqlite3.Row
    pre_film = dict(pre_conn.execute("SELECT * FROM films WHERE id = 1").fetchone())
    pre_shots = [dict(r) for r in pre_conn.execute("SELECT * FROM shots WHERE film_id = 1 ORDER BY idx ASC").fetchall()]
    pre_settings = dict(pre_conn.execute("SELECT * FROM app_settings WHERE key = 'global'").fetchone())
    pre_accounts = [dict(r) for r in pre_conn.execute("SELECT * FROM flow_accounts ORDER BY id ASC").fetchall()]
    pre_quota_cnt = pre_conn.execute("SELECT COUNT(*) FROM gen_quota_log").fetchone()[0]
    pre_conn.close()

    # Initialize DB() on copied baseline DB -> triggers automatic pre-migration backup + V001 migration
    db = DB(copy_path)
    assert get_schema_version(copy_path) == 1

    pre_mig_backups = list((tmp_path / "pre_migration_backups").glob("*.db"))
    assert len(pre_mig_backups) == 1
    assert (tmp_path / "pre_migration_backups" / (pre_mig_backups[0].name + ".manifest.json")).is_file()

    integrity = db.verify_integrity()
    assert integrity["ok"] is True
    assert integrity["table_counts"]["films"] == 1
    assert integrity["table_counts"]["shots"] == len(pre_shots) == 12
    assert integrity["table_counts"]["app_settings"] == 1
    assert integrity["table_counts"]["flow_accounts"] == len(pre_accounts) == 1
    assert integrity["table_counts"]["gen_quota_log"] == pre_quota_cnt == 35

    # Verify exact row fidelity
    post_conn = sqlite3.connect(str(copy_path))
    post_conn.row_factory = sqlite3.Row
    post_film = dict(post_conn.execute("SELECT * FROM films WHERE id = 1").fetchone())
    post_shots = [dict(r) for r in post_conn.execute("SELECT * FROM shots WHERE film_id = 1 ORDER BY idx ASC").fetchall()]
    post_settings = dict(post_conn.execute("SELECT * FROM app_settings WHERE key = 'global'").fetchone())
    post_accounts = [dict(r) for r in post_conn.execute("SELECT * FROM flow_accounts ORDER BY id ASC").fetchall()]
    post_conn.close()

    assert post_film == pre_film
    assert post_shots == pre_shots
    assert post_settings == pre_settings
    assert post_accounts == pre_accounts

    # Existing legacy DB API reads Film #1 and 12 shots cleanly, plus seeds V3 stages cleanly
    loaded_film = db.get_film(1)
    assert loaded_film is not None and loaded_film["name"] == pre_film["name"]
    assert len(db.get_shots(1)) == 12
    stages = db.ensure_film_stage_states(1)
    assert len(stages) == 10

    # Idempotent second migration pass applies 0 new migrations
    assert apply_migrations(copy_path) == []


def test_migration_rollback_and_online_backup_restore(tmp_path: Path) -> None:
    if not BASELINE_DB_PATH.is_file():
        pytest.skip("Pre-V3 baseline backup not present")

    db_path = tmp_path / "rollback_copy.db"
    backup_sqlite_db(BASELINE_DB_PATH, db_path, write_manifest=False)

    mig_res = migrate_database(db_path, backup_dir=tmp_path / "mig_bak")
    assert mig_res["current_version"] == 1
    assert mig_res["backup"] is not None
    assert mig_res["integrity"]["ok"] is True

    db = DB(db_path)
    db.create_character("Extra Char", film_id=1)
    db.ensure_film_stage_states(1)

    # Save a V3 backup, then roll back to version 0
    v3_bak = tmp_path / "v3_snapshot.db"
    v3_meta = db.backup_to(v3_bak)
    assert len(v3_meta["sha256"]) == 64

    rb = rollback_migration(db_path, target_version=0, backup_dir=tmp_path / "rb_bak")
    assert rb["ok"] is True
    assert rb["current_version"] == 0
    assert len(rb["rolled_back_versions"]) == 1
    assert rb["safety_backup"] is not None

    integrity_v0 = verify_schema_integrity(db_path)
    assert integrity_v0["ok"] is True
    assert integrity_v0["v3_tables_present"] == []
    for tbl in LEGACY_TABLES:
        assert tbl in integrity_v0["table_counts"]
    assert integrity_v0["table_counts"]["films"] == 1
    assert integrity_v0["table_counts"]["shots"] == 12
    assert integrity_v0["table_counts"]["gen_quota_log"] == 35

    # Re-applying V1 after rollback succeeds cleanly
    re_mig = migrate_database(db_path, create_backup=False)
    assert re_mig["current_version"] == 1
    assert len(re_mig["applied"]) == 1

    # Restore from the saved V3 snapshot and verify Extra Char returns
    restored = db.restore_from(v3_bak)
    assert restored["ok"] is True
    assert any(c["name"] == "Extra Char" for c in db.list_characters(film_id=1))


def test_state_machine_transitions_technical_vs_artistic_and_legacy_mapping(tmp_path: Path) -> None:
    assert len(V3_STAGES) == 10
    assert len(V3_STATUSES) == 7

    # Valid technical and human artistic transitions
    assert can_transition("NOT_STARTED", "IN_PROGRESS") is True
    assert can_transition("IN_PROGRESS", "COMPLETED", actor="system") is True
    assert can_transition("IN_PROGRESS", "NEEDS_REVIEW", actor="system") is True
    assert can_transition("COMPLETED", "APPROVED", actor="director") is True
    assert can_transition("NEEDS_REVIEW", "APPROVED", actor="director") is True

    # Invalid jumps & automated self-approval protection
    assert can_transition("NOT_STARTED", "APPROVED") is False
    assert can_transition("IN_PROGRESS", "APPROVED") is False
    assert can_transition("BLOCKED", "APPROVED") is False
    assert can_transition("COMPLETED", "APPROVED", actor="system") is False
    assert can_transition("FAILED", "APPROVED") is False
    assert can_transition("FAILED", "APPROVED", allow_override=True, actor="director") is True
    assert can_transition("FAILED", "APPROVED", allow_override=True, actor="system") is False

    with pytest.raises(InvalidTransitionError):
        validate_transition("IN_PROGRESS", "APPROVED")
    with pytest.raises(InvalidTransitionError):
        validate_transition("COMPLETED", "APPROVED", actor="pipeline")

    assert is_technically_complete("COMPLETED") is True
    assert is_technically_complete("APPROVED") is True
    assert is_artistically_approved("COMPLETED") is False
    assert is_artistically_approved("APPROVED") is True

    assert evaluate_stage_outcome(technical_passed=False) == "FAILED"
    assert evaluate_stage_outcome(technical_passed=True, requires_human_approval=True) == "NEEDS_REVIEW"
    assert evaluate_stage_outcome(technical_passed=True, has_warnings=True) == "NEEDS_REVIEW"
    assert evaluate_stage_outcome(technical_passed=True) == "COMPLETED"

    # DB stage transition integration + approval_records audit
    db = DB(tmp_path / "sm.db")
    film = db.create_film("State Machine Film")
    fid = int(film["id"])

    db.transition_stage_state(fid, "stage_05_storyboard", "IN_PROGRESS", actor="system")
    db.transition_stage_state(fid, "stage_05_storyboard", "COMPLETED", actor="system")
    with pytest.raises(InvalidTransitionError):
        db.transition_stage_state(fid, "stage_05_storyboard", "APPROVED", actor="system")
    approved_state = db.transition_stage_state(
        fid, "stage_05_storyboard", "APPROVED", actor="director", reason="Approved framing"
    )
    assert approved_state["status"] == "APPROVED"
    assert approved_state["approved_by"] == "director"
    approvals = db.list_approval_records(fid, stage_name="stage_05_storyboard")
    assert len(approvals) == 1 and approvals[0]["decision"] == "APPROVED"

    # Legacy 5-step <-> 10-stage partition roundtrip
    covered: list[str] = []
    for step in LEGACY_STEPS:
        mapped = legacy_step_to_stages(step)
        assert len(mapped) >= 1
        for st in mapped:
            assert stage_to_legacy_step(st) == step
            covered.append(st)
    assert tuple(covered) == V3_STAGES

    assert legacy_status_to_v3("completed") == "COMPLETED"
    assert legacy_status_to_v3("running") == "IN_PROGRESS"
    assert v3_status_to_legacy("APPROVED") == "completed"
    assert v3_status_to_legacy("FAILED") == "error"

    progress = compute_film_progress_from_stages(db.list_stage_states(fid))
    assert progress == 10.0

    # Pipeline mode configs
    short_cfg = get_pipeline_mode_config("short_film")
    feat_cfg = get_pipeline_mode_config("feature_film")
    ser_cfg = get_pipeline_mode_config("series")
    assert short_cfg.require_acts is False and short_cfg.prioritize_hook is True
    assert feat_cfg.require_acts is True and feat_cfg.require_sequences is True
    assert ser_cfg.require_series_bible is True and ser_cfg.track_cliffhangers is True


def test_artifact_manifest_sha256_and_selective_dependency_invalidation(tmp_path: Path) -> None:
    db = DB(tmp_path / "dep.db")
    film = db.create_film("Dependency Graph Film")
    fid = int(film["id"])

    char_a = db.create_character("Nam", film_id=fid, physical_appearance="Black jacket")
    char_b = db.create_character("Linh", film_id=fid, physical_appearance="White ao dai")

    shots = db.upsert_shots(
        fid,
        [
            {"idx": 0, "scene_num": 1, "action": "Nam checks watch"},
            {"idx": 1, "scene_num": 2, "action": "Linh enters cafe"},
        ],
    )
    shot_a_id = int(shots[0]["id"])
    shot_b_id = int(shots[1]["id"])

    ref_a = db.create_reference_asset("character", film_id=fid, entity_id=char_a["id"], ref_key="char_nam", status="APPROVED", approved=True)
    ref_b = db.create_reference_asset("character", film_id=fid, entity_id=char_b["id"], ref_key="char_linh", status="APPROVED", approved=True)

    sb_a = db.create_storyboard_asset(fid, shot_id=shot_a_id, shot_order=1, qc_status="PASS", approved=True)
    sb_b = db.create_storyboard_asset(fid, shot_id=shot_b_id, shot_order=2, qc_status="PASS", approved=True)

    # Real files on disk for ArtifactManifest SHA-256 verification
    frame_a_file = tmp_path / "shot_01_frame.png"
    frame_a_file.write_bytes(b"\x89PNG\r\n\x1a\nFRAME_A_BYTES")
    clip_a_file = tmp_path / "shot_01_clip.mp4"
    clip_a_file.write_bytes(b"\x00\x00\x00\x18ftypmp42CLIP_A_BYTES")
    frame_b_file = tmp_path / "shot_02_frame.png"
    frame_b_file.write_bytes(b"\x89PNG\r\n\x1a\nFRAME_B_BYTES")
    clip_b_file = tmp_path / "shot_02_clip.mp4"
    clip_b_file.write_bytes(b"\x00\x00\x00\x18ftypmp42CLIP_B_BYTES")

    art_fa = ArtifactManifest.register(
        db,
        project_id=fid,
        file_path=frame_a_file,
        artifact_type="frame",
        source_version=1,
        generation_settings={"ratio": "16:9"},
        validation_status="VALID",
        dependency_refs=[{"node_type": "storyboard_asset", "node_id": sb_a["id"]}],
    )
    art_ca = ArtifactManifest.register(
        db,
        project_id=fid,
        file_path=clip_a_file,
        artifact_type="clip",
        source_version=1,
        validation_status="VALID",
        dependency_refs=[{"node_type": "artifact", "node_id": art_fa["unique_id"]}],
    )
    art_fb = ArtifactManifest.register(
        db,
        project_id=fid,
        file_path=frame_b_file,
        artifact_type="frame",
        source_version=1,
        validation_status="VALID",
        dependency_refs=[{"node_type": "storyboard_asset", "node_id": sb_b["id"]}],
    )
    art_cb = ArtifactManifest.register(
        db,
        project_id=fid,
        file_path=clip_b_file,
        artifact_type="clip",
        source_version=1,
        validation_status="VALID",
        dependency_refs=[{"node_type": "artifact", "node_id": art_fb["unique_id"]}],
    )

    assert art_fa["content_hash"] == hashlib.sha256(frame_a_file.read_bytes()).hexdigest()
    assert art_fa["mime_type"] == "image/png"
    assert art_ca["mime_type"] == "video/mp4"
    assert verify_artifact_integrity(db, art_fa["unique_id"])["ok"] is True

    # Wire ref -> storyboard -> shot edges (character -> ref is also discovered via FK!)
    add_dependency(db, fid, "reference_asset", ref_a["id"], "storyboard_asset", sb_a["id"])
    add_dependency(db, fid, "storyboard_asset", sb_a["id"], "shot", shot_a_id)
    add_dependency(db, fid, "reference_asset", ref_b["id"], "storyboard_asset", sb_b["id"])
    add_dependency(db, fid, "storyboard_asset", sb_b["id"], "shot", shot_b_id)

    # Cycle protection
    with pytest.raises(ValueError, match="cycle"):
        add_dependency(db, fid, "shot", shot_a_id, "reference_asset", ref_a["id"])

    # Verify forward/reverse DAG lookups
    deps_of_ca = get_dependencies(db, fid, "artifact", art_ca["unique_id"])
    assert any(d["node_id"] == art_fa["unique_id"] for d in deps_of_ca)
    dependents_a = get_dependents(db, fid, "character", char_a["id"])
    assert any(d["node_id"] == art_ca["unique_id"] for d in dependents_a)
    assert not any(d["node_id"] == art_cb["unique_id"] for d in dependents_a)

    # Selective invalidation: changing Character A marks ONLY A's downstream assets dirty!
    res = mark_dirty_downstream(db, fid, "character", char_a["id"], reason="nam_appearance_changed")
    assert res["marked_count"] >= 5

    # Character A chain is dirty / stale
    assert db.get_reference_asset(ref_a["id"])["dirty"] is True  # type: ignore[index]
    assert db.get_reference_asset(ref_a["id"])["status"] == "NEEDS_REVIEW"  # type: ignore[index]
    assert db.get_storyboard_asset(sb_a["id"])["dirty"] is True  # type: ignore[index]
    assert db.get_shot(shot_a_id)["dirty"] is True  # type: ignore[index]
    assert db.get_artifact_manifest(art_fa["unique_id"])["dirty"] is True  # type: ignore[index]
    assert db.get_artifact_manifest(art_ca["unique_id"])["validation_status"] == "STALE"  # type: ignore[index]

    # Character B chain is COMPLETELY UNTOUCHED
    assert db.get_reference_asset(ref_b["id"])["dirty"] is False  # type: ignore[index]
    assert db.get_reference_asset(ref_b["id"])["status"] == "APPROVED"  # type: ignore[index]
    assert db.get_storyboard_asset(sb_b["id"])["dirty"] is False  # type: ignore[index]
    assert not db.get_shot(shot_b_id).get("dirty", False)  # type: ignore[union-attr]
    assert db.get_artifact_manifest(art_fb["unique_id"])["dirty"] is False  # type: ignore[index]
    assert db.get_artifact_manifest(art_cb["unique_id"])["validation_status"] == "VALID"  # type: ignore[index]

    # Tamper detection on artifact
    frame_b_file.write_bytes(b"corrupted")
    chk_tamper = verify_artifact_integrity(db, art_fb["unique_id"])
    assert chk_tamper["ok"] is False
    assert chk_tamper["error"] == "hash_mismatch"

    # Clear dirty flag after regeneration
    assert clear_dirty(db, fid, "artifact", art_ca["unique_id"], validation_status="VALID") is True
    assert db.get_artifact_manifest(art_ca["unique_id"])["dirty"] is False  # type: ignore[index]


def test_atomic_file_writes_and_transient_db_lock_retry(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    target_txt = tmp_path / "nested" / "script.txt"
    atomic_write_text(target_txt, "Xin chào Điện Ảnh Việt Nam")
    assert target_txt.read_text(encoding="utf-8") == "Xin chào Điện Ảnh Việt Nam"

    target_json = tmp_path / "manifest.json"
    atomic_write_json(target_json, {"ok": True, "title": "Giờ Cháy"})
    assert '"Giờ Cháy"' in target_json.read_text(encoding="utf-8")

    # Failure during os.replace must preserve existing file and clean up temp files
    target_bin = tmp_path / "protected.bin"
    atomic_write_bytes(target_bin, b"ORIGINAL_SAFE_CONTENT")

    def _boom(_src: Any, _dst: Any) -> None:
        raise OSError("Simulated replace failure")

    with monkeypatch.context() as mp:
        mp.setattr("studio.db.os.replace", _boom)
        with pytest.raises(OSError, match="Simulated replace failure"):
            atomic_write_bytes(target_bin, b"PARTIAL_CORRUPT")

    assert target_bin.read_bytes() == b"ORIGINAL_SAFE_CONTENT"
    assert not list(tmp_path.glob("*.tmp"))

    # Unit retry test: retries transient OperationalError("database is locked") then succeeds
    attempts = {"n": 0}

    @retry_on_db_lock(max_attempts=4, base_delay_sec=0.005, max_delay_sec=0.01, jitter_ratio=0.0)
    def _flaky_op() -> str:
        attempts["n"] += 1
        if attempts["n"] < 3:
            raise sqlite3.OperationalError("database is locked")
        return "recovered"

    assert _flaky_op() == "recovered"
    assert attempts["n"] == 3

    # Non-lock error must NOT be retried
    non_lock_attempts = {"n": 0}

    def _bad_integrity() -> None:
        non_lock_attempts["n"] += 1
        raise sqlite3.IntegrityError("UNIQUE constraint failed")

    with pytest.raises(sqlite3.IntegrityError):
        run_with_db_lock_retry(_bad_integrity, max_attempts=4, base_delay_sec=0.001)
    assert non_lock_attempts["n"] == 1

    # Real concurrent SQLite lock test across two connections
    lock_db_path = tmp_path / "concurrent_lock.db"
    db = DB(lock_db_path, busy_timeout_ms=10)

    holder_ready = threading.Event()
    release_holder = threading.Event()

    def _hold_exclusive_lock() -> None:
        ext = sqlite3.connect(str(lock_db_path), timeout=5.0)
        ext.execute("BEGIN EXCLUSIVE;")
        ext.execute("INSERT INTO app_settings (key, value_json, updated_at) VALUES ('lock_probe', '{}', 'now')")
        holder_ready.set()
        time.sleep(0.08)
        ext.commit()
        ext.close()
        release_holder.set()

    th = threading.Thread(target=_hold_exclusive_lock, daemon=True)
    th.start()
    assert holder_ready.wait(timeout=2.0)

    film = db.create_film("Phim Vượt Khóa DB")
    assert film["name"] == "Phim Vượt Khóa DB"
    assert release_holder.wait(timeout=2.0)
    th.join(timeout=2.0)


def test_location_change_selective_invalidation(tmp_path: Path) -> None:
    db = DB(tmp_path / "loc_dep.db")
    film = db.create_film("Location Dependency Test")
    fid = int(film["id"])

    loc_a = db.create_location("Phòng Ngủ Tối", film_id=fid)
    loc_b = db.create_location("Quán Cà Phê Sáng", film_id=fid)
    sc_1 = db.upsert_scene(fid, 1, location_id=loc_a["id"], title="Cảnh 1")
    sc_2 = db.upsert_scene(fid, 2, location_id=loc_b["id"], title="Cảnh 2")

    sb_1 = db.create_storyboard_asset(fid, scene_id=sc_1["id"], shot_order=1, approved=True)
    sb_2 = db.create_storyboard_asset(fid, scene_id=sc_2["id"], shot_order=2, approved=True)

    res = mark_dirty_downstream(db, fid, "location", loc_a["id"], reason="lighting_updated")
    assert res["marked_count"] == 2  # scene 1 + storyboard 1
    assert db.get_scene(sc_1["id"])["dirty"] is True  # type: ignore[index]
    assert db.get_storyboard_asset(sb_1["id"])["dirty"] is True  # type: ignore[index]
    assert db.get_scene(sc_2["id"])["dirty"] is False  # type: ignore[index]
    assert db.get_storyboard_asset(sb_2["id"])["dirty"] is False  # type: ignore[index]


def test_failed_migration_is_atomic_and_detects_checksum_drift(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from studio import migrations as mig_mod

    db_path = tmp_path / "atomic_mig.db"
    db = DB(db_path)
    assert get_schema_version(db_path) == 1

    # Tampered checksum in schema_migrations must raise MigrationError
    conn = sqlite3.connect(str(db_path))
    conn.execute("UPDATE schema_migrations SET checksum = 'bad_checksum' WHERE version = 1")
    conn.commit()
    conn.close()
    with pytest.raises(mig_mod.MigrationError, match="Checksum mismatch"):
        apply_migrations(db_path)

    # Failed V2 migration mid-DDL must roll back cleanly leaving zero partial V2 tables
    bad_mig = mig_mod.Migration(
        version=2,
        name="V002_broken_atomic_test",
        up_sql=(
            "CREATE TABLE IF NOT EXISTS temp_v2_partial (id INTEGER PRIMARY KEY);\n"
            "THIS IS INVALID SQL SYNTAX;"
        ),
        rollback_sql="DROP TABLE IF EXISTS temp_v2_partial;",
    )
    conn2 = sqlite3.connect(str(db_path))
    try:
        with monkeypatch.context() as mp:
            mp.setattr(mig_mod, "MIGRATIONS", mig_mod.MIGRATIONS + (bad_mig,))
            with pytest.raises(sqlite3.OperationalError):
                mig_mod.apply_migrations(conn2, verify_checksums=False)
        tables = {
            r[0]
            for r in conn2.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        assert "temp_v2_partial" not in tables
    finally:
        conn2.close()
