"""Stage 1 — Hollywood Cinema Audio Finishing, Voice Unification & Pedalboard/PyLoudNorm Mastering.

Provides:
- `extract_character_voice_reference`: curated 48kHz speech reference extraction.
- `unify_voice_timbre`: Seed-VC voice conversion (when cached) with deterministic
  pedalboard spectral-envelope EQ + exact RMS matching fallback (+-0.5 dB).
- `clean_dialogue_and_apply_cut_fades`: 48kHz DeepFilterNet/pedalboard dialogue cleanup
  with mandatory 30ms cosine cut-edge fades keeping head/tail 40ms <= -24 dB.
- `build_cinema_soundscape_plan`: ACE-Step-1.5 + D:\\NFL AI\\tools\\vendor\\MMAudio plan.
- `mix_cinema_audio_pedalboard`: multi-bus ducked mixing + ITU-R BS.1770-4 (-16 LUFS, <= -1.5 dBTP).
"""

from __future__ import annotations

import math
import os
from pathlib import Path
import re
import subprocess
import tempfile
from typing import Any, Mapping, Sequence

import numpy as np
import soundfile as sf
from scipy import ndimage as scipy_ndimage
from scipy import signal as scipy_signal

from .hollywood_arsenal import (
    AI_CINEMA_ARSENAL_ROOT,
    DEFAULT_HF_HOME,
    DEFAULT_TORCH_HOME,
    NFL_AI_TOOLS_VENDOR,
    ensure_vendor_paths,
)

ensure_vendor_paths()

import pedalboard  # noqa: E402
import pyloudnorm as pyln  # noqa: E402

__all__ = [
    "SEED_VC_DIR",
    "MMAUDIO_DIR",
    "FOLEY_CUE_ARCHETYPES",
    "SCENE_ROOM_PRESETS",
    "extract_character_voice_reference",
    "unify_voice_timbre",
    "clean_dialogue_and_apply_cut_fades",
    "isolate_clean_dialogue_48k",
    "apply_scene_room_reverb",
    "build_scene_room_ir",
    "build_cinema_soundscape_plan",
    "mix_cinema_audio_pedalboard",
    "synthesize_living_foley_cue",
    "build_living_foley_tracks_from_edl",
    "audit_bgm_loop_fatigue",
    "build_thematic_score_blueprint",
]

SEED_VC_DIR = AI_CINEMA_ARSENAL_ROOT / "seed-vc"
MMAUDIO_DIR = NFL_AI_TOOLS_VENDOR / "MMAudio"
DEFAULT_SAMPLE_RATE = 48000


def _rms_linear(audio: np.ndarray) -> float:
    if audio.size == 0:
        return 0.0
    return float(np.sqrt(np.mean(np.square(audio, dtype=np.float64))))


def _linear_to_db(val: float, floor_db: float = -120.0) -> float:
    if val <= 1e-12:
        return floor_db
    return 20.0 * math.log10(val)


def _db_to_linear(db: float) -> float:
    return 10.0 ** (db / 20.0)


def _oversample4x_peak_per_sample(audio: np.ndarray, chunk_samples: int = 480000) -> np.ndarray:
    """Compute 4x polyphase oversampled max-abs peak per input sample in bounded RAM (<30 MB even for 2-hour films)."""
    arr = audio if audio.ndim == 2 else audio[:, None]
    n = int(arr.shape[0])
    if n == 0:
        return np.zeros(0, dtype=np.float32)
    if n < 8:
        return np.max(np.abs(arr), axis=1).astype(np.float32)
    if n <= chunk_samples:
        up = scipy_signal.resample_poly(arr.astype(np.float32, copy=False), 4, 1, axis=0)
        return np.max(np.abs(up[: n * 4]).reshape(n, 4, arr.shape[1]), axis=(1, 2)).astype(np.float32)

    out = np.empty(n, dtype=np.float32)
    pad = 128
    for s in range(0, n, chunk_samples):
        e = min(n, s + chunk_samples)
        ps = max(0, s - pad)
        pe = min(n, e + pad)
        seg = arr[ps:pe].astype(np.float32, copy=False)
        up = scipy_signal.resample_poly(seg, 4, 1, axis=0)
        off0 = (s - ps) * 4
        off1 = off0 + (e - s) * 4
        out[s:e] = np.max(np.abs(up[off0:off1]).reshape(e - s, 4, arr.shape[1]), axis=(1, 2))
    return out


def _true_peak_dbtp(audio: np.ndarray) -> float:
    """Estimate intersample true peak (dBTP) using chunked 4x polyphase oversampling."""
    if audio.size == 0:
        return -120.0
    arr = audio if audio.ndim == 2 else audio[:, None]
    if arr.shape[0] < 8:
        peak = float(np.max(np.abs(arr)))
        return _linear_to_db(peak)
    p4 = _oversample4x_peak_per_sample(arr)
    peak = max(float(np.max(np.abs(arr))), float(np.max(p4)))
    return _linear_to_db(peak)


def _resample_audio(audio: np.ndarray, src_sr: int, dst_sr: int) -> np.ndarray:
    if src_sr == dst_sr or audio.size == 0:
        return audio.astype(np.float32, copy=False)
    g = math.gcd(int(src_sr), int(dst_sr))
    up = int(dst_sr) // g
    down = int(src_sr) // g
    res = scipy_signal.resample_poly(audio.astype(np.float64), up, down, axis=0)
    return res.astype(np.float32)


def _to_mono(audio: np.ndarray) -> np.ndarray:
    if audio.ndim == 1:
        return audio.astype(np.float32, copy=False)
    return np.mean(audio, axis=1, dtype=np.float32)


def _to_stereo(audio: np.ndarray) -> np.ndarray:
    if audio.ndim == 1:
        return np.stack([audio, audio], axis=1).astype(np.float32)
    if audio.shape[1] == 1:
        return np.repeat(audio, 2, axis=1).astype(np.float32)
    if audio.shape[1] > 2:
        return audio[:, :2].astype(np.float32)
    return audio.astype(np.float32, copy=False)


def _load_audio_any(path: Path | str, target_sr: int = DEFAULT_SAMPLE_RATE) -> tuple[np.ndarray, int]:
    """Load audio from WAV/FLAC/MP3 or video container (.mp4/.mov/.mkv) at target_sr."""
    p = Path(path)
    if not p.is_file():
        raise FileNotFoundError(f"Audio/media file not found: {p}")

    video_exts = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v"}
    if p.suffix.lower() not in video_exts:
        try:
            data, sr = sf.read(str(p), dtype="float32", always_2d=True)
            return _resample_audio(data, int(sr), target_sr), target_sr
        except Exception:
            pass

    from .postprod import _popen_kwargs, find_ffmpeg

    ff = find_ffmpeg()
    _d_tmp_root = Path(r"D:\AI_Cinema_Arsenal\cache\postprod_tmp")
    _tmp_base: str | None = None
    if Path("D:/").exists():
        try:
            _d_tmp_root.mkdir(parents=True, exist_ok=True)
            _tmp_base = str(_d_tmp_root)
        except OSError:
            _tmp_base = None
    with tempfile.TemporaryDirectory(prefix="hollywood_aud_", dir=_tmp_base) as td:
        tmp_wav = Path(td) / "extracted.wav"
        subprocess.run(
            [
                ff,
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-i",
                str(p),
                "-vn",
                "-acodec",
                "pcm_f32le",
                "-ar",
                str(target_sr),
                "-ac",
                "2",
                str(tmp_wav),
            ],
            check=True,
            timeout=120,
            **_popen_kwargs(),
        )
        data, sr = sf.read(str(tmp_wav), dtype="float32", always_2d=True)
        return _resample_audio(data, int(sr), target_sr), target_sr


def _write_wav(
    path: Path | str,
    audio: np.ndarray,
    sample_rate: int = DEFAULT_SAMPLE_RATE,
    *,
    subtype: str = "PCM_24",
) -> Path:
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    sub = str(subtype or "PCM_24").strip().upper()
    if sub not in ("PCM_24", "FLOAT"):
        sub = "PCM_24"
    clipped = np.clip(audio, -0.9999, 0.9999).astype(np.float32)
    sf.write(str(out), clipped, int(sample_rate), subtype=sub)
    return out


def _crossfade_concat(chunks: Sequence[np.ndarray], fade_samples: int) -> np.ndarray:
    if not chunks:
        return np.zeros(0, dtype=np.float32)
    if len(chunks) == 1:
        return chunks[0].astype(np.float32, copy=False)

    out = chunks[0].astype(np.float32, copy=True)
    for nxt in chunks[1:]:
        nxt_f = nxt.astype(np.float32, copy=False)
        ov = min(fade_samples, len(out) // 3, len(nxt_f) // 3)
        if ov >= 4:
            u = np.linspace(0.0, 1.0, ov, dtype=np.float32)
            fade_out = 0.5 * (1.0 + np.cos(math.pi * u))
            fade_in = 0.5 * (1.0 - np.cos(math.pi * u))
            if out.ndim == 2:
                fade_out = fade_out[:, None]
                fade_in = fade_in[:, None]
            blended = out[-ov:] * fade_out + nxt_f[:ov] * fade_in
            out = np.concatenate([out[:-ov], blended, nxt_f[ov:]], axis=0)
        else:
            out = np.concatenate([out, nxt_f], axis=0)
    return out


def extract_character_voice_reference(
    clip_paths: Sequence[Path | str],
    out_wav: Path | str,
    target_sec: float = 10.0,
    *,
    sample_rate: int = DEFAULT_SAMPLE_RATE,
) -> Path:
    """Extract clean active speech segments from character clips into a 48kHz voice reference WAV."""
    if not clip_paths:
        raise ValueError("clip_paths must contain at least one audio or video clip.")

    target_samples = max(int(sample_rate * 0.5), int(round(float(target_sec) * sample_rate)))
    win_len = max(256, int(0.050 * sample_rate))  # 50ms energy windows
    edge_trim = int(0.030 * sample_rate)
    voiced_chunks: list[np.ndarray] = []
    fallback_chunks: list[np.ndarray] = []

    for cp in clip_paths:
        audio_2d, _ = _load_audio_any(cp, target_sr=sample_rate)
        mono = _to_mono(audio_2d)
        if len(mono) == 0:
            continue

        # Trim tiny edge transients if clip is long enough
        if len(mono) > edge_trim * 4:
            mono = mono[edge_trim:-edge_trim]

        n_wins = len(mono) // win_len
        if n_wins == 0:
            fallback_chunks.append(mono)
            continue

        trimmed = mono[: n_wins * win_len].reshape(n_wins, win_len)
        win_rms = np.sqrt(np.mean(trimmed * trimmed, axis=1) + 1e-12)
        clip_pk = float(np.max(win_rms)) if win_rms.size else 0.0
        # Adaptive high-SNR threshold keeps clean foreground dialogue and excludes restaurant/room babble
        adaptive_thr = max(_db_to_linear(-28.0), clip_pk * _db_to_linear(-18.0))
        active_mask = win_rms >= adaptive_thr
        if not np.any(active_mask):
            active_mask = win_rms >= _db_to_linear(-38.0)

        if np.any(active_mask):
            # Extract contiguous active speech spans with small 50ms margin
            idx = 0
            while idx < n_wins:
                if not active_mask[idx]:
                    idx += 1
                    continue
                end_idx = idx + 1
                while end_idx < n_wins and active_mask[end_idx]:
                    end_idx += 1
                s_smp = max(0, (idx - 1) * win_len)
                e_smp = min(len(mono), (end_idx + 1) * win_len)
                if e_smp - s_smp >= int(0.12 * sample_rate):
                    voiced_chunks.append(mono[s_smp:e_smp])
                idx = end_idx
        else:
            fallback_chunks.append(mono)

    selected = voiced_chunks if voiced_chunks else fallback_chunks
    if not selected:
        return _write_wav(out_wav, np.zeros(target_samples, dtype=np.float32), sample_rate)

    merged = _crossfade_concat(selected, fade_samples=int(0.020 * sample_rate))
    if len(merged) > target_samples:
        merged = merged[:target_samples]

    # Gentle HPF + edge taper so reference clip starts/ends cleanly without DC pops
    board = pedalboard.Pedalboard([pedalboard.HighpassFilter(cutoff_frequency_hz=75.0)])
    cleaned = board(merged[None, :], sample_rate)[0]
    peak = float(np.max(np.abs(cleaned))) if cleaned.size else 0.0
    if peak > 0.89:
        cleaned = cleaned * (0.89 / peak)

    fade_n = min(len(cleaned) // 6, int(0.015 * sample_rate))
    if fade_n > 2:
        u = np.linspace(0.0, 1.0, fade_n, dtype=np.float32)
        cleaned[:fade_n] *= 0.5 * (1.0 - np.cos(math.pi * u))
        cleaned[-fade_n:] *= 0.5 * (1.0 + np.cos(math.pi * u))

    return _write_wav(out_wav, cleaned, sample_rate)


def _postprod_temp_dir() -> Path | None:
    """Keep temporary audio/video buffers off C:\\ (use D:\\AI_Cinema_Arsenal\\cache\\postprod_tmp when D:\\ exists)."""
    cand = AI_CINEMA_ARSENAL_ROOT / "cache" / "postprod_tmp"
    if cand.drive and Path(cand.drive + "\\").exists():
        cand.mkdir(parents=True, exist_ok=True)
        return cand
    return None


def _seed_vc_weights_ready() -> bool:
    if not (SEED_VC_DIR / "inference.py").is_file():
        return False
    hf_home = Path(os.environ.get("HF_HOME") or DEFAULT_HF_HOME)
    ckpt_dir = SEED_VC_DIR / "checkpoints"
    has_local = ckpt_dir.is_dir() and any(ckpt_dir.rglob("*.pth"))
    if has_local:
        return True
    if not hf_home.is_dir():
        return False
    seed_vc_markers = ("seed-vc", "seed_vc", "plachta", "dit_", "campplus", "bigvgan")
    for p in hf_home.rglob("*.pth"):
        low = str(p).lower()
        if any(m in low for m in seed_vc_markers):
            return True
    return False


def _apply_source_guided_silence_mask(
    converted_2d: np.ndarray,
    source_2d: np.ndarray,
    sample_rate: int,
) -> np.ndarray:
    """Suppress Seed-VC breath/noise hallucinations during truly silent pauses in the source stem."""
    n = min(len(converted_2d), len(source_2d))
    if n < 64:
        return converted_2d
    src_m = _to_mono(source_2d[:n])
    win = max(16, int(0.035 * sample_rate))
    kern = np.ones(win, dtype=np.float32) / float(win)
    src_env = np.sqrt(scipy_signal.fftconvolve(src_m * src_m, kern, mode="same").clip(0.0) + 1e-12)
    pk = max(float(np.max(src_env)), 1e-6)
    lo_thr = max(_db_to_linear(-50.0), pk * _db_to_linear(-34.0))
    hi_thr = max(_db_to_linear(-40.0), pk * _db_to_linear(-24.0))
    raw_mask = np.clip((src_env - lo_thr) / max(hi_thr - lo_thr, 1e-6), 0.0, 1.0).astype(np.float32)
    dil_n = max(16, int(0.220 * sample_rate))
    dil_mask = scipy_ndimage.maximum_filter1d(raw_mask, size=dil_n)
    sm_n = max(8, int(0.120 * sample_rate))
    sm = np.hanning(sm_n).astype(np.float32)
    sm /= max(float(np.sum(sm)), 1e-6)
    smooth_mask = np.clip(scipy_signal.fftconvolve(dil_mask, sm, mode="same") * 1.15, 0.0, 1.0).astype(np.float32)
    out = converted_2d[:n].astype(np.float32, copy=True)
    if out.ndim == 2:
        out *= smooth_mask[:, None]
    else:
        out *= smooth_mask
    return out


def _band_energy_db(mono: np.ndarray, sr: int, bands: Sequence[tuple[float, float]]) -> list[float]:
    if mono.size < 256:
        return [0.0 for _ in bands]
    n_fft = 2048
    hop = 512
    # Focus on active frames if present so silence doesn't skew spectral envelope
    frames: list[np.ndarray] = []
    win = np.hanning(n_fft).astype(np.float64)
    for start in range(0, max(1, len(mono) - n_fft + 1), hop):
        seg = mono[start : start + n_fft].astype(np.float64)
        if len(seg) < n_fft:
            seg = np.pad(seg, (0, n_fft - len(seg)))
        if float(np.sqrt(np.mean(seg * seg))) >= 1e-4 or len(mono) <= n_fft * 2:
            frames.append(np.abs(np.fft.rfft(seg * win)) ** 2)
    if not frames:
        seg = np.pad(mono[:n_fft].astype(np.float64), (0, max(0, n_fft - len(mono))))
        frames.append(np.abs(np.fft.rfft(seg * win)) ** 2)

    psd = np.mean(frames, axis=0)
    freqs = np.fft.rfftfreq(n_fft, d=1.0 / sr)
    total_e = max(float(np.sum(psd)), 1e-18)
    out: list[float] = []
    for f_lo, f_hi in bands:
        mask = (freqs >= f_lo) & (freqs < f_hi)
        band_e = float(np.sum(psd[mask])) / total_e if np.any(mask) else 1e-12
        out.append(10.0 * math.log10(max(band_e, 1e-12)))
    return out


def _match_rms_safely(audio: np.ndarray, target_rms: float) -> np.ndarray:
    """Scale audio so global RMS matches target_rms within +-0.05 dB without hard clipping."""
    cur_rms = _rms_linear(audio)
    if cur_rms <= 1e-9 or target_rms <= 1e-9:
        return audio.astype(np.float32, copy=False)
    gain = target_rms / cur_rms
    scaled = audio.astype(np.float64) * gain
    peak = float(np.max(np.abs(scaled)))
    if peak > 0.985:
        # Soft-knee compress peaks above 0.92 and re-normalize to hit target RMS cleanly
        over = np.abs(scaled) > 0.92
        if np.any(over):
            scaled[over] = np.sign(scaled[over]) * (0.92 + 0.065 * np.tanh((np.abs(scaled[over]) - 0.92) / 0.15))
            new_rms = _rms_linear(scaled)
            if new_rms > 1e-9:
                scaled *= target_rms / new_rms
    return np.clip(scaled, -0.9999, 0.9999).astype(np.float32)


def unify_voice_timbre(
    src_wav: Path | str,
    ref_wav: Path | str,
    out_wav: Path | str,
    backend: str = "auto",
    *,
    sample_rate: int = DEFAULT_SAMPLE_RATE,
    f0_condition: bool = False,
    diffusion_steps: int = 30,
    preserve_exact_length: bool = True,
    apply_source_silence_mask: bool = True,
) -> Path:
    """Match source voice timbre/identity & RMS loudness to a character reference WAV.

    Uses Seed-VC Speech 22kHz (`f0_condition=False`, optimal for natural spoken film ADR with
    zero destructive PitchShift or formant distortion) when cached/requested, preserving exact
    original sample count (0ms A/V lip-sync drift) and applying a source-guided silence mask;
    falls back deterministically to a pedalboard multi-band formant/EQ + RMS matcher.
    """
    import sys as _sys

    ensure_vendor_paths()
    src_2d, _ = _load_audio_any(src_wav, target_sr=sample_rate)
    ref_2d, _ = _load_audio_any(ref_wav, target_sr=sample_rate)
    ref_rms = _rms_linear(ref_2d)
    orig_n = len(src_2d)

    use_seed_vc = backend == "seed_vc" or (backend == "auto" and _seed_vc_weights_ready())
    if use_seed_vc:
        out_path = Path(out_wav)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        env = os.environ.copy()
        env.setdefault("HF_HOME", str(DEFAULT_HF_HOME))
        env.setdefault("HF_HUB_CACHE", str(DEFAULT_HF_HOME / "hub"))
        env.setdefault("TORCH_HOME", str(DEFAULT_TORCH_HOME))
        vendor_pp = [
            str(SEED_VC_DIR),
            str(AI_CINEMA_ARSENAL_ROOT / "vendor_pkgs"),
            str(NFL_AI_TOOLS_VENDOR.parent.parent / "vendor_pkgs"),
        ]
        if env.get("PYTHONPATH"):
            vendor_pp.append(env["PYTHONPATH"])
        env["PYTHONPATH"] = os.pathsep.join(vendor_pp)
        tmp_base = _postprod_temp_dir()
        with tempfile.TemporaryDirectory(prefix="seed_vc_run_", dir=str(tmp_base) if tmp_base else None) as td:
            cmd = [
                os.environ.get("PYTHON", _sys.executable),
                str(SEED_VC_DIR / "inference.py"),
                "--source",
                str(Path(src_wav).resolve()),
                "--target",
                str(Path(ref_wav).resolve()),
                "--output",
                str(td),
                "--diffusion-steps",
                str(max(10, int(diffusion_steps))),
                "--f0-condition",
                "True" if f0_condition else "False",
                "--fp16",
                "True",
            ]
            try:
                proc = subprocess.run(
                    cmd,
                    cwd=str(SEED_VC_DIR),
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=300,
                    check=False,
                )
            except subprocess.TimeoutExpired as exc:
                if backend == "seed_vc":
                    raise RuntimeError("Seed-VC conversion timed out after 300s.") from exc
                proc = None
            if proc is not None and proc.returncode == 0:
                wavs = sorted(Path(td).glob("*.wav"))
                if wavs:
                    conv_2d, _ = _load_audio_any(wavs[0], target_sr=sample_rate)
                    if preserve_exact_length and orig_n > 0:
                        if len(conv_2d) < orig_n:
                            conv_2d = np.pad(conv_2d, ((0, orig_n - len(conv_2d)), (0, 0)))
                        else:
                            conv_2d = conv_2d[:orig_n]
                    if apply_source_silence_mask and orig_n > 0:
                        conv_2d = _apply_source_guided_silence_mask(conv_2d, src_2d, sample_rate)
                    matched = _match_rms_safely(conv_2d, ref_rms)
                    return _write_wav(out_path, matched, sample_rate)
        if backend == "seed_vc":
            err_tail = proc.stderr[-500:] if proc is not None else "timeout"
            raise RuntimeError(f"Seed-VC conversion failed: {err_tail}")

    # Deterministic pedalboard spectral-envelope/formant EQ + RMS matching fallback
    src_mono = _to_mono(src_2d)
    ref_mono = _to_mono(ref_2d)
    bands = [
        (80.0, 240.0),    # Low shelf / chest warmth
        (240.0, 700.0),   # Lower formant body
        (700.0, 1800.0),  # Vowel core / nasal clarity
        (1800.0, 4200.0), # Consonant presence
        (4200.0, 10000.0),# High shelf air / brilliance
    ]
    src_e = _band_energy_db(src_mono, sample_rate, bands)
    ref_e = _band_energy_db(ref_mono, sample_rate, bands)
    deltas = [max(-9.0, min(9.0, r - s)) for s, r in zip(src_e, ref_e)]

    board = pedalboard.Pedalboard(
        [
            pedalboard.HighpassFilter(cutoff_frequency_hz=75.0),
            pedalboard.LowShelfFilter(cutoff_frequency_hz=180.0, gain_db=deltas[0] * 0.75),
            pedalboard.PeakFilter(cutoff_frequency_hz=450.0, gain_db=deltas[1] * 0.75, q=0.9),
            pedalboard.PeakFilter(cutoff_frequency_hz=1200.0, gain_db=deltas[2] * 0.75, q=0.9),
            pedalboard.PeakFilter(cutoff_frequency_hz=2800.0, gain_db=deltas[3] * 0.75, q=1.0),
            pedalboard.HighShelfFilter(cutoff_frequency_hz=5000.0, gain_db=deltas[4] * 0.75),
        ]
    )

    # Pedalboard expects (channels, samples)
    ch_first = src_2d.T.astype(np.float32, copy=False)
    processed = board(ch_first, sample_rate).T
    matched = _match_rms_safely(processed, ref_rms)
    return _write_wav(out_wav, matched, sample_rate)


def _apply_cut_edge_fades(audio: np.ndarray, sample_rate: int, fade_ms: float) -> np.ndarray:
    """Apply splice guard + raised-cosine fade-in/out so head/tail 40ms stay <= -24 dBFS."""
    out = audio.astype(np.float32, copy=True)
    n = out.shape[0]
    if n < 8:
        return out * np.float32(0.01)

    fade_n = max(8, int(round((max(1.0, float(fade_ms)) / 1000.0) * sample_rate)))
    # 35ms splice-edge floor + fade_ms cosine ramp guarantees even a 0 dBFS cut edge
    # drops below -24 dBFS averaged across the full head/tail 40ms boundary window.
    guard_n = int(round(0.035 * sample_rate)) if float(fade_ms) >= 25.0 else 0
    if n < (guard_n + fade_n) * 2 + 16:
        guard_n = min(guard_n, max(0, (n - 2 * fade_n) // 4))
        fade_n = min(fade_n, max(4, (n - 2 * guard_n) // 3))

    env = np.ones(n, dtype=np.float32)
    if guard_n > 0:
        env[:guard_n] = np.float32(0.0)
        env[-guard_n:] = np.float32(0.0)

    u_in = np.linspace(0.0, 1.0, fade_n, dtype=np.float32)
    ramp_in = 0.5 * (1.0 - np.cos(math.pi * u_in))
    ramp_out = 0.5 * (1.0 + np.cos(math.pi * u_in))
    env[guard_n : guard_n + fade_n] *= ramp_in
    env[n - guard_n - fade_n : n - guard_n] *= ramp_out

    if out.ndim == 2:
        out *= env[:, None]
    else:
        out *= env
    return out


def clean_dialogue_and_apply_cut_fades(
    in_wav: Path | str,
    out_wav: Path | str,
    fade_ms: float = 30.0,
    *,
    sample_rate: int = DEFAULT_SAMPLE_RATE,
) -> Path:
    """Clean dialogue at 48kHz (DeepFilterNet or pedalboard 85Hz HPF+gate+comp) + cut fades."""
    ensure_vendor_paths()
    audio_2d, _ = _load_audio_any(in_wav, target_sr=sample_rate)

    cleaned_2d: np.ndarray | None = None
    try:
        from df.enhance import enhance, init_df  # type: ignore

        model, df_state, _ = init_df()
        import torch

        mono_t = torch.from_numpy(_to_mono(audio_2d)).unsqueeze(0)
        enh = enhance(model, df_state, mono_t).squeeze(0).cpu().numpy()
        cleaned_2d = _to_stereo(enh)
    except Exception:
        cleaned_2d = None

    if cleaned_2d is None:
        # Noise-gate-free vocal conditioning (zero aggressive NoiseGate pumping!)
        board = pedalboard.Pedalboard(
            [
                pedalboard.HighpassFilter(cutoff_frequency_hz=85.0),
                pedalboard.LowShelfFilter(cutoff_frequency_hz=150.0, gain_db=-1.5),
                pedalboard.Compressor(threshold_db=-14.0, ratio=1.8, attack_ms=10.0, release_ms=120.0),
            ]
        )
        cleaned_2d = board(audio_2d.T, sample_rate).T

    faded = _apply_cut_edge_fades(cleaned_2d, sample_rate=sample_rate, fade_ms=fade_ms)
    return _write_wav(out_wav, faded, sample_rate)


class _AudioArtifactResult(dict):
    """Dict result that also satisfies `os.PathLike` pointing to `out_wav`."""

    def __fspath__(self) -> str:
        return str(self["out_wav"])


def _demucs_weights_ready(model_name: str = "htdemucs", *, allow_download: bool = False) -> bool:
    """Return True if `demucs` is installed and weights are cached locally (or explicitly downloadable / mocked)."""
    try:
        from demucs import apply as _demucs_apply  # noqa: F401
        from demucs import pretrained as demucs_pretrained
    except Exception:
        return False

    # Allow unit tests / custom callers that monkeypatch `demucs.pretrained.get_model`
    if getattr(demucs_pretrained.get_model, "__module__", "") != "demucs.pretrained":
        return True
    if allow_download:
        return True

    torch_home = Path(os.environ.get("TORCH_HOME") or DEFAULT_TORCH_HOME)
    hf_home = Path(os.environ.get("HF_HOME") or DEFAULT_HF_HOME)
    search_dirs = [
        torch_home / "hub" / "checkpoints",
        Path.home() / ".cache" / "torch" / "hub" / "checkpoints",
        AI_CINEMA_ARSENAL_ROOT / "demucs",
        hf_home,
    ]
    model_key = str(model_name or "htdemucs").strip().lower()
    # Official htdemucs bag signature hash prefix is 955717e8
    markers = (model_key, "955717e8", "htdemucs", "hdemucs")
    for d in search_dirs:
        if not d.is_dir():
            continue
        try:
            for f in d.iterdir():
                name_l = f.name.lower()
                if f.is_file() and f.suffix.lower() in (".th", ".pth", ".ckpt") and any(m in name_l for m in markers):
                    return True
        except Exception:
            continue
    return False


def _spectral_denoise_dialogue_48k(audio_2d: np.ndarray, sample_rate: int) -> np.ndarray:
    """Noise-gate-free stationary spectral floor suppressor preserving soft consonants and breaths."""
    n_samples, n_ch = audio_2d.shape
    if n_samples < 512:
        return audio_2d.astype(np.float32, copy=True)

    n_fft = 2048
    hop = 512
    out = np.zeros((n_samples, n_ch), dtype=np.float32)
    freqs = np.fft.rfftfreq(n_fft, d=1.0 / float(sample_rate))
    sub_rumble = (freqs < 80.0).astype(np.float64)[:, None]
    smooth_k = np.array([0.25, 0.50, 0.25], dtype=np.float64)

    for ch in range(n_ch):
        sig = audio_2d[:, ch].astype(np.float64)
        _, _, zxx = scipy_signal.stft(
            sig,
            fs=sample_rate,
            window="hann",
            nperseg=n_fft,
            noverlap=n_fft - hop,
            padded=True,
        )
        mag2 = np.abs(zxx) ** 2
        noise_psd = np.percentile(mag2, 15, axis=1, keepdims=True)
        # Soft Wiener gain bounded at -9.5 dB floor so room air never pumps or gates
        gain = np.clip((mag2 - 1.30 * noise_psd) / np.maximum(mag2, 1e-12), _db_to_linear(-9.5), 1.0)
        gain = scipy_signal.convolve2d(gain, smooth_k[:, None], mode="same", boundary="symm")
        gain = gain * (1.0 - 0.92 * sub_rumble)
        _, rec = scipy_signal.istft(
            zxx * gain,
            fs=sample_rate,
            window="hann",
            nperseg=n_fft,
            noverlap=n_fft - hop,
        )
        if len(rec) >= n_samples:
            out[:, ch] = rec[:n_samples].astype(np.float32)
        else:
            out[: len(rec), ch] = rec.astype(np.float32)
    return out


def isolate_clean_dialogue_48k(
    in_media: Path | str,
    out_wav: Path | str,
    *,
    sample_rate: int = DEFAULT_SAMPLE_RATE,
    prefer_demucs: bool = True,
    apply_cut_fades: bool = True,
    fade_ms: float = 30.0,
    subtype: str = "PCM_24",
    demucs_model: str = "htdemucs",
    allow_model_download: bool = False,
) -> dict[str, Any]:
    """Extract clean 48kHz float32/PCM_24 dialogue stem without 44.1kHz PCM_16 degradation.

    - Decodes source audio/video in 32-bit float (`pcm_f32le` for video containers).
    - Uses `demucs` (`htdemucs`) when installed, `prefer_demucs=True`, and weights are ready,
      resampling the separated float32 vocals stem cleanly back to native `sample_rate` (48 kHz).
    - Falls back deterministically to offline noise-gate-free STFT spectral cleanup + pedalboard
      vocal HPF/EQ/leveler (preserving soft breaths/consonants) + optional 30ms cut-edge fades.
    """
    ensure_vendor_paths()
    sr = int(sample_rate)
    if sr < 48000:
        raise ValueError(f"Cinema dialogue isolation requires sample_rate >= 48000 Hz, got {sr}.")

    audio_2d, _ = _load_audio_any(in_media, target_sr=sr)
    if audio_2d.size == 0:
        raise ValueError(f"Input media contains no decodable audio samples: {in_media}")

    n_orig = audio_2d.shape[0]
    orig_channels = 1 if audio_2d.shape[1] == 1 else 2
    work_2d = audio_2d[:, :1].astype(np.float32, copy=True) if orig_channels == 1 else _to_stereo(audio_2d)

    isolated_2d: np.ndarray | None = None
    backend_used = "pedalboard_spectral_hpf_48k"
    demucs_used = False
    demucs_error: str | None = None

    if prefer_demucs and _demucs_weights_ready(demucs_model, allow_download=allow_model_download):
        try:
            import torch
            from demucs.apply import apply_model
            from demucs.pretrained import get_model

            model = get_model(demucs_model)
            model_sr = int(getattr(model, "samplerate", 44100))
            model_ch = int(getattr(model, "audio_channels", 2))
            demucs_in = _to_stereo(work_2d) if model_ch == 2 else _to_mono(work_2d)[:, None]
            demucs_in_rs = _resample_audio(demucs_in, sr, model_sr)

            with torch.no_grad():
                mix_tensor = torch.from_numpy(demucs_in_rs.T.copy()).to(torch.float32).unsqueeze(0)
                estimates = apply_model(
                    model,
                    mix_tensor,
                    shifts=1,
                    split=True,
                    overlap=0.25,
                    progress=False,
                )
            sources = [str(s).lower() for s in getattr(model, "sources", ("drums", "bass", "other", "vocals"))]
            vocal_idx = sources.index("vocals") if "vocals" in sources else (estimates.shape[1] - 1)
            vocals_native = estimates[0, vocal_idx].detach().cpu().numpy().T.astype(np.float32)

            # Resample cleanly back to native 48kHz float32 (NEVER leaving stem at 44.1kHz!)
            vocals_48k = _resample_audio(vocals_native, model_sr, sr)
            if len(vocals_48k) >= n_orig:
                vocals_48k = vocals_48k[:n_orig]
            else:
                pad = np.zeros((n_orig - len(vocals_48k), vocals_48k.shape[1]), dtype=np.float32)
                vocals_48k = np.vstack([vocals_48k, pad])

            hpf_board = pedalboard.Pedalboard([pedalboard.HighpassFilter(cutoff_frequency_hz=80.0)])
            vocals_48k = hpf_board(vocals_48k.T, sr).T.astype(np.float32)
            isolated_2d = _to_mono(vocals_48k)[:, None] if orig_channels == 1 else _to_stereo(vocals_48k)
            backend_used = f"demucs_{demucs_model}_48k"
            demucs_used = True
        except Exception as exc:
            demucs_error = str(exc)
            isolated_2d = None

    if isolated_2d is None:
        # Deterministic offline noise-gate-free spectral cleanup + pedalboard vocal conditioning
        denoised = _spectral_denoise_dialogue_48k(work_2d, sr)
        clean_board = pedalboard.Pedalboard(
            [
                pedalboard.HighpassFilter(cutoff_frequency_hz=85.0),
                pedalboard.LowShelfFilter(cutoff_frequency_hz=155.0, gain_db=-2.0),
                pedalboard.PeakFilter(cutoff_frequency_hz=2650.0, gain_db=1.2, q=0.9),
                pedalboard.Compressor(threshold_db=-18.0, ratio=1.6, attack_ms=12.0, release_ms=140.0),
            ]
        )
        isolated_2d = clean_board(denoised.T, sr).T.astype(np.float32)

    if apply_cut_fades:
        isolated_2d = _apply_cut_edge_fades(isolated_2d, sample_rate=sr, fade_ms=fade_ms)

    out_sub = str(subtype or "PCM_24").strip().upper()
    if out_sub not in ("PCM_24", "FLOAT"):
        out_sub = "PCM_24"
    write_arr = isolated_2d[:, 0] if orig_channels == 1 else isolated_2d
    out_path = _write_wav(out_wav, write_arr, sample_rate=sr, subtype=out_sub)

    return _AudioArtifactResult(
        {
            "out_wav": str(out_path),
            "path": str(out_path.resolve()),
            "sample_rate": sr,
            "channels": orig_channels,
            "subtype": out_sub,
            "backend": backend_used,
            "demucs_used": demucs_used,
            "demucs_error": demucs_error,
            "apply_cut_fades": bool(apply_cut_fades),
            "duration_sec": round(n_orig / float(sr), 4),
            "rms_dbfs": round(_linear_to_db(_rms_linear(isolated_2d)), 2),
            "peak_dbfs": round(_linear_to_db(float(np.max(np.abs(isolated_2d)))), 2),
        }
    )


SCENE_ROOM_PRESETS: dict[str, dict[str, Any]] = {
    "int_dining": {
        "rt60_sec": 0.58,
        "pre_delay_ms": 14.0,
        "early_taps_ms": (14.0, 21.5, 29.0, 38.5, 49.0, 63.0),
        "hp_cutoff_hz": 115.0,
        "lp_cutoff_hz": 4800.0,
        "tail_density": 0.85,
        "description": "Warm mahogany luxury dining room / restaurant interior",
    },
    "int_hallway": {
        "rt60_sec": 0.86,
        "pre_delay_ms": 9.0,
        "early_taps_ms": (9.0, 15.0, 22.5, 31.0, 41.5, 53.0, 68.0, 84.0),
        "hp_cutoff_hz": 135.0,
        "lp_cutoff_hz": 6200.0,
        "tail_density": 1.0,
        "description": "Reflective marble/plaster corridor & foyer",
    },
    "int_office": {
        "rt60_sec": 0.32,
        "pre_delay_ms": 7.0,
        "early_taps_ms": (7.0, 12.5, 18.5, 26.0, 35.0),
        "hp_cutoff_hz": 130.0,
        "lp_cutoff_hz": 4200.0,
        "tail_density": 0.72,
        "description": "Intimate acoustically damped executive office / study",
    },
    "ext_night": {
        "rt60_sec": 0.44,
        "pre_delay_ms": 28.0,
        "early_taps_ms": (28.0, 46.5, 71.0, 104.0),
        "hp_cutoff_hz": 160.0,
        "lp_cutoff_hz": 2900.0,
        "tail_density": 0.48,
        "description": "Open night street / rooftop with distant urban slapback",
    },
}

_ROOM_PRESET_ALIASES: dict[str, str] = {
    "int_luxury_dining": "int_dining",
    "dining": "int_dining",
    "restaurant": "int_dining",
    "hallway": "int_hallway",
    "corridor": "int_hallway",
    "office": "int_office",
    "study": "int_office",
    "ext_night_street": "ext_night",
    "exterior": "ext_night",
    "night_street": "ext_night",
}


def build_scene_room_ir(
    room_preset: str = "int_dining",
    *,
    sample_rate: int = DEFAULT_SAMPLE_RATE,
    seed: int = 2026,
) -> np.ndarray:
    """Synthesize a deterministic physical-modeled stereo room impulse response `(ir_len, 2)`."""
    raw_key = str(room_preset or "int_dining").strip().lower()
    preset_key = _ROOM_PRESET_ALIASES.get(raw_key, raw_key)
    if preset_key not in SCENE_ROOM_PRESETS:
        raise ValueError(
            f"Unknown room_preset '{room_preset}'. Supported presets: {sorted(SCENE_ROOM_PRESETS.keys())}"
        )

    spec = SCENE_ROOM_PRESETS[preset_key]
    sr = int(sample_rate)
    rt60 = float(spec["rt60_sec"])
    ir_dur_s = max(0.25, min(2.0, rt60 * 1.35))
    n = max(256, int(round(ir_dur_s * sr)))
    t = np.arange(n, dtype=np.float64) / float(sr)

    rng = np.random.default_rng(int(seed) + sum((i + 1) * ord(ch) for i, ch in enumerate(preset_key)))
    decay_rate = math.log(1000.0) / max(0.08, rt60)  # -60 dB at t = rt60

    # Decorrelated stereo diffuse late tail starting smoothly after pre-delay
    pre_s = float(spec["pre_delay_ms"]) / 1000.0
    onset = np.clip((t - pre_s) / 0.018, 0.0, 1.0)
    tail_env_mid = onset * np.exp(-decay_rate * np.maximum(0.0, t - pre_s))
    tail_env_air = onset * np.exp(-decay_rate * 1.85 * np.maximum(0.0, t - pre_s))

    noise_l = rng.standard_normal(n)
    noise_r = rng.standard_normal(n)
    nyq = 0.5 * float(sr)
    hp_w = max(20.0 / nyq, min(0.45, float(spec["hp_cutoff_hz"]) / nyq))
    lp_w = max(hp_w + 0.05, min(0.95, float(spec["lp_cutoff_hz"]) / nyq))
    mid_split_w = max(hp_w + 0.02, min(lp_w - 0.02, 1800.0 / nyq))

    sos_mid = scipy_signal.butter(3, [hp_w, mid_split_w], btype="bandpass", output="sos")
    sos_air = scipy_signal.butter(3, [mid_split_w, lp_w], btype="bandpass", output="sos")

    density = float(spec["tail_density"])
    ir_l = density * (
        scipy_signal.sosfiltfilt(sos_mid, noise_l) * tail_env_mid
        + 0.55 * scipy_signal.sosfiltfilt(sos_air, noise_l) * tail_env_air
    )
    ir_r = density * (
        scipy_signal.sosfiltfilt(sos_mid, noise_r) * tail_env_mid
        + 0.55 * scipy_signal.sosfiltfilt(sos_air, noise_r) * tail_env_air
    )

    # Discrete stereo lateral early reflections (Haas-decorrelated L/R wall arrivals)
    for tap_i, tap_ms in enumerate(spec["early_taps_ms"]):
        gain_tap = (0.72 ** tap_i) * 0.55
        sign = -1.0 if (tap_i % 2 == 1) else 1.0
        haas_ms = 0.65 if (tap_i % 2 == 0) else -0.65
        idx_l = int(round(((float(tap_ms) + max(0.0, haas_ms)) / 1000.0) * sr))
        idx_r = int(round(((float(tap_ms) + max(0.0, -haas_ms)) / 1000.0) * sr))
        pan_l = 0.78 if (tap_i % 2 == 0) else 0.42
        pan_r = 0.42 if (tap_i % 2 == 0) else 0.78
        if 0 <= idx_l < n:
            ir_l[idx_l] += sign * gain_tap * pan_l
        if 0 <= idx_r < n:
            ir_r[idx_r] += sign * gain_tap * pan_r

    # Smooth micro-taper on early taps + unit-L2-energy normalization per channel
    sos_band = scipy_signal.butter(2, [hp_w, lp_w], btype="bandpass", output="sos")
    ir_l = scipy_signal.sosfiltfilt(sos_band, ir_l)
    ir_r = scipy_signal.sosfiltfilt(sos_band, ir_r)

    fade_end = min(n // 5, max(32, int(0.025 * sr)))
    end_taper = 0.5 * (1.0 + np.cos(np.pi * np.linspace(0.0, 1.0, fade_end)))
    ir_l[-fade_end:] *= end_taper
    ir_r[-fade_end:] *= end_taper

    norm_l = max(float(np.linalg.norm(ir_l)), 1e-12)
    norm_r = max(float(np.linalg.norm(ir_r)), 1e-12)
    ir_stereo = np.stack([ir_l / norm_l, ir_r / norm_r], axis=1).astype(np.float32)
    return ir_stereo


def apply_scene_room_reverb(
    in_wav: Path | str,
    out_wav: Path | str,
    *,
    room_preset: str = "int_dining",
    wet_mix: float = 0.14,
    sample_rate: int = DEFAULT_SAMPLE_RATE,
) -> dict[str, Any]:
    """Convolve dry V.O., TTS, or Foley with a physical-modeled stereo scene room IR via `fftconvolve`."""
    ensure_vendor_paths()
    sr = int(sample_rate)
    wet = float(np.clip(wet_mix, 0.0, 1.0))

    raw_key = str(room_preset or "int_dining").strip().lower()
    preset_key = _ROOM_PRESET_ALIASES.get(raw_key, raw_key)
    ir_st = build_scene_room_ir(preset_key, sample_rate=sr)

    dry_raw, _ = _load_audio_any(in_wav, target_sr=sr)
    dry_st = _to_stereo(dry_raw).astype(np.float64)
    n = dry_st.shape[0]
    if n == 0:
        raise ValueError(f"Input audio is empty: {in_wav}")

    wet_l = scipy_signal.fftconvolve(dry_st[:, 0], ir_st[:, 0].astype(np.float64), mode="full")[:n]
    wet_r = scipy_signal.fftconvolve(dry_st[:, 1], ir_st[:, 1].astype(np.float64), mode="full")[:n]
    wet_st = np.stack([wet_l, wet_r], axis=1)

    # Click-free 12ms tail release at clip boundary
    tail_fade = min(n // 6, max(16, int(0.012 * sr)))
    if tail_fade > 2:
        taper = 0.5 * (1.0 + np.cos(np.pi * np.linspace(0.0, 1.0, tail_fade)))
        wet_st[-tail_fade:] *= taper[:, None]

    dry_gain = math.sqrt(max(0.0, 1.0 - wet * wet * 0.5))
    blended = dry_gain * dry_st + wet * wet_st
    peak = float(np.max(np.abs(blended)))
    if peak > 0.985:
        blended *= 0.985 / peak

    out_path = _write_wav(out_wav, blended.astype(np.float32), sample_rate=sr)
    side = 0.5 * (blended[:, 0] - blended[:, 1])
    corr_den = float(np.linalg.norm(blended[:, 0]) * np.linalg.norm(blended[:, 1]))
    corr_lr = float(np.dot(blended[:, 0], blended[:, 1]) / corr_den) if corr_den > 1e-12 else 1.0

    return _AudioArtifactResult(
        {
            "out_wav": str(out_path),
            "path": str(out_path.resolve()),
            "room_preset": preset_key,
            "rt60_sec": float(SCENE_ROOM_PRESETS[preset_key]["rt60_sec"]),
            "wet_mix": round(wet, 4),
            "sample_rate": sr,
            "channels": 2,
            "duration_sec": round(n / float(sr), 4),
            "side_rms_dbfs": round(_linear_to_db(_rms_linear(side)), 2),
            "corr_lr": round(corr_lr, 4),
        }
    )


def build_cinema_soundscape_plan(edl: Any, contract: Any) -> dict[str, Any]:
    """Build a multi-layer soundscape specification wiring ACE-Step-1.5 + MMAudio + Pedalboard."""
    from .edl_engine import EditDecisionList
    from .production_contract import ProductionContract, frames_to_seconds

    edl_obj = EditDecisionList.load(edl) if isinstance(edl, (str, Path)) else edl
    contract_obj = ProductionContract.load(contract) if isinstance(contract, (str, Path)) else contract

    fps_num = int(edl_obj.fps_num)
    fps_den = int(edl_obj.fps_den)
    total_frames = int(edl_obj.total_duration_frames)
    total_sec = float(edl_obj.total_duration_sec)

    pic_items = edl_obj.tracks["picture"].items if "picture" in edl_obj.tracks else []
    shot_map = {sh.shot_id: sh for sh in contract_obj.shots}
    scene_map = {sc.scene_id: sc for sc in contract_obj.scene_registry}

    dialogue_windows: list[dict[str, Any]] = []
    foley_cues: list[dict[str, Any]] = []
    scene_spans: dict[str, list[float]] = {}

    for it in pic_items:
        st_s = round(frames_to_seconds(it.timeline_start_frame, fps_num, fps_den), 4)
        en_s = round(frames_to_seconds(it.timeline_end_frame, fps_num, fps_den), 4)
        sc_id = str(it.visual_continuity_constraints.get("scene_id") or "")
        if not sc_id and it.shot_id in shot_map:
            sc_id = shot_map[it.shot_id].scene_id
        if sc_id:
            if sc_id not in scene_spans:
                scene_spans[sc_id] = [st_s, en_s]
            else:
                scene_spans[sc_id][0] = min(scene_spans[sc_id][0], st_s)
                scene_spans[sc_id][1] = max(scene_spans[sc_id][1], en_s)

        if it.dialogue_line_ids:
            dialogue_windows.append(
                {
                    "shot_id": it.shot_id,
                    "scene_id": sc_id,
                    "start_sec": st_s,
                    "end_sec": en_s,
                    "speaker_id": it.metadata.get("active_speaker_id"),
                    "line_ids": list(it.dialogue_line_ids),
                }
            )

        sh_spec = shot_map.get(it.shot_id)
        action_desc = sh_spec.action if sh_spec and sh_spec.action else f"Ambient cinema plate for {it.shot_id}"
        foley_cues.append(
            {
                "shot_id": it.shot_id,
                "scene_id": sc_id,
                "start_sec": st_s,
                "duration_sec": round(max(0.1, en_s - st_s), 4),
                "engine": "MMAudio",
                "engine_repo": str(MMAUDIO_DIR),
                "engine_available": (MMAUDIO_DIR / "demo.py").is_file(),
                "prompt": action_desc,
                "duck_under_dialogue": bool(it.dialogue_line_ids),
            }
        )

    music_cues: list[dict[str, Any]] = []
    for sc_id, (sc_st, sc_en) in scene_spans.items():
        sc = scene_map.get(sc_id)
        music_cues.append(
            {
                "scene_id": sc_id,
                "title": sc.title if sc else sc_id,
                "start_sec": sc_st,
                "end_sec": sc_en,
                "duration_sec": round(max(0.5, sc_en - sc_st), 4),
                "primary_backend": "ACE-Step-1.5",
                "offload_profile": "COLAB_OFFLOAD_16GB_PLUS",
                "local_fallback": "pedalboard_felt_piano_strings",
                "duck_db": float(contract_obj.audio_delivery_spec.music_duck_db),
                "base_db": float(contract_obj.audio_delivery_spec.music_base_db),
            }
        )

    return {
        "production_id": contract_obj.production_id,
        "title": contract_obj.title,
        "fps_num": fps_num,
        "fps_den": fps_den,
        "total_duration_frames": total_frames,
        "total_duration_sec": round(total_sec, 4),
        "engines": {
            "music": "ACE-Step-1.5",
            "foley": "MMAudio",
            "mmaudio_path": str(MMAUDIO_DIR),
            "mmaudio_ready": (MMAUDIO_DIR / "demo.py").is_file(),
            "dsp_mixer": "pedalboard",
            "loudness_meter": "pyloudnorm",
        },
        "mixing_spec": {
            "sample_rate": DEFAULT_SAMPLE_RATE,
            "channels": 2,
            "target_lufs": float(contract_obj.audio_delivery_spec.target_lufs),
            "lufs_tolerance": 0.5,
            "max_true_peak_dbtp": float(contract_obj.audio_delivery_spec.max_true_peak_dbtp),
            "cut_fade_ms": 30.0,
            "dialogue_hpf_hz": 85.0,
        },
        "dialogue_windows": dialogue_windows,
        "music_cues": music_cues,
        "foley_cues": foley_cues,
        "room_tone_beds": [
            {"scene_id": sc_id, "start_sec": sp[0], "end_sec": sp[1], "gain_db": -26.0}
            for sc_id, sp in scene_spans.items()
        ],
    }


def _extract_dialogue_windows(
    dialogue_stereo: np.ndarray,
    sr: int,
    explicit_windows: Sequence[tuple[float, float]] | None,
    *,
    smooth_sec: float = 0.250,
) -> np.ndarray:
    """Compute smooth 0..1 speech activity envelope for BGM ducking."""
    n = dialogue_stereo.shape[0]
    activity = np.zeros(n, dtype=np.float32)

    if explicit_windows:
        for s_sec, e_sec in explicit_windows:
            s_i = max(0, int(round(float(s_sec) * sr)))
            e_i = min(n, int(round(float(e_sec) * sr)))
            if e_i > s_i:
                activity[s_i:e_i] = 1.0
    else:
        # RMS energy voice activity detector (20ms window)
        mono = _to_mono(dialogue_stereo)
        win = max(64, int(0.020 * sr))
        sq = mono * mono
        kernel = np.ones(win, dtype=np.float32) / float(win)
        rms = np.sqrt(np.convolve(sq, kernel, mode="same") + 1e-12)
        activity = (rms > _db_to_linear(-40.0)).astype(np.float32)

    # Smooth transitions so ducking breathes musically without cut-edge cliffs
    smooth_n = max(16, int(max(0.05, float(smooth_sec)) * sr))
    if np.any(activity > 0):
        ramp = np.hanning(smooth_n).astype(np.float32)
        ramp /= max(float(np.sum(ramp)), 1e-6)
        smoothed = np.convolve(activity, ramp, mode="same")
        return np.clip(smoothed * 1.5, 0.0, 1.0).astype(np.float32)
    return activity


def _normalize_silence_pockets(
    silence_pockets: Sequence[tuple[float, float] | Mapping[str, Any]] | None,
) -> list[dict[str, float]]:
    """Normalize silence pocket specs to dicts with start_sec, end_sec, floor_db, fade_out_sec, fade_in_sec."""
    out: list[dict[str, float]] = []
    if not silence_pockets:
        return out
    for raw in silence_pockets:
        if isinstance(raw, Mapping):
            s_sec = float(raw.get("start_sec", 0.0))
            e_sec = float(raw.get("end_sec", s_sec))
            floor_db = float(raw.get("floor_db", -48.0))
            fade_out = max(0.02, float(raw.get("fade_out_sec", 0.30)))
            fade_in = max(0.05, float(raw.get("fade_in_sec", 1.40)))
        elif isinstance(raw, (tuple, list)) and len(raw) >= 2:
            s_sec = float(raw[0])
            e_sec = float(raw[1])
            floor_db = float(raw[2]) if len(raw) >= 3 else -48.0
            fade_out = 0.30
            fade_in = 1.40
        else:
            continue
        if e_sec > s_sec + 0.05:
            out.append(
                {
                    "start_sec": max(0.0, s_sec),
                    "end_sec": max(0.0, e_sec),
                    "floor_db": min(-6.0, floor_db),
                    "fade_out_sec": fade_out,
                    "fade_in_sec": fade_in,
                }
            )
    return out


def _build_silence_pocket_envelope(
    total_n: int,
    sr: int,
    pockets: list[dict[str, float]],
) -> np.ndarray:
    """Build a smooth 0..1 BGM gain multiplier carving intentional dramatic silence pockets."""
    env = np.ones(total_n, dtype=np.float64)
    for p in pockets:
        s_i = max(0, min(total_n, int(round(p["start_sec"] * sr))))
        e_i = max(0, min(total_n, int(round(p["end_sec"] * sr))))
        if e_i <= s_i:
            continue
        floor_g = _db_to_linear(p["floor_db"])
        fo_n = max(8, int(round(p["fade_out_sec"] * sr)))
        fi_n = max(8, int(round(p["fade_in_sec"] * sr)))

        pocket_env = np.ones(total_n, dtype=np.float64)
        # Fast dramatic drop into silence leading right into s_i (or at head of pocket if s_i == 0)
        if s_i > 0:
            drop_s = max(0, s_i - fo_n)
            drop_len = s_i - drop_s
            if drop_len > 1:
                t = np.linspace(0.0, 1.0, drop_len, dtype=np.float64)
                pocket_env[drop_s:s_i] = floor_g + (1.0 - floor_g) * 0.5 * (1.0 + np.cos(np.pi * t))
            pocket_env[s_i:e_i] = floor_g
        else:
            drop_e = min(e_i, fo_n)
            if drop_e > 1:
                t = np.linspace(0.0, 1.0, drop_e, dtype=np.float64)
                pocket_env[0:drop_e] = floor_g + (1.0 - floor_g) * 0.5 * (1.0 + np.cos(np.pi * t))
            pocket_env[drop_e:e_i] = floor_g

        # Slow haunting re-entry after e_i
        if e_i < total_n:
            rise_e = min(total_n, e_i + fi_n)
            rise_len = rise_e - e_i
            if rise_len > 1:
                t = np.linspace(0.0, 1.0, rise_len, dtype=np.float64)
                pocket_env[e_i:rise_e] = floor_g + (1.0 - floor_g) * 0.5 * (1.0 - np.cos(np.pi * t))

        env = np.minimum(env, pocket_env)
    return env


def _split_bgm_spectral_bands(
    bgm_stereo: np.ndarray,
    sample_rate: int,
    *,
    low_crossover_hz: float = 280.0,
    high_crossover_hz: float = 3600.0,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Split stereo BGM into phase-matched zero-phase Butterworth bands: `<280 Hz`, `280-3600 Hz`, `>3600 Hz`.

    Uses complementary zero-phase `sosfiltfilt` responses so `band_low + band_mid + band_high == bgm_stereo`
    to machine precision outside ducked speech windows, with 0.0-degree phase shift across crossovers.
    """
    x = bgm_stereo.astype(np.float64, copy=False)
    if x.shape[0] <= 64:
        zeros = np.zeros_like(x)
        return zeros, x.copy(), zeros

    nyq = 0.5 * float(sample_rate)
    w_lo = max(20.0 / nyq, min(0.45, float(low_crossover_hz) / nyq))
    w_hi = max(w_lo + 0.05, min(0.92, float(high_crossover_hz) / nyq))

    sos_low = scipy_signal.butter(4, w_lo, btype="lowpass", output="sos")
    sos_high = scipy_signal.butter(4, w_hi, btype="highpass", output="sos")

    band_low = scipy_signal.sosfiltfilt(sos_low, x, axis=0)
    band_high = scipy_signal.sosfiltfilt(sos_high, x, axis=0)
    band_mid = x - band_low - band_high
    return band_low, band_mid, band_high


def mix_cinema_audio_pedalboard(
    dialogue_wav: Path | str,
    out_wav: Path | str,
    *,
    bgm_wav: Path | str | None = None,
    foley_tracks: Sequence[tuple[Path | str, float] | dict[str, Any]] | None = None,
    room_tone_wav: Path | str | None = None,
    dialogue_windows: Sequence[tuple[float, float]] | None = None,
    silence_pockets: Sequence[tuple[float, float] | Mapping[str, Any]] | None = None,
    soundscape_plan: dict[str, Any] | None = None,
    target_lufs: float = -16.0,
    max_true_peak_dbtp: float = -1.5,
    duck_db: float = -12.0,
    duck_smooth_sec: float = 0.250,
    spectral_ducking: bool = False,
    bgm_base_gain_db: float = -10.0,
    foley_gain_db: float = -8.0,
    room_tone_gain_db: float = -24.0,
    room_tone_target_dbfs: float | None = None,
    sample_rate: int = DEFAULT_SAMPLE_RATE,
) -> dict[str, Any]:
    """Mix dialogue, ducked BGM (broadband or 3-band spectral sidechain), foley, and RMS-calibrated room tone."""
    ensure_vendor_paths()
    if soundscape_plan:
        mix_spec = soundscape_plan.get("mixing_spec") or {}
        if "target_lufs" in mix_spec:
            target_lufs = float(mix_spec["target_lufs"])
        if "max_true_peak_dbtp" in mix_spec:
            max_true_peak_dbtp = float(mix_spec["max_true_peak_dbtp"])
        if not spectral_ducking and bool(mix_spec.get("spectral_ducking", False)):
            spectral_ducking = True
        if room_tone_target_dbfs is None and mix_spec.get("room_tone_target_dbfs") is not None:
            room_tone_target_dbfs = float(mix_spec["room_tone_target_dbfs"])
        if dialogue_windows is None and soundscape_plan.get("dialogue_windows"):
            dialogue_windows = [
                (float(w["start_sec"]), float(w["end_sec"]))
                for w in soundscape_plan["dialogue_windows"]
            ]
        if silence_pockets is None and soundscape_plan.get("silence_pockets"):
            silence_pockets = soundscape_plan["silence_pockets"]

    norm_pockets = _normalize_silence_pockets(silence_pockets)

    dlg_raw, _ = _load_audio_any(dialogue_wav, target_sr=sample_rate)
    dlg_stereo = _to_stereo(dlg_raw)
    total_n = dlg_stereo.shape[0]
    if total_n == 0:
        raise ValueError("Dialogue audio is empty.")

    # Dialogue bus polish
    dlg_board = pedalboard.Pedalboard(
        [
            pedalboard.HighpassFilter(cutoff_frequency_hz=85.0),
            pedalboard.Compressor(threshold_db=-20.0, ratio=2.2, attack_ms=10.0, release_ms=120.0),
            pedalboard.LowShelfFilter(cutoff_frequency_hz=120.0, gain_db=-1.5),
        ]
    )
    mix = dlg_board(dlg_stereo.T, sample_rate).T.astype(np.float64)

    cached_speech_env: np.ndarray | None = None

    def _get_speech_env() -> np.ndarray:
        nonlocal cached_speech_env
        if cached_speech_env is None:
            cached_speech_env = _extract_dialogue_windows(
                dlg_stereo, sample_rate, dialogue_windows, smooth_sec=duck_smooth_sec
            )
        return cached_speech_env

    bgm_mixed = False
    bgm_looped = False
    if bgm_wav is not None and Path(bgm_wav).is_file():
        bgm_raw, _ = _load_audio_any(bgm_wav, target_sr=sample_rate)
        bgm_st = _to_stereo(bgm_raw)
        if len(bgm_st) < total_n:
            # Smooth 250ms raised-cosine crossfade concat prevents clicks/pops at BGM repeat seams!
            bgm_looped = True
            xf_ms = min(250.0, (len(bgm_st) / float(sample_rate)) * 200.0)
            xf_samples = max(16, int(round((xf_ms / 1000.0) * sample_rate)))
            eff_step = max(1, len(bgm_st) - xf_samples)
            reps = max(2, math.ceil(total_n / float(eff_step)) + 1)
            bgm_st = _crossfade_concat([bgm_st] * reps, fade_samples=xf_samples)[:total_n]
            if len(bgm_st) < total_n:
                bgm_st = np.pad(bgm_st, ((0, total_n - len(bgm_st)), (0, 0)))
        else:
            bgm_st = bgm_st[:total_n]

        speech_env = _get_speech_env().astype(np.float64)
        base_g = _db_to_linear(bgm_base_gain_db)

        if spectral_ducking:
            band_low, band_mid, band_high = _split_bgm_spectral_bands(bgm_st, sample_rate)
            duck_low_g = _db_to_linear(bgm_base_gain_db + float(duck_db) * 0.35)
            duck_mid_g = _db_to_linear(bgm_base_gain_db + float(duck_db))
            duck_high_g = _db_to_linear(bgm_base_gain_db + float(duck_db) * 0.45)

            env_low = base_g * (1.0 - speech_env) + duck_low_g * speech_env
            env_mid = base_g * (1.0 - speech_env) + duck_mid_g * speech_env
            env_high = base_g * (1.0 - speech_env) + duck_high_g * speech_env
            bgm_bus = (
                band_low * env_low[:, None]
                + band_mid * env_mid[:, None]
                + band_high * env_high[:, None]
            )
        else:
            duck_g = _db_to_linear(bgm_base_gain_db + float(duck_db))
            env_gain = base_g * (1.0 - speech_env) + duck_g * speech_env
            bgm_bus = bgm_st.astype(np.float64) * env_gain[:, None]

        if norm_pockets:
            pocket_env = _build_silence_pocket_envelope(total_n, sample_rate, norm_pockets)
            bgm_bus *= pocket_env[:, None]

        mix += bgm_bus
        bgm_mixed = True

    room_tone_mixed = False
    room_tone_raw_rms_dbfs: float | None = None
    room_tone_calibrated_rms_dbfs: float | None = None
    if room_tone_wav is not None and Path(room_tone_wav).is_file():
        rt_raw, _ = _load_audio_any(room_tone_wav, target_sr=sample_rate)
        rt_st = _to_stereo(rt_raw).astype(np.float64)
        if len(rt_st) < total_n:
            reps = math.ceil(total_n / max(1, len(rt_st)))
            rt_st = np.tile(rt_st, (reps, 1))[:total_n]
        else:
            rt_st = rt_st[:total_n]

        raw_rt_rms = _rms_linear(rt_st)
        room_tone_raw_rms_dbfs = round(_linear_to_db(raw_rt_rms), 2)
        if room_tone_target_dbfs is not None and raw_rt_rms > 1e-9:
            target_rt_rms = _db_to_linear(float(room_tone_target_dbfs))
            rt_st = np.clip(rt_st * (target_rt_rms / raw_rt_rms), -0.9999, 0.9999)
        room_tone_calibrated_rms_dbfs = round(_linear_to_db(_rms_linear(rt_st)), 2)

        mix += rt_st * _db_to_linear(room_tone_gain_db)
        room_tone_mixed = True

    foley_count = 0
    foley_ducked_count = 0
    if foley_tracks:
        f_gain = _db_to_linear(foley_gain_db)
        for item in foley_tracks:
            foley_duck_db = 0.0
            if isinstance(item, Mapping):
                fpath = Path(item["path"])
                offset_sec = float(item.get("start_sec", 0.0))
                item_gain = _db_to_linear(float(item.get("gain_db", foley_gain_db)))
                raw_duck = item.get("duck_under_dialogue_db")
                if raw_duck is not None:
                    val_duck = float(raw_duck)
                    foley_duck_db = -abs(val_duck) if val_duck != 0.0 else 0.0
                elif bool(item.get("duck_under_dialogue", False)):
                    foley_duck_db = -5.0
            else:
                fpath = Path(item[0])
                offset_sec = float(item[1])
                item_gain = _db_to_linear(float(item[2])) if len(item) >= 3 else f_gain
            if not fpath.is_file():
                continue
            f_raw, _ = _load_audio_any(fpath, target_sr=sample_rate)
            f_st = _to_stereo(f_raw)
            s_idx = max(0, int(round(offset_sec * sample_rate)))
            if s_idx >= total_n:
                continue
            take = min(len(f_st), total_n - s_idx)
            if foley_duck_db < 0.0:
                sp_seg = _get_speech_env()[s_idx : s_idx + take].astype(np.float64)
                duck_lin = _db_to_linear(foley_duck_db)
                f_env = item_gain * ((1.0 - sp_seg) + duck_lin * sp_seg)
                mix[s_idx : s_idx + take] += f_st[:take].astype(np.float64) * f_env[:, None]
                foley_ducked_count += 1
            else:
                mix[s_idx : s_idx + take] += f_st[:take].astype(np.float64) * item_gain
            foley_count += 1

    # Convergent ITU-R BS.1770-4 loudness + 4x-oversampled intersample true-peak limiting
    # Leave 0.65 dB pre-AAC headroom (-2.15 dBTP PCM for -1.5 dBTP spec) so lossy AAC muxing stays <= -1.50 dBTP!
    meter = pyln.Meter(sample_rate)
    aac_safe_limit_dbtp = float(max_true_peak_dbtp) - 0.55
    tp_ceiling = _db_to_linear(float(max_true_peak_dbtp) - 0.65)
    hold_win = max(16, int(0.012 * sample_rate))
    smooth_win = np.hanning(max(8, int(0.006 * sample_rate)))
    smooth_win /= max(float(np.sum(smooth_win)), 1e-6)

    norm = mix.astype(np.float64, copy=True)
    for _ in range(6):
        cur_lufs = float(meter.integrated_loudness(norm))
        if math.isfinite(cur_lufs) and abs(cur_lufs - float(target_lufs)) > 0.05:
            norm *= _db_to_linear(float(target_lufs) - cur_lufs)

        p4_per_sample = _oversample4x_peak_per_sample(norm)
        tp_now = _linear_to_db(max(float(np.max(np.abs(norm))), float(np.max(p4_per_sample))))
        lufs_now = float(meter.integrated_loudness(norm))
        if tp_now <= aac_safe_limit_dbtp and (
            not math.isfinite(lufs_now) or abs(lufs_now - float(target_lufs)) <= 0.15
        ):
            break

        if tp_now > aac_safe_limit_dbtp:
            peak_hold = scipy_ndimage.maximum_filter1d(p4_per_sample.astype(np.float64), size=hold_win)
            g_raw = np.minimum(1.0, tp_ceiling / np.maximum(peak_hold, 1e-9))
            g_smooth = np.minimum(g_raw, np.convolve(g_raw, smooth_win, mode="same"))
            norm *= g_smooth[:, None]

    # Final warning-free pyloudnorm polish within AAC-safe true-peak headroom
    lufs_pre = float(meter.integrated_loudness(norm))
    tp_pre = _true_peak_dbtp(norm)
    if math.isfinite(lufs_pre) and abs(lufs_pre - float(target_lufs)) > 0.05:
        max_up_db = max(0.0, aac_safe_limit_dbtp - tp_pre)
        step_db = float(target_lufs) - lufs_pre
        desired_lufs = lufs_pre + (min(step_db, max_up_db) if step_db > 0 else step_db)
        if abs(desired_lufs - lufs_pre) > 0.02 and tp_pre + (desired_lufs - lufs_pre) < 0.0:
            norm = pyln.normalize.loudness(norm, lufs_pre, desired_lufs)

    limited = norm
    final_lufs = float(meter.integrated_loudness(limited))
    final_tp = _true_peak_dbtp(limited)
    out_path = _write_wav(out_wav, limited.astype(np.float32), sample_rate)

    return {
        "out_wav": str(out_path),
        "sample_rate": int(sample_rate),
        "channels": 2,
        "duration_sec": round(total_n / float(sample_rate), 4),
        "integrated_lufs": round(final_lufs, 3) if math.isfinite(final_lufs) else None,
        "true_peak_dbtp": round(final_tp, 3),
        "target_lufs": float(target_lufs),
        "max_true_peak_dbtp": float(max_true_peak_dbtp),
        "bgm_mixed": bgm_mixed,
        "bgm_looped": bgm_looped,
        "spectral_ducking": bool(spectral_ducking),
        "foley_count": foley_count,
        "foley_ducked_count": foley_ducked_count,
        "room_tone_mixed": room_tone_mixed,
        "room_tone_raw_rms_dbfs": room_tone_raw_rms_dbfs,
        "room_tone_calibrated_rms_dbfs": room_tone_calibrated_rms_dbfs,
        "silence_pockets_applied": len(norm_pockets),
        "silence_pockets": norm_pockets,
    }


# ---------------------------------------------------------------------------
# Wave 5 Lever 3 — Real Living Foley Bus (External Library / MMAudio + Physical DSP Fallback)
# ---------------------------------------------------------------------------

FOLEY_CUE_ARCHETYPES: dict[str, dict[str, Any]] = {
    "wine_splash": {
        "default_duration_sec": 1.4,
        "default_gain_db": -6.0,
        "keywords": ("wine", "splash", "throw", "spill", "pour", "champagne", "liquid", "drench"),
    },
    "glass_slam": {
        "default_duration_sec": 1.1,
        "default_gain_db": -7.0,
        "keywords": ("slam", "glass", "crystal", "goblet", "smash", "set down", "clink"),
    },
    "crowd_gasp_hush": {
        "default_duration_sec": 1.8,
        "default_gain_db": -10.0,
        "keywords": ("gasp", "hush", "crowd", "guests", "murmur", "shock", "freeze", "stare"),
    },
    "footsteps_wood": {
        "default_duration_sec": 2.2,
        "default_gain_db": -11.0,
        "keywords": ("walk", "step", "stride", "footstep", "enter", "approach", "march", "leave"),
    },
    "cloth_coat_drape": {
        "default_duration_sec": 1.6,
        "default_gain_db": -9.0,
        "keywords": ("coat", "jacket", "drape", "shoulder", "wrap", "cloth", "suit", "fabric"),
    },
    "door_open": {
        "default_duration_sec": 1.5,
        "default_gain_db": -8.5,
        "keywords": ("door", "open", "slam door", "threshold", "hallway"),
    },
    "phone_tap": {
        "default_duration_sec": 0.7,
        "default_gain_db": -11.0,
        "keywords": ("phone", "screen", "tap", "notification", "wire transfer", "text", "ring"),
    },
    "rain_ambience": {
        "default_duration_sec": 4.0,
        "default_gain_db": -16.0,
        "keywords": ("rain", "storm", "downpour", "thunder", "wet window"),
    },
}


def _bp_filter(x: np.ndarray, sr: int, lo_hz: float, hi_hz: float, order: int = 3) -> np.ndarray:
    nyq = 0.5 * float(sr)
    lo = max(10.0 / nyq, min(0.95, lo_hz / nyq))
    hi = max(lo + 0.01, min(0.98, hi_hz / nyq))
    sos = scipy_signal.butter(order, [lo, hi], btype="bandpass", output="sos")
    return scipy_signal.sosfiltfilt(sos, x).astype(np.float64)


def synthesize_living_foley_cue(
    cue_kind: str,
    out_wav: Path | str,
    *,
    duration_sec: float | None = None,
    sample_rate: int = DEFAULT_SAMPLE_RATE,
    foley_library_dir: Path | str | None = None,
    seed: int = 42,
) -> dict[str, Any]:
    """Generate or fetch a stereo 48kHz living Foley WAV cue.

    - If `foley_library_dir` contains a matching real WAV (`{cue_kind}.wav` or `{cue_kind}_*.wav`),
      uses that external library / MMAudio asset first (`source='external_library'`).
    - Otherwise synthesizes a deterministic physical-modeled stereo cinema Foley WAV cleanly
      peak-normalized to -6 dBFS with click-free cosine fades (`source='physical_dsp'`).
    """
    kind = str(cue_kind or "cloth_coat_drape").strip().lower()
    spec = FOLEY_CUE_ARCHETYPES.get(kind, FOLEY_CUE_ARCHETYPES["cloth_coat_drape"])
    dur_s = max(0.25, float(duration_sec if duration_sec is not None else spec["default_duration_sec"]))
    sr = int(sample_rate)
    n = max(64, int(round(dur_s * sr)))
    out_p = Path(out_wav)
    out_p.parent.mkdir(parents=True, exist_ok=True)

    # 1. Prefer real external Foley / MMAudio library WAV when supplied
    if foley_library_dir is not None:
        lib_dir = Path(foley_library_dir)
        if lib_dir.is_dir():
            cands = [lib_dir / f"{kind}.wav"] + sorted(lib_dir.glob(f"{kind}_*.wav"))
            for c in cands:
                if c.is_file():
                    raw, _ = _load_audio_any(c, target_sr=sr)
                    st = _to_stereo(raw)[:n]
                    if len(st) < n:
                        pad = np.zeros((n - len(st), 2), dtype=np.float32)
                        st = np.vstack([st, pad])
                    _write_wav(out_p, st, sr)
                    return {
                        "path": str(out_p.resolve()),
                        "cue_kind": kind,
                        "source": "external_library",
                        "source_asset": str(c.resolve()),
                        "duration_sec": round(n / float(sr), 4),
                        "peak_dbfs": round(_linear_to_db(float(np.max(np.abs(st)))), 2),
                    }

    # 2. Deterministic physical-modeled stereo Foley DSP
    rng = np.random.default_rng(int(seed) + sum(ord(ch) for ch in kind))
    t = np.arange(n, dtype=np.float64) / float(sr)
    n_l = rng.standard_normal(n)
    n_r = rng.standard_normal(n)

    if kind == "wine_splash":
        # Glass-lip flick + wide liquid burst + sparkling droplet impacts
        burst_env = np.exp(-np.maximum(0.0, t - 0.06) * 5.2) * (t >= 0.04)
        mid_splash_l = _bp_filter(n_l, sr, 900.0, 6800.0) * burst_env
        mid_splash_r = _bp_filter(n_r, sr, 950.0, 7200.0) * burst_env
        low_whoosh = _bp_filter(n_l + 0.5 * n_r, sr, 240.0, 880.0) * np.exp(-np.maximum(0.0, t - 0.03) * 8.5)
        drops_l = np.zeros(n, dtype=np.float64)
        drops_r = np.zeros(n, dtype=np.float64)
        for d_i in range(14):
            dt = 0.14 + float(rng.uniform(0.0, max(0.15, dur_s - 0.25)))
            idx0 = int(dt * sr)
            dlen = min(int(0.028 * sr), n - idx0)
            if dlen > 8:
                tt = np.arange(dlen, dtype=np.float64) / float(sr)
                f0 = float(rng.uniform(1400.0, 4200.0))
                ping = np.sin(2.0 * np.pi * (f0 * tt + 800.0 * tt * tt)) * np.exp(-tt * 140.0)
                pan = float(rng.uniform(0.15, 0.85))
                drops_l[idx0 : idx0 + dlen] += ping * (1.0 - pan) * 0.45
                drops_r[idx0 : idx0 + dlen] += ping * pan * 0.45
        left = mid_splash_l + 0.45 * low_whoosh + drops_l
        right = mid_splash_r + 0.45 * low_whoosh + drops_r

    elif kind == "glass_slam":
        # Damped organic wood/table knock + soft muted glass/brass settle (zero harsh siren chime)
        thud = _bp_filter(n_l, sr, 60.0, 220.0) * np.exp(-t * 24.0) * 1.15
        knock = _bp_filter(n_r, sr, 320.0, 1400.0) * np.exp(-t * 38.0) * 0.65
        clink = _bp_filter(n_r, sr, 1800.0, 4200.0) * np.exp(-t * 48.0) * 0.22
        left = thud + knock * 0.85 + clink * 0.6
        right = thud * 0.92 + knock + clink * 0.75

    elif kind == "crowd_gasp_hush":
        # Stereo soft room-air settle & gentle organic breath swell
        gasp_env = np.exp(-0.5 * ((t - 0.36) / 0.22) ** 2) * 0.55 + 0.25 * np.exp(-np.maximum(0.0, t - 0.52) * 2.5)
        left = _bp_filter(n_l, sr, 240.0, 1450.0) * gasp_env
        right = _bp_filter(n_r, sr, 260.0, 1550.0) * gasp_env

    elif kind == "footsteps_wood":
        left = np.zeros(n, dtype=np.float64)
        right = np.zeros(n, dtype=np.float64)
        step_period = 0.54
        step_t = 0.14
        idx_s = 0
        while step_t < dur_s - 0.14:
            i0 = int(step_t * sr)
            slen = min(int(0.16 * sr), n - i0)
            if slen > 32:
                tt = np.arange(slen, dtype=np.float64) / float(sr)
                wood = _bp_filter(rng.standard_normal(slen), sr, 75.0, 360.0) * np.exp(-tt * 28.0)
                scuff = _bp_filter(rng.standard_normal(slen), sr, 900.0, 2600.0) * np.exp(-tt * 46.0) * 0.18
                step_sig = wood + scuff
                pan = 0.38 if (idx_s % 2 == 0) else 0.62
                left[i0 : i0 + slen] += step_sig * (1.0 - pan)
                right[i0 : i0 + slen] += step_sig * pan
            step_t += step_period
            idx_s += 1

    elif kind == "cloth_coat_drape":
        # Soft warm fabric rustle (low-passed organic wool movement)
        swell = (
            0.75 * np.exp(-0.5 * ((t - dur_s * 0.34) / max(0.10, dur_s * 0.18)) ** 2)
            + 0.90 * np.exp(-0.5 * ((t - dur_s * 0.66) / max(0.10, dur_s * 0.16)) ** 2)
        )
        left = _bp_filter(n_l, sr, 180.0, 1350.0) * swell
        right = _bp_filter(n_r, sr, 200.0, 1450.0) * swell

    elif kind == "door_open":
        # Organic physical door latch micro-click + soft wood movement + damped frame thump (ZERO FM sine warble!)
        latch = _bp_filter(n_l, sr, 1100.0, 3600.0) * np.exp(-np.maximum(0.0, t - 0.12) * 85.0) * (t >= 0.12) * 0.45
        wood_move_env = np.exp(-0.5 * ((t - dur_s * 0.38) / max(0.09, dur_s * 0.14)) ** 2)
        wood_move = _bp_filter(n_l + 0.6 * n_r, sr, 120.0, 620.0) * wood_move_env * 0.32
        thud_t = min(dur_s * 0.68, max(0.28, dur_s - 0.25))
        thud = _bp_filter(n_r, sr, 55.0, 175.0) * np.exp(-np.maximum(0.0, t - thud_t) * 24.0) * (t >= thud_t) * 1.15
        left = latch + wood_move + thud
        right = latch * 0.88 + wood_move * 0.96 + thud * 0.94

    elif kind == "phone_tap":
        # Dry organic tactile micro-click (pen / tablet / wood contact — ZERO pure sine notification ping!)
        tap1 = _bp_filter(n_l, sr, 750.0, 2800.0) * np.exp(-np.maximum(0.0, t - 0.08) * 120.0) * (t >= 0.08)
        body1 = _bp_filter(n_r, sr, 160.0, 520.0) * np.exp(-np.maximum(0.0, t - 0.08) * 55.0) * (t >= 0.08) * 0.45
        left = tap1 + body1
        right = tap1 * 0.92 + body1

    else:  # rain_ambience / organic room-air & exterior breeze (warm brown-shaped air, ZERO white-noise static hiss!)
        # 1/f-like warm brownian air filtered gently to 70-720 Hz with slow organic breathing envelope
        air_l = _bp_filter(np.cumsum(n_l) / max(1.0, math.sqrt(n)), sr, 70.0, 720.0)
        air_r = _bp_filter(np.cumsum(n_r) / max(1.0, math.sqrt(n)), sr, 75.0, 740.0)
        breath = 0.72 + 0.28 * np.sin(2.0 * np.pi * 0.23 * t + 0.4)
        left = air_l * breath
        right = air_r * breath

    stereo = np.stack([left, right], axis=1)
    # Click-free generous raised-cosine head/tail fades (prevents cut-boundary background jumps!)
    min_fade_s = 0.45 if kind not in ("glass_slam", "phone_tap", "door_open", "footsteps_wood", "wine_splash") else 0.045
    fade_n = min(n // 3, max(16, int(min_fade_s * sr)))
    if fade_n > 1:
        r_in = 0.5 * (1.0 - np.cos(np.pi * np.linspace(0.0, 1.0, fade_n)))
        r_out = 0.5 * (1.0 + np.cos(np.pi * np.linspace(0.0, 1.0, fade_n)))
        stereo[:fade_n] *= r_in[:, None]
        stereo[-fade_n:] *= r_out[:, None]

    # Calibrated cinema peak normalization: transient Foley at -6.5 dBFS (predictable under foley_gain_db), soft air beds at -14 dBFS
    target_peak_db = -14.0 if kind not in ("glass_slam", "phone_tap", "door_open", "footsteps_wood", "wine_splash", "cloth_coat_drape") else -6.5
    peak = float(np.max(np.abs(stereo)))
    if peak > 1e-9:
        stereo = stereo * (_db_to_linear(target_peak_db) / peak)

    _write_wav(out_p, stereo.astype(np.float32), sr)
    return {
        "path": str(out_p.resolve()),
        "cue_kind": kind,
        "source": "physical_dsp",
        "duration_sec": round(n / float(sr), 4),
        "peak_dbfs": round(_linear_to_db(float(np.max(np.abs(stereo)))), 2),
    }


def build_living_foley_tracks_from_edl(
    edl: Any,
    contract: Any,
    out_dir: Path | str,
    *,
    cue_overrides: Mapping[str, list[dict[str, Any]]] | None = None,
    foley_library_dir: Path | str | None = None,
    sample_rate: int = DEFAULT_SAMPLE_RATE,
) -> list[dict[str, Any]]:
    """Wave 5 Lever 3 — Build time-aligned living Foley WAV tracks directly from EDL + ProductionContract."""
    from .production_contract import frames_to_seconds

    out_root = Path(out_dir)
    out_root.mkdir(parents=True, exist_ok=True)
    pic_track = edl.tracks.get("picture") if hasattr(edl, "tracks") else None
    if not pic_track or not pic_track.items:
        return []

    fps_num = int(getattr(edl, "fps_num", 24))
    fps_den = int(getattr(edl, "fps_den", 1))

    # Map shot_id -> text corpus from contract
    shot_text_map: dict[str, str] = {}
    if contract is not None:
        all_shots: list[Any] = []
        if hasattr(contract, "all_shots") and callable(contract.all_shots):
            all_shots = list(contract.all_shots())
        elif hasattr(contract, "shots") and contract.shots:
            all_shots = list(contract.shots)
        elif hasattr(contract, "scenes"):
            for sc in getattr(contract, "scenes", []) or []:
                all_shots.extend(getattr(sc, "shots", []) or [])
        for sh in all_shots:
            sid = str(getattr(sh, "shot_id", "") or "")
            if not sid:
                continue
            blob = " ".join(
                [
                    str(getattr(sh, "action", "") or ""),
                    str(getattr(sh, "visual_description", "") or ""),
                    str(getattr(sh, "sound_notes", "") or ""),
                    str(getattr(sh, "emotion", "") or ""),
                    " ".join(str(x) for x in (getattr(sh, "prop_ids", []) or [])),
                ]
            ).lower()
            shot_text_map[sid] = blob

    overrides = cue_overrides or {}
    tracks: list[dict[str, Any]] = []

    for idx, item in enumerate(pic_track.items):
        sid = str(item.shot_id)
        tl_start = frames_to_seconds(item.timeline_start_frame, fps_num, fps_den)
        tl_dur = frames_to_seconds(item.timeline_duration_frames, fps_num, fps_den)

        matched_cues: list[dict[str, Any]] = []
        if sid in overrides:
            for ov in overrides[sid]:
                matched_cues.append(dict(ov))
        else:
            blob = shot_text_map.get(sid, "") + " " + str(item.metadata.get("action") or "").lower()
            for cue_kind, spec in FOLEY_CUE_ARCHETYPES.items():
                if any(re.search(rf"\b{re.escape(kw)}", blob) for kw in spec["keywords"]):
                    matched_cues.append(
                        {
                            "cue_kind": cue_kind,
                            "offset_sec": min(0.25, tl_dur * 0.15),
                            "duration_sec": min(float(spec["default_duration_sec"]), max(0.35, tl_dur * 0.85)),
                            "gain_db": float(spec["default_gain_db"]),
                        }
                    )
                    if len(matched_cues) >= 2:
                        break

        for ci, cspec in enumerate(matched_cues):
            ck = str(cspec.get("cue_kind") or "cloth_coat_drape")
            wav_p = out_root / f"foley_{idx:03d}_{sid}_{ci}_{ck}.wav"
            synth = synthesize_living_foley_cue(
                ck,
                wav_p,
                duration_sec=cspec.get("duration_sec"),
                sample_rate=sample_rate,
                foley_library_dir=foley_library_dir,
                seed=100 + idx * 17 + ci,
            )
            tracks.append(
                {
                    "shot_id": sid,
                    "cue_kind": ck,
                    "path": synth["path"],
                    "start_sec": round(tl_start + float(cspec.get("offset_sec", 0.0)), 4),
                    "duration_sec": synth["duration_sec"],
                    "gain_db": float(cspec.get("gain_db", FOLEY_CUE_ARCHETYPES.get(ck, {}).get("default_gain_db", -9.0))),
                    "source": synth["source"],
                }
            )

    return tracks


# ---------------------------------------------------------------------------
# Wave 5 Lever 4 — BGM Loop-Fatigue Detector & Thematic Score Blueprint
# ---------------------------------------------------------------------------

def audit_bgm_loop_fatigue(
    bgm_wav_path: Path | str,
    *,
    max_loop_autocorr: float = 0.82,
    min_dynamic_range_db: float = 6.0,
    lag_range_sec: tuple[float, float] = (3.0, 9.0),
    strict: bool = False,
) -> dict[str, Any]:
    """Wave 5 Lever 4 — Detect repetitive 4-8s chord-loop fatigue and flat wall-to-wall dynamic arcs in BGM.

    Flags:
    - `BGM_REPETITIVE_LOOP_FATIGUE`: peak multi-band envelope autocorrelation in `[3.0s, 9.0s]` >= `max_loop_autocorr`.
    - `BGM_FLAT_DYNAMIC_ARC`: 1-second RMS dynamic range (`p95 - p15`) < `min_dynamic_range_db` dB.
    """
    p = Path(bgm_wav_path)
    if not p.is_file():
        raise FileNotFoundError(f"BGM WAV not found: {p}")

    sr = 16000
    raw, _ = _load_audio_any(p, target_sr=sr)
    mono = _to_mono(raw).astype(np.float64)
    dur_sec = len(mono) / float(sr)

    if dur_sec < 10.0:
        return {
            "status": "PASS",
            "ok": True,
            "bgm_path": str(p.resolve()),
            "duration_sec": round(dur_sec, 3),
            "peak_loop_autocorr": 0.0,
            "peak_loop_lag_sec": 0.0,
            "dynamic_range_db": 0.0,
            "issue_codes": [],
            "warnings": [],
            "recommendations": [],
            "note": "clip_too_short_for_loop_fatigue_audit",
        }

    # 1. Macro dynamic range over 1.0s frames (trim 0.8s edges to ignore fade-in/out)
    trim_n = int(0.8 * sr)
    core = mono[trim_n : len(mono) - trim_n] if len(mono) > 4 * sr else mono
    n_sec = max(1, len(core) // sr)
    db_1s: list[float] = []
    for s_i in range(n_sec):
        seg = core[s_i * sr : (s_i + 1) * sr]
        rms = float(np.sqrt(np.mean(seg * seg) + 1e-12))
        db_1s.append(_linear_to_db(rms))
    active_db = [d for d in db_1s if d > -65.0] or db_1s
    dyn_range_db = float(np.percentile(active_db, 95) - np.percentile(active_db, 15)) if len(active_db) >= 2 else 0.0

    # 2. Multi-band 100ms-hop energy features (10 Hz) to detect periodic 3-9s chord loops
    bands = [
        core,
        _bp_filter(core, sr, 40.0, 260.0),
        _bp_filter(core, sr, 260.0, 1600.0),
        _bp_filter(core, sr, 1600.0, 6200.0),
    ]
    hop = int(0.10 * sr)  # 10 Hz
    win = int(0.20 * sr)
    n_frames = max(0, (len(core) - win) // hop + 1)
    feats = np.zeros((n_frames, len(bands)), dtype=np.float64)
    for b_idx, b_sig in enumerate(bands):
        for f_i in range(n_frames):
            st = f_i * hop
            seg = b_sig[st : st + win]
            feats[f_i, b_idx] = math.log(float(np.sqrt(np.mean(seg * seg) + 1e-12)) + 1e-6)

    # Zero-mean per band; compute normalized autocorrelation across lags in lag_range_sec
    lag_lo = max(10, int(round(float(lag_range_sec[0]) * 10.0)))
    lag_hi = min(n_frames // 2, int(round(float(lag_range_sec[1]) * 10.0)))
    centered = feats - np.mean(feats, axis=0, keepdims=True)
    band_std = np.std(centered, axis=0)
    valid_bands = band_std > 0.03

    peak_corr = 0.0
    peak_lag_s = 0.0
    if lag_hi > lag_lo and np.any(valid_bands):
        c_sub = centered[:, valid_bands]
        for k in range(lag_lo, lag_hi + 1):
            a = c_sub[:-k]
            b = c_sub[k:]
            num = float(np.sum(a * b))
            den = float(np.sqrt(np.sum(a * a) * np.sum(b * b))) + 1e-12
            r = num / den
            if r > peak_corr:
                peak_corr = r
                peak_lag_s = k / 10.0

    issue_codes: list[str] = []
    warnings: list[str] = []
    recs: list[str] = []

    if peak_corr >= float(max_loop_autocorr):
        issue_codes.append("BGM_REPETITIVE_LOOP_FATIGUE")
        warnings.append(
            f"BGM_REPETITIVE_LOOP_FATIGUE: detected periodic {peak_lag_s:.1f}s loop repetition "
            f"(multi-band autocorr={peak_corr:.3f} >= {max_loop_autocorr:.2f})."
        )
        recs.append(
            "Replace repeating 4-8s chord loop with a multi-movement thematic score (ACE-Step-1.5 act cues + silence drop before climax)."
        )

    if dyn_range_db < float(min_dynamic_range_db):
        issue_codes.append("BGM_FLAT_DYNAMIC_ARC")
        warnings.append(
            f"BGM_FLAT_DYNAMIC_ARC: 1s RMS dynamic range is only {dyn_range_db:.1f} dB "
            f"(< {min_dynamic_range_db:.1f} dB minimum) — wall-to-wall uniform loudness causes ear fatigue."
        )
        recs.append("Sculpt clear act-level dynamics (ppp sparse motif -> mf tension -> silence drop -> fff climax -> pp resolution).")

    status = ("FAIL" if strict else "REVIEW_REQUIRED") if issue_codes else "PASS"
    return {
        "status": status,
        "ok": len(issue_codes) == 0,
        "bgm_path": str(p.resolve()),
        "duration_sec": round(dur_sec, 3),
        "peak_loop_autocorr": round(peak_corr, 4),
        "peak_loop_lag_sec": round(peak_lag_s, 2),
        "dynamic_range_db": round(dyn_range_db, 2),
        "issue_codes": issue_codes,
        "warnings": warnings,
        "recommendations": recs,
    }


def build_thematic_score_blueprint(
    contract: Any,
    edl: Any | None = None,
    *,
    silence_pockets: Sequence[tuple[float, float] | Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Wave 5 Lever 4 — Build a non-looping multi-act thematic score & ACE-Step-1.5 cue blueprint."""
    from .production_contract import frames_to_seconds

    fps_num = int(getattr(edl, "fps_num", 24)) if edl is not None else int(getattr(contract, "fps_num", 24))
    fps_den = int(getattr(edl, "fps_den", 1)) if edl is not None else int(getattr(contract, "fps_den", 1))
    total_dur = float(getattr(edl, "total_duration_sec", 0.0)) if edl is not None else float(
        getattr(contract, "target_duration_sec", 120.0)
    )

    scenes = list(getattr(contract, "scene_registry", None) or getattr(contract, "scenes", []) or [])
    all_contract_shots = list(getattr(contract, "shots", []) or [])
    shots_by_scene: dict[str, list[Any]] = {}
    for sh in all_contract_shots:
        shots_by_scene.setdefault(str(getattr(sh, "scene_id", "") or ""), []).append(sh)
    n_sc = max(1, len(scenes))

    # Resolve scene timeline windows from EDL when present, else proportionally from contract
    pic_items = list(edl.tracks["picture"].items) if (edl is not None and hasattr(edl, "tracks") and "picture" in edl.tracks) else []
    item_by_shot = {str(it.shot_id): it for it in pic_items}

    act_cues: list[dict[str, Any]] = []
    auto_pockets: list[dict[str, Any]] = []

    for idx, sc in enumerate(scenes):
        sc_id = str(getattr(sc, "scene_id", f"SC{idx + 1:02d}"))
        title = str(getattr(sc, "title", "") or sc_id)
        sc_shots = list(getattr(sc, "shots", None) or shots_by_scene.get(sc_id, []) or [])
        s_times = [
            frames_to_seconds(item_by_shot[str(sh.shot_id)].timeline_start_frame, fps_num, fps_den)
            for sh in sc_shots
            if str(sh.shot_id) in item_by_shot
        ]
        e_times = [
            frames_to_seconds(item_by_shot[str(sh.shot_id)].timeline_end_frame, fps_num, fps_den)
            for sh in sc_shots
            if str(sh.shot_id) in item_by_shot
        ]
        if s_times and e_times:
            start_s, end_s = min(s_times), max(e_times)
        else:
            start_s = round((idx / n_sc) * total_dur, 2)
            end_s = round(((idx + 1) / n_sc) * total_dur, 2)

        pos = idx / max(1, n_sc - 1) if n_sc > 1 else 0.5
        if pos <= 0.25:
            dyn, motif = "ppp", "quiet_motif_seed"
            inst = "sparse solo acoustic piano in high register with warm mahogany room air, NO drums, NO synth pad"
        elif pos <= 0.55:
            dyn, motif = "mf", "tension_ostinato_development"
            inst = "low solo cello pulse + muted viola harmonics evolving every 8 bars without repeating loops"
        elif pos <= 0.78:
            dyn, motif = "SILENCE_DROP_TO_FFF", "climax_fracture_and_drop"
            inst = "sudden orchestral drop into dead silence for the impact beat, then swelling dark low strings and brass"
            # Propose an intentional dramatic silence pocket at the climax transition
            pocket_s = round(start_s + min(1.5, max(0.0, (end_s - start_s) * 0.15)), 2)
            pocket_e = round(min(end_s, pocket_s + min(3.5, max(1.8, (end_s - start_s) * 0.28))), 2)
            if pocket_e > pocket_s + 0.5:
                auto_pockets.append(
                    {
                        "scene_id": sc_id,
                        "start_sec": pocket_s,
                        "end_sec": pocket_e,
                        "floor_db": -48.0,
                        "fade_out_sec": 0.30,
                        "fade_in_sec": 1.40,
                        "reason": f"Pre-climax dramatic silence vacuum in {sc_id} ({title})",
                    }
                )
        else:
            dyn, motif = "pp", "catharsis_reprise_resolution"
            inst = "stripped-back warm cello + solo piano reprise resolving in major-ninth stillness, gentle natural decay"

        act_cues.append(
            {
                "scene_id": sc_id,
                "title": title,
                "start_sec": round(start_s, 2),
                "end_sec": round(end_s, 2),
                "dynamic_level": dyn,
                "motif_stage": motif,
                "instrumentation": inst,
                "ace_step_prompt": (
                    f"Prestige Hollywood 35mm chamber drama score for '{title}', dynamic {dyn}, {inst}, "
                    "through-composed evolving harmonic arc, strictly NO repeating 4-bar chord loop, NO pop beat, NO vocals."
                ),
            }
        )

    # Guarantee 2-scene and 3-act short films (whose normalized indices 0.0/0.5/1.0 skip 0.55..0.78) still get 1 climax silence pocket
    if not auto_pockets and total_dur >= 12.0:
        climax_sc = scenes[min(len(scenes) - 1, max(0, len(scenes) - 1))] if scenes else None
        climax_sid = str(getattr(climax_sc, "scene_id", "SC_CLIMAX")) if climax_sc is not None else "SC_CLIMAX"
        climax_title = str(getattr(climax_sc, "title", climax_sid)) if climax_sc is not None else climax_sid
        pk_s = round(total_dur * 0.62, 2)
        pk_e = round(min(total_dur - 1.2, pk_s + min(3.0, max(1.6, total_dur * 0.08))), 2)
        if pk_e > pk_s + 0.5:
            auto_pockets.append(
                {
                    "scene_id": climax_sid,
                    "start_sec": pk_s,
                    "end_sec": pk_e,
                    "floor_db": -48.0,
                    "fade_out_sec": 0.30,
                    "fade_in_sec": 1.40,
                    "reason": f"Pre-climax dramatic silence vacuum in {climax_sid} ({climax_title})",
                }
            )

    final_pockets = _normalize_silence_pockets(silence_pockets) if silence_pockets else auto_pockets
    return {
        "schema_version": "1.0.0",
        "production_id": str(getattr(contract, "production_id", "")),
        "total_duration_sec": round(total_dur, 2),
        "dynamic_contour": [c["dynamic_level"] for c in act_cues],
        "anti_loop_rules": {
            "max_loop_autocorr": 0.82,
            "min_dynamic_range_db": 6.0,
            "require_through_composed_acts": True,
        },
        "act_cues": act_cues,
        "recommended_silence_pockets": final_pockets,
    }
