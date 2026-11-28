"""Wave 3 Hardening Regression Suite — Full-Clip Atomic QC, Voice Consistency & Adaptive Rhythm.

100% offline, deterministic OpenCV / NumPy / FFmpeg fixtures (zero paid API calls).
Covers:
  - Strobe flicker & unintended internal scene cuts (`detect_freeze_and_jumpcuts`)
  - 5-point multi-frame visual drift detection (`compute_multiframe_visual_continuity`)
  - Combined per-clip atomic QC (`evaluate_atomic_clip_qc`)
  - Cross-clip cast voiceprint & F0 pitch audit merging `CHAR` + `CHAR_VO` (`audit_cast_voice_consistency`)
  - Dramaturgy dead-air, shot-slack & ending VO/card duplication audit (`audit_pacing_and_dead_air`)
  - Adaptive rhythm EDL trimming & Target Runtime Band (`plan_adaptive_rhythm_trimming`, `build_edl_from_contract`)
  - Hard release blocking via `QA_06G_CAST_VOICE_CONSISTENCY` & `QA_06H_ATOMIC_CLIP_INTEGRITY`.
"""

from __future__ import annotations

from pathlib import Path
import subprocess
import wave

import cv2
import numpy as np
import pytest

from studio.artifact_registry import ArtifactRecord, ArtifactRegistry
from studio.dialogue_timing import audit_pacing_and_dead_air
from studio.edl_engine import (
    PauseSpan,
    ShotMediaTimingInput,
    build_edl_from_contract,
    plan_adaptive_rhythm_trimming,
)
from studio.hollywood_qa import (
    audit_cast_voice_consistency,
    compute_multiframe_visual_continuity,
    detect_freeze_and_jumpcuts,
    evaluate_atomic_clip_qc,
)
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
from studio.qa_engine import CentralQAEngine
from studio.release_manager import ReleaseManager


def _write_bgr_video(
    out_mp4: Path,
    frames: list[np.ndarray],
    *,
    fps: int = 24,
) -> Path:
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    h, w = frames[0].shape[:2]
    raw_avi = out_mp4.with_suffix(".tmp.mp4")
    writer = cv2.VideoWriter(str(raw_avi), cv2.VideoWriter_fourcc(*"mp4v"), float(fps), (w, h))
    try:
        for fr in frames:
            writer.write(fr)
    finally:
        writer.release()

    # Re-encode cleanly to H.264 + silent audio track so FFmpeg/OpenCV behave identically to production clips
    ff = find_ffmpeg()
    dur_s = len(frames) / float(fps)
    subprocess.run(
        [
            ff,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(raw_avi),
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=220:sample_rate=48000:duration={dur_s:.4f}",
            "-af",
            "volume=0.05,aformat=sample_rates=48000:channel_layouts=stereo",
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
    raw_avi.unlink(missing_ok=True)
    return out_mp4


def _write_png(path: Path, img: np.ndarray) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    ok, buf = cv2.imencode(".png", img)
    assert ok
    path.write_bytes(buf.tobytes())
    return path


def _write_harmonic_voice_wav(
    path: Path,
    *,
    f0_hz: float,
    formant_weights: tuple[float, ...],
    duration_sec: float = 2.0,
    sr: int = 16000,
) -> Path:
    t = np.linspace(0.0, duration_sec, int(sr * duration_sec), endpoint=False, dtype=np.float64)
    # Modulate amplitude like speech syllables (3 Hz syllabic envelope)
    env = 0.55 + 0.45 * np.sin(2.0 * np.pi * 3.0 * t)
    sig = np.zeros_like(t)
    for k, w in enumerate(formant_weights, start=1):
        sig += float(w) * np.sin(2.0 * np.pi * (f0_hz * k) * t)
    sig = sig * env
    sig = sig / max(float(np.max(np.abs(sig))), 1e-9) * 0.45
    pcm = (sig * 32767.0).astype("<i2")
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())
    return path


def _smooth_scene_frame(idx: int, *, w: int = 320, h: int = 180, tint: tuple[int, int, int] = (40, 70, 95)) -> np.ndarray:
    img = np.full((h, w, 3), tint, dtype=np.uint8)
    # Smoothly gliding architectural columns + moving subject for natural camera motion
    shift = (idx * 3) % 60
    for x in range(-60 + shift, w + 60, 48):
        cv2.rectangle(img, (x, 0), (x + 16, h), (tint[0] + 25, tint[1] + 25, tint[2] + 25), -1)
    cx = 100 + int(idx * 1.4) % 120
    cv2.circle(img, (cx, h // 2), 34, (170, 195, 220), -1)
    cv2.circle(img, (cx - 10, h // 2 - 6), 4, (30, 35, 45), -1)
    cv2.circle(img, (cx + 10, h // 2 - 6), 4, (30, 35, 45), -1)
    return img


# ---------------------------------------------------------------------------
# 1. Strobe Flicker & Unintended Internal Cuts
# ---------------------------------------------------------------------------


def test_detect_strobe_flicker_and_unintended_internal_cuts(tmp_path: Path) -> None:
    # A. Clean smooth camera glide -> PASS
    clean_frames = [_smooth_scene_frame(i) for i in range(60)]
    clean_mp4 = _write_bgr_video(tmp_path / "clean.mp4", clean_frames)
    rep_clean = detect_freeze_and_jumpcuts(clean_mp4)
    assert rep_clean["ok"] is True, rep_clean["issues"]
    assert rep_clean["strobe_flicker_detected"] is False
    assert rep_clean["unintended_internal_cuts_detected"] is False
    assert rep_clean["internal_cut_count"] == 0

    # B. Strobe flicker clip (simulating SC05 train window harsh alternating sun/shadow strobe)
    strobe_frames: list[np.ndarray] = []
    for i in range(60):
        base = _smooth_scene_frame(i).astype(np.int16)
        delta = 48 if (i % 4 < 2) else -38
        strobe_frames.append(np.clip(base + delta, 0, 255).astype(np.uint8))
    strobe_mp4 = _write_bgr_video(tmp_path / "strobe_sc05.mp4", strobe_frames)
    rep_strobe = detect_freeze_and_jumpcuts(strobe_mp4)
    assert rep_strobe["ok"] is False
    assert rep_strobe["strobe_flicker_detected"] is True
    assert "STROBE_FLICKER_DETECTED" in rep_strobe["issue_codes"]
    assert rep_strobe["luma_oscillation_count"] >= 6

    # C. Unintended internal scene cut inside single clip (2 distinct shots spliced inside 1 raw clip)
    cut_frames = [_smooth_scene_frame(i, tint=(25, 40, 65)) for i in range(30)] + [
        _smooth_scene_frame(i, tint=(30, 170, 210)) for i in range(30)
    ]
    cut_mp4 = _write_bgr_video(tmp_path / "internal_cut.mp4", cut_frames)
    rep_cut = detect_freeze_and_jumpcuts(cut_mp4)
    assert rep_cut["ok"] is False
    assert rep_cut["unintended_internal_cuts_detected"] is True
    assert rep_cut["internal_cut_count"] >= 1
    assert "UNINTENDED_INTERNAL_CUTS" in rep_cut["issue_codes"]


# ---------------------------------------------------------------------------
# 2. 5-Point Multi-Frame Visual Drift & Combined Atomic Clip QC
# ---------------------------------------------------------------------------


def test_multiframe_5point_visual_continuity_and_atomic_clip_qc(tmp_path: Path) -> None:
    def _steady_portrait(idx: int, *, tint: tuple[int, int, int] = (35, 50, 70)) -> np.ndarray:
        img = np.full((180, 320, 3), tint, dtype=np.uint8)
        for x in range(20, 320, 48):
            cv2.rectangle(img, (x, 0), (x + 14, 180), (tint[0] + 22, tint[1] + 22, tint[2] + 22), -1)
        dx = int(round(3.0 * np.sin(idx * 0.25)))
        cv2.circle(img, (160 + dx, 90), 34, (170, 195, 220), -1)
        cv2.circle(img, (150 + dx, 84), 4, (30, 35, 45), -1)
        cv2.circle(img, (170 + dx, 84), 4, (30, 35, 45), -1)
        return img

    ref_png = _write_png(tmp_path / "ref_clara.png", _steady_portrait(0))

    # Consistent clip across all 5 points (subtle natural breathing sway, zero identity drift)
    good_frames = [_steady_portrait(i) for i in range(60)]
    good_mp4 = _write_bgr_video(tmp_path / "good_clip.mp4", good_frames)
    mf_good = compute_multiframe_visual_continuity(good_mp4, [ref_png], backend="opencv_fallback")
    assert len(mf_good["frame_scores"]) == 5
    assert mf_good["ok"] is True, mf_good
    assert mf_good["mid_or_tail_drift_detected"] is False

    # Tail-hallucination clip (matches ref at start, flips to totally different bright yellow wallpaper at tail!)
    bad_tail_frames = [_steady_portrait(i) for i in range(42)]
    rng = np.random.default_rng(77)
    for _ in range(18):
        alt = np.full((180, 320, 3), (30, 215, 245), dtype=np.uint8)
        cv2.rectangle(alt, (10, 10), (310, 90), (20, 90, 230), -1)
        alt = np.clip(alt.astype(np.int16) + rng.integers(-8, 9, size=alt.shape), 0, 255).astype(np.uint8)
        bad_tail_frames.append(alt)
    bad_tail_mp4 = _write_bgr_video(tmp_path / "bad_tail_sc07.mp4", bad_tail_frames)

    mf_bad = compute_multiframe_visual_continuity(bad_tail_mp4, [ref_png], backend="opencv_fallback")
    assert mf_bad["ok"] is False
    assert mf_bad["mid_or_tail_drift_detected"] is True
    assert mf_bad["start_score"] > mf_bad["end_score"]
    assert "MID_OR_TAIL_VISUAL_DRIFT" in mf_bad["issue_codes"]

    # Combined evaluate_atomic_clip_qc reports FAIL on bad_tail_mp4 and PASS on good_mp4
    atom_good = evaluate_atomic_clip_qc(
        "SC01_SH01", good_mp4, reference_paths=[ref_png], check_motion=False, max_freeze_frame_ratio=0.98, backend="opencv_fallback"
    )
    assert atom_good["status"] == "PASS", atom_good["issues"]
    atom_bad = evaluate_atomic_clip_qc("SC07_SH05", bad_tail_mp4, reference_paths=[ref_png], check_motion=False, backend="opencv_fallback")
    assert atom_bad["status"] == "FAIL"
    assert "MID_OR_TAIL_VISUAL_DRIFT" in atom_bad["issue_codes"]


# ---------------------------------------------------------------------------
# 3. Cross-Clip Cast Voice Consistency (Merging CLARA + CLARA_VO)
# ---------------------------------------------------------------------------


def test_audit_cast_voice_consistency_catches_vo_vs_onscreen_mismatch(tmp_path: Path) -> None:
    # Clara VO (190 Hz warm low-harmonic voice)
    clara_vo_1 = _write_harmonic_voice_wav(tmp_path / "clara_vo_1.wav", f0_hz=190.0, formant_weights=(1.0, 0.7, 0.4, 0.15, 0.05))
    clara_vo_2 = _write_harmonic_voice_wav(tmp_path / "clara_vo_2.wav", f0_hz=194.0, formant_weights=(1.0, 0.68, 0.42, 0.14, 0.06))
    # Clara SC04 mismatched voice (higher 245 Hz pitch + bright high-formant timbre)
    clara_sc04_bad = _write_harmonic_voice_wav(
        tmp_path / "clara_sc04_british.wav",
        f0_hz=245.0,
        formant_weights=(0.15, 0.25, 0.9, 1.0, 0.85, 0.7, 0.6),
    )

    # 1. Consistent VO + VO -> PASS
    rep_ok = audit_cast_voice_consistency({"CLARA_VO": [clara_vo_1], "CLARA": [clara_vo_2]})
    assert rep_ok["ok"] is True
    assert rep_ok["status"] == "PASS"
    assert rep_ok["speakers_audited"] == ["CLARA"]

    # 2. CLARA_VO vs mismatched CLARA on-screen -> auto-merged under "CLARA" & FAILS!
    rep_bad = audit_cast_voice_consistency({"CLARA_VO": [clara_vo_1], "CLARA": [clara_sc04_bad]})
    assert rep_bad["ok"] is False
    assert rep_bad["status"] == "FAIL"
    assert "VOICE_PITCH_DRIFT" in rep_bad["issue_codes"]
    assert "VOICE_TIMBRE_MISMATCH" in rep_bad["issue_codes"]


# ---------------------------------------------------------------------------
# 4. Pacing / Dead-Air Audit & Adaptive Rhythm EDL Trimming
# ---------------------------------------------------------------------------


def test_audit_pacing_and_dead_air_and_adaptive_edl_trimming(tmp_path: Path) -> None:
    # Build a bloated contract reproducing `the_365_unsent_messages` pacing issues:
    # - 2 dialogue shots at 10s each with only ~2.5s of speech (7.5s unprotected slack!)
    # - 7 consecutive silent shots totaling 56s (> 45s dead-air limit)
    # - Final closing line duplicating end title card text
    chars = {"CLARA": CharacterSpec("CLARA", "Clara Vance", role="lead")}
    lines = [
        DialogueLineSpec("DL01", "SC01", "SH01", "CLARA", "Three years without a word.", 1, 48),
        DialogueLineSpec(
            "DL02",
            "SC02",
            "SH09",
            "CLARA",
            "Not every love that arrives late needs an answer. Sometimes silence is kindness.",
            2,
            100,
        ),
    ]
    shots = [
        ShotContractSpec("SH01", 1, "SC01", 240, ("CLARA",), (), ("DL01",)),
        *[ShotContractSpec(f"SH0{i}", i, "SC02", 192, ("CLARA",), (), ()) for i in range(2, 9)],
        ShotContractSpec("SH09", 9, "SC02", 240, ("CLARA",), (), ("DL02",)),
    ]
    contract = ProductionContract(
        production_id="pacing_test",
        title="Pacing Test",
        screenplay_hash=compute_screenplay_hash(lines),
        approved_dialogue_manifest=lines,
        target_duration_frames=sum(s.planned_duration_frames for s in shots),
        fps_num=24,
        fps_den=1,
        character_registry=chars,
        scene_registry=[SceneSpec("SC01", 1, "S1", "loc1", 240), SceneSpec("SC02", 2, "S2", "loc2", 1584)],
        shots=shots,
    )

    pacing = audit_pacing_and_dead_air(
        contract,
        end_title_card_text="NOT EVERY LATE LOVE NEEDS AN ANSWER.",
        max_silent_stretch_sec=45.0,
        min_dialogue_ratio=0.20,
        max_unprotected_slack_sec=3.0,
    )
    assert pacing.status == "REVIEW_REQUIRED"
    assert "EXCESSIVE_SILENT_STRETCH" in pacing.issue_codes
    assert pacing.max_silent_stretch_sec >= 55.0
    assert "LOW_DIALOGUE_DENSITY" in pacing.issue_codes
    assert "EXCESSIVE_SHOT_SLACK" in pacing.issue_codes
    assert pacing.ending_duplication_detected is True
    assert "ENDING_VO_TITLE_DUPLICATION" in pacing.issue_codes

    # Adaptive rhythm EDL trimming cuts bloated 10s dialogue clip down to tight cushion while preserving DRAMATIC_PAUSE!
    dummy = tmp_path / "dummy.mp4"
    dummy.write_bytes(b"0")
    art = ArtifactRecord("a1", "video_clip", str(dummy), "h1", 1, validation_status="APPROVED", actual_duration_frames=240)

    # Shot 1: speech [24, 96] + (lead=3, tail=4) -> protected [21, 100] + cushions (10, 14) -> [11, 114] = 103f (saves 137f!)
    si_trim = ShotMediaTimingInput("SH01", art, speech_start_frame=24, speech_end_frame=96)
    in_f, out_f, trimmed_f = plan_adaptive_rhythm_trimming(240, si_trim, contract, head_cushion_frames=10, tail_cushion_frames=14)
    assert in_f == 11 and out_f == 114 and trimmed_f == 137

    # Shot 9: speech at [10, 100] PLUS protected DRAMATIC_PAUSE [100, 170] -> pause preserved!
    si_pause = ShotMediaTimingInput(
        "SH09",
        art,
        speech_start_frame=10,
        speech_end_frame=100,
        pauses=[PauseSpan(100, 170, "DRAMATIC_PAUSE", "emotional_hold")],
    )
    in_p, out_p, trimmed_p = plan_adaptive_rhythm_trimming(240, si_pause, contract, head_cushion_frames=10, tail_cushion_frames=14)
    assert in_p == 0 and out_p == 184 and trimmed_p == 56  # Dramatic pause [100..170] is 100% preserved!

    # Build EDL using adaptive_rhythm_trim=True + Target Runtime Band
    small_lines = [
        DialogueLineSpec("DL01", "SC01", "SH01", "CLARA", "Three years without a word.", 1, 72),
        DialogueLineSpec("DL02", "SC01", "SH02", "CLARA", "Why send them all right now?", 2, 72),
    ]
    small_contract = ProductionContract(
        production_id="adapt_edl",
        title="Adaptive EDL",
        screenplay_hash=compute_screenplay_hash(small_lines),
        approved_dialogue_manifest=small_lines,
        target_duration_frames=480,  # 20s raw
        fps_num=24,
        fps_den=1,
        character_registry=chars,
        scene_registry=[SceneSpec("SC01", 1, "S1", "loc1", 480)],
        shots=[
            ShotContractSpec("SH01", 1, "SC01", 240, ("CLARA",), (), ("DL01",)),
            ShotContractSpec("SH02", 2, "SC01", 240, ("CLARA",), (), ("DL02",)),
        ],
    )
    edl = build_edl_from_contract(
        small_contract,
        {
            "SH01": ShotMediaTimingInput("SH01", art, speech_start_frame=24, speech_end_frame=96),
            "SH02": ShotMediaTimingInput(
                "SH02",
                art,
                speech_start_frame=10,
                speech_end_frame=100,
                pauses=[PauseSpan(100, 170, "DRAMATIC_PAUSE", "closing_breath")],
            ),
        },
        adaptive_rhythm_trim=True,
        head_cushion_frames=10,
        tail_cushion_frames=14,
        target_duration_range_frames=(240, 320),  # 10.0s .. 13.3s runtime band
    )
    assert edl.total_duration_frames == 287  # 103f + 184f = 11.96s (trimmed 193f / 8.04s dead padding!)
    assert edl.feasibility is not None
    assert edl.feasibility.status == "PASS"
    assert edl.feasibility.technical_padding_trimmed_frames == 193
    assert edl.feasibility.protected_pause_frames_preserved == 70


# ---------------------------------------------------------------------------
# 5. ReleaseManager Blocking via QA_06G & QA_06H
# ---------------------------------------------------------------------------


def test_release_manager_blocks_qa06g_voice_drift_and_qa06h_atomic_clip_fail(tmp_path: Path) -> None:
    lines = [DialogueLineSpec("DL01", "SC01", "SH01", "CLARA", "Three years without a word.", 1, 60)]
    contract = ProductionContract(
        production_id="qa06gh_test",
        title="QA06GH",
        screenplay_hash=compute_screenplay_hash(lines),
        approved_dialogue_manifest=lines,
        target_duration_frames=120,
        fps_num=24,
        fps_den=1,
        resolution=ResolutionSpec(320, 180, "16:9"),
        audio_delivery_spec=AudioDeliverySpec(require_soundtrack=True),
        character_registry={"CLARA": CharacterSpec("CLARA", "Clara", role="lead")},
        scene_registry=[SceneSpec("SC01", 1, "S1", "loc1", 120)],
        shots=[ShotContractSpec("SH01", 1, "SC01", 120, ("CLARA",), (), ("DL01",))],
        qa_policy=QAPolicy(duration_tolerance_frames=6),
    )
    reg = ArtifactRegistry(tmp_path / "reg.json")
    clip_p = _write_bgr_video(tmp_path / "sh01.mp4", [_smooth_scene_frame(i) for i in range(120)])
    rec = reg.ingest_and_verify_media(
        production_id=contract.production_id,
        artifact_type="video_clip",
        local_path=clip_p,
        shot_id="SH01",
        scene_id="SC01",
    )
    rec = reg.promote_artifact(rec.artifact_id)
    edl = build_edl_from_contract(contract, {"SH01": ShotMediaTimingInput("SH01", rec, speech_start_frame=4, speech_end_frame=96)})

    master_p = tmp_path / "master.mp4"
    srt_p = tmp_path / "master.srt"
    assemble_unified_cinema_master(edl, contract, master_p, srt_path=srt_p)

    rm = ReleaseManager(CentralQAEngine())
    bad_voice = {
        "ok": False,
        "status": "FAIL",
        "speakers_audited": ["CLARA"],
        "issue_codes": ["VOICE_PITCH_DRIFT", "VOICE_TIMBRE_MISMATCH"],
        "issues": ["CLARA_VO 195Hz vs CLARA SC04 216Hz"],
    }
    bad_atomic = {
        "SH01": {
            "shot_id": "SH01",
            "status": "FAIL",
            "ok": False,
            "issue_codes": ["STROBE_FLICKER_DETECTED"],
        }
    }

    dec = rm.evaluate_release(
        contract=contract,
        registry=reg,
        edl=edl,
        master_path=master_p,
        srt_path=srt_p,
        asr_by_shot={"SH01": {"spoken_text": "Three years without a word.", "confidence": 0.99}},
        visual_scores={"SH01": 0.94},
        cast_voice_report=bad_voice,
        atomic_clip_reports=bad_atomic,
        soundtrack_present=True,
    )
    assert dec.approved is False
    assert dec.release_status == "FAILED"
    assert "QA_06G_CAST_VOICE_CONSISTENCY" in dec.qa_report.blocking_gate_ids
    assert "QA_06H_ATOMIC_CLIP_INTEGRITY" in dec.qa_report.blocking_gate_ids
