"""Automated Regression Test Suite — Cinematic Director Engine & Muse AI Pipeline Upgrade."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

import pytest
from starlette.testclient import TestClient

from studio.artifact_registry import ArtifactRegistry
from studio.cinematography import (
    BENCHMARK_MOVEMENT_IDS,
    CAMERA_MOVEMENT_REGISTRY,
    EMOTION_PROFILES,
    PROMPT_SECTION_ORDER,
    CameraBenchmarkSuite,
    CameraContinuitySpec,
    CameraMovementInstruction,
    CinematicShotPlan,
    CinematicShotSpec,
    CinematographyDirector,
    GenerationPolicySpec,
    LensSpec,
    PaidProviderCallBlockedError,
    ShotAudioSpec,
    SpatialContinuityEngine,
    VisualIntensityBudget,
    build_last_wedding_gift_cinematic_plan,
    compile_cinematic_muse_prompt,
    compute_selective_invalidation,
    estimate_camera_motion_cv,
    evaluate_cinematography_qa,
    evaluate_clip_camera_motion,
    generate_synthetic_camera_clip,
    get_movement,
    list_movement_categories,
    resolve_movement_for_provider,
)
from studio.edl_engine import (
    ShotMediaTimingInput,
    apply_cinematography_plan_to_edl,
    build_edl_from_contract,
    generate_subtitles_from_edl,
)
from studio.db import DB
from studio.production_contract import (
    CharacterSpec,
    DialogueLineSpec,
    ProductionContract,
    SceneSpec,
    ShotContractSpec,
    compute_screenplay_hash,
)
from studio.qa_engine import CentralQAEngine
from studio.release_manager import ReleaseManager
from studio.server import create_app


# ---------------------------------------------------------------------------
# 1. Phase 2 — Camera Movement Library (61 movements, Categories A–G)
# ---------------------------------------------------------------------------


def test_movement_registry_completeness_and_domain_semantics():
    assert len(CAMERA_MOVEMENT_REGISTRY) >= 60
    cats = list_movement_categories()
    assert len(cats) == 7
    expected_prefixes = ("A_", "B_", "C_", "D_", "E_", "F_", "G_")
    for pref in expected_prefixes:
        assert any(c.startswith(pref) for c in cats), f"Missing category prefix {pref}"

    # Rack Focus MUST be modeled as LENS_FOCUS_OPERATION, not physical camera translation
    rf = get_movement("rack_focus")
    assert rf.execution_domain == "LENS_FOCUS_OPERATION"
    assert rf.lipsync_risk == "low"

    # Category G transition movements MUST prefer post-production editing
    g_moves = [m for m in CAMERA_MOVEMENT_REGISTRY.values() if m.category == "G_TRANSITION_ORIENTED"]
    assert len(g_moves) >= 6
    for gm in g_moves:
        assert gm.execution_domain == "EDIT_TRANSITION"
        assert gm.prefer_in_editing is True

    # Every movement must have a valid fallback movement inside the registry
    for mid, spec in CAMERA_MOVEMENT_REGISTRY.items():
        assert spec.fallback_movement_id in CAMERA_MOVEMENT_REGISTRY, f"{mid} fallback invalid"
        assert spec.min_duration_frames > 0
        assert spec.max_duration_frames >= spec.min_duration_frames
        assert spec.prompt_template.strip()


# ---------------------------------------------------------------------------
# 2. Phase 9 — Provider Capability Profiles & Safe Downgrades
# ---------------------------------------------------------------------------


def test_provider_capability_downgrade_without_switching_provider():
    # orbit_360 is UNSUPPORTED on muse_video_default -> must downgrade, NEVER switch provider
    res = resolve_movement_for_provider(
        "muse_video_default",
        "orbit_360",
        has_dialogue=False,
        multi_face_visible=False,
        allow_experimental=False,
    )
    assert res.provider_id == "muse_video_default"
    assert res.downgraded is True
    assert res.resolved_movement_id != "orbit_360"
    assert res.reliability == "RELIABLE"
    assert "UNSUPPORTED" in res.downgrade_reason

    # Multi-face dialogue with arc_shot must downgrade to lip-sync-safe framing
    res_lip = resolve_movement_for_provider(
        "muse_video_default",
        "arc_shot",
        has_dialogue=True,
        multi_face_visible=True,
        allow_experimental=True,
    )
    assert res_lip.provider_id == "muse_video_default"
    assert res_lip.downgraded is True
    assert get_movement(res_lip.resolved_movement_id).lipsync_risk == "low"

    # Edit transition routes cleanly to POST_PRODUCTION_EDIT
    res_edit = resolve_movement_for_provider("muse_video_default", "whip_pan_transition")
    assert res_edit.execution_stage == "POST_PRODUCTION_EDIT"
    assert res_edit.reliability == "PREFER_EDITING"


# ---------------------------------------------------------------------------
# 3. Phases 3, 4, 7 — Auto Director & Visual Intensity Budget Restraint
# ---------------------------------------------------------------------------


def test_auto_director_emotion_selection_and_intensity_budget():
    budget = VisualIntensityBudget(
        max_aggressive_per_scene=1,
        max_aggressive_per_film=1,
        min_shots_between_aggressive=4,
    )
    director = CinematographyDirector(
        provider="muse_video_v2",
        budget=budget,
        allow_experimental=True,
    )

    # Feed 6 consecutive high-intensity shock shots -> budget MUST allow at most 1 aggressive move!
    inputs = [
        {
            "shot_id": f"SC01_SH{i:03d}",
            "scene_id": "SC01",
            "story_beat": "Climax Confrontation",
            "emotion": "shock",
            "emotion_intensity": 0.92,
            "duration_frames": 120,
            "active_speaker_id": None,
            "visible_characters": ["ETHAN"],
            "eyeline_direction": "camera_left",
        }
        for i in range(1, 7)
    ]
    plan = director.direct_film(
        production_id="budget_test",
        fps=24,
        target_duration_frames=720,
        shot_inputs=inputs,
    )
    aggressive_count = sum(1 for s in plan.shots if s.camera_movement.motion_intensity == "aggressive")
    assert aggressive_count <= 1
    assert plan.intensity_budget_summary["intervention_count"] >= 1
    assert plan.validate_duration_budget()["valid"] is True


def test_all_eight_emotion_profiles_supported_by_auto_director():
    director = CinematographyDirector(provider="muse_video_default", allow_experimental=False)
    for idx, emo in enumerate(EMOTION_PROFILES.keys(), start=1):
        sh = director.direct_shot(
            shot_id=f"SC01_SH{idx:03d}",
            scene_id="SC01",
            story_beat=f"Beat {emo}",
            emotion=emo,
            emotion_intensity=0.65,
            duration_frames=120,
            active_speaker_id="ETHAN",
            visible_characters=["ETHAN"],
            dialogue_text="I know everything you did.",
        )
        assert sh.camera_movement.movement_id in CAMERA_MOVEMENT_REGISTRY
        assert sh.emotional_rationale.strip()


# ---------------------------------------------------------------------------
# 4. Phase 8 — Spatial Continuity Engine
# ---------------------------------------------------------------------------


def test_spatial_continuity_engine_catches_axis_eyeline_and_costume_violations():
    def _mk_shot(sid, spk, axis, eye, outfit, intentional=False, just=""):
        return CinematicShotSpec(
            shot_id=sid,
            scene_id="SC02",
            story_beat="Altar",
            emotion="confrontation",
            emotion_intensity=0.7,
            active_speaker_id=spk,
            visible_characters=[spk],
            silent_characters=[],
            dialogue_line_ids=[f"DL_{sid}"],
            shot_size="medium_close_up",
            camera_level="eye_level",
            camera_movement=CameraMovementInstruction.from_registry("slow_push_in", duration_frames=120),
            lens=LensSpec(focus_target=spk),
            camera_continuity=CameraContinuitySpec(
                axis_side=axis,
                eyeline_direction=eye,
                intentional_axis_cross=intentional,
                axis_cross_justification=just,
                costume_state={spk: outfit},
            ),
            audio=ShotAudioSpec(dialogue_text="Line."),
            generation_policy=GenerationPolicySpec(),
        )

    engine = SpatialContinuityEngine()

    # Clean shot-reverse-shot: Vanessa looks right, Ethan looks left, same axis & costumes -> PASS
    clean = [
        _mk_shot("SC02_SH001", "VANESSA", "left_of_axis", "camera_right", "white wedding gown"),
        _mk_shot("SC02_SH002", "ETHAN", "left_of_axis", "camera_left", "black tuxedo"),
        _mk_shot("SC02_SH003", "VANESSA", "left_of_axis", "camera_right", "white wedding gown"),
    ]
    rep_clean = engine.validate_plan(clean)
    assert rep_clean.status == "PASS"
    assert rep_clean.error_count == 0

    # Broken: unintended 180-axis flip + opposing speaker same eyeline + costume drift -> FAIL
    broken = [
        _mk_shot("SC02_SH001", "VANESSA", "left_of_axis", "camera_right", "white wedding gown"),
        _mk_shot("SC02_SH002", "ETHAN", "right_of_axis", "camera_right", "black tuxedo"),
        _mk_shot("SC02_SH003", "VANESSA", "left_of_axis", "camera_right", "red evening dress"),
    ]
    rep_broken = engine.validate_plan(broken)
    assert rep_broken.status == "FAIL"
    codes = {i.code for i in rep_broken.issues}
    assert "UNINTENDED_180_AXIS_CROSS" in codes
    assert "OPPOSING_SPEAKERS_SAME_EYELINE" in codes
    assert "COSTUME_CONTINUITY_DRIFT" in codes


# ---------------------------------------------------------------------------
# 5. Phase 6 — 13-Section Operational Muse Prompt Compiler
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "movement_id,expected_phrase",
    [
        ("dolly_zoom", "Dolly Zoom"),
        ("whip_pan", "Whip Pan"),
        ("crash_zoom", "Crash Zoom"),
        ("arc_shot", "Arc Shot"),
        ("slow_push_in", "Slow Push-In"),
        ("rack_focus", "Rack Focus"),
        ("locked_off_static", "Locked-Off Static"),
    ],
)
def test_prompt_compiler_generates_all_13_sections_and_speaker_isolation(movement_id, expected_phrase):
    shot = CinematicShotSpec(
        shot_id="SC03_SH018",
        scene_id="SC03",
        story_beat="Betrayal Reveal",
        emotion="confrontation",
        emotion_intensity=0.8,
        active_speaker_id="ETHAN",
        visible_characters=["ETHAN", "VANESSA"],
        silent_characters=["VANESSA"],
        dialogue_line_ids=["DL018"],
        shot_size="over_the_shoulder",
        camera_level="eye_level",
        camera_movement=CameraMovementInstruction.from_registry(movement_id, duration_frames=144),
        lens=LensSpec(focus_target="ETHAN", rack_focus_from="prenup_folder", rack_focus_to="ETHAN"),
        camera_continuity=CameraContinuitySpec(
            axis_side="left_of_axis",
            eyeline_direction="camera_left",
            costume_state={"ETHAN": "black tuxedo", "VANESSA": "ivory wedding gown"},
            prop_state=["Prenuptial Legal Folder"],
        ),
        audio=ShotAudioSpec(dialogue_text="Tell everyone what you promised Daniel."),
        generation_policy=GenerationPolicySpec(provider="muse_video_default"),
    )
    compiled = compile_cinematic_muse_prompt(
        shot,
        fps=24,
        character_registry={
            "ETHAN": {"appearance": "33yo man in bespoke black tuxedo"},
            "VANESSA": {"appearance": "28yo woman in ivory lace wedding gown"},
            "DANIEL": {"appearance": "32yo man in navy suit"},
        },
        all_film_character_ids=["ETHAN", "VANESSA", "DANIEL"],
    )
    assert list(compiled.sections.keys()) == list(PROMPT_SECTION_ORDER)
    assert expected_phrase in compiled.sections["7_CAMERA_MOVEMENT_GEOMETRY"]
    # Off-screen character DANIEL MUST be excluded from visible refs
    assert "DANIEL" in compiled.excluded_character_refs
    assert "DANIEL" not in compiled.visible_character_refs_only
    # Silent character VANESSA MUST have strict mouth-closed instructions
    assert "VANESSA" in compiled.sections["5_SILENT_CHARACTER_BEHAVIOR"]
    assert "MOUTH CLOSED" in compiled.sections["5_SILENT_CHARACTER_BEHAVIOR"]
    # Active speaker ETHAN MUST be named explicitly
    assert "ETHAN" in compiled.sections["4_ACTIVE_SPEAKER"]


# ---------------------------------------------------------------------------
# 6. Phase 11 — Real OpenCV Optical-Flow Camera Motion QA
# ---------------------------------------------------------------------------


def test_opencv_optical_flow_camera_motion_qa(tmp_path: Path):
    static_clip = generate_synthetic_camera_clip(tmp_path / "static.mp4", motion_kind="static", duration_s=1.5)
    push_clip = generate_synthetic_camera_clip(tmp_path / "push.mp4", motion_kind="push_in", duration_s=1.5)
    pull_clip = generate_synthetic_camera_clip(tmp_path / "pull.mp4", motion_kind="pull_back", duration_s=1.5)
    pan_l_clip = generate_synthetic_camera_clip(tmp_path / "pan_l.mp4", motion_kind="pan_left", duration_s=1.5)
    shake_clip = generate_synthetic_camera_clip(tmp_path / "shake.mp4", motion_kind="shake", duration_s=1.5)
    rack_clip = generate_synthetic_camera_clip(tmp_path / "rack.mp4", motion_kind="rack_focus", duration_s=1.5)

    # Objective measurements verify distinct physical camera motions
    m_static = estimate_camera_motion_cv(static_clip)
    m_push = estimate_camera_motion_cv(push_clip)
    m_pull = estimate_camera_motion_cv(pull_clip)
    m_shake = estimate_camera_motion_cv(shake_clip)
    assert m_static.detected_motion_class == "static"
    assert m_push.radial_divergence > 0.15
    assert m_pull.radial_divergence < -0.15
    assert m_shake.jitter_std >= 2.2

    # PASS when motion matches plan
    assert evaluate_clip_camera_motion(static_clip, expected_movement_id="locked_off_static").status == "PASS"
    assert evaluate_clip_camera_motion(push_clip, expected_movement_id="slow_push_in").status == "PASS"
    assert evaluate_clip_camera_motion(pull_clip, expected_movement_id="dolly_out").status == "PASS"
    assert evaluate_clip_camera_motion(pan_l_clip, expected_movement_id="truck_left").status == "PASS"

    # FAIL when motion contradicts plan or exhibits unwanted shake
    res_wrong = evaluate_clip_camera_motion(static_clip, expected_movement_id="slow_push_in")
    assert res_wrong.status == "FAIL"
    assert res_wrong.objective_checks["motion_direction_matches"] is False

    res_shake = evaluate_clip_camera_motion(shake_clip, expected_movement_id="locked_off_static")
    assert res_shake.status == "FAIL"
    assert res_shake.objective_checks["no_excessive_shake"] is False

    # Subjective lens focus / high-complexity moves MUST return REVIEW_REQUIRED (never fake PASS)
    res_rack = evaluate_clip_camera_motion(rack_clip, expected_movement_id="rack_focus")
    assert res_rack.status == "REVIEW_REQUIRED"
    assert len(res_rack.subjective_checks_required) >= 1


# ---------------------------------------------------------------------------
# 7. Phase 10 — 12-Movement Preflight Benchmark Suite & Paid Call Guard
# ---------------------------------------------------------------------------


def test_preflight_benchmark_suite_blocks_paid_calls_and_runs_offline(tmp_path: Path):
    suite = CameraBenchmarkSuite("muse_video_default")
    assert len(BENCHMARK_MOVEMENT_IDS) == 12
    assert len(suite.build_cases()) == 12

    with pytest.raises(PaidProviderCallBlockedError):
        suite.run_live_provider_benchmarks(allow_paid_calls=False)

    report = suite.run_offline_synthetic_benchmarks(tmp_path / "benchmarks")
    assert report.total_cases == 12
    assert report.paid_calls_executed == 0
    assert report.failed_cases == 0
    # orbit_180 on muse_video_default must show downgraded=True
    orbit_res = next(r for r in report.results if r.movement_id == "orbit_180")
    assert orbit_res.downgraded is True


# ---------------------------------------------------------------------------
# 8. Phases 11, 12, 14 — EDL Integration + Central QA + ReleaseManager Block
# ---------------------------------------------------------------------------


def _make_mini_mp4(path: Path, duration_s: float = 2.0, fps: int = 24) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        "ffmpeg",
        "-y",
        "-f",
        "lavfi",
        "-i",
        f"color=c=0x112E25:s=320x180:r={fps}:d={duration_s}",
        "-f",
        "lavfi",
        "-i",
        f"sine=frequency=440:sample_rate=48000:duration={duration_s}",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-ar",
        "48000",
        "-ac",
        "2",
        "-b:a",
        "128k",
        str(path),
    ]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return path


def test_edl_cinematography_integration_and_release_manager_rejection(tmp_path: Path):
    contract = ProductionContract(
        production_id="cine_rel_test",
        title="Cinematography Gate Test",
        fps_num=24,
        fps_den=1,
        target_duration_frames=96,  # 4.0s
        character_registry={
            "ETHAN": CharacterSpec(character_id="ETHAN", display_name="Ethan"),
            "VANESSA": CharacterSpec(character_id="VANESSA", display_name="Vanessa"),
        },
        scene_registry=[SceneSpec(scene_id="SC01", scene_num=1, title="Chapel", location_id="chapel")],
        approved_dialogue_manifest=[
            DialogueLineSpec(line_id="DL001", scene_id="SC01", shot_id="SC01_SH001", speaker_id="ETHAN", approved_text="Stay right there.", order_index=1),
            DialogueLineSpec(line_id="DL002", scene_id="SC01", shot_id="SC01_SH002", speaker_id="VANESSA", approved_text="Let me explain.", order_index=2),
        ],
        shots=[
            ShotContractSpec(shot_id="SC01_SH001", scene_id="SC01", shot_num=1, planned_duration_frames=48, dialogue_line_ids=["DL001"]),
            ShotContractSpec(shot_id="SC01_SH002", scene_id="SC01", shot_num=2, planned_duration_frames=48, dialogue_line_ids=["DL002"]),
        ],
    )
    reg = ArtifactRegistry(tmp_path / "reg.json")
    c1 = _make_mini_mp4(tmp_path / "sh1.mp4", duration_s=2.0)
    c2 = _make_mini_mp4(tmp_path / "sh2.mp4", duration_s=2.0)
    master = _make_mini_mp4(tmp_path / "master.mp4", duration_s=4.0)

    r1 = reg.promote_artifact(
        reg.ingest_and_verify_media(
            production_id="cine_rel_test", artifact_type="video_clip", local_path=c1, shot_id="SC01_SH001", expected_duration_frames=48
        ).artifact_id
    )
    r2 = reg.promote_artifact(
        reg.ingest_and_verify_media(
            production_id="cine_rel_test", artifact_type="video_clip", local_path=c2, shot_id="SC01_SH002", expected_duration_frames=48
        ).artifact_id
    )
    edl = build_edl_from_contract(
        contract,
        {
            "SC01_SH001": ShotMediaTimingInput(shot_id="SC01_SH001", asset=r1),
            "SC01_SH002": ShotMediaTimingInput(shot_id="SC01_SH002", asset=r2),
        },
    )

    director = CinematographyDirector(provider="muse_video_default")
    cplan = director.direct_film(
        production_id="cine_rel_test",
        fps=24,
        target_duration_frames=96,
        shot_inputs=[
            {
                "shot_id": "SC01_SH001",
                "scene_id": "SC01",
                "emotion": "confrontation",
                "duration_frames": 48,
                "active_speaker_id": "ETHAN",
                "visible_characters": ["ETHAN"],
                "dialogue_text": "Stay right there.",
                "transition_out": "l_cut",
                "sound_bridge": "l_cut_out",
            },
            {
                "shot_id": "SC01_SH002",
                "scene_id": "SC01",
                "emotion": "rising_tension",
                "duration_frames": 48,
                "active_speaker_id": "VANESSA",
                "visible_characters": ["VANESSA"],
                "dialogue_text": "Let me explain.",
                "transition_in": "j_cut",
                "sound_bridge": "j_cut_in",
            },
        ],
    )
    old_sig = edl.edl_signature
    apply_cinematography_plan_to_edl(edl, cplan)
    assert edl.edl_signature != old_sig
    pic_items = edl.tracks["picture"].items
    assert "camera_movement" in pic_items[0].metadata
    assert pic_items[0].transition_out.kind == "l_cut"
    assert pic_items[0].transition_out.audio_offset_frames > 0
    assert pic_items[1].transition_in.kind == "j_cut"
    assert pic_items[1].transition_in.audio_offset_frames < 0
    assert pic_items[0].metadata["music_duck_db"] < 0

    srt_path = generate_subtitles_from_edl(edl, contract, tmp_path / "subs.srt")

    # Defective camera motion clip (shake when static/push expected) MUST make ReleaseManager REJECT!
    bad_shake = generate_synthetic_camera_clip(tmp_path / "bad_shake.mp4", motion_kind="shake", duration_s=1.5)
    bad_qa = evaluate_clip_camera_motion(bad_shake, expected_movement_id="locked_off_static", shot_id="SC01_SH001")
    assert bad_qa.status == "FAIL"

    rm = ReleaseManager(CentralQAEngine())
    decision = rm.evaluate_release(
        contract=contract,
        registry=reg,
        edl=edl,
        master_path=master,
        srt_path=srt_path,
        asr_by_shot={
            "SC01_SH001": {"text": "Stay right there.", "confidence": 0.99},
            "SC01_SH002": {"text": "Let me explain.", "confidence": 0.99},
        },
        visual_scores={"SC01_SH001": 0.95, "SC01_SH002": 0.95},
        cinematography_reports={"SC01_SH001": bad_qa},
        soundtrack_present=True,
    )
    assert decision.approved is False
    assert decision.release_status == "FAILED"
    assert "QA_06C_CINEMATOGRAPHY_MOTION" in decision.qa_report.blocking_gate_ids


# ---------------------------------------------------------------------------
# 9. Phase 13 & 14 — Starlette UI/API Persistence & Selective Invalidation
# ---------------------------------------------------------------------------


def test_server_cinematography_endpoints_persistence_and_selective_invalidation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    import studio.config as cfg_mod
    import studio.film_service as fs_mod

    monkeypatch.setenv("FLOW_STUDIO_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("FLOW_STUDIO_OUTPUT_DIR", str(tmp_path / "out"))
    monkeypatch.setattr(cfg_mod, "OUTPUT_DIR", tmp_path / "out")
    monkeypatch.setattr(fs_mod, "OUTPUT_DIR", tmp_path / "out")
    db = DB(tmp_path / "data" / "cine_test.db")
    app = create_app(db=db)
    client = TestClient(app)

    # 1. Catalog endpoint lists all 61 movements & providers
    cat_r = client.get("/api/v4/cinematography/movements")
    assert cat_r.status_code == 200
    cat_d = cat_r.json()
    assert cat_d["ok"] is True
    assert cat_d["count"] >= 60
    assert len(cat_d["providers"]) >= 4

    # 2. Create a film via HTTP API and seed 3 shots in DB
    cr_r = client.post("/api/film", json={"name": "Test Drama", "idea": "Two rivals argue in a penthouse."})
    assert cr_r.status_code == 200
    fid = int(cr_r.json()["id"])
    db.update_film(
        fid,
        bible={
            "visual_style": "35mm prestige drama",
            "characters": [
                {"id": "ETHAN", "name": "Ethan", "wardrobe": "black suit"},
                {"id": "VANESSA", "name": "Vanessa", "wardrobe": "white gown"},
            ],
            "scenes": [{"scene_num": 1, "title": "Penthouse", "sides": {"ETHAN": "right", "VANESSA": "left"}}],
            "shots": [
                {"shot_num": 1, "scene_num": 1, "duration_sec": 6, "speaker": "ETHAN", "dialogue": "You lied to me."},
                {"shot_num": 2, "scene_num": 1, "duration_sec": 6, "speaker": "VANESSA", "dialogue": "Prove it."},
                {"shot_num": 3, "scene_num": 1, "duration_sec": 6, "speaker": "ETHAN", "dialogue": "I already did."},
            ],
        },
    )

    # 3. GET cinematography plan creates & persists structured plan
    get_r = client.get(f"/api/v4/films/{fid}/cinematography")
    assert get_r.status_code == 200
    plan_data = get_r.json()
    assert plan_data["ok"] is True
    assert len(plan_data["plan"]["shots"]) == 3

    # 4. Override ONLY shot 2 (lock camera + change movement to slow_push_in)
    sh2_id = plan_data["plan"]["shots"][1]["shot_id"]
    sh1_id = plan_data["plan"]["shots"][0]["shot_id"]
    sh3_id = plan_data["plan"]["shots"][2]["shot_id"]
    ov_r = client.put(
        f"/api/v4/films/{fid}/cinematography/shots/{sh2_id}",
        json={
            "movement_id": "slow_push_in",
            "shot_size": "close_up",
            "camera_level": "slightly_low",
            "camera_locked": True,
            "emotional_rationale": "Manual lock for confrontation peak.",
        },
    )
    assert ov_r.status_code == 200
    ov_d = ov_r.json()
    assert ov_d["ok"] is True
    assert ov_d["shot"]["camera_locked"] is True
    assert ov_d["shot"]["camera_movement"]["movement_id"] == "slow_push_in"
    assert len(ov_d["prompt_preview"]["sections"]) == 13
    # CRITICAL: Selective invalidation MUST invalidate ONLY sh2 and preserve sh1 & sh3!
    inv = ov_d["selective_invalidation"]
    assert inv["invalidated_shot_ids"] == [sh2_id]
    assert set(inv["preserved_shot_ids"]) == {sh1_id, sh3_id}

    # 5. Auto Direct again with respect_locked=True MUST preserve shot 2's locked manual camera
    auto_r = client.post(
        f"/api/v4/films/{fid}/cinematography/auto-direct",
        json={"cinematography_style": "thriller_tension", "respect_locked": True},
    )
    assert auto_r.status_code == 200
    reloaded = client.get(f"/api/v4/films/{fid}/cinematography").json()
    sh2_after = next(s for s in reloaded["plan"]["shots"] if s["shot_id"] == sh2_id)
    assert sh2_after["camera_locked"] is True
    assert sh2_after["camera_movement"]["movement_id"] == "slow_push_in"
    assert sh2_after["shot_size"] == "close_up"


# ---------------------------------------------------------------------------
# 10. Phase 15 — Revised THE LAST WEDDING GIFT 31-Shot Cinematic Plan
# ---------------------------------------------------------------------------


def test_last_wedding_gift_revised_31_shot_cinematic_plan():
    sb_path = Path(__file__).resolve().parents[1] / "output" / "the_last_wedding_gift" / "story_bible.json"
    if not sb_path.is_file():
        pytest.skip("Historical story_bible.json not present in workspace")

    plan = build_last_wedding_gift_cinematic_plan(sb_path, provider="muse_video_default", fps=24, target_duration_s=240.0)
    assert len(plan.shots) == 31
    # Exact 240.000s (5760 frames @ 24fps) production contract duration compliance!
    budget_check = plan.validate_duration_budget(tolerance_frames=0)
    assert budget_check["valid"] is True
    assert budget_check["total_planned_frames"] == 5760
    assert budget_check["total_planned_s"] == 240.0

    # Zero spatial continuity errors (180° axis, eyelines, costumes locked per scene)
    assert plan.continuity_report["status"] == "PASS"
    assert plan.continuity_report["error_count"] == 0

    # Strict single-speaker isolation on every spoken shot (eliminates multi-face lip-sync bug)
    for sh in plan.shots:
        if sh.active_speaker_id and sh.audio.dialogue_text.strip():
            assert len(sh.visible_characters) <= 1, f"{sh.shot_id} has multi-face dialogue: {sh.visible_characters}"

    # Restraint verified: aggressive moves strictly capped (<= 1 across entire 4-minute film)
    assert plan.intensity_budget_summary["aggressive_used_film"] <= 1

    # Scene 4 finale closes with gentle emotional dolly_out
    assert plan.shots[-1].camera_movement.movement_id == "dolly_out"
