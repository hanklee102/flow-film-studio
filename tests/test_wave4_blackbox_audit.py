"""Wave 4 — Independent Black-Box Post-Master Audit & Anti-Blind-Approval Test Suite.

100% offline deterministic fixtures (zero paid API calls), covering:
  1. `audit_from_rea_video_breakdown()` passing clean breakdowns and catching all 6 defect classes
     (`EXCESS_INTERNAL_CUTS`, `AUDIO_CUT_BACKGROUND_JUMP`, `SPEAKER_DIARIZATION_EXPLOSION`,
      `BGM_DROPOUT_DETECTED`, `POSTMASTER_DEAD_AIR_EXCESSIVE`, `HIGH_STILL_MOTION_RATIO`).
  2. Read-only regression proof against real `the_365_unsent_messages` artifacts (when present).
  3. Self-contained offline `audit_master_native_blackbox()` + `extract_inspection_artifacts()` on
     synthetic FFmpeg/OpenCV MP4s (clean seamless master vs multi-cut audio-jump BGM-dropout master).
  4. Cryptographic `InspectionProofReceipt` Anti-Blind-Approval enforcement (missing, tampered,
     stale `master_sha256`, modified stem on disk, non-approved verdict, and valid signed proof).
  5. End-to-end `ReleaseManager.evaluate_release(..., require_blackbox_audit=True)` wiring with
     `QA_12_BLACKBOX_POSTMASTER_AUDIT`.
  6. CLI `main.py --blackbox-audit` smoke tests (exit code 0 vs 2 + JSON output & review pack).
"""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import wave

import cv2
import numpy as np
import pytest

import main as studio_cli
from studio.artifact_registry import ArtifactRegistry
from studio.blackbox_audit import (
    BlackBoxAuditThresholds,
    audit_from_rea_video_breakdown,
    audit_master_native_blackbox,
    count_canonical_cast_speakers,
    create_inspection_proof_receipt,
    extract_inspection_artifacts,
    run_blackbox_postmaster_audit,
    verify_inspection_proof_receipt,
)
from studio.edl_engine import ShotMediaTimingInput, build_edl_from_contract
from studio.postprod import _popen_kwargs, assemble_unified_cinema_master, find_ffmpeg
from studio.production_contract import (
    AudioDeliverySpec,
    CharacterSpec,
    DialogueLineSpec,
    ProductionContract,
    QAPolicy,
    ResolutionSpec,
    SceneSpec,
    ShotContractSpec,
    compute_screenplay_hash,
    seconds_to_frames,
)
from studio.release_manager import ReleaseManager


def _make_contract_for_cast(num_shots: int = 2, shot_dur_sec: float = 4.0) -> ProductionContract:
    shot_f = seconds_to_frames(shot_dur_sec)
    lines = [
        DialogueLineSpec("DL01", "SC01", "SC01_SH01", "CLARA_VO", "Three years without a word.", 1, 56),
        DialogueLineSpec("DL02", "SC01", "SC01_SH02", "DANIEL", "Why send them all right now?", 2, 56),
    ][:num_shots]
    shots = [
        ShotContractSpec(
            shot_id=f"SC01_SH{i + 1:02d}",
            shot_num=i + 1,
            scene_id="SC01",
            planned_duration_frames=shot_f,
            character_ids=("CLARA",) if i % 2 == 0 else ("DANIEL",),
            prop_ids=(),
            dialogue_line_ids=(lines[i].line_id,) if i < len(lines) else (),
        )
        for i in range(num_shots)
    ]
    total_f = num_shots * shot_f
    return ProductionContract(
        production_id="wave4_blackbox_test",
        title="Wave 4 Black-Box Test",
        screenplay_hash=compute_screenplay_hash(lines),
        approved_dialogue_manifest=lines,
        target_duration_frames=total_f,
        duration_tolerance_frames=24,
        fps_num=24,
        fps_den=1,
        resolution=ResolutionSpec(320, 180),
        character_registry={
            "CLARA": CharacterSpec("CLARA", "Clara", role="lead"),
            "CLARA_VO": CharacterSpec("CLARA_VO", "Clara VO", role="vo"),
            "DANIEL": CharacterSpec("DANIEL", "Daniel", role="supporting"),
            "DANIEL_VO": CharacterSpec("DANIEL_VO", "Daniel VO", role="vo"),
        },
        scene_registry=[SceneSpec("SC01", 1, "Room", "int_room", total_f)],
        shots=shots,
        audio_delivery_spec=AudioDeliverySpec(
            target_lufs=-16.0,
            lufs_tolerance=2.0,
            max_true_peak_dbtp=-1.0,
            require_soundtrack=True,
        ),
        qa_policy=QAPolicy(enforce_netflix_subtitles=True),
    )


def _write_pcm_wav(path: Path, samples_f32: np.ndarray, sr: int = 16000) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    pcm16 = np.clip(samples_f32 * 32767.0, -32767, 32767).astype(np.int16)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm16.tobytes())
    return path


def _mux_video_and_wav(frames: list[np.ndarray], wav_path: Path, out_mp4: Path, fps: int = 24) -> Path:
    ff = find_ffmpeg()
    tmp_avi = out_mp4.with_suffix(".raw.mp4")
    h, w = frames[0].shape[:2]
    writer = cv2.VideoWriter(str(tmp_avi), cv2.VideoWriter_fourcc(*"mp4v"), float(fps), (w, h))
    try:
        for fr in frames:
            writer.write(fr)
    finally:
        writer.release()

    subprocess.run(
        [
            ff,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(tmp_avi),
            "-i",
            str(wav_path),
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-pix_fmt",
            "yuv420p",
            "-r",
            str(fps),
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
    return out_mp4


def _make_textured_frame(seed: int, base_bgr: tuple[int, int, int], w: int = 320, h: int = 180) -> np.ndarray:
    rng = np.random.default_rng(seed)
    img = np.full((h, w, 3), base_bgr, dtype=np.uint8)
    noise = rng.integers(-10, 11, size=(h, w, 3), dtype=np.int16)
    img = np.clip(img.astype(np.int16) + noise, 0, 255).astype(np.uint8)
    cv2.rectangle(img, (20, 20), (w - 20, h - 20), (240, 240, 240), 2)
    return img


def test_rea_video_breakdown_audit_passes_clean_and_catches_all_six_defects() -> None:
    contract = _make_contract_for_cast(num_shots=39, shot_dur_sec=10.0)
    assert count_canonical_cast_speakers(contract) == 2

    # 1. Clean rea-video breakdown -> PASS
    clean_bd = {
        "schema": "rea_video.breakdown.v1",
        "source": {"path": "CLEAN_MASTER.mp4", "duration": 180.0},
        "summary": {
            "duration": 180.0,
            "shots": 41,
            "production_mix": [{"label": "ai_video", "ratio": 0.92}, {"label": "still_motion", "ratio": 0.08}],
        },
        "shots": [{"id": i} for i in range(41)],
        "per_clip_audio": {"at_cuts_db": 1.9, "within_shots_db": 1.6, "resets_at_cuts": False},
        "speakers": {
            "count": 2,
            "speakers": [
                {"id": "S1", "seconds": 52.0, "minor": False},
                {"id": "S2", "seconds": 41.0, "minor": False},
            ],
        },
        "audio": {
            "duration": 180.0,
            "music": {"present": True, "segments": [[0.5, 179.0]]},
            "voice": {"present": True, "segments": [[5.0, 25.0], [40.0, 75.0], [95.0, 130.0], [150.0, 174.0]]},
        },
    }
    clean_rep = audit_from_rea_video_breakdown(clean_bd, contract=contract)
    assert clean_rep["status"] == "PASS"
    assert clean_rep["ok"] is True
    assert clean_rep["issue_codes"] == []

    # 2. Defective breakdown reproducing every failure of `the_365_unsent_messages`
    bad_bd = {
        "schema": "rea_video.breakdown.v1",
        "source": {"path": "DEFECTIVE_MASTER.mp4", "duration": 390.0},
        "summary": {
            "duration": 390.0,
            "shots": 70,
            "production_mix": [{"label": "ai_video", "ratio": 0.70}, {"label": "still_motion", "ratio": 0.24}],
        },
        "shots": [{"id": i} for i in range(70)],
        "per_clip_audio": {"at_cuts_db": 7.0, "within_shots_db": 4.4, "resets_at_cuts": True},
        "speakers": {
            "count": 6,
            "speakers": [
                {"id": "S1", "seconds": 2.1, "minor": True},
                {"id": "S2", "seconds": 22.4, "minor": False},
                {"id": "S3", "seconds": 40.1, "minor": False},
                {"id": "S4", "seconds": 14.6, "minor": False},
                {"id": "S5", "seconds": 6.5, "minor": False},
                {"id": "S6", "seconds": 3.7, "minor": True},
            ],
        },
        "audio": {
            "duration": 390.0,
            "music": {"present": True, "segments": [[0.0, 162.5], [167.0, 171.5], [187.5, 207.0], [236.5, 388.5]]},
            "voice": {"present": True, "segments": [[21.6, 26.7], [44.0, 95.0], [160.0, 270.0], [383.0, 386.0]]},
        },
    }
    bad_rep = audit_from_rea_video_breakdown(bad_bd, contract=contract)
    assert bad_rep["status"] == "FAIL"
    assert bad_rep["ok"] is False
    for expected_code in (
        "EXCESS_INTERNAL_CUTS",
        "AUDIO_CUT_BACKGROUND_JUMP",
        "SPEAKER_DIARIZATION_EXPLOSION",
        "BGM_DROPOUT_DETECTED",
        "POSTMASTER_DEAD_AIR_EXCESSIVE",
        "HIGH_STILL_MOTION_RATIO",
    ):
        assert expected_code in bad_rep["issue_codes"], f"Missing {expected_code} in {bad_rep['issue_codes']}"


def test_real_the_365_unsent_messages_breakdown_caught_readonly() -> None:
    bd_path = Path(r"d:\rea video\out\the_365_unsent_messages\breakdown.json")
    contract_path = Path(__file__).resolve().parents[1] / "output" / "the_365_unsent_messages" / "production_contract.json"
    if not bd_path.is_file() or not contract_path.is_file():
        pytest.skip("Real the_365_unsent_messages breakdown or contract not available on this machine.")

    contract = ProductionContract.from_dict(json.loads(contract_path.read_text(encoding="utf-8")))
    rep = audit_from_rea_video_breakdown(bd_path, contract=contract)

    assert rep["status"] == "FAIL"
    assert rep["metrics"]["expected_edl_shots"] == 50
    assert rep["metrics"]["detected_cuts"] == 70
    assert rep["metrics"]["expected_cast_speakers"] == 3
    assert rep["metrics"]["diarized_speakers_primary"] >= 4
    assert rep["metrics"]["cut_background_jump_db"] >= 6.5
    assert rep["metrics"]["bgm_dropouts_count"] >= 3
    assert rep["metrics"]["max_voice_gap_sec"] >= 90.0
    assert "EXCESS_INTERNAL_CUTS" in rep["issue_codes"]
    assert "AUDIO_CUT_BACKGROUND_JUMP" in rep["issue_codes"]
    assert "SPEAKER_DIARIZATION_EXPLOSION" in rep["issue_codes"]
    assert "BGM_DROPOUT_DETECTED" in rep["issue_codes"]
    assert "POSTMASTER_DEAD_AIR_EXCESSIVE" in rep["issue_codes"]
    assert "HIGH_STILL_MOTION_RATIO" in rep["issue_codes"]
    # Evidence paths auto-discovered from breakdown directory for Anti-Blind-Approval inspection
    assert Path(rep["evidence_paths"]["vocals_stem_wav"]).is_file()
    assert Path(rep["evidence_paths"]["storyboard_image"]).is_file()


def test_native_offline_blackbox_audit_on_synthetic_mp4s(tmp_path: Path) -> None:
    sr = 16000
    fps = 24

    # 1. Clean 8s master: 2 distinct shots (4s dark blue + 4s warm amber) with steady continuous audio bed
    shot_a = _make_textured_frame(10, (120, 45, 25))
    shot_b = _make_textured_frame(20, (35, 130, 195))
    clean_frames = [shot_a] * (4 * fps) + [shot_b] * (4 * fps)
    t_clean = np.arange(8 * sr, dtype=np.float32) / sr
    clean_audio = (0.14 * np.sin(2.0 * np.pi * 220.0 * t_clean) + 0.04 * np.sin(2.0 * np.pi * 440.0 * t_clean)).astype(np.float32)
    clean_wav = _write_pcm_wav(tmp_path / "clean.wav", clean_audio, sr=sr)
    clean_mp4 = _mux_video_and_wav(clean_frames, clean_wav, tmp_path / "clean_master.mp4", fps=fps)

    clean_rep = audit_master_native_blackbox(clean_mp4, expected_edl_shots=2)
    assert clean_rep["status"] == "PASS", f"Expected PASS, got: {clean_rep}"
    assert clean_rep["metrics"]["detected_cuts"] == 2
    assert clean_rep["metrics"]["cut_background_jump_db"] <= 1.5
    assert clean_rep["metrics"]["bgm_dropouts_count"] == 0

    # Extract inspection pack (real WAV + real keyframe PNG strip)
    pack = extract_inspection_artifacts(clean_mp4, tmp_path / "review_pack", num_keyframes=4)
    assert Path(pack["audio_wav"]).is_file() and Path(pack["audio_wav"]).stat().st_size > 1000
    strip_bytes = Path(pack["keyframe_strip_png"]).read_bytes()
    strip_img = cv2.imdecode(np.frombuffer(strip_bytes, np.uint8), cv2.IMREAD_COLOR)
    assert strip_img is not None and strip_img.shape[0] >= 180 and strip_img.shape[1] >= 640

    # 2. Defective 12s master expecting 2 EDL shots, but containing:
    #    - 7 abrupt visual cuts (1 every ~1.5s -> excess cuts!)
    #    - +14 dB loudness jump across cut boundaries
    #    - 3.8s interior BGM/audio dropout (silence between t=4.2s and t=8.0s)
    palette = [
        (20, 20, 210),
        (210, 220, 20),
        (25, 200, 30),
        (200, 25, 200),
        (220, 140, 20),
        (20, 220, 220),
        (190, 60, 40),
        (40, 40, 220),
    ]
    bad_frames: list[np.ndarray] = []
    for i, col in enumerate(palette):
        fr = _make_textured_frame(100 + i, col)
        bad_frames.extend([fr] * int(1.5 * fps))  # 8 * 1.5s = 12s

    t_bad = np.arange(12 * sr, dtype=np.float32) / sr
    bad_audio = np.zeros_like(t_bad)
    for i in range(8):
        s0, s1 = int(i * 1.5 * sr), int((i + 1) * 1.5 * sr)
        amp = 0.04 if i % 2 == 0 else 0.30  # ~17.5 dB jump across every cut!
        bad_audio[s0:s1] = amp * np.sin(2.0 * np.pi * 260.0 * t_bad[s0:s1])
    # Carve a 3.8s interior BGM dropout (t=4.2s .. 8.0s)
    bad_audio[int(4.2 * sr) : int(8.0 * sr)] = 0.0
    bad_wav = _write_pcm_wav(tmp_path / "bad.wav", bad_audio, sr=sr)
    bad_mp4 = _mux_video_and_wav(bad_frames, bad_wav, tmp_path / "bad_master.mp4", fps=fps)

    bad_rep = audit_master_native_blackbox(
        bad_mp4,
        expected_edl_shots=2,
        thresholds=BlackBoxAuditThresholds(edge_margin_sec=1.5, min_bgm_dropout_sec=3.0),
    )
    assert bad_rep["status"] == "FAIL"
    assert "EXCESS_INTERNAL_CUTS" in bad_rep["issue_codes"]
    assert "AUDIO_CUT_BACKGROUND_JUMP" in bad_rep["issue_codes"]
    assert "BGM_DROPOUT_DETECTED" in bad_rep["issue_codes"]


def test_inspection_proof_receipt_anti_blind_approval_and_tamper_detection(tmp_path: Path) -> None:
    master = tmp_path / "master.mp4"
    master.write_bytes(b"FAKE_MASTER_V1_BYTES" * 200)
    vocals = tmp_path / "vocals.wav"
    vocals.write_bytes(b"RIFF0000WAVE" * 50)
    strip = tmp_path / "storyboard.png"
    ok, buf = cv2.imencode(".png", _make_textured_frame(1, (40, 80, 120)))
    assert ok
    strip.write_bytes(buf.tobytes())

    # 1. Missing receipt -> BLIND_APPROVAL_BLOCKED
    miss = verify_inspection_proof_receipt(None)
    assert miss["ok"] is False
    assert "BLIND_APPROVAL_BLOCKED" in miss["issue_codes"]
    assert "INSPECTION_RECEIPT_MISSING" in miss["issue_codes"]

    # 2. Signed receipt passes live verification
    receipt = create_inspection_proof_receipt(
        production_id="wave4_proof",
        master_path=master,
        inspected_by="agent:antigravity",
        audio_inspections=[{"path": str(vocals), "notes": "Listened to vocals.wav: clear US accent, zero cut jumps."}],
        visual_inspections=[{"path": str(strip), "notes": "Checked keyframe strip: wardrobe & raccord consistent."}],
        verdict="APPROVED",
        summary_notes="Verified audio stem and keyframe strip directly.",
        out_path=tmp_path / "blackbox_inspection_receipt.json",
    )
    ok_res = verify_inspection_proof_receipt(
        tmp_path / "blackbox_inspection_receipt.json",
        expected_master_sha256=receipt.master_sha256,
    )
    assert ok_res["ok"] is True
    assert ok_res["status"] == "PASS"

    # 3. Tampered notes without re-signing -> INSPECTION_RECEIPT_TAMPERED
    tampered = receipt.to_dict()
    tampered["summary_notes"] = "FORGED AFTER SIGNING"
    t_res = verify_inspection_proof_receipt(tampered, expected_master_sha256=receipt.master_sha256)
    assert t_res["ok"] is False
    assert "INSPECTION_RECEIPT_TAMPERED" in t_res["issue_codes"]

    # 4. Stale receipt against a re-rendered master hash -> INSPECTION_STALE_MASTER_HASH
    stale_res = verify_inspection_proof_receipt(receipt, expected_master_sha256="0" * 64)
    assert stale_res["ok"] is False
    assert "INSPECTION_STALE_MASTER_HASH" in stale_res["issue_codes"]

    # 5. Non-approved verdict -> INSPECTION_VERDICT_NOT_APPROVED
    rev_receipt = create_inspection_proof_receipt(
        production_id="wave4_proof",
        master_path=master,
        inspected_by="director",
        audio_inspections=[{"path": str(vocals), "notes": "Slight vocal drift at 00:45."}],
        visual_inspections=[{"path": str(strip), "notes": "Jacket mismatch on SH04."}],
        verdict="REVISION_REQUIRED",
    )
    rev_res = verify_inspection_proof_receipt(rev_receipt, expected_master_sha256=rev_receipt.master_sha256)
    assert rev_res["ok"] is False
    assert "INSPECTION_VERDICT_NOT_APPROVED" in rev_res["issue_codes"]

    # 6. Audio stem modified after inspection -> MISSING_AUDIO_STEM_INSPECTION
    vocals.write_bytes(b"DIFFERENT_WAV_BYTES" * 50)
    mod_res = verify_inspection_proof_receipt(receipt, expected_master_sha256=receipt.master_sha256)
    assert mod_res["ok"] is False
    assert "MISSING_AUDIO_STEM_INSPECTION" in mod_res["issue_codes"]


def test_release_manager_qa12_blocks_blind_approval_and_approves_with_valid_proof(tmp_path: Path) -> None:
    contract = _make_contract_for_cast(num_shots=2, shot_dur_sec=4.0)
    reg = ArtifactRegistry(tmp_path / "reg.json")
    sr = 16000
    fps = 24

    # Build 2 clean source clips with steady warm tone so unified cinema master passes QA_01..QA_11
    t = np.arange(4 * sr, dtype=np.float32) / sr
    tone = (0.14 * np.sin(2.0 * np.pi * 240.0 * t)).astype(np.float32)
    wav_a = _write_pcm_wav(tmp_path / "a.wav", tone, sr=sr)
    wav_b = _write_pcm_wav(tmp_path / "b.wav", tone, sr=sr)
    c1 = _mux_video_and_wav([_make_textured_frame(11, (110, 45, 30))] * (4 * fps), wav_a, tmp_path / "s1.mp4", fps=fps)
    c2 = _mux_video_and_wav([_make_textured_frame(22, (35, 125, 185))] * (4 * fps), wav_b, tmp_path / "s2.mp4", fps=fps)

    r1 = reg.promote_artifact(
        reg.ingest_and_verify_media(
            production_id=contract.production_id, artifact_type="video_clip", local_path=c1, shot_id="SC01_SH01", scene_id="SC01"
        ).artifact_id
    )
    r2 = reg.promote_artifact(
        reg.ingest_and_verify_media(
            production_id=contract.production_id, artifact_type="video_clip", local_path=c2, shot_id="SC01_SH02", scene_id="SC01"
        ).artifact_id
    )
    edl = build_edl_from_contract(
        contract,
        {
            "SC01_SH01": ShotMediaTimingInput("SC01_SH01", r1, speech_start_frame=12, speech_end_frame=68),
            "SC01_SH02": ShotMediaTimingInput("SC01_SH02", r2, speech_start_frame=12, speech_end_frame=68),
        },
        music_path="bgm_ok.wav",
    )
    master = tmp_path / "master.mp4"
    srt = tmp_path / "master.srt"
    assemble_unified_cinema_master(
        edl,
        contract,
        master,
        srt_path=srt,
    )

    asr = {
        "SC01_SH01": {"spoken_text": "Three years without a word.", "confidence": 0.96},
        "SC01_SH02": {"spoken_text": "Why send them all right now?", "confidence": 0.96},
    }
    vis = {"SC01_SH01": 0.92, "SC01_SH02": 0.91}
    rm = ReleaseManager()

    # Run native black-box audit + extract inspection artifacts
    bb_report = run_blackbox_postmaster_audit(
        master,
        contract=contract,
        edl=edl,
        out_dir=tmp_path / "audit",
        extract_review_pack=True,
    )
    assert bb_report["status"] == "PASS", f"Clean unified master failed blackbox audit: {bb_report}"

    # Case A: require_blackbox_audit=True with NO report -> BLOCKED (QA_12 UNKNOWN)
    dec_missing = rm.evaluate_release(
        contract=contract,
        registry=reg,
        edl=edl,
        master_path=master,
        srt_path=srt,
        asr_by_shot=asr,
        visual_scores=vis,
        soundtrack_present=True,
        require_blackbox_audit=True,
    )
    assert dec_missing.approved is False
    assert dec_missing.qa_report.gates["QA_12_BLACKBOX_POSTMASTER_AUDIT"].status == "UNKNOWN"

    # Case B: clean blackbox report WITHOUT InspectionProofReceipt -> FAILED (BLIND_APPROVAL_BLOCKED!)
    dec_blind = rm.evaluate_release(
        contract=contract,
        registry=reg,
        edl=edl,
        master_path=master,
        srt_path=srt,
        asr_by_shot=asr,
        visual_scores=vis,
        soundtrack_present=True,
        blackbox_audit_report=bb_report,
        inspection_receipt=None,
        require_blackbox_audit=True,
        require_inspection_proof=True,
    )
    assert dec_blind.approved is False
    assert dec_blind.release_status == "FAILED"
    assert dec_blind.qa_report.gates["QA_12_BLACKBOX_POSTMASTER_AUDIT"].status == "FAIL"
    assert "BLIND_APPROVAL_BLOCKED" in dec_blind.qa_report.gates["QA_12_BLACKBOX_POSTMASTER_AUDIT"].measured_metrics["issue_codes"]

    # Case C: clean blackbox report + signed InspectionProofReceipt bound to master_sha256 -> RELEASE_APPROVED!
    receipt = create_inspection_proof_receipt(
        production_id=contract.production_id,
        master_path=master,
        inspected_by="director_han",
        audio_inspections=[{"path": bb_report["evidence_paths"]["audio_wav"], "notes": "Audio smooth across cut."}],
        visual_inspections=[{"path": bb_report["evidence_paths"]["keyframe_strip_png"], "notes": "Visuals crisp and clean."}],
        verdict="APPROVED",
    )
    dec_ok = rm.evaluate_release(
        contract=contract,
        registry=reg,
        edl=edl,
        master_path=master,
        srt_path=srt,
        asr_by_shot=asr,
        visual_scores=vis,
        soundtrack_present=True,
        blackbox_audit_report=bb_report,
        inspection_receipt=receipt,
        require_blackbox_audit=True,
        require_inspection_proof=True,
    )
    assert dec_ok.approved is True, f"Expected RELEASE_APPROVED, blocked by: {dec_ok.blocking_reasons}"
    assert dec_ok.release_status == "RELEASE_APPROVED"
    assert dec_ok.release_checks["blackbox_postmaster_verified"] is True
    assert dec_ok.qa_report.gates["QA_12_BLACKBOX_POSTMASTER_AUDIT"].status == "PASS"

    # Case D: failing blackbox report CANNOT be approved even with signed receipt!
    bad_bb = dict(bb_report, ok=False, status="FAIL", issue_codes=["AUDIO_CUT_BACKGROUND_JUMP"], issues=["jump 7dB"])
    dec_bad_bb = rm.evaluate_release(
        contract=contract,
        registry=reg,
        edl=edl,
        master_path=master,
        srt_path=srt,
        asr_by_shot=asr,
        visual_scores=vis,
        soundtrack_present=True,
        blackbox_audit_report=bad_bb,
        inspection_receipt=receipt,
        require_blackbox_audit=True,
    )
    assert dec_bad_bb.approved is False
    assert dec_bad_bb.release_status == "FAILED"


def test_cli_blackbox_audit_entrypoint(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    sr = 16000
    fps = 24
    contract = _make_contract_for_cast(num_shots=2, shot_dur_sec=4.0)
    contract_json = tmp_path / "contract.json"
    contract_json.write_text(json.dumps(contract.to_dict(), indent=2), encoding="utf-8")

    t = np.arange(8 * sr, dtype=np.float32) / sr
    tone = (0.14 * np.sin(2.0 * np.pi * 220.0 * t)).astype(np.float32)
    wav = _write_pcm_wav(tmp_path / "cli.wav", tone, sr=sr)
    frames = [_make_textured_frame(1, (120, 40, 20))] * (4 * fps) + [_make_textured_frame(2, (30, 140, 200))] * (4 * fps)
    mp4 = _mux_video_and_wav(frames, wav, tmp_path / "cli_master.mp4", fps=fps)

    out_dir = tmp_path / "cli_audit"
    rc = studio_cli.main(
        [
            "--blackbox-audit",
            str(mp4),
            "--contract",
            str(contract_json),
            "--extract-review-pack",
            "--out-dir",
            str(out_dir),
        ]
    )
    captured = json.loads(capsys.readouterr().out)
    assert rc == 0
    assert captured["status"] == "PASS"
    assert (out_dir / "blackbox_audit_report.json").is_file()

    # Now sign receipt & verify via CLI --inspection-receipt
    receipt_path = out_dir / "blackbox_inspection_receipt.json"
    create_inspection_proof_receipt(
        production_id=contract.production_id,
        master_path=mp4,
        inspected_by="agent:cli_test",
        audio_inspections=[{"path": captured["evidence_paths"]["audio_wav"], "notes": "Clean steady tone."}],
        visual_inspections=[{"path": captured["evidence_paths"]["keyframe_strip_png"], "notes": "2 clean shots."}],
        verdict="APPROVED",
        out_path=receipt_path,
    )
    rc2 = studio_cli.main(
        [
            "--blackbox-audit",
            str(mp4),
            "--contract",
            str(contract_json),
            "--inspection-receipt",
            str(receipt_path),
        ]
    )
    captured2 = json.loads(capsys.readouterr().out)
    assert rc2 == 0
    assert captured2["inspection_proof"]["ok"] is True

    # Tamper receipt on disk -> CLI returns exit code 2 (BLIND_APPROVAL_BLOCKED)
    raw_rec = json.loads(receipt_path.read_text(encoding="utf-8"))
    raw_rec["verdict"] = "REJECTED"
    receipt_path.write_text(json.dumps(raw_rec), encoding="utf-8")
    rc3 = studio_cli.main(
        [
            "--blackbox-audit",
            str(mp4),
            "--contract",
            str(contract_json),
            "--inspection-receipt",
            str(receipt_path),
        ]
    )
    captured3 = json.loads(capsys.readouterr().out)
    assert rc3 == 2
    assert "INSPECTION_RECEIPT_TAMPERED" in captured3["issue_codes"]
