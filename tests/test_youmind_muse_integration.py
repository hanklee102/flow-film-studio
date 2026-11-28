"""Integration & Regression Suite — Complete YouMind Muse Pipeline Integration.

Exercises all 8 addendum capabilities through actual application code paths:
1. Character, Costume & Scene Reference Preflight
2. Dialogue & Lip-Sync Preflight (Single-Speaker + Silent-Listener)
3. Controlled Single-Variable A/B Prompt Testing (preserving both variants)
4. Strict Audio Policy (prompt + OpenCV burned-in subtitle detection + ReleaseManager block)
5. Prompt Versioning (template version, ref hashes, model identity, params, QA outcomes)
6. 5-Pillar Provider-Specific Batch Readiness Benchmark
7. Quality-Based Fallbacks (simpler camera framing & EDL editing alternatives)
8. End-to-End Starlette API + FilmStudioService persistence
"""

from __future__ import annotations

from pathlib import Path
import subprocess

import cv2
import numpy as np
import pytest
from starlette.testclient import TestClient

from studio.artifact_registry import ArtifactRegistry
from studio.cinematography import (
    PROMPT_TEMPLATE_VERSION,
    CameraContinuitySpec,
    CameraMovementInstruction,
    CinematicShotSpec,
    CinematographyDirector,
    ControlledABPromptTester,
    GenerationPolicySpec,
    LensSpec,
    MultiVariableMutationError,
    PaidProviderCallBlockedError,
    ShotAudioSpec,
    apply_quality_fallback_to_plan,
    compile_cinematic_muse_prompt,
    compute_selective_invalidation,
    detect_burned_in_subtitles_cv,
    evaluate_provider_batch_readiness,
    evaluate_strict_audio_policy,
    generate_synthetic_camera_clip,
    propose_quality_based_fallback,
    record_compiled_prompt_version,
    run_character_reference_preflight,
    run_dialogue_lipsync_preflight,
)
from studio.cinematography.muse_preflight import _generate_synthetic_mouth_test_clip
from studio.db import DB
from studio.edl_engine import (
    ShotMediaTimingInput,
    apply_cinematography_plan_to_edl,
    build_edl_from_contract,
    generate_subtitles_from_edl,
)
from studio.production_contract import (
    AudioDeliverySpec,
    CharacterSpec,
    DialogueLineSpec,
    ProductionContract,
    SceneSpec,
    ShotContractSpec,
)
from studio.qa_engine import CentralQAEngine
from studio.release_manager import ReleaseManager
from studio.server import create_app


def _make_sharp_ref_png(path: Path, seed: int = 1, size: int = 384) -> Path:
    """Create a sharp, textured, deterministic reference PNG with unique SHA-256 per seed."""
    path.parent.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(seed)
    img = rng.integers(30, 210, size=(size, size, 3), dtype=np.uint8)
    for k in range(0, size, 24):
        cv2.line(img, (k, 0), (k, size), (220, 230, 225), 2)
        cv2.line(img, (0, k), (size, k), (40, 60, 50), 2)
    cv2.circle(img, (size // 2, size // 2), size // 4, (180, 195, 215), -1)
    cv2.putText(img, f"REF_{seed}", (20, 44), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (255, 255, 255), 2)
    cv2.imwrite(str(path), img)
    return path


def _make_blurry_or_flat_png(path: Path, size: int = 384) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    img = np.full((size, size, 3), 120, dtype=np.uint8)
    cv2.imwrite(str(path), img)
    return path


def _make_mini_av_mp4(path: Path, duration_s: float = 2.0, fps: int = 24) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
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
            str(path),
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return path


def _build_contract(tmp_path: Path, *, ethan_ref: Path, vanessa_ref: Path, target_frames: int = 96) -> ProductionContract:
    return ProductionContract(
        production_id="ym_prod_01",
        title="YouMind Muse Integration Film",
        fps_num=24,
        fps_den=1,
        target_duration_frames=target_frames,
        audio_delivery_spec=AudioDeliverySpec(
            forbid_in_model_bgm=True,
            forbid_in_model_narration=True,
            forbid_secondary_voices=True,
            forbid_burned_in_subtitles=True,
        ),
        character_registry={
            "ETHAN": CharacterSpec(
                character_id="ETHAN",
                display_name="Ethan Carter",
                role="Groom in bespoke black tuxedo",
                reference_asset_path=str(ethan_ref),
            ),
            "VANESSA": CharacterSpec(
                character_id="VANESSA",
                display_name="Vanessa Reed",
                role="Bride in ivory lace gown",
                reference_asset_path=str(vanessa_ref),
            ),
        },
        scene_registry=[SceneSpec(scene_id="SC01", scene_num=1, title="Wedding Chapel", location_id="chapel")],
        approved_dialogue_manifest=[
            DialogueLineSpec(
                line_id="DL001",
                scene_id="SC01",
                shot_id="SC01_SH001",
                speaker_id="ETHAN",
                approved_text="Tell everyone the truth.",
                order_index=1,
            ),
            DialogueLineSpec(
                line_id="DL002",
                scene_id="SC01",
                shot_id="SC01_SH002",
                speaker_id="VANESSA",
                approved_text="You planned this from the start.",
                order_index=2,
            ),
        ],
        shots=[
            ShotContractSpec(shot_id="SC01_SH001", scene_id="SC01", shot_num=1, planned_duration_frames=48, dialogue_line_ids=["DL001"]),
            ShotContractSpec(shot_id="SC01_SH002", scene_id="SC01", shot_num=2, planned_duration_frames=48, dialogue_line_ids=["DL002"]),
        ],
    )


# ---------------------------------------------------------------------------
# 1. Character, Costume & Scene Reference Preflight
# ---------------------------------------------------------------------------


def test_01_character_costume_and_scene_reference_preflight(tmp_path: Path):
    ref_e = _make_sharp_ref_png(tmp_path / "refs" / "ethan.png", seed=10)
    ref_v = _make_sharp_ref_png(tmp_path / "refs" / "vanessa.png", seed=20)
    ref_sc = _make_sharp_ref_png(tmp_path / "refs" / "chapel.png", seed=30)
    contract = _build_contract(tmp_path, ethan_ref=ref_e, vanessa_ref=ref_v)
    reg = ArtifactRegistry(tmp_path / "reg.json")

    rep_ok = run_character_reference_preflight(
        contract,
        registry=reg,
        scene_reference_paths={"SC01": ref_sc},
        costume_metadata_by_char={"ETHAN": "Black tuxedo", "VANESSA": "Ivory lace wedding gown"},
    )
    assert rep_ok.status == "PASS"
    assert rep_ok.checked_characters == 2
    assert rep_ok.checked_scenes == 1
    assert "char:ETHAN" in rep_ok.reference_asset_hashes
    assert "scene:SC01" in rep_ok.reference_asset_hashes
    assert len(reg.list_artifacts(artifact_type="character_ref")) == 2

    # Duplicate hash across two different characters + blurry/flat scene ref MUST FAIL
    flat_sc = _make_blurry_or_flat_png(tmp_path / "refs" / "flat_scene.png")
    dup_contract = _build_contract(tmp_path, ethan_ref=ref_e, vanessa_ref=ref_e)
    rep_bad = run_character_reference_preflight(
        dup_contract,
        registry=reg,
        scene_reference_paths={"SC01": flat_sc},
    )
    assert rep_bad.status == "FAIL"
    assert rep_bad.failed_count >= 2
    joined = " ".join(rep_bad.blocking_reasons)
    assert "duplicate_character_reference_hash_with" in joined
    assert "blank_or_flat_image" in joined or "blurry_reference" in joined


# ---------------------------------------------------------------------------
# 2. Dialogue & Lip-Sync Preflight (Single-Speaker + Silent-Listener)
# ---------------------------------------------------------------------------


def test_02_dialogue_and_lipsync_preflight_single_speaker_and_silent_listener(tmp_path: Path):
    ref_e = _make_sharp_ref_png(tmp_path / "refs" / "ethan.png", seed=11)
    ref_v = _make_sharp_ref_png(tmp_path / "refs" / "vanessa.png", seed=22)
    contract = _build_contract(tmp_path, ethan_ref=ref_e, vanessa_ref=ref_v)
    reg = ArtifactRegistry(tmp_path / "reg.json")

    with pytest.raises(PaidProviderCallBlockedError):
        run_dialogue_lipsync_preflight(
            contract,
            work_dir=tmp_path / "pf_live",
            registry=reg,
            live_mode=True,
            allow_paid_calls=False,
        )

    rep = run_dialogue_lipsync_preflight(
        contract,
        work_dir=tmp_path / "pf_offline",
        registry=reg,
        provider_id="muse_video_default",
        reference_asset_paths={"ETHAN": ref_e, "VANESSA": ref_v},
    )
    assert rep.status == "PASS"
    assert rep.paid_calls_executed == 0
    assert len(rep.clips) == 2
    assert {c.case_id for c in rep.clips} == {"PF_01_SINGLE_SPEAKER", "PF_02_SILENT_LISTENER"}
    assert all(c.lipsync_status == "PASS" and c.strict_audio_status == "PASS" for c in rep.clips)
    # Prompt versions must be logged and linked to artifact IDs
    pvs = reg.list_prompt_versions(production_id=contract.production_id)
    assert len(pvs) == 2
    assert all(p.artifact_id and p.qa_outcome.get("overall_status") == "PASS" for p in pvs)


# ---------------------------------------------------------------------------
# 3. Controlled Single-Variable A/B Prompt Testing
# ---------------------------------------------------------------------------


def test_03_controlled_single_variable_ab_prompt_testing_preserves_both_variants(tmp_path: Path):
    reg = ArtifactRegistry(tmp_path / "ab_reg.json")
    tester = ControlledABPromptTester(reg)

    baseline = CinematicShotSpec(
        shot_id="SC01_SH001",
        scene_id="SC01",
        story_beat="Altar Confrontation",
        emotion="confrontation",
        emotion_intensity=0.8,
        active_speaker_id="ETHAN",
        visible_characters=["ETHAN"],
        silent_characters=[],
        dialogue_line_ids=["DL001"],
        shot_size="medium_close_up",
        camera_level="eye_level",
        camera_movement=CameraMovementInstruction.from_registry("arc_shot", duration_frames=48),
        lens=LensSpec(focus_target="ETHAN"),
        camera_continuity=CameraContinuitySpec(),
        audio=ShotAudioSpec(dialogue_text="Tell everyone the truth."),
        generation_policy=GenerationPolicySpec(provider="muse_video_default"),
    )

    # Multi-variable mutation MUST be rejected unless explicitly allowed
    with pytest.raises(MultiVariableMutationError):
        tester.apply_single_variable_mutation(baseline, {"movement_id": "locked_off_static", "shot_size": "close_up"})

    # Variant A (arc_shot) rendered shaky/defective -> FAIL; Variant B (1-var change to locked_off_static) -> PASS
    clip_a = generate_synthetic_camera_clip(tmp_path / "var_a_shaky.mp4", motion_kind="shake", duration_s=2.0)
    clip_b = generate_synthetic_camera_clip(tmp_path / "var_b_clean.mp4", motion_kind="static", duration_s=2.0)

    exp = tester.evaluate_ab_pair(
        production_id="ab_prod",
        baseline_shot=baseline,
        mutations={"movement_id": "locked_off_static"},
        variant_a_clip_path=clip_a,
        variant_b_clip_path=clip_b,
        fps=24,
    )
    assert exp.changed_variable == "movement_id"
    assert exp.old_value == "arc_shot"
    assert exp.new_value == "locked_off_static"
    assert exp.variant_a_qa["overall_status"] == "FAIL"
    assert exp.variant_b_qa["overall_status"] == "PASS"
    assert exp.outcome == "IMPROVED"
    assert exp.recommended_winner == "B"

    # BOTH artifacts and BOTH prompt versions MUST be preserved in ArtifactRegistry!
    assert reg.get(exp.variant_a_artifact_id).artifact_id == exp.variant_a_artifact_id
    assert reg.get(exp.variant_b_artifact_id).artifact_id == exp.variant_b_artifact_id
    pv_b = reg.get_prompt_version(exp.variant_b_version_id)
    assert pv_b.parent_version_id == exp.variant_a_version_id
    assert pv_b.changed_variable == "movement_id"
    assert len(reg.list_ab_experiments(production_id="ab_prod")) == 1


# ---------------------------------------------------------------------------
# 4. Strict Audio Policy (Prompt + OpenCV Subtitle Detection + ReleaseManager Block)
# ---------------------------------------------------------------------------


def test_04_strict_audio_policy_prompt_cv_detection_and_release_block(tmp_path: Path):
    ref_e = _make_sharp_ref_png(tmp_path / "refs" / "e.png", seed=1)
    ref_v = _make_sharp_ref_png(tmp_path / "refs" / "v.png", seed=2)
    contract = _build_contract(tmp_path, ethan_ref=ref_e, vanessa_ref=ref_v)

    shot = CinematicShotSpec(
        shot_id="SC01_SH001",
        scene_id="SC01",
        story_beat="Confrontation",
        emotion="confrontation",
        emotion_intensity=0.75,
        active_speaker_id="ETHAN",
        visible_characters=["ETHAN"],
        silent_characters=[],
        dialogue_line_ids=["DL001"],
        shot_size="medium_close_up",
        camera_level="eye_level",
        camera_movement=CameraMovementInstruction.from_registry("locked_off_static", duration_frames=48),
        lens=LensSpec(focus_target="ETHAN"),
        camera_continuity=CameraContinuitySpec(),
        audio=ShotAudioSpec(dialogue_text="Tell everyone the truth."),
        generation_policy=GenerationPolicySpec(provider="muse_video_default"),
    )
    compiled = compile_cinematic_muse_prompt(
        shot,
        fps=24,
        character_registry={"ETHAN": {"appearance": "Groom"}, "VANESSA": {"appearance": "Bride"}},
        all_film_character_ids=["ETHAN", "VANESSA"],
        reference_asset_paths={"ETHAN": ref_e, "VANESSA": ref_v},
        audio_delivery_spec=contract.audio_delivery_spec,
    )
    # Strict audio policy MUST appear in Sections 11 & 12
    assert "NO background music" in compiled.sections["11_AUDIO_GENERATION_POLICY"]
    assert "NO off-screen narrator" in compiled.sections["11_AUDIO_GENERATION_POLICY"]
    assert "NO secondary voices" in compiled.sections["11_AUDIO_GENERATION_POLICY"]
    assert "NO burned-in subtitles" in compiled.sections["11_AUDIO_GENERATION_POLICY"]
    assert "no background music" in compiled.negative_prompt.lower()
    assert "burned-in subtitles" in compiled.negative_prompt.lower()

    # Prompt versioning: off-screen VANESSA reference hash MUST NOT be attached to ETHAN-only shot
    assert compiled.prompt_template_version == PROMPT_TEMPLATE_VERSION
    assert "ETHAN" in compiled.reference_asset_hashes
    assert "VANESSA" not in compiled.reference_asset_hashes

    # OpenCV burned-in subtitle detector catches real burned-in captions on video clip
    clean_clip, _ = _generate_synthetic_mouth_test_clip(
        tmp_path / "clean_no_sub.mp4", speaker_mouth_moves=True, silent_mouth_moves=False, burn_subtitle_text=None
    )
    burned_clip, _ = _generate_synthetic_mouth_test_clip(
        tmp_path / "burned_sub.mp4",
        speaker_mouth_moves=True,
        silent_mouth_moves=False,
        burn_subtitle_text="TELL EVERYONE THE TRUTH!",
    )
    assert detect_burned_in_subtitles_cv(clean_clip)["detected"] is False
    assert detect_burned_in_subtitles_cv(burned_clip)["detected"] is True

    qa_clean = evaluate_strict_audio_policy(clean_clip, shot_id="SC01_SH001")
    assert qa_clean.status == "PASS"

    qa_dirty = evaluate_strict_audio_policy(
        burned_clip,
        shot_id="SC01_SH001",
        observed_audio_events={"bgm_detected": True, "narration_detected": True, "secondary_voices_detected": True},
    )
    assert qa_dirty.status == "FAIL"
    assert qa_dirty.burned_in_subtitles_detected is True
    assert qa_dirty.unintended_bgm_detected is True
    assert qa_dirty.unintended_narration_detected is True
    assert qa_dirty.secondary_voices_detected is True

    # ReleaseManager MUST block release when QA_06D_STRICT_AUDIO_POLICY fails
    reg = ArtifactRegistry(tmp_path / "rel_reg.json")
    c1 = _make_mini_av_mp4(tmp_path / "s1.mp4", duration_s=2.0)
    c2 = _make_mini_av_mp4(tmp_path / "s2.mp4", duration_s=2.0)
    master = _make_mini_av_mp4(tmp_path / "master.mp4", duration_s=4.0)
    r1 = reg.promote_artifact(
        reg.ingest_and_verify_media(
            production_id=contract.production_id, artifact_type="video_clip", local_path=c1, shot_id="SC01_SH001", expected_duration_frames=48
        ).artifact_id
    )
    r2 = reg.promote_artifact(
        reg.ingest_and_verify_media(
            production_id=contract.production_id, artifact_type="video_clip", local_path=c2, shot_id="SC01_SH002", expected_duration_frames=48
        ).artifact_id
    )
    edl = build_edl_from_contract(
        contract,
        {
            "SC01_SH001": ShotMediaTimingInput(shot_id="SC01_SH001", asset=r1),
            "SC01_SH002": ShotMediaTimingInput(shot_id="SC01_SH002", asset=r2),
        },
    )
    srt = generate_subtitles_from_edl(edl, contract, tmp_path / "subs.srt")

    rm = ReleaseManager(CentralQAEngine())
    dec = rm.evaluate_release(
        contract=contract,
        registry=reg,
        edl=edl,
        master_path=master,
        srt_path=srt,
        asr_by_shot={
            "SC01_SH001": {"text": "Tell everyone the truth.", "confidence": 0.99},
            "SC01_SH002": {"text": "You planned this from the start.", "confidence": 0.99},
        },
        visual_scores={"SC01_SH001": 0.95, "SC01_SH002": 0.95},
        strict_audio_reports={"SC01_SH001": qa_dirty},
        soundtrack_present=True,
    )
    assert dec.approved is False
    assert dec.release_status == "FAILED"
    assert "QA_06D_STRICT_AUDIO_POLICY" in dec.qa_report.blocking_gate_ids


# ---------------------------------------------------------------------------
# 5. Prompt Versioning Persistence Across Registry Reload
# ---------------------------------------------------------------------------


def test_05_prompt_versioning_persists_hashes_model_params_and_qa(tmp_path: Path):
    ref_e = _make_sharp_ref_png(tmp_path / "ethan.png", seed=5)
    reg_path = tmp_path / "pv_reg.json"
    reg = ArtifactRegistry(reg_path)
    shot = CinematicShotSpec(
        shot_id="SC01_SH001",
        scene_id="SC01",
        story_beat="Beat 1",
        emotion="suspicion",
        emotion_intensity=0.6,
        active_speaker_id="ETHAN",
        visible_characters=["ETHAN"],
        silent_characters=[],
        dialogue_line_ids=["DL001"],
        shot_size="close_up",
        camera_level="eye_level",
        camera_movement=CameraMovementInstruction.from_registry("slow_push_in", duration_frames=72),
        lens=LensSpec(focus_target="ETHAN"),
        camera_continuity=CameraContinuitySpec(),
        audio=ShotAudioSpec(dialogue_text="I heard everything."),
        generation_policy=GenerationPolicySpec(provider="muse_video_default"),
    )
    compiled = compile_cinematic_muse_prompt(
        shot, fps=24, reference_asset_paths={"ETHAN": ref_e}
    )
    pv = record_compiled_prompt_version(
        reg,
        compiled,
        production_id="pv_prod",
        model_identity="muse_video_v1.5",
        generation_params={"seed": 42, "fps": 24, "duration_frames": 72},
        qa_outcome={"camera_status": "PASS", "lipsync_status": "PASS"},
    )

    # Reload from disk into a fresh ArtifactRegistry instance
    reloaded = ArtifactRegistry(reg_path)
    got = reloaded.get_prompt_version(pv.version_id)
    assert got.prompt_template_version == PROMPT_TEMPLATE_VERSION
    assert got.model_identity == "muse_video_v1.5"
    assert got.generation_params["seed"] == 42
    assert got.reference_asset_hashes["ETHAN"] == compiled.reference_asset_hashes["ETHAN"]
    assert got.qa_outcome["camera_status"] == "PASS"


# ---------------------------------------------------------------------------
# 6. 5-Pillar Provider-Specific Batch Readiness Benchmark
# ---------------------------------------------------------------------------


def test_06_provider_five_pillar_batch_readiness_approval_and_blocking(tmp_path: Path):
    ref_e = _make_sharp_ref_png(tmp_path / "refs" / "ethan.png", seed=101)
    ref_v = _make_sharp_ref_png(tmp_path / "refs" / "vanessa.png", seed=202)
    ref_sc = _make_sharp_ref_png(tmp_path / "refs" / "chapel.png", seed=303)
    contract_ok = _build_contract(tmp_path, ethan_ref=ref_e, vanessa_ref=ref_v, target_frames=96)
    reg = ArtifactRegistry(tmp_path / "br_reg.json")

    dec_ok = evaluate_provider_batch_readiness(
        contract_ok,
        work_dir=tmp_path / "br_ok",
        registry=reg,
        provider_id="muse_video_default",
        scene_reference_paths={"SC01": ref_sc},
        costume_metadata_by_char={"ETHAN": "Black tuxedo", "VANESSA": "White gown"},
    )
    assert set(dec_ok.pillars.keys()) == {
        "identity_consistency",
        "speaker_isolation",
        "camera_movement_reliability",
        "dialogue_quality",
        "duration_compliance",
    }
    assert dec_ok.approved_for_batch is True
    assert dec_ok.decision == "APPROVED_FOR_BATCH"
    assert dec_ok.paid_calls_executed == 0
    assert len(dec_ok.decision_signature) == 64

    # Duration mismatch (target 240f vs planned 96f) MUST block batch production!
    contract_bad_dur = _build_contract(tmp_path, ethan_ref=ref_e, vanessa_ref=ref_v, target_frames=240)
    dec_bad = evaluate_provider_batch_readiness(
        contract_bad_dur,
        work_dir=tmp_path / "br_bad",
        registry=reg,
        provider_id="muse_video_default",
    )
    assert dec_bad.approved_for_batch is False
    assert dec_bad.decision == "BLOCKED_FOR_BATCH"
    assert "duration_compliance:FAIL" in dec_bad.blocking_reasons


# ---------------------------------------------------------------------------
# 7. Quality-Based Fallbacks (Camera Simplification & Editing Alternatives)
# ---------------------------------------------------------------------------


def test_07_quality_based_fallbacks_and_edl_routing(tmp_path: Path):
    director = CinematographyDirector(provider="muse_video_v2", allow_experimental=True)
    plan = director.direct_film(
        production_id="fb_prod",
        fps=24,
        target_duration_frames=144,
        shot_inputs=[
            {
                "shot_id": "SC01_SH001",
                "scene_id": "SC01",
                "emotion": "shock",
                "emotion_intensity": 0.9,
                "duration_frames": 48,
                "active_speaker_id": None,
                "visible_characters": ["ETHAN"],
                "dialogue_text": "",
            },
            {
                "shot_id": "SC01_SH002",
                "scene_id": "SC01",
                "emotion": "confrontation",
                "emotion_intensity": 0.8,
                "duration_frames": 48,
                "active_speaker_id": "VANESSA",
                "visible_characters": ["VANESSA", "DANIEL"],
                "dialogue_text": "You cannot do this!",
            },
            {
                "shot_id": "SC01_SH003",
                "scene_id": "SC01",
                "emotion": "confrontation",
                "emotion_intensity": 0.7,
                "duration_frames": 48,
                "active_speaker_id": None,
                "visible_characters": ["ETHAN"],
                "dialogue_text": "",
            },
        ],
        manual_overrides={
            "SC01_SH001": {"movement_id": "dolly_zoom"},
            "SC01_SH002": {"movement_id": "arc_shot"},
            "SC01_SH003": {"movement_id": "whip_pan"},
        },
    )

    # Case A: Facial distortion on dolly_zoom -> locked_off_static + editing controlled_push_in
    prop_dist = propose_quality_based_fallback(plan.shots[0], facial_distortion_detected=True)
    assert prop_dist.proposed_movement_id == "locked_off_static"
    assert prop_dist.prefer_in_editing is True
    assert prop_dist.editing_alternative == "controlled_push_in"

    # Applying fallback invalidates ONLY SC01_SH001, preserving SH002 & SH003!
    plan_after = apply_quality_fallback_to_plan(plan, prop_dist)
    inv = compute_selective_invalidation(plan, plan_after)
    assert inv.invalidated_shot_ids == ["SC01_SH001"]
    assert set(inv.preserved_shot_ids) == {"SC01_SH002", "SC01_SH003"}

    # Case B: Lip-sync contamination on multi-face arc_shot -> single-speaker close_up + reaction_insert in EDL
    prop_lip = propose_quality_based_fallback(plan.shots[1], lipsync_contamination_detected=True)
    assert prop_lip.proposed_visible_characters == ("VANESSA",)
    assert prop_lip.proposed_movement_id == "locked_off_static"
    assert prop_lip.editing_alternative == "reaction_insert"

    # Case C: Continuity violation on whip_pan -> locked_off_static + whip_pan_transition in EDL
    prop_cont = propose_quality_based_fallback(plan.shots[2], continuity_violation_detected=True)
    assert prop_cont.prefer_in_editing is True
    assert prop_cont.editing_alternative == "whip_pan_transition"


# ---------------------------------------------------------------------------
# 8. End-to-End Starlette HTTP API & FilmStudioService Integration
# ---------------------------------------------------------------------------


def test_08_end_to_end_server_api_preflight_fallback_ab_and_prompt_versions(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    import studio.config as cfg_mod
    import studio.film_service as fs_mod

    monkeypatch.setenv("FLOW_STUDIO_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("FLOW_STUDIO_OUTPUT_DIR", str(tmp_path / "out"))
    monkeypatch.setattr(cfg_mod, "OUTPUT_DIR", tmp_path / "out")
    monkeypatch.setattr(fs_mod, "OUTPUT_DIR", tmp_path / "out")
    db = DB(tmp_path / "data" / "ym_api.db")
    app = create_app(db=db)
    client = TestClient(app)

    ref_e = _make_sharp_ref_png(tmp_path / "api_refs" / "ethan.png", seed=77)
    ref_v = _make_sharp_ref_png(tmp_path / "api_refs" / "vanessa.png", seed=88)

    cr = client.post("/api/film", json={"name": "YouMind API Test", "idea": "Altar confrontation"})
    assert cr.status_code == 200
    fid = int(cr.json()["id"])

    db.update_film(
        fid,
        bible={
            "visual_style": "35mm prestige drama",
            "budget": {"minutes": 0.1, "total_sec": 12, "shot_sec": 6, "shot_count": 2},
            "characters": [
                {"id": "ETHAN", "name": "Ethan", "role": "Groom", "wardrobe": "Black tuxedo", "image_path": str(ref_e)},
                {"id": "VANESSA", "name": "Vanessa", "role": "Bride", "wardrobe": "White gown", "image_path": str(ref_v)},
            ],
            "scenes": [{"scene_num": 1, "title": "Chapel", "location_id": "chapel", "sides": {"ETHAN": "right", "VANESSA": "left"}}],
            "shots": [
                {"shot_num": 1, "scene_num": 1, "duration_sec": 6, "speaker": "ETHAN", "dialogue": "Stop the ceremony."},
                {"shot_num": 2, "scene_num": 1, "duration_sec": 6, "speaker": "VANESSA", "dialogue": "What are you doing?"},
            ],
        },
        refs=[
            {"id": "ETHAN", "kind": "character", "name": "Ethan", "image_path": str(ref_e)},
            {"id": "VANESSA", "kind": "character", "name": "Vanessa", "image_path": str(ref_v)},
        ],
    )

    # 1. Live paid preflight without approval returns 403
    pf_live = client.post(f"/api/v4/films/{fid}/cinematography/preflight", json={"live_mode": True, "allow_paid_calls": False})
    assert pf_live.status_code == 403

    # 2. Offline 5-pillar preflight succeeds and logs prompt versions
    pf_off = client.post(
        f"/api/v4/films/{fid}/cinematography/preflight",
        json={"provider_id": "muse_video_default", "costume_metadata_by_char": {"ETHAN": "Black tuxedo", "VANESSA": "White gown"}},
    )
    assert pf_off.status_code == 200
    pf_d = pf_off.json()
    assert pf_d["ok"] is True
    assert "identity_consistency" in pf_d["pillars"]
    assert "speaker_isolation" in pf_d["pillars"]
    assert "camera_movement_reliability" in pf_d["pillars"]
    assert "dialogue_quality" in pf_d["pillars"]
    assert "duration_compliance" in pf_d["pillars"]

    # 3. Load cinematography plan & apply quality fallback via HTTP
    cplan = client.get(f"/api/v4/films/{fid}/cinematography").json()["plan"]
    sh1_id = cplan["shots"][0]["shot_id"]
    fb_r = client.post(
        f"/api/v4/films/{fid}/cinematography/shots/{sh1_id}/quality-fallback",
        json={"facial_distortion_detected": True, "apply": True},
    )
    assert fb_r.status_code == 200
    fb_d = fb_r.json()
    assert fb_d["applied"] is True
    assert fb_d["prompt_version"]["prompt_template_version"] == PROMPT_TEMPLATE_VERSION

    # 4. Run controlled single-variable A/B test via HTTP
    ca = generate_synthetic_camera_clip(tmp_path / "api_a.mp4", motion_kind="shake", duration_s=1.5)
    cb = generate_synthetic_camera_clip(tmp_path / "api_b.mp4", motion_kind="static", duration_s=1.5)
    ab_r = client.post(
        f"/api/v4/films/{fid}/cinematography/shots/{sh1_id}/ab-test",
        json={
            "mutations": {"movement_id": "locked_off_static"},
            "variant_a_clip_path": str(ca),
            "variant_b_clip_path": str(cb),
        },
    )
    assert ab_r.status_code == 200
    assert ab_r.json()["experiment"]["outcome"] == "IMPROVED"

    # 5. Query prompt versions & A/B experiments ledger via HTTP
    pv_r = client.get(f"/api/v4/films/{fid}/cinematography/prompt-versions")
    assert pv_r.status_code == 200
    pv_d = pv_r.json()
    assert len(pv_d["prompt_versions"]) >= 4
    assert len(pv_d["ab_experiments"]) == 1
