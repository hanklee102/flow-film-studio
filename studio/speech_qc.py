"""Offline Acoustic, Pitch (F0), 24-Band Voiceprint & Optional ASR Speech Quality Control."""

from __future__ import annotations

from pathlib import Path
import re
import subprocess
import threading
import unicodedata
from typing import Any

import numpy as np

from .postprod import _popen_kwargs, find_ffmpeg

_ASR_LOCK = threading.Lock()
_ASR_MODEL: Any = None
_ASR_LOAD_FAILED = False

_FILTERBANK_CACHE: dict[tuple[int, int, int], np.ndarray] = {}


def _strip_accents(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", text.replace("đ", "d").replace("Đ", "D"))
    return "".join(ch for ch in nfkd if not unicodedata.combining(ch))


def _normalize_gender_label(gender: str) -> str:
    g = str(gender or "").strip().lower()
    if g in ("male", "nam", "m", "man", "boy", "trai", "ông"):
        return "male"
    if g in ("female", "nữ", "nu", "f", "woman", "girl", "gái", "bà"):
        return "female"
    return ""


def _decode_pcm_16k_mono(clip_path: Path, ffmpeg_bin: str) -> tuple[np.ndarray, bool]:
    """Decode clip audio into mono 16 kHz float32 [-1, 1] PCM via headless FFmpeg."""
    if not clip_path.is_file():
        return np.zeros(0, dtype=np.float32), False

    cmd = [
        ffmpeg_bin,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(clip_path),
        "-vn",
        "-ac",
        "1",
        "-ar",
        "16000",
        "-f",
        "s16le",
        "-",
    ]
    kw = _popen_kwargs()
    kw["text"] = False
    try:
        proc = subprocess.run(cmd, timeout=45, check=False, **kw)
    except Exception:
        return np.zeros(0, dtype=np.float32), False

    raw = proc.stdout or b""
    usable = len(raw) - (len(raw) % 2)
    if proc.returncode != 0 or usable <= 0:
        return np.zeros(0, dtype=np.float32), False

    pcm = np.frombuffer(raw[:usable], dtype=np.int16).astype(np.float32) / 32768.0
    return pcm, True


def _slice_frames(pcm: np.ndarray, win_len: int, hop_len: int) -> np.ndarray:
    """Slice 1D PCM into overlapping 2D frames (pad short buffers cleanly)."""
    if len(pcm) == 0:
        return np.zeros((0, win_len), dtype=np.float32)
    if len(pcm) < win_len:
        padded = np.zeros(win_len, dtype=np.float32)
        padded[: len(pcm)] = pcm
        return padded[None, :]
    view = np.lib.stride_tricks.sliding_window_view(pcm, win_len)[::hop_len]
    return np.ascontiguousarray(view, dtype=np.float32)


def _compute_frame_features(
    pcm: np.ndarray,
    sr: int = 16000,
    win_sec: float = 0.025,
    hop_sec: float = 0.010,
) -> dict[str, Any]:
    """Compute 25ms frame RMS dBFS, vocal-band ratios [300..3400Hz], and spectral flatness."""
    win_len = max(64, int(round(win_sec * sr)))
    hop_len = max(32, int(round(hop_sec * sr)))
    frames = _slice_frames(pcm, win_len, hop_len)
    n_frames = len(frames)
    if n_frames == 0:
        empty = np.zeros(0, dtype=np.float32)
        return {
            "frames": frames,
            "frame_db": empty,
            "vocal_300": empty,
            "vocal_180": empty,
            "flatness": empty,
            "hop_sec": float(hop_len) / float(sr),
            "win_sec": float(win_len) / float(sr),
            "hop_len": hop_len,
            "win_len": win_len,
        }

    rms = np.sqrt(np.mean(frames * frames, axis=1) + 1e-12)
    frame_db = np.maximum(-96.0, 20.0 * np.log10(rms)).astype(np.float32)

    n_fft = 1024
    hann = np.hanning(win_len).astype(np.float32)
    centered = frames - np.mean(frames, axis=1, keepdims=True)
    spec = (np.abs(np.fft.rfft(centered * hann[None, :], n=n_fft, axis=1)) ** 2).astype(np.float32)
    freqs = np.fft.rfftfreq(n_fft, d=1.0 / float(sr))

    total_pow = np.sum(spec, axis=1) + 1e-12
    mask_300 = (freqs >= 300.0) & (freqs <= 3400.0)
    mask_180 = (freqs >= 180.0) & (freqs <= 3400.0)
    mask_voice_full = (freqs >= 100.0) & (freqs <= 4200.0)

    vocal_300 = (np.sum(spec[:, mask_300], axis=1) / total_pow).astype(np.float32)
    vocal_180 = (np.sum(spec[:, mask_180], axis=1) / total_pow).astype(np.float32)

    band_spec = np.maximum(spec[:, mask_voice_full], 1e-12)
    geom_mean = np.exp(np.mean(np.log(band_spec), axis=1))
    arith_mean = np.mean(band_spec, axis=1) + 1e-12
    flatness = (geom_mean / arith_mean).astype(np.float32)

    return {
        "frames": frames,
        "spec": spec,
        "frame_db": frame_db,
        "vocal_300": vocal_300,
        "vocal_180": vocal_180,
        "flatness": flatness,
        "hop_sec": float(hop_len) / float(sr),
        "win_sec": float(win_len) / float(sr),
        "hop_len": hop_len,
        "win_len": win_len,
    }


def _estimate_f0_yin(
    pcm: np.ndarray,
    active_indices: np.ndarray,
    sr: int = 16000,
    hop_len: int = 160,
    win_len: int = 400,
) -> float:
    """Estimate median fundamental frequency F0 (Hz) across active frames via YIN CMNDF."""
    if len(active_indices) == 0 or len(pcm) < 64:
        return 0.0

    ana_len = int(round(0.040 * sr))  # 40ms analysis window covers >= 3 cycles down to 75Hz
    min_lag = max(12, int(sr / 380.0))
    max_lag = min(ana_len // 2, int(sr / 75.0))
    cmp_w = ana_len - max_lag - 2
    if cmp_w < 64 or max_lag <= min_lag + 2:
        return 0.0

    # Pad PCM cleanly at boundaries
    pad_half = ana_len // 2
    padded = np.pad(pcm, (pad_half, pad_half), mode="constant")

    # Sample up to 100 active frames evenly across the utterance
    if len(active_indices) > 100:
        pick = np.linspace(0, len(active_indices) - 1, 100, dtype=int)
        sampled = active_indices[pick]
    else:
        sampled = active_indices

    n_fft = 2048
    f0_vals: list[float] = []

    for idx in sampled:
        center = int(idx) * hop_len + win_len // 2 + pad_half
        start = center - ana_len // 2
        seg = padded[start : start + ana_len].astype(np.float64)
        if len(seg) < ana_len:
            continue
        seg = seg - np.mean(seg)
        energy = float(np.dot(seg, seg))
        if energy < 1e-8:
            continue

        x1 = seg[:cmp_w]
        e1 = float(np.dot(x1, x1))
        cs = np.concatenate(([0.0], np.cumsum(seg * seg)))
        e2 = cs[cmp_w : cmp_w + max_lag + 2] - cs[: max_lag + 2]

        f_seg = np.fft.rfft(seg, n=n_fft)
        f_x1 = np.fft.rfft(x1, n=n_fft)
        r = np.fft.irfft(f_seg * np.conj(f_x1), n=n_fft)[: max_lag + 2]
        diff = np.maximum(0.0, e1 + e2 - 2.0 * r)

        cmndf = np.ones(max_lag + 2, dtype=np.float64)
        running = np.cumsum(diff[1 : max_lag + 2])
        taus = np.arange(1, max_lag + 2, dtype=np.float64)
        denom = np.maximum(running, 1e-12)
        cmndf[1 : max_lag + 2] = diff[1 : max_lag + 2] * taus / denom

        # Locate first strong periodicity dip below 0.25 (avoids octave halving on pure sines)
        best_tau = -1
        for tau in range(min_lag, max_lag):
            if cmndf[tau] < 0.25 and cmndf[tau] <= cmndf[tau - 1] and cmndf[tau] <= cmndf[tau + 1]:
                best_tau = tau
                break

        if best_tau < 0:
            cand = int(np.argmin(cmndf[min_lag:max_lag])) + min_lag
            if cmndf[cand] < 0.45:
                best_tau = cand

        if best_tau <= 0:
            continue

        # 3-point parabolic refinement
        if 1 <= best_tau < len(cmndf) - 1:
            y0, y1, y2 = cmndf[best_tau - 1], cmndf[best_tau], cmndf[best_tau + 1]
            denom_p = 2.0 * (y0 - 2.0 * y1 + y2)
            shift = (y0 - y2) / denom_p if abs(denom_p) > 1e-12 else 0.0
            shift = max(-0.5, min(0.5, shift))
            tau_ref = float(best_tau) + shift
        else:
            tau_ref = float(best_tau)

        if tau_ref > 1.0:
            f0 = float(sr) / tau_ref
            if 75.0 <= f0 <= 380.0:
                f0_vals.append(f0)

    if not f0_vals:
        return 0.0
    return float(np.median(np.array(f0_vals, dtype=np.float64)))


def _build_log_filterbank(sr: int = 16000, n_fft: int = 1024, n_bands: int = 24) -> np.ndarray:
    """Create 24 overlapping triangular log-frequency filterbanks spanning [120..4200 Hz]."""
    key = (sr, n_fft, n_bands)
    cached = _FILTERBANK_CACHE.get(key)
    if cached is not None:
        return cached

    edges = np.geomspace(120.0, 4200.0, n_bands + 2)
    freqs = np.fft.rfftfreq(n_fft, d=1.0 / float(sr))
    fb = np.zeros((n_bands, len(freqs)), dtype=np.float32)

    for b in range(n_bands):
        lo, mid, hi = float(edges[b]), float(edges[b + 1]), float(edges[b + 2])
        up = (freqs >= lo) & (freqs <= mid)
        dn = (freqs > mid) & (freqs <= hi)
        if mid > lo:
            fb[b, up] = (freqs[up] - lo) / (mid - lo)
        if hi > mid:
            fb[b, dn] = (hi - freqs[dn]) / (hi - mid)
        # Ensure narrow-spacing low bands still catch at least nearest FFT bin cleanly
        if float(np.sum(fb[b])) < 1e-6:
            nearest = int(np.argmin(np.abs(freqs - mid)))
            fb[b, nearest] = 1.0

    row_sums = np.maximum(np.sum(fb, axis=1, keepdims=True), 1e-6)
    fb = (fb / row_sums).astype(np.float32)
    _FILTERBANK_CACHE[key] = fb
    return fb


def extract_voiceprint(pcm: np.ndarray, sr: int = 16000) -> list[float]:
    """Compute an L2-normalized 24-band log-spectral envelope voiceprint over [120..4200 Hz]."""
    arr = np.asarray(pcm, dtype=np.float32).reshape(-1)
    if len(arr) < 64:
        return []

    feats = _compute_frame_features(arr, sr=sr)
    frame_db = feats["frame_db"]
    spec = feats["spec"]
    if len(frame_db) == 0 or float(np.max(frame_db)) <= -62.0:
        return []

    noise_floor = float(np.percentile(frame_db, 15))
    thresh = max(-42.0, min(noise_floor + 6.0, float(np.percentile(frame_db, 90)) - 3.0))
    active = frame_db > thresh
    if int(np.sum(active)) == 0:
        active = frame_db > -55.0
    if int(np.sum(active)) == 0:
        return []

    fb = _build_log_filterbank(sr=sr, n_fft=1024, n_bands=24)
    mean_spec = np.mean(spec[active], axis=0)
    band_e = fb @ mean_spec
    max_e = max(float(np.max(band_e)), 1e-12)
    log_env = np.log1p(120.0 * (band_e / max_e)).astype(np.float64)

    centered = log_env - float(np.mean(log_env))
    norm = float(np.linalg.norm(centered))
    if norm < 1e-6:
        norm = float(np.linalg.norm(log_env))
        if norm < 1e-9:
            return []
        vec = log_env / norm
    else:
        vec = centered / norm

    return [round(float(v), 6) for v in vec]


def _cosine_similarity(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 1.0
    va = np.asarray(a, dtype=np.float64)
    vb = np.asarray(b, dtype=np.float64)
    na = float(np.linalg.norm(va))
    nb = float(np.linalg.norm(vb))
    if na < 1e-9 or nb < 1e-9:
        return 1.0
    return float(np.clip(np.dot(va, vb) / (na * nb), -1.0, 1.0))


def _detect_sustained_stray_speech(
    frame_db: np.ndarray,
    vocal_300: np.ndarray,
    vocal_180: np.ndarray,
    hop_sec: float,
) -> tuple[bool, float]:
    """Detect >= 0.65s of loud vocal-band audio (> -24 dBFS) on an expected silent shot."""
    if len(frame_db) == 0:
        return False, 0.0

    # Catch human formants [300..3400Hz] plus clean female/harmonic fundamental bands >= 180Hz,
    # while ignoring <150Hz sub-bass/wind rumble.
    loud_vocal = (frame_db > -24.0) & ((vocal_300 >= 0.18) | (vocal_180 >= 0.45))
    total_vocal_sec = float(np.sum(loud_vocal)) * hop_sec
    if total_vocal_sec < 0.60:
        return False, total_vocal_sec

    # Bridge syllable micro-pauses up to 160ms; verify sustained burst >= 0.65s
    max_gap_hops = max(1, int(round(0.16 / max(hop_sec, 1e-3))))
    best_span_sec = 0.0
    run_active = 0
    gap = 0
    in_run = False

    for flag in loud_vocal:
        if flag:
            in_run = True
            run_active += 1
            gap = 0
            best_span_sec = max(best_span_sec, run_active * hop_sec)
        elif in_run:
            gap += 1
            if gap > max_gap_hops:
                in_run = False
                run_active = 0
                gap = 0

    return best_span_sec >= 0.65 or total_vocal_sec >= 0.65, total_vocal_sec


def _normalize_asr_language(language: str | None) -> str | None:
    """Normalize optional ASR language code (`None`/'auto' -> auto-detect, 'en-US' -> 'en', 'vi' -> 'vi')."""
    if language is None:
        return None
    raw = str(language).strip().lower()
    if not raw or raw in ("auto", "detect", "none"):
        return None
    if raw in ("english", "eng") or raw.startswith(("en-", "en_")):
        return "en"
    if raw in ("vietnamese", "vie", "tiếng việt", "tieng viet") or raw.startswith(("vi-", "vi_")):
        return "vi"
    base = re.split(r"[-_]", raw)[0].strip()
    return base or None


def _transcribe_faster_whisper(
    pcm: np.ndarray,
    language: str | None = None,
) -> tuple[str, bool]:
    """Lazily load faster_whisper base int8 model and transcribe 16kHz PCM (`language=None` auto-detects)."""
    global _ASR_MODEL, _ASR_LOAD_FAILED
    if _ASR_LOAD_FAILED:
        return "", False

    with _ASR_LOCK:
        if _ASR_MODEL is None and not _ASR_LOAD_FAILED:
            try:
                from faster_whisper import WhisperModel  # type: ignore

                _ASR_MODEL = WhisperModel(
                    "base",
                    device="cpu",
                    compute_type="int8",
                    local_files_only=False,
                )
            except Exception:
                _ASR_LOAD_FAILED = True
                return "", False

    model = _ASR_MODEL
    if model is None:
        return "", False

    norm_lang = _normalize_asr_language(language)
    try:
        try:
            segments, _info = model.transcribe(pcm, language=norm_lang, vad_filter=True)
        except Exception:
            segments, _info = model.transcribe(pcm, language=norm_lang, vad_filter=False)
        text = " ".join(str(getattr(seg, "text", "") or "").strip() for seg in segments).strip()
        return text, True
    except Exception:
        return "", False


def _token_recall(expected_text: str, transcript: str) -> float:
    """Compute normalized Vietnamese token recall between expected dialogue and ASR transcript."""
    clean_exp = re.sub(r"[^\w\s]", " ", unicodedata.normalize("NFC", expected_text.lower()), flags=re.UNICODE)
    clean_trn = re.sub(r"[^\w\s]", " ", unicodedata.normalize("NFC", transcript.lower()), flags=re.UNICODE)

    exp_tokens = [tok for tok in clean_exp.split() if tok]
    if not exp_tokens:
        return 1.0
    trn_tokens = [tok for tok in clean_trn.split() if tok]
    if not trn_tokens:
        return 0.0

    trn_set = set(trn_tokens)
    trn_ascii = {_strip_accents(t) for t in trn_tokens}

    score_sum = 0.0
    for tok in exp_tokens:
        if tok in trn_set:
            score_sum += 1.0
        elif len(tok) >= 3 and _strip_accents(tok) in trn_ascii:
            score_sum += 0.85

    return float(min(1.0, score_sum / float(len(exp_tokens))))


def evaluate_clip_speech_qc(
    clip_path: Path | str,
    expected_lines: list[dict[str, Any]] | None = None,
    *,
    expected_gender: str = "",
    speaker_name: str = "",
    character_voiceprints: dict[str, list[float]] | None = None,
    asr_mode: str = "acoustic",  # "acoustic" | "faster_whisper"
    language: str | None = None,
    strict_stray_speech: bool = False,
    is_mock: bool = False,
    ffmpeg_bin: str | None = None,
) -> dict[str, Any]:
    """Evaluate AI clip speech presence, gender F0 plausibility, speaker voiceprint, and optional ASR."""
    p = Path(clip_path)
    ff = ffmpeg_bin or find_ffmpeg()

    expected_text = " ".join(
        str(ln.get("text") or "").strip()
        for ln in (expected_lines or [])
        if isinstance(ln, dict) and str(ln.get("text") or "").strip()
    ).strip()
    is_spoken_shot = bool(expected_lines and expected_text)

    pcm, has_audio = _decode_pcm_16k_mono(p, ff)

    if not has_audio or len(pcm) == 0:
        if not is_spoken_shot:
            return {
                "passed": True,
                "qa_score": 98.0,
                "reason": "ok_silent",
                "stray_speech": False,
                "voiced_sec": 0.0,
                "rms_dbfs": -96.0,
                "f0_hz": 0.0,
                "voice_sim": 1.0,
                "transcript": "",
                "text_recall": 1.0,
                "speech_span": [0.0, 0.0],
                "voiceprint": [],
            }
        return {
            "passed": False,
            "qa_score": 0.0,
            "reason": "no_speech",
            "stray_speech": False,
            "voiced_sec": 0.0,
            "rms_dbfs": -96.0,
            "f0_hz": 0.0,
            "voice_sim": 1.0,
            "transcript": "",
            "text_recall": 0.0,
            "speech_span": [0.0, 0.0],
            "voiceprint": [],
        }

    feats = _compute_frame_features(pcm, sr=16000)
    frame_db = feats["frame_db"]
    vocal_300 = feats["vocal_300"]
    vocal_180 = feats["vocal_180"]
    flatness = feats["flatness"]
    hop_sec = float(feats["hop_sec"])
    win_sec = float(feats["win_sec"])

    overall_rms = float(np.sqrt(np.mean(pcm * pcm) + 1e-12))
    overall_db = max(-96.0, 20.0 * float(np.log10(overall_rms)))

    # 1) Silent / Reaction / Establishing shot: detect stray loud speech
    if not is_spoken_shot:
        stray, stray_sec = _detect_sustained_stray_speech(frame_db, vocal_300, vocal_180, hop_sec)
        top_mask = frame_db > -36.0
        voiced_sec = float(np.sum(top_mask)) * hop_sec
        active_db = float(np.percentile(frame_db, 90)) if len(frame_db) > 0 else overall_db
        stray_blocked = bool(stray and strict_stray_speech)
        return {
            "passed": not stray_blocked,
            "qa_score": 35.0 if stray_blocked else (82.0 if stray else 98.0),
            "reason": "stray_speech" if stray else "ok_silent",
            "stray_speech": bool(stray),
            "voiced_sec": round(stray_sec if stray else voiced_sec, 2),
            "rms_dbfs": round(active_db, 1),
            "f0_hz": 0.0,
            "voice_sim": 1.0,
            "transcript": "",
            "text_recall": 1.0,
            "speech_span": [0.0, 0.0],
            "voiceprint": [],
        }

    # 2) Spoken dialogue shot: speech presence + active RMS
    noise_floor = float(np.percentile(frame_db, 15))
    p90_db = float(np.percentile(frame_db, 90))
    p95_db = float(np.percentile(frame_db, 95))

    if (p90_db - noise_floor) < 4.5 and noise_floor > -38.0:
        # Constant-level clip (no silent room gap): require tonal/vocal shape vs flat white static
        active_mask = (frame_db > -40.0) & (flatness < 0.55)
    else:
        thresh_db = max(-40.0, min(noise_floor + 8.0, p95_db - 4.0))
        active_mask = frame_db > thresh_db

    active_indices = np.flatnonzero(active_mask)
    voiced_sec = float(len(active_indices)) * hop_sec
    if len(active_indices) > 0:
        active_rms_db = float(np.percentile(frame_db[active_indices], 75))
        sp_start = float(active_indices[0]) * hop_sec
        sp_end = float(active_indices[-1]) * hop_sec + win_sec
    else:
        active_rms_db = overall_db
        sp_start, sp_end = 0.0, 0.0

    max_ref_db = max(overall_db, active_rms_db)
    if max_ref_db < -45.0 or voiced_sec < 0.35:
        score = 0.0 if max_ref_db < -60.0 else min(24.0, max(2.0, voiced_sec * 45.0))
        return {
            "passed": False,
            "qa_score": round(score, 1),
            "reason": "no_speech",
            "stray_speech": False,
            "voiced_sec": round(voiced_sec, 2),
            "rms_dbfs": round(active_rms_db, 1),
            "f0_hz": 0.0,
            "voice_sim": 1.0,
            "transcript": "",
            "text_recall": 0.0,
            "speech_span": [round(sp_start, 2), round(sp_end, 2)],
            "voiceprint": [],
        }

    # 3) Fundamental Pitch (F0) & Gender Plausibility
    f0_hz = _estimate_f0_yin(
        pcm,
        active_indices,
        sr=16000,
        hop_len=int(feats["hop_len"]),
        win_len=int(feats["win_len"]),
    )
    norm_gender = _normalize_gender_label(expected_gender)

    # 4) 24-Dim Spectral Envelope Voiceprint & Speaker Similarity
    voiceprint = extract_voiceprint(pcm, sr=16000)
    voice_sim = 1.0
    has_ref_vp = False
    if speaker_name and isinstance(character_voiceprints, dict):
        spk_key = speaker_name.strip()
        ref_vp = character_voiceprints.get(spk_key)
        if not ref_vp:
            for k, v in character_voiceprints.items():
                if str(k).strip().lower() == spk_key.lower() and v:
                    ref_vp = v
                    break
        if isinstance(ref_vp, list) and len(ref_vp) == len(voiceprint) and len(voiceprint) > 0:
            has_ref_vp = True
            voice_sim = _cosine_similarity(voiceprint, [float(x) for x in ref_vp])

    # 5) Check Gender Mismatch -> Voice Drift -> Optional ASR
    if not is_mock and norm_gender in ("male", "female") and f0_hz > 0.0:
        bad_male = norm_gender == "male" and f0_hz > 215.0
        bad_female = norm_gender == "female" and 0.0 < f0_hz < 130.0
        if bad_male or bad_female:
            return {
                "passed": False,
                "qa_score": 36.0,
                "reason": "gender_pitch_mismatch",
                "stray_speech": False,
                "voiced_sec": round(voiced_sec, 2),
                "rms_dbfs": round(active_rms_db, 1),
                "f0_hz": round(f0_hz, 1),
                "voice_sim": round(voice_sim, 3),
                "transcript": "",
                "text_recall": 1.0,
                "speech_span": [round(sp_start, 2), round(sp_end, 2)],
                "voiceprint": voiceprint,
            }

    if not is_mock and has_ref_vp and voice_sim < 0.65:
        drift_score = min(48.0, max(12.0, 20.0 + voice_sim * 40.0))
        return {
            "passed": False,
            "qa_score": round(drift_score, 1),
            "reason": "voice_drift",
            "stray_speech": False,
            "voiced_sec": round(voiced_sec, 2),
            "rms_dbfs": round(active_rms_db, 1),
            "f0_hz": round(f0_hz, 1),
            "voice_sim": round(voice_sim, 3),
            "transcript": "",
            "text_recall": 1.0,
            "speech_span": [round(sp_start, 2), round(sp_end, 2)],
            "voiceprint": voiceprint,
        }

    transcript = ""
    text_recall = 1.0
    if str(asr_mode or "acoustic").strip().lower() == "faster_whisper" and not is_mock:
        tr_text, asr_ok = _transcribe_faster_whisper(pcm, language=language)
        if asr_ok:
            transcript = tr_text
            text_recall = _token_recall(expected_text, transcript)
            if not transcript.strip() or text_recall < 0.40:
                wrong_score = min(45.0, max(10.0, 15.0 + text_recall * 55.0))
                return {
                    "passed": False,
                    "qa_score": round(wrong_score, 1),
                    "reason": "wrong_text",
                    "stray_speech": False,
                    "voiced_sec": round(voiced_sec, 2),
                    "rms_dbfs": round(active_rms_db, 1),
                    "f0_hz": round(f0_hz, 1),
                    "voice_sim": round(voice_sim, 3),
                    "transcript": transcript,
                    "text_recall": round(text_recall, 3),
                    "speech_span": [round(sp_start, 2), round(sp_end, 2)],
                    "voiceprint": voiceprint,
                }

    # Passed! Compute composite broadcast QA score (70..99)
    dur_pts = min(1.0, voiced_sec / 1.5) * 10.0
    loud_pts = 8.0 if -32.0 <= active_rms_db <= -8.0 else 4.0
    pitch_pts = 6.0 if f0_hz > 0.0 else 2.0
    vp_pts = min(5.0, max(0.0, voice_sim * 5.0))
    asr_pts = min(5.0, text_recall * 5.0)
    qa_score = min(99.0, 64.0 + dur_pts + loud_pts + pitch_pts + vp_pts + asr_pts)

    return {
        "passed": True,
        "qa_score": round(qa_score, 1),
        "reason": "ok",
        "stray_speech": False,
        "voiced_sec": round(voiced_sec, 2),
        "rms_dbfs": round(active_rms_db, 1),
        "f0_hz": round(f0_hz, 1),
        "voice_sim": round(voice_sim, 3),
        "transcript": transcript,
        "text_recall": round(text_recall, 3),
        "speech_span": [round(sp_start, 2), round(sp_end, 2)],
        "voiceprint": voiceprint,
    }
