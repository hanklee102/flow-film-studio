"""Stage 07 — Capability-Validated, Idempotent Video & Image Generation Engine."""

from __future__ import annotations

import asyncio
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import hashlib
import inspect
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import time
from typing import Any, Callable

from PIL import Image

from .db import DB
from .dependency_graph import compute_file_sha256, detect_file_mime, register_artifact
from .google_flow import (
    FlowAuthRequiredError,
    FlowControllerError,
    FlowQuotaLimitError,
    GoogleFlowController,
)
from .mcp_devtools import McpError
from .postprod import _popen_kwargs, _unwrap_windows_shim, find_ffmpeg
from .state_machine import can_transition

__all__ = [
    "ModelCapability",
    "MODEL_CAPABILITIES",
    "ModelCapabilityError",
    "DownloadVerificationError",
    "get_model_capability",
    "validate_model_capability",
    "find_ffprobe",
    "probe_media_streams",
    "validate_clip_metadata",
    "validate_image_metadata",
    "compute_ref_hashes",
    "compute_prompt_hash",
    "compute_idempotency_key",
    "GenerationJobRunner",
]


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class ModelCapabilityError(ValueError):
    """Raised when a generation request exceeds or mismatches a model's declared capabilities."""


class DownloadVerificationError(RuntimeError):
    """Raised when a downloaded media output fails integrity or FFprobe stream validation."""


@dataclass(frozen=True)
class ModelCapability:
    """Explicit capability contract for one image or video generation model."""

    model_id: str
    display_name: str
    media_kind: str  # "video" | "image"
    supported_durations_sec: tuple[int, ...]
    min_duration_sec: int
    max_duration_sec: int
    max_refs: int
    supports_native_audio: bool
    supports_first_last_frame: bool
    supports_ingredients: bool
    supported_aspect_ratios: tuple[str, ...] = ("16:9", "9:16", "1:1")
    max_first_last_duration_sec: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def __getitem__(self, key: str) -> Any:
        if hasattr(self, key):
            return getattr(self, key)
        raise KeyError(key)

    def get(self, key: str, default: Any = None) -> Any:
        return getattr(self, key, default)

    def __contains__(self, key: object) -> bool:
        return isinstance(key, str) and hasattr(self, key)


MODEL_CAPABILITIES: dict[str, ModelCapability] = {
    "veo_3_1": ModelCapability(
        model_id="veo_3_1",
        display_name="Google Veo 3.1",
        media_kind="video",
        supported_durations_sec=(4, 6, 8),
        min_duration_sec=4,
        max_duration_sec=8,
        max_refs=3,
        supports_native_audio=True,
        supports_first_last_frame=True,
        supports_ingredients=True,
        supported_aspect_ratios=("16:9", "9:16"),
        max_first_last_duration_sec=8,
    ),
    "omni_1_2_flash": ModelCapability(
        model_id="omni_1_2_flash",
        display_name="Gemini Omni 1.2 Flash",
        media_kind="video",
        supported_durations_sec=tuple(range(3, 16)),
        min_duration_sec=3,
        max_duration_sec=15,
        max_refs=6,
        supports_native_audio=True,
        supports_first_last_frame=True,
        supports_ingredients=True,
        supported_aspect_ratios=("16:9", "9:16", "1:1"),
        max_first_last_duration_sec=10,
    ),
    "imagen_3": ModelCapability(
        model_id="imagen_3",
        display_name="Google Imagen 3",
        media_kind="image",
        supported_durations_sec=(),
        min_duration_sec=0,
        max_duration_sec=0,
        max_refs=4,
        supports_native_audio=False,
        supports_first_last_frame=False,
        supports_ingredients=True,
        supported_aspect_ratios=("16:9", "9:16", "1:1"),
    ),
    "mock_veo": ModelCapability(
        model_id="mock_veo",
        display_name="Mock Veo (Offline Deterministic)",
        media_kind="video",
        supported_durations_sec=tuple(range(2, 16)),
        min_duration_sec=2,
        max_duration_sec=15,
        max_refs=6,
        supports_native_audio=True,
        supports_first_last_frame=True,
        supports_ingredients=True,
        supported_aspect_ratios=("16:9", "9:16", "1:1"),
        max_first_last_duration_sec=15,
    ),
}


def get_model_capability(model_name: str) -> ModelCapability:
    """Lookup registered model capability or raise ModelCapabilityError."""
    key = str(model_name or "").strip().lower()
    if key not in MODEL_CAPABILITIES:
        raise ModelCapabilityError(
            f"Unknown model '{model_name}'. Registered models: {', '.join(MODEL_CAPABILITIES)}"
        )
    return MODEL_CAPABILITIES[key]


def validate_model_capability(
    model_name: str,
    *,
    target_type: str = "clip",
    duration_sec: float | int | None = None,
    ref_count: int = 0,
    has_first_frame: bool = False,
    has_last_frame: bool = False,
    use_ingredients: bool = False,
    require_native_audio: bool = False,
    aspect_ratio: str = "16:9",
) -> ModelCapability:
    """Enforce model capability bounds before submitting any generation job."""
    cap = get_model_capability(model_name)
    norm_target = str(target_type or "clip").strip().lower()
    is_video_target = norm_target in ("clip", "video")
    is_image_target = norm_target in ("image", "frame", "reference", "storyboard")

    if is_video_target and cap.media_kind != "video":
        raise ModelCapabilityError(
            f"Model '{cap.model_id}' ({cap.media_kind}) does not support video target_type='{target_type}'."
        )
    if is_image_target and cap.media_kind != "image":
        raise ModelCapabilityError(
            f"Model '{cap.model_id}' ({cap.media_kind}) does not support still image target_type='{target_type}'."
        )

    clean_ratio = str(aspect_ratio or "16:9").strip()
    if clean_ratio and cap.supported_aspect_ratios and clean_ratio not in cap.supported_aspect_ratios:
        raise ModelCapabilityError(
            f"Model '{cap.model_id}' does not support aspect_ratio='{clean_ratio}' "
            f"(supported: {cap.supported_aspect_ratios})."
        )

    if cap.media_kind == "image":
        if duration_sec is not None and float(duration_sec) > 0:
            raise ModelCapabilityError(
                f"Model '{cap.model_id}' is an image model and does not accept duration_sec={duration_sec}."
            )
    elif duration_sec is not None:
        dur_f = float(duration_sec)
        if dur_f < cap.min_duration_sec or dur_f > cap.max_duration_sec:
            raise ModelCapabilityError(
                f"Model '{cap.model_id}' supports durations in [{cap.min_duration_sec}, {cap.max_duration_sec}]s, "
                f"got {dur_f}s."
            )
        dur_i = int(round(dur_f))
        if abs(dur_f - dur_i) > 1e-3 or (
            cap.supported_durations_sec and dur_i not in cap.supported_durations_sec
        ):
            raise ModelCapabilityError(
                f"Model '{cap.model_id}' only supports discrete durations {cap.supported_durations_sec}, "
                f"got {duration_sec}s."
            )
        if (
            has_first_frame
            and has_last_frame
            and cap.max_first_last_duration_sec is not None
            and dur_i > cap.max_first_last_duration_sec
        ):
            raise ModelCapabilityError(
                f"Model '{cap.model_id}' limits first+last frame mode to <= {cap.max_first_last_duration_sec}s, "
                f"got {dur_i}s."
            )

    if int(ref_count) < 0:
        raise ModelCapabilityError(f"ref_count cannot be negative: {ref_count}")
    if int(ref_count) > cap.max_refs:
        raise ModelCapabilityError(
            f"Model '{cap.model_id}' allows at most {cap.max_refs} reference images, got {ref_count}."
        )
    if (has_first_frame or has_last_frame) and not cap.supports_first_last_frame:
        raise ModelCapabilityError(
            f"Model '{cap.model_id}' does not support first/last frame guidance."
        )
    if (use_ingredients or (int(ref_count) > 0 and not has_first_frame and not has_last_frame)) and not cap.supports_ingredients:
        raise ModelCapabilityError(
            f"Model '{cap.model_id}' does not support ingredient reference images."
        )
    if require_native_audio and not cap.supports_native_audio:
        raise ModelCapabilityError(
            f"Model '{cap.model_id}' does not support native synchronized dialogue audio."
        )

    return cap


def find_ffprobe(ffmpeg_bin: str | None = None) -> str:
    """Locate ffprobe alongside find_ffmpeg() or via FFPROBE_BINARY / PATH."""
    env_bin = os.environ.get("FFPROBE_BINARY", "").strip()
    if env_bin and Path(env_bin).is_file():
        return _unwrap_windows_shim(env_bin)

    try:
        ff_path = Path(ffmpeg_bin or find_ffmpeg())
        for cand_name in ("ffprobe.exe", "ffprobe"):
            sibling = ff_path.with_name(cand_name)
            if sibling.is_file():
                return str(sibling)
    except Exception:
        pass

    found = shutil.which("ffprobe")
    if found:
        return _unwrap_windows_shim(found)

    raise RuntimeError("Không tìm thấy FFprobe trên hệ thống.")


def _parse_fps(rate_str: str) -> float:
    raw = str(rate_str or "").strip()
    if not raw or raw == "0/0":
        return 0.0
    if "/" in raw:
        num_s, den_s = raw.split("/", 1)
        try:
            num = float(num_s)
            den = float(den_s)
            return round(num / den, 3) if den > 0 else 0.0
        except ValueError:
            return 0.0
    try:
        return round(float(raw), 3)
    except ValueError:
        return 0.0


def probe_media_streams(
    media_path: Path | str,
    *,
    ffprobe_bin: str | None = None,
    ffmpeg_bin: str | None = None,
) -> dict[str, Any]:
    """Run real FFprobe JSON inspection on a media file and return normalized stream metadata."""
    path = Path(media_path)
    if not path.is_file():
        return {"ok": False, "error": f"File does not exist: {path}", "file_size": 0}
    file_size = path.stat().st_size
    if file_size <= 0:
        return {"ok": False, "error": f"Media file is empty (0 bytes): {path}", "file_size": 0}

    probe_exe = ffprobe_bin or find_ffprobe(ffmpeg_bin=ffmpeg_bin)
    cmd = [
        probe_exe,
        "-v",
        "error",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        str(path),
    ]
    try:
        proc = subprocess.run(
            cmd,
            text=True,
            encoding="utf-8",
            errors="ignore",
            timeout=30,
            check=False,
            **_popen_kwargs(),
        )
    except Exception as exc:
        return {"ok": False, "error": f"ffprobe failed to execute: {exc}", "file_size": file_size}

    if proc.returncode != 0 or not (proc.stdout or "").strip():
        err_tail = (proc.stderr or proc.stdout or "").strip()[-400:]
        return {
            "ok": False,
            "error": f"ffprobe rejected media file (rc={proc.returncode}): {err_tail}",
            "file_size": file_size,
        }

    try:
        data = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        return {
            "ok": False,
            "error": f"ffprobe returned invalid JSON: {exc}",
            "file_size": file_size,
        }

    streams = data.get("streams") if isinstance(data, dict) else None
    fmt = data.get("format") if isinstance(data, dict) else None
    if not isinstance(streams, list) or not streams:
        return {"ok": False, "error": "No media streams found in container", "file_size": file_size}

    video_streams = [s for s in streams if str(s.get("codec_type") or "") == "video"]
    audio_streams = [s for s in streams if str(s.get("codec_type") or "") == "audio"]

    v0 = video_streams[0] if video_streams else {}
    a0 = audio_streams[0] if audio_streams else {}

    dur_candidates = [
        (fmt or {}).get("duration") if isinstance(fmt, dict) else None,
        v0.get("duration"),
        a0.get("duration"),
    ]
    duration_sec = 0.0
    for dval in dur_candidates:
        try:
            if dval is not None and float(dval) > 0:
                duration_sec = float(dval)
                break
        except (TypeError, ValueError):
            continue

    width = int(v0.get("width") or 0)
    height = int(v0.get("height") or 0)
    fps = _parse_fps(str(v0.get("avg_frame_rate") or v0.get("r_frame_rate") or ""))

    return {
        "ok": True,
        "error": "",
        "file_path": str(path),
        "file_size": int(file_size),
        "mime_type": detect_file_mime(path),
        "format_name": str((fmt or {}).get("format_name") or "") if isinstance(fmt, dict) else "",
        "duration_sec": round(duration_sec, 4),
        "width": width,
        "height": height,
        "fps": fps,
        "video_codec": str(v0.get("codec_name") or ""),
        "pix_fmt": str(v0.get("pix_fmt") or ""),
        "has_video": bool(video_streams),
        "has_audio": bool(audio_streams),
        "audio_codec": str(a0.get("codec_name") or ""),
        "sample_rate": int(a0.get("sample_rate") or 0) if a0.get("sample_rate") else 0,
        "channels": int(a0.get("channels") or 0) if a0.get("channels") else 0,
        "display_aspect_ratio": str(v0.get("display_aspect_ratio") or ""),
        "stream_count": len(streams),
    }


def _expected_ratio_float(aspect_ratio: str) -> float | None:
    clean = str(aspect_ratio or "").strip()
    if ":" in clean:
        parts = clean.split(":", 1)
        try:
            a, b = float(parts[0]), float(parts[1])
            if a > 0 and b > 0:
                return a / b
        except ValueError:
            return None
    return None


def validate_clip_metadata(
    clip_path: Path | str,
    *,
    expected_duration_sec: float | None = None,
    min_duration_sec: float = 0.2,
    require_audio: bool = False,
    expected_width: int | None = None,
    expected_height: int | None = None,
    expected_aspect_ratio: str | None = None,
    ffprobe_bin: str | None = None,
    ffmpeg_bin: str | None = None,
) -> dict[str, Any]:
    """Verify non-empty download integrity and FFprobe video/audio stream validity."""
    path = Path(clip_path)
    if not path.is_file() or path.stat().st_size == 0:
        return {
            "valid": False,
            "error": f"Clip file missing or empty: {path}",
            "file_path": str(path),
            "file_size": 0,
        }

    head = path.read_bytes()[:256].lstrip().lower()
    if head.startswith((b"<!doctype", b"<html", b"<head", b"<body", b"<?xml", b"{")):
        return {
            "valid": False,
            "error": "Downloaded payload is HTML/XML/JSON error content instead of video media",
            "file_path": str(path),
            "file_size": path.stat().st_size,
        }

    probe = probe_media_streams(path, ffprobe_bin=ffprobe_bin, ffmpeg_bin=ffmpeg_bin)
    if not probe.get("ok"):
        return {
            "valid": False,
            "error": str(probe.get("error") or "ffprobe_failed"),
            "file_path": str(path),
            "file_size": int(probe.get("file_size") or 0),
        }

    errors: list[str] = []
    if not probe.get("has_video") or int(probe.get("width") or 0) <= 0 or int(probe.get("height") or 0) <= 0:
        errors.append("missing_or_invalid_video_stream")

    dur = float(probe.get("duration_sec") or 0.0)
    if dur < float(min_duration_sec):
        errors.append(f"duration_too_short ({dur:.2f}s < {min_duration_sec:.2f}s)")

    if expected_duration_sec is not None and float(expected_duration_sec) > 0:
        exp_d = float(expected_duration_sec)
        min_accept = max(min_duration_sec, exp_d * 0.4)
        if dur < min_accept:
            errors.append(f"truncated_duration ({dur:.2f}s vs expected {exp_d:.2f}s)")

    if require_audio and not probe.get("has_audio"):
        errors.append("missing_required_audio_stream")

    if expected_width is not None and int(probe.get("width") or 0) != int(expected_width):
        errors.append(f"width_mismatch ({probe.get('width')} != {expected_width})")
    if expected_height is not None and int(probe.get("height") or 0) != int(expected_height):
        errors.append(f"height_mismatch ({probe.get('height')} != {expected_height})")

    if expected_aspect_ratio:
        target_ar = _expected_ratio_float(expected_aspect_ratio)
        w, h = int(probe.get("width") or 0), int(probe.get("height") or 0)
        if target_ar is not None and w > 0 and h > 0:
            actual_ar = float(w) / float(h)
            if abs(actual_ar - target_ar) > 0.12:
                errors.append(
                    f"aspect_ratio_mismatch ({w}x{h}={actual_ar:.3f} vs {expected_aspect_ratio}={target_ar:.3f})"
                )

    return {
        "valid": len(errors) == 0,
        "error": "; ".join(errors),
        **{k: v for k, v in probe.items() if k not in ("ok", "error")},
    }


def validate_image_metadata(image_path: Path | str) -> dict[str, Any]:
    """Verify non-empty image integrity using Pillow decode/verify (supports PNG/JPEG/WEBP)."""
    path = Path(image_path)
    if not path.is_file() or path.stat().st_size == 0:
        return {"valid": False, "error": f"Image file missing or empty: {path}", "file_size": 0}
    file_size = path.stat().st_size
    try:
        with Image.open(path) as img:
            img.verify()
        with Image.open(path) as img2:
            w, h = img2.size
            fmt = str(img2.format or "")
        if w <= 0 or h <= 0:
            return {"valid": False, "error": "Invalid image dimensions", "file_size": file_size}
        return {
            "valid": True,
            "error": "",
            "file_path": str(path),
            "file_size": file_size,
            "mime_type": detect_file_mime(path),
            "format": fmt,
            "width": w,
            "height": h,
        }
    except Exception as exc:
        return {
            "valid": False,
            "error": f"Corrupted or invalid image ({exc})",
            "file_path": str(path),
            "file_size": file_size,
        }


def compute_ref_hashes(
    ref_images: list[Path | str] | None = None,
    first_frame: Path | str | None = None,
    last_frame: Path | str | None = None,
) -> dict[str, Any]:
    """Compute SHA-256 digests for all input reference/frame images for prompt provenance."""
    refs: list[dict[str, str]] = []
    for rp in ref_images or []:
        p = Path(rp)
        if p.is_file():
            refs.append({"name": p.name, "path": str(p), "sha256": compute_file_sha256(p)})
        else:
            refs.append({"name": p.name, "path": str(p), "sha256": "missing"})

    ff_hash = ""
    if first_frame is not None:
        ffp = Path(first_frame)
        ff_hash = compute_file_sha256(ffp) if ffp.is_file() else "missing"

    lf_hash = ""
    if last_frame is not None:
        lfp = Path(last_frame)
        lf_hash = compute_file_sha256(lfp) if lfp.is_file() else "missing"

    return {
        "first_frame_sha256": ff_hash,
        "last_frame_sha256": lf_hash,
        "refs": refs,
    }


def compute_prompt_hash(
    prompt_text: str,
    prompt_version: int = 1,
    ref_hashes: dict[str, Any] | None = None,
) -> str:
    """Compute deterministic SHA-256 hash binding prompt text, prompt version, and input ref hashes."""
    payload = {
        "prompt_text": str(prompt_text or ""),
        "prompt_version": int(prompt_version),
        "ref_hashes": ref_hashes or {},
    }
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def compute_idempotency_key(
    *,
    film_id: int | None = None,
    series_id: int | None = None,
    shot_id: int | None = None,
    target_type: str = "clip",
    model_name: str = "omni_1_2_flash",
    prompt_text: str = "",
    prompt_version: int = 1,
    ref_hashes: dict[str, Any] | None = None,
    aspect_ratio: str = "16:9",
    duration_sec: float | int | None = None,
    extra_key: str = "",
) -> str:
    """Compute a deterministic idempotency key preventing duplicate generation jobs."""
    payload = {
        "film_id": int(film_id) if film_id is not None else None,
        "series_id": int(series_id) if series_id is not None else None,
        "shot_id": int(shot_id) if shot_id is not None else None,
        "target_type": str(target_type or "clip").strip().lower(),
        "model_name": str(model_name or "").strip().lower(),
        "prompt_hash": compute_prompt_hash(prompt_text, prompt_version, ref_hashes),
        "aspect_ratio": str(aspect_ratio or "16:9").strip(),
        "duration_sec": float(duration_sec) if duration_sec is not None else None,
        "extra_key": str(extra_key or ""),
    }
    digest = hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()
    return f"gen_{digest[:32]}"


def _sync_stage_status(
    db: DB,
    film_id: int | None,
    stage_name: str,
    target_status: str,
    *,
    reason: str = "",
    blocked_reason: str = "",
    error_message: str = "",
) -> None:
    if film_id is None:
        return
    fid = int(film_id)
    cur = db.get_stage_state(fid, stage_name)
    if cur is None:
        db.ensure_film_stage_states(fid)
        cur = db.get_stage_state(fid, stage_name)
    if cur is None:
        return

    src = str(cur.get("status") or "NOT_STARTED").upper()
    if src == target_status:
        updates: dict[str, Any] = {}
        if blocked_reason and target_status == "BLOCKED":
            updates["blocked_reason"] = blocked_reason
        if error_message and target_status in ("FAILED", "NEEDS_REVIEW"):
            updates["error_message"] = error_message
        if updates:
            db.upsert_stage_state(fid, stage_name, **updates)
        return

    if src == "APPROVED":
        return

    if not can_transition(src, target_status, actor="system"):
        if can_transition(src, "IN_PROGRESS", actor="system"):
            db.transition_stage_state(fid, stage_name, "IN_PROGRESS", actor="system", reason=reason)
            src = "IN_PROGRESS"
    if can_transition(src, target_status, actor="system"):
        db.transition_stage_state(
            fid,
            stage_name,
            target_status,
            actor="system",
            reason=reason,
            blocked_reason=blocked_reason,
            error_message=error_message,
        )


def _call_controller_fn(
    fn: Any,
    *,
    prompt: str,
    out_path: Path,
    aspect_ratio: str,
    duration_sec: int | None,
    first_frame: Path | None,
    last_frame: Path | None,
    ref_images: list[Path] | None,
    is_image: bool,
) -> Any:
    """Invoke controller generate_clip / generate_image while always passing allow_quota_rotation=False when supported."""
    sig = inspect.signature(fn)
    params = sig.parameters
    accepts_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())

    kwargs: dict[str, Any] = {"aspect_ratio": aspect_ratio}
    if ref_images is not None:
        kwargs["ref_images"] = ref_images
    if not is_image:
        if first_frame is not None and (accepts_kw or "first_frame" in params):
            kwargs["first_frame"] = first_frame
        if last_frame is not None and (accepts_kw or "last_frame" in params):
            kwargs["last_frame"] = last_frame
        if duration_sec is not None and (accepts_kw or "duration_sec" in params):
            kwargs["duration_sec"] = int(duration_sec)
    if accepts_kw or "allow_quota_rotation" in params:
        kwargs["allow_quota_rotation"] = False

    return fn(prompt, out_path, **kwargs)


class GenerationJobRunner:
    """Idempotent Stage 07 generation runner with capability validation, backoff retries & verification."""

    def __init__(
        self,
        db: DB,
        flow: GoogleFlowController | Any,
        *,
        max_attempts: int = 3,
        timeout_sec: float = 240.0,
        base_backoff_sec: float = 1.0,
        max_backoff_sec: float = 30.0,
        sleep_fn: Callable[[float], Any] | None = None,
        ffprobe_bin: str | None = None,
        ffmpeg_bin: str | None = None,
    ) -> None:
        self.db = db
        self.flow = flow
        self.max_attempts = max(1, int(max_attempts))
        self.timeout_sec = max(0.1, float(timeout_sec))
        self.base_backoff_sec = max(0.0, float(base_backoff_sec))
        self.max_backoff_sec = max(self.base_backoff_sec, float(max_backoff_sec))
        self._sleep_fn = sleep_fn or asyncio.sleep
        self._ffprobe_bin = ffprobe_bin
        self._ffmpeg_bin = ffmpeg_bin

    def create_or_get_job(
        self,
        *,
        film_id: int | None = None,
        series_id: int | None = None,
        shot_id: int | None = None,
        stage_name: str = "stage_07_video_gen",
        target_type: str = "clip",
        target_id: int | None = None,
        model_name: str = "omni_1_2_flash",
        prompt_text: str,
        prompt_version: int = 1,
        aspect_ratio: str = "16:9",
        duration_sec: int | float | None = 8,
        first_frame: Path | str | None = None,
        last_frame: Path | str | None = None,
        ref_images: list[Path | str] | None = None,
        use_ingredients: bool = False,
        require_native_audio: bool = False,
        idempotency_key: str | None = None,
        max_attempts: int | None = None,
        extra_settings: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any], bool]:
        """Validate model capabilities first, then look up or create an idempotent generation_jobs row."""
        valid_refs = [Path(p) for p in (ref_images or []) if p]
        cap = validate_model_capability(
            model_name,
            target_type=target_type,
            duration_sec=None if target_type in ("image", "frame", "reference", "storyboard") else duration_sec,
            ref_count=len(valid_refs),
            has_first_frame=first_frame is not None,
            has_last_frame=last_frame is not None,
            use_ingredients=use_ingredients,
            require_native_audio=require_native_audio,
            aspect_ratio=aspect_ratio,
        )

        ref_hashes = compute_ref_hashes(valid_refs, first_frame=first_frame, last_frame=last_frame)
        prompt_hash = compute_prompt_hash(prompt_text, prompt_version, ref_hashes)
        idem = str(idempotency_key or "").strip() or compute_idempotency_key(
            film_id=film_id,
            series_id=series_id,
            shot_id=shot_id,
            target_type=target_type,
            model_name=cap.model_id,
            prompt_text=prompt_text,
            prompt_version=prompt_version,
            ref_hashes=ref_hashes,
            aspect_ratio=aspect_ratio,
            duration_sec=duration_sec,
        )

        existing = self.db.get_generation_job_by_key(idem)
        if existing is not None:
            return existing, False

        settings_payload: dict[str, Any] = {
            "aspect_ratio": aspect_ratio,
            "duration_sec": duration_sec,
            "prompt_version": int(prompt_version),
            "prompt_hash": prompt_hash,
            "ref_hashes": ref_hashes,
            "use_ingredients": bool(use_ingredients),
            "require_native_audio": bool(require_native_audio),
            "allow_quota_rotation": False,
        }
        if extra_settings:
            settings_payload.update(extra_settings)

        job = self.db.create_generation_job(
            idempotency_key=idem,
            film_id=film_id,
            series_id=series_id,
            shot_id=shot_id,
            stage_name=stage_name,
            target_type=target_type,
            target_id=target_id,
            provider="google_flow",
            model_name=cap.model_id,
            status="NOT_STARTED",
            max_attempts=max(1, int(max_attempts or self.max_attempts)),
            prompt_text=prompt_text,
            settings=settings_payload,
        )
        return job, True

    def _verify_output(
        self,
        output_path: Path,
        *,
        is_image: bool,
        expected_duration_sec: float | None,
        aspect_ratio: str,
        require_audio: bool,
    ) -> dict[str, Any]:
        if is_image:
            return validate_image_metadata(output_path)
        return validate_clip_metadata(
            output_path,
            expected_duration_sec=expected_duration_sec,
            require_audio=require_audio,
            expected_aspect_ratio=aspect_ratio,
            ffprobe_bin=self._ffprobe_bin,
            ffmpeg_bin=self._ffmpeg_bin,
        )

    async def run_job(
        self,
        *,
        film_id: int | None = None,
        series_id: int | None = None,
        shot_id: int | None = None,
        stage_name: str = "stage_07_video_gen",
        target_type: str = "clip",
        target_id: int | None = None,
        model_name: str = "omni_1_2_flash",
        prompt_text: str,
        prompt_version: int = 1,
        out_path: Path | str,
        aspect_ratio: str = "16:9",
        duration_sec: int | float | None = 8,
        first_frame: Path | str | None = None,
        last_frame: Path | str | None = None,
        ref_images: list[Path | str] | None = None,
        use_ingredients: bool = False,
        require_native_audio: bool = False,
        idempotency_key: str | None = None,
        max_attempts: int | None = None,
        timeout_sec: float | None = None,
        rerun_existing: bool = False,
        raise_on_block: bool = False,
        dependency_refs: list[dict[str, Any]] | None = None,
        extra_settings: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Run or deduplicate a generation job with retries, backoff, verification & artifact manifest."""
        target_path = Path(out_path)
        target_path.parent.mkdir(parents=True, exist_ok=True)
        norm_target = str(target_type or "clip").strip().lower()
        is_image = norm_target in ("image", "frame", "reference", "storyboard")

        job, created_new = self.create_or_get_job(
            film_id=film_id,
            series_id=series_id,
            shot_id=shot_id,
            stage_name=stage_name,
            target_type=norm_target,
            target_id=target_id,
            model_name=model_name,
            prompt_text=prompt_text,
            prompt_version=prompt_version,
            aspect_ratio=aspect_ratio,
            duration_sec=duration_sec,
            first_frame=first_frame,
            last_frame=last_frame,
            ref_images=ref_images,
            use_ingredients=use_ingredients,
            require_native_audio=require_native_audio,
            idempotency_key=idempotency_key,
            max_attempts=max_attempts,
            extra_settings=extra_settings,
        )
        job_id = int(job["id"])
        existing_status = str(job.get("status") or "NOT_STARTED").upper()

        if not created_new:
            if existing_status in ("COMPLETED", "APPROVED") and not rerun_existing:
                res_p = Path(str(job.get("result_path") or target_path))
                if res_p.is_file() and res_p.stat().st_size > 0:
                    return {
                        "ok": True,
                        "status": existing_status,
                        "deduplicated": True,
                        "reused": True,
                        "halted": False,
                        "job": job,
                        "attempts": self.db.list_generation_attempts(job_id),
                        "result_path": str(res_p),
                        "backoff_delays_sec": [],
                    }
            elif existing_status == "IN_PROGRESS":
                return {
                    "ok": False,
                    "status": "IN_PROGRESS",
                    "deduplicated": True,
                    "reused": False,
                    "already_running": True,
                    "halted": False,
                    "job": job,
                    "attempts": self.db.list_generation_attempts(job_id),
                    "result_path": str(job.get("result_path") or ""),
                    "backoff_delays_sec": [],
                }
            elif existing_status in ("BLOCKED", "NEEDS_REVIEW", "FAILED") and not rerun_existing:
                return {
                    "ok": False,
                    "status": existing_status,
                    "deduplicated": True,
                    "reused": True,
                    "halted": existing_status == "BLOCKED",
                    "error_code": str(job.get("error_code") or ""),
                    "error_message": str(job.get("error_message") or ""),
                    "job": job,
                    "attempts": self.db.list_generation_attempts(job_id),
                    "result_path": str(job.get("result_path") or ""),
                    "backoff_delays_sec": [],
                }

        effective_max = max(1, int(max_attempts or job.get("max_attempts") or self.max_attempts))
        effective_timeout = max(0.1, float(timeout_sec or self.timeout_sec))
        settings_dict = dict(job.get("settings") or {})
        prompt_hash = str(settings_dict.get("prompt_hash") or compute_prompt_hash(prompt_text, prompt_version))
        ref_hashes = settings_dict.get("ref_hashes") or {}

        ff_path = Path(first_frame) if first_frame is not None else None
        lf_path = Path(last_frame) if last_frame is not None else None
        ref_paths = [Path(p) for p in (ref_images or []) if p] or None

        self.db.update_generation_job(
            job_id,
            status="IN_PROGRESS",
            started_at=str(job.get("started_at") or _utc_now()),
            error_code="",
            error_message="",
        )
        _sync_stage_status(self.db, film_id, stage_name, "IN_PROGRESS", reason="generation_job_started")

        backoff_delays: list[float] = []
        last_error_code = ""
        last_error_msg = ""

        for retry_idx in range(effective_max):
            cand_path = target_path.parent / f".{target_path.stem}.tmp_{job['job_uid']}_{retry_idx + 1}{target_path.suffix}"
            cand_path.unlink(missing_ok=True)
            attempt = self.db.create_generation_attempt(
                job_id,
                status="IN_PROGRESS",
                prompt_text=prompt_text,
                prompt_hash=prompt_hash,
                model_name=str(job["model_name"]),
                output_path=str(cand_path),
                metadata={
                    "prompt_version": int(prompt_version),
                    "ref_hashes": ref_hashes,
                    "allow_quota_rotation": False,
                },
            )
            attempt_id = int(attempt["id"])
            t0 = time.monotonic()

            try:
                fn = self.flow.generate_image if is_image else self.flow.generate_clip
                coro = _call_controller_fn(
                    fn,
                    prompt=prompt_text,
                    out_path=cand_path,
                    aspect_ratio=aspect_ratio,
                    duration_sec=int(round(float(duration_sec))) if duration_sec is not None else None,
                    first_frame=ff_path,
                    last_frame=lf_path,
                    ref_images=ref_paths,
                    is_image=is_image,
                )
                returned = await asyncio.wait_for(coro, timeout=effective_timeout)
                produced_path = Path(returned) if returned is not None else cand_path
                if not produced_path.is_file() and cand_path.is_file():
                    produced_path = cand_path

                probe_report = self._verify_output(
                    produced_path,
                    is_image=is_image,
                    expected_duration_sec=None if is_image else (float(duration_sec) if duration_sec is not None else None),
                    aspect_ratio=aspect_ratio,
                    require_audio=require_native_audio,
                )
                if not probe_report.get("valid"):
                    raise DownloadVerificationError(
                        str(probe_report.get("error") or "Downloaded media failed verification")
                    )

                if produced_path.resolve() != target_path.resolve():
                    os.replace(produced_path, target_path)
                content_hash = compute_file_sha256(target_path)
                elapsed_ms = int(round((time.monotonic() - t0) * 1000))

                dep_refs = list(dependency_refs or [])
                if shot_id is not None and not any(
                    r.get("node_type") == "shot" and str(r.get("node_id")) == str(shot_id)
                    for r in dep_refs
                ):
                    dep_refs.append({"node_type": "shot", "node_id": str(shot_id), "relation": "generated_for"})

                project_id_for_manifest = int(film_id) if film_id is not None else int(series_id or 0)
                artifact = register_artifact(
                    self.db,
                    project_id=project_id_for_manifest,
                    project_type="series" if (film_id is None and series_id is not None) else "film",
                    film_id=film_id,
                    file_path=target_path,
                    source_version=int(prompt_version),
                    artifact_type=norm_target,
                    content_hash=content_hash,
                    validation_status="VALID",
                    dependency_refs=dep_refs,
                    generation_settings={
                        "job_uid": job["job_uid"],
                        "idempotency_key": job["idempotency_key"],
                        "attempt_num": attempt["attempt_num"],
                        "model_name": job["model_name"],
                        "prompt_text": prompt_text,
                        "prompt_version": int(prompt_version),
                        "prompt_hash": prompt_hash,
                        "ref_hashes": ref_hashes,
                        "aspect_ratio": aspect_ratio,
                        "duration_sec": duration_sec,
                        "probe": probe_report,
                    },
                )

                self.db.update_generation_attempt(
                    attempt_id,
                    status="COMPLETED",
                    output_path=str(target_path),
                    content_hash=content_hash,
                    duration_ms=elapsed_ms,
                    download_verified=True,
                    metadata={
                        "prompt_version": int(prompt_version),
                        "ref_hashes": ref_hashes,
                        "probe": probe_report,
                        "artifact_uid": artifact["unique_id"],
                    },
                    finished_at=_utc_now(),
                )
                updated_settings = dict(settings_dict)
                updated_settings["artifact_uid"] = artifact["unique_id"]
                updated_settings["content_hash"] = content_hash
                updated_settings["probe"] = probe_report
                updated_job = self.db.update_generation_job(
                    job_id,
                    status="COMPLETED",
                    result_path=str(target_path),
                    settings=updated_settings,
                    error_code="",
                    error_message="",
                    finished_at=_utc_now(),
                )
                return {
                    "ok": True,
                    "status": "COMPLETED",
                    "deduplicated": False,
                    "reused": False,
                    "halted": False,
                    "job": updated_job,
                    "attempts": self.db.list_generation_attempts(job_id),
                    "artifact": artifact,
                    "probe": probe_report,
                    "result_path": str(target_path),
                    "backoff_delays_sec": backoff_delays,
                }

            except (FlowAuthRequiredError, FlowQuotaLimitError) as exc:
                cand_path.unlink(missing_ok=True)
                elapsed_ms = int(round((time.monotonic() - t0) * 1000))
                err_code = "AUTH_REQUIRED" if isinstance(exc, FlowAuthRequiredError) else "QUOTA_LIMIT"
                err_msg = str(exc)
                self.db.update_generation_attempt(
                    attempt_id,
                    status="BLOCKED",
                    duration_ms=elapsed_ms,
                    download_verified=False,
                    error_code=err_code,
                    error_message=err_msg,
                    metadata={
                        "prompt_version": int(prompt_version),
                        "ref_hashes": ref_hashes,
                        "halted": True,
                        "allow_quota_rotation": False,
                    },
                    finished_at=_utc_now(),
                )
                updated_job = self.db.update_generation_job(
                    job_id,
                    status="BLOCKED",
                    error_code=err_code,
                    error_message=err_msg,
                    finished_at=_utc_now(),
                )
                _sync_stage_status(
                    self.db,
                    film_id,
                    stage_name,
                    "BLOCKED",
                    reason=err_code,
                    blocked_reason=err_msg,
                )
                if raise_on_block:
                    raise
                return {
                    "ok": False,
                    "status": "BLOCKED",
                    "deduplicated": False,
                    "reused": False,
                    "halted": True,
                    "error_code": err_code,
                    "error_message": err_msg,
                    "job": updated_job,
                    "attempts": self.db.list_generation_attempts(job_id),
                    "result_path": "",
                    "backoff_delays_sec": backoff_delays,
                }

            except (asyncio.TimeoutError, TimeoutError, DownloadVerificationError, FlowControllerError, McpError, OSError) as exc:
                cand_path.unlink(missing_ok=True)
                elapsed_ms = int(round((time.monotonic() - t0) * 1000))
                if isinstance(exc, (asyncio.TimeoutError, TimeoutError)):
                    last_error_code = "TIMEOUT"
                    last_error_msg = f"Generation attempt timed out after {effective_timeout:.1f}s"
                elif isinstance(exc, DownloadVerificationError):
                    last_error_code = "DOWNLOAD_VERIFICATION_FAILED"
                    last_error_msg = str(exc)
                elif isinstance(exc, McpError):
                    last_error_code = "MCP_TRANSIENT_ERROR"
                    last_error_msg = str(exc)
                else:
                    last_error_code = "TRANSIENT_GENERATION_ERROR"
                    last_error_msg = str(exc)

                has_more = (retry_idx + 1) < effective_max
                delay_sec = 0.0
                if has_more:
                    delay_sec = min(self.max_backoff_sec, self.base_backoff_sec * (2 ** retry_idx))
                    backoff_delays.append(delay_sec)

                self.db.update_generation_attempt(
                    attempt_id,
                    status="FAILED",
                    duration_ms=elapsed_ms,
                    download_verified=False,
                    error_code=last_error_code,
                    error_message=last_error_msg,
                    metadata={
                        "prompt_version": int(prompt_version),
                        "ref_hashes": ref_hashes,
                        "backoff_delay_sec": delay_sec,
                    },
                    finished_at=_utc_now(),
                )
                if has_more and delay_sec > 0:
                    res_sleep = self._sleep_fn(delay_sec)
                    if inspect.isawaitable(res_sleep):
                        await res_sleep

        # Exhausted all retries -> escalate to NEEDS_REVIEW (never silently drop/ignore errors!)
        updated_job = self.db.update_generation_job(
            job_id,
            status="NEEDS_REVIEW",
            error_code=last_error_code or "MAX_RETRIES_EXHAUSTED",
            error_message=last_error_msg or "Generation failed after maximum retry attempts.",
            finished_at=_utc_now(),
        )
        if shot_id is not None:
            try:
                self.db.update_shot(
                    int(shot_id),
                    status="needs_review",
                    error=last_error_msg or "Max generation retries exhausted",
                )
            except KeyError:
                pass
        _sync_stage_status(
            self.db,
            film_id,
            stage_name,
            "NEEDS_REVIEW",
            reason="max_retries_exhausted",
            error_message=last_error_msg,
        )
        return {
            "ok": False,
            "status": "NEEDS_REVIEW",
            "deduplicated": False,
            "reused": False,
            "halted": False,
            "error_code": last_error_code or "MAX_RETRIES_EXHAUSTED",
            "error_message": last_error_msg,
            "job": updated_job,
            "attempts": self.db.list_generation_attempts(job_id),
            "result_path": "",
            "backoff_delays_sec": backoff_delays,
        }
