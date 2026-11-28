"""Stage 3 — Hardware-Aware Hollywood Surgical Repair Dispatchers & Defect Planner.

Routes surgical repairs across local RTX 3050 (8GB VRAM) execution and
`COLAB_OFFLOAD_16GB_PLUS` job manifests (`D:\\AI_Cinema_Arsenal\\` + `D:\\NFL AI\\tools\\vendor\\`):
- `repair_shot_lipsync`: LatentSync / MuseTalk (Colab 16GB+ offload on 8GB RTX 3050, or local audio mux).
- `unfreeze_static_shot`: LivePortrait (when weights/deps ready) or deterministic subpixel
  micro-drift + subtle breathing-zoom FFmpeg render dropping `near_still_ratio` cleanly.
- `bridge_splice_with_rife`: Practical-RIFE PyTorch optical-flow splice bridging (or FFmpeg
  `minterpolate` fallback) with automatic `CUTAWAY_OR_REACTION_INSERT` flag when jump >= 3.0x.
- `recapture_camera_trajectory`: ReCamMaster + CoTracker3 camera trajectory recapture via
  `COLAB_OFFLOAD_16GB_PLUS` job manifest on 8GB RTX 3050.
- `build_surgical_repair_plan`: deterministic Stage 2 defect -> surgical repair / `REGEN_REQUIRED` planner.
"""

from __future__ import annotations

from datetime import datetime, timezone
import importlib.util
import json
import math
from pathlib import Path
import subprocess
import sys
import tempfile
from typing import Any, Mapping, Sequence

import cv2
import numpy as np

from .hollywood_arsenal import (
    AI_CINEMA_ARSENAL_ROOT,
    NFL_AI_TOOLS_VENDOR,
    ensure_vendor_paths,
    probe_hollywood_arsenal,
)
from .hollywood_qa import detect_freeze_and_jumpcuts
from .postprod import BT709_VUI_ARGS, _popen_kwargs, find_ffmpeg
from .upscale import resolve_upscaler_profile

__all__ = [
    "LATENTSYNC_DIR",
    "LIVEPORTRAIT_DIR",
    "COTRACKER_DIR",
    "PRACTICAL_RIFE_DIR",
    "REPAIR_ACTION_MAP",
    "repair_shot_lipsync",
    "unfreeze_static_shot",
    "bridge_splice_with_rife",
    "recapture_camera_trajectory",
    "build_surgical_repair_plan",
]

LATENTSYNC_DIR = AI_CINEMA_ARSENAL_ROOT / "LatentSync"
LIVEPORTRAIT_DIR = AI_CINEMA_ARSENAL_ROOT / "LivePortrait"
COTRACKER_DIR = AI_CINEMA_ARSENAL_ROOT / "co-tracker"
PRACTICAL_RIFE_DIR = NFL_AI_TOOLS_VENDOR / "Practical-RIFE"

REPAIR_ACTION_MAP: dict[str, dict[str, Any]] = {
    "REVERSED_DOLLY_FOREGROUND_GROWTH": {
        "action": "RECAPTURE_CAMERA_TRAJECTORY",
        "dispatcher": "recapture_camera_trajectory",
        "engine": "ReCamMaster",
        "fallback_engine": "REGEN_WITH_DOLLY_OUT_CONSTRAINT",
        "execution_profile": "COLAB_OFFLOAD_16GB_PLUS",
        "regen_required": False,
    },
    "FROZEN_SHOT_DETECTED": {
        "action": "UNFREEZE_STATIC_SHOT",
        "dispatcher": "unfreeze_static_shot",
        "engine": "LivePortrait|ffmpeg_micro_drift",
        "execution_profile": "LOCAL_RTX3050_8GB",
        "regen_required": False,
    },
    "SPLICE_JUMPCUT_DETECTED": {
        "action": "BRIDGE_SPLICE_WITH_RIFE",
        "dispatcher": "bridge_splice_with_rife",
        "engine": "Practical-RIFE|ffmpeg_minterpolate",
        "execution_profile": "LOCAL_RTX3050_8GB",
        "regen_required": False,
    },
    "CROWD_TELEPORT_DETECTED": {
        "action": "REGEN_REQUIRED",
        "dispatcher": None,
        "engine": "MuseVideo_SceneCrowdLock",
        "execution_profile": "REGEN_REQUIRED",
        "regen_required": True,
        "reason": (
            "Semantic crowd/wedding-guest absence vs presence cannot be reliably inpainted across "
            "shots; lock SceneSpec.crowd_state and regenerate non-conforming shots."
        ),
    },
    "CROWD_CONTINUITY_CONFLICT": {
        "action": "REGEN_REQUIRED",
        "dispatcher": None,
        "engine": "MuseVideo_SceneCrowdLock",
        "execution_profile": "REGEN_REQUIRED",
        "regen_required": True,
        "reason": "Intra-scene prompt/action crowd conflict requires SceneSpec.crowd_state lock and shot regeneration.",
    },
    "CROWD_POLICY_CONFLICT": {
        "action": "REGEN_REQUIRED",
        "dispatcher": None,
        "engine": "MuseVideo_SceneCrowdLock",
        "execution_profile": "REGEN_REQUIRED",
        "regen_required": True,
        "reason": "Prompt crowd directive conflicted with SceneSpec.crowd_state; recompile prompt and regenerate.",
    },
    "CONTENT_WORD_DRIFT": {
        "action": "REGEN_REQUIRED",
        "dispatcher": "repair_shot_lipsync",
        "engine": "MuseVideo_Or_SeedVC_LatentSync",
        "execution_profile": "COLAB_OFFLOAD_16GB_PLUS",
        "regen_required": True,
        "reason": (
            "Semantic content-word substitution (e.g. 'There's' -> 'It's') requires exact dialogue "
            "regeneration or Seed-VC audio replacement + LatentSync lip-reanimation."
        ),
    },
    "LIPSYNC": {
        "action": "REPAIR_SHOT_LIPSYNC",
        "dispatcher": "repair_shot_lipsync",
        "engine": "LatentSync|MuseTalk",
        "execution_profile": "COLAB_OFFLOAD_16GB_PLUS",
        "regen_required": False,
    },
    "LOW_RESOLUTION": {
        "action": "UPSCALE_4K_CINEMA_LIVE_ACTION",
        "dispatcher": "studio.upscale.upscale_segment",
        "engine": "SeedVR2|realesrgan-x4plus",
        "execution_profile": "COLAB_OFFLOAD_16GB_PLUS",
        "regen_required": False,
    },
}

_RIFE_MODEL_CACHE: Any | None = None


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _resolve_hardware_context() -> dict[str, Any]:
    ensure_vendor_paths()
    try:
        arsenal = probe_hollywood_arsenal()
    except Exception:
        arsenal = {
            "execution_profile": "LOCAL_RTX3050_8GB",
            "heavy_offload_profile": "COLAB_OFFLOAD_16GB_PLUS",
            "gpu": {"available": False, "vram_gb": 0.0, "name": ""},
            "torch": {"cuda_available": False},
            "repos": {},
            "vendor_tools": {},
        }
    vram_gb = float((arsenal.get("gpu") or {}).get("vram_gb") or 0.0)
    cuda_ok = bool((arsenal.get("torch") or {}).get("cuda_available"))
    exec_prof = str(arsenal.get("execution_profile") or "LOCAL_RTX3050_8GB")
    heavy_prof = str(arsenal.get("heavy_offload_profile") or "COLAB_OFFLOAD_16GB_PLUS")
    return {
        "arsenal": arsenal,
        "vram_gb": vram_gb,
        "cuda_available": cuda_ok,
        "execution_profile": exec_prof,
        "heavy_offload_profile": heavy_prof,
        "is_low_vram_8gb": exec_prof == "LOCAL_RTX3050_8GB" or (0.0 < vram_gb < 14.0),
    }


def _manifest_path_for(out_path: Path | str) -> Path:
    p = Path(out_path)
    if p.suffix.lower() == ".json":
        return p
    return p.with_suffix(".colab_offload.json")


def _write_json_file(path: Path, payload: Mapping[str, Any]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return path


def _repair_temp_dir() -> Path | None:
    """Keep surgical repair temp buffers strictly on D:\\AI_Cinema_Arsenal\\cache\\postprod_tmp (protect C:\\)."""
    cand = AI_CINEMA_ARSENAL_ROOT / "cache" / "postprod_tmp"
    if cand.drive and Path(cand.drive + "\\").exists():
        cand.mkdir(parents=True, exist_ok=True)
        return cand
    return None


def _encode_frames_with_source_audio(
    frames_bgr: Sequence[np.ndarray],
    fps: float,
    src_clip: Path,
    out_path: Path,
) -> Path:
    """Encode BGR frames to BT.709 H.264 MP4 while preserving source clip audio when present."""
    if not frames_bgr:
        raise ValueError("Cannot encode empty frame sequence.")
    h, w = frames_bgr[0].shape[:2]
    even_w = w if w % 2 == 0 else w - 1
    even_h = h if h % 2 == 0 else h - 1
    ffmpeg_bin = find_ffmpeg()
    out_path.parent.mkdir(parents=True, exist_ok=True)

    tmp_base = _repair_temp_dir()
    with tempfile.TemporaryDirectory(prefix="hollywood_rep_", dir=str(tmp_base) if tmp_base else None) as td:
        tmp_vid = Path(td) / "video_only.mp4"
        cmd_raw = [
            ffmpeg_bin,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-nostats",
            "-f",
            "rawvideo",
            "-vcodec",
            "rawvideo",
            "-pix_fmt",
            "bgr24",
            "-s",
            f"{even_w}x{even_h}",
            "-r",
            f"{fps:.6f}",
            "-i",
            "-",
            "-vf",
            "format=yuv420p,setparams=range=tv:colorspace=bt709:color_primaries=bt709:color_trc=bt709",
            "-c:v",
            "libx264",
            "-preset",
            "fast",
            "-crf",
            "16",
            "-pix_fmt",
            "yuv420p",
            *BT709_VUI_ARGS,
            str(tmp_vid),
        ]
        popen_extra: dict[str, Any] = {}
        pk = _popen_kwargs()
        if "creationflags" in pk:
            popen_extra["creationflags"] = pk["creationflags"]
        proc = subprocess.Popen(
            cmd_raw,
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            **popen_extra,
        )
        assert proc.stdin is not None
        try:
            for fr in frames_bgr:
                crop = fr[:even_h, :even_w]
                if not crop.flags["C_CONTIGUOUS"]:
                    crop = np.ascontiguousarray(crop)
                proc.stdin.write(crop.tobytes())
            proc.stdin.close()
        except Exception:
            proc.kill()
            raise
        stderr_bytes = proc.stderr.read() if proc.stderr else b""
        rc = proc.wait(timeout=180)
        if rc != 0 or not tmp_vid.is_file():
            err = stderr_bytes.decode("utf-8", errors="ignore")
            raise RuntimeError(f"FFmpeg video encode failed (rc={rc}): {err}")

        # Mux original audio stream cleanly if present
        cmd_mux = [
            ffmpeg_bin,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(tmp_vid),
            "-i",
            str(src_clip),
            "-map",
            "0:v:0",
            "-map",
            "1:a?",
            "-c:v",
            "copy",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-shortest",
            str(out_path),
        ]
        mux_res = subprocess.run(cmd_mux, check=False, text=True, timeout=180, **_popen_kwargs())
        if mux_res.returncode != 0 or not out_path.is_file() or out_path.stat().st_size == 0:
            # Fallback to video-only copy if source clip has incompatible audio or no audio
            cmd_vid_only = [
                ffmpeg_bin,
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-i",
                str(tmp_vid),
                "-c:v",
                "copy",
                "-an",
                str(out_path),
            ]
            subprocess.run(cmd_vid_only, check=True, timeout=120, **_popen_kwargs())
    return out_path


def _read_all_frames(clip_path: Path) -> tuple[list[np.ndarray], float]:
    cap = cv2.VideoCapture(str(clip_path))
    if not cap.isOpened():
        raise RuntimeError(f"Failed to open video clip: {clip_path}")
    fps = float(cap.get(cv2.CAP_PROP_FPS) or 24.0)
    if fps <= 1.0 or fps > 240.0:
        fps = 24.0
    frames: list[np.ndarray] = []
    try:
        while True:
            ok, fr = cap.read()
            if not ok or fr is None:
                break
            frames.append(fr)
    finally:
        cap.release()
    if not frames:
        raise RuntimeError(f"Clip contains zero readable frames: {clip_path}")
    return frames, fps


def repair_shot_lipsync(
    clip_path: Path | str,
    audio_wav: Path | str,
    out_path: Path | str,
    backend: str = "auto",
    *,
    guidance_scale: float = 2.0,
    inference_steps: int = 20,
    seed: int = 0,
) -> dict[str, Any]:
    """Repair lip-sync via LatentSync / MuseTalk or emit COLAB_OFFLOAD_16GB_PLUS manifest on RTX 3050 8GB."""
    hw = _resolve_hardware_context()
    clip_p = Path(clip_path)
    aud_p = Path(audio_wav)
    out_p = Path(out_path)
    b_norm = str(backend or "auto").strip().lower()

    unet_ckpt = LATENTSYNC_DIR / "checkpoints" / "latentsync_unet.pt"
    infer_script = LATENTSYNC_DIR / "scripts" / "inference.py"
    weights_ready = unet_ckpt.is_file() and infer_script.is_file()

    # Lightweight explicit FFmpeg audio-track swap when caller only needs clean audio alignment
    if b_norm == "ffmpeg_audio_mux":
        if not clip_p.is_file():
            raise FileNotFoundError(f"Source video not found: {clip_p}")
        if not aud_p.is_file():
            raise FileNotFoundError(f"Audio WAV not found: {aud_p}")
        out_p.parent.mkdir(parents=True, exist_ok=True)
        cmd = [
            find_ffmpeg(),
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(clip_p),
            "-i",
            str(aud_p),
            "-map",
            "0:v:0",
            "-map",
            "1:a:0",
            "-c:v",
            "copy",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-shortest",
            str(out_p),
        ]
        subprocess.run(cmd, check=True, timeout=180, **_popen_kwargs())
        return {
            "status": "REPAIRED_LOCAL",
            "backend_selected": "ffmpeg_audio_mux",
            "execution_profile": hw["execution_profile"],
            "hardware_profile": hw["execution_profile"],
            "offload_required": False,
            "out_path": str(out_p),
            "manifest_path": None,
            "weights_ready": weights_ready,
        }

    can_run_local = (
        b_norm in {"auto", "latentsync"}
        and weights_ready
        and hw["cuda_available"]
        and hw["vram_gb"] >= 14.0
    )

    if can_run_local:
        out_p.parent.mkdir(parents=True, exist_ok=True)
        cmd = [
            sys.executable,
            "-m",
            "scripts.inference",
            "--unet_config_path",
            "configs/unet/stage2.yaml",
            "--inference_ckpt_path",
            "checkpoints/latentsync_unet.pt",
            "--guidance_scale",
            str(guidance_scale),
            "--inference_steps",
            str(inference_steps),
            "--video_path",
            str(clip_p.resolve()),
            "--audio_path",
            str(aud_p.resolve()),
            "--video_out_path",
            str(out_p.resolve()),
            "--seed",
            str(seed),
        ]
        proc = subprocess.run(
            cmd,
            cwd=str(LATENTSYNC_DIR),
            capture_output=True,
            text=True,
            timeout=600,
            check=False,
        )
        if proc.returncode == 0 and out_p.is_file() and out_p.stat().st_size > 0:
            return {
                "status": "REPAIRED_LOCAL",
                "backend_selected": "LatentSync",
                "execution_profile": hw["execution_profile"],
                "hardware_profile": hw["execution_profile"],
                "offload_required": False,
                "out_path": str(out_p),
                "manifest_path": None,
                "weights_ready": True,
            }

    target_engine = "MuseTalk" if b_norm == "musetalk" else "LatentSync"
    reason = (
        f"Local GPU is {hw['execution_profile']} ({hw['vram_gb']} GB VRAM) or LatentSync UNet weights "
        f"({unet_ckpt}) are not downloaded; LatentSync/MuseTalk diffusion lip-sync offloads cleanly to Colab >=16GB VRAM."
    )
    manifest = {
        "schema_version": "1.0.0",
        "job_type": "LIPSYNC_SURGICAL_REPAIR",
        "created_at": _utc_now(),
        "execution_profile": hw["heavy_offload_profile"],
        "hardware_profile": hw["execution_profile"],
        "vram_gb_detected": hw["vram_gb"],
        "min_vram_gb_required": 16,
        "target_engine": target_engine,
        "alternative_engine": "MuseTalk" if target_engine == "LatentSync" else "LatentSync",
        "local_repo_path": str(LATENTSYNC_DIR),
        "local_repo_present": LATENTSYNC_DIR.is_dir(),
        "local_weights_ready": weights_ready,
        "offload_reason": reason,
        "inputs": {
            "clip_path": str(clip_p),
            "audio_wav": str(aud_p),
            "clip_exists": clip_p.is_file(),
            "audio_exists": aud_p.is_file(),
        },
        "output_target": str(out_p),
        "params": {
            "unet_config_path": "configs/unet/stage2.yaml",
            "inference_ckpt_path": "checkpoints/latentsync_unet.pt",
            "guidance_scale": float(guidance_scale),
            "inference_steps": int(inference_steps),
            "seed": int(seed),
        },
        "colab_command": (
            f"python -m scripts.inference --unet_config_path configs/unet/stage2.yaml "
            f"--inference_ckpt_path checkpoints/latentsync_unet.pt --guidance_scale {guidance_scale} "
            f"--inference_steps {inference_steps} --video_path \"{clip_p}\" "
            f"--audio_path \"{aud_p}\" --video_out_path \"{out_p}\""
        ),
    }
    m_path = _write_json_file(_manifest_path_for(out_p), manifest)
    return {
        "status": "OFFLOAD_MANIFEST_WRITTEN",
        "backend_selected": target_engine,
        "execution_profile": hw["heavy_offload_profile"],
        "hardware_profile": hw["execution_profile"],
        "offload_required": True,
        "out_path": str(out_p),
        "manifest_path": str(m_path),
        "weights_ready": weights_ready,
        "offload_spec": manifest,
    }


def unfreeze_static_shot(
    clip_path: Path | str,
    out_path: Path | str,
    backend: str = "auto",
    *,
    motion_strength: float = 1.0,
    freeze_diff_thresh: float = 0.35,
) -> dict[str, Any]:
    """Unfreeze a static/frozen shot via LivePortrait or deterministic subpixel micro-drift + breathing zoom."""
    hw = _resolve_hardware_context()
    clip_p = Path(clip_path)
    out_p = Path(out_path)
    b_norm = str(backend or "auto").strip().lower()

    liveportrait_ckpt_dir = LIVEPORTRAIT_DIR / "pretrained_weights"
    lp_weights_ready = liveportrait_ckpt_dir.is_dir() and (
        any(liveportrait_ckpt_dir.rglob("*.pth")) or any(liveportrait_ckpt_dir.rglob("*.onnx"))
    )
    lp_deps_ready = importlib.util.find_spec("tyro") is not None

    if b_norm in {"colab_offload", "liveportrait_offload"}:
        manifest = {
            "schema_version": "1.0.0",
            "job_type": "UNFREEZE_LIVE_PORTRAIT",
            "created_at": _utc_now(),
            "execution_profile": hw["heavy_offload_profile"],
            "hardware_profile": hw["execution_profile"],
            "target_engine": "LivePortrait",
            "local_repo_path": str(LIVEPORTRAIT_DIR),
            "local_weights_ready": lp_weights_ready,
            "inputs": {"clip_path": str(clip_p), "clip_exists": clip_p.is_file()},
            "output_target": str(out_p),
            "driving_templates_dir": str(LIVEPORTRAIT_DIR / "assets" / "examples" / "driving"),
        }
        m_path = _write_json_file(_manifest_path_for(out_p), manifest)
        return {
            "status": "OFFLOAD_MANIFEST_WRITTEN",
            "backend_selected": "LivePortrait",
            "execution_profile": hw["heavy_offload_profile"],
            "hardware_profile": hw["execution_profile"],
            "offload_required": True,
            "out_path": str(out_p),
            "manifest_path": str(m_path),
            "offload_spec": manifest,
        }

    if not clip_p.is_file():
        raise FileNotFoundError(f"Source video clip not found: {clip_p}")

    before_qa = detect_freeze_and_jumpcuts(clip_p, freeze_diff_thresh=freeze_diff_thresh)

    # Attempt local LivePortrait only when explicitly viable with pretrained_weights + tyro + CUDA
    if (
        b_norm in {"auto", "liveportrait"}
        and (LIVEPORTRAIT_DIR / "inference.py").is_file()
        and lp_weights_ready
        and lp_deps_ready
        and hw["cuda_available"]
    ):
        driving_pkl = LIVEPORTRAIT_DIR / "assets" / "examples" / "driving" / "d1.pkl"
        if driving_pkl.is_file():
            out_p.parent.mkdir(parents=True, exist_ok=True)
            proc = subprocess.run(
                [
                    sys.executable,
                    str(LIVEPORTRAIT_DIR / "inference.py"),
                    "-s",
                    str(clip_p.resolve()),
                    "-d",
                    str(driving_pkl),
                    "-o",
                    str(out_p.parent.resolve()),
                ],
                cwd=str(LIVEPORTRAIT_DIR),
                capture_output=True,
                text=True,
                timeout=300,
                check=False,
            )
            if proc.returncode == 0 and out_p.is_file() and out_p.stat().st_size > 0:
                after_qa = detect_freeze_and_jumpcuts(out_p, freeze_diff_thresh=freeze_diff_thresh)
                return {
                    "status": "REPAIRED_LOCAL",
                    "backend_selected": "LivePortrait",
                    "execution_profile": hw["execution_profile"],
                    "hardware_profile": hw["execution_profile"],
                    "offload_required": False,
                    "out_path": str(out_p),
                    "liveportrait_weights_ready": lp_weights_ready,
                    "before_qa": before_qa,
                    "after_qa": after_qa,
                }

    # Deterministic local subpixel Lissajous micro-drift + subtle breathing zoom.
    # Circular phase pairing (sin dx, cos dy) keeps consecutive frame velocity constant and non-zero
    # across the entire clip so near_still_ratio drops cleanly without jump-cut spikes.
    frames, fps = _read_all_frames(clip_p)
    n_frames = len(frames)
    h, w = frames[0].shape[:2]
    strength = max(0.35, float(motion_strength))

    # Measure spatial gradient density once to adapt subtle motion amplitude cleanly across resolutions
    gray0 = cv2.cvtColor(frames[0], cv2.COLOR_BGR2GRAY).astype(np.float32)
    grad_mag = float(np.mean(np.abs(cv2.Sobel(gray0, cv2.CV_32F, 1, 0, ksize=3)) + np.abs(cv2.Sobel(gray0, cv2.CV_32F, 0, 1, ksize=3))))
    is_flat_frame = grad_mag < 0.8

    # Scale micro-drift cleanly with resolution while keeping edge crop <= ~2%
    amp_x = max(4.5, w * 0.0045) * strength
    amp_y = max(3.5, h * 0.0045) * strength
    if grad_mag < 12.0 and not is_flat_frame:
        amp_x *= 1.5
        amp_y *= 1.5
    omega = 2.0 * math.pi / max(28.0, min(42.0, float(n_frames) * 0.65))
    zoom_base = 1.022 if grad_mag >= 12.0 else 1.028

    warped_frames: list[np.ndarray] = []
    cx = w * 0.5
    cy = h * 0.5
    for idx, fr in enumerate(frames):
        theta = omega * idx
        dx = amp_x * math.sin(theta)
        dy = amp_y * math.cos(theta)
        zoom = zoom_base + 0.008 * strength * math.sin(0.5 * theta)
        mat = np.array(
            [
                [zoom, 0.0, (1.0 - zoom) * cx + dx],
                [0.0, zoom, (1.0 - zoom) * cy + dy],
            ],
            dtype=np.float32,
        )
        warped = cv2.warpAffine(fr, mat, (w, h), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT_101)
        if is_flat_frame:
            # Ultra-gentle deterministic breathing exposure fallback only on completely solid frames
            delta_luma = 1.25 * math.sin(theta)
            warped = np.clip(warped.astype(np.float32) + delta_luma, 0.0, 255.0).astype(np.uint8)
        warped_frames.append(warped)

    _encode_frames_with_source_audio(warped_frames, fps, clip_p, out_p)
    after_qa = detect_freeze_and_jumpcuts(out_p, freeze_diff_thresh=freeze_diff_thresh)

    return {
        "status": "REPAIRED_LOCAL",
        "backend_selected": "ffmpeg_micro_drift",
        "execution_profile": hw["execution_profile"],
        "hardware_profile": hw["execution_profile"],
        "offload_required": False,
        "out_path": str(out_p),
        "liveportrait_repo_present": LIVEPORTRAIT_DIR.is_dir(),
        "liveportrait_weights_ready": lp_weights_ready,
        "visual_warning": (
            "LIVEPORTRAIT_WEIGHTS_MISSING_USED_SUBPIXEL_DRIFT"
            if not lp_weights_ready
            else "LIVEPORTRAIT_FALLBACK_SUBPIXEL_DRIFT"
        ),
        "before_qa": before_qa,
        "after_qa": after_qa,
    }


def _load_practical_rife_model() -> Any | None:
    """Load Practical-RIFE HDv3 flow model locally without polluting global sys.path."""
    global _RIFE_MODEL_CACHE
    if _RIFE_MODEL_CACHE is not None:
        return _RIFE_MODEL_CACHE

    flownet_pkl = PRACTICAL_RIFE_DIR / "train_log" / "flownet.pkl"
    rife_py = PRACTICAL_RIFE_DIR / "train_log" / "RIFE_HDv3.py"
    if not (flownet_pkl.is_file() and rife_py.is_file()):
        return None

    saved_sys_path = list(sys.path)
    try:
        import torch

        if not torch.cuda.is_available():
            # CPU inference works too if needed, though prefer CUDA when available
            pass
        rife_str = str(PRACTICAL_RIFE_DIR)
        if rife_str not in sys.path:
            sys.path.insert(0, rife_str)
        from train_log.RIFE_HDv3 import Model  # type: ignore

        model = Model()
        model.load_model(str(PRACTICAL_RIFE_DIR / "train_log"), -1)
        model.eval()
        _RIFE_MODEL_CACHE = model
        return model
    except Exception:
        return None
    finally:
        sys.path[:] = saved_sys_path


def _rife_interpolate_pair(model: Any, bgr_a: np.ndarray, bgr_b: np.ndarray, timestep: float) -> np.ndarray:
    import torch
    import torch.nn.functional as F

    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    rgb_a = cv2.cvtColor(bgr_a, cv2.COLOR_BGR2RGB)
    rgb_b = cv2.cvtColor(bgr_b, cv2.COLOR_BGR2RGB)
    h, w = rgb_a.shape[:2]

    ten_a = torch.from_numpy(rgb_a).to(device).permute(2, 0, 1).unsqueeze(0).float().div(255.0)
    ten_b = torch.from_numpy(rgb_b).to(device).permute(2, 0, 1).unsqueeze(0).float().div(255.0)

    ph = ((h - 1) // 64 + 1) * 64
    pw = ((w - 1) // 64 + 1) * 64
    pad = (0, pw - w, 0, ph - h)
    ten_a_p = F.pad(ten_a, pad)
    ten_b_p = F.pad(ten_b, pad)

    with torch.no_grad():
        mid = model.inference(ten_a_p, ten_b_p, timestep=float(timestep))
    mid_crop = mid[0, :, :h, :w].clamp(0.0, 1.0).mul(255.0).byte().permute(1, 2, 0).cpu().numpy()
    return cv2.cvtColor(mid_crop, cv2.COLOR_RGB2BGR)


def _normalize_excision_times(excisions_sec: Sequence[Any] | None) -> list[float]:
    times: list[float] = []
    if not excisions_sec:
        return times
    for item in excisions_sec:
        if isinstance(item, (tuple, list)) and item:
            times.append(float(item[0]))
        elif isinstance(item, Mapping) and ("start_sec" in item or "start" in item):
            times.append(float(item.get("start_sec", item.get("start", 0.0))))
        elif isinstance(item, (int, float)):
            times.append(float(item))
    return times


def bridge_splice_with_rife(
    clip_path: Path | str,
    excisions_sec: Sequence[Any] | None,
    out_path: Path | str,
    backend: str = "auto",
    *,
    bridge_half_window_frames: int = 2,
    jump_ratio_thresh: float = 3.0,
) -> dict[str, Any]:
    """Bridge splice jump-cuts via Practical-RIFE optical flow (or FFmpeg minterpolate fallback).

    Flags `CUTAWAY_OR_REACTION_INSERT` recommendation whenever measured jump delta >= 3.0x.
    """
    hw = _resolve_hardware_context()
    clip_p = Path(clip_path)
    out_p = Path(out_path)
    if not clip_p.is_file():
        raise FileNotFoundError(f"Source video clip not found: {clip_p}")

    b_norm = str(backend or "auto").strip().lower()
    before_qa = detect_freeze_and_jumpcuts(clip_p, jump_ratio_thresh=jump_ratio_thresh)
    jump_ratio = float(before_qa.get("jump_ratio") or 0.0)
    cutaway_recommended = bool(
        jump_ratio >= float(jump_ratio_thresh) or before_qa.get("splice_jumpcut_detected")
    )
    recommendations = ["CUTAWAY_OR_REACTION_INSERT"] if cutaway_recommended else []
    recommendation = "CUTAWAY_OR_REACTION_INSERT" if cutaway_recommended else "SMOOTH_BRIDGE_APPLIED"

    frames, fps = _read_all_frames(clip_p)
    n_frames = len(frames)

    excision_starts = _normalize_excision_times(excisions_sec)
    splice_frames: list[int] = sorted(
        {
            max(2, min(n_frames - 3, int(round(t * fps))))
            for t in excision_starts
            if n_frames >= 6
        }
    )
    if before_qa.get("splice_jumpcut_detected") and n_frames >= 6:
        peak_idx = int(before_qa.get("max_diff_frame_index") or (n_frames // 2))
        peak_idx = max(2, min(n_frames - 3, peak_idx))
        if all(abs(peak_idx - sf) > 3 for sf in splice_frames):
            splice_frames.append(peak_idx)
    if not splice_frames and n_frames >= 6:
        splice_frames = [max(2, min(n_frames - 3, n_frames // 2))]

    rife_model = _load_practical_rife_model() if b_norm in {"auto", "practical_rife", "rife"} else None

    if rife_model is not None and b_norm in {"auto", "practical_rife", "rife"}:
        out_frames = list(frames)
        half = max(1, int(bridge_half_window_frames))
        for sf in splice_frames:
            a_idx = max(0, sf - half)
            b_idx = min(n_frames - 1, sf + half + 1)
            span = b_idx - a_idx
            if span <= 1:
                continue
            anchor_a = frames[a_idx]
            anchor_b = frames[b_idx]
            for step in range(1, span):
                t = step / float(span)
                out_frames[a_idx + step] = _rife_interpolate_pair(rife_model, anchor_a, anchor_b, t)
        _encode_frames_with_source_audio(out_frames, fps, clip_p, out_p)
        backend_used = "Practical-RIFE"
    else:
        # FFmpeg optical-flow minterpolate transition bridge fallback
        ffmpeg_bin = find_ffmpeg()
        out_p.parent.mkdir(parents=True, exist_ok=True)
        vf = f"minterpolate=fps={fps:.3f}:mi_mode=mci:mc_mode=aobmc:me_mode=bidir:vsbmc=1"
        cmd = [
            ffmpeg_bin,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(clip_p),
            "-vf",
            vf,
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
            "copy",
            str(out_p),
        ]
        res = subprocess.run(cmd, check=False, text=True, timeout=240, **_popen_kwargs())
        if res.returncode != 0 or not out_p.is_file() or out_p.stat().st_size == 0:
            # Blend-based local transition fallback if minterpolate fails
            out_frames = list(frames)
            half = max(1, int(bridge_half_window_frames))
            for sf in splice_frames:
                a_idx = max(0, sf - half)
                b_idx = min(n_frames - 1, sf + half + 1)
                span = b_idx - a_idx
                for step in range(1, span):
                    t = step / float(span)
                    out_frames[a_idx + step] = cv2.addWeighted(
                        frames[a_idx], 1.0 - t, frames[b_idx], t, 0.0
                    )
            _encode_frames_with_source_audio(out_frames, fps, clip_p, out_p)
        backend_used = "ffmpeg_minterpolate"

    after_qa = detect_freeze_and_jumpcuts(out_p, jump_ratio_thresh=jump_ratio_thresh)
    return {
        "status": "REPAIRED_LOCAL",
        "backend_selected": backend_used,
        "execution_profile": hw["execution_profile"],
        "hardware_profile": hw["execution_profile"],
        "offload_required": False,
        "practical_rife_ready": (PRACTICAL_RIFE_DIR / "train_log" / "flownet.pkl").is_file(),
        "out_path": str(out_p),
        "splice_frames_bridged": splice_frames,
        "excisions_sec": list(excisions_sec or []),
        "cutaway_recommended": cutaway_recommended,
        "recommendation": recommendation,
        "recommendations": recommendations,
        "before_qa": before_qa,
        "after_qa": after_qa,
    }


def recapture_camera_trajectory(
    clip_path: Path | str,
    target_movement_id: str,
    out_path: Path | str,
    *,
    backend: str = "auto",
    use_cotracker_conditioning: bool = True,
) -> dict[str, Any]:
    """Route camera trajectory recapture (e.g. reversed dolly_out fix) to ReCamMaster via Colab offload."""
    hw = _resolve_hardware_context()
    clip_p = Path(clip_path)
    out_p = Path(out_path)

    movement_spec: dict[str, Any] = {"movement_id": str(target_movement_id)}
    try:
        from .cinematography import get_movement

        mv = get_movement(str(target_movement_id))
        movement_spec = {
            "movement_id": mv.movement_id,
            "category": mv.category,
            "execution_domain": mv.execution_domain,
            "qa_validation_criteria": dict(mv.qa_validation_criteria),
        }
    except Exception:
        pass

    cotracker_ready = (COTRACKER_DIR / "hubconf.py").is_file()
    manifest = {
        "schema_version": "1.0.0",
        "job_type": "CAMERA_TRAJECTORY_RECAPTURE",
        "created_at": _utc_now(),
        "execution_profile": hw["heavy_offload_profile"],
        "hardware_profile": hw["execution_profile"],
        "vram_gb_detected": hw["vram_gb"],
        "min_vram_gb_required": 16,
        "target_engine": "ReCamMaster",
        "conditioning_engine": "CoTracker3" if use_cotracker_conditioning else None,
        "cotracker_repo_path": str(COTRACKER_DIR),
        "cotracker_repo_present": cotracker_ready,
        "offload_reason": (
            f"ReCamMaster multi-view camera recapture requires >=16GB VRAM "
            f"(host profile is {hw['execution_profile']}, {hw['vram_gb']} GB VRAM)."
        ),
        "inputs": {
            "clip_path": str(clip_p),
            "clip_exists": clip_p.is_file(),
            "target_movement_id": str(target_movement_id),
        },
        "movement_spec": movement_spec,
        "output_target": str(out_p),
        "fallback_policy": (
            "If ReCamMaster offload is skipped, lock start-to-end framing regression in prompt "
            "compiler and regenerate clip under REGEN_REQUIRED."
        ),
    }
    m_path = _write_json_file(_manifest_path_for(out_p), manifest)
    return {
        "status": "OFFLOAD_MANIFEST_WRITTEN",
        "backend_selected": "ReCamMaster",
        "execution_profile": hw["heavy_offload_profile"],
        "hardware_profile": hw["execution_profile"],
        "offload_required": True,
        "out_path": str(out_p),
        "manifest_path": str(m_path),
        "cotracker_repo_present": cotracker_ready,
        "offload_spec": manifest,
    }


def _match_defect_rule(code: str) -> dict[str, Any]:
    norm = str(code or "").strip().upper()
    if norm in REPAIR_ACTION_MAP:
        return dict(REPAIR_ACTION_MAP[norm])
    if norm.startswith("LIPSYNC"):
        return dict(REPAIR_ACTION_MAP["LIPSYNC"])
    if "REVERSED_DOLLY" in norm or "FOREGROUND_GROWTH" in norm:
        return dict(REPAIR_ACTION_MAP["REVERSED_DOLLY_FOREGROUND_GROWTH"])
    if "FROZEN" in norm:
        return dict(REPAIR_ACTION_MAP["FROZEN_SHOT_DETECTED"])
    if "JUMPCUT" in norm or "SPLICE" in norm:
        return dict(REPAIR_ACTION_MAP["SPLICE_JUMPCUT_DETECTED"])
    if "CROWD" in norm:
        return dict(REPAIR_ACTION_MAP["CROWD_TELEPORT_DETECTED"])
    if "WORD_DRIFT" in norm or "CONTENT_WORD" in norm:
        return dict(REPAIR_ACTION_MAP["CONTENT_WORD_DRIFT"])
    if "RESOLUTION" in norm or "4K" in norm or "UPSCALE" in norm:
        return dict(REPAIR_ACTION_MAP["LOW_RESOLUTION"])
    return {
        "action": "REGEN_REQUIRED",
        "dispatcher": None,
        "engine": "manual_review_or_regen",
        "execution_profile": "REGEN_REQUIRED",
        "regen_required": True,
        "reason": f"Unmapped Stage 2 defect '{norm}' routed safely to REGEN_REQUIRED.",
    }


def _extract_findings_from_report(stage2_report: Any) -> list[dict[str, Any]]:
    if isinstance(stage2_report, (str, Path)):
        raw = json.loads(Path(stage2_report).read_text(encoding="utf-8"))
    elif isinstance(stage2_report, list):
        raw = {"findings": stage2_report}
    elif isinstance(stage2_report, Mapping):
        raw = dict(stage2_report)
    else:
        raise TypeError("stage2_report must be a dict/Mapping, list of findings, or JSON file path.")

    extracted: list[dict[str, Any]] = []
    if isinstance(raw.get("findings"), list):
        for item in raw["findings"]:
            if isinstance(item, Mapping):
                extracted.append(dict(item))
        if extracted:
            return extracted

    # Normalize evaluate_hollywood_gates() or ad-hoc Stage 2 defect dictionaries
    for sc_id, crep in (raw.get("crowd_reports") or {}).items():
        if not isinstance(crep, Mapping):
            continue
        for code in crep.get("issue_codes") or []:
            extracted.append(
                {
                    "defect_code": str(code),
                    "scene_id": str(sc_id),
                    "shot_id": str(sc_id),
                    "details": "; ".join(crep.get("issues") or []),
                    "metrics": {
                        "min_background_count": crep.get("min_background_count"),
                        "max_background_count": crep.get("max_background_count"),
                        "crowd_jump": crep.get("crowd_jump"),
                    },
                }
            )
        for iss in crep.get("issues") or []:
            if isinstance(iss, Mapping) and iss.get("code"):
                extracted.append(
                    {
                        "defect_code": str(iss["code"]),
                        "scene_id": str(sc_id),
                        "shot_id": str(iss.get("shot_id") or sc_id),
                        "details": str(iss.get("message") or ""),
                    }
                )

    for shot_id, trep in (raw.get("temporal_reports") or {}).items():
        if not isinstance(trep, Mapping):
            continue
        for code in trep.get("issue_codes") or []:
            extracted.append(
                {
                    "defect_code": str(code),
                    "shot_id": str(shot_id),
                    "clip_path": trep.get("clip_path"),
                    "details": "; ".join(trep.get("issues") or []),
                    "metrics": {
                        "near_still_ratio": trep.get("near_still_ratio"),
                        "jump_ratio": trep.get("jump_ratio"),
                        "max_diff_frame_index": trep.get("max_diff_frame_index"),
                    },
                }
            )

    for item_id, wrep in (raw.get("word_drift_reports") or {}).items():
        if not isinstance(wrep, Mapping):
            continue
        for code in wrep.get("issue_codes") or []:
            extracted.append(
                {
                    "defect_code": str(code),
                    "shot_id": str(item_id),
                    "details": "; ".join(wrep.get("issues") or []),
                    "metrics": {
                        "normalized_similarity": wrep.get("normalized_similarity"),
                        "substitutions": wrep.get("substitutions"),
                    },
                }
            )

    for shot_id, crep in (raw.get("camera_reports") or {}).items():
        if not isinstance(crep, Mapping):
            continue
        if crep.get("status") == "FAIL":
            issues_str = "; ".join(crep.get("issues") or [])
            code = "REVERSED_DOLLY_FOREGROUND_GROWTH" if "REVERSED_DOLLY" in issues_str else "CAMERA_MOTION_MISMATCH"
            extracted.append(
                {
                    "defect_code": code,
                    "shot_id": str(shot_id),
                    "clip_path": (crep.get("measured_metrics") or {}).get("clip_path"),
                    "expected_movement_id": crep.get("expected_movement_id"),
                    "details": issues_str,
                    "metrics": dict(crep.get("measured_metrics") or {}),
                }
            )

    if not extracted and raw.get("issue_codes"):
        for code in raw["issue_codes"]:
            extracted.append(
                {
                    "defect_code": str(code),
                    "shot_id": str(raw.get("shot_id") or "UNSPECIFIED"),
                    "scene_id": raw.get("scene_id"),
                    "clip_path": raw.get("clip_path"),
                    "details": str(raw.get("details") or ""),
                    "metrics": dict(raw.get("metrics") or {}),
                }
            )
    return extracted


def build_surgical_repair_plan(
    stage2_report: Mapping[str, Any] | Sequence[Mapping[str, Any]] | Path | str,
    out_plan_json: Path | str | None = None,
) -> dict[str, Any]:
    """Deterministically map Stage 2 QA defects into surgical repairs, Colab offloads, or REGEN_REQUIRED."""
    hw = _resolve_hardware_context()
    upscale_prof = resolve_upscaler_profile(
        "cinema_live_action",
        prefer_offload=hw["is_low_vram_8gb"],
        target_width=3840,
        target_height=2160,
    )

    findings = _extract_findings_from_report(stage2_report)
    actions: list[dict[str, Any]] = []
    colab_offload_jobs: list[dict[str, Any]] = []
    local_repair_jobs: list[dict[str, Any]] = []
    regen_required_shots: list[str] = []
    summary_by_action: dict[str, int] = {}
    summary_by_profile: dict[str, int] = {}

    # Stable deterministic sort order
    sorted_findings = sorted(
        findings,
        key=lambda f: (
            str(f.get("defect_code") or f.get("code") or ""),
            str(f.get("scene_id") or ""),
            str(f.get("shot_id") or ""),
        ),
    )

    for idx, f in enumerate(sorted_findings, start=1):
        code = str(f.get("defect_code") or f.get("code") or "UNKNOWN_DEFECT").strip()
        shot_id = str(f.get("shot_id") or f.get("scene_id") or f"ITEM_{idx}")
        scene_id = str(f.get("scene_id") or (shot_id.split("_")[0] if "_" in shot_id else ""))
        metrics = dict(f.get("metrics") or {})
        rule = _match_defect_rule(code)

        action_name = str(rule["action"])
        exec_prof = str(rule["execution_profile"])
        engine = str(rule["engine"])
        recommendations: list[str] = []

        if code.upper() == "LOW_RESOLUTION":
            engine = str(upscale_prof["selected_engine"])
            exec_prof = (
                hw["heavy_offload_profile"]
                if hw["is_low_vram_8gb"]
                else hw["execution_profile"]
            )
            recommendations.append(
                f"Use cinema_live_action profile ({engine}); forbidden: {upscale_prof['forbidden_models']}"
            )

        if "JUMPCUT" in code.upper():
            jump_ratio = float(metrics.get("jump_ratio") or f.get("jump_ratio") or 0.0)
            if jump_ratio >= 3.0 or jump_ratio == 0.0:
                recommendations.append("CUTAWAY_OR_REACTION_INSERT")

        if code.upper() == "REVERSED_DOLLY_FOREGROUND_GROWTH":
            recommendations.append(
                f"Target movement: {f.get('expected_movement_id') or 'dolly_out'}; fallback to REGEN_REQUIRED if ReCamMaster offload skipped."
            )

        entry: dict[str, Any] = {
            "repair_id": f"REP_{idx:03d}",
            "defect_code": code,
            "shot_id": shot_id,
            "scene_id": scene_id,
            "clip_path": f.get("clip_path"),
            "action": action_name,
            "dispatcher": rule.get("dispatcher"),
            "engine": engine,
            "execution_profile": exec_prof,
            "regen_required": bool(rule.get("regen_required")),
            "reason": rule.get("reason") or f.get("details") or "",
            "recommendations": recommendations,
            "metrics": metrics,
        }
        actions.append(entry)
        summary_by_action[action_name] = summary_by_action.get(action_name, 0) + 1
        summary_by_profile[exec_prof] = summary_by_profile.get(exec_prof, 0) + 1

        if entry["regen_required"] and shot_id not in regen_required_shots:
            regen_required_shots.append(shot_id)
        if exec_prof == "COLAB_OFFLOAD_16GB_PLUS":
            colab_offload_jobs.append(entry)
        elif exec_prof != "REGEN_REQUIRED":
            local_repair_jobs.append(entry)

    plan: dict[str, Any] = {
        "schema_version": "1.0.0",
        "generated_at": _utc_now(),
        "hardware_profile": hw["execution_profile"],
        "heavy_offload_profile": hw["heavy_offload_profile"],
        "upscaler_profile": upscale_prof,
        "total_findings": len(actions),
        "summary_by_action": summary_by_action,
        "summary_by_execution_profile": summary_by_profile,
        "regen_required_shots": regen_required_shots,
        "colab_offload_jobs": colab_offload_jobs,
        "local_repair_jobs": local_repair_jobs,
        "actions": actions,
    }
    if out_plan_json is not None:
        _write_json_file(Path(out_plan_json), plan)
        plan["out_plan_json"] = str(out_plan_json)
    return plan
