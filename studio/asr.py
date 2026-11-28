"""Offline Speech Recognition & Voice Activity Detection using sherpa-onnx & Fallbacks."""

from __future__ import annotations

import hashlib
import logging
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import tarfile
import threading
from typing import Any, Callable
import urllib.error
import urllib.request

import numpy as np

from .config import ASR_MODELS_DIR, DATA_DIR
from .postprod import _popen_kwargs, find_ffmpeg

logger = logging.getLogger("studio.asr")

SILERO_VAD_URL = "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/silero_vad.onnx"
SILERO_VAD_FILENAME = "silero_vad.onnx"
SILERO_VAD_SHA256 = "6b40bd7090b83e601569c73efb228aa45e05d2146f251c6df29841f2249e08fc"

MODELS: dict[str, dict[str, Any]] = {
    "zipformer": {
        "url": "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-zipformer-vi-int8-2025-04-20.tar.bz2",
        "archive": "sherpa-onnx-zipformer-vi-int8-2025-04-20.tar.bz2",
        "dir_name": "sherpa-onnx-zipformer-vi-int8-2025-04-20",
        "type": "transducer",
        "files": {
            "encoder": "encoder-epoch-99-avg-1.int8.onnx",
            "decoder": "decoder-epoch-99-avg-1.onnx",
            "joiner": "joiner-epoch-99-avg-1.int8.onnx",
            "tokens": "tokens.txt",
        },
    },
    "whisper-tiny": {
        "url": "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-whisper-tiny.tar.bz2",
        "archive": "sherpa-onnx-whisper-tiny.tar.bz2",
        "dir_name": "sherpa-onnx-whisper-tiny",
        "type": "whisper",
        "files": {
            "encoder": "tiny-encoder.int8.onnx",
            "decoder": "tiny-decoder.int8.onnx",
            "tokens": "tiny-tokens.txt",
        },
    },
    "whisper-base": {
        "url": "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-whisper-base.tar.bz2",
        "archive": "sherpa-onnx-whisper-base.tar.bz2",
        "dir_name": "sherpa-onnx-whisper-base",
        "type": "whisper",
        "files": {
            "encoder": "base-encoder.int8.onnx",
            "decoder": "base-decoder.int8.onnx",
            "tokens": "base-tokens.txt",
        },
    },
    "whisper-small": {
        "url": "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-whisper-small.tar.bz2",
        "archive": "sherpa-onnx-whisper-small.tar.bz2",
        "dir_name": "sherpa-onnx-whisper-small",
        "type": "whisper",
        "files": {
            "encoder": "small-encoder.int8.onnx",
            "decoder": "small-decoder.int8.onnx",
            "tokens": "small-tokens.txt",
        },
    },
    "vad": {
        "url": SILERO_VAD_URL,
        "filename": SILERO_VAD_FILENAME,
    },
}

_MODEL_LOCK = threading.Lock()
_CACHED_RECOGNIZERS: dict[str, Any] = {}


def _get_sherpa_onnx() -> Any:
    try:
        import sherpa_onnx
        return sherpa_onnx
    except ImportError:
        return None


def vad_path() -> Path:
    """Return the expected path of the Silero VAD model file."""
    return ASR_MODELS_DIR / SILERO_VAD_FILENAME


def model_dir(key: str) -> Path:
    """Return the expected model directory for a model key."""
    if key not in MODELS:
        raise KeyError(f"Unknown model key '{key}', available: {list(MODELS.keys())}")
    if key == "vad":
        return ASR_MODELS_DIR
    return ASR_MODELS_DIR / MODELS[key]["dir_name"]


def _download_file(
    url: str,
    dest: Path,
    expected_sha256: str | None = None,
    progress: Callable[[int, int], None] | None = None,
    cancel: Callable[[], bool] | None = None,
) -> Path:
    """Download a remote file atomically with progress and optional SHA256 check."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = dest.with_suffix(dest.suffix + ".downloading")

    req = urllib.request.Request(
        url,
        headers={"User-Agent": "FlowFilmStudio-ASR/1.0"},
    )

    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            total_size = int(resp.headers.get("Content-Length") or 0)
            downloaded = 0
            hasher = hashlib.sha256() if expected_sha256 else None

            with open(tmp_path, "wb") as f:
                while True:
                    if cancel and cancel():
                        raise InterruptedError("Download cancelled by caller")
                    chunk = resp.read(65536)
                    if not chunk:
                        break
                    f.write(chunk)
                    if hasher:
                        hasher.update(chunk)
                    downloaded += len(chunk)
                    if progress and total_size > 0:
                        progress(downloaded, total_size)

            if expected_sha256 and hasher:
                actual_sha = hasher.hexdigest().lower()
                if actual_sha != expected_sha256.lower():
                    if tmp_path.exists():
                        tmp_path.unlink()
                    raise ValueError(
                        f"SHA256 mismatch for {dest.name}: got {actual_sha}, expected {expected_sha256}"
                    )

            if tmp_path.exists():
                tmp_path.replace(dest)
    except Exception:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
        raise

    return dest


def ensure_vad(
    progress: Callable[[int, int], None] | None = None,
    cancel: Callable[[], bool] | None = None,
) -> Path:
    """Ensure Silero VAD ONNX model is available locally. Download if missing."""
    target = vad_path()
    if target.is_file() and target.stat().st_size > 10000:
        return target

    with _MODEL_LOCK:
        if target.is_file() and target.stat().st_size > 10000:
            return target
        logger.info("Downloading Silero VAD from %s", SILERO_VAD_URL)
        return _download_file(
            SILERO_VAD_URL,
            target,
            expected_sha256=None,
            progress=progress,
            cancel=cancel,
        )


def ensure_model(
    key: str = "zipformer",
    progress: Callable[[int, int], None] | None = None,
    cancel: Callable[[], bool] | None = None,
) -> dict[str, Path]:
    """Ensure ASR model files for key are downloaded and extracted. Return file paths dict."""
    if key == "vad":
        vp = ensure_vad(progress=progress, cancel=cancel)
        return {"vad": vp}

    if key not in MODELS:
        raise KeyError(f"Unknown ASR model key '{key}', available: {list(MODELS.keys())}")

    info = MODELS[key]
    out_dir = model_dir(key)
    file_map: dict[str, Path] = {
        name: out_dir / rel for name, rel in info["files"].items()
    }

    # If all files exist, return immediately
    if all(p.is_file() for p in file_map.values()):
        return file_map

    with _MODEL_LOCK:
        if all(p.is_file() for p in file_map.values()):
            return file_map

        archive_path = ASR_MODELS_DIR / info["archive"]
        logger.info("Downloading ASR model archive '%s'...", info["archive"])
        _download_file(
            info["url"],
            archive_path,
            progress=progress,
            cancel=cancel,
        )

        logger.info("Extracting %s into %s...", archive_path.name, ASR_MODELS_DIR)
        with tarfile.open(archive_path, "r:*") as tar:
            tar.extractall(path=ASR_MODELS_DIR)

        if archive_path.is_file():
            try:
                archive_path.unlink()
            except OSError:
                pass

        for name, p in file_map.items():
            if not p.is_file():
                raise FileNotFoundError(f"Extracted model missing required file: {p}")

        return file_map


def status() -> dict[str, Any]:
    """Return local ASR and VAD status, model availability, and runtime readiness."""
    so = _get_sherpa_onnx()
    vad_ok = vad_path().is_file() and vad_path().stat().st_size > 10000

    models_info: dict[str, dict[str, Any]] = {}
    for key, spec in MODELS.items():
        if key == "vad":
            continue
        mdir = model_dir(key)
        all_present = (
            mdir.is_dir()
            and all((mdir / rel).is_file() for rel in spec["files"].values())
        )
        models_info[key] = {
            "type": spec["type"],
            "ready": bool(all_present),
            "dir": str(mdir),
        }

    return {
        "sherpa_onnx_installed": bool(so is not None),
        "sherpa_onnx_version": getattr(so, "__version__", None) if so else None,
        "vad_ready": bool(vad_ok),
        "vad_path": str(vad_path()) if vad_ok else None,
        "models": models_info,
        "ready": bool(so is not None and (vad_ok or any(m["ready"] for m in models_info.values()))),
    }


def load_audio(path: str | Path, exe: str = "ffmpeg") -> tuple[np.ndarray, int]:
    """Load audio from any media/video file into mono 16 kHz float32 [-1.0, 1.0] PCM array."""
    p = Path(path).resolve()
    if not p.is_file() or p.stat().st_size == 0:
        return np.zeros(0, dtype=np.float32), 16000

    ffmpeg_bin = find_ffmpeg() if exe == "ffmpeg" else exe
    cmd = [
        ffmpeg_bin,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(p),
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
        proc = subprocess.run(cmd, timeout=60, check=False, **kw)
        raw = proc.stdout or b""
        usable = len(raw) - (len(raw) % 2)
        if proc.returncode == 0 and usable > 0:
            pcm = np.frombuffer(raw[:usable], dtype=np.int16).astype(np.float32) / 32768.0
            return pcm, 16000
    except Exception as e:
        logger.debug("FFmpeg audio decode failed on %s: %s", p, e)

    # Fallback to soundfile if available
    try:
        import soundfile as sf
        data, sr = sf.read(str(p), dtype="float32", always_2d=True)
        mono = data[:, 0]
        if sr != 16000:
            # Simple linear resample if scipy is not installed
            num_samples = int(round(len(mono) * 16000 / sr))
            indices = np.linspace(0, len(mono) - 1, num_samples)
            mono = np.interp(indices, np.arange(len(mono)), mono).astype(np.float32)
        return mono, 16000
    except Exception:
        pass

    return np.zeros(0, dtype=np.float32), 16000


def _energy_vad_fallback(
    x: np.ndarray,
    sr: int = 16000,
    max_speech: float = 8.0,
    min_silence: float = 0.25,
) -> list[dict[str, Any]]:
    """Heuristic energy/RMS-based voice activity detection fallback when ONNX model is absent."""
    if len(x) == 0:
        return []

    win_samples = int(0.025 * sr)  # 25ms
    hop_samples = int(0.010 * sr)  # 10ms
    hop_sec = hop_samples / sr

    # Compute short-time RMS
    if len(x) < win_samples:
        rms = np.array([float(np.sqrt(np.mean(x * x) + 1e-12))], dtype=np.float32)
    else:
        frames = np.lib.stride_tricks.sliding_window_view(x, win_samples)[::hop_samples]
        rms = np.sqrt(np.mean(frames * frames, axis=1) + 1e-12)

    db = np.maximum(-96.0, 20.0 * np.log10(rms))
    p15 = float(np.percentile(db, 15)) if len(db) > 0 else -60.0
    p90 = float(np.percentile(db, 90)) if len(db) > 0 else -30.0

    threshold = max(-48.0, min(-32.0, p15 + 8.0))
    is_speech = db > threshold

    # Find raw active spans
    min_silence_frames = max(1, int(round(min_silence / hop_sec)))
    min_speech_frames = max(1, int(round(0.12 / hop_sec)))
    max_speech_frames = int(round(max_speech / hop_sec))

    raw_segments: list[tuple[int, int]] = []
    in_speech = False
    start_frame = 0
    silence_count = 0

    for i, active in enumerate(is_speech):
        if active:
            if not in_speech:
                in_speech = True
                start_frame = i
            silence_count = 0
        else:
            if in_speech:
                silence_count += 1
                if silence_count >= min_silence_frames:
                    end_frame = i - silence_count
                    if (end_frame - start_frame) >= min_speech_frames:
                        raw_segments.append((start_frame, end_frame))
                    in_speech = False
                    silence_count = 0

    if in_speech:
        end_frame = len(is_speech) - silence_count
        if (end_frame - start_frame) >= min_speech_frames:
            raw_segments.append((start_frame, end_frame))

    # Split oversized segments at local minima
    result: list[dict[str, Any]] = []
    for sf_idx, ef_idx in raw_segments:
        while (ef_idx - sf_idx) > max_speech_frames:
            search_start = sf_idx + int(max_speech_frames * 0.6)
            search_end = sf_idx + max_speech_frames
            split_point = search_start + int(np.argmin(db[search_start:search_end]))
            s_sec = round(sf_idx * hop_sec, 3)
            e_sec = round(split_point * hop_sec, 3)
            s_smp = int(round(s_sec * sr))
            e_smp = int(round(e_sec * sr))
            result.append({
                "start": s_sec,
                "end": e_sec,
                "samples": x[s_smp:e_smp],
            })
            sf_idx = split_point

        s_sec = round(sf_idx * hop_sec, 3)
        e_sec = round(ef_idx * hop_sec, 3)
        s_smp = int(round(s_sec * sr))
        e_smp = int(round(e_sec * sr))
        result.append({
            "start": s_sec,
            "end": e_sec,
            "samples": x[s_smp:e_smp],
        })

    return result


def vad_segments(
    x: np.ndarray,
    max_speech: float = 8.0,
    min_silence: float = 0.25,
) -> list[dict[str, Any]]:
    """Segment mono 16 kHz audio into speech chunks using Silero VAD or energy fallback."""
    if len(x) == 0:
        return []

    so = _get_sherpa_onnx()
    vp = vad_path()

    if so is not None and vp.is_file():
        try:
            config = so.VadModelConfig()
            config.silero_vad.model = str(vp)
            config.silero_vad.min_silence_duration = float(min_silence)
            config.silero_vad.max_speech_duration = float(max_speech)
            config.silero_vad.threshold = 0.5
            config.sample_rate = 16000

            buffer_sec = max(60.0, float(len(x) / 16000.0 + 15.0))
            detector = so.VoiceActivityDetector(config, buffer_size_in_seconds=buffer_sec)

            chunk_size = 512
            for i in range(0, len(x), chunk_size):
                chunk = x[i : i + chunk_size]
                detector.accept_waveform(chunk)
            detector.flush()

            segments: list[dict[str, Any]] = []
            while not detector.empty():
                seg = detector.front
                # seg.start is in samples or seconds depending on binding version
                s_val = seg.start
                s_sec = (s_val / 16000.0) if s_val > 100 else float(s_val)
                smp = np.array(seg.samples, dtype=np.float32)
                e_sec = s_sec + (len(smp) / 16000.0)
                segments.append({
                    "start": round(s_sec, 3),
                    "end": round(e_sec, 3),
                    "samples": smp,
                })
                detector.pop()

            if segments:
                return segments
        except Exception as e:
            logger.warning("sherpa_onnx VAD failed, falling back to energy VAD: %s", e)

    return _energy_vad_fallback(x, sr=16000, max_speech=max_speech, min_silence=min_silence)


def _get_recognizer(key: str) -> Any:
    """Instantiate or retrieve cached sherpa_onnx OfflineRecognizer."""
    so = _get_sherpa_onnx()
    if so is None:
        return None

    with _MODEL_LOCK:
        if key in _CACHED_RECOGNIZERS:
            return _CACHED_RECOGNIZERS[key]

        spec = MODELS.get(key)
        if not spec:
            return None

        mdir = model_dir(key)
        all_exist = all((mdir / rel).is_file() for rel in spec["files"].values())
        if not all_exist:
            return None

        try:
            if spec["type"] == "transducer":
                rec = so.OfflineRecognizer.from_transducer(
                    encoder=str(mdir / spec["files"]["encoder"]),
                    decoder=str(mdir / spec["files"]["decoder"]),
                    joiner=str(mdir / spec["files"]["joiner"]),
                    tokens=str(mdir / spec["files"]["tokens"]),
                    num_threads=2,
                    decoding_method="greedy_search",
                )
            elif spec["type"] == "whisper":
                rec = so.OfflineRecognizer.from_whisper(
                    encoder=str(mdir / spec["files"]["encoder"]),
                    decoder=str(mdir / spec["files"]["decoder"]),
                    tokens=str(mdir / spec["files"]["tokens"]),
                    num_threads=2,
                    decoding_method="greedy_search",
                )
            else:
                return None

            _CACHED_RECOGNIZERS[key] = rec
            return rec
        except Exception as e:
            logger.error("Failed to load sherpa_onnx recognizer '%s': %s", key, e)
            return None


def transcribe(
    path: str | Path,
    lang: str = "vi",
    model: str = "auto",
    progress: Callable[[float], None] | None = None,
    cancel: Callable[[], bool] | None = None,
) -> dict[str, Any]:
    """Transcribe speech in an audio or video file. Fall back to VAD segmentation if models absent."""
    pcm, sr = load_audio(path)
    dur = round(len(pcm) / 16000.0, 3)

    if len(pcm) == 0:
        return {
            "text": "",
            "segments": [],
            "lang": lang,
            "model": model,
            "engine": "none",
            "duration": 0.0,
        }

    # Select target model
    chosen_key = "zipformer" if (lang == "vi" or model in ("zipformer", "auto")) else "whisper-tiny"
    if model in MODELS and model != "auto":
        chosen_key = model

    recognizer = _get_recognizer(chosen_key)

    # First, run VAD segmentation to obtain accurate temporal boundaries
    raw_segments = vad_segments(pcm)

    if recognizer is not None:
        try:
            full_text_pieces: list[str] = []
            final_segments: list[dict[str, Any]] = []

            for i, seg in enumerate(raw_segments):
                if cancel and cancel():
                    raise InterruptedError("Transcription cancelled")

                chunk = seg["samples"]
                if len(chunk) < 800:  # skip sub-50ms chunks
                    continue

                stream = recognizer.create_stream()
                stream.accept_waveform(16000, chunk)
                recognizer.decode_stream(stream)
                text = (stream.result.text or "").strip()

                if text:
                    full_text_pieces.append(text)
                    final_segments.append({
                        "start": seg["start"],
                        "end": seg["end"],
                        "text": text,
                    })

                if progress and len(raw_segments) > 0:
                    progress(round((i + 1) / len(raw_segments), 2))

            combined_text = " ".join(full_text_pieces).strip()
            return {
                "text": combined_text,
                "segments": final_segments,
                "lang": lang,
                "model": chosen_key,
                "engine": "sherpa-onnx",
                "duration": dur,
            }
        except Exception as e:
            logger.warning("sherpa_onnx recognition failed, returning VAD spans: %s", e)

    # Clean fallback when weights not downloaded
    return {
        "text": "",
        "segments": [{"start": s["start"], "end": s["end"], "text": ""} for s in raw_segments],
        "lang": lang,
        "model": chosen_key,
        "engine": "fallback-vad",
        "duration": dur,
    }


def _split_clauses(text: str) -> list[str]:
    """Split text into spoken clauses or sentences based on punctuation and linebreaks."""
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    clauses: list[str] = []
    for ln in lines:
        parts = re.split(r"(?<=[.!?…])\s+|(?<=,)\s+", ln)
        for part in parts:
            p = part.strip()
            if p:
                clauses.append(p)
    return clauses if clauses else [text.strip()]


def apply_script(
    segments: list[dict[str, Any]],
    script: str,
    lang: str = "vi",
) -> list[dict[str, Any]]:
    """Align or distribute script text into detected speech segments proportionally by duration."""
    clean_script = (script or "").strip()
    if not segments:
        return []
    if not clean_script:
        return [dict(s, text="") for s in segments]

    clauses = _split_clauses(clean_script)
    if not clauses:
        return [dict(s, text="") for s in segments]

    # Calculate segment durations
    durs = [max(0.2, float(s["end"]) - float(s["start"])) for s in segments]
    total_dur = sum(durs) or 1.0

    # Calculate clause character weights
    weights = [max(1, len(c)) for c in clauses]
    total_weight = sum(weights) or 1

    # Distribute clauses across segments
    assigned: list[list[str]] = [[] for _ in segments]
    cum_durs = np.cumsum([0.0] + durs)
    cum_weights = np.cumsum([0.0] + weights)

    seg_idx = 0
    for c_idx, c_text in enumerate(clauses):
        c_mid_prop = (cum_weights[c_idx] + weights[c_idx] * 0.5) / total_weight
        while seg_idx < len(segments) - 1:
            seg_mid_prop = (cum_durs[seg_idx] + durs[seg_idx]) / total_dur
            if c_mid_prop > seg_mid_prop:
                seg_idx += 1
            else:
                break
        assigned[seg_idx].append(c_text)

    # Format result
    result: list[dict[str, Any]] = []
    for i, s in enumerate(segments):
        txt = " ".join(assigned[i]).strip()
        copy_s = dict(s)
        copy_s["text"] = txt
        result.append(copy_s)

    return result


def make_cues(
    segments: list[dict[str, Any]],
    max_sec: float = 6.0,
    min_sec: float = 2.0,
    lang: str = "vi",
) -> list[dict[str, Any]]:
    """Format and adjust speech segments into broadcast subtitle cues [min_sec..max_sec]."""
    cues: list[dict[str, Any]] = []
    cue_idx = 1

    for seg in segments:
        st = float(seg.get("start", 0.0))
        en = float(seg.get("end", st + 1.0))
        txt = str(seg.get("text", "")).strip()

        seg_dur = en - st
        if seg_dur <= 0.05:
            continue

        if seg_dur > max_sec and txt:
            words = txt.split()
            if len(words) > 1:
                n_splits = max(2, math.ceil(seg_dur / max_sec))
                chunk_len = math.ceil(len(words) / n_splits)
                sub_dur = seg_dur / n_splits
                for k in range(n_splits):
                    w_sub = words[k * chunk_len : (k + 1) * chunk_len]
                    if not w_sub:
                        break
                    sub_st = round(st + k * sub_dur, 2)
                    sub_en = round(min(en, sub_st + sub_dur), 2)
                    cues.append({
                        "index": cue_idx,
                        "start": sub_st,
                        "end": sub_en,
                        "text": " ".join(w_sub),
                    })
                    cue_idx += 1
                continue

        # Adjust minimum duration if needed
        eff_en = en
        if (eff_en - st) < min_sec:
            eff_en = round(st + min_sec, 2)

        cues.append({
            "index": cue_idx,
            "start": round(st, 2),
            "end": round(eff_en, 2),
            "text": txt,
        })
        cue_idx += 1

    return cues


def cues_from_text_only(
    script: str,
    duration: float,
    lang: str = "vi",
) -> list[dict[str, Any]]:
    """Synthesize evenly spaced subtitle cues from script text and total duration."""
    clean_script = (script or "").strip()
    dur = max(1.0, float(duration))
    if not clean_script:
        return []

    clauses = _split_clauses(clean_script)
    if not clauses:
        return []

    weights = [max(3, len(c)) for c in clauses]
    total_weight = sum(weights)

    cues: list[dict[str, Any]] = []
    curr_t = 0.1
    usable_dur = max(0.5, dur - 0.2)

    for i, (clause, w) in enumerate(zip(clauses, weights)):
        clause_dur = (w / total_weight) * usable_dur
        end_t = min(dur, curr_t + clause_dur)
        cues.append({
            "index": i + 1,
            "start": round(curr_t, 2),
            "end": round(end_t, 2),
            "text": clause,
        })
        curr_t = end_t + 0.05

    return cues
