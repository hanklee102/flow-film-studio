"""Wave 6A — Edit, Rhythm, J/L-Cut Lip-Sync Guard, L*a*b* Color Match, BT.709 & OTIO/FCPXML Suite.

100% offline, deterministic NumPy / OpenCV / FFmpeg / OTIO / XML fixtures (zero paid API calls,
zero writes to `output/*` or `audit/*`).
"""

from __future__ import annotations

import inspect
import json
import math
from pathlib import Path
import subprocess
import xml.etree.ElementTree as ET

import cv2
import numpy as np
import opentimelineio as otio
import soundfile as sf

from studio.artifact_registry import ArtifactRecord
from studio.edl_engine import (
    PauseSpan,
    ShotMediaTimingInput,
    TransitionSpec,
    apply_cinematic_rhythm_and_jl_cuts,
    build_edl_from_contract,
    plan_adaptive_rhythm_trimming,
)
from studio.hollywood_finishing import export_edl_to_fcpxml, export_edl_to_otio
import studio.postprod as postprod
from studio.postprod import (
    _popen_kwargs,
    apply_35mm_cinema_look,
    assemble_from_edl,
    assemble_unified_cinema_master,
    find_ffmpeg,
    find_ffprobe,
    match_shot_color_and_exposure_to_reference,
)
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
)


def _art(aid: str, pid: str, shot_id: str, path: Path, frames: int) -> ArtifactRecord:
    return ArtifactRecord(
        artifact_id=aid,
        production_id=pid,
        artifact_type="raw_clip",
        path_or_uri=str(path),
        shot_id=shot_id,
        actual_duration_frames=frames,
        validation_status="APPROVED",
    )


def _make_clip_with_audio(
    out_mp4: Path,
    *,
    bgr_color: tuple[int, int, int],
    audio_mono: np.ndarray,
    sample_rate: int = 48000,
    width: int = 320,
    height: int = 180,
    fps: int = 24,
) -> Path:
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    dur_sec = len(audio_mono) / float(sample_rate)
    frame = np.full((height, width, 3), bgr_color, dtype=np.uint8)
    # Add structured highlight + midtone detail so std_l/std_a/std_b are realistic
    cv2.rectangle(
        frame,
        (width // 4, height // 4),
        (3 * width // 4, 3 * height // 4),
        tuple(int(min(255, c + 36)) for c in bgr_color),
        thickness=-1,
    )
    cv2.circle(
        frame,
        (width // 2, height // 2),
        20,
        tuple(int(max(0, c - 28)) for c in bgr_color),
        thickness=-1,
    )
    png_path = out_mp4.with_suffix(".frame.png")
    ok, buf = cv2.imencode(".png", frame)
    assert ok
    png_path.write_bytes(buf.tobytes())

    wav_path = out_mp4.with_suffix(".audio.wav")
    stereo = np.stack([audio_mono, audio_mono], axis=1).astype(np.float32)
    sf.write(str(wav_path), stereo, sample_rate, subtype="PCM_16")

    ff = find_ffmpeg()
    subprocess.run(
        [
            ff,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-loop",
            "1",
            "-i",
            str(png_path),
            "-i",
            str(wav_path),
            "-t",
            f"{dur_sec:.6f}",
            "-r",
            str(fps),
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "pcm_s16le",
            "-shortest",
            str(out_mp4),
        ],
        check=True,
        **_popen_kwargs(),
    )
    png_path.unlink(missing_ok=True)
    wav_path.unlink(missing_ok=True)
    return out_mp4


def _probe_video_stream(video_path: Path) -> dict:
    fp = find_ffprobe()
    proc = subprocess.run(
        [fp, "-v", "error", "-select_streams", "v:0", "-show_streams", "-of", "json", str(video_path)],
        text=True,
        check=True,
        **_popen_kwargs(),
    )
    streams = json.loads(proc.stdout).get("streams") or []
    assert streams, f"No video stream in {video_path}"
    return streams[0]


# ---------------------------------------------------------------------------
# 1. Zero Reversed Speech in Missing-Handle L-Cut Carry-Over
# ---------------------------------------------------------------------------


def test_wave6_zero_reversed_speech_in_l_cut_room_tail(tmp_path: Path) -> None:
    # Verify code-level invariant: zero `[::-1]` time-reversal in J/L dialogue bus
    bus_src = inspect.getsource(postprod._build_jl_cut_dialogue_bus)
    tail_src = inspect.getsource(postprod._synthesize_forward_room_tail)
    assert "[::-1]" not in bus_src
    assert "[::-1]" not in tail_src

    sr = 48000
    n_3s = 3 * sr
    t = np.arange(n_3s, dtype=np.float64) / float(sr)
    # Asymmetric voice-like signal: warm 220 Hz chest fundamental + loud 3400 Hz consonant burst in final 0.35s
    voice = 0.28 * np.sin(2.0 * np.pi * 220.0 * t)
    burst_mask = (t >= 2.65).astype(np.float64)
    voice += 0.32 * burst_mask * np.sin(2.0 * np.pi * 3400.0 * t)

    c1 = _make_clip_with_audio(tmp_path / "sh1_dlg.mp4", bgr_color=(50, 70, 95), audio_mono=voice.astype(np.float32))
    c2 = _make_clip_with_audio(
        tmp_path / "sh2_sil.mp4", bgr_color=(45, 65, 90), audio_mono=np.zeros(n_3s, dtype=np.float32)
    )

    dls = [DialogueLineSpec("DL1", "SC01", "SC01_SH001", "DANIEL", "Respect is earned.", 1)]
    contract = ProductionContract(
        production_id="w6_no_rev",
        title="No Reversed Speech",
        screenplay_hash=compute_screenplay_hash(dls),
        approved_dialogue_manifest=dls,
        target_duration_frames=144,
        character_registry={"DANIEL": CharacterSpec("DANIEL", "Daniel")},
        scene_registry=[SceneSpec("SC01", 1, "Dining", "HALL", 144)],
        shots=[
            ShotContractSpec("SC01_SH001", 1, "SC01", 72, ("DANIEL",), (), ("DL1",), action="Daniel speaks."),
            ShotContractSpec("SC01_SH002", 2, "SC01", 72, ("DANIEL",), (), (), action="Listener reacts."),
        ],
        resolution=ResolutionSpec(320, 180),
        audio_delivery_spec=AudioDeliverySpec(require_soundtrack=False),
    )
    edl = build_edl_from_contract(
        contract,
        {
            "SC01_SH001": ShotMediaTimingInput("SC01_SH001", _art("A1", "w6_no_rev", "SC01_SH001", c1, 72)),
            "SC01_SH002": ShotMediaTimingInput("SC01_SH002", _art("A2", "w6_no_rev", "SC01_SH002", c2, 72)),
        },
    )
    edl = apply_cinematic_rhythm_and_jl_cuts(edl, contract, default_overlap_frames=12)

    work_dir = tmp_path / "work"
    res = assemble_unified_cinema_master(edl, contract, tmp_path / "out.mp4", work_dir=work_dir)
    rep = res["jl_cut_report"]
    assert rep["reversed_audio_used"] is False
    assert rep["l_cut_bridges"] == 1
    assert any(b.get("forward_room_tail") is True for b in rep["bridges"])

    dlg_audio, _ = sf.read(str(work_dir / "edl_dialogue_concat.wav"), dtype="float64")
    mono = np.mean(dlg_audio, axis=1)
    # Carry-over window [3.02s .. 3.40s]: warm low-frequency room decay is present, 3400 Hz sibilant is stripped!
    tail_seg = mono[int(3.02 * sr) : int(3.40 * sr)]
    rms_tail_db = 20.0 * math.log10(max(float(np.sqrt(np.mean(tail_seg**2))), 1e-9))
    assert rms_tail_db > -36.0

    freqs = np.fft.rfftfreq(len(tail_seg), d=1.0 / sr)
    spec_mag = np.abs(np.fft.rfft(tail_seg))
    low_e = float(np.sqrt(np.mean(spec_mag[(freqs >= 120.0) & (freqs <= 500.0)] ** 2)))
    high_e = float(np.sqrt(np.mean(spec_mag[(freqs >= 2200.0) & (freqs <= 4200.0)] ** 2)))
    attenuation_db = 20.0 * math.log10(max(low_e, 1e-9) / max(high_e, 1e-9))
    assert attenuation_db > 25.0, f"Expected >25 dB consonant suppression in room tail, got {attenuation_db:.1f} dB"


# ---------------------------------------------------------------------------
# 2. Lip-Sync-Safe Handle Clamping & Picture-Roll J-Cut (0.0 ms Drift)
# ---------------------------------------------------------------------------


def test_wave6_lipsync_safe_handle_clamping_and_picture_roll(tmp_path: Path) -> None:
    sr = 48000
    # Silent clip 1 with 4.0s raw duration (96 frames -> 24 frames tail handle beyond 72f plan!)
    sil_4s = np.zeros(4 * sr, dtype=np.float32)
    c1 = _make_clip_with_audio(tmp_path / "sh1_sil_96f.mp4", bgr_color=(40, 55, 70), audio_mono=sil_4s)

    # Dialogue clip 2 (3.0s = 72f) with pre-speech breath [0..0.75s] and sharp spoken impulse at exact t=0.75s (frame 18)
    dlg_3s = np.zeros(3 * sr, dtype=np.float32)
    t_pre = np.arange(int(0.75 * sr), dtype=np.float64) / sr
    dlg_3s[: int(0.75 * sr)] = (0.08 * np.sin(2.0 * np.pi * 190.0 * t_pre)).astype(np.float32)
    burst_i0 = int(0.75 * sr)
    burst_i1 = int(0.85 * sr)
    t_b = np.arange(burst_i1 - burst_i0, dtype=np.float64) / sr
    dlg_3s[burst_i0:burst_i1] = (0.65 * np.sin(2.0 * np.pi * 660.0 * t_b)).astype(np.float32)
    c2 = _make_clip_with_audio(tmp_path / "sh2_dlg_72f.mp4", bgr_color=(60, 75, 90), audio_mono=dlg_3s)

    dls = [DialogueLineSpec("DL1", "SC01", "SC01_SH002", "DANIEL", "Look at the signature.", 1)]
    shots = [
        ShotContractSpec("SC01_SH001", 1, "SC01", 72, ("ARTHUR",), (), (), action="Arthur waits."),
        ShotContractSpec(
            "SC01_SH002",
            2,
            "SC01",
            72,
            ("DANIEL",),
            (),
            ("DL1",),
            action="Daniel speaks on camera.",
            speaker_ownership={
                "shot_id": "SC01_SH002",
                "shot_type": "SINGLE_SPEAKER",
                "active_speaker_id": "DANIEL",
                "speaker_lip_sync_required": True,
            },
        ),
    ]
    contract = ProductionContract(
        production_id="w6_lipsync",
        title="Lip Sync Guard",
        screenplay_hash=compute_screenplay_hash(dls),
        approved_dialogue_manifest=dls,
        target_duration_frames=144,
        character_registry={"DANIEL": CharacterSpec("DANIEL", "Daniel"), "ARTHUR": CharacterSpec("ARTHUR", "Arthur")},
        scene_registry=[SceneSpec("SC01", 1, "Office", "OFFICE", 144)],
        shots=shots,
        resolution=ResolutionSpec(320, 180),
        audio_delivery_spec=AudioDeliverySpec(require_soundtrack=False),
    )

    # --- Case A: 0-handle clip (`source_in_frame == 0`) + `strict_lipsync_jcut=True` -> clamps J-cut, 0.0ms drift! ---
    edl_zero_h = build_edl_from_contract(
        contract,
        {
            "SC01_SH001": ShotMediaTimingInput("SC01_SH001", _art("A1", "w6_lipsync", "SC01_SH001", c1, 72)),
            "SC01_SH002": ShotMediaTimingInput("SC01_SH002", _art("A2", "w6_lipsync", "SC01_SH002", c2, 72)),
        },
    )
    edl_zero_h = apply_cinematic_rhythm_and_jl_cuts(edl_zero_h, contract, default_overlap_frames=12)
    work_a = tmp_path / "work_clamp"
    res_a = assemble_unified_cinema_master(
        edl_zero_h,
        contract,
        tmp_path / "clamp_master.mp4",
        work_dir=work_a,
        strict_lipsync_jcut=True,
    )
    rep_a = res_a["jl_cut_report"]
    assert rep_a["j_cut_clamped_to_handle"] is True
    assert rep_a["lip_sync_drift_ms"] == 0.0

    wav_a, _ = sf.read(str(work_a / "edl_dialogue_concat.wav"), dtype="float64")
    mono_a = np.mean(wav_a, axis=1)
    peak_time_a = float(np.argmax(np.abs(mono_a))) / sr
    # Shot 2 starts at t=3.00s + burst at 0.75s -> peak MUST be inside [3.75s, 3.85s], NEVER shifted to 3.25s!
    assert 3.74 <= peak_time_a <= 3.86, f"Expected zero-drift burst at ~3.75..3.85s, got {peak_time_a:.3f}s"

    # --- Case B: `roll_picture_for_jcut=True` rolls picture edit forward by 12f using Shot 1's 24f tail handle ---
    edl_roll = build_edl_from_contract(
        contract,
        {
            "SC01_SH001": ShotMediaTimingInput("SC01_SH001", _art("A1R", "w6_lipsync", "SC01_SH001", c1, 96)),
            "SC01_SH002": ShotMediaTimingInput(
                "SC01_SH002",
                _art("A2R", "w6_lipsync", "SC01_SH002", c2, 72),
                speech_start_frame=18,
                speech_end_frame=64,
            ),
        },
        adaptive_rhythm_trim=False,
    )
    # Keep Shot 1 at [0, 72] (with raw_source_frames=96 -> 24f tail handle) and Shot 2 at [0, 72] (0f head handle initially)
    edl_roll.tracks["picture"].items[0].source_in_frame = 0
    edl_roll.tracks["picture"].items[0].source_out_frame = 72
    edl_roll.tracks["picture"].items[0].timeline_duration_frames = 72
    edl_roll.tracks["picture"].items[1].source_in_frame = 0
    edl_roll.tracks["picture"].items[1].source_out_frame = 72
    edl_roll.tracks["picture"].items[1].timeline_start_frame = 72
    edl_roll.tracks["picture"].items[1].timeline_duration_frames = 72
    edl_roll.tracks["dialogue"].items[0].source_in_frame = 0
    edl_roll.tracks["dialogue"].items[0].source_out_frame = 72
    edl_roll.tracks["dialogue"].items[0].timeline_duration_frames = 72
    edl_roll.tracks["dialogue"].items[1].source_in_frame = 0
    edl_roll.tracks["dialogue"].items[1].source_out_frame = 72
    edl_roll.tracks["dialogue"].items[1].timeline_start_frame = 72
    edl_roll.tracks["dialogue"].items[1].timeline_duration_frames = 72
    edl_roll.sign()

    edl_roll = apply_cinematic_rhythm_and_jl_cuts(
        edl_roll,
        contract,
        default_overlap_frames=12,
        roll_picture_for_jcut=True,
        require_handle_for_oncamera_jcut=True,
    )
    assert edl_roll.verify_signature() is True
    assert edl_roll.total_duration_frames == 144
    sh2_pic = edl_roll.tracks["picture"].items[1]
    assert sh2_pic.source_in_frame == 12
    assert sh2_pic.timeline_start_frame == 84
    assert sh2_pic.transition_in.kind == "j_cut"
    assert sh2_pic.transition_in.audio_offset_frames == -12
    assert sh2_pic.metadata["picture_rolled_frames"] == 12
    assert sh2_pic.metadata["lip_sync_drift_ms"] == 0.0

    work_b = tmp_path / "work_roll"
    res_b = assemble_unified_cinema_master(
        edl_roll,
        contract,
        tmp_path / "roll_master.mp4",
        work_dir=work_b,
        strict_lipsync_jcut=True,
    )
    assert res_b["jl_cut_report"]["j_cut_bridges"] == 1
    assert res_b["jl_cut_report"]["lip_sync_drift_ms"] == 0.0

    wav_b, _ = sf.read(str(work_b / "edl_dialogue_concat.wav"), dtype="float64")
    mono_b = np.mean(wav_b, axis=1)
    # Picture cut rolled to frame 84 (3.50s); pre-lap [3.05..3.45s] has real breath handle, and frame-18 burst still hits 3.75..3.85s!
    prelap_rms = 20.0 * math.log10(max(float(np.sqrt(np.mean(mono_b[int(3.10 * sr) : int(3.45 * sr)] ** 2))), 1e-9))
    assert prelap_rms > -36.0
    peak_time_b = float(np.argmax(np.abs(mono_b))) / sr
    assert 3.74 <= peak_time_b <= 3.86

    # --- Case C: Off-screen / VO shot (`is_voiceover=True`) still pre-laps freely under `strict_lipsync_jcut=True` ---
    edl_vo = build_edl_from_contract(
        contract,
        {
            "SC01_SH001": ShotMediaTimingInput("SC01_SH001", _art("A1V", "w6_lipsync", "SC01_SH001", c1, 72)),
            "SC01_SH002": ShotMediaTimingInput("SC01_SH002", _art("A2V", "w6_lipsync", "SC01_SH002", c2, 72)),
        },
    )
    edl_vo.tracks["picture"].items[1].metadata["is_voiceover"] = True
    edl_vo.sign()
    edl_vo = apply_cinematic_rhythm_and_jl_cuts(
        edl_vo,
        contract,
        default_overlap_frames=12,
        require_handle_for_oncamera_jcut=True,
    )
    assert edl_vo.tracks["picture"].items[1].transition_in.kind == "j_cut"
    res_vo = assemble_unified_cinema_master(
        edl_vo,
        contract,
        tmp_path / "vo_master.mp4",
        work_dir=tmp_path / "work_vo",
        strict_lipsync_jcut=True,
    )
    assert res_vo["jl_cut_report"]["j_cut_bridges"] == 1
    assert res_vo["jl_cut_report"]["j_cut_clamped_to_handle"] is False


# ---------------------------------------------------------------------------
# 3. Tension-Curve Silent Reaction Trimming (Preserving DRAMATIC_PAUSE)
# ---------------------------------------------------------------------------


def test_wave6_tension_curve_silent_reaction_trimming(tmp_path: Path) -> None:
    dummy = tmp_path / "raw.mp4"
    dummy.write_bytes(b"00")
    art = ArtifactRecord("a_sil", "raw_clip", str(dummy), "h", 1, actual_duration_frames=144, validation_status="APPROVED")

    shots = [
        ShotContractSpec("SC01_SH001", 1, "SC01", 144, ("DANIEL",), (), (), action="Silent opening reaction."),
        ShotContractSpec("SC01_SH002", 2, "SC01", 144, ("ARTHUR",), (), (), action="Dramatic hold."),
        ShotContractSpec("SC01_SH003", 3, "SC01", 144, ("DANIEL",), (), (), action="Mid-scene silent look."),
        ShotContractSpec("SC01_SH004", 4, "SC01", 144, ("VICTORIA",), (), (), action="Climax quick silent reaction."),
    ]
    contract = ProductionContract(
        production_id="w6_silent_trim",
        title="Silent Reaction Trim",
        target_duration_frames=360,
        duration_tolerance_frames=120,
        character_registry={
            "DANIEL": CharacterSpec("DANIEL", "Daniel"),
            "ARTHUR": CharacterSpec("ARTHUR", "Arthur"),
            "VICTORIA": CharacterSpec("VICTORIA", "Victoria"),
        },
        scene_registry=[SceneSpec("SC01", 1, "Climax", "HALL", 360)],
        shots=shots,
    )

    inputs = {
        "SC01_SH001": ShotMediaTimingInput("SC01_SH001", art),
        "SC01_SH002": ShotMediaTimingInput(
            "SC01_SH002",
            art,
            pauses=[PauseSpan(16, 120, "DRAMATIC_PAUSE", "stare_down")],
        ),
        "SC01_SH003": ShotMediaTimingInput("SC01_SH003", art),
        "SC01_SH004": ShotMediaTimingInput("SC01_SH004", art),
    }

    # Default `max_silent_reaction_frames=None` preserves 100% backward compatibility (144f untouched)
    edl_default = build_edl_from_contract(contract, inputs, adaptive_rhythm_trim=True)
    assert [it.timeline_duration_frames for it in edl_default.tracks["picture"].items] == [144, 144, 144, 144]

    # With `max_silent_reaction_frames=66` (2.75s): unprotected silent shots tighten along tension curve, DRAMATIC_PAUSE stays >=104f!
    edl_tight = build_edl_from_contract(
        contract,
        inputs,
        adaptive_rhythm_trim=True,
        max_silent_reaction_frames=66,
    )
    durs = [it.timeline_duration_frames for it in edl_tight.tracks["picture"].items]
    assert durs[0] == 66
    assert durs[1] >= 118, f"Protected DRAMATIC_PAUSE must be preserved, got {durs[1]}f"
    assert durs[2] <= 66
    assert 36 <= durs[3] < durs[0], f"Climax silent reaction should tighten along tension curve: {durs}"


# ---------------------------------------------------------------------------
# 4. CIE L*a*b* Auto Color/Exposure Matching + Clamping + BT.709 VUI Metadata
# ---------------------------------------------------------------------------


def test_wave6_lab_color_matching_and_bt709_vui_flags(tmp_path: Path) -> None:
    sr = 48000
    sil = np.zeros(sr, dtype=np.float32)  # 1.0s = 24f

    # Warm, well-exposed dining room anchor shot (BGR: warm amber-tan)
    ref_clip = _make_clip_with_audio(tmp_path / "anchor_warm.mp4", bgr_color=(85, 135, 185), audio_mono=sil)
    # Under-exposed, overly cool blue reverse shot (moderate mismatch)
    mismatch_clip = _make_clip_with_audio(tmp_path / "shot_cool_dark.mp4", bgr_color=(125, 95, 70), audio_mono=sil)
    # Severely dark clip to verify +-15% luma clamp prevents blown-out over-correction
    extreme_dark = _make_clip_with_audio(tmp_path / "shot_extreme_dark.mp4", bgr_color=(18, 18, 18), audio_mono=sil)

    matched_out = tmp_path / "matched_cool.mp4"
    rep = match_shot_color_and_exposure_to_reference(
        mismatch_clip,
        ref_clip,
        matched_out,
        max_luma_shift_pct=0.15,
        max_chroma_shift_pct=0.08,
    )
    assert matched_out.is_file()
    assert rep["luma_delta_after"] < rep["luma_delta_before"]
    assert rep["chroma_delta_after"] < rep["chroma_delta_before"]

    # Extreme dark test: verify strict +-15% luma clamp
    clamped_out = tmp_path / "matched_extreme.mp4"
    rep_ext = match_shot_color_and_exposure_to_reference(
        extreme_dark,
        ref_clip,
        clamped_out,
        max_luma_shift_pct=0.15,
        max_chroma_shift_pct=0.08,
    )
    assert rep_ext["applied_shifts"]["clamped_luma"] is True
    assert abs(rep_ext["applied_shifts"]["delta_l"]) <= 15.0001

    # Verify BT.709 VUI metadata on standalone color match, 35mm cinema look, AND assemble_from_edl (both graded & copy mux)
    look_out = tmp_path / "look_kodak.mp4"
    apply_35mm_cinema_look(ref_clip, look_out, profile="kodak_2383_prestige")

    contract = ProductionContract(
        production_id="w6_bt709",
        title="BT709 Master",
        target_duration_frames=48,
        duration_tolerance_frames=12,
        character_registry={"DANIEL": CharacterSpec("DANIEL", "Daniel")},
        scene_registry=[SceneSpec("SC01", 1, "Dining", "HALL", 48)],
        shots=[
            ShotContractSpec("SC01_SH001", 1, "SC01", 24, ("DANIEL",), (), (), action="Anchor shot."),
            ShotContractSpec("SC01_SH002", 2, "SC01", 24, ("DANIEL",), (), (), action="Reverse shot."),
        ],
        resolution=ResolutionSpec(320, 180),
        audio_delivery_spec=AudioDeliverySpec(require_soundtrack=False),
        qa_policy=QAPolicy(),
    )
    edl = build_edl_from_contract(
        contract,
        {
            "SC01_SH001": ShotMediaTimingInput("SC01_SH001", _art("C1", "w6_bt709", "SC01_SH001", ref_clip, 24)),
            "SC01_SH002": ShotMediaTimingInput("SC01_SH002", _art("C2", "w6_bt709", "SC01_SH002", mismatch_clip, 24)),
        },
    )

    master_none = tmp_path / "master_profile_none.mp4"
    res_none = assemble_from_edl(
        edl,
        contract,
        master_none,
        work_dir=tmp_path / "w_none",
        cinema_look_profile="none",
        auto_color_match_shots=True,
    )
    assert res_none["color_match_report"]["shots_matched"] == 1
    assert res_none["color_match_report"]["shots"][0]["luma_delta_after"] < res_none["color_match_report"]["shots"][0]["luma_delta_before"]

    master_graded = tmp_path / "master_profile_kodak.mp4"
    assemble_unified_cinema_master(
        edl,
        contract,
        master_graded,
        work_dir=tmp_path / "w_kodak",
        cinema_look_profile="kodak_2383_prestige",
        auto_color_match_shots=True,
    )

    for mp4_file in (matched_out, look_out, master_none, master_graded):
        vs = _probe_video_stream(mp4_file)
        assert vs.get("color_range") == "tv", f"Missing color_range=tv on {mp4_file.name}: {vs}"
        assert vs.get("color_space") == "bt709", f"Missing color_space=bt709 on {mp4_file.name}: {vs}"
        assert vs.get("color_primaries") == "bt709", f"Missing color_primaries=bt709 on {mp4_file.name}: {vs}"
        assert vs.get("color_transfer") == "bt709", f"Missing color_transfer=bt709 on {mp4_file.name}: {vs}"


# ---------------------------------------------------------------------------
# 5. OTIO 0-Handle Transition Safety & Valid FCPXML v1.10 Exporter
# ---------------------------------------------------------------------------


def test_wave6_otio_zero_handle_safety_and_fcpxml_export(tmp_path: Path) -> None:
    f1 = tmp_path / "s1.mp4"
    f2 = tmp_path / "s2.mp4"
    f3 = tmp_path / "s3.mp4"
    mus = tmp_path / "bgm.wav"
    for p in (f1, f2, f3, mus):
        p.write_bytes(b"00")

    contract = ProductionContract(
        production_id="w6_nle_export",
        title="THE COST OF RESPECT",
        target_duration_frames=216,
        duration_tolerance_frames=24,
        character_registry={"DANIEL": CharacterSpec("DANIEL", "Daniel")},
        scene_registry=[
            SceneSpec("SC01", 1, "Arrival", "LOBBY", 144),
            SceneSpec("SC02", 2, "Reveal", "HALL", 72),
        ],
        shots=[
            ShotContractSpec("SC01_SH001", 1, "SC01", 72, ("DANIEL",), (), (), action="Shot 1 (0 handle)."),
            ShotContractSpec("SC01_SH002", 2, "SC01", 72, ("DANIEL",), (), (), action="Shot 2 (has tail handle)."),
            ShotContractSpec("SC02_SH001", 3, "SC02", 72, ("DANIEL",), (), (), action="Shot 3 (has head handle)."),
        ],
    )
    edl = build_edl_from_contract(
        contract,
        {
            # Cut 1 -> 2: BOTH clips have 0 handle at boundary (s1 ends at 72/72, s2 starts at 0) -> MUST skip Transition!
            "SC01_SH001": ShotMediaTimingInput(
                "SC01_SH001",
                _art("A1", "w6_nle_export", "SC01_SH001", f1, 72),
                transition_out=TransitionSpec(kind="crossfade", duration_frames=12),
            ),
            # Cut 2 -> 3: s2 has 16f tail handle ([0, 72] inside 88f raw) AND s3 has 12f head handle ([12, 84] inside 96f raw)!
            "SC01_SH002": ShotMediaTimingInput(
                "SC01_SH002",
                _art("A2", "w6_nle_export", "SC01_SH002", f2, 88),
                transition_out=TransitionSpec(kind="crossfade", duration_frames=12),
            ),
            "SC02_SH001": ShotMediaTimingInput(
                "SC02_SH001",
                _art("A3", "w6_nle_export", "SC02_SH001", f3, 96),
                transition_out=TransitionSpec(kind="fade_out", duration_frames=12),
            ),
        },
        music_path=str(mus),
    )
    # Set trimmed windows explicitly so Cut 1->2 has 0 handle while Cut 2->3 has real handles on both sides
    pic = edl.tracks["picture"].items
    pic[0].timeline_start_frame, pic[0].source_in_frame, pic[0].source_out_frame, pic[0].timeline_duration_frames = 0, 0, 72, 72
    pic[1].timeline_start_frame, pic[1].source_in_frame, pic[1].source_out_frame, pic[1].timeline_duration_frames = 72, 0, 72, 72
    pic[2].timeline_start_frame, pic[2].source_in_frame, pic[2].source_out_frame, pic[2].timeline_duration_frames = 144, 12, 84, 72
    edl.tracks["dialogue"].items[0].timeline_start_frame, edl.tracks["dialogue"].items[0].timeline_duration_frames = 0, 72
    edl.tracks["dialogue"].items[1].timeline_start_frame, edl.tracks["dialogue"].items[1].timeline_duration_frames = 72, 72
    edl.tracks["dialogue"].items[2].timeline_start_frame, edl.tracks["dialogue"].items[2].timeline_duration_frames = 144, 72
    edl.tracks["music"].items[0].source_out_frame = 216
    edl.tracks["music"].items[0].timeline_duration_frames = 216
    edl.sign()

    otio_path = export_edl_to_otio(edl, contract, tmp_path / "export.otio")
    tl = otio.adapters.read_from_file(str(otio_path))
    v1 = next(tr for tr in tl.tracks if tr.name == "V1_Picture")
    assert v1.metadata["skipped_zero_handle_transitions"] == 1
    assert list(v1.metadata["skipped_transition_shots"]) == ["SC01_SH001"]
    assert math.isclose(v1.duration().to_seconds(), 9.0, abs_tol=1e-4)

    # Verify ZERO transition media-handle violations across the entire OTIO track
    for item in v1:
        if isinstance(item, otio.schema.Transition):
            left, right = v1.neighbors_of(item, otio.schema.NeighborGapPolicy.around_transitions)
            if isinstance(left, otio.schema.Clip):
                req_end = (left.source_range.end_time_exclusive() + item.out_offset).value
                avail_end = left.available_range().end_time_exclusive().value
                assert req_end <= avail_end + 1e-6, f"Outgoing handle overflow on {left.name}: {req_end} > {avail_end}"
            if isinstance(right, otio.schema.Clip):
                req_start = (right.source_range.start_time - item.in_offset).value
                avail_start = right.available_range().start_time.value
                assert req_start >= avail_start - 1e-6, f"Incoming handle underflow on {right.name}: {req_start} < {avail_start}"

    # Export and validate Final Cut Pro XML v1.10 (.fcpxml)
    fcpxml_path = export_edl_to_fcpxml(edl, contract, tmp_path / "export.fcpxml")
    assert fcpxml_path.is_file()
    raw_xml = fcpxml_path.read_text(encoding="utf-8")
    assert "<!DOCTYPE fcpxml>" in raw_xml

    root = ET.fromstring(raw_xml.split("<!DOCTYPE fcpxml>", 1)[-1].strip())
    assert root.tag == "fcpxml"
    assert root.attrib["version"] == "1.10"

    fmt_el = root.find("./resources/format")
    assert fmt_el is not None
    assert fmt_el.attrib["frameDuration"] == "1/24s"
    assert "Rec. 709" in fmt_el.attrib["colorSpace"]

    seq_el = root.find("./library/event/project/sequence")
    assert seq_el is not None
    assert seq_el.attrib["duration"] == "216/24s"

    spine_clips = seq_el.findall("./spine/asset-clip")
    spine_transitions = seq_el.findall("./spine/transition")
    assert len(spine_clips) == 3
    # Only Cut 2->3 (real handles) gets a spine <transition>; 0-handle Cut 1->2 is safely omitted!
    assert len(spine_transitions) == 1
    assert spine_transitions[0].attrib["name"] == "Cross Dissolve"
    assert spine_transitions[0].attrib["duration"] == "12/24s"

    # Scene markers & attached music lane present
    markers = seq_el.findall(".//marker")
    assert len(markers) == 2
    music_lanes = [c for c in seq_el.findall("./spine/asset-clip/asset-clip") if c.attrib.get("audioRole") == "music"]
    assert len(music_lanes) == 1
