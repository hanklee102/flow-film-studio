"""1440p / 4K AI Video Upscaling powered by Real-ESRGAN Vulkan NCNN & FFmpeg Lanczos."""

from __future__ import annotations

import hashlib
import logging
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
from typing import Any, Callable
import urllib.request
import zipfile

from .config import DATA_DIR, OUTPUT_DIR, UPSCALE_BIN_DIR
from .hollywood_arsenal import AI_CINEMA_ARSENAL_ROOT, probe_hollywood_arsenal
from .postprod import BT709_VUI_ARGS, _popen_kwargs, find_ffmpeg, find_ffprobe

logger = logging.getLogger("studio.upscale")

DOWNLOAD_URL = (
    "https://github.com/xinntao/Real-ESRGAN/releases/download/v0.2.5.0/"
    "realesrgan-ncnn-vulkan-20220424-windows.zip"
)
DOWNLOAD_SHA256 = "abc02804e17982a3be33675e4d471e91ea374e65b70167abc09e31acb412802d"
MODEL_NAME = "realesr-animevideov3"
DEFAULT_UPSCALER_PROFILE = "cinema_live_action"

UPSCALER_PROFILES: dict[str, dict[str, Any]] = {
    "cinema_live_action": {
        "profile_id": "cinema_live_action",
        "description": (
            "Photorealistic live-action 4K upscaling: prefers SeedVR2 / FlashVSR+ via "
            "hollywood_arsenal offload or realesrgan-x4plus / FFmpeg Lanczos+unsharp fallback. "
            "Never picks anime smoothing models on live-action footage."
        ),
        "preferred_heavy_models": ("SeedVR2", "FlashVSR+"),
        "local_model_candidates": ("realesrgan-x4plus",),
        "forbidden_models": ("realesr-animevideov3", "realesrgan-x4plus-anime"),
        "fallback_backend": "ffmpeg_lanczos_unsharp",
        "default_scale_factor": 4,
    },
    "anime": {
        "profile_id": "anime",
        "description": "Explicit cel-shaded / anime video upscaling profile.",
        "preferred_heavy_models": (),
        "local_model_candidates": ("realesr-animevideov3", "realesrgan-x4plus-anime"),
        "forbidden_models": (),
        "fallback_backend": "ffmpeg_lanczos_unsharp",
        "default_scale_factor": 2,
    },
}

_DOWNLOAD_LOCK = threading.Lock()
_GPU_CHECK_CACHE: bool | None = None

# Aspect ratio string aliases to width/height ratio
ASPECT_RATIOS: dict[str, tuple[int, int]] = {
    "16:9": (16, 9),
    "9:16": (9, 16),
    "1:1": (1, 1),
    "4:3": (4, 3),
    "3:4": (3, 4),
    "21:9": (21, 9),
}

# Standard base dimensions by resolution
BASE_HEIGHTS: dict[str, int] = {
    "720p": 720,
    "720": 720,
    "1080p": 1080,
    "1080": 1080,
    "1440p": 1440,
    "1440": 1440,
    "2k": 1440,
    "4k": 2160,
    "2160p": 2160,
    "2160": 2160,
}


def size_for(ratio_size: str | tuple[int, int], res: str = "1080p") -> tuple[int, int]:
    """Calculate target (width, height) for a given aspect ratio or source size and resolution.

    Ensures dimensions are even integers required for H.264 video encoding.
    """
    res_clean = str(res or "1080p").strip().lower()
    base_h = BASE_HEIGHTS.get(res_clean, 1080)

    if isinstance(ratio_size, str):
        ratio_key = ratio_size.strip().lower()
        if ratio_key in ASPECT_RATIOS:
            rw, rh = ASPECT_RATIOS[ratio_key]
        elif ":" in ratio_key:
            parts = ratio_key.split(":")
            try:
                rw, rh = int(parts[0]), int(parts[1])
            except ValueError:
                rw, rh = 16, 9
        elif "x" in ratio_key:
            parts = ratio_key.split("x")
            try:
                rw, rh = int(parts[0]), int(parts[1])
            except ValueError:
                rw, rh = 16, 9
        else:
            rw, rh = 16, 9
    elif isinstance(ratio_size, (tuple, list)) and len(ratio_size) >= 2:
        rw, rh = int(ratio_size[0]), int(ratio_size[1])
    else:
        rw, rh = 16, 9

    if rw <= 0 or rh <= 0:
        rw, rh = 16, 9

    aspect = rw / rh

    if aspect >= 1.0:
        # Landscape or square: pin height to base_h
        target_h = base_h
        target_w = int(round(target_h * aspect / 2.0)) * 2
    else:
        # Portrait (e.g. 9:16 Shorts/TikTok): pin width to base_h
        target_w = base_h
        target_h = int(round(target_w / aspect / 2.0)) * 2

    return target_w, target_h


def exe_path() -> Path | None:
    """Find the path to the Real-ESRGAN Vulkan executable, or None if not installed."""
    candidate_direct = UPSCALE_BIN_DIR / "realesrgan-ncnn-vulkan.exe"
    if candidate_direct.is_file():
        return candidate_direct

    # Search subdirectories in UPSCALE_BIN_DIR (in case extracted inside a folder)
    if UPSCALE_BIN_DIR.is_dir():
        for p in UPSCALE_BIN_DIR.glob("**/realesrgan-ncnn-vulkan.exe"):
            if p.is_file():
                return p

    # Check system PATH
    sys_exe = shutil.which("realesrgan-ncnn-vulkan") or shutil.which("realesrgan-ncnn-vulkan.exe")
    if sys_exe:
        p = Path(sys_exe).resolve()
        if p.is_file():
            return p

    return None


def ready() -> bool:
    """Check if Real-ESRGAN Vulkan executable is installed and ready."""
    return exe_path() is not None


def check_gpu() -> bool:
    """Check if a compatible Vulkan / discrete GPU is present on the system."""
    global _GPU_CHECK_CACHE
    if _GPU_CHECK_CACHE is not None:
        return _GPU_CHECK_CACHE

    # 1) If Real-ESRGAN binary is already available, test run it with -g -1
    bin_path = exe_path()
    if bin_path is not None:
        try:
            kw = _popen_kwargs()
            res = subprocess.run(
                [str(bin_path), "-g", "-1"],
                timeout=5,
                check=False,
                **kw,
            )
            # Real-ESRGAN returns 0 or prints help/device info on valid Vulkan driver
            if res.returncode == 0 or "vkEnumeratePhysicalDevices" not in (res.stderr or ""):
                _GPU_CHECK_CACHE = True
                return True
        except Exception:
            pass

    # 2) Check nvidia-smi
    try:
        kw = _popen_kwargs()
        res = subprocess.run(
            ["nvidia-smi"],
            timeout=5,
            check=False,
            **kw,
        )
        if res.returncode == 0:
            _GPU_CHECK_CACHE = True
            return True
    except Exception:
        pass

    # 3) Check system environment or assume fallback
    _GPU_CHECK_CACHE = False
    return False


def _has_realesrgan_model_files(re_bin: Path | None, model_name: str, scale: int = 4) -> bool:
    if re_bin is None:
        return False
    models_dir = re_bin.parent / "models"
    if not models_dir.is_dir():
        return False
    candidates = [
        (models_dir / f"{model_name}.param", models_dir / f"{model_name}.bin"),
        (models_dir / f"{model_name}-x{scale}.param", models_dir / f"{model_name}-x{scale}.bin"),
    ]
    return any(p.is_file() and b.is_file() for p, b in candidates)


def resolve_upscaler_profile(
    profile: str = DEFAULT_UPSCALER_PROFILE,
    *,
    prefer_offload: bool = False,
    target_width: int = 3840,
    target_height: int = 2160,
) -> dict[str, Any]:
    """Resolve safe upscaling backend & model for the requested content profile.

    Never selects `realesr-animevideov3` under `cinema_live_action`.
    """
    norm = str(profile or DEFAULT_UPSCALER_PROFILE).strip().lower()
    if norm in {"live_action", "cinema", "photorealistic", "cinema_live_action"}:
        norm = "cinema_live_action"
    if norm not in UPSCALER_PROFILES:
        raise ValueError(f"Unknown upscaler profile '{profile}'. Allowed: {sorted(UPSCALER_PROFILES)}")

    spec = UPSCALER_PROFILES[norm]
    re_bin = exe_path()
    gpu_ok = check_gpu()

    try:
        arsenal = probe_hollywood_arsenal()
    except Exception:
        arsenal = {"execution_profile": "UNKNOWN", "model_routing": {}}

    exec_profile = str(arsenal.get("execution_profile") or "UNKNOWN")
    routing = dict(arsenal.get("model_routing") or {})

    chosen_local_model: str | None = None
    chosen_scale = int(spec["default_scale_factor"])
    if re_bin is not None and re_bin.is_file() and gpu_ok:
        for cand in spec["local_model_candidates"]:
            cand_scale = 4 if cand == "realesrgan-x4plus" else (2 if target_width <= 2560 and target_height <= 1440 else 4)
            if _has_realesrgan_model_files(re_bin, cand, cand_scale):
                chosen_local_model = cand
                chosen_scale = cand_scale
                break

    if chosen_local_model is not None:
        backend = "realesrgan_vulkan"
        model_name = chosen_local_model
    else:
        backend = "ffmpeg_lanczos_unsharp"
        model_name = "ffmpeg_lanczos_unsharp"
        chosen_scale = 1

    if model_name in spec["forbidden_models"]:
        raise RuntimeError(f"Safety violation: forbidden model '{model_name}' selected for profile '{norm}'.")

    heavy_models = list(spec["preferred_heavy_models"])
    heavy_routing = {hm: routing.get(hm, "COLAB_OFFLOAD_16GB_PLUS") for hm in heavy_models}
    selected_engine = (
        heavy_models[0]
        if (prefer_offload and heavy_models and heavy_routing.get(heavy_models[0]) == "COLAB_OFFLOAD_16GB_PLUS")
        else model_name
    )

    return {
        "profile": norm,
        "backend": backend,
        "model_name": model_name,
        "selected_engine": selected_engine,
        "scale_factor": chosen_scale,
        "preferred_heavy_models": heavy_models,
        "heavy_model_routing": heavy_routing,
        "execution_profile": exec_profile,
        "gpu_available": bool(gpu_ok),
        "realesrgan_ready": bool(re_bin is not None and re_bin.is_file()),
        "forbidden_models": list(spec["forbidden_models"]),
    }


def status() -> dict[str, Any]:
    """Return status of Real-ESRGAN binary, GPU availability, and directory."""
    ep = exe_path()
    is_ready = ep is not None and ep.is_file()
    gpu_ok = check_gpu()
    cinema_prof = resolve_upscaler_profile(DEFAULT_UPSCALER_PROFILE)

    return {
        "ready": bool(is_ready),
        "exe_path": str(ep) if ep else None,
        "gpu_available": bool(gpu_ok),
        "model_name": MODEL_NAME,
        "default_profile": DEFAULT_UPSCALER_PROFILE,
        "profiles": sorted(UPSCALER_PROFILES.keys()),
        "cinema_live_action_profile": cinema_prof,
        "dir": str(UPSCALE_BIN_DIR),
        "download_url": DOWNLOAD_URL,
    }


def ensure(
    progress: Callable[[int, int], None] | None = None,
    cancel: Callable[[], bool] | None = None,
) -> Path:
    """Ensure Real-ESRGAN Vulkan binary is downloaded and ready. Returns executable Path."""
    existing = exe_path()
    if existing and existing.is_file():
        return existing

    with _DOWNLOAD_LOCK:
        existing = exe_path()
        if existing and existing.is_file():
            return existing

        UPSCALE_BIN_DIR.mkdir(parents=True, exist_ok=True)
        zip_path = UPSCALE_BIN_DIR / "realesrgan.zip"
        tmp_zip = UPSCALE_BIN_DIR / "realesrgan.zip.downloading"

        logger.info("Downloading Real-ESRGAN Vulkan from %s", DOWNLOAD_URL)
        req = urllib.request.Request(
            DOWNLOAD_URL,
            headers={"User-Agent": "FlowFilmStudio-Upscaler/1.0"},
        )

        try:
            with urllib.request.urlopen(req, timeout=45) as resp:
                total_size = int(resp.headers.get("Content-Length") or 0)
                downloaded = 0
                hasher = hashlib.sha256()

                with open(tmp_zip, "wb") as f:
                    while True:
                        if cancel and cancel():
                            raise InterruptedError("Real-ESRGAN download cancelled")
                        chunk = resp.read(65536)
                        if not chunk:
                            break
                        f.write(chunk)
                        hasher.update(chunk)
                        downloaded += len(chunk)
                        if progress and total_size > 0:
                            progress(downloaded, total_size)

                actual_sha = hasher.hexdigest().lower()
                if DOWNLOAD_SHA256 and actual_sha != DOWNLOAD_SHA256.lower():
                    logger.warning(
                        "Real-ESRGAN SHA256 difference: got %s, expected %s",
                        actual_sha,
                        DOWNLOAD_SHA256,
                    )

                if tmp_zip.exists():
                    tmp_zip.replace(zip_path)

            logger.info("Extracting %s into %s...", zip_path.name, UPSCALE_BIN_DIR)
            with zipfile.ZipFile(zip_path, "r") as z:
                z.extractall(UPSCALE_BIN_DIR)

            if zip_path.is_file():
                try:
                    zip_path.unlink()
                except OSError:
                    pass

        except Exception:
            if tmp_zip.exists():
                try:
                    tmp_zip.unlink()
                except OSError:
                    pass
            raise

        found = exe_path()
        if not found or not found.is_file():
            raise FileNotFoundError(
                f"Real-ESRGAN binary not found after extracting {DOWNLOAD_URL}"
            )

        return found


def _upscale_temp_dir() -> Path | None:
    """Pin large 4K PNG upscale frame dumps strictly to D:\\AI_Cinema_Arsenal\\cache\\postprod_tmp (protect C:\\)."""
    cand = AI_CINEMA_ARSENAL_ROOT / "cache" / "postprod_tmp"
    if cand.drive and Path(cand.drive + "\\").exists():
        cand.mkdir(parents=True, exist_ok=True)
        return cand
    return None


def _probe_source_fps_str(src_p: Path) -> str:
    """Probe exact video stream FPS from `src_p` (fallback 24) so AI frame re-mux never alters speed."""
    try:
        res = subprocess.run(
            [
                find_ffprobe(),
                "-v",
                "error",
                "-select_streams",
                "v:0",
                "-show_entries",
                "stream=avg_frame_rate,r_frame_rate",
                "-of",
                "csv=p=0",
                str(src_p),
            ],
            text=True,
            timeout=15,
            check=False,
            **_popen_kwargs(),
        )
        out_s = res.stdout.decode("utf-8", errors="ignore") if isinstance(res.stdout, bytes) else str(res.stdout or "")
        if res.returncode == 0 and out_s.strip():
            for token in out_s.strip().splitlines()[0].split(","):
                tok = token.strip()
                if "/" in tok:
                    num, den = tok.split("/", 1)
                    if float(den or 0) > 0 and float(num or 0) > 0:
                        val = float(num) / float(den)
                        if 1.0 <= val <= 240.0:
                            return f"{val:.6f}".rstrip("0").rstrip(".")
                elif tok:
                    val = float(tok)
                    if 1.0 <= val <= 240.0:
                        return f"{val:.6f}".rstrip("0").rstrip(".")
    except Exception:
        pass
    return "24"


def upscale_segment(
    src: str | Path,
    start: float = 0.0,
    dur: float = 4.0,
    W: int = 1920,
    H: int = 1080,
    blend: float = 0.7,
    out_path: str | Path | None = None,
    *,
    profile: str = DEFAULT_UPSCALER_PROFILE,
    model_name: str | None = None,
) -> Path:
    """Upscale video segment [start..start+dur] to WxH using profile-safe AI upscaling + Lanczos blend.

    Defaults to `cinema_live_action` (never `realesr-animevideov3` on live-action footage).
    Falls back to high-grade FFmpeg Lanczos + unsharp filter when Vulkan GPU, weights, or binary is absent.
    """
    src_p = Path(src).resolve()
    if not src_p.is_file():
        raise FileNotFoundError(f"Source video file not found: {src_p}")

    # Ensure even dimensions
    target_w = int(W) if int(W) % 2 == 0 else int(W) + 1
    target_h = int(H) if int(H) % 2 == 0 else int(H) + 1

    resolved = resolve_upscaler_profile(profile, target_width=target_w, target_height=target_h)
    active_model = str(model_name or resolved["model_name"])
    if active_model in resolved["forbidden_models"]:
        raise ValueError(
            f"Model '{active_model}' is forbidden under upscaler profile '{resolved['profile']}'."
        )

    if out_path:
        out_p = Path(out_path).resolve()
    else:
        out_p = OUTPUT_DIR / f"upscaled_{src_p.stem}_{target_w}x{target_h}_{int(start)}_{int(dur)}.mp4"

    out_p.parent.mkdir(parents=True, exist_ok=True)
    ffmpeg_bin = find_ffmpeg()
    kw = _popen_kwargs()

    # Attempt Real-ESRGAN AI Upscale + Lanczos Blend if profile selected realesrgan_vulkan
    re_bin = exe_path()
    use_ai = bool(
        resolved["backend"] == "realesrgan_vulkan"
        and re_bin is not None
        and re_bin.is_file()
        and check_gpu()
        and active_model != "ffmpeg_lanczos_unsharp"
    )

    if use_ai and re_bin is not None:
        try:
            src_fps_str = _probe_source_fps_str(src_p)
            tmp_base = _upscale_temp_dir()
            with tempfile.TemporaryDirectory(prefix="upscale_", dir=str(tmp_base) if tmp_base else None) as tmp_dir:
                tmp_path = Path(tmp_dir)
                in_frames_dir = tmp_path / "in"
                out_frames_dir = tmp_path / "out"
                in_frames_dir.mkdir(parents=True, exist_ok=True)
                out_frames_dir.mkdir(parents=True, exist_ok=True)

                audio_file = tmp_path / "audio.aac"

                # 1) Extract audio from segment
                cmd_audio = [
                    ffmpeg_bin,
                    "-y",
                    "-ss",
                    f"{start:.3f}",
                    "-t",
                    f"{dur:.3f}",
                    "-i",
                    str(src_p),
                    "-vn",
                    "-c:a",
                    "copy",
                    str(audio_file),
                ]
                subprocess.run(cmd_audio, check=False, **kw)

                # 2) Extract frames from segment
                frame_pattern = str(in_frames_dir / "f_%06d.png")
                cmd_frames = [
                    ffmpeg_bin,
                    "-y",
                    "-ss",
                    f"{start:.3f}",
                    "-t",
                    f"{dur:.3f}",
                    "-i",
                    str(src_p),
                    "-qscale:v",
                    "1",
                    frame_pattern,
                ]
                subprocess.run(cmd_frames, check=True, **kw)

                # Determine Real-ESRGAN scale factor (realesrgan-x4plus is strictly 4x)
                scale_factor = 4 if active_model == "realesrgan-x4plus" else (2 if target_w <= 2560 else 4)

                # 3) Run Real-ESRGAN NCNN Vulkan
                cmd_re = [
                    str(re_bin),
                    "-i",
                    str(in_frames_dir),
                    "-o",
                    str(out_frames_dir),
                    "-n",
                    active_model,
                    "-s",
                    str(scale_factor),
                    "-f",
                    "png",
                ]
                proc_re = subprocess.run(cmd_re, check=False, **kw)

                if proc_re.returncode == 0 and any(out_frames_dir.iterdir()):
                    # 4) Blend Real-ESRGAN output (blend weight) with Lanczos (1-blend weight)
                    ai_frame_pattern = str(out_frames_dir / "f_%06d.png")
                    blend_clamped = max(0.0, min(1.0, float(blend)))
                    lanczos_weight = round(1.0 - blend_clamped, 3)

                    # Complex filter:
                    # [0:v] AI frames -> scale to target_w:target_h
                    # [1:v] Original video segment -> scale to target_w:target_h with lanczos
                    # [ai][lan] blend=all_expr='A*0.7+B*0.3'
                    filter_complex = (
                        f"[0:v]scale={target_w}:{target_h}[ai];"
                        f"[1:v]scale={target_w}:{target_h}:flags=lanczos[lan];"
                        f"[ai][lan]blend=all_expr='A*{blend_clamped:.2f}+B*{lanczos_weight:.2f}',"
                        "format=yuv420p,setparams=range=tv:colorspace=bt709:color_primaries=bt709:color_trc=bt709[v]"
                    )

                    cmd_blend = [
                        ffmpeg_bin,
                        "-y",
                        "-framerate",
                        src_fps_str,
                        "-i",
                        ai_frame_pattern,
                        "-ss",
                        f"{start:.3f}",
                        "-t",
                        f"{dur:.3f}",
                        "-i",
                        str(src_p),
                    ]
                    if audio_file.is_file() and audio_file.stat().st_size > 0:
                        cmd_blend.extend(["-i", str(audio_file)])

                    cmd_blend.extend([
                        "-filter_complex",
                        filter_complex,
                        "-map",
                        "[v]",
                    ])

                    if audio_file.is_file() and audio_file.stat().st_size > 0:
                        cmd_blend.extend(["-map", "2:a", "-c:a", "aac", "-b:a", "256k"])
                    else:
                        cmd_blend.extend(["-an"])

                    cmd_blend.extend([
                        "-c:v",
                        "libx264",
                        "-preset",
                        "fast",
                        "-crf",
                        "16",
                        "-pix_fmt",
                        "yuv420p",
                        *BT709_VUI_ARGS,
                        str(out_p),
                    ])
                    proc_blend = subprocess.run(cmd_blend, check=False, **kw)
                    if proc_blend.returncode == 0 and out_p.is_file() and out_p.stat().st_size > 0:
                        logger.info("Real-ESRGAN AI upscale completed successfully: %s", out_p)
                        return out_p
        except Exception as e:
            logger.warning("Real-ESRGAN upscale pipeline encountered an issue, falling back to Lanczos: %s", e)

    # High-Grade FFmpeg Lanczos + unsharp fallback with explicit BT.709 VUI color tags
    logger.info("Running high-grade FFmpeg Lanczos + unsharp scaling to %dx%d on %s", target_w, target_h, src_p)
    vf_chain = (
        f"scale={target_w}:{target_h}:flags=lanczos,unsharp=5:5:0.8:5:5:0.0,"
        "format=yuv420p,setparams=range=tv:colorspace=bt709:color_primaries=bt709:color_trc=bt709"
    )

    cmd_fallback = [
        ffmpeg_bin,
        "-y",
        "-ss",
        f"{start:.3f}",
        "-t",
        f"{dur:.3f}",
        "-i",
        str(src_p),
        "-vf",
        vf_chain,
        "-c:v",
        "libx264",
        "-preset",
        "fast",
        "-crf",
        "16",
        "-pix_fmt",
        "yuv420p",
        *BT709_VUI_ARGS,
        "-c:a",
        "aac",
        "-b:a",
        "256k",
        str(out_p),
    ]

    res = subprocess.run(cmd_fallback, check=False, **kw)
    if res.returncode != 0 or not out_p.is_file() or out_p.stat().st_size == 0:
        # Retry with minimal arguments (still BT.709 tagged)
        cmd_minimal = [
            ffmpeg_bin,
            "-y",
            "-i",
            str(src_p),
            "-vf",
            f"scale={target_w}:{target_h},format=yuv420p,setparams=range=tv:colorspace=bt709:color_primaries=bt709:color_trc=bt709",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            *BT709_VUI_ARGS,
            str(out_p),
        ]
        subprocess.run(cmd_minimal, check=True, **kw)

    return out_p
