"""Stage 1 Verification Suite — Hollywood Cinema Pipeline Upgrade & Audit.

Tests:
- `studio.hollywood_arsenal`: D:\\AI_Cinema_Arsenal clones, D:\\NFL AI vendor tools,
  Resolve/FFmpeg binaries, CUDA/RTX 3050 offload routing, and D:\\ storage hygiene.
- `studio.hollywood_finishing`: real 137-clip `.otio` export, transparent RGBA
  opening title card, zero-gap seamless end card timings, Resolve 35mm DCTL plan,
  and runnable FFmpeg 35mm print emulation filtergraph.
- `studio.hollywood_audio`: real MP4 voice reference extraction, spectral/RMS voice
  timbre unification (+-0.5 dB), 48 kHz cut-edge fades (<= -24 dBFS), soundscape
  plan, and Pedalboard + PyLoudNorm mastering (-16.0 LUFS +-0.5, <= -1.5 dBTP).
- `studio.edl_engine`: backward-compatible Netflix timed-text subtitle mode on the
  real 12-minute `the_date_that_changed_everything` EDL & ProductionContract.
"""

from __future__ import annotations

import importlib
import json
import math
from pathlib import Path
import re
import subprocess
import sys

import numpy as np
import opentimelineio as otio
from PIL import Image
import pytest
import soundfile as sf
import yaml

from studio.artifact_registry import ArtifactRecord, compute_sha256
from studio.cinematography import (
    CinematographyDirector,
    SpatialContinuityEngine,
    compile_cinematic_muse_prompt,
    estimate_camera_motion_cv,
    evaluate_clip_camera_motion,
    generate_synthetic_camera_clip,
)
from studio.edl_engine import (
    EditDecisionList,
    ShotMediaTimingInput,
    build_edl_from_contract,
    generate_subtitles_from_edl,
    validate_subtitles_against_edl,
)
from studio.hollywood_arsenal import (
    AI_CINEMA_ARSENAL_ROOT,
    DEFAULT_HF_HOME,
    DEFAULT_TORCH_HOME,
    ensure_vendor_paths,
    probe_hollywood_arsenal,
)
from studio.hollywood_audio import (
    build_cinema_soundscape_plan,
    clean_dialogue_and_apply_cut_fades,
    extract_character_voice_reference,
    mix_cinema_audio_pedalboard,
    unify_voice_timbre,
)
from studio.hollywood_finishing import (
    build_ffmpeg_35mm_look_vf,
    build_resolve_35mm_grade_plan,
    compute_seamless_end_card_timings,
    export_edl_to_otio,
    render_opening_title_card,
)
from studio.hollywood_qa import (
    audit_scene_crowd_consistency,
    compute_visual_identity_scores,
    detect_content_word_substitutions,
    detect_freeze_and_jumpcuts,
)
from studio.hollywood_pipeline import (
    HOLLYWOOD_STAGE_SEQUENCE,
    PROTECTED_V1_MASTER_NAME,
    PROTECTED_V1_MASTER_SHA256,
    HollywoodStage,
    StageOrderViolationError,
    run_hollywood_audit,
    run_stage,
    verify_hollywood_stage_chain,
)
from studio.hollywood_repair import (
    bridge_splice_with_rife,
    build_surgical_repair_plan,
    recapture_camera_trajectory,
    repair_shot_lipsync,
    unfreeze_static_shot,
)
from studio.orchestrator import (
    HOLLYWOOD_STAGE_SEQUENCE as ORCH_HOLLYWOOD_STAGE_SEQUENCE,
    ProductionOrchestrator,
)
from studio.postprod import _popen_kwargs, find_ffmpeg
from studio.production_contract import (
    CharacterSpec,
    DialogueLineSpec,
    ProductionContract,
    QAPolicy,
    SceneSpec,
    ShotContractSpec,
    compute_screenplay_hash,
)
from studio.qa_engine import CentralQAEngine
from studio.upscale import DEFAULT_UPSCALER_PROFILE, MODEL_NAME, UPSCALER_PROFILES, resolve_upscaler_profile

REPO_ROOT = Path(__file__).resolve().parent.parent
REAL_PROJECT_DIR = REPO_ROOT / "output" / "the_date_that_changed_everything"
REAL_EDL_PATH = REAL_PROJECT_DIR / "05_master" / "edit_decision_list.json"
REAL_CONTRACT_PATH = REAL_PROJECT_DIR / "production_contract.json"


def _rms_db(samples: np.ndarray) -> float:
    rms = float(np.sqrt(np.mean(np.square(samples, dtype=np.float64))))
    return 20.0 * math.log10(max(1e-12, rms))


# ---------------------------------------------------------------------------
# 1. Arsenal Discovery, CUDA, Storage & Offload Routing
# ---------------------------------------------------------------------------


def test_probe_hollywood_arsenal_and_rtx3050_offload():
    vendor_paths = ensure_vendor_paths()
    assert len(vendor_paths) >= 1

    probe = probe_hollywood_arsenal()
    assert Path(probe["arsenal_root"]) == AI_CINEMA_ARSENAL_ROOT
    assert Path(probe["env"]["HF_HOME"]).drive.upper() == "D:"
    assert Path(probe["env"]["TORCH_HOME"]).drive.upper() == "D:"
    assert Path(DEFAULT_HF_HOME).is_dir()
    assert Path(DEFAULT_TORCH_HOME).is_dir()

    # All 6 cloned Stage 1 repositories present with valid git HEAD & key entrypoints
    expected_repos = (
        "seed-vc",
        "Kodak2383_Emulation",
        "lamphouse",
        "LatentSync",
        "LivePortrait",
        "co-tracker",
    )
    for name in expected_repos:
        repo = probe["repos"][name]
        assert repo["exists"] is True, f"Missing arsenal repo: {name}"
        assert repo["is_git_repo"] is True, f"Not a git clone: {name}"
        assert repo["head_commit"], f"Missing git HEAD for: {name}"
        assert repo["key_marker_exists"] is True, f"Missing entrypoint marker for: {name}"

    # Existing D:\NFL AI vendor tools
    for tool_name in ("MMAudio", "Practical-RIFE", "sam2", "beat_this"):
        tool = probe["vendor_tools"][tool_name]
        assert tool["exists"] is True, f"Missing vendor tool: {tool_name}"
        assert tool["key_marker_exists"] is True, f"Missing vendor marker: {tool_name}"

    # Required Python packages & binaries
    for pkg in ("pedalboard", "opentimelineio", "whisperx", "stable_ts", "pyloudnorm", "sam2", "insightface"):
        assert probe["packages"][pkg]["available"] is True, f"Unavailable package: {pkg}"

    assert probe["binaries"]["davinci_resolve"]["available"] is True
    assert probe["binaries"]["ffmpeg"]["available"] is True
    assert probe["binaries"]["ffprobe"]["available"] is True

    # GPU CUDA & host storage headroom (all heavy caches/clones pinned to D:\)
    assert probe["torch"]["cuda_available"] is True
    assert probe["gpu"]["available"] is True
    assert "3050" in probe["gpu"]["name"]
    assert probe["storage_gb"]["C"]["free_gb"] > 20.0
    assert probe["storage_gb"]["D"]["free_gb"] > 100.0

    # RTX 3050 8GB offload recommendation for heavy 16GB+ models
    assert probe["execution_profile"] == "LOCAL_RTX3050_8GB"
    assert probe["heavy_offload_profile"] == "COLAB_OFFLOAD_16GB_PLUS"
    for heavy_model in ("SeedVR2", "ReCamMaster", "ACE-Step-1.5"):
        assert heavy_model in probe["offload_recommended_for"]
        assert probe["model_routing"][heavy_model] == "COLAB_OFFLOAD_16GB_PLUS"


# ---------------------------------------------------------------------------
# 2. Finishing: Real OTIO Export, Transparent Title Card, Seamless End Card & 35mm Grade
# ---------------------------------------------------------------------------


def test_export_edl_to_otio_real_film(tmp_path: Path):
    assert REAL_EDL_PATH.is_file() and REAL_CONTRACT_PATH.is_file()
    out_otio = tmp_path / "the_date_that_changed_everything.otio"
    written = export_edl_to_otio(REAL_EDL_PATH, REAL_CONTRACT_PATH, out_otio)
    assert written.is_file()

    tl = otio.adapters.read_from_file(str(written))
    assert isinstance(tl, otio.schema.Timeline)
    assert tl.name == "THE DATE THAT CHANGED EVERYTHING"

    v1 = next(tr for tr in tl.tracks if tr.name == "V1_Picture")
    pic_clips = [item for item in v1 if isinstance(item, otio.schema.Clip)]
    pic_transitions = [item for item in v1 if isinstance(item, otio.schema.Transition)]
    assert len(pic_clips) == 137
    assert len(v1.markers) == 12
    assert len(pic_transitions) >= 1
    assert math.isclose(v1.duration().to_seconds(), 720.0, abs_tol=1e-4)

    a1 = next(tr for tr in tl.tracks if tr.name == "A1_Dialogue")
    a4 = next(tr for tr in tl.tracks if tr.name == "A4_Music")
    assert sum(1 for item in a1 if isinstance(item, otio.schema.Clip)) == 137
    assert sum(1 for item in a4 if isinstance(item, otio.schema.Clip)) == 1
    assert math.isclose(a1.duration().to_seconds(), 720.0, abs_tol=1e-4)


def test_render_opening_title_card_rgba_transparent_center(tmp_path: Path):
    out_png = tmp_path / "opening_title.png"
    written = render_opening_title_card(
        "THE DATE THAT CHANGED EVERYTHING",
        "A Short Film About Respect & Love",
        out_png,
        width=1920,
        height=1080,
    )
    assert written.is_file()

    with Image.open(written) as im:
        assert im.mode == "RGBA"
        assert im.size == (1920, 1080)
        rgba = np.asarray(im)

    h, w, _ = rgba.shape
    alpha = rgba[:, :, 3]
    # Center & mid interior must remain transparent so opening footage shows underneath
    assert int(alpha[h // 2, w // 2]) < 255
    assert int(alpha[h // 2, w // 2]) == 0
    mid_region = alpha[h // 4 : 3 * h // 4, w // 4 : 3 * w // 4]
    assert float(mid_region.mean()) < 40.0
    # Crisp legible typography pixels present at full opacity, plus subtle corner vignette
    assert int(np.sum(alpha >= 220)) > 1500
    assert int(alpha[0, 0]) > int(alpha[h // 2, w // 2])


@pytest.mark.parametrize(
    ("final_start_sec", "total_dur_sec"),
    [
        (713.5, 720.0),
        (234.0, 240.0),
        (18.2, 20.0),
    ],
)
def test_compute_seamless_end_card_timings_zero_black_gap(final_start_sec: float, total_dur_sec: float):
    t = compute_seamless_end_card_timings(final_start_sec, total_dur_sec)
    assert t["fade_black_st"] >= final_start_sec
    assert t["card_st"] < t["fade_black_st"] + t["fade_black_dur"]
    assert t["overlap_sec"] > 0.0
    assert t["black_gap_sec"] == 0.0
    assert t["card_st"] + t["card_len"] <= total_dur_sec + 1e-4


def test_build_resolve_35mm_grade_plan_and_ffmpeg_filtergraph(tmp_path: Path):
    otio_dummy = tmp_path / "dummy.otio"
    otio_dummy.write_text("{}", encoding="utf-8")
    plan = build_resolve_35mm_grade_plan(otio_dummy)

    assert plan["resolve_installed"] is True
    assert plan["assets"]["kodak2383_spec_present"] is True
    assert plan["assets"]["lamphouse_dctl_present"] is True
    assert plan["assets"]["answer_print_dctl_present"] is True
    assert len(plan["discovered_dctls"]) >= 2
    assert len(plan["node_graph"]) == 5

    vf = build_ffmpeg_35mm_look_vf()
    assert "curves=" in vf and "colorbalance=" in vf and "noise=" in vf

    # Confirm FFmpeg executes the 35mm filterchain cleanly
    out_frame = tmp_path / "graded.png"
    proc = subprocess.run(
        [
            find_ffmpeg(),
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc=duration=0.2:size=320x180:rate=24",
            "-vf",
            vf,
            "-frames:v",
            "1",
            str(out_frame),
        ],
        text=True,
        check=False,
        **_popen_kwargs(),
    )
    assert proc.returncode == 0, proc.stderr
    assert out_frame.is_file() and out_frame.stat().st_size > 0


# ---------------------------------------------------------------------------
# 3. Audio Finishing: Cut Fades, Timbre/RMS Match, Real MP4 Ref & Mastering
# ---------------------------------------------------------------------------


def test_clean_dialogue_and_apply_cut_fades_drops_edges_below_minus24db(tmp_path: Path):
    sr = 48000
    t = np.linspace(0.0, 2.0, sr * 2, endpoint=False, dtype=np.float32)
    # Hot 0.85-amplitude continuous wave with abrupt cut edges (approx -4.4 dBFS)
    hot_wave = (0.85 * np.sin(2.0 * np.pi * 220.0 * t)).astype(np.float32)
    in_wav = tmp_path / "hot_cut.wav"
    out_wav = tmp_path / "cleaned_faded.wav"
    sf.write(str(in_wav), hot_wave, sr)

    written = clean_dialogue_and_apply_cut_fades(in_wav, out_wav, fade_ms=30.0)
    assert written.is_file()

    cleaned, out_sr = sf.read(str(written), dtype="float32")
    assert out_sr == 48000
    n40 = int(0.040 * out_sr)
    head_db = _rms_db(cleaned[:n40])
    tail_db = _rms_db(cleaned[-n40:])
    mid_db = _rms_db(cleaned[len(cleaned) // 3 : 2 * len(cleaned) // 3])

    assert head_db <= -24.0, f"Head 40ms too hot: {head_db:.2f} dB"
    assert tail_db <= -24.0, f"Tail 40ms too hot: {tail_db:.2f} dB"
    assert mid_db > -15.0, f"Mid dialogue body over-attenuated: {mid_db:.2f} dB"


def test_extract_reference_and_unify_voice_timbre_matches_rms(tmp_path: Path):
    edl = EditDecisionList.load(REAL_EDL_PATH)
    real_dlg_clips = [
        it.source_path
        for it in edl.tracks["picture"].items
        if it.source_path and Path(it.source_path).is_file() and it.dialogue_line_ids
    ][:2]
    assert len(real_dlg_clips) >= 1

    ref_wav = tmp_path / "char_ref.wav"
    extract_character_voice_reference(real_dlg_clips, ref_wav, target_sec=4.0)
    ref_audio, ref_sr = sf.read(str(ref_wav), dtype="float32")
    assert ref_sr == 48000
    assert len(ref_audio) >= 48000

    # Create spectrally mismatched & quieter source voice (-12 dB lower + brighter tilt)
    sr = 48000
    t = np.linspace(0.0, 2.5, int(sr * 2.5), endpoint=False, dtype=np.float32)
    src_wave = (0.02 * np.sin(2.0 * np.pi * 160.0 * t) + 0.04 * np.sin(2.0 * np.pi * 2400.0 * t)).astype(np.float32)
    src_wav = tmp_path / "src_voice.wav"
    out_wav = tmp_path / "unified_voice.wav"
    sf.write(str(src_wav), src_wave, sr)

    unify_voice_timbre(src_wav, ref_wav, out_wav, backend="pedalboard")
    uni_audio, uni_sr = sf.read(str(out_wav), dtype="float32")
    assert uni_sr == 48000

    rms_diff_db = abs(_rms_db(uni_audio) - _rms_db(ref_audio))
    assert rms_diff_db <= 0.5, f"Unified voice RMS drifted by {rms_diff_db:.3f} dB"


def test_soundscape_plan_and_pedalboard_loudness_and_true_peak_mastering(tmp_path: Path):
    plan = build_cinema_soundscape_plan(REAL_EDL_PATH, REAL_CONTRACT_PATH)
    assert plan["engines"]["music"] == "ACE-Step-1.5"
    assert plan["engines"]["foley"] == "MMAudio"
    assert plan["engines"]["mmaudio_ready"] is True
    assert len(plan["music_cues"]) == 12
    assert len(plan["foley_cues"]) == 137
    assert len(plan["dialogue_windows"]) >= 120

    # 1. Standard speech + BGM + room tone + foley mix + ducking verification
    sr = 48000
    dur_s = 4.0
    n = int(sr * dur_s)
    t = np.linspace(0.0, dur_s, n, endpoint=False, dtype=np.float32)

    dlg = np.zeros(n, dtype=np.float32)
    dlg[int(0.8 * sr) : int(2.2 * sr)] = 0.16 * np.sin(2.0 * np.pi * 210.0 * t[int(0.8 * sr) : int(2.2 * sr)])
    bgm = (0.14 * np.sin(2.0 * np.pi * 110.0 * t)).astype(np.float32)
    rt = (0.015 * np.random.default_rng(7).normal(0.0, 1.0, size=n)).astype(np.float32)
    foley = (0.20 * np.sin(2.0 * np.pi * 380.0 * t[: int(0.4 * sr)])).astype(np.float32)

    dlg_p = tmp_path / "dlg.wav"
    bgm_p = tmp_path / "bgm.wav"
    rt_p = tmp_path / "rt.wav"
    foley_p = tmp_path / "foley.wav"
    mix_p = tmp_path / "master_mix.wav"
    sf.write(str(dlg_p), dlg, sr)
    sf.write(str(bgm_p), bgm, sr)
    sf.write(str(rt_p), rt, sr)
    sf.write(str(foley_p), foley, sr)

    res = mix_cinema_audio_pedalboard(
        dlg_p,
        mix_p,
        bgm_wav=bgm_p,
        room_tone_wav=rt_p,
        foley_tracks=[(foley_p, 2.6)],
        dialogue_windows=[(0.8, 2.2)],
        target_lufs=-16.0,
        max_true_peak_dbtp=-1.5,
    )
    assert res["bgm_mixed"] is True
    assert res["foley_count"] == 1
    assert abs(res["integrated_lufs"] - (-16.0)) <= 0.5
    assert res["true_peak_dbtp"] <= -1.5

    # Independently verify written master WAV loudness & ducking on disk
    import pyloudnorm as pyln
    from scipy import signal as scipy_signal

    mix_audio, mix_sr = sf.read(str(mix_p), dtype="float64", always_2d=True)
    assert mix_sr == 48000 and mix_audio.shape[1] == 2
    disk_lufs = float(pyln.Meter(mix_sr).integrated_loudness(mix_audio))
    assert abs(disk_lufs - (-16.0)) <= 0.5
    # Verify explicit dialogue_windows=(0.8, 2.2) ducked BGM when speech window is marked on silent dlg
    quiet_dlg_p = tmp_path / "quiet_dlg.wav"
    sf.write(str(quiet_dlg_p), np.full(n, 1e-5, dtype=np.float32), sr)
    duck_p = tmp_path / "duck_check.wav"
    mix_cinema_audio_pedalboard(
        quiet_dlg_p,
        duck_p,
        bgm_wav=bgm_p,
        dialogue_windows=[(1.0, 2.5)],
        duck_db=-12.0,
        target_lufs=-16.0,
        max_true_peak_dbtp=-1.5,
    )
    duck_audio, _ = sf.read(str(duck_p), dtype="float32")
    unducked_db = _rms_db(duck_audio[int(0.1 * sr) : int(0.7 * sr)])
    ducked_db = _rms_db(duck_audio[int(1.3 * sr) : int(2.2 * sr)])
    assert unducked_db - ducked_db >= 6.0, f"BGM ducking insufficient: {unducked_db:.2f} vs {ducked_db:.2f} dB"

    # 2. High-crest transient/plosive stress case must STILL strictly enforce <= -1.5 dBTP
    spiky = 0.06 * np.sin(2.0 * np.pi * 190.0 * t) + 0.03 * np.sin(2.0 * np.pi * 520.0 * t)
    bt = np.arange(int(0.025 * sr), dtype=np.float32) / sr
    burst = 0.85 * np.exp(-bt / 0.003) * np.sin(2.0 * np.pi * 3500.0 * bt)
    spiky[sr : sr + len(burst)] += burst
    spiky_p = tmp_path / "spiky_dlg.wav"
    spiky_mix_p = tmp_path / "spiky_mix.wav"
    sf.write(str(spiky_p), spiky.astype(np.float32), sr)

    res_spiky = mix_cinema_audio_pedalboard(
        spiky_p,
        spiky_mix_p,
        target_lufs=-16.0,
        max_true_peak_dbtp=-1.5,
    )
    spiky_disk, _ = sf.read(str(spiky_mix_p), dtype="float64", always_2d=True)
    up4 = scipy_signal.resample_poly(spiky_disk, 4, 1, axis=0)
    disk_tp_db = 20.0 * math.log10(max(1e-12, float(np.max(np.abs(up4))), float(np.max(np.abs(spiky_disk)))))
    assert res_spiky["true_peak_dbtp"] <= -1.5 and disk_tp_db <= -1.5, (
        f"Intersample true peak exceeded -1.5 dBTP ceiling: report={res_spiky['true_peak_dbtp']}, disk={disk_tp_db:.3f} dBTP"
    )
    assert abs(res_spiky["integrated_lufs"] - (-16.0)) <= 0.5


# ---------------------------------------------------------------------------
# 4. Netflix Timed-Text Subtitles & Backward Compatibility on Real Film EDL
# ---------------------------------------------------------------------------


def test_netflix_subtitles_fix_all_real_film_violations_and_preserve_legacy(tmp_path: Path):
    edl = EditDecisionList.load(REAL_EDL_PATH)
    contract = ProductionContract.load(REAL_CONTRACT_PATH)

    # Legacy default mode remains backward-compatible (ok=True when strict_netflix=False)
    legacy_srt = tmp_path / "legacy.srt"
    generate_subtitles_from_edl(edl, contract, legacy_srt)
    legacy_report = validate_subtitles_against_edl(legacy_srt, edl, contract)
    assert legacy_report["ok"] is True
    assert legacy_report["cue_count"] == 134
    assert legacy_report["netflix_compliant"] is False
    assert (
        legacy_report["cps_violations"]
        + legacy_report["short_cue_violations"]
        + legacy_report["overlaps"]
    ) >= 44

    # Strict flag turns baseline violations into explicit failure
    legacy_strict = validate_subtitles_against_edl(legacy_srt, edl, contract, strict_netflix=True)
    assert legacy_strict["ok"] is False

    # Netflix mode resolves ALL overlaps, CPS, short cues, and line-length violations
    netflix_srt = tmp_path / "netflix.srt"
    generate_subtitles_from_edl(edl, contract, netflix_srt, netflix_mode=True)
    nf_report = validate_subtitles_against_edl(netflix_srt, edl, contract, strict_netflix=True)

    assert nf_report["ok"] is True, nf_report["errors"]
    assert nf_report["overlaps"] == 0
    assert nf_report["gap_violations"] == 0
    assert nf_report["cps_violations"] == 0
    assert nf_report["short_cue_violations"] == 0
    assert nf_report["line_length_violations"] == 0
    assert nf_report["max_cps"] <= 20.0
    assert nf_report["netflix_compliant"] is True

    # Confirm redundant speaker prefixes are stripped on Netflix on-screen cues
    nf_text = netflix_srt.read_text(encoding="utf-8")
    assert "Michael (V.O.):" not in nf_text
    assert "Emily: You must be Michael." not in nf_text


def test_netflix_subtitles_synthetic_speaker_prefix_and_wrapping(tmp_path: Path):
    lines = [
        DialogueLineSpec("L1", "SC01", "SH01", "c1", "Wait!", 1, 10),
        DialogueLineSpec(
            "L2",
            "SC01",
            "SH02",
            "c2",
            "This is an extraordinary moment that changes everything we ever believed about love and respect in this quiet city.",
            2,
            72,
        ),
    ]
    c1 = CharacterSpec("c1", "Michael", "lead")
    c2 = CharacterSpec("c2", "Emily", "lead")
    shots = [
        ShotContractSpec("SH01", 1, "SC01", 72, ("c1",), (), ("L1",)),
        ShotContractSpec("SH02", 2, "SC01", 120, ("c2",), (), ("L2",)),
    ]
    contract = ProductionContract(
        production_id="syn_netflix",
        title="Syn Netflix",
        screenplay_hash=compute_screenplay_hash(lines),
        target_duration_frames=192,
        character_registry={"c1": c1, "c2": c2},
        scene_registry=[SceneSpec("SC01", 1, "Scene 1", "loc", 192)],
        shots=shots,
        approved_dialogue_manifest=lines,
    )
    dummy = tmp_path / "dummy.mp4"
    dummy.write_bytes(b"0")
    inputs = {
        "SH01": ShotMediaTimingInput(
            "SH01",
            ArtifactRecord("a1", "VIDEO", str(dummy), "h1", 1, validation_status="VERIFIED", actual_duration_frames=72),
            speech_start_frame=4,
            speech_end_frame=14,
        ),
        "SH02": ShotMediaTimingInput(
            "SH02",
            ArtifactRecord("a2", "VIDEO", str(dummy), "h2", 1, validation_status="VERIFIED", actual_duration_frames=120),
            speech_start_frame=4,
            speech_end_frame=80,
        ),
    }
    edl = build_edl_from_contract(contract, inputs)
    edl.tracks["subtitles"].items[0].metadata["text"] = "Michael: Wait!"
    edl.tracks["subtitles"].items[0].timeline_duration_frames = 10

    out_srt = tmp_path / "syn_nf.srt"
    generate_subtitles_from_edl(edl, contract, out_srt, netflix_mode=True)
    rep = validate_subtitles_against_edl(out_srt, edl, contract, strict_netflix=True)
    assert rep["ok"] is True
    assert rep["netflix_compliant"] is True
    assert "Michael:" not in out_srt.read_text(encoding="utf-8")

    # Explicit override keeps speaker prefix when requested
    out_pref = tmp_path / "syn_nf_pref.srt"
    generate_subtitles_from_edl(edl, contract, out_pref, netflix_mode=True, include_speaker_prefix=True)
    assert "Emily:" in out_pref.read_text(encoding="utf-8")



# ---------------------------------------------------------------------------
# 5. Stage 2: Crowd Continuity Lock, Live-Action Upscaler & Real-Clip QA
# ---------------------------------------------------------------------------


def test_stage2_scene_crowd_lock_qapolicy_continuity_and_prompt_compiler():
    # Backward compatibility: real production contract still preserves signed EDL hash
    real_contract = ProductionContract.load(REAL_CONTRACT_PATH)
    real_edl = EditDecisionList.load(REAL_EDL_PATH)
    assert real_contract.contract_hash() == real_edl.contract_hash

    # SceneSpec crowd_state & QAPolicy Hollywood threshold defaults + round-trip
    sc_full = SceneSpec(
        "SC11",
        11,
        "Rooftop Proposal",
        "rooftop",
        1440,
        crowd_state="full_audience",
        expected_background_people_range=(10, 30),
    )
    sc_round = SceneSpec.from_dict(sc_full.to_dict())
    assert sc_round.crowd_state == "full_audience"
    assert sc_round.expected_background_people_range == (10, 30)

    pol = QAPolicy()
    assert pol.max_freeze_frame_ratio == 0.45
    assert pol.max_splice_jumpcut_ratio == 3.0
    assert pol.max_subtitle_cps == 20.0
    assert pol.min_subtitle_duration_sec == 1.2
    assert pol.enable_strict_content_word_check is True
    assert pol.min_face_identity_similarity == 0.60

    # Prompt compiler enforces positive crowd lock and refuses ZERO extra person under full_audience
    director = CinematographyDirector(provider="muse_video_default")
    sh_full = director.direct_shot(
        shot_id="SC11_SH053A",
        scene_id="SC11",
        story_beat="Michael proposes in front of applauding guests. ZERO extra person/shoulder.",
        emotion="love",
        emotion_intensity=0.85,
        duration_frames=144,
        active_speaker_id="MICHAEL",
        visible_characters=["MICHAEL", "EMILY"],
        dialogue_text="Emily, will you marry me?",
    )
    compiled_full = compile_cinematic_muse_prompt(sh_full, scene_spec=sc_full)
    assert "zero extra" not in compiled_full.full_prompt.lower()
    assert "soft-focus audience" in compiled_full.full_prompt.lower()
    assert any("CROWD_POLICY_CONFLICT" in w for w in compiled_full.warnings)

    # Prompt compiler flags crowd call under crowd_state='empty'
    sc_empty = SceneSpec("SC11", 11, "Rooftop", "rooftop", 1440, crowd_state="empty")
    sh_empty_bad = director.direct_shot(
        shot_id="SC11_SH051A",
        scene_id="SC11",
        story_beat="Guests applaud near the table.",
        emotion="tension",
        emotion_intensity=0.60,
        duration_frames=144,
        active_speaker_id="MICHAEL",
        visible_characters=["MICHAEL"],
        dialogue_text="Look around.",
    )
    compiled_emp = compile_cinematic_muse_prompt(sh_empty_bad, scene_spec=sc_empty)
    assert any("CROWD_CONTINUITY_CONFLICT" in w for w in compiled_emp.warnings)

    # SpatialContinuityEngine catches empty vs applauding guests inside the same scene
    cont = SpatialContinuityEngine().validate_scene_crowd_continuity(
        [
            {"shot_id": "SC11_SH051A", "scene_id": "SC11", "action": "Empty restaurant with vacant chairs and zero guests."},
            {"shot_id": "SC11_SH053A", "scene_id": "SC11", "action": "Applauding guests celebrate behind Michael and Emily."},
        ]
    )
    assert cont.status == "FAIL"
    assert any(i.code == "CROWD_CONTINUITY_CONFLICT" for i in cont.issues)


def test_stage2_upscaler_profile_blocks_anime_model_on_live_action():
    assert MODEL_NAME == "realesr-animevideov3"
    assert DEFAULT_UPSCALER_PROFILE == "cinema_live_action"
    assert "cinema_live_action" in UPSCALER_PROFILES
    assert "anime" in UPSCALER_PROFILES

    live_prof = resolve_upscaler_profile("cinema_live_action")
    assert live_prof["profile"] == "cinema_live_action"
    assert live_prof["model_name"] != "realesr-animevideov3"
    assert "realesr-animevideov3" in live_prof["forbidden_models"]
    assert "SeedVR2" in live_prof["preferred_heavy_models"]

    anime_prof = resolve_upscaler_profile("anime")
    assert anime_prof["profile"] == "anime"
    assert anime_prof["model_name"] == "realesr-animevideov3"


def test_stage2_real_clip_regression_sc11_sh052b_reversed_dolly_and_pan_flow(tmp_path: Path):
    # Lateral pan must subtract global translation before computing radial divergence
    pan_mp4 = generate_synthetic_camera_clip(
        tmp_path / "pan_right.mp4",
        motion_kind="pan_right",
        duration_s=2.0,
        width=320,
        height=180,
    )
    m_pan = estimate_camera_motion_cv(pan_mp4)
    assert m_pan.detected_motion_class == "pan_right"
    assert abs(m_pan.radial_divergence) < 0.08

    # Real clip defect #1: SC11_SH052B.mp4 expected dolly_out -> REVERSED_DOLLY_FOREGROUND_GROWTH
    sc11_52b = REAL_PROJECT_DIR / "03_raw_clips" / "scene_11" / "SC11_SH052B.mp4"
    assert sc11_52b.is_file()
    res_dolly = evaluate_clip_camera_motion(
        sc11_52b,
        expected_movement_id="dolly_out",
        shot_id="SC11_SH052B",
    )
    assert res_dolly.status == "FAIL"
    assert res_dolly.measured_metrics["fg_scale_ratio"] >= 1.12
    assert res_dolly.measured_metrics["reversed_dolly_detected"] is True
    assert any("REVERSED_DOLLY_FOREGROUND_GROWTH" in iss for iss in res_dolly.issues)


def test_stage2_real_clip_regression_freeze_jumpcut_crowd_teleport_and_word_drift():
    # Real clip defect #2A: SC07_SH031B.mp4 frozen shot (> 45% near-still frames)
    sc07_31b = REAL_PROJECT_DIR / "03_raw_clips" / "scene_07" / "SC07_SH031B.mp4"
    assert sc07_31b.is_file()
    rep_freeze = detect_freeze_and_jumpcuts(sc07_31b)
    assert rep_freeze["ok"] is False
    assert rep_freeze["frozen_shot_detected"] is True
    assert rep_freeze["near_still_ratio"] > 0.45
    assert "FROZEN_SHOT_DETECTED" in rep_freeze["issue_codes"]

    # Real clip defect #2B: prepared SC02_SH006A.mp4 splice jump-cut spike (>= 3.0x median)
    sc02_06a = REAL_PROJECT_DIR / "05_master" / "prepared_clips" / "SC02_SH006A.mp4"
    assert sc02_06a.is_file()
    rep_jump = detect_freeze_and_jumpcuts(sc02_06a)
    assert rep_jump["ok"] is False
    assert rep_jump["splice_jumpcut_detected"] is True
    assert rep_jump["jump_ratio"] >= 3.0
    assert "SPLICE_JUMPCUT_DETECTED" in rep_jump["issue_codes"]

    # Real clip defect #3: Scene 11 crowd teleport (0 background people -> >= 4 guests)
    sc11_clips = [
        REAL_PROJECT_DIR / "03_raw_clips" / "scene_11" / "SC11_SH051A.mp4",
        REAL_PROJECT_DIR / "03_raw_clips" / "scene_11" / "SC11_SH052B.mp4",
        REAL_PROJECT_DIR / "03_raw_clips" / "scene_11" / "SC11_SH053A.mp4",
    ]
    for cp in sc11_clips:
        assert cp.is_file()
    rep_crowd = audit_scene_crowd_consistency(sc11_clips)
    assert rep_crowd["ok"] is False
    assert rep_crowd["crowd_teleport_detected"] is True
    assert rep_crowd["min_background_count"] == 0
    assert rep_crowd["max_background_count"] >= 4
    assert "CROWD_TELEPORT_DETECTED" in rep_crowd["issue_codes"]

    # Real defect #4: SC09_SH045B content word drift ("There's" -> "It's") despite high string similarity
    rep_drift = detect_content_word_substitutions(
        "There's something I've been wanting to ask you.",
        "It's something I've been wanting to ask you.",
    )
    assert rep_drift["ok"] is False
    assert rep_drift["content_word_drift_detected"] is True
    assert rep_drift["normalized_similarity"] >= 0.90
    assert "CONTENT_WORD_DRIFT" in rep_drift["issue_codes"]
    assert any(s["expected"] == "there" and s["actual"] == "it" for s in rep_drift["substitutions"])

    # Clean match with harmless filler passes
    rep_clean = detect_content_word_substitutions(
        "There's something I've been wanting to ask you.",
        "Um, there's something I've been wanting to ask you.",
    )
    assert rep_clean["ok"] is True


def test_stage2_automated_qa06_visual_identity_and_hollywood_gates_wiring():
    contract = ProductionContract.load(REAL_CONTRACT_PATH)
    qa = CentralQAEngine()

    char_refs = {
        cid: str(Path(cs.reference_asset_path))
        for cid, cs in contract.character_registry.items()
        if cs.reference_asset_path and Path(cs.reference_asset_path).is_file()
    }
    assert len(char_refs) >= 2

    shot_frames = {
        "SC01_SH002A": {"path": str(REAL_PROJECT_DIR / "01_storyboard" / "frames" / "SC01_SH002A.png"), "character_ids": ["MICHAEL"]},
        "SC01_SH002B": {"path": str(REAL_PROJECT_DIR / "01_storyboard" / "frames" / "SC01_SH002B.png"), "character_ids": ["EMILY"]},
        "SC11_SH052A": {"path": str(REAL_PROJECT_DIR / "01_storyboard" / "frames" / "SC11_SH052A.png"), "character_ids": ["MICHAEL"]},
        "SC11_SH052B": {"path": str(REAL_PROJECT_DIR / "01_storyboard" / "frames" / "SC11_SH052B.png"), "character_ids": ["EMILY"]},
    }
    scores = compute_visual_identity_scores(shot_frames, char_refs)
    assert set(scores.keys()) == set(shot_frames.keys())
    for val in scores.values():
        assert isinstance(val, float)
        assert 0.0 <= val <= 1.0

    g6 = qa.gate_06_visual_continuity(contract, shot_frames=shot_frames, character_refs=char_refs)
    assert g6.gate_id == "QA_06_VISUAL_CONTINUITY"
    assert isinstance(g6.measured_metrics.get("scores"), dict)
    assert g6.measured_metrics["scores"] == scores

    hollywood = qa.evaluate_hollywood_gates(
        contract,
        shot_frames=shot_frames,
        character_refs=char_refs,
        scene_clips={
            "SC11": [
                REAL_PROJECT_DIR / "03_raw_clips" / "scene_11" / "SC11_SH051A.mp4",
                REAL_PROJECT_DIR / "03_raw_clips" / "scene_11" / "SC11_SH052B.mp4",
                REAL_PROJECT_DIR / "03_raw_clips" / "scene_11" / "SC11_SH053A.mp4",
            ]
        },
        clip_paths={
            "SC07_SH031B": REAL_PROJECT_DIR / "03_raw_clips" / "scene_07" / "SC07_SH031B.mp4",
            "SC02_SH006A": REAL_PROJECT_DIR / "05_master" / "prepared_clips" / "SC02_SH006A.mp4",
        },
        dialogue_asr_pairs={
            "SC09_SH045B": (
                "There's something I've been wanting to ask you.",
                "It's something I've been wanting to ask you.",
            )
        },
    )
    assert hollywood["status"] == "FAIL"
    for expected_code in (
        "CROWD_TELEPORT_DETECTED",
        "FROZEN_SHOT_DETECTED",
        "SPLICE_JUMPCUT_DETECTED",
        "CONTENT_WORD_DRIFT",
    ):
        assert expected_code in hollywood["issue_codes"]
    assert "QA_06_VISUAL_CONTINUITY" in hollywood["gates"]
    assert hollywood["gates"]["QA_06E_CROWD_CONTINUITY"]["status"] == "FAIL"
    assert hollywood["gates"]["QA_06F_TEMPORAL_FREEZE_JUMPCUT"]["status"] == "FAIL"
    assert hollywood["gates"]["QA_05B_CONTENT_WORD_DRIFT"]["status"] == "FAIL"



# ---------------------------------------------------------------------------
# 6. Stage 3: Surgical Repairs, Anti-Skip Enforcer, Skill & Real Audit
# ---------------------------------------------------------------------------


def test_stage3_surgical_repair_dispatchers_and_plan(tmp_path: Path):
    # 1. Colab offload manifests for heavy 16GB+ diffusion repairs on RTX 3050 8GB
    sc11_52b = REAL_PROJECT_DIR / "03_raw_clips" / "scene_11" / "SC11_SH052B.mp4"
    dummy_wav = tmp_path / "line.wav"
    dummy_wav.write_bytes(b"RIFF0000WAVE")

    lip_res = repair_shot_lipsync(sc11_52b, dummy_wav, tmp_path / "lip_out.mp4")
    assert lip_res["execution_profile"] == "COLAB_OFFLOAD_16GB_PLUS"
    assert lip_res["offload_required"] is True
    assert Path(lip_res["manifest_path"]).is_file()

    recam_res = recapture_camera_trajectory(sc11_52b, "dolly_out", tmp_path / "recam_out.mp4")
    assert recam_res["execution_profile"] == "COLAB_OFFLOAD_16GB_PLUS"
    assert recam_res["backend_selected"] == "ReCamMaster"
    assert recam_res["offload_required"] is True
    assert Path(recam_res["manifest_path"]).is_file()

    # 2. Local unfreeze on real frozen shot SC07_SH031B.mp4 eliminates freeze defect
    sc07_31b = REAL_PROJECT_DIR / "03_raw_clips" / "scene_07" / "SC07_SH031B.mp4"
    unfrozen_mp4 = tmp_path / "SC07_SH031B_unfrozen.mp4"
    uf_res = unfreeze_static_shot(sc07_31b, unfrozen_mp4)
    assert uf_res["status"] == "REPAIRED_LOCAL"
    assert unfrozen_mp4.is_file() and unfrozen_mp4.stat().st_size > 0
    assert uf_res["before_qa"]["frozen_shot_detected"] is True
    assert uf_res["after_qa"]["frozen_shot_detected"] is False
    assert uf_res["after_qa"]["near_still_ratio"] < 0.45

    # 3. Local Practical-RIFE / optical-flow splice bridge on real SC02_SH006A.mp4
    sc02_06a = REAL_PROJECT_DIR / "05_master" / "prepared_clips" / "SC02_SH006A.mp4"
    bridged_mp4 = tmp_path / "SC02_SH006A_bridged.mp4"
    br_res = bridge_splice_with_rife(sc02_06a, [1.33], bridged_mp4)
    assert br_res["status"] == "REPAIRED_LOCAL"
    assert bridged_mp4.is_file() and bridged_mp4.stat().st_size > 0
    assert "CUTAWAY_OR_REACTION_INSERT" in br_res["recommendations"]
    assert br_res["before_qa"]["splice_jumpcut_detected"] is True
    assert br_res["after_qa"]["splice_jumpcut_detected"] is False

    # 4. Deterministic defect-to-repair planner across every defect category
    findings = [
        {"defect_code": "REVERSED_DOLLY_FOREGROUND_GROWTH", "shot_id": "SC11_SH052B", "expected_movement_id": "dolly_out"},
        {"defect_code": "FROZEN_SHOT_DETECTED", "shot_id": "SC07_SH031B"},
        {"defect_code": "SPLICE_JUMPCUT_DETECTED", "shot_id": "SC02_SH006A", "metrics": {"jump_ratio": 3.93}},
        {"defect_code": "CROWD_TELEPORT_DETECTED", "shot_id": "SC11_SH051A", "scene_id": "SC11"},
        {"defect_code": "CONTENT_WORD_DRIFT", "shot_id": "SC09_SH045B"},
        {"defect_code": "LIPSYNC_MISMATCH", "shot_id": "SC04_SH017C"},
        {"defect_code": "LOW_RESOLUTION", "shot_id": "MASTER"},
    ]
    plan_path = tmp_path / "repair_plan.json"
    plan = build_surgical_repair_plan(findings, plan_path)
    assert plan_path.is_file()
    assert plan["total_findings"] == 7
    by_code = {a["defect_code"]: a for a in plan["actions"]}
    assert by_code["REVERSED_DOLLY_FOREGROUND_GROWTH"]["action"] == "RECAPTURE_CAMERA_TRAJECTORY"
    assert by_code["FROZEN_SHOT_DETECTED"]["action"] == "UNFREEZE_STATIC_SHOT"
    assert by_code["SPLICE_JUMPCUT_DETECTED"]["action"] == "BRIDGE_SPLICE_WITH_RIFE"
    assert "CUTAWAY_OR_REACTION_INSERT" in by_code["SPLICE_JUMPCUT_DETECTED"]["recommendations"]
    assert by_code["CROWD_TELEPORT_DETECTED"]["action"] == "REGEN_REQUIRED"
    assert by_code["CROWD_TELEPORT_DETECTED"]["regen_required"] is True
    assert by_code["CONTENT_WORD_DRIFT"]["regen_required"] is True
    assert by_code["LIPSYNC_MISMATCH"]["action"] == "REPAIR_SHOT_LIPSYNC"
    assert by_code["LOW_RESOLUTION"]["action"] == "UPSCALE_4K_CINEMA_LIVE_ACTION"
    assert "realesr-animevideov3" in plan["upscaler_profile"]["forbidden_models"]


def test_stage3_anti_skip_sequential_enforcer_and_cli(tmp_path: Path):
    assert HOLLYWOOD_STAGE_SEQUENCE == ORCH_HOLLYWOOD_STAGE_SEQUENCE
    assert len(HOLLYWOOD_STAGE_SEQUENCE) == 5

    # Minimal isolated fixture project
    proj = tmp_path / "proj"
    proj.mkdir()
    audit_dir = tmp_path / "audit_out"

    # Negative: skipping Stage 0 / running Stage 1..4 out of order MUST raise StageOrderViolationError
    for skipped_stage in (1, 2, 3, 4):
        with pytest.raises(StageOrderViolationError):
            run_stage(skipped_stage, proj, out_dir=audit_dir)

    # Negative CLI: --hollywood-stage 2 without Stage 1 receipt must exit non-zero
    cli_skip = subprocess.run(
        [
            sys.executable,
            str(REPO_ROOT / "main.py"),
            "--hollywood-stage",
            "2",
            "--project-dir",
            str(proj),
            "--out-dir",
            str(audit_dir),
        ],
        cwd=str(REPO_ROOT),
        text=True,
        check=False,
        **_popen_kwargs(),
    )
    assert cli_skip.returncode != 0

    # CLI --hollywood-arsenal prints valid JSON
    cli_ars = subprocess.run(
        [sys.executable, str(REPO_ROOT / "main.py"), "--hollywood-arsenal"],
        cwd=str(REPO_ROOT),
        text=True,
        check=False,
        **_popen_kwargs(),
    )
    assert cli_ars.returncode == 0, cli_ars.stderr
    ars_json = json.loads(cli_ars.stdout)
    assert ars_json["execution_profile"] == "LOCAL_RTX3050_8GB"

    # Positive sequential Stage 0 -> 1 -> 2 -> 3 -> 4 succeeds with valid SHA-256 chain
    audit_res = run_hollywood_audit(proj, out_dir=audit_dir, include_4k_upscale_check=False)
    assert audit_res["ok"] is True
    assert audit_res["chain_verified"] is True

    chain = verify_hollywood_stage_chain(audit_dir, up_to_stage=4)
    assert chain["ok"] is True
    assert len(chain["chain"]) == 5
    for idx in range(1, 5):
        assert chain["chain"][idx]["predecessor_receipt_sha256"] == chain["chain"][idx - 1]["receipt_sha256"]

    orch = ProductionOrchestrator(proj)
    assert orch.verify_hollywood_stage_chain(audit_dir)["ok"] is True

    # Tampering with stage_1_receipt.json MUST break verification and block downstream stages
    r1_path = audit_dir / "stage_1_receipt.json"
    r1 = json.loads(r1_path.read_text(encoding="utf-8"))
    r1["checks"]["tampered"] = True
    r1_path.write_text(json.dumps(r1, indent=2), encoding="utf-8")

    with pytest.raises(StageOrderViolationError):
        verify_hollywood_stage_chain(audit_dir, up_to_stage=4)
    with pytest.raises(StageOrderViolationError):
        run_stage(2, proj, out_dir=audit_dir)


def test_stage3_official_skill_yaml_and_symbols():
    skill_dir = Path(r"C:\Users\Admin\.gemini\config\skills\hollywood-cinema-finishing")
    skill_md = skill_dir / "SKILL.md"
    arsenal_md = skill_dir / "ARSENAL.md"
    assert skill_md.is_file()
    assert arsenal_md.is_file()

    text = skill_md.read_text(encoding="utf-8")
    m = re.match(r"^---\s*\n(.*?)\n---\s*\n", text, flags=re.DOTALL)
    assert m is not None, "SKILL.md missing YAML frontmatter"
    fm = yaml.safe_load(m.group(1))
    assert fm["name"] == "hollywood-cinema-finishing"
    assert isinstance(fm["description"], str) and len(fm["description"].strip()) >= 40
    assert fm.get("disable-model-invocation") is not True

    for heading in ("Stage 0", "Stage 1", "Stage 2", "Stage 3", "Stage 4", "Done when"):
        assert heading in text, f"SKILL.md missing sequential section/criteria: {heading}"

    # Verify every CLI flag cited in SKILL.md exists in main.py --help
    help_proc = subprocess.run(
        [sys.executable, str(REPO_ROOT / "main.py"), "--help"],
        cwd=str(REPO_ROOT),
        text=True,
        check=False,
        **_popen_kwargs(),
    )
    assert help_proc.returncode == 0
    for flag in sorted(set(re.findall(r"--hollywood-[a-z-]+|--project-dir|--out-dir", text))):
        assert flag in help_proc.stdout, f"Flag {flag} cited in SKILL.md missing from main.py --help"

    # Verify every studio.* module and function cited in SKILL.md exists
    cited_modules = sorted(set(re.findall(r"studio\.[a-zA-Z0-9_]+", text)))
    assert len(cited_modules) >= 6
    loaded_mods = [importlib.import_module(mod) for mod in cited_modules]
    cited_funcs = sorted(set(re.findall(r"([a-zA-Z_][a-zA-Z0-9_]*)\(", text)))
    builtins_ignore = {"print"}
    for fn in cited_funcs:
        if fn in builtins_ignore:
            continue
        exists = any(
            hasattr(mod, fn)
            or any(hasattr(getattr(mod, cls), fn) for cls in dir(mod) if isinstance(getattr(mod, cls), type))
            for mod in loaded_mods
        )
        assert exists, f"Symbol {fn}() cited in SKILL.md not found in imported studio modules"


def test_stage3_real_project_end_to_end_audit_and_master_integrity():
    audit_dir = REAL_PROJECT_DIR / "07_hollywood_audit"
    assert audit_dir.is_dir()

    # 1. Verify Stage 0..4 receipts exist and hash chain is intact
    for idx in range(5):
        assert (audit_dir / f"stage_{idx}_receipt.json").is_file()
    chain = verify_hollywood_stage_chain(audit_dir, up_to_stage=4)
    assert chain["ok"] is True and len(chain["chain"]) == 5

    # 2. Verify Stage 1 real artifacts inside 07_hollywood_audit
    tl = otio.adapters.read_from_file(str(audit_dir / "the_date_that_changed_everything.otio"))
    v1 = next(tr for tr in tl.tracks if tr.name == "V1_Picture")
    assert sum(1 for item in v1 if isinstance(item, otio.schema.Clip)) == 137

    with Image.open(audit_dir / "opening_title_card.png") as im:
        assert im.mode == "RGBA" and im.size == (1920, 1080)
        rgba = np.asarray(im)
        assert int(rgba[rgba.shape[0] // 2, rgba.shape[1] // 2, 3]) == 0

    edl = EditDecisionList.load(REAL_EDL_PATH)
    contract = ProductionContract.load(REAL_CONTRACT_PATH)
    srt_rep = validate_subtitles_against_edl(
        audit_dir / "the_date_that_changed_everything_netflix.srt",
        edl,
        contract,
        strict_netflix=True,
    )
    assert srt_rep["ok"] is True
    assert srt_rep["cps_violations"] == 0
    assert srt_rep["overlaps"] == 0
    assert srt_rep["short_cue_violations"] == 0
    assert srt_rep["netflix_compliant"] is True

    end_timings = json.loads((audit_dir / "end_card_timings.json").read_text(encoding="utf-8"))
    assert end_timings["black_gap_sec"] == 0.0
    assert end_timings["card_st"] < end_timings["fade_black_end"]

    # 3. Verify Stage 2 findings & Stage 3 repair plan & Stage 4 summary
    f2 = json.loads((audit_dir / "stage_2_findings.json").read_text(encoding="utf-8"))
    f3 = json.loads((audit_dir / "stage_3_repair_plan.json").read_text(encoding="utf-8"))
    summary = json.loads((audit_dir / "hollywood_audit_summary.json").read_text(encoding="utf-8"))
    assert f2["findings_count"] >= 4
    assert f3["total_findings"] == f2["findings_count"]
    assert summary["final_status"] == "PASS"
    assert summary["chain_verified"] is True
    assert summary["protected_master"]["verified_unmodified"] is True

    # 4. Protected V1 master SHA-256 unchanged
    v1_master = REAL_PROJECT_DIR / "05_master" / PROTECTED_V1_MASTER_NAME
    assert v1_master.is_file()
    assert compute_sha256(v1_master) == PROTECTED_V1_MASTER_SHA256
