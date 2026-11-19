"""Milestone 5 Tests: Stage 09 Post-Production Upgrades & Stage 10 Final Master Validation."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest

from studio.master_validator import STAGE10_CHECK_NAMES, validate_final_master
from studio.postprod import (
    LOUDNESS_PRESETS,
    QCGateError,
    _inspect_media,
    assemble_film_mp4,
    find_ffmpeg,
    resolve_loudness_settings,
)


def _make_synthetic_clip(
    ffmpeg_bin: str,
    path: Path,
    *,
    duration_sec: float = 3.5,
    width: int = 640,
    height: int = 360,
    fps: int = 24,
    freq: int = 260,
    include_audio: bool = True,
    silent_audio: bool = False,
    black_video: bool = False,
    amplitude: float = 0.25,
) -> Path:
    """Create a real H.264/AAC synthetic clip with configurable video/audio traits."""
    path.parent.mkdir(parents=True, exist_ok=True)
    v_src = (
        f"color=c=black:s={width}x{height}:r={fps}:d={duration_sec}"
        if black_video
        else f"testsrc2=size={width}x{height}:rate={fps}:duration={duration_sec}"
    )
    cmd = [ffmpeg_bin, "-y", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", v_src]
    if include_audio:
        if silent_audio:
            a_src = f"anullsrc=r=44100:cl=stereo:d={duration_sec}"
        else:
            a_src = f"sine=frequency={freq}:sample_rate=44100:duration={duration_sec}"
        cmd.extend(["-f", "lavfi", "-i", a_src])
        if not silent_audio and abs(amplitude - 1.0) > 1e-3:
            cmd.extend(["-af", f"volume={amplitude:.3f}"])
    cmd.extend(["-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p"])
    if include_audio:
        cmd.extend(["-c:a", "aac", "-ar", "44100", "-ac", "2", "-shortest"])
    else:
        cmd.append("-an")
    cmd.append(str(path))

    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    assert proc.returncode == 0, f"FFmpeg clip generation failed: {proc.stderr}"
    return path


def _make_mid_black_and_silence_clip(ffmpeg_bin: str, path: Path) -> Path:
    """Create a 4.5s clip containing a 1.5s solid black video + silent gap in the middle (1.5s..3.0s)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        ffmpeg_bin,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        "lavfi",
        "-i",
        "testsrc2=size=1280x720:rate=24:duration=1.5",
        "-f",
        "lavfi",
        "-i",
        "color=c=black:s=1280x720:r=24:duration=1.5",
        "-f",
        "lavfi",
        "-i",
        "testsrc2=size=1280x720:rate=24:duration=1.5",
        "-f",
        "lavfi",
        "-i",
        "sine=frequency=330:sample_rate=44100:duration=1.5",
        "-f",
        "lavfi",
        "-i",
        "anullsrc=r=44100:cl=stereo:d=1.5",
        "-f",
        "lavfi",
        "-i",
        "sine=frequency=440:sample_rate=44100:duration=1.5",
        "-filter_complex",
        (
            "[0:v][1:v][2:v]concat=n=3:v=1:a=0[v];"
            "[3:a]aformat=sample_rates=44100:channel_layouts=stereo,volume=0.35[a0];"
            "[4:a]aformat=sample_rates=44100:channel_layouts=stereo[a1];"
            "[5:a]aformat=sample_rates=44100:channel_layouts=stereo,volume=0.35[a2];"
            "[a0][a1][a2]concat=n=3:v=0:a=1[a]"
        ),
        "-map",
        "[v]",
        "-map",
        "[a]",
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-ar",
        "44100",
        "-ac",
        "2",
        str(path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    assert proc.returncode == 0, f"FFmpeg defect clip generation failed: {proc.stderr}"
    return path


def test_loudness_presets_and_two_pass_target_differentiation(tmp_path: Path) -> None:
    assert LOUDNESS_PRESETS["youtube"] == -14.0
    assert LOUDNESS_PRESETS["broadcast_ebu"] == -23.0
    assert LOUDNESS_PRESETS["cinema"] == -24.0
    assert LOUDNESS_PRESETS["podcast_legacy"] == -16.0

    # Default keeps -16.0 legacy compatibility; explicit platform overrides it
    assert resolve_loudness_settings()["target_lufs"] == -16.0
    assert resolve_loudness_settings(loudness_platform="youtube")["target_lufs"] == -14.0
    assert resolve_loudness_settings(loudness_platform="broadcast_ebu")["target_lufs"] == -23.0
    assert resolve_loudness_settings(loudness_platform="cinema", loudness_target_lufs=-21.5)["target_lufs"] == -21.5

    ff = find_ffmpeg()
    clip1 = _make_synthetic_clip(ff, tmp_path / "c1.mp4", duration_sec=3.5, freq=240)
    clip2 = _make_synthetic_clip(ff, tmp_path / "c2.mp4", duration_sec=3.5, freq=360)
    shots = [
        {"shot_num": 1, "scene_num": 1, "clip_path": clip1, "duration_sec": 3.5, "lines": [{"speaker": "Minh", "text": "Âm lượng YouTube."}]},
        {"shot_num": 2, "scene_num": 1, "clip_path": clip2, "duration_sec": 3.5, "lines": [{"speaker": "Linh", "text": "Âm lượng phát sóng."}]},
    ]

    yt_mp4 = tmp_path / "yt_master.mp4"
    yt_manifest = tmp_path / "yt_manifest.json"
    assemble_film_mp4(
        shots,
        yt_mp4,
        make_hook=False,
        include_title_card=False,
        include_narrative_cards=False,
        drama_speed=1.0,
        burn_subtitles=False,
        loudness_platform="youtube",
        manifest_out_path=yt_manifest,
        work_dir=tmp_path / "work_yt",
    )

    ebu_mp4 = tmp_path / "ebu_master.mp4"
    ebu_manifest = tmp_path / "ebu_manifest.json"
    assemble_film_mp4(
        shots,
        ebu_mp4,
        make_hook=False,
        include_title_card=False,
        include_narrative_cards=False,
        drama_speed=1.0,
        burn_subtitles=False,
        loudness_platform="broadcast_ebu",
        manifest_out_path=ebu_manifest,
        work_dir=tmp_path / "work_ebu",
    )

    yt_man_data = json.loads(yt_manifest.read_text(encoding="utf-8"))
    ebu_man_data = json.loads(ebu_manifest.read_text(encoding="utf-8"))
    assert yt_man_data["loudness"]["target_lufs"] == -14.0
    assert yt_man_data["loudness"]["two_pass_used"] is True
    assert ebu_man_data["loudness"]["target_lufs"] == -23.0
    assert ebu_man_data["loudness"]["two_pass_used"] is True

    rep_yt = validate_final_master(
        yt_mp4,
        srt_path=yt_mp4.with_suffix(".srt"),
        expected_width=1280,
        expected_height=720,
        expected_fps=24,
        expected_aspect_ratio="16:9",
        target_lufs=-14.0,
        ffmpeg_bin=ff,
    )
    assert rep_yt["passed"] is True, f"YouTube master validation failed: {rep_yt['failures']}"
    assert rep_yt["hard_gate_status"] == "COMPLETED"
    assert rep_yt["requires_human_approval"] is True

    rep_ebu = validate_final_master(
        ebu_mp4,
        srt_path=ebu_mp4.with_suffix(".srt"),
        expected_width=1280,
        expected_height=720,
        expected_fps=24,
        expected_aspect_ratio="16:9",
        target_lufs=-23.0,
        ffmpeg_bin=ff,
    )
    assert rep_ebu["passed"] is True, f"EBU master validation failed: {rep_ebu['failures']}"

    # Cross-check: YouTube (-14 LUFS) MUST be significantly louder than Broadcast EBU (-23 LUFS)
    yt_lufs = rep_yt["metrics"]["integrated_lufs"]
    ebu_lufs = rep_ebu["metrics"]["integrated_lufs"]
    assert yt_lufs is not None and ebu_lufs is not None
    assert yt_lufs - ebu_lufs >= 6.0, f"Expected >=6 LU separation, got yt={yt_lufs}, ebu={ebu_lufs}"

    # Validating a -14 LUFS file against -23 LUFS target must fail loudness_and_clipping
    rep_mismatch = validate_final_master(
        yt_mp4,
        srt_path=yt_mp4.with_suffix(".srt"),
        target_lufs=-23.0,
        ffmpeg_bin=ff,
    )
    assert rep_mismatch["passed"] is False
    assert rep_mismatch["checks"]["loudness_and_clipping"]["passed"] is False


def test_no_forced_title_or_narrative_cards_and_qc_gate_override(tmp_path: Path) -> None:
    ff = find_ffmpeg()
    clip1 = _make_synthetic_clip(ff, tmp_path / "s1.mp4", duration_sec=3.0, freq=220)
    clip2 = _make_synthetic_clip(ff, tmp_path / "s2.mp4", duration_sec=3.0, freq=330)

    # 1. QC FAIL clip without override must be blocked by default
    fail_shots = [
        {"shot_num": 1, "scene_num": 1, "clip_path": clip1, "qc_status": "PASS", "lines": []},
        {
            "shot_num": 2,
            "scene_num": 1,
            "clip_path": clip2,
            "qc_status": "FAIL",
            "qc": {"verdict": "FAIL", "passed": False, "reason": "lip_sync_mismatch"},
            "lines": [],
        },
    ]
    with pytest.raises(QCGateError):
        assemble_film_mp4(
            fail_shots,
            tmp_path / "blocked.mp4",
            make_hook=False,
            include_title_card=False,
            work_dir=tmp_path / "work_blk",
        )

    # 2. Override approved allows assembly and logs audit; include_title_card=False & include_narrative_cards=False
    # preserve exact shot duration (6.0s) even when narrative_card metadata is present!
    override_shots = [
        {
            "shot_num": 1,
            "scene_num": 1,
            "clip_path": clip1,
            "duration_sec": 3.0,
            "qc_status": "PASS",
            "narrative_card": {"title": "02:00 AM", "text": "Bối cảnh không được tự chèn", "duration_sec": 2.5, "mode": "segment"},
            "lines": [{"speaker": "Minh", "text": "Không tự thêm title card."}],
        },
        {
            "shot_num": 2,
            "scene_num": 2,
            "clip_path": clip2,
            "duration_sec": 3.0,
            "qc_status": "FAIL",
            "qc_override_approved": True,
            "qc": {"verdict": "FAIL", "passed": False, "reason": "artistic_exception"},
            "screen_insert": {"kind": "narrative_card", "title": "Chú thích", "body": "Bị tắt mặc định", "duration_sec": 2.0},
            "lines": [],
        },
    ]
    out_mp4 = tmp_path / "pure_artistic.mp4"
    manifest_p = tmp_path / "pure_manifest.json"
    assemble_film_mp4(
        override_shots,
        out_mp4,
        make_hook=False,
        include_title_card=False,
        include_narrative_cards=False,
        drama_speed=1.0,
        burn_subtitles=False,
        manifest_out_path=manifest_p,
        work_dir=tmp_path / "work_pure",
    )

    dur, has_audio = _inspect_media(ff, out_mp4)
    assert has_audio
    # Strictly ~6.0s (NO +2.4s title card and NO +2.5s/+2.0s narrative cards!)
    assert 5.7 <= dur <= 6.3, f"Duration altered unexpectedly: {dur}s"

    man = json.loads(manifest_p.read_text(encoding="utf-8"))
    assert man["settings"]["include_title_card"] is False
    assert man["settings"]["include_narrative_cards"] is False
    assert man["narrative_pacing"]["title_card_duration_sec"] == 0.0
    assert man["narrative_pacing"]["narrative_cards_injected"] == []
    assert man["qc_gate"][1]["override_approved"] is True
    assert man["qc_gate"][1]["allowed"] is True

    # Ensure zero leftover atomic temp files
    assert not list(tmp_path.glob("*.tmp*"))

    # 3. When include_narrative_cards=True IS explicitly enabled, the configured narrative card is rendered
    nar_mp4 = tmp_path / "with_narrative.mp4"
    nar_manifest_p = tmp_path / "with_narrative.manifest.json"
    assemble_film_mp4(
        [override_shots[0]],
        nar_mp4,
        make_hook=False,
        include_title_card=False,
        include_narrative_cards=True,
        drama_speed=1.0,
        burn_subtitles=False,
        manifest_out_path=nar_manifest_p,
        work_dir=tmp_path / "work_nar",
    )
    nar_dur, _ = _inspect_media(ff, nar_mp4)
    nar_man = json.loads(nar_manifest_p.read_text(encoding="utf-8"))
    assert nar_man["settings"]["include_narrative_cards"] is True
    assert len(nar_man["narrative_pacing"]["narrative_cards_injected"]) == 1
    assert nar_dur >= 5.0  # 2.5s narrative card segment + 3.0s shot1


def test_timeline_manifest_trims_dialogue_foley_transitions_color_and_stage10_pass(tmp_path: Path) -> None:
    ff = find_ffmpeg()
    clip1 = _make_synthetic_clip(ff, tmp_path / "sh1.mp4", duration_sec=4.0, freq=220)
    clip2 = _make_synthetic_clip(ff, tmp_path / "sh2.mp4", duration_sec=4.0, freq=330)

    shots = [
        {
            "shot_num": 1,
            "scene_num": 1,
            "clip_path": clip1,
            "trim_start_sec": 0.5,
            "trim_duration_sec": 2.0,
            "dialogue_offset_sec": 0.1,
            "sfx_cues": [{"name": "phone_vibrate", "offset_sec": 0.25}],
            "lines": [{"speaker": "Minh", "text": "Cắt đúng khung hình.", "start_sec": 0.2, "end_sec": 1.6}],
        },
        {
            "shot_num": 2,
            "scene_num": 2,
            "clip_path": clip2,
            "trim_start_sec": 0.0,
            "trim_duration_sec": 2.5,
            "transition": "white_flash",
            "sfx_cues": [{"name": "metal_ting", "offset_sec": 0.3}],
            "lines": [{"speaker": "Linh", "text": "Âm thanh và phụ đề khớp.", "start_sec": 0.3, "end_sec": 2.0}],
        },
    ]

    expected_plan: dict[str, Any] = {
        "scene_order": [1, 2],
        "shot_nums": [1, 2],
        "planned_duration_sec": 4.75,  # 2.0s + 0.25s white_flash + 2.5s
        "shots": shots,
    }

    out_mp4 = tmp_path / "stage09_master.mp4"
    out_srt = tmp_path / "stage09_master.srt"
    manifest_p = tmp_path / "stage09_master.manifest.json"

    assemble_film_mp4(
        shots,
        out_mp4,
        srt_path=out_srt,
        make_hook=False,
        include_title_card=False,
        include_narrative_cards=False,
        drama_speed=1.0,
        burn_subtitles=True,
        loudness_platform="youtube",
        manifest_out_path=manifest_p,
        expected_plan=expected_plan,
        work_dir=tmp_path / "work_man",
    )

    man = json.loads(manifest_p.read_text(encoding="utf-8"))
    assert len(man["frame_accurate_trims"]) == 2
    assert man["frame_accurate_trims"][0]["trim_mode"] == "explicit"
    assert man["frame_accurate_trims"][0]["trim_in_frame"] == 12  # 0.5s * 24fps
    assert 1.9 <= man["frame_accurate_trims"][0]["output_duration_sec"] <= 2.1

    assert len(man["dialogue_timing_edits"]) == 2
    assert man["dialogue_timing_edits"][0]["source_mode"] == "explicit_timing_edit"
    assert len(man["foley_sync_offsets"]) == 2
    assert all(f["applied"] is True for f in man["foley_sync_offsets"])
    assert len(man["bgm_ducking_windows"]["merged_windows"]) >= 1
    assert man["transition_validations"][1]["applied"] == "white_flash"
    assert man["transition_validations"][1]["valid"] is True
    assert man["scene_order_check"]["valid"] is True
    assert man["shot_coverage"]["complete"] is True
    assert man["color_consistency_summary"]["output_profile"]["colorspace"] == "bt709"
    assert len(man["color_consistency_summary"]["per_shot"]) == 2

    report = validate_final_master(
        out_mp4,
        expected_plan=expected_plan,
        srt_path=out_srt,
        expected_width=1280,
        expected_height=720,
        expected_fps=24,
        expected_aspect_ratio="16:9",
        target_lufs=-14.0,
        manifest_path=manifest_p,
        ffmpeg_bin=ff,
    )
    assert report["passed"] is True, f"Stage 10 validation failed: {report['failures']}"
    assert report["hard_gate_status"] == "COMPLETED"
    assert report["requires_human_approval"] is True
    assert report["approval_status"] != "APPROVED"
    assert set(report["checks"].keys()) == set(STAGE10_CHECK_NAMES)
    assert report["check_count"] == 16
    assert report["passed_count"] == 16


def test_stage10_master_validator_rejects_corrupted_no_audio_bad_res_black_silence_and_plan_errors(tmp_path: Path) -> None:
    ff = find_ffmpeg()

    # 1. Corrupted / junk MP4 (> 10KB)
    corrupt_mp4 = tmp_path / "corrupt.mp4"
    corrupt_mp4.write_bytes(b"NOT_A_REAL_MP4_CONTAINER_HEADER_" * 600)
    rep_corrupt = validate_final_master(corrupt_mp4, ffmpeg_bin=ff)
    assert rep_corrupt["passed"] is False
    assert rep_corrupt["hard_gate_status"] == "FAILED"
    assert rep_corrupt["checks"]["ffprobe_streams"]["passed"] is False
    assert rep_corrupt["checks"]["full_decode"]["passed"] is False

    # 2. Truncated real MP4 (cut off at 35% of valid MP4)
    clean_clip = _make_synthetic_clip(
        ff,
        tmp_path / "clean_ref.mp4",
        duration_sec=3.0,
        width=1280,
        height=720,
        freq=300,
    )
    raw_bytes = clean_clip.read_bytes()
    trunc_mp4 = tmp_path / "truncated.mp4"
    trunc_mp4.write_bytes(raw_bytes[: max(12_000, len(raw_bytes) // 3)])
    rep_trunc = validate_final_master(trunc_mp4, ffmpeg_bin=ff)
    assert rep_trunc["passed"] is False
    assert rep_trunc["hard_gate_status"] == "FAILED"

    # 3. Missing audio stream
    no_audio_mp4 = _make_synthetic_clip(
        ff,
        tmp_path / "no_audio.mp4",
        duration_sec=2.5,
        width=1280,
        height=720,
        include_audio=False,
    )
    rep_no_audio = validate_final_master(
        no_audio_mp4,
        expected_width=1280,
        expected_height=720,
        ffmpeg_bin=ff,
    )
    assert rep_no_audio["passed"] is False
    assert rep_no_audio["hard_gate_status"] == "FAILED"
    assert rep_no_audio["checks"]["audio_stream"]["passed"] is False

    # 4. Bad resolution / wrong aspect ratio
    low_res_mp4 = _make_synthetic_clip(
        ff,
        tmp_path / "low_res.mp4",
        duration_sec=2.5,
        width=640,
        height=360,
        freq=300,
    )
    rep_bad_res = validate_final_master(
        low_res_mp4,
        expected_width=1280,
        expected_height=720,
        expected_aspect_ratio="9:16",
        ffmpeg_bin=ff,
    )
    assert rep_bad_res["passed"] is False
    assert rep_bad_res["checks"]["resolution"]["passed"] is False
    assert rep_bad_res["checks"]["aspect_ratio"]["passed"] is False

    # 5. Unintentional mid-clip black frames + silent gap defect
    defect_mp4 = _make_mid_black_and_silence_clip(ff, tmp_path / "black_silence_defect.mp4")
    rep_defect = validate_final_master(
        defect_mp4,
        expected_width=1280,
        expected_height=720,
        ffmpeg_bin=ff,
    )
    assert rep_defect["passed"] is False
    assert rep_defect["hard_gate_status"] == "FAILED"
    assert rep_defect["checks"]["black_and_silence_defects"]["passed"] is False
    assert len(rep_defect["metrics"]["black_segments"]) >= 1
    assert len(rep_defect["metrics"]["silent_segments"]) >= 1

    # 6. Clipped audio (>= 0 dB / true peak > 0 dBFS / digitally saturated)
    clipped_mp4 = _make_synthetic_clip(
        ff,
        tmp_path / "clipped.mp4",
        duration_sec=2.5,
        width=1280,
        height=720,
        amplitude=20.0,
    )
    rep_clipped = validate_final_master(clipped_mp4, ffmpeg_bin=ff)
    assert rep_clipped["passed"] is False
    assert rep_clipped["checks"]["loudness_and_clipping"]["passed"] is False

    # 7. Scene order, missing shot coverage, empty SRT, and duration mismatch against expected_plan
    empty_srt = tmp_path / "empty.srt"
    empty_srt.write_text("", encoding="utf-8")
    bad_plan = {
        "scene_order": [1, 2],
        "actual_scene_order": [2, 1],
        "shot_nums": [1, 2, 3],
        "assembled_shot_nums": [1, 2],
        "planned_duration_sec": 30.0,
    }
    rep_plan = validate_final_master(
        clean_clip,
        expected_plan=bad_plan,
        srt_path=empty_srt,
        expected_width=1280,
        expected_height=720,
        ffmpeg_bin=ff,
    )
    assert rep_plan["passed"] is False
    assert rep_plan["checks"]["subtitle"]["passed"] is False
    assert rep_plan["checks"]["scene_order"]["passed"] is False
    assert rep_plan["checks"]["shot_coverage"]["passed"] is False
    assert rep_plan["checks"]["duration_vs_plan"]["passed"] is False
