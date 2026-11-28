"""Wave 6A — Cinema Audio DSP & Multilingual Speech QC Hardening Regression Suite.

Tests all Wave 6A Dept 7 + X-07 deliverables offline with zero paid API calls:
1. `_load_audio_any` 32-bit float (`pcm_f32le`) video-container decoding (preserving sub-16-bit signals).
2. `isolate_clean_dialogue_48k`: Demucs (`htdemucs` 44.1kHz -> native 48kHz PCM_24/FLOAT resampling)
   + deterministic offline noise-gate-free spectral/pedalboard cleanup & 30ms cut-edge fades.
3. `mix_cinema_audio_pedalboard`: 3-band zero-phase Butterworth `spectral_ducking` (preserving `<280Hz`
   cello warmth while carving `280-3600Hz` speech formants), RMS-calibrated `room_tone_target_dbfs=-48.0`,
   and per-foley `duck_under_dialogue_db`.
4. `apply_scene_room_reverb`: physical-modeled stereo IR convolution (`int_dining`, `int_hallway`,
   `int_office`, `ext_night`) via `scipy.signal.fftconvolve`.
5. `speech_qc`: multilingual `faster_whisper` (`language=None | "en" | "vi"`) and `strict_stray_speech=True`.
"""

from __future__ import annotations

import math
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

import numpy as np
import pytest
from scipy import signal as scipy_signal
import soundfile as sf

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import studio.hollywood_audio as ha_mod
import studio.speech_qc as sqc_mod
from studio.hollywood_audio import (
    SCENE_ROOM_PRESETS,
    _load_audio_any,
    _split_bgm_spectral_bands,
    apply_scene_room_reverb,
    build_scene_room_ir,
    isolate_clean_dialogue_48k,
    mix_cinema_audio_pedalboard,
)
from studio.postprod import find_ffmpeg
from studio.speech_qc import _normalize_asr_language, evaluate_clip_speech_qc


def _rms_db(arr: np.ndarray) -> float:
    if arr.size == 0:
        return -120.0
    rms = float(np.sqrt(np.mean(np.square(arr, dtype=np.float64))))
    return 20.0 * math.log10(max(1e-12, rms))


def _band_rms_db(arr: np.ndarray, sr: int, lo_hz: float, hi_hz: float) -> float:
    mono = np.mean(arr, axis=1) if arr.ndim == 2 else arr
    nyq = 0.5 * float(sr)
    sos = scipy_signal.butter(4, [lo_hz / nyq, hi_hz / nyq], btype="bandpass", output="sos")
    band = scipy_signal.sosfiltfilt(sos, mono.astype(np.float64))
    return _rms_db(band)


# ---------------------------------------------------------------------------
# 1. 48kHz Float32 (`pcm_f32le`) Video Container Decode & Native Isolation
# ---------------------------------------------------------------------------


def test_pcm_f32le_video_decode_preserves_sub_16bit_signal(tmp_path: Path) -> None:
    """A -100 dBFS sine wave inside a video container would quantize to 0.0 under pcm_s16le,
    but must survive intact with 32-bit float `pcm_f32le` extraction at 48 kHz."""
    ff = find_ffmpeg()
    sr = 48000
    dur_s = 1.5
    t = np.arange(int(sr * dur_s), dtype=np.float64) / float(sr)
    # 1e-5 peak amplitude = -100 dBFS peak (-103.01 dBFS RMS), well below 16-bit LSB (3.05e-5)
    quiet_sig = (1e-5 * np.sin(2.0 * np.pi * 440.0 * t)).astype(np.float32)
    src_wav = tmp_path / "quiet_f32.wav"
    sf.write(str(src_wav), np.stack([quiet_sig, quiet_sig], axis=1), sr, subtype="FLOAT")

    vid_mkv = tmp_path / "quiet_container.mkv"
    subprocess.run(
        [
            ff,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            f"color=c=black:s=320x180:r=24:d={dur_s}",
            "-i",
            str(src_wav),
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-c:a",
            "pcm_f32le",
            "-shortest",
            str(vid_mkv),
        ],
        check=True,
    )

    decoded, out_sr = _load_audio_any(vid_mkv, target_sr=48000)
    assert out_sr == 48000
    assert decoded.dtype == np.float32
    assert decoded.shape[1] == 2
    measured_db = _rms_db(decoded[int(0.1 * sr) : int(1.4 * sr)])
    assert -104.5 <= measured_db <= -101.5, (
        f"Expected ~-103 dBFS float32 preservation (not -120 dBFS 16-bit truncation), got {measured_db:.2f} dBFS"
    )


def test_isolate_clean_dialogue_48k_demucs_resample_and_pedalboard_fallback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ff = find_ffmpeg()
    sr = 48000
    dur_s = 2.5
    n = int(sr * dur_s)
    t = np.arange(n, dtype=np.float64) / float(sr)

    # Rich synthetic dialogue (190 Hz + 570 Hz + 1520 Hz) + loud 50 Hz rumble + stationary hiss
    rng = np.random.default_rng(123)
    speech_env = np.where((t >= 0.25) & (t <= 2.15), 1.0, 0.0)
    # Include a soft -38 dBFS breath/consonant tail at [2.15..2.35s] to verify gate-free preservation
    soft_tail = np.where((t > 2.15) & (t <= 2.35), 0.015, 0.0)
    voice = speech_env * (
        0.24 * np.sin(2.0 * np.pi * 190.0 * t)
        + 0.14 * np.sin(2.0 * np.pi * 570.0 * t)
        + 0.08 * np.sin(2.0 * np.pi * 1520.0 * t)
    ) + soft_tail * np.sin(2.0 * np.pi * 1800.0 * t)
    rumble_50hz = 0.22 * np.sin(2.0 * np.pi * 50.0 * t)
    hiss = 0.018 * rng.standard_normal(n)
    noisy = (voice + rumble_50hz + hiss).astype(np.float32)

    raw_wav = tmp_path / "noisy_48k.wav"
    sf.write(str(raw_wav), np.stack([noisy, noisy], axis=1), sr, subtype="PCM_24")

    in_mp4 = tmp_path / "noisy_clip.mp4"
    subprocess.run(
        [
            ff,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            f"color=c=0x202020:s=320x180:r=24:d={dur_s}",
            "-i",
            str(raw_wav),
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-c:a",
            "aac",
            "-b:a",
            "256k",
            "-ar",
            "48000",
            "-shortest",
            str(in_mp4),
        ],
        check=True,
    )

    # A. Mock `htdemucs` operating natively at 44,100 Hz -> verify wrapper resamples back to 48,000 Hz PCM_24!
    import demucs.apply as demucs_apply
    import demucs.pretrained as demucs_pretrained
    import torch

    mp4_decoded, _ = _load_audio_any(in_mp4, target_sr=48000)
    expected_mp4_44k = int(round(len(mp4_decoded) * 44100.0 / 48000.0))

    class _FakeHTDemucs44k:
        samplerate = 44100
        audio_channels = 2
        sources = ("drums", "bass", "other", "vocals")

    def _fake_apply_model(model: object, mix_tensor: torch.Tensor, **kwargs: object) -> torch.Tensor:
        # Bandpass 140..3800 Hz at model's native 44.1kHz to simulate clean vocal stem separation
        arr = mix_tensor[0].detach().cpu().numpy()  # (2, T_44k)
        assert abs(arr.shape[1] - expected_mp4_44k) <= 64
        nyq = 0.5 * 44100.0
        sos = scipy_signal.butter(4, [140.0 / nyq, 3800.0 / nyq], btype="bandpass", output="sos")
        vocals = scipy_signal.sosfiltfilt(sos, arr.astype(np.float64), axis=1).astype(np.float32)
        other = arr - vocals
        zeros = np.zeros_like(vocals)
        stems = np.stack([zeros, other, zeros, vocals], axis=0)[None, ...]  # (1, 4, 2, T_44k)
        return torch.from_numpy(stems)

    monkeypatch.setattr(demucs_pretrained, "get_model", lambda name: _FakeHTDemucs44k())
    monkeypatch.setattr(demucs_apply, "apply_model", _fake_apply_model)

    out_demucs = tmp_path / "isolated_demucs_48k.wav"
    res_demucs = isolate_clean_dialogue_48k(
        in_mp4,
        out_demucs,
        sample_rate=48000,
        prefer_demucs=True,
        apply_cut_fades=True,
    )
    assert out_demucs.is_file()
    assert res_demucs["demucs_used"] is True, res_demucs.get("demucs_error")
    assert res_demucs["backend"] == "demucs_htdemucs_48k"
    info_d = sf.info(str(out_demucs))
    assert info_d.samplerate == 48000, f"Demucs output dropped from 48kHz to {info_d.samplerate}Hz!"
    assert info_d.subtype == "PCM_24", f"Expected PCM_24, got {info_d.subtype}"
    assert info_d.channels == 2

    dem_audio, dem_sr = sf.read(str(out_demucs), dtype="float32")
    assert dem_sr == 48000
    assert len(dem_audio) == len(mp4_decoded)
    n40 = int(0.040 * sr)
    assert _rms_db(dem_audio[:n40]) <= -24.0
    assert _rms_db(dem_audio[-n40:]) <= -24.0
    assert _band_rms_db(dem_audio[int(0.4 * sr) : int(1.9 * sr)], sr, 35.0, 70.0) < -35.0

    # B. Offline deterministic noise-gate-free spectral + pedalboard fallback (`prefer_demucs=False`)
    out_fb = tmp_path / "isolated_fallback_48k.wav"
    res_fb = isolate_clean_dialogue_48k(
        raw_wav,
        out_fb,
        sample_rate=48000,
        prefer_demucs=False,
        apply_cut_fades=False,
        subtype="FLOAT",
    )
    assert res_fb["demucs_used"] is False
    assert res_fb["backend"] == "pedalboard_spectral_hpf_48k"
    info_fb = sf.info(str(out_fb))
    assert info_fb.samplerate == 48000
    assert info_fb.subtype == "FLOAT"

    fb_audio, _ = sf.read(str(out_fb), dtype="float32")
    raw_sub_db = _band_rms_db(noisy[int(0.4 * sr) : int(1.9 * sr)], sr, 35.0, 70.0)
    fb_sub_db = _band_rms_db(fb_audio[int(0.4 * sr) : int(1.9 * sr)], sr, 35.0, 70.0)
    assert (raw_sub_db - fb_sub_db) >= 14.0, (
        f"Expected >=14 dB 50Hz rumble suppression: raw={raw_sub_db:.1f}, cleaned={fb_sub_db:.1f}"
    )
    # Soft consonant/breath tail at [2.17..2.33s] must NOT be chopped to -90 dBFS by a harsh noise gate
    breath_db = _rms_db(fb_audio[int(2.17 * sr) : int(2.33 * sr)])
    assert breath_db > -52.0, f"Soft breath/consonant tail was over-gated: {breath_db:.1f} dBFS"

    # C. Mono 48kHz input stays mono 48kHz PCM_24
    mono_in = tmp_path / "mono_in.wav"
    mono_out = tmp_path / "mono_out.wav"
    sf.write(str(mono_in), noisy, sr, subtype="PCM_24")
    res_mono = isolate_clean_dialogue_48k(mono_in, mono_out, prefer_demucs=False)
    assert res_mono["channels"] == 1
    assert sf.info(str(mono_out)).channels == 1
    assert sf.info(str(mono_out)).samplerate == 48000


# ---------------------------------------------------------------------------
# 2. Spectral Sidechain Ducking (300-3500 Hz) + Per-Foley Ducking + Room Tone Calibration
# ---------------------------------------------------------------------------


def test_spectral_sidechain_ducking_preserves_cello_bass_and_carves_midband(tmp_path: Path) -> None:
    sr = 48000
    dur_s = 6.0
    n = int(sr * dur_s)
    t = np.arange(n, dtype=np.float64) / float(sr)

    # Rich 3-layer BGM: 110Hz warm cello (<280Hz) + 900Hz/1800Hz mid chords (280-3600Hz) + 5600Hz air (>3600Hz)
    bgm_mono = (
        0.18 * np.sin(2.0 * np.pi * 110.0 * t)
        + 0.16 * np.sin(2.0 * np.pi * 900.0 * t)
        + 0.12 * np.sin(2.0 * np.pi * 1800.0 * t)
        + 0.08 * np.sin(2.0 * np.pi * 5600.0 * t)
    ).astype(np.float32)
    bgm_st = np.stack([bgm_mono, bgm_mono], axis=1)

    # Verify exact zero-phase complementary reconstruction of _split_bgm_spectral_bands
    b_lo, b_mid, b_hi = _split_bgm_spectral_bands(bgm_st, sr)
    recon_err = float(np.max(np.abs((b_lo + b_mid + b_hi) - bgm_st.astype(np.float64))))
    assert recon_err < 1e-11, f"3-band crossover failed exact reconstruction: err={recon_err}"

    # Use ultra-quiet placeholder dialogue + explicit dialogue_windows=[(2.0, 4.5)] so we measure pure BGM bands
    quiet_dlg = np.full((n, 2), 1e-5, dtype=np.float32)
    dlg_wav = tmp_path / "quiet_dlg.wav"
    bgm_wav = tmp_path / "cello_score.wav"
    sf.write(str(dlg_wav), quiet_dlg, sr)
    sf.write(str(bgm_wav), bgm_st, sr)

    broad_wav = tmp_path / "mix_broadband.wav"
    spec_wav = tmp_path / "mix_spectral.wav"

    mix_cinema_audio_pedalboard(
        dlg_wav,
        broad_wav,
        bgm_wav=bgm_wav,
        dialogue_windows=[(2.0, 4.5)],
        duck_db=-12.0,
        spectral_ducking=False,
        sample_rate=sr,
    )
    res_spec = mix_cinema_audio_pedalboard(
        dlg_wav,
        spec_wav,
        bgm_wav=bgm_wav,
        dialogue_windows=[(2.0, 4.5)],
        duck_db=-12.0,
        spectral_ducking=True,
        sample_rate=sr,
    )
    assert res_spec["spectral_ducking"] is True

    spec_arr, _ = sf.read(str(spec_wav), dtype="float64")
    broad_arr, _ = sf.read(str(broad_wav), dtype="float64")

    s_unduck = slice(int(0.3 * sr), int(1.5 * sr))
    s_duck = slice(int(2.4 * sr), int(4.1 * sr))

    # Measure spectral ducking drop in low cello band (70..200 Hz) vs speech formant band (500..3000 Hz)
    low_drop_spec = _band_rms_db(spec_arr[s_unduck], sr, 70.0, 200.0) - _band_rms_db(spec_arr[s_duck], sr, 70.0, 200.0)
    mid_drop_spec = _band_rms_db(spec_arr[s_unduck], sr, 500.0, 3000.0) - _band_rms_db(spec_arr[s_duck], sr, 500.0, 3000.0)
    high_drop_spec = _band_rms_db(spec_arr[s_unduck], sr, 4200.0, 8000.0) - _band_rms_db(spec_arr[s_duck], sr, 4200.0, 8000.0)
    low_drop_broad = _band_rms_db(broad_arr[s_unduck], sr, 70.0, 200.0) - _band_rms_db(broad_arr[s_duck], sr, 70.0, 200.0)

    assert mid_drop_spec >= 10.5, f"Speech formant midband was not carved deeply enough: {mid_drop_spec:.2f} dB"
    assert 3.0 <= low_drop_spec <= 5.5, f"Expected gentle ~4.2 dB cello duck, got {low_drop_spec:.2f} dB"
    assert (mid_drop_spec - low_drop_spec) >= 6.5, (
        f"Expected >=6.5 dB cello warmth preservation vs midband: mid_drop={mid_drop_spec:.2f}, low_drop={low_drop_spec:.2f}"
    )
    assert (low_drop_broad - low_drop_spec) >= 6.0, (
        f"Spectral ducking must retain >=6 dB more cello bass than broadband ducking ({low_drop_broad:.2f} vs {low_drop_spec:.2f})"
    )
    assert high_drop_spec < mid_drop_spec - 4.5

    # Also verify per-foley `duck_under_dialogue_db` gently ducks continuous foley during speech
    foley_bed = (0.20 * np.sin(2.0 * np.pi * 1250.0 * t)).astype(np.float32)
    foley_wav = tmp_path / "foley_bed.wav"
    foley_mix_wav = tmp_path / "foley_duck_mix.wav"
    sf.write(str(foley_wav), np.stack([foley_bed, foley_bed], axis=1), sr)

    res_foley = mix_cinema_audio_pedalboard(
        dlg_wav,
        foley_mix_wav,
        foley_tracks=[{"path": str(foley_wav), "start_sec": 0.0, "gain_db": -6.0, "duck_under_dialogue_db": -7.0}],
        dialogue_windows=[(2.0, 4.5)],
        sample_rate=sr,
    )
    assert res_foley["foley_count"] == 1
    assert res_foley["foley_ducked_count"] == 1
    f_arr, _ = sf.read(str(foley_mix_wav), dtype="float64")
    foley_drop_db = _rms_db(f_arr[s_unduck]) - _rms_db(f_arr[s_duck])
    assert 5.5 <= foley_drop_db <= 8.5, f"Expected ~7 dB foley duck under dialogue, got {foley_drop_db:.2f} dB"


def test_rms_calibrated_room_tone_tames_loud_minus18dbfs_bed(tmp_path: Path) -> None:
    sr = 48000
    dur_s = 5.0
    n = int(sr * dur_s)
    t = np.arange(n, dtype=np.float64) / float(sr)
    rng = np.random.default_rng(99)

    # Dialogue active in [1.5..3.5s], silent before & after
    dlg = np.zeros((n, 2), dtype=np.float32)
    sp = (t >= 1.5) & (t <= 3.5)
    voice = (0.20 * np.sin(2.0 * np.pi * 200.0 * t[sp]) + 0.10 * np.sin(2.0 * np.pi * 600.0 * t[sp])).astype(np.float32)
    dlg[sp, 0] = voice
    dlg[sp, 1] = voice
    dlg_wav = tmp_path / "dlg.wav"
    sf.write(str(dlg_wav), dlg, sr)

    # Hot -18.0 dBFS raw room tone WAV (mirrors real `room_tone_aldridge.wav` over-level trap)
    raw_noise = rng.standard_normal((n, 2))
    raw_noise *= (10.0 ** (-18.0 / 20.0)) / float(np.sqrt(np.mean(raw_noise * raw_noise)))
    hot_rt_wav = tmp_path / "hot_room_tone.wav"
    sf.write(str(hot_rt_wav), np.clip(raw_noise, -0.99, 0.99).astype(np.float32), sr)

    uncal_wav = tmp_path / "mix_uncalibrated_rt.wav"
    cal_wav = tmp_path / "mix_calibrated_rt.wav"

    res_uncal = mix_cinema_audio_pedalboard(
        dlg_wav,
        uncal_wav,
        room_tone_wav=hot_rt_wav,
        room_tone_gain_db=-10.0,
        room_tone_target_dbfs=None,
        sample_rate=sr,
    )
    res_cal = mix_cinema_audio_pedalboard(
        dlg_wav,
        cal_wav,
        room_tone_wav=hot_rt_wav,
        room_tone_gain_db=-10.0,
        room_tone_target_dbfs=-48.0,
        sample_rate=sr,
    )

    assert abs(res_cal["room_tone_raw_rms_dbfs"] - (-18.0)) <= 0.3
    assert abs(res_cal["room_tone_calibrated_rms_dbfs"] - (-48.0)) <= 0.2
    assert abs(res_uncal["room_tone_calibrated_rms_dbfs"] - (-18.0)) <= 0.3

    uncal_arr, _ = sf.read(str(uncal_wav), dtype="float64")
    cal_arr, _ = sf.read(str(cal_wav), dtype="float64")
    gap = slice(int(0.2 * sr), int(1.2 * sr))
    gap_uncal_db = _rms_db(uncal_arr[gap])
    gap_cal_db = _rms_db(cal_arr[gap])

    assert (gap_uncal_db - gap_cal_db) >= 24.0, (
        f"Expected >=24 dB quieter noise floor after -48 dBFS calibration: uncal={gap_uncal_db:.1f}, cal={gap_cal_db:.1f}"
    )
    assert gap_cal_db <= -46.0


# ---------------------------------------------------------------------------
# 3. Physical-Modeled Stereo Scene Convolution Reverb (`fftconvolve`)
# ---------------------------------------------------------------------------


def test_apply_scene_room_reverb_stereo_ir_presets_and_acoustic_tail(tmp_path: Path) -> None:
    sr = 48000
    dur_s = 2.0
    n = int(sr * dur_s)
    t = np.arange(n, dtype=np.float64) / float(sr)

    # Dry mono-centered TTS/V.O. burst in [0.10..0.65s], dead digital silence in [0.65..2.00s]
    dry_mono = np.zeros(n, dtype=np.float32)
    act = (t >= 0.10) & (t <= 0.65)
    dry_mono[act] = (
        0.30 * np.sin(2.0 * np.pi * 175.0 * t[act])
        + 0.16 * np.sin(2.0 * np.pi * 880.0 * t[act])
    ).astype(np.float32)
    dry_wav = tmp_path / "dry_vo.wav"
    sf.write(str(dry_wav), dry_mono, sr)

    assert {"int_dining", "int_hallway", "int_office", "ext_night"}.issubset(SCENE_ROOM_PRESETS.keys())

    tail_energies: dict[str, float] = {}
    for preset in ("int_dining", "int_hallway", "int_office", "ext_night"):
        ir = build_scene_room_ir(preset, sample_rate=sr)
        assert ir.ndim == 2 and ir.shape[1] == 2
        assert abs(float(np.linalg.norm(ir[:, 0])) - 1.0) <= 1e-4

        out_wav = tmp_path / f"reverb_{preset}.wav"
        rep = apply_scene_room_reverb(dry_wav, out_wav, room_preset=preset, wet_mix=0.18, sample_rate=sr)
        assert out_wav.is_file()
        assert rep["room_preset"] == preset
        assert rep["sample_rate"] == 48000
        assert rep["channels"] == 2

        wet_arr, out_sr = sf.read(str(out_wav), dtype="float64")
        assert out_sr == 48000
        assert wet_arr.shape == (n, 2)

        # Reverb tail must populate the dead-silent region [0.70..1.05s]
        early_tail_db = _rms_db(wet_arr[int(0.70 * sr) : int(1.05 * sr)])
        assert early_tail_db > -52.0, f"Preset {preset} produced no audible reverb tail: {early_tail_db:.1f} dBFS"

        # Stereo decorrelation: mono V.O. gains real L/R spatial side energy (unlike corr_lr=1.0 mono)
        assert rep["corr_lr"] < 0.998
        assert rep["side_rms_dbfs"] > -58.0

        late_tail_db = _rms_db(wet_arr[int(0.95 * sr) : int(1.40 * sr)])
        tail_energies[preset] = late_tail_db

    # Reflective hallway (RT60=0.86s) must sustain significantly longer late tail than damped office (RT60=0.32s)
    assert tail_energies["int_hallway"] > tail_energies["int_office"] + 6.0, (
        f"Expected hallway tail > office tail + 6 dB: hallway={tail_energies['int_hallway']:.1f}, office={tail_energies['int_office']:.1f}"
    )


# ---------------------------------------------------------------------------
# 4. Multilingual Speech QC (`language`) & Strict Stray-Speech Gate (`strict_stray_speech`)
# ---------------------------------------------------------------------------


def _make_test_clip_mp4(
    out_mp4: Path,
    *,
    duration_sec: float = 2.4,
    f0_hz: float | None = 140.0,
    stray_hz: float | None = None,
) -> Path:
    ff = find_ffmpeg()
    sr = 16000
    n = int(sr * duration_sec)
    t = np.arange(n, dtype=np.float32) / float(sr)
    if stray_hz is not None:
        sig = 0.65 * (0.7 * np.sin(2.0 * np.pi * stray_hz * t) + 0.3 * np.sin(2.0 * np.pi * (stray_hz * 1.5) * t))
    elif f0_hz is not None:
        sig = np.zeros(n, dtype=np.float32)
        for k, w in ((1, 0.55), (2, 0.38), (3, 0.24), (4, 0.14)):
            sig += (0.52 * w) * np.sin(2.0 * np.pi * (f0_hz * k) * t)
    else:
        sig = np.zeros(n, dtype=np.float32)

    wav_p = out_mp4.with_suffix(".tmp.wav")
    sf.write(str(wav_p), np.clip(sig, -0.95, 0.95), sr, subtype="PCM_16")
    subprocess.run(
        [
            ff,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            f"color=c=0x182838:s=320x180:r=24:d={duration_sec}",
            "-i",
            str(wav_p),
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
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
    )
    wav_p.unlink(missing_ok=True)
    return out_mp4


def test_speech_qc_multilingual_asr_and_strict_stray_speech_gate(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 1. Language code normalization
    assert _normalize_asr_language(None) is None
    assert _normalize_asr_language("") is None
    assert _normalize_asr_language("auto") is None
    assert _normalize_asr_language("en-US") == "en"
    assert _normalize_asr_language("en_GB") == "en"
    assert _normalize_asr_language("English") == "en"
    assert _normalize_asr_language("vi-VN") == "vi"
    assert _normalize_asr_language("Vietnamese") == "vi"

    # 2. Mock Faster-Whisper model verifying exact `language` forwarding (never hardcoded to "vi"!)
    recorded_langs: list[str | None] = []

    class _MockWhisperModel:
        def transcribe(self, pcm: np.ndarray, language: str | None = None, vad_filter: bool = True):
            recorded_langs.append(language)
            if language == "vi":
                return [SimpleNamespace(text="Chúng ta bắt đầu cuộc họp ngay bây giờ.")], SimpleNamespace(language="vi")
            # Both auto-detect (None) and explicit "en" transcribe English cleanly
            return [SimpleNamespace(text="Check your phone, Arthur. The transfer is complete.")], SimpleNamespace(language="en")

    monkeypatch.setattr(sqc_mod, "_ASR_MODEL", _MockWhisperModel())
    monkeypatch.setattr(sqc_mod, "_ASR_LOAD_FAILED", False)

    spoken_mp4 = _make_test_clip_mp4(tmp_path / "english_dlg.mp4", f0_hz=130.0)
    en_lines = [{"speaker": "DANIEL", "text": "Check your phone, Arthur. The transfer is complete."}]

    # Default `language=None` -> auto-detect (`None`), English passes 100%!
    qc_auto = evaluate_clip_speech_qc(
        spoken_mp4,
        en_lines,
        expected_gender="male",
        asr_mode="faster_whisper",
        is_mock=False,
    )
    assert qc_auto["passed"] is True
    assert qc_auto["text_recall"] == 1.0
    assert recorded_langs[-1] is None

    # Explicit `language="en-US"` -> normalized to `"en"`
    qc_en = evaluate_clip_speech_qc(
        spoken_mp4,
        en_lines,
        expected_gender="male",
        asr_mode="faster_whisper",
        language="en-US",
        is_mock=False,
    )
    assert qc_en["passed"] is True
    assert recorded_langs[-1] == "en"

    # Explicit `language="vi"` -> `"vi"`
    vi_lines = [{"speaker": "MINH", "text": "Chúng ta bắt đầu cuộc họp ngay bây giờ."}]
    qc_vi = evaluate_clip_speech_qc(
        spoken_mp4,
        vi_lines,
        expected_gender="male",
        asr_mode="faster_whisper",
        language="vi",
        is_mock=False,
    )
    assert qc_vi["passed"] is True
    assert qc_vi["text_recall"] == 1.0
    assert recorded_langs[-1] == "vi"

    # 3. Stray speech gate: backward-compatible warning (`strict_stray_speech=False`) vs blocking (`strict_stray_speech=True`)
    stray_mp4 = _make_test_clip_mp4(tmp_path / "stray_reaction.mp4", f0_hz=None, stray_hz=920.0)

    qc_stray_legacy = evaluate_clip_speech_qc(stray_mp4, [], strict_stray_speech=False, is_mock=False)
    assert qc_stray_legacy["stray_speech"] is True
    assert qc_stray_legacy["reason"] == "stray_speech"
    assert qc_stray_legacy["passed"] is True
    assert qc_stray_legacy["qa_score"] == 82.0

    qc_stray_strict = evaluate_clip_speech_qc(stray_mp4, [], strict_stray_speech=True, is_mock=False)
    assert qc_stray_strict["stray_speech"] is True
    assert qc_stray_strict["reason"] == "stray_speech"
    assert qc_stray_strict["passed"] is False
    assert qc_stray_strict["qa_score"] <= 40.0

    # Clean silent clip still passes under `strict_stray_speech=True`
    clean_silent_mp4 = _make_test_clip_mp4(tmp_path / "clean_silent.mp4", f0_hz=None, stray_hz=None)
    qc_clean_strict = evaluate_clip_speech_qc(clean_silent_mp4, [], strict_stray_speech=True, is_mock=False)
    assert qc_clean_strict["stray_speech"] is False
    assert qc_clean_strict["passed"] is True
    assert qc_clean_strict["reason"] == "ok_silent"
