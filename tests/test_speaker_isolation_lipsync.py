"""Phase 8 — Regression & Acceptance Suite: Muse AI Speaker Isolation & Lip-Sync Control.

100% deterministic offline tests using OpenCV/FFmpeg synthetic fixtures (zero paid calls).
Tests all 10 required scenarios and all 7 acceptance requirements:
1. Male speaks, female silently listens.
2. Female speaks, male silently listens.
3. Two-character dialogue exchange (shot/reverse-shot + silent reactions).
4. Silent reaction shot (zero dialogue, no duplicated lines, stray-speech rejection).
5. Dialogue delivered offscreen (external dialogue track overlay in EDL).
6. Multiple characters visible with one active speaker (multi-face risk scoring).
7. Generated clip containing two apparent speaking faces (real OpenCV dual-mouth video -> FAIL + Release blocked).
8. Missing active speaker.
9. Mismatched dialogue/character reference.
10. Duplicate dialogue across consecutive clips.
11. Uncertain visual/ASR evidence -> REVIEW_REQUIRED (never PASS) + real timecoded inspection clip generated.
12. Provider-aware fallback recovery (Options A, B, C, D) recovering a defective shot without regenerating the entire film.
13. Live Starlette API & read-only historical audit of THE LAST WEDDING GIFT.
"""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
from typing import Any

import cv2
import numpy as np
import pytest
from starlette.testclient import TestClient

from studio.artifact_registry import ArtifactRegistry
from studio.db import DB
from studio.dramaturgy import build_flow_veo_clip_prompt
from studio.edl_engine import ShotMediaTimingInput, build_edl_from_contract
from studio.events import EventHub
from studio.film_service import FilmStudioService
from studio.lipsync_qa import (
    FaceTrackMouthSignal,
    LipSyncQAReport,
    SpeakerIsolationRecoveryManager,
    evaluate_lipsync_qa,
    measure_mouth_motion_for_regions,
)
from studio.postprod import _popen_kwargs, assemble_from_edl, find_ffmpeg
from studio.production_contract import (
    AudioDeliverySpec,
    CharacterSpec,
    DialogueLineSpec,
    ProductionContract,
    SceneSpec,
    ShotContractSpec,
    compute_screenplay_hash,
    import_legacy_story_bible,
    seconds_to_frames,
    validate_contract,
)
from studio.provider_adapters import SyntheticLocalProviderAdapter
from studio.release_manager import ReleaseManager
from studio.server import create_app
from studio.speaker_isolation import (
    DEFAULT_MUSE_CAPABILITIES,
    MuseModelCapabilities,
    SpeakerOwnershipSpec,
    audit_legacy_story_bible_speaker_isolation,
    build_structured_muse_prompt,
    compute_multi_face_risk,
    plan_dialogue_shots,
    validate_consecutive_dialogue_uniqueness,
    validate_speaker_ownership,
)


# ---------------------------------------------------------------------------
# Deterministic Synthetic Character Registry & Dual-Face Mouth Motion Video Builder
# ---------------------------------------------------------------------------


def _sample_registry() -> dict[str, CharacterSpec]:
    return {
        "ethan": CharacterSpec(
            character_id="ethan",
            display_name="Ethan Carter",
            role="male lead",
            voice_profile="calm authoritative male baritone",
            reference_asset_path="refs/char_ethan.png",
        ),
        "vanessa": CharacterSpec(
            character_id="vanessa",
            display_name="Vanessa Reed",
            role="female lead",
            voice_profile="sharp emotional female mezzo",
            reference_asset_path="refs/char_vanessa.png",
        ),
        "sarah": CharacterSpec(
            character_id="sarah",
            display_name="Sarah Jenkins",
            role="attorney",
            voice_profile="crisp female alto",
            reference_asset_path="refs/char_sarah.png",
        ),
    }


def _make_dual_face_mouth_video(
    out_mp4: Path,
    *,
    left_mouth_talks: bool,
    right_mouth_talks: bool,
    right_subtle_breath_only: bool = False,
    duration_sec: float = 3.0,
    fps: int = 24,
    width: int = 640,
    height: int = 360,
) -> tuple[Path, list[dict[str, Any]]]:
    """Generate a real H.264/AAC MP4 with two drawn faces whose mouths oscillate realistically (or stay closed).

    Returns (mp4_path, face_regions) where face_regions match exact drawn face bboxes.
    """
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    tmp_avi = out_mp4.with_suffix(".raw.avi")
    n_frames = int(round(duration_sec * fps))

    # Left face (ETHAN) and Right face (VANESSA) bounding boxes
    left_box = (80, 70, 180, 200)
    right_box = (380, 70, 180, 200)

    writer = cv2.VideoWriter(str(tmp_avi), cv2.VideoWriter_fourcc(*"MJPG"), float(fps), (width, height))
    try:
        for f_idx in range(n_frames):
            frame = np.full((height, width, 3), (28, 36, 32), dtype=np.uint8)
            t = f_idx / float(fps)

            # Draw left face & mouth
            lx, ly, lw, lh = left_box
            cv2.rectangle(frame, (lx, ly), (lx + lw, ly + lh), (180, 165, 150), -1)
            cv2.circle(frame, (lx + 55, ly + 70), 10, (30, 30, 30), -1)
            cv2.circle(frame, (lx + 125, ly + 70), 10, (30, 30, 30), -1)
            lm_open = int(20 * abs(np.sin(2 * np.pi * 3.8 * t))) if left_mouth_talks else 2
            cv2.rectangle(frame, (lx + 55, ly + 145 - lm_open), (lx + 125, ly + 155 + lm_open), (20, 20, 90), -1)

            # Draw right face & mouth
            rx, ry, rw, rh = right_box
            cv2.rectangle(frame, (rx, ry), (rx + rw, ry + rh), (195, 175, 165), -1)
            cv2.circle(frame, (rx + 55, ry + 70), 10, (30, 30, 30), -1)
            cv2.circle(frame, (rx + 125, ry + 70), 10, (30, 30, 30), -1)
            if right_mouth_talks:
                rm_open = int(20 * abs(np.sin(2 * np.pi * 4.1 * t + 0.4)))
            elif right_subtle_breath_only and f_idx == n_frames // 2:
                # Single 1-frame tiny breath micro-shift (MUST NOT be misclassified as speech!)
                rm_open = 4
            else:
                rm_open = 2
            cv2.rectangle(frame, (rx + 55, ry + 145 - rm_open), (rx + 125, ry + 155 + rm_open), (20, 20, 90), -1)

            writer.write(frame)
    finally:
        writer.release()

    # Mux with clean 48kHz stereo audio track
    ff = find_ffmpeg()
    subprocess.run(
        [
            ff,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(tmp_avi),
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=280:sample_rate=48000:duration={duration_sec:.6f}",
            "-af",
            "volume=0.16,aformat=sample_rates=48000:channel_layouts=stereo",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-ar",
            "48000",
            "-ac",
            "2",
            "-shortest",
            str(out_mp4),
        ],
        check=True,
        timeout=60,
        **_popen_kwargs(),
    )
    tmp_avi.unlink(missing_ok=True)
    regions = [
        {"track_id": "face_left", "character_id": "ETHAN", "bbox": left_box, "identity_confidence": 0.94},
        {"track_id": "face_right", "character_id": "VANESSA", "bbox": right_box, "identity_confidence": 0.93},
    ]
    return out_mp4, regions


# ---------------------------------------------------------------------------
# 1 & 2. Male Speaks / Female Listens & Female Speaks / Male Listens
# ---------------------------------------------------------------------------


def test_01_male_speaks_female_silently_listens_prompt_and_qa(tmp_path: Path) -> None:
    chars = _sample_registry()
    line = DialogueLineSpec(
        line_id="DL045",
        scene_id="SC03",
        shot_id="SC03_SH012",
        speaker_id="ethan",
        approved_text="I heard everything.",
        order_index=1,
        emotion="calm",
    )
    spec = SpeakerOwnershipSpec(
        shot_id="SC03_SH012",
        shot_type="SINGLE_SPEAKER",
        active_speaker_id="ETHAN",
        visible_character_ids=["ETHAN", "VANESSA"],
        silent_character_ids=["VANESSA"],
        dialogue_line_ids=["DL045"],
        camera_target="ETHAN",
        speaker_lip_sync_required=True,
        silent_character_mouth_motion="NONE",
        speaker_audio_source="DL045",
        reaction_character="VANESSA",
        framing="over-the-shoulder medium close-up",
        over_the_shoulder_occluded=True,
    )
    val = validate_speaker_ownership(spec, character_registry=chars, dialogue_lines_by_id={"DL045": line})
    assert val.valid is True
    assert val.risk is not None and val.risk.risk_level == "MEDIUM"

    prompt = build_structured_muse_prompt(
        spec,
        character_registry=chars,
        dialogue_lines_by_id={"DL045": line},
        scene_context={"location": "Grand Wedding Chapel", "time_of_day": "DAY"},
        duration_sec=6.0,
    )
    assert "A. SCENE CONTEXT" in prompt.full_prompt
    assert "B. CAMERA" in prompt.full_prompt
    assert "C. ACTIVE SPEAKER" in prompt.full_prompt
    assert "D. SILENT CHARACTERS" in prompt.full_prompt
    assert "E. TECHNICAL CONSTRAINTS" in prompt.full_prompt
    assert "ACTIVE SPEAKER: ETHAN ONLY" in prompt.full_prompt
    assert '"I heard everything."' in prompt.full_prompt
    assert "VANESSA" in prompt.section_d_silent_characters
    assert "Lips remain completely closed" in prompt.section_d_silent_characters
    assert "NO SECOND SPEAKER." in prompt.section_e_technical_constraints

    # Real OpenCV video: Ethan talks, Vanessa only has 1-frame subtle breath (NOT speech!) -> PASS!
    mp4, regions = _make_dual_face_mouth_video(
        tmp_path / "ethan_talks_vanessa_listens.mp4",
        left_mouth_talks=True,
        right_mouth_talks=False,
        right_subtle_breath_only=True,
    )
    qa = evaluate_lipsync_qa(
        spec,
        mp4,
        character_registry=chars,
        dialogue_lines_by_id={"DL045": line},
        face_regions=regions,
        asr_entry={"spoken_text": "I heard everything.", "confidence": 0.96},
        detected_audio_speaker_count=1,
    )
    assert qa.status == "PASS", f"Unexpected QA findings: {qa.findings}"
    assert qa.simultaneous_articulation_detected is False
    assert qa.silent_character_speech_motion_detected is False


def test_02_female_speaks_male_silently_listens(tmp_path: Path) -> None:
    chars = _sample_registry()
    line = DialogueLineSpec(
        line_id="DL046",
        scene_id="SC03",
        shot_id="SC03_SH013",
        speaker_id="vanessa",
        approved_text="You were spying on me?",
        order_index=2,
        emotion="angry",
    )
    spec = SpeakerOwnershipSpec(
        shot_id="SC03_SH013",
        shot_type="SINGLE_SPEAKER",
        active_speaker_id="VANESSA",
        visible_character_ids=["ETHAN", "VANESSA"],
        silent_character_ids=["ETHAN"],
        dialogue_line_ids=["DL046"],
        camera_target="VANESSA",
        speaker_lip_sync_required=True,
        silent_character_mouth_motion="NONE",
        speaker_audio_source="DL046",
        reaction_character="ETHAN",
        framing="over-the-shoulder close-up",
        over_the_shoulder_occluded=True,
    )
    prompt = build_structured_muse_prompt(
        spec,
        character_registry=chars,
        dialogue_lines_by_id={"DL046": line},
        scene_context={"location": "Grand Wedding Chapel"},
    )
    assert "ACTIVE SPEAKER: VANESSA ONLY" in prompt.full_prompt
    assert "ETHAN" in prompt.section_d_silent_characters

    mp4, regions = _make_dual_face_mouth_video(
        tmp_path / "vanessa_talks_ethan_listens.mp4",
        left_mouth_talks=False,
        right_mouth_talks=True,
    )
    qa = evaluate_lipsync_qa(
        spec,
        mp4,
        character_registry=chars,
        dialogue_lines_by_id={"DL046": line},
        face_regions=regions,
        asr_entry={"spoken_text": "You were spying on me?", "confidence": 0.95},
        detected_audio_speaker_count=1,
    )
    assert qa.status == "PASS"
    assert qa.apparent_speaking_faces == ["VANESSA"]


# ---------------------------------------------------------------------------
# 3 & 4. Two-Character Dialogue Exchange & Silent Reaction Shot
# ---------------------------------------------------------------------------


def test_03_two_character_exchange_auto_splits_to_shot_reverse_shot_with_silent_reactions() -> None:
    chars = _sample_registry()
    lines = [
        DialogueLineSpec("DL001", "SC03", "TBD", "ethan", "How long have you been planning this?", 1, emotion="calm"),
        DialogueLineSpec("DL002", "SC03", "TBD", "vanessa", "Ethan, that is insane!", 2, emotion="angry"),
    ]
    planned = plan_dialogue_shots(
        lines,
        character_registry=chars,
        scene_context={"location": "Grand Wedding Chapel", "time_of_day": "DAY"},
        insert_listener_reactions=True,
    )
    # Must produce SHOT A (Male CU) -> SHOT B (Female silent reaction) -> SHOT C (Female CU) -> SHOT D (Male silent reaction)
    assert len(planned) == 4
    assert [p.ownership.shot_type for p in planned] == [
        "SINGLE_SPEAKER",
        "SILENT_REACTION",
        "SINGLE_SPEAKER",
        "SILENT_REACTION",
    ]
    # Single visible speaker only; listener kept out of frame (risk LOW = 0.0)
    assert planned[0].ownership.visible_character_ids == ["ETHAN"]
    assert planned[0].muse_prompt.attached_reference_paths == ["refs/char_ethan.png"]  # Vanessa ref NOT leaked!
    assert planned[0].muse_prompt.risk.risk_level == "LOW"

    # Silent reaction shots have ZERO dialogue_line_ids (no duplicate spoken line!)
    assert planned[1].ownership.visible_character_ids == ["VANESSA"]
    assert planned[1].ownership.dialogue_line_ids == []
    assert planned[1].ownership.speaker_lip_sync_required is False
    assert "ACTIVE SPEAKER: NONE" in planned[1].muse_prompt.full_prompt

    assert planned[2].ownership.visible_character_ids == ["VANESSA"]
    assert planned[2].ownership.dialogue_line_ids == ["DL002"]
    assert planned[3].ownership.visible_character_ids == ["ETHAN"]
    assert planned[3].ownership.dialogue_line_ids == []

    # Uniqueness check across all 4 shots must pass
    dup = validate_consecutive_dialogue_uniqueness([p.ownership for p in planned])
    assert dup["ok"] is True


def test_04_silent_reaction_shot_rejects_stray_speech_or_mouth_motion(tmp_path: Path) -> None:
    chars = _sample_registry()
    spec = SpeakerOwnershipSpec(
        shot_id="SC03_REAC01",
        shot_type="SILENT_REACTION",
        active_speaker_id=None,
        visible_character_ids=["VANESSA"],
        silent_character_ids=["VANESSA"],
        dialogue_line_ids=[],
        camera_target="VANESSA",
        speaker_lip_sync_required=False,
        silent_character_mouth_motion="NONE",
        reaction_character="VANESSA",
    )
    mp4, regions = _make_dual_face_mouth_video(
        tmp_path / "bad_reaction.mp4",
        left_mouth_talks=False,
        right_mouth_talks=True,  # Vanessa moves mouth like speech during silent reaction!
    )
    vanessa_only = [r for r in regions if r["character_id"] == "VANESSA"]
    qa = evaluate_lipsync_qa(
        spec,
        mp4,
        character_registry=chars,
        dialogue_lines_by_id={},
        face_regions=vanessa_only,
        asr_entry={"spoken_text": "Unexpected hallucinated words", "confidence": 0.90},
        detected_audio_speaker_count=1,
        inspection_output_dir=tmp_path / "inspect",
    )
    assert qa.status == "FAIL"
    assert qa.blocks_approval is True
    assert qa.silent_character_speech_motion_detected is True
    assert qa.unintended_second_speaker_audio is True
    assert Path(qa.inspection_clip_path).is_file()


# ---------------------------------------------------------------------------
# 5. Dialogue Delivered Offscreen (External Audio Overlay Preserved in EDL)
# ---------------------------------------------------------------------------


def test_05_offscreen_dialogue_preserves_ownership_and_external_audio_in_edl(tmp_path: Path) -> None:
    chars = _sample_registry()
    line = DialogueLineSpec("DL099", "SC01", "shot_01", "daniel", "What if he asks you to sign a prenup?", 1)
    spec = SpeakerOwnershipSpec(
        shot_id="shot_01",
        shot_type="OFFSCREEN_DIALOGUE",
        active_speaker_id="DANIEL",
        visible_character_ids=["VANESSA"],
        silent_character_ids=["VANESSA"],
        dialogue_line_ids=["DL099"],
        camera_target="VANESSA",
        speaker_lip_sync_required=False,
        silent_character_mouth_motion="NONE",
        speaker_audio_source="DL099",
        reaction_character="VANESSA",
        use_external_dialogue_track=True,
    )
    chars["daniel"] = CharacterSpec("daniel", "Daniel Brooks")
    val = validate_speaker_ownership(spec, character_registry=chars, dialogue_lines_by_id={"DL099": line})
    assert val.valid is True

    prompt = build_structured_muse_prompt(
        spec,
        character_registry=chars,
        dialogue_lines_by_id={"DL099": line},
        scene_context={"location": "Bridal Suite"},
    )
    assert "OFFSCREEN — NOT VISIBLE IN FRAME" in prompt.section_c_active_speaker
    assert "Generate ZERO spoken audio" in prompt.section_c_active_speaker

    # Build EDL + render real MP4 with external dialogue audio overlaid on silent Vanessa clip!
    contract = ProductionContract(
        production_id="prod_offscreen",
        title="Offscreen Test",
        approved_dialogue_manifest=[line],
        target_duration_frames=72,  # 3.0s @ 24fps
        fps_num=24,
        fps_den=1,
        duration_tolerance_frames=6,
        audio_delivery_spec=AudioDeliverySpec(require_soundtrack=True),
        character_registry=chars,
        scene_registry=[SceneSpec("SC01", 1, "Bridal Suite")],
        shots=[
            ShotContractSpec(
                shot_id="shot_01",
                shot_num=1,
                scene_id="SC01",
                planned_duration_frames=72,
                character_ids=("vanessa",),
                dialogue_line_ids=("DL099",),
                speaker_ownership=spec.to_dict(),
            )
        ],
    )
    assert validate_contract(contract).valid is True

    reg = ArtifactRegistry(tmp_path / "reg.json")
    silent_vid, _ = _make_dual_face_mouth_video(
        tmp_path / "vanessa_silent.mp4",
        left_mouth_talks=False,
        right_mouth_talks=False,
        duration_sec=3.0,
    )
    rec = reg.promote_artifact(
        reg.ingest_and_verify_media(
            production_id=contract.production_id,
            artifact_type="video_clip",
            local_path=silent_vid,
            shot_id="shot_01",
            expected_duration_frames=72,
        ).artifact_id
    )

    # Create external dialogue WAV track
    ext_wav = tmp_path / "daniel_line_dl099.wav"
    subprocess.run(
        [
            find_ffmpeg(),
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=220:sample_rate=48000:duration=3.0",
            "-af",
            "volume=0.22,aformat=sample_rates=48000:channel_layouts=stereo",
            str(ext_wav),
        ],
        check=True,
        **_popen_kwargs(),
    )

    edl = build_edl_from_contract(
        contract,
        {
            "shot_01": ShotMediaTimingInput(
                shot_id="shot_01",
                asset=rec,
                external_dialogue_audio_path=str(ext_wav),
            )
        },
    )
    dlg_item = edl.tracks["dialogue"].items[0]
    assert dlg_item.metadata["external_audio_overlay"] is True
    assert dlg_item.metadata["speaker_ownership"]["active_speaker_id"] == "DANIEL"

    render_res = assemble_from_edl(edl, contract, tmp_path / "offscreen_master.mp4", srt_path=tmp_path / "offscreen.srt")
    assert Path(render_res["master_path"]).is_file()
    assert render_res["subtitle_validation"]["ok"] is True


# ---------------------------------------------------------------------------
# 6 & 7. Multiple Visible Characters Risk + Two Apparent Speaking Faces BLOCKED
# ---------------------------------------------------------------------------


def test_06_multi_face_single_speaker_high_risk_and_dual_mouth_clip_blocks_release(tmp_path: Path) -> None:
    chars = _sample_registry()
    line = DialogueLineSpec("DL010", "SC02", "shot_01", "ethan", "Why not? Money means nothing to you.", 1)
    spec = SpeakerOwnershipSpec(
        shot_id="shot_01",
        shot_type="SINGLE_SPEAKER",
        active_speaker_id="ETHAN",
        visible_character_ids=["ETHAN", "VANESSA"],
        silent_character_ids=["VANESSA"],
        dialogue_line_ids=["DL010"],
        camera_target="ETHAN",
        speaker_lip_sync_required=True,
        silent_character_mouth_motion="NONE",
        framing="medium two-shot",
        over_the_shoulder_occluded=False,
    )
    risk = compute_multi_face_risk(spec)
    assert risk.risk_level in ("HIGH", "CRITICAL")
    assert risk.risk_score >= 0.45

    # Generate REAL video where BOTH Ethan AND Vanessa oscillate their mouths simultaneously!
    bad_mp4, regions = _make_dual_face_mouth_video(
        tmp_path / "dual_mouth_defect.mp4",
        left_mouth_talks=True,
        right_mouth_talks=True,
        duration_sec=3.0,
    )
    qa = evaluate_lipsync_qa(
        spec,
        bad_mp4,
        character_registry=chars,
        dialogue_lines_by_id={"DL010": line},
        face_regions=regions,
        asr_entry={"spoken_text": "Why not? Money means nothing to you.", "confidence": 0.95},
        detected_audio_speaker_count=1,
        inspection_output_dir=tmp_path / "inspect",
    )
    assert qa.status == "FAIL"
    assert qa.blocks_approval is True
    assert qa.simultaneous_articulation_detected is True
    assert set(qa.apparent_speaking_faces) == {"ETHAN", "VANESSA"}
    assert qa.recommended_fallback == "OPTION_A_ISOLATE_SPEAKER"
    assert Path(qa.inspection_clip_path).is_file()

    # Prove ReleaseManager CANNOT silently approve this defective lip-sync clip!
    contract = ProductionContract(
        production_id="prod_lipsync_block",
        title="Blocked Film",
        approved_dialogue_manifest=[line],
        target_duration_frames=72,
        character_registry=chars,
        scene_registry=[SceneSpec("SC02", 2, "Chapel")],
        shots=[
            ShotContractSpec(
                shot_id="shot_01",
                shot_num=1,
                scene_id="SC02",
                planned_duration_frames=72,
                character_ids=("ethan", "vanessa"),
                dialogue_line_ids=("DL010",),
            )
        ],
    )
    reg = ArtifactRegistry(tmp_path / "reg.json")
    rec = reg.promote_artifact(
        reg.ingest_and_verify_media(
            production_id=contract.production_id,
            artifact_type="video_clip",
            local_path=bad_mp4,
            shot_id="shot_01",
            expected_duration_frames=72,
        ).artifact_id
    )
    edl = build_edl_from_contract(contract, {"shot_01": ShotMediaTimingInput("shot_01", rec)})
    rm = ReleaseManager()
    decision = rm.evaluate_release(
        contract=contract,
        registry=reg,
        edl=edl,
        master_path=bad_mp4,
        asr_by_shot={"shot_01": {"spoken_text": "Why not? Money means nothing to you.", "confidence": 0.95}},
        lipsync_reports={"shot_01": qa},
    )
    assert decision.approved is False
    assert "QA_06B_LIPSYNC_SPEAKER_ISOLATION" in decision.qa_report.blocking_gate_ids


# ---------------------------------------------------------------------------
# 8, 9, 10. Missing Active Speaker, Mismatched Ref, Duplicate Dialogue Across Clips
# ---------------------------------------------------------------------------


def test_07_missing_active_speaker_mismatched_dialogue_and_duplicate_across_clips(tmp_path: Path) -> None:
    chars = _sample_registry()
    l1 = DialogueLineSpec("DL1", "SC01", "sh1", "ethan", "Bring the documents.", 1)
    l2 = DialogueLineSpec("DL2", "SC01", "sh2", "vanessa", "This is humiliating!", 2)

    # A) Missing active speaker from visible_character_ids in SINGLE_SPEAKER
    bad_missing = SpeakerOwnershipSpec(
        shot_id="sh1",
        shot_type="SINGLE_SPEAKER",
        active_speaker_id="ETHAN",
        visible_character_ids=["VANESSA"],  # Ethan missing!
        silent_character_ids=["VANESSA"],
        dialogue_line_ids=["DL1"],
        camera_target="VANESSA",
        speaker_lip_sync_required=True,
    )
    v_miss = validate_speaker_ownership(bad_missing, character_registry=chars, dialogue_lines_by_id={"DL1": l1})
    assert v_miss.valid is False
    assert any("missing from visible_character_ids" in e for e in v_miss.errors)

    # B) Mismatched dialogue speaker vs active_speaker_id
    bad_mismatch = SpeakerOwnershipSpec(
        shot_id="sh2",
        shot_type="SINGLE_SPEAKER",
        active_speaker_id="ETHAN",  # Line DL2 belongs to VANESSA!
        visible_character_ids=["ETHAN"],
        silent_character_ids=[],
        dialogue_line_ids=["DL2"],
        camera_target="ETHAN",
        speaker_lip_sync_required=True,
    )
    v_mis = validate_speaker_ownership(bad_mismatch, character_registry=chars, dialogue_lines_by_id={"DL2": l2})
    assert v_mis.valid is False
    assert any("mismatches active_speaker_id" in e for e in v_mis.errors)

    # C) Duplicate dialogue across consecutive clips (even inside contract validation!)
    sp_a = SpeakerOwnershipSpec(
        shot_id="sh1",
        shot_type="SINGLE_SPEAKER",
        active_speaker_id="ETHAN",
        visible_character_ids=["ETHAN"],
        dialogue_line_ids=["DL1"],
        camera_target="ETHAN",
        speaker_lip_sync_required=True,
    )
    sp_b = SpeakerOwnershipSpec(
        shot_id="sh2",
        shot_type="SINGLE_SPEAKER",
        active_speaker_id="ETHAN",
        visible_character_ids=["ETHAN"],
        dialogue_line_ids=["DL1"],  # Duplicate DL1!
        camera_target="ETHAN",
        speaker_lip_sync_required=True,
    )
    dup_res = validate_consecutive_dialogue_uniqueness([sp_a, sp_b])
    assert dup_res["ok"] is False
    assert len(dup_res["duplicates"]) >= 1

    # D) Active speaker missing from actual video face tracks -> QA FAIL!
    mp4, regions = _make_dual_face_mouth_video(tmp_path / "missing_ethan.mp4", left_mouth_talks=False, right_mouth_talks=False)
    vanessa_only = [r for r in regions if r["character_id"] == "VANESSA"]
    qa_miss = evaluate_lipsync_qa(
        sp_a,
        mp4,
        character_registry=chars,
        dialogue_lines_by_id={"DL1": l1},
        face_regions=vanessa_only,
        asr_entry={"spoken_text": "Bring the documents.", "confidence": 0.92},
    )
    assert qa_miss.status == "FAIL"
    assert qa_miss.missing_active_speaker is True


# ---------------------------------------------------------------------------
# 11. Insufficient Visual Evidence -> REVIEW_REQUIRED + Timecoded Inspection Clip
# ---------------------------------------------------------------------------


def test_08_uncertain_evidence_returns_review_required_and_generates_inspection_clip(tmp_path: Path) -> None:
    chars = _sample_registry()
    line = DialogueLineSpec("DL077", "SC02", "sh77", "ethan", "Almost.", 1)
    spec = SpeakerOwnershipSpec(
        shot_id="sh77",
        shot_type="SINGLE_SPEAKER",
        active_speaker_id="ETHAN",
        visible_character_ids=["ETHAN"],
        dialogue_line_ids=["DL077"],
        camera_target="ETHAN",
        speaker_lip_sync_required=True,
    )
    mp4, _ = _make_dual_face_mouth_video(tmp_path / "uncertain.mp4", left_mouth_talks=True, right_mouth_talks=False, duration_sec=2.0)

    # No face_regions / no ASR -> MUST return REVIEW_REQUIRED (NEVER PASS!) and create timecoded inspection clip
    qa = evaluate_lipsync_qa(
        spec,
        mp4,
        character_registry=chars,
        dialogue_lines_by_id={"DL077": line},
        face_regions=None,
        asr_entry=None,
        inspection_output_dir=tmp_path / "inspect_clips",
    )
    assert qa.status == "REVIEW_REQUIRED"
    assert qa.blocks_approval is True
    assert qa.inspection_clip_path != ""
    assert Path(qa.inspection_clip_path).is_file()
    assert Path(qa.inspection_clip_path).stat().st_size > 1000


# ---------------------------------------------------------------------------
# 12. Provider-Aware Fallback Recovery Without Regenerating Entire Film
# ---------------------------------------------------------------------------


def test_09_single_shot_fallback_recovery_preserves_attempts_and_never_accepts_contamination(tmp_path: Path) -> None:
    chars = _sample_registry()
    line = DialogueLineSpec("DL012", "SC02", "shot_02", "ethan", "I heard everything.", 1)
    defective_spec = SpeakerOwnershipSpec(
        shot_id="shot_02",
        shot_type="SINGLE_SPEAKER",
        active_speaker_id="ETHAN",
        visible_character_ids=["ETHAN", "VANESSA"],
        silent_character_ids=["VANESSA"],
        dialogue_line_ids=["DL012"],
        camera_target="ETHAN",
        speaker_lip_sync_required=True,
        reaction_character="VANESSA",
        framing="medium two-shot",
    )

    reg = ArtifactRegistry(tmp_path / "reg.json")
    # Pre-approve shot_01 (must remain UNTOUCHED during shot_02 recovery!)
    shot1_mp4, _ = _make_dual_face_mouth_video(tmp_path / "shot_01_ok.mp4", left_mouth_talks=True, right_mouth_talks=False, duration_sec=2.0)
    shot1_rec = reg.promote_artifact(
        reg.ingest_and_verify_media(
            production_id="prod_rec",
            artifact_type="video_clip",
            local_path=shot1_mp4,
            shot_id="shot_01",
            expected_duration_frames=48,
        ).artifact_id
    )
    # Register initial failed attempt for shot_02 (must be preserved for traceability!)
    shot2_bad, _ = _make_dual_face_mouth_video(tmp_path / "shot_02_bad.mp4", left_mouth_talks=True, right_mouth_talks=True, duration_sec=2.0)
    bad_rec = reg.ingest_and_verify_media(
        production_id="prod_rec",
        artifact_type="video_clip",
        local_path=shot2_bad,
        shot_id="shot_02",
        expected_duration_frames=48,
    )
    reg.mark_validation_status(bad_rec.artifact_id, "REJECTED", notes="dual_mouth_defect")

    adapter = SyntheticLocalProviderAdapter()
    mgr = SpeakerIsolationRecoveryManager(max_fallback_attempts=3)

    # Scenario 1: Option A fails (still contaminated), Option B succeeds!
    def qa_sim(sub_spec: SpeakerOwnershipSpec, clip_p: Path, strat: str) -> LipSyncQAReport:
        if strat == "OPTION_A_ISOLATE_SPEAKER":
            return LipSyncQAReport(
                shot_id=sub_spec.shot_id,
                status="FAIL",
                blocks_approval=True,
                expected_speaker_id=sub_spec.active_speaker_id,
                visible_face_count=1,
                apparent_speaking_faces=[],
                simultaneous_articulation_detected=False,
                silent_character_speech_motion_detected=False,
                unintended_second_speaker_audio=True,
                missing_active_speaker=False,
                dialogue_verified=False,
                findings=["simulated_option_a_retry_needed"],
            )
        return LipSyncQAReport(
            shot_id=sub_spec.shot_id,
            status="PASS",
            blocks_approval=False,
            expected_speaker_id=sub_spec.active_speaker_id,
            visible_face_count=1,
            apparent_speaking_faces=[],
            simultaneous_articulation_detected=False,
            silent_character_speech_motion_detected=False,
            unintended_second_speaker_audio=False,
            missing_active_speaker=False,
            dialogue_verified=True,
        )

    rec_res = mgr.recover_shot(
        production_id="prod_rec",
        failed_spec=defective_spec,
        expected_duration_frames=48,
        character_registry=chars,
        dialogue_lines_by_id={"DL012": line},
        scene_context={"location": "Chapel"},
        adapter=adapter,
        registry=reg,
        qa_evaluator=qa_sim,
        work_dir=tmp_path / "recovery",
    )
    assert rec_res.recovered is True
    assert rec_res.winning_strategy == "OPTION_B_SILENT_REACTION_AUDIO_OVERLAY"
    assert rec_res.replacement_specs[0].shot_type == "OFFSCREEN_DIALOGUE"
    assert rec_res.replacement_specs[0].use_external_dialogue_track is True
    assert rec_res.prior_attempts_preserved >= 2
    # Shot 01 was NEVER touched or regenerated!
    assert reg.get_approved_for_shot("prod_rec", "shot_01").artifact_id == shot1_rec.artifact_id

    # Scenario 2: All bounded retries keep failing -> MUST return BLOCKED (never silently accept!)
    def qa_always_fail(sub_spec: SpeakerOwnershipSpec, clip_p: Path, strat: str) -> LipSyncQAReport:
        return LipSyncQAReport(
            shot_id=sub_spec.shot_id,
            status="FAIL",
            blocks_approval=True,
            expected_speaker_id=sub_spec.active_speaker_id,
            visible_face_count=2,
            apparent_speaking_faces=["ETHAN", "VANESSA"],
            simultaneous_articulation_detected=True,
            silent_character_speech_motion_detected=True,
            unintended_second_speaker_audio=False,
            missing_active_speaker=False,
            dialogue_verified=True,
            findings=["repeated_contamination"],
        )

    blocked_res = mgr.recover_shot(
        production_id="prod_rec_fail",
        failed_spec=defective_spec,
        expected_duration_frames=48,
        character_registry=chars,
        dialogue_lines_by_id={"DL012": line},
        scene_context={"location": "Chapel"},
        adapter=adapter,
        registry=reg,
        qa_evaluator=qa_always_fail,
        work_dir=tmp_path / "recovery_fail",
    )
    assert blocked_res.recovered is False
    assert blocked_res.final_status == "BLOCKED"


# ---------------------------------------------------------------------------
# 13. Dramaturgy Prompt Delegation, Starlette API & Historical Wedding Gift Audit
# ---------------------------------------------------------------------------


def test_10_dramaturgy_delegation_server_api_and_last_wedding_gift_audit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # 1. Dramaturgy build_flow_veo_clip_prompt delegates to structured 5-section Muse prompt when speaker_ownership set
    prompt_text = build_flow_veo_clip_prompt(
        shot={
            "shot_id": "SC03_SH012",
            "duration_sec": 6,
            "lines": [{"line_id": "DL045", "speaker": "ethan", "text": "I heard everything."}],
            "speaker_ownership": {
                "shot_type": "SINGLE_SPEAKER",
                "active_speaker_id": "ETHAN",
                "visible_character_ids": ["ETHAN"],
                "silent_character_ids": [],
                "dialogue_line_ids": ["DL045"],
                "camera_target": "ETHAN",
                "speaker_lip_sync_required": True,
                "silent_character_mouth_motion": "NONE",
            },
        },
        bible={"characters": [{"id": "ethan", "name": "Ethan Carter"}]},
    )
    assert "ACTIVE SPEAKER: ETHAN ONLY" in prompt_text
    assert "NO DUPLICATE LIP SYNCHRONIZATION." in prompt_text

    # 2. Starlette API endpoints for Speaker Isolation planning & legacy bible audit
    monkeypatch.setenv("FLOW_STUDIO_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("FLOW_STUDIO_OUTPUT_DIR", str(tmp_path / "output"))
    db = DB(tmp_path / "data" / "api.db")
    app = create_app(db=db, film_service=FilmStudioService(db=db, flow=None, hub=EventHub()))
    client = TestClient(app)

    r_plan = client.post(
        "/api/v4/speaker-isolation/plan",
        json={
            "characters": [
                {"character_id": "ethan", "display_name": "Ethan Carter"},
                {"character_id": "vanessa", "display_name": "Vanessa Reed"},
            ],
            "dialogue_lines": [
                {"line_id": "L1", "scene_id": "SC1", "shot_id": "T1", "speaker_id": "ethan", "approved_text": "Tell me the truth.", "order_index": 1},
                {"line_id": "L2", "scene_id": "SC1", "shot_id": "T2", "speaker_id": "vanessa", "approved_text": "I can explain!", "order_index": 2},
            ],
            "scene_context": {"location": "Wedding Chapel", "time_of_day": "DAY"},
        },
    )
    assert r_plan.status_code == 200
    assert r_plan.json()["shot_count"] == 4

    # 3. Read-only audit of actual THE LAST WEDDING GIFT story_bible.json
    bible_path = Path("output/the_last_wedding_gift/story_bible.json")
    if bible_path.is_file():
        contract = import_legacy_story_bible(bible_path)
        rep = audit_legacy_story_bible_speaker_isolation(contract)
        assert rep["total_shots"] == 31
        # 28 of 31 shots in THE LAST WEDDING GIFT had multi-speaker or multi-visible contamination risk!
        assert rep["flagged_count"] == 28
        assert rep["clean_count"] == 3
        r_aud = client.post("/api/v4/speaker-isolation/audit-bible", json={"story_bible": json.loads(bible_path.read_text(encoding="utf-8"))})
        assert r_aud.status_code == 200
        assert r_aud.json()["flagged_count"] == 28
