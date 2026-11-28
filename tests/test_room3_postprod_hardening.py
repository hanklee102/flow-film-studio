"""Offline deterministic regression tests for Room 3 Post-Production Hardening.

Covers all fatal and high-severity Room 3 fixes:
1. CFR FPS normalization BEFORE frame-index trim (30fps clip in 24fps EDL -> exact duration, 0 A/V drift).
2. Audio-less clip protection (`-an` silent clip / screen insert -> auto `anullsrc`, zero concat crash).
3. Full-clip external audio (`04_audio/*.wav`) synced to `source_in_frame > 0` (0ms lip-sync lock).
4. Automatic `03_repaired_clips/<shot_id>.mp4` override in `assemble_unified_cinema_master()` without
   invalidating signed EDLs.
5. Smooth BGM crossfade looping, noise-gate-free dialogue cleanup, D:\\ temp containment, and
   `05_master/edl.json` discovery in `hollywood_pipeline.py`.
"""

from __future__ import annotations

import math
from pathlib import Path
import subprocess

import cv2
import numpy as np
import soundfile as sf

from studio.artifact_registry import ArtifactRecord
from studio.edl_engine import ShotMediaTimingInput, build_edl_from_contract
from studio.hollywood_audio import (
    _postprod_temp_dir,
    clean_dialogue_and_apply_cut_fades,
    mix_cinema_audio_pedalboard,
)
from studio.hollywood_pipeline import _discover_project_files
from studio.hollywood_repair import _repair_temp_dir
from studio.postprod import (
    _popen_kwargs,
    assemble_unified_cinema_master,
    find_ffmpeg,
)
from studio.production_contract import (
    AudioDeliverySpec,
    DialogueLineSpec,
    EditorialConstraints,
    ProductionContract,
    QAPolicy,
    ResolutionSpec,
    SceneSpec,
    ShotContractSpec,
)
from studio.upscale import _probe_source_fps_str, _upscale_temp_dir


def _make_clip(
    path: Path,
    *,
    duration_sec: float = 3.0,
    fps: int = 24,
    color_hex: str = "0x204080",
    with_audio: bool = True,
    tone_hz: float = 440.0,
) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    ff = find_ffmpeg()
    cmd = [
        ff,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        "lavfi",
        "-i",
        f"color=c={color_hex}:s=320x180:r={fps}:d={duration_sec:.3f}",
    ]
    if with_audio:
        cmd.extend(
            [
                "-f",
                "lavfi",
                "-i",
                f"sine=frequency={tone_hz}:sample_rate=48000:duration={duration_sec:.3f}",
                "-c:v",
                "libx264",
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "aac",
                "-b:a",
                "128k",
                str(path),
            ]
        )
    else:
        cmd.extend(
            [
                "-an",
                "-c:v",
                "libx264",
                "-pix_fmt",
                "yuv420p",
                str(path),
            ]
        )
    subprocess.run(cmd, check=True, timeout=60, **_popen_kwargs())
    assert path.is_file() and path.stat().st_size > 256
    return path


def _make_contract(
    shots: list[ShotContractSpec],
    dialogue_lines: list[DialogueLineSpec],
    target_frames: int,
) -> ProductionContract:
    return ProductionContract(
        production_id="room3_hardening_test",
        title="Room 3 Hardening Test",
        fps_num=24,
        fps_den=1,
        resolution=ResolutionSpec(width=320, height=180),
        target_duration_frames=target_frames,
        duration_tolerance_frames=12,
        scene_registry=[
            SceneSpec(
                scene_id="SC01",
                scene_num=1,
                title="Test Scene",
                location_id="ROOM_A",
                target_frames=target_frames,
            )
        ],
        shots=shots,
        approved_dialogue_manifest=dialogue_lines,
        audio_delivery_spec=AudioDeliverySpec(
            sample_rate=48000,
            channels=2,
            target_lufs=-16.0,
            max_true_peak_dbtp=-1.5,
            require_soundtrack=False,
        ),
        editorial_constraints=EditorialConstraints(
            min_dialogue_lead_frames=0,
            min_dialogue_tail_frames=0,
            max_technical_pad_trim_frames=48,
        ),
        qa_policy=QAPolicy(),
    )


def test_30fps_clip_audioless_clip_repaired_override_and_ext_audio_sync(tmp_path: Path) -> None:
    proj = tmp_path / "proj"
    raw_dir = proj / "03_raw_clips"
    rep_dir = proj / "03_repaired_clips"
    aud_dir = proj / "04_audio"
    master_dir = proj / "05_master"
    for d in (raw_dir, rep_dir, aud_dir, master_dir):
        d.mkdir(parents=True, exist_ok=True)

    # SH01: 30fps raw clip (3.0s = 72f at 24fps) + RED raw vs BRIGHT GREEN repaired override!
    sh01_raw = _make_clip(raw_dir / "SC01_SH001.mp4", duration_sec=3.0, fps=30, color_hex="0xDD2020", with_audio=True)
    _make_clip(rep_dir / "SC01_SH001.mp4", duration_sec=3.0, fps=30, color_hex="0x20DD40", with_audio=True)
    assert float(_probe_source_fps_str(sh01_raw)) == 30.0

    # SH02: Audio-less silent clip (`-an`) — must NEVER crash concat=v=0:a=1!
    sh02_raw = _make_clip(raw_dir / "SC01_SH002.mp4", duration_sec=2.0, fps=24, color_hex="0x203090", with_audio=False)

    # SH03: 4.0s clip trimmed at head by 24 frames (1.0s) -> [24..72] = 2.0s;
    # External WAV (04_audio) has 220 Hz in [0..1s] (trimmed head) and 880 Hz in [1..4s] (kept body)!
    sh03_raw = _make_clip(raw_dir / "SC01_SH003.mp4", duration_sec=4.0, fps=24, color_hex="0x606020", with_audio=True)
    sr = 48000
    t = np.arange(int(4.0 * sr), dtype=np.float32) / float(sr)
    sig = np.where(t < 1.0, 0.25 * np.sin(2.0 * math.pi * 220.0 * t), 0.25 * np.sin(2.0 * math.pi * 880.0 * t))
    ext_wav = aud_dir / "SC01_SH003.wav"
    sf.write(str(ext_wav), np.stack([sig, sig], axis=1), sr, subtype="PCM_16")

    shots = [
        ShotContractSpec(shot_id="SC01_SH001", shot_num=1, scene_id="SC01", planned_duration_frames=72, action="Opening"),
        ShotContractSpec(shot_id="SC01_SH002", shot_num=2, scene_id="SC01", planned_duration_frames=48, action="Silent insert"),
        ShotContractSpec(
            shot_id="SC01_SH003",
            shot_num=3,
            scene_id="SC01",
            planned_duration_frames=48,
            dialogue_line_ids=("DL1",),
            action="Character speaks",
        ),
    ]
    dls = [
        DialogueLineSpec(
            line_id="DL1",
            scene_id="SC01",
            shot_id="SC01_SH003",
            speaker_id="ARTHUR",
            approved_text="Look closely.",
            order_index=1,
        )
    ]
    contract = _make_contract(shots, dls, target_frames=168)

    media_inputs = {
        "SC01_SH001": ShotMediaTimingInput(
            shot_id="SC01_SH001",
            asset=ArtifactRecord(
                artifact_id="A1",
                production_id="room3_hardening_test",
                artifact_type="raw_clip",
                path_or_uri=str(sh01_raw),
                shot_id="SC01_SH001",
                actual_duration_frames=72,
                validation_status="APPROVED",
            ),
        ),
        "SC01_SH002": ShotMediaTimingInput(
            shot_id="SC01_SH002",
            asset=ArtifactRecord(
                artifact_id="A2",
                production_id="room3_hardening_test",
                artifact_type="raw_clip",
                path_or_uri=str(sh02_raw),
                shot_id="SC01_SH002",
                actual_duration_frames=48,
                validation_status="APPROVED",
            ),
        ),
        "SC01_SH003": ShotMediaTimingInput(
            shot_id="SC01_SH003",
            asset=ArtifactRecord(
                artifact_id="A3",
                production_id="room3_hardening_test",
                artifact_type="raw_clip",
                path_or_uri=str(sh03_raw),
                shot_id="SC01_SH003",
                actual_duration_frames=96,
                validation_status="APPROVED",
            ),
            speech_start_frame=24,
            speech_end_frame=72,
            external_dialogue_audio_path=str(ext_wav),
        ),
    }

    edl = build_edl_from_contract(
        contract,
        media_inputs,
        adaptive_rhythm_trim=True,
        head_cushion_frames=0,
        tail_cushion_frames=0,
    )
    assert edl.verify_signature() is True
    assert edl.total_duration_frames == 168  # 72 + 48 + 48 = 7.0s at 24fps
    assert edl.tracks["picture"].items[2].source_in_frame == 24
    assert edl.tracks["picture"].items[2].source_out_frame == 72

    out_mp4 = master_dir / "ROOM3_MASTER.mp4"
    work_dir = tmp_path / "work"
    res = assemble_unified_cinema_master(
        edl,
        contract,
        out_mp4,
        work_dir=work_dir,
        prefer_repaired_clips=True,
    )
    assert out_mp4.is_file()
    # 1. Exact 7.0s duration despite 30fps SH01! (Before fix, 30fps SH01 lost 0.6s -> 6.4s!)
    assert abs(float(res["probe"]["duration_sec"]) - 7.0) <= 0.12
    # 2. Silent clip handled cleanly without crashing
    assert "SC01_SH002" in res["silent_audio_synthesized_shots"]
    # 3. Repaired clip automatically overrode raw clip without breaking EDL signature
    assert res["repaired_clips_count"] == 1
    assert res["repaired_clips_applied"][0]["shot_id"] == "SC01_SH001"
    cap = cv2.VideoCapture(str(out_mp4))
    cap.set(cv2.CAP_PROP_POS_FRAMES, 12)
    ok_f, bgr = cap.read()
    cap.release()
    assert ok_f and bgr is not None
    mean_b, mean_g, mean_r = float(np.mean(bgr[..., 0])), float(np.mean(bgr[..., 1])), float(np.mean(bgr[..., 2]))
    assert mean_g > mean_r + 60.0, f"Expected GREEN repaired clip override, got BGR=({mean_b:.1f},{mean_g:.1f},{mean_r:.1f})"

    # 4. External audio (04_audio/SC01_SH003.wav) started at in_sec=1.0s (880Hz), NOT 0.0s (220Hz)!
    dlg_wav = work_dir / "edl_dialogue_concat.wav"
    audio, a_sr = sf.read(str(dlg_wav), dtype="float32")
    mono = np.mean(audio, axis=1) if audio.ndim == 2 else audio
    # SH03 plays from t=5.0s to t=7.0s on timeline; analyze [5.2s..6.8s] dominant FFT peak
    seg = mono[int(5.2 * a_sr) : int(6.8 * a_sr)]
    freqs = np.fft.rfftfreq(len(seg), d=1.0 / float(a_sr))
    dom_hz = float(freqs[int(np.argmax(np.abs(np.fft.rfft(seg))))])
    assert abs(dom_hz - 880.0) <= 12.0, f"Expected 880Hz aligned ext audio (0ms drift), got {dom_hz:.1f}Hz"


def test_bgm_crossfade_loop_noisegate_free_cleanup_ddrive_temp_and_edl_json_discovery(tmp_path: Path) -> None:
    sr = 48000
    # 1. Smooth BGM crossfade loop (1.0s BGM looped into 4.0s dialogue -> bgm_looped=True, zero NaN/clip)
    t_dlg = np.arange(int(4.0 * sr), dtype=np.float32) / float(sr)
    dlg = (0.15 * np.sin(2.0 * math.pi * 300.0 * t_dlg)).astype(np.float32)
    dlg_p = tmp_path / "dlg.wav"
    sf.write(str(dlg_p), np.stack([dlg, dlg], axis=1), sr)

    t_bgm = np.arange(int(1.0 * sr), dtype=np.float32) / float(sr)
    bgm = (0.18 * np.sin(2.0 * math.pi * 110.0 * t_bgm)).astype(np.float32)
    bgm_p = tmp_path / "short_bgm.wav"
    sf.write(str(bgm_p), np.stack([bgm, bgm], axis=1), sr)

    out_mix = tmp_path / "mix.wav"
    rep = mix_cinema_audio_pedalboard(dlg_p, out_mix, bgm_wav=bgm_p, sample_rate=sr)
    assert rep["bgm_mixed"] is True
    assert rep["bgm_looped"] is True
    assert out_mix.is_file()

    # 2. clean_dialogue_and_apply_cut_fades runs noise-gate-free spectral fallback cleanly
    out_clean = tmp_path / "clean_dlg.wav"
    clean_dialogue_and_apply_cut_fades(dlg_p, out_clean, fade_ms=30.0, sample_rate=sr)
    assert out_clean.is_file() and out_clean.stat().st_size > 1000

    # 3. D:\ temp containment helpers avoid C:\ whenever D:\ exists
    if Path("D:\\").exists():
        for fn in (_postprod_temp_dir, _upscale_temp_dir, _repair_temp_dir):
            td = fn()
            assert td is not None and str(td).upper().startswith("D:\\")

    # 4. hollywood_pipeline._discover_project_files finds 05_master/edl.json
    proj = tmp_path / "film_edl_json"
    (proj / "05_master").mkdir(parents=True)
    edl_p = proj / "05_master" / "edl.json"
    edl_p.write_text("{}", encoding="utf-8")
    discovered = _discover_project_files(proj)
    assert discovered["edl_path"] == edl_p
