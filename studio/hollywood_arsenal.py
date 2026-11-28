"""Stage 1 — Hollywood Cinema Arsenal Discovery & D:\\ Storage Guard.

Provides deterministic probing for external D:\\AI_Cinema_Arsenal clones,
D:\\NFL AI vendored packages/tools, installed Python audio/timeline/alignment
libraries, DaVinci Resolve / FFmpeg / Node binaries, disk headroom, and RTX 3050
8GB vs. Colab 16GB+ offload routing.
"""

from __future__ import annotations

import importlib
import importlib.metadata
import os
from pathlib import Path
import shutil
import subprocess
import sys
from typing import Any

__all__ = [
    "AI_CINEMA_ARSENAL_ROOT",
    "DEFAULT_HF_HOME",
    "DEFAULT_TORCH_HOME",
    "DEFAULT_DCTLS_DIR",
    "DEFAULT_ASSET_BANK_DIR",
    "ARSENAL_VENDOR_PKGS",
    "NFL_AI_VENDOR_PKGS",
    "NFL_AI_TOOLS_VENDOR",
    "RESOLVE_DEFAULT_EXE",
    "ensure_vendor_paths",
    "probe_hollywood_arsenal",
]

AI_CINEMA_ARSENAL_ROOT = Path(r"D:\AI_Cinema_Arsenal")
DEFAULT_HF_HOME = AI_CINEMA_ARSENAL_ROOT / "hf_cache"
DEFAULT_TORCH_HOME = AI_CINEMA_ARSENAL_ROOT / "torch_cache"
DEFAULT_DCTLS_DIR = AI_CINEMA_ARSENAL_ROOT / "dctls"
DEFAULT_ASSET_BANK_DIR = AI_CINEMA_ARSENAL_ROOT / "3d_asset_bank"
ARSENAL_VENDOR_PKGS = AI_CINEMA_ARSENAL_ROOT / "vendor_pkgs"

NFL_AI_VENDOR_PKGS = Path(r"D:\NFL AI\vendor_pkgs")
NFL_AI_TOOLS_VENDOR = Path(r"D:\NFL AI\tools\vendor")
RESOLVE_DEFAULT_EXE = Path(r"C:\Program Files\Blackmagic Design\DaVinci Resolve\Resolve.exe")

_ARSENAL_REPOS: dict[str, tuple[Path, str]] = {
    "seed-vc": (AI_CINEMA_ARSENAL_ROOT / "seed-vc", "inference.py"),
    "Kodak2383_Emulation": (DEFAULT_DCTLS_DIR / "Kodak2383_Emulation", "README.md"),
    "lamphouse": (DEFAULT_DCTLS_DIR / "lamphouse", "dctl/Lamphouse.dctl"),
    "LatentSync": (AI_CINEMA_ARSENAL_ROOT / "LatentSync", "predict.py"),
    "LivePortrait": (AI_CINEMA_ARSENAL_ROOT / "LivePortrait", "inference.py"),
    "co-tracker": (AI_CINEMA_ARSENAL_ROOT / "co-tracker", "hubconf.py"),
}

_VENDOR_TOOLS: dict[str, tuple[Path, str]] = {
    "MMAudio": (NFL_AI_TOOLS_VENDOR / "MMAudio", "demo.py"),
    "Practical-RIFE": (NFL_AI_TOOLS_VENDOR / "Practical-RIFE", "inference_video.py"),
    "sam2": (NFL_AI_TOOLS_VENDOR / "sam2", "sam2/__init__.py"),
    "beat_this": (NFL_AI_TOOLS_VENDOR / "beat_this", "beat_this/__init__.py"),
}

_TRACKED_PACKAGES: tuple[tuple[str, str, str], ...] = (
    ("pedalboard", "pedalboard", "pedalboard"),
    ("opentimelineio", "opentimelineio", "OpenTimelineIO"),
    ("whisperx", "whisperx", "whisperx"),
    ("stable_ts", "stable_whisper", "stable-ts"),
    ("pyloudnorm", "pyloudnorm", "pyloudnorm"),
    ("sam2", "sam2", "SAM-2"),
    ("insightface", "insightface", "insightface"),
    ("faster_whisper", "faster_whisper", "faster-whisper"),
    ("onnxruntime", "onnxruntime", "onnxruntime"),
    ("cv2", "cv2", "opencv-python"),
    ("edge_tts", "edge_tts", "edge-tts"),
    ("deepfilternet", "df", "DeepFilterNet"),
)


def ensure_vendor_paths() -> list[str]:
    """Pin HF/Torch caches to D:\\AI_Cinema_Arsenal and append D:\\ vendor_pkgs cleanly."""
    os.environ.setdefault("HF_HOME", str(DEFAULT_HF_HOME))
    os.environ.setdefault("TORCH_HOME", str(DEFAULT_TORCH_HOME))

    for cache_dir in (Path(os.environ["HF_HOME"]), Path(os.environ["TORCH_HOME"])):
        if cache_dir.drive and Path(cache_dir.drive + "\\").exists():
            cache_dir.mkdir(parents=True, exist_ok=True)

    # Append after core site-packages so base torch 2.14+cu130 and cv2 5.0.0 stay primary.
    active_paths: list[str] = []
    for cand in (NFL_AI_VENDOR_PKGS, ARSENAL_VENDOR_PKGS):
        if cand.is_dir():
            cand_str = str(cand)
            if cand_str not in sys.path:
                sys.path.append(cand_str)
            active_paths.append(cand_str)
    return active_paths


def _probe_git_head(repo_dir: Path) -> str | None:
    if not (repo_dir / ".git").exists():
        return None
    try:
        proc = subprocess.run(
            ["git", "-C", str(repo_dir), "rev-parse", "--short", "HEAD"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        if proc.returncode == 0:
            return proc.stdout.strip() or None
    except Exception:
        pass
    return None


def _probe_package(import_name: str, dist_name: str) -> dict[str, Any]:
    info: dict[str, Any] = {
        "available": False,
        "import_name": import_name,
        "dist_name": dist_name,
        "version": None,
        "path": None,
    }
    try:
        mod = importlib.import_module(import_name)
        info["available"] = True
        info["path"] = getattr(mod, "__file__", None)
        ver = getattr(mod, "__version__", None)
        if not ver:
            try:
                ver = importlib.metadata.version(dist_name)
            except importlib.metadata.PackageNotFoundError:
                ver = None
        info["version"] = str(ver) if ver else None
    except Exception as exc:
        info["error"] = f"{type(exc).__name__}: {exc}"
    return info


def _probe_drive_gb(drive_root: str) -> dict[str, float | bool]:
    p = Path(drive_root)
    if not p.exists():
        return {"exists": False, "free_gb": 0.0, "total_gb": 0.0, "used_gb": 0.0}
    usage = shutil.disk_usage(p)
    gib = 1024.0 ** 3
    return {
        "exists": True,
        "free_gb": round(usage.free / gib, 2),
        "total_gb": round(usage.total / gib, 2),
        "used_gb": round(usage.used / gib, 2),
    }


def _probe_gpu_nvidia_smi() -> dict[str, Any]:
    gpu_info: dict[str, Any] = {
        "available": False,
        "name": "",
        "vram_total_mb": 0,
        "vram_free_mb": 0,
        "vram_gb": 0.0,
        "driver_version": "",
        "source": "unavailable",
    }
    smi = shutil.which("nvidia-smi")
    if smi:
        try:
            proc = subprocess.run(
                [
                    smi,
                    "--query-gpu=name,memory.total,memory.free,driver_version",
                    "--format=csv,noheader,nounits",
                ],
                capture_output=True,
                text=True,
                timeout=6,
                check=False,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                line = proc.stdout.strip().splitlines()[0]
                parts = [x.strip() for x in line.split(",")]
                if len(parts) >= 4:
                    total_mb = int(float(parts[1]))
                    free_mb = int(float(parts[2]))
                    gpu_info.update(
                        {
                            "available": True,
                            "name": parts[0],
                            "vram_total_mb": total_mb,
                            "vram_free_mb": free_mb,
                            "vram_gb": round(total_mb / 1024.0, 2),
                            "driver_version": parts[3],
                            "source": "nvidia-smi",
                        }
                    )
                    return gpu_info
        except Exception:
            pass

    try:
        import torch

        if torch.cuda.is_available():
            props = torch.cuda.get_device_properties(0)
            total_mb = int(props.total_memory // (1024 * 1024))
            gpu_info.update(
                {
                    "available": True,
                    "name": props.name,
                    "vram_total_mb": total_mb,
                    "vram_free_mb": total_mb,
                    "vram_gb": round(total_mb / 1024.0, 2),
                    "source": "torch.cuda",
                }
            )
    except Exception:
        pass
    return gpu_info


def _resolve_binary(name: str, explicit_candidates: tuple[Path, ...] = ()) -> dict[str, Any]:
    for cand in explicit_candidates:
        if cand.is_file():
            return {"available": True, "path": str(cand)}
    found = shutil.which(name)
    if found:
        return {"available": True, "path": found}
    return {"available": False, "path": None}


def probe_hollywood_arsenal() -> dict[str, Any]:
    """Probe D:\\AI_Cinema_Arsenal, D:\\NFL AI vendor tools, Python packages, Resolve/FFmpeg, disk & GPU."""
    vendor_paths = ensure_vendor_paths()

    repos: dict[str, Any] = {}
    for key, (repo_path, marker_rel) in _ARSENAL_REPOS.items():
        marker = repo_path / marker_rel
        repos[key] = {
            "path": str(repo_path),
            "exists": repo_path.is_dir(),
            "is_git_repo": (repo_path / ".git").exists(),
            "head_commit": _probe_git_head(repo_path),
            "key_marker_exists": marker.is_file(),
        }

    dctl_files = (
        sorted(
            str(p)
            for p in DEFAULT_DCTLS_DIR.rglob("*.dctl")
            if "templates" not in p.parts and "build" not in p.parts
        )
        if DEFAULT_DCTLS_DIR.is_dir()
        else []
    )

    vendor_tools: dict[str, Any] = {}
    for key, (tool_path, marker_rel) in _VENDOR_TOOLS.items():
        marker = tool_path / marker_rel
        vendor_tools[key] = {
            "path": str(tool_path),
            "exists": tool_path.is_dir(),
            "key_marker_exists": marker.is_file(),
        }

    packages = {
        pkg_key: _probe_package(import_name, dist_name)
        for pkg_key, import_name, dist_name in _TRACKED_PACKAGES
    }

    torch_cuda_available = False
    torch_version = None
    try:
        import torch

        torch_version = str(torch.__version__)
        torch_cuda_available = bool(torch.cuda.is_available())
    except Exception:
        pass

    binaries = {
        "davinci_resolve": _resolve_binary("Resolve", (RESOLVE_DEFAULT_EXE,)),
        "ffmpeg": _resolve_binary("ffmpeg"),
        "ffprobe": _resolve_binary("ffprobe"),
        "node": _resolve_binary("node"),
        "git": _resolve_binary("git"),
    }

    storage = {
        "C": _probe_drive_gb("C:\\"),
        "D": _probe_drive_gb("D:\\"),
    }

    gpu = _probe_gpu_nvidia_smi()
    vram_gb = float(gpu.get("vram_gb") or 0.0)
    is_local_8gb = vram_gb > 0.0 and vram_gb < 14.0
    execution_profile = "LOCAL_RTX3050_8GB" if is_local_8gb else (
        "COLAB_OFFLOAD_16GB_PLUS" if vram_gb == 0.0 else "LOCAL_HIGH_VRAM_16GB_PLUS"
    )
    heavy_offload_profile = "COLAB_OFFLOAD_16GB_PLUS"

    return {
        "arsenal_root": str(AI_CINEMA_ARSENAL_ROOT),
        "env": {
            "HF_HOME": os.environ.get("HF_HOME", ""),
            "TORCH_HOME": os.environ.get("TORCH_HOME", ""),
            "vendor_paths_active": vendor_paths,
        },
        "repos": repos,
        "dctl_files": dctl_files,
        "spatial_asset_bank": {
            "path": str(DEFAULT_ASSET_BANK_DIR),
            "exists": DEFAULT_ASSET_BANK_DIR.is_dir(),
            "verified_blend_count": len(list((DEFAULT_ASSET_BANK_DIR / "verified").rglob("*.blend")))
            if (DEFAULT_ASSET_BANK_DIR / "verified").is_dir()
            else 0,
            "staged_blend_count": len(list((DEFAULT_ASSET_BANK_DIR / "staging").rglob("*.blend")))
            if (DEFAULT_ASSET_BANK_DIR / "staging").is_dir()
            else 0,
        },
        "vendor_tools": vendor_tools,
        "packages": packages,
        "torch": {
            "version": torch_version,
            "cuda_available": torch_cuda_available,
        },
        "binaries": binaries,
        "cpp_build_tools_available": bool(shutil.which("cl")),
        "storage_gb": storage,
        "gpu": gpu,
        "execution_profile": execution_profile,
        "heavy_offload_profile": heavy_offload_profile,
        "offload_recommended_for": ["SeedVR2", "ReCamMaster", "ACE-Step-1.5", "LatentSync"] if is_local_8gb else [],
        "model_routing": {
            "SeedVR2": heavy_offload_profile if is_local_8gb else execution_profile,
            "ReCamMaster": heavy_offload_profile if is_local_8gb else execution_profile,
            "ACE-Step-1.5": heavy_offload_profile if is_local_8gb else execution_profile,
            "SeedVC": execution_profile,
            "LatentSync": heavy_offload_profile if is_local_8gb else execution_profile,
            "LivePortrait": execution_profile,
            "CoTracker": execution_profile,
            "MMAudio": execution_profile,
            "Practical-RIFE": execution_profile,
            "SAM2": execution_profile,
        },
    }
