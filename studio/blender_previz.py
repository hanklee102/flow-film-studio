"""Blender 4.2 Headless Pure-Abstract-Greybox 3D Previz & Camera/Motion Video-Ref Engine.

Implements the verified Hybrid PA 1 / PA 3 Blender -> Muse workflow inside `flow_film_studio`:
1. Pure Abstract Greybox 100% procedural 3D set generation (floor + 4 walls + architectural
   window/door/table blocks + 3-layer foreground parallax blocks + 180-deg axis line +
   mannequins with front/back orientation for FM-18 occlusion & basic mobile_staging blocking).
2. Full Katz P5 & 74-movement emotional camera solver (focal length 24-105mm, camera levels,
   dutch roll, speed curves, emotion-scaled breathing handheld, Optical Coupling).
3. Multi-pass headless Blender 4.2.8 output with strict `D:\\` containment (0 bytes written to
   `C:\\` / `%APPDATA%\\Blender Foundation`):
   - `00_previz/annotated/*.mp4` + `stills/*_annotated_t0.png` (grid, 180-deg axis, color-coded
     mannequins, HUD telemetry bar for Human EP & Dept 4 `4.1 visual-qa` review).
   - `00_previz/clean/*.mp4` (zero text, zero grid, zero axis lines — neutral greybox spatial
     geometry + directional Key Light + clean camera motion guide for Muse).
   - `00_previz/depth/*.mp4` (normalized grayscale Z-depth/Mist camera & spatial guide for Muse
     A/B comparison — zero color bleed).
   - `00_previz/stills/<shot_id>_t0.png` & `_tend.png` (used by automatic PA 3 fallback).
   - `00_previz/previz_contact_sheet.png` & `00_previz/previz_manifest.json` (SHA-256 sealed).
4. Q4 Aggressive Storyboard Cut Router (~75-85% Step 2B reduction): keeps photoreal Step 2B PNGs
   only for per-scene Axis A / Axis B Scene Anchors + legible prop-text / state-change shots;
   routes the remaining ~80% to `blender_video_ref` (PA 1) or auto-falls back to
   `blender_guided_storyboard` (PA 3).
5. Gate 4 Optical-Flow Camera Match + CIE L*a*b* Scene Anchor Color Match + Greybox-Bleed Check.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import time
from typing import Any, Mapping, Sequence

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from .cinematography.movement_registry import CAMERA_MOVEMENT_REGISTRY, get_movement

__all__ = [
    "DEFAULT_BLENDER_EXE",
    "DEFAULT_BLENDER_CACHE_ROOT",
    "BLENDER_VIDEO_REF_MODES",
    "SELECTIVE_BLENDER_SHOT_SIZES",
    "STATIC_OR_MICRO_MOVEMENTS",
    "PRECISION_CAMERA_MOTION_TOKENS",
    "LOCKED_FRAME_CHECKLIST_ITEMS",
    "CLIP_DECISION_OPTIONS",
    "ShotRouteDecision",
    "PrevizRoutingReport",
    "CharacterWorldAnchor",
    "build_scene_blocking_map",
    "BlenderShot3DSpec",
    "BlenderPrevizConfig",
    "BlenderPrevizError",
    "build_contained_blender_env",
    "find_blender_executable",
    "check_blender_available",
    "shot_requires_blender",
    "classify_storyboard_routes",
    "classify_selective_blender_routes",
    "build_geometry_rescue_spec",
    "compile_shot_3d_spec",
    "compile_plan_to_3d_specs",
    "audit_previz_geometry_safety",
    "compile_blender_camera_motion_prose",
    "build_muse_pa3_storyboard_prompt",
    "build_locked_frame_qc_checklist",
    "validate_locked_frame_i2v_payload",
    "build_locked_frame_i2v_prompt",
    "inspect_locked_frame_video_clip",
    "build_blender_render_script",
    "render_blender_previz_batch",
    "build_previz_contact_sheet",
    "evaluate_blender_video_ref_adherence",
    "build_ab_probe_manifest",
    "PBRCameraAngleSpec",
    "PBRMultiAngleSetSpec",
    "select_location_3d_route",
    "build_pbr_cycles_set_script",
    "render_pbr_multi_angle_set",
    "build_single_angle_pixel_lock_jobs",
]

DEFAULT_BLENDER_EXE: Path = Path(r"D:\NFL AI\tools\blender\blender-4.2.8-windows-x64\blender.exe")
DEFAULT_BLENDER_CACHE_ROOT: Path = Path(r"D:\AI_Cinema_Arsenal\cache\blender_previz_env")

BLENDER_VIDEO_REF_MODES: frozenset[str] = frozenset(
    {"i2v_first_frame", "blender_clean_mp4", "blender_depth_mp4"}
)

_PROP_TEXT_OR_STATE_PATTERNS: tuple[str, ...] = (
    r"\bphone\b",
    r"\bsmartphone\b",
    r"\bscreen\b",
    r"\bsms\b",
    r"\btext message\b",
    r"\blaptop\b",
    r"\bmonitor\b",
    r"\bdocument\b",
    r"\bcontract\b",
    r"\bdossier\b",
    r"\bfolder\b",
    r"\bledger\b",
    r"\bmanifest\b",
    r"\bletter\b",
    r"\bnewspaper\b",
    r"\bwatch\b",
    r"\bclock\b",
    r"\btime(?:stamp)?\b",
    r"\bsign(?:age|board)?\b",
    r"\bplaque\b",
    r"\bcertificate\b",
    r"\bcheck\b",
    r"\breceipt\b",
    r"\bspill(?:ed|s|ing)?\b",
    r"\bstain(?:ed|s)?\b",
    r"\bshatter(?:ed|s)?\b",
    r"\bburn(?:ing|ed|t)?\b",
    r"\bblood(?:y|ied)?\b",
    r"\btorn\b",
    r"\bcostume\s+change\b",
    r"\bwardrobe\s+change\b",
)
_PROP_TEXT_RE = re.compile("|".join(_PROP_TEXT_OR_STATE_PATTERNS), flags=re.IGNORECASE)

_FOCAL_MM_MAP: dict[str, float] = {
    "18mm_ultra_wide": 18.0,
    "24mm_wide": 24.0,
    "28mm_wide": 28.0,
    "35mm_story": 35.0,
    "40mm_cinema": 40.0,
    "50mm_natural": 50.0,
    "65mm_medium": 65.0,
    "75mm_portrait": 75.0,
    "85mm_portrait": 85.0,
    "105mm_telephoto": 105.0,
    "135mm_telephoto": 135.0,
}

_CAMERA_LEVEL_HEIGHT_M: dict[str, tuple[float, float]] = {
    # (cam_z_m, target_z_offset_m) — true Katz Shot-by-Shot optical height contrast (0.50..3.50m safe envelope)
    "eye_level": (1.56, 0.00),
    "slightly_low": (1.14, 0.14),
    "low_angle": (0.76, 0.24),
    "slightly_high": (2.06, -0.14),
    "high_angle": (2.68, -0.26),
    "overhead": (3.42, -0.50),
    "dutch_slight": (1.48, 0.00),
}

_SHOT_SIZE_DISTANCE_M: dict[str, float] = {
    "extreme_wide": 6.4,
    "wide": 4.9,
    "full_shot": 4.3,
    "medium_wide": 3.7,
    "three_shot": 3.8,
    "depth_three_shot": 3.9,
    "two_shot": 3.3,
    "depth_two_shot": 3.4,
    "medium": 2.9,
    "dirty_ots": 2.7,
    "over_the_shoulder": 2.7,
    "medium_close_up": 2.1,
    "close_up": 1.65,
    "extreme_close_up": 1.15,
    "insert": 1.35,
}

# Distinct high-contrast colors strictly for the ANNOTATED human/QA pass
_ANNOTATED_CHAR_PALETTE: tuple[tuple[float, float, float], ...] = (
    (0.06, 0.72, 0.50),  # Emerald
    (0.95, 0.62, 0.05),  # Amber Gold
    (0.14, 0.66, 0.88),  # Cyan Jade
    (0.90, 0.34, 0.34),  # Crimson
    (0.68, 0.45, 0.92),  # Violet
    (0.86, 0.80, 0.24),  # Warm Ochre
)

# Subtle matte neutral luminance steps strictly for the CLEAN Muse guide pass (0 neon bleed)
_CLEAN_CHAR_PALETTE: tuple[tuple[float, float, float], ...] = (
    (0.24, 0.25, 0.27),  # Charcoal slate
    (0.42, 0.41, 0.39),  # Warm mid-grey
    (0.32, 0.34, 0.36),  # Cool grey
    (0.50, 0.48, 0.45),  # Stone light-grey
    (0.19, 0.20, 0.21),  # Deep charcoal
    (0.37, 0.36, 0.35),  # Neutral ash
)

_EMOTION_HANDHELD_AMP: dict[str, float] = {
    "calm": 0.004,
    "emotional_resolution": 0.004,
    "suspicion": 0.010,
    "rising_tension": 0.012,
    "confrontational": 0.016,
    "power_shift": 0.010,
    "humiliation": 0.014,
    "emotional_vulnerability": 0.012,
    "defeat": 0.008,
    "urgent": 0.024,
    "panic": 0.032,
    "shock": 0.026,
    "betrayal": 0.018,
    "grief": 0.011,
}


class BlenderPrevizError(RuntimeError):
    """Raised when Blender headless previz generation or validation fails."""


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def _find_ffmpeg_exe() -> str:
    found = shutil.which("ffmpeg")
    if found:
        fpath = Path(found)
        if fpath.suffix.lower() in (".bat", ".cmd") and fpath.is_file():
            try:
                txt = fpath.read_text(encoding="utf-8", errors="ignore")
                m = re.search(r'"([^"]*ffmpeg\.exe)"', txt, flags=re.IGNORECASE)
                if m and Path(m.group(1)).is_file():
                    return m.group(1)
            except OSError:
                pass
        return found
    try:
        import imageio_ffmpeg  # type: ignore

        return str(imageio_ffmpeg.get_ffmpeg_exe())
    except Exception as exc:
        raise BlenderPrevizError("FFmpeg not found on PATH or via imageio-ffmpeg.") from exc


def _load_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = (
        [r"C:\Windows\Fonts\segoeuib.ttf", r"C:\Windows\Fonts\arialbd.ttf"]
        if bold
        else [r"C:\Windows\Fonts\segoeui.ttf", r"C:\Windows\Fonts\arial.ttf"]
    )
    for fp in candidates:
        if Path(fp).is_file():
            try:
                return ImageFont.truetype(fp, size=size)
            except Exception:
                continue
    return ImageFont.load_default()


def build_contained_blender_env(
    cache_root: Path | str | None = None,
    *,
    base_env: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """Construct environment variables keeping 100% of Blender temp/config/scripts strictly on `D:\\`."""
    root = Path(cache_root or DEFAULT_BLENDER_CACHE_ROOT).resolve()
    tmp_dir = root / "tmp"
    cfg_dir = root / "config"
    scr_dir = root / "scripts"
    dat_dir = root / "datafiles"
    for d in (tmp_dir, cfg_dir, scr_dir, dat_dir):
        d.mkdir(parents=True, exist_ok=True)

    env = dict(base_env if base_env is not None else os.environ)
    env["TEMP"] = str(tmp_dir)
    env["TMP"] = str(tmp_dir)
    env["TMPDIR"] = str(tmp_dir)
    env["BLENDER_USER_CONFIG"] = str(cfg_dir)
    env["BLENDER_USER_SCRIPTS"] = str(scr_dir)
    env["BLENDER_USER_DATAFILES"] = str(dat_dir)
    return env


def find_blender_executable(explicit_exe: Path | str | None = None) -> Path | None:
    """Locate portable Blender 4.2+ executable without touching `C:\\`."""
    candidates: list[Path] = []
    if explicit_exe:
        candidates.append(Path(explicit_exe))
    env_exe = os.environ.get("BLENDER_EXE", "").strip()
    if env_exe:
        candidates.append(Path(env_exe))
    candidates.append(DEFAULT_BLENDER_EXE)
    which_bl = shutil.which("blender")
    if which_bl:
        candidates.append(Path(which_bl))
    for cand in candidates:
        if cand.is_file():
            return cand.resolve()
    return None


def check_blender_available(
    explicit_exe: Path | str | None = None,
    *,
    cache_root: Path | str | None = None,
) -> dict[str, Any]:
    """Probe local Blender binary version and confirm `D:\\` cache containment."""
    exe = find_blender_executable(explicit_exe)
    containment = Path(cache_root or DEFAULT_BLENDER_CACHE_ROOT).resolve()
    if exe is None:
        return {
            "available": False,
            "exe_path": "",
            "version": "",
            "containment_root": str(containment),
            "error": f"Blender executable not found (checked {DEFAULT_BLENDER_EXE}).",
        }
    env = build_contained_blender_env(containment)
    try:
        proc = subprocess.run(
            [str(exe), "--version"],
            capture_output=True,
            text=True,
            timeout=25,
            env=env,
            check=False,
        )
        first_line = next(
            (ln.strip() for ln in (proc.stdout or "").splitlines() if "blender" in ln.lower()),
            "",
        )
        return {
            "available": proc.returncode == 0,
            "exe_path": str(exe),
            "version": first_line or "Blender (detected)",
            "containment_root": str(containment),
            "error": "" if proc.returncode == 0 else (proc.stderr or "")[:300],
        }
    except Exception as exc:
        return {
            "available": False,
            "exe_path": str(exe),
            "version": "",
            "containment_root": str(containment),
            "error": str(exc),
        }


# =============================================================================
# 1. Q4 Shot Routing Engine & Selective Blender Pre-Production Policy
# =============================================================================

SELECTIVE_BLENDER_SHOT_SIZES: frozenset[str] = frozenset(
    {
        "wide",
        "extreme_wide",
        "wide_shot",
        "establishing",
        "establishing_shot",
        "master",
        "master_shot",
        "full_shot",
        "full",
        "two_shot",
        "depth_two_shot",
        "three_shot",
        "depth_three_shot",
        "medium_wide",
        "medium_wide_shot",
        "dirty_ots",
        "over_the_shoulder",
        "ots",
    }
)

_PORTRAIT_OR_TIGHT_SHOT_SIZES: frozenset[str] = frozenset(
    {
        "close_up",
        "tight_close_up",
        "medium_close_up",
        "extreme_close_up",
        "insert",
        "medium",
        "medium_shot",
        "portrait",
    }
)

_PURE_CLOSEUP_PORTRAIT_SIZES: frozenset[str] = frozenset(
    {
        "close_up",
        "tight_close_up",
        "medium_close_up",
        "extreme_close_up",
        "insert",
        "portrait",
    }
)

STATIC_OR_MICRO_MOVEMENTS: frozenset[str] = frozenset(
    {
        "",
        "none",
        "static",
        "static_hold",
        "locked_off",
        "locked_off_static",
        "locked_timelapse",
        "rack_focus",
        "reveal_from_blur",
        "subtle_breathing",
        "breathing",
        "micro_handheld",
        "subtle_handheld",
        "handheld_subtle",
    }
)

PRECISION_CAMERA_MOTION_TOKENS: tuple[str, ...] = (
    "push_in",
    "dolly",
    "orbit",
    "arc",
    "tracking",
    "truck",
    "crane",
    "parallax",
    "pedestal",
    "follow",
    "foreground_reveal",
    "whip_pan",
    "boom",
    "jib",
    "pull_back",
    "through_opening_push",
    "slider",
    "drone",
    "pov_walking",
    "overhead_descending",
)

_PRECISION_CAMERA_MOTION_RE = re.compile(
    r"(?:^|_)(?:" + "|".join(PRECISION_CAMERA_MOTION_TOKENS) + r")(?:$|_)",
    flags=re.IGNORECASE,
)

_ARCHITECTURAL_SPATIAL_RE = re.compile(
    r"\b("
    r"street|streets|city|cityscape|urban|downtown|architecture|architectural|"
    r"building|buildings|skyscraper|skyscrapers|facade|hallway|corridor|plaza|square|courtyard|"
    r"alley|alleyway|avenue|boulevard|road|highway|bridge|staircase|stairs|grand\s+lobby|foyer|"
    r"ballroom|warehouse|cathedral|church|station|terminal|subway|courtroom|"
    r"museum|theater|auditorium|balcony|rooftop|storefront|market|tunnel|passageway|"
    r"archway|columns|pillars|colonnade|complex\s+interior|multi[\s\-]?level\s+interior"
    r")\b",
    flags=re.IGNORECASE,
)

_ABSTRACT_NATURE_RE = re.compile(
    r"\b("
    r"abstract|abstract\s+nature|sky|skies|cloud|clouds|cloudscape|overcast|"
    r"water\s+surface|ocean\s+surface|sea\s+surface|lake\s+surface|river\s+surface|"
    r"ocean\s+waves|ripples|water\s+ripples|raindrops|rain\s+on\s+glass|"
    r"sunset|sunrise|twilight\s+sky|night\s+sky|starfield|stars|nebula|aurora|moonlight|"
    r"mist|fog|smoke|steam|vapor|bokeh|particles|dust\s+motes|light\s+rays|sunbeams|"
    r"flames|fire|embers|fireflies|leaves\s+swaying|foliage|wind\s+in\s+grass|"
    r"non[\s\-]?perspective|atmospheric\s+b[\s\-]?roll|nature\s+b[\s\-]?roll"
    r")\b",
    flags=re.IGNORECASE,
)


@dataclass(frozen=True)
class ShotRouteDecision:
    """Routing decision for one shot under Q1 (PA 1 / PA 3), Q4 (Storyboard Cut) & Selective Blender."""

    shot_id: str
    scene_id: str
    route: str  # photoreal_anchor_axis_a | photoreal_anchor_axis_b | photoreal_prop_or_state_anchor | blender_video_ref | blender_guided_storyboard | muse_pure_direct | programmatic_insert
    requires_storyboard_png: bool
    scene_anchor_slot: str  # axis_a | axis_b
    reason: str
    preferred_guide_pass: str = "clean"  # clean | depth
    uses_blender: bool = True

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class PrevizRoutingReport:
    """Film-level summary of Q4 Storyboard reduction, Selective Blender & PA 1 vs PA 3 routing."""

    mode: str  # PA1_BLENDER_VIDEO_REF | PA3_BLENDER_GUIDED_STORYBOARD | SELECTIVE_PA1_BLENDER_VIDEO_REF | SELECTIVE_PA3_BLENDER_GUIDED_STORYBOARD
    total_shots: int
    photoreal_storyboard_shots: int
    blender_video_ref_shots: int
    programmatic_insert_shots: int
    storyboard_cut_ratio: float
    decisions: list[ShotRouteDecision] = field(default_factory=list)
    muse_pure_direct_shots: int = 0
    blender_used_shots: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "total_shots": self.total_shots,
            "photoreal_storyboard_shots": self.photoreal_storyboard_shots,
            "blender_video_ref_shots": self.blender_video_ref_shots,
            "programmatic_insert_shots": self.programmatic_insert_shots,
            "muse_pure_direct_shots": self.muse_pure_direct_shots,
            "blender_used_shots": self.blender_used_shots,
            "storyboard_cut_ratio": round(self.storyboard_cut_ratio, 4),
            "decisions": [d.to_dict() for d in self.decisions],
        }


def _coerce_shot_dict(shot: Mapping[str, Any] | Any) -> Mapping[str, Any]:
    if isinstance(shot, Mapping):
        return shot
    if hasattr(shot, "to_dict") and callable(shot.to_dict):
        d = shot.to_dict()
        if isinstance(d, Mapping):
            return d
    return {}


def _extract_movement_id(shot: Mapping[str, Any]) -> str:
    cm = shot.get("camera_movement")
    raw = ""
    if isinstance(cm, Mapping):
        raw = str(cm.get("movement_id") or cm.get("id") or cm.get("type") or cm.get("name") or "")
    elif hasattr(cm, "movement_id"):
        raw = str(getattr(cm, "movement_id") or "")
    elif cm is not None:
        raw = str(cm)
    if not raw.strip():
        raw = str(shot.get("movement_id") or "")
    return re.sub(r"[\s\-]+", "_", raw.strip().lower()).strip("_")


def _extract_shot_roster(shot: Mapping[str, Any]) -> list[str]:
    vis_raw = [str(c).strip() for c in (shot.get("visible_characters") or []) if str(c).strip()]
    silent_raw = [str(c).strip() for c in (shot.get("silent_characters") or []) if str(c).strip()]
    active_speaker = str(shot.get("active_speaker_id") or "").strip()
    roster: list[str] = []
    for cid in ([active_speaker] if active_speaker else []) + vis_raw + silent_raw:
        if cid and cid not in roster:
            roster.append(cid)
    return roster


def shot_requires_blender(
    shot: Mapping[str, Any],
    *,
    scene_shot_counts: Mapping[str, int] | None = None,
    skip_static_cameras: bool = False,
) -> tuple[bool, str]:
    """Decide selectively whether one shot genuinely needs Blender 3D Previz (Wave 1C, 0 credit).

    Policy ("Blender = chỉ làm previz làm nền vững ở Tiền sản xuất, CHỈ dùng cho shot cần"):
    - Returns `(True, reason)` when ANY of:
      (a) Explicit override `force_blender_previz=True` or `geometry_rework_lock=True` (Muse geometry rescue loop).
      (b) Precision 3D camera motion (`push_in`, `dolly`, `orbit`, `arc`, `tracking`, `truck`, `crane`,
          `parallax`, `pedestal`, `follow`, `foreground_reveal`, `whip_pan`, `boom`, `jib`, etc.).
      (c) Architectural / street / city / multi-depth perspective framing (`wide`, `establishing`,
          `full_shot`, `two_shot`, `three_shot`, `medium_wide`, `dirty_ots`, etc.), OR Katz multi-char
          depth / `mobile_staging=True`, OR `scene_shot_counts.get(scene_id, 0) >= 3` combined with
          interior/street/architecture/building/room/hallway/plaza/city cues (excluding pure portrait
          close-ups without perspective motion).
    - When `skip_static_cameras=True`: locked-off/static camera shots (without `mobile_staging`,
      `force_blender_previz`, or `geometry_rework_lock`) skip Step 1 Blender for speed.
    - Returns `(False, reason)` (route `"muse_pure_direct"`) for simple static/micro-motion portraits
      & close-ups (`close_up`, `medium_close_up`, `extreme_close_up`, `insert`, `medium`), abstract
      nature / sky / clouds / water surface, and short non-perspective clips.
    """
    data = _coerce_shot_dict(shot)
    meta = data.get("metadata") if isinstance(data.get("metadata"), Mapping) else {}
    gen_pol = data.get("generation_policy") if isinstance(data.get("generation_policy"), Mapping) else {}
    cc = data.get("camera_continuity") if isinstance(data.get("camera_continuity"), Mapping) else {}

    # (a) Highest priority: Muse geometry rescue lock or explicit override
    if bool(
        data.get("geometry_rework_lock")
        or meta.get("geometry_rework_lock")
        or gen_pol.get("geometry_rework_lock")
    ):
        defect = str(data.get("defect_reason") or meta.get("defect_reason") or "").strip()
        return True, (f"geometry_rework_lock:{defect}" if defect else "geometry_rework_lock")

    if bool(
        data.get("force_blender_previz")
        or meta.get("force_blender_previz")
        or gen_pol.get("force_blender_previz")
    ):
        return True, "force_blender_previz"

    # Programmatic local screen/graphic inserts never use Blender
    exec_route = str(data.get("execution_route") or "").strip().lower()
    if exec_route in ("screen_insert", "programmatic_insert", "ffmpeg_insert", "local_graphic"):
        return False, "programmatic_insert"

    sid = str(data.get("shot_id") or "").strip()
    sc_id = str(data.get("scene_id") or (sid.split("_")[0] if sid else "") or "SC01").strip()
    sz = re.sub(r"[\s\-]+", "_", str(data.get("shot_size") or "").strip().lower()).strip("_")
    mid = _extract_movement_id(data)
    roster = _extract_shot_roster(data)
    staging_pattern = str(cc.get("staging_pattern") or data.get("staging_pattern") or "").strip().upper()
    mobile_staging = bool(cc.get("mobile_staging") or data.get("mobile_staging"))
    ots_occluded = bool(cc.get("over_the_shoulder_occluded") or data.get("over_the_shoulder_occluded"))

    # Fast-path Step 1 rule: locked-off/static camera shots skip Blender when skip_static_cameras=True
    if skip_static_cameras and not mobile_staging and mid in STATIC_OR_MICRO_MOVEMENTS:
        return False, f"skip_static_camera_fast_path:{mid or 'static'}"

    tags_raw = data.get("tags") or meta.get("tags") or []
    tags_str = " ".join(str(t) for t in tags_raw) if isinstance(tags_raw, (list, tuple, set)) else str(tags_raw)
    context_blob = " ".join(
        str(x)
        for x in (
            data.get("scene_context") or "",
            data.get("story_beat") or "",
            data.get("acting_direction") or "",
            data.get("location") or "",
            data.get("environment") or "",
            data.get("setting") or "",
            data.get("visual_description") or "",
            tags_str,
        )
        if x
    )

    # (c) Precision 3D camera motion requiring stable perspective
    if mid and _PRECISION_CAMERA_MOTION_RE.search(mid):
        return True, f"precision_camera_motion:{mid}"

    # (b.1) Explicit complex character blocking (`mobile_staging=True`)
    if mobile_staging:
        return True, "katz_mobile_staging"

    has_arch_cue = bool(_ARCHITECTURAL_SPATIAL_RE.search(context_blob))
    has_abstract_cue = bool(
        _ABSTRACT_NATURE_RE.search(context_blob)
        or data.get("non_perspective_clip")
        or meta.get("non_perspective_clip")
    )

    # Skip abstract nature / sky / clouds / water surface / non-perspective atmospheric B-roll
    if has_abstract_cue and not has_arch_cue:
        return False, "skip_abstract_nature_or_non_perspective"

    # (b.2) Complex perspective environments ONLY (streets, cities, architecture, corridors, plazas, bridges...)
    # Ordinary indoor dialogue rooms with static cameras skip Blender and run straight on Muse (`muse_pure_direct`)!
    if has_arch_cue and sz in SELECTIVE_BLENDER_SHOT_SIZES:
        return True, f"complex_perspective_shot:{sz}"

    # (b.3) Multi-shot spatial consistency across >= 3 shots inside a complex street/architectural/corridor space
    # (excluding pure portrait close-ups without perspective motion)
    scene_count = int((scene_shot_counts or {}).get(sc_id, 0) or 0)
    if scene_count >= 3 and has_arch_cue and sz not in _PURE_CLOSEUP_PORTRAIT_SIZES:
        return True, f"multi_shot_spatial_consistency:{sc_id}({scene_count}shots)"

    # (b.4) Unspecified shot_size with explicit complex street/city/architectural cues -> lock perspective
    if has_arch_cue and not sz:
        return True, "complex_perspective_environment"

    # Registry-level camera translation fallback for specialized moving cameras (never static)
    if mid and mid not in STATIC_OR_MICRO_MOVEMENTS and mid in CAMERA_MOVEMENT_REGISTRY:
        mspec = CAMERA_MOVEMENT_REGISTRY[mid]
        if mspec.execution_domain == "CAMERA_TRANSLATION":
            return True, f"camera_translation:{mid}"

    # Skip: static/micro-motion portraits, close-ups, and ordinary indoor dialogue shots
    if sz in _PORTRAIT_OR_TIGHT_SHOT_SIZES:
        return False, f"skip_static_portrait_or_closeup:{sz}"

    return False, f"skip_ordinary_static_scene:{sz or 'standard'}"


def _infer_axis_slot(shot: Mapping[str, Any]) -> str:
    cc = shot.get("camera_continuity") or {}
    if not isinstance(cc, Mapping):
        cc = {}
    axis_side = str(cc.get("axis_side") or shot.get("axis_side") or "left_of_axis").strip().lower()
    eyeline = str(cc.get("eyeline_direction") or shot.get("eyeline_direction") or "").strip().lower()
    if axis_side == "right_of_axis" or bool(cc.get("intentional_axis_cross")):
        return "axis_b"
    if "reverse" in str(shot.get("shot_id") or "").lower() or "axis_b" in str(shot.get("scene_context") or "").lower():
        return "axis_b"
    if eyeline in ("camera_left", "off_screen_left") and axis_side != "left_of_axis":
        return "axis_b"
    return "axis_a"


def _shot_needs_prop_text_or_state_anchor(shot: Mapping[str, Any]) -> tuple[bool, str]:
    exec_route = str(shot.get("execution_route") or "").strip().lower()
    if exec_route in ("screen_insert", "programmatic_insert", "ffmpeg_insert", "local_graphic"):
        return False, ""
    if bool(shot.get("force_photoreal_storyboard")) or bool(shot.get("has_legible_prop_text")):
        return True, "explicit_flag"
    sz = str(shot.get("shot_size") or "").strip().lower()
    if sz == "insert":
        return True, "insert_shot"
    cc = shot.get("camera_continuity") or {}
    props = cc.get("prop_state") if isinstance(cc, Mapping) else []
    blob = " ".join(
        [
            str(shot.get("story_beat") or ""),
            str(shot.get("acting_direction") or ""),
            " ".join(str(p) for p in (props or [])),
        ]
    )
    m = _PROP_TEXT_RE.search(blob)
    if m and sz == "extreme_close_up":
        return True, f"prop_text_or_state:{m.group(0).lower()}"
    # On dialogue close_ups, only anchor if explicit legible text / physical damage state-change is scripted
    if sz == "close_up" and re.search(
        r"\b(timestamp|screen|sms|text message|contract|ledger|manifest|certificate|spill|stain|shatter|burn|blood|costume\s+change|wardrobe\s+change)\b",
        blob,
        flags=re.IGNORECASE,
    ):
        return True, "closeup_legible_or_state"
    return False, ""


def classify_storyboard_routes(
    shots: Sequence[Mapping[str, Any]],
    *,
    pa1_enabled: bool = False,
    preferred_guide_pass: str = "clean",
    selective_blender: bool = False,
    skip_static_cameras: bool = False,
) -> PrevizRoutingReport:
    """Classify every shot under PA 3 (default for Meta Muse), opt-in PA 1, or Selective Blender Pre-Production.

    - `selective_blender=False` (legacy backwards-compatible default): ALL non-programmatic shots route
      through Blender (PA 3 stills-guided storyboard or PA 1 video-ref).
    - `selective_blender=True` (recommended production mode): ONLY shots meeting `shot_requires_blender()`
      (perspective architecture/wide/blocking, precision 3D camera moves, multi-shot spatial consistency,
      or Muse geometry rescue locks) set `uses_blender=True`. Pure static close-ups/portraits/abstract
      nature route directly to `"muse_pure_direct"` (`uses_blender=False`, `requires_storyboard_png=True`).
    """
    guide_pass = "depth" if str(preferred_guide_pass).strip().lower() == "depth" else "clean"
    seen_axis_a: set[str] = set()
    seen_axis_b: set[str] = set()
    decisions: list[ShotRouteDecision] = []

    scene_shot_counts: dict[str, int] = {}
    for idx, raw in enumerate(shots):
        d_raw = _coerce_shot_dict(raw)
        sid = str(d_raw.get("shot_id") or f"SH_{idx + 1:03d}").strip()
        sc_id = str(d_raw.get("scene_id") or sid.split("_")[0] or "SC01").strip()
        exec_route = str(d_raw.get("execution_route") or "").strip().lower()
        if exec_route not in ("screen_insert", "programmatic_insert", "ffmpeg_insert", "local_graphic"):
            scene_shot_counts[sc_id] = scene_shot_counts.get(sc_id, 0) + 1

    for idx, raw in enumerate(shots):
        d_raw = _coerce_shot_dict(raw)
        sid = str(d_raw.get("shot_id") or f"SH_{idx + 1:03d}").strip()
        sc_id = str(d_raw.get("scene_id") or sid.split("_")[0] or "SC01").strip()
        exec_route = str(d_raw.get("execution_route") or "").strip().lower()
        axis_slot = _infer_axis_slot(d_raw)

        if exec_route in ("screen_insert", "programmatic_insert", "ffmpeg_insert", "local_graphic"):
            decisions.append(
                ShotRouteDecision(
                    shot_id=sid,
                    scene_id=sc_id,
                    route="programmatic_insert",
                    requires_storyboard_png=False,
                    scene_anchor_slot=axis_slot,
                    reason="Programmatic local screen_insert (0 AI credits)",
                    preferred_guide_pass=guide_pass,
                    uses_blender=False,
                )
            )
            continue

        if selective_blender:
            needs_bl, bl_reason = shot_requires_blender(
                d_raw,
                scene_shot_counts=scene_shot_counts,
                skip_static_cameras=skip_static_cameras,
            )
            if not needs_bl:
                decisions.append(
                    ShotRouteDecision(
                        shot_id=sid,
                        scene_id=sc_id,
                        route="muse_pure_direct",
                        requires_storyboard_png=True,
                        scene_anchor_slot=axis_slot,
                        reason=f"Selective Blender skip ({bl_reason}): direct Muse pure live-action flow",
                        preferred_guide_pass=guide_pass,
                        uses_blender=False,
                    )
                )
                continue
        else:
            bl_reason = "full_previz_mode"

        if sc_id not in seen_axis_a and axis_slot == "axis_a":
            seen_axis_a.add(sc_id)
            reason = (
                f"Scene {sc_id} Axis-A photoreal anchor locking walls/lighting + 3D perspective ({bl_reason})"
                if selective_blender
                else f"Scene {sc_id} Axis-A photoreal anchor locking walls/lighting across 4 accounts"
            )
            decisions.append(
                ShotRouteDecision(
                    shot_id=sid,
                    scene_id=sc_id,
                    route="photoreal_anchor_axis_a",
                    requires_storyboard_png=True,
                    scene_anchor_slot="axis_a",
                    reason=reason,
                    preferred_guide_pass=guide_pass,
                    uses_blender=True,
                )
            )
            continue

        if sc_id not in seen_axis_b and axis_slot == "axis_b":
            seen_axis_b.add(sc_id)
            reason = (
                f"Scene {sc_id} Axis-B 180-deg reverse photoreal anchor + 3D perspective ({bl_reason})"
                if selective_blender
                else f"Scene {sc_id} Axis-B 180-deg reverse photoreal anchor"
            )
            decisions.append(
                ShotRouteDecision(
                    shot_id=sid,
                    scene_id=sc_id,
                    route="photoreal_anchor_axis_b",
                    requires_storyboard_png=True,
                    scene_anchor_slot="axis_b",
                    reason=reason,
                    preferred_guide_pass=guide_pass,
                    uses_blender=True,
                )
            )
            continue

        is_prop, prop_reason = _shot_needs_prop_text_or_state_anchor(d_raw)
        if is_prop:
            decisions.append(
                ShotRouteDecision(
                    shot_id=sid,
                    scene_id=sc_id,
                    route="photoreal_prop_or_state_anchor",
                    requires_storyboard_png=True,
                    scene_anchor_slot=axis_slot,
                    reason=f"Legible prop text or physical state-change anchor ({prop_reason})",
                    preferred_guide_pass=guide_pass,
                    uses_blender=True,
                )
            )
            continue

        if pa1_enabled:
            decisions.append(
                ShotRouteDecision(
                    shot_id=sid,
                    scene_id=sc_id,
                    route="blender_video_ref",
                    requires_storyboard_png=False,
                    scene_anchor_slot=axis_slot,
                    reason=(
                        f"Selective PA 1 ({bl_reason}): direct Blender {guide_pass} MP4 + {sc_id} {axis_slot} anchor + char refs"
                        if selective_blender
                        else f"PA 1 skip Step 2B: direct Blender {guide_pass} MP4 + {sc_id} {axis_slot} anchor + char refs"
                    ),
                    preferred_guide_pass=guide_pass,
                    uses_blender=True,
                )
            )
        else:
            decisions.append(
                ShotRouteDecision(
                    shot_id=sid,
                    scene_id=sc_id,
                    route="blender_guided_storyboard",
                    requires_storyboard_png=True,
                    scene_anchor_slot=axis_slot,
                    reason=(
                        f"Selective PA 3 ({bl_reason}): Blender t=0/t=end stills guide photoreal Step 2B Storyboard -> I2V"
                        if selective_blender
                        else "PA 3 fallback: Blender t=0/t=end stills guide photoreal Step 2B Storyboard -> I2V"
                    ),
                    preferred_guide_pass=guide_pass,
                    uses_blender=True,
                )
            )

    total = len(decisions)
    prog_cnt = sum(1 for d in decisions if d.route == "programmatic_insert")
    ai_total = max(1, total - prog_cnt)
    sb_cnt = sum(1 for d in decisions if d.requires_storyboard_png)
    vref_cnt = sum(1 for d in decisions if d.route == "blender_video_ref")
    muse_direct_cnt = sum(1 for d in decisions if d.route == "muse_pure_direct")
    blender_used_cnt = sum(1 for d in decisions if d.uses_blender)
    cut_ratio = float(vref_cnt) / float(ai_total) if total > 0 else 0.0

    if selective_blender:
        mode = "SELECTIVE_PA1_BLENDER_VIDEO_REF" if pa1_enabled else "SELECTIVE_PA3_BLENDER_GUIDED_STORYBOARD"
    else:
        mode = "PA1_BLENDER_VIDEO_REF" if pa1_enabled else "PA3_BLENDER_GUIDED_STORYBOARD"

    return PrevizRoutingReport(
        mode=mode,
        total_shots=total,
        photoreal_storyboard_shots=sb_cnt,
        blender_video_ref_shots=vref_cnt,
        programmatic_insert_shots=prog_cnt,
        storyboard_cut_ratio=cut_ratio,
        decisions=decisions,
        muse_pure_direct_shots=muse_direct_cnt,
        blender_used_shots=blender_used_cnt,
    )


def classify_selective_blender_routes(
    shots: Sequence[Mapping[str, Any]],
    *,
    pa1_enabled: bool = False,
    preferred_guide_pass: str = "clean",
    skip_static_cameras: bool = False,
) -> PrevizRoutingReport:
    """Recommended production router: run Blender ONLY on shots needing 3D perspective, blocking, consistency, or rescue."""
    return classify_storyboard_routes(
        shots,
        pa1_enabled=pa1_enabled,
        preferred_guide_pass=preferred_guide_pass,
        selective_blender=True,
        skip_static_cameras=skip_static_cameras,
    )


def build_geometry_rescue_spec(
    shot: Mapping[str, Any],
    defect_reason: str = "",
) -> dict[str, Any]:
    """Build a targeted Blender base-image lock spec when Muse generates bent buildings, warped roads, or morphing objects.

    Returns a non-mutating enriched shot spec with `geometry_rework_lock=True`,
    `force_blender_previz=True`, `recommended_output="clean_t0.png"`, and a compiled `spec_3d`
    payload ready for Dept 1 `1.5 previz-artist` (`00_previz/`) -> Dept 2 Muse PA 3 recovery.
    """
    base = dict(_coerce_shot_dict(shot))
    sid = str(base.get("shot_id") or "SH_RESCUE").strip()
    sc_id = str(base.get("scene_id") or (sid.split("_")[0] if sid else "") or "SC01").strip()
    clean_reason = str(defect_reason or base.get("defect_reason") or "PERSPECTIVE_WARP / GEOMETRY_DISTORTION").strip()

    base["shot_id"] = sid
    base["scene_id"] = sc_id
    base["geometry_rework_lock"] = True
    base["force_blender_previz"] = True
    base["defect_reason"] = clean_reason
    base["recommended_output"] = "clean_t0.png"
    base["recommended_still_filename"] = f"{sid}_clean_t0.png"
    base["recommended_passes"] = ["annotated", "clean"]
    base["pa3_stills_only"] = True
    base["owner_dept_id"] = "d1"
    base["owner_employee_id"] = "previz-artist"
    base["return_to_dept_id"] = "d2"
    base["rescue_instructions"] = (
        f"GEOMETRY RESCUE LOCK ({clean_reason}): Render headless Blender 00_previz/stills/{sid}_clean_t0.png "
        "to freeze straight architectural verticals, horizon/road vanishing lines, and rigid object proportions, "
        "then return to Dept 2 Muse PA 3 (clean_t0.png layout guide + Location Ref + Character Refs; zero greybox bleed)."
    )
    base["spec_3d"] = compile_shot_3d_spec(base).to_dict()
    return base


# =============================================================================
# 2. Q2 + Q5 Pure Abstract Greybox 3D Solver & Emotional Camera Engine
# =============================================================================


@dataclass
class MannequinBlockingSpec:
    """Deterministic 3D position, facing, FM-18 occlusion, and basic blocking motion for 1 mannequin."""

    char_id: str
    role_tag: str  # active_speaker | fg_ots_occluded | silent_depth | background
    start_pos: tuple[float, float, float]
    end_pos: tuple[float, float, float]
    start_yaw_deg: float  # 0 deg = facing +Y; 180 deg = facing -Y (toward default camera)
    end_yaw_deg: float
    head_yaw_offset_start_deg: float = 0.0
    head_yaw_offset_end_deg: float = 0.0
    height_m: float = 1.72
    seated: bool = False
    mouth_occluded_fm18: bool = False
    annotated_rgb: tuple[float, float, float] = (0.06, 0.72, 0.50)
    clean_rgb: tuple[float, float, float] = (0.28, 0.29, 0.31)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class CameraTrajectory3DSpec:
    """3D camera start/end pose, focal length, dutch roll, speed curve, and emotion handheld."""

    movement_id: str
    speed_profile: str
    start_loc: tuple[float, float, float]
    end_loc: tuple[float, float, float]
    start_target: tuple[float, float, float]
    end_target: tuple[float, float, float]
    focal_mm_start: float
    focal_mm_end: float
    roll_deg_start: float = 0.0
    roll_deg_end: float = 0.0
    handheld_amp_m: float = 0.0
    handheld_freq_hz: float = 0.65
    arc_orbit_deg: float = 0.0
    dof_fstop: float = 2.8
    rack_focus_start_m: float | None = None
    rack_focus_end_m: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class BlenderShot3DSpec:
    """Self-contained Pure Abstract Greybox + Emotional Camera spec for 1 shot."""

    shot_id: str
    scene_id: str
    fps: int
    duration_frames: int
    duration_sec: float
    width: int
    height: int
    shot_size: str
    camera_level: str
    emotion: str
    emotion_intensity: float
    axis_side: str
    staging_pattern: str
    staging_position: int | None
    mobile_staging: bool
    lighting_direction: str
    has_foreground_parallax: bool
    has_table_block: bool
    room_size_m: tuple[float, float, float]  # (width_x, depth_y, height_z)
    mannequins: list[MannequinBlockingSpec]
    camera: CameraTrajectory3DSpec
    hud_label: str
    story_beat: str = ""
    is_interior: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "shot_id": self.shot_id,
            "scene_id": self.scene_id,
            "fps": self.fps,
            "duration_frames": self.duration_frames,
            "duration_sec": self.duration_sec,
            "width": self.width,
            "height": self.height,
            "shot_size": self.shot_size,
            "camera_level": self.camera_level,
            "emotion": self.emotion,
            "emotion_intensity": self.emotion_intensity,
            "axis_side": self.axis_side,
            "staging_pattern": self.staging_pattern,
            "staging_position": self.staging_position,
            "mobile_staging": self.mobile_staging,
            "lighting_direction": self.lighting_direction,
            "has_foreground_parallax": self.has_foreground_parallax,
            "has_table_block": self.has_table_block,
            "room_size_m": list(self.room_size_m),
            "mannequins": [m.to_dict() for m in self.mannequins],
            "camera": self.camera.to_dict(),
            "hud_label": self.hud_label,
            "story_beat": self.story_beat,
            "is_interior": bool(self.is_interior),
        }


def _resolve_focal_mm(lens_dict: Mapping[str, Any]) -> float:
    raw = str(lens_dict.get("focal_length_feel") or "50mm_natural").strip().lower()
    if raw in _FOCAL_MM_MAP:
        return _FOCAL_MM_MAP[raw]
    m = re.search(r"(\d{2,3})\s*mm", raw)
    if m:
        return float(max(16, min(150, int(m.group(1)))))
    return 50.0


def _stable_char_index(char_id: str) -> int:
    digest = hashlib.sha256(char_id.upper().encode("utf-8")).digest()
    return int(digest[0])


@dataclass(frozen=True)
class CharacterWorldAnchor:
    """Persistent scene-wide 3D world anchor keeping every character locked on their true screen side."""

    char_id: str
    slot_index: int
    world_x: float
    world_y: float
    height_m: float = 1.72
    seated: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _default_char_height_m(char_id: str) -> float:
    cu = str(char_id or "").upper()
    if "CLARA_CHILD" in cu or "TODDLER" in cu or "FIVE" in cu:
        return 1.08
    if "CHILD" in cu or "YOUNG" in cu:
        return 1.42
    ci = _stable_char_index(cu)
    return 1.78 if (ci % 2 == 0) else 1.66


def _infer_is_interior(shot: Mapping[str, Any]) -> bool:
    """Auto-detect INT vs EXT cleanly from explicit flag, scene_context/story_beat, or REF_LOC_*_EXT_*."""
    if "is_interior" in shot and shot.get("is_interior") is not None:
        return bool(shot["is_interior"])
    for r in shot.get("visible_reference_paths") or []:
        rn = Path(str(r)).name.upper()
        if rn.startswith("REF_LOC_"):
            if "_EXT_" in rn:
                return False
            if "_INT_" in rn:
                return True
    ctx = f"{shot.get('scene_context', '')} {shot.get('story_beat', '')}".strip().upper()
    if re.search(r"(?:^|\s)EXT\.?(?:\s|$)|OUTDOOR|SNOWY\s+(?:LANE|STREET|ALLEY|TERRACE|MARKET|WALK)", ctx):
        return False
    return True


def build_scene_blocking_map(
    shots: Sequence[Mapping[str, Any]],
    *,
    explicit_scene_overrides: Mapping[str, Mapping[str, Mapping[str, Any]]] | None = None,
) -> dict[str, dict[str, CharacterWorldAnchor]]:
    """Build deterministic persistent 3D world anchors per scene so characters NEVER swap left<->right across cuts.

    For each scene, collects all distinct characters appearing in order of first appearance (typically the
    establishing wide/full shot), assigns fixed world `(x, y)` anchors from screen-left (`x < 0`) to
    screen-right (`x > 0`), and locks a consistent scene-wide `seated` posture unless overridden.
    """
    by_scene: dict[str, list[Mapping[str, Any]]] = {}
    for sh in shots:
        sid = str(sh.get("shot_id") or "")
        sc = str(sh.get("scene_id") or (sid.split("_")[0] if sid else "SC01")).strip()
        by_scene.setdefault(sc, []).append(sh)

    result: dict[str, dict[str, CharacterWorldAnchor]] = {}
    for sc, sc_shots in by_scene.items():
        ordered_chars: list[str] = []
        seated_votes = 0
        for sh in sc_shots:
            ctx = f"{sh.get('scene_context', '')} {sh.get('story_beat', '')}".lower()
            if any(k in ctx for k in ("seated", "sitting", "dining table", "banquet table", "around the table")):
                seated_votes += 1
            for cid in sh.get("visible_characters") or []:
                c = str(cid).strip().upper()
                if c and c not in ordered_chars:
                    ordered_chars.append(c)

        scene_seated = seated_votes >= max(2, len(sc_shots) // 2)
        n = len(ordered_chars)
        anchors: dict[str, CharacterWorldAnchor] = {}
        ov_sc = (explicit_scene_overrides or {}).get(sc) or {}

        # Spread anchors cleanly across [-1.35m, +1.35m] with natural depth stagger (never flat wax line!)
        for idx, cid in enumerate(ordered_chars):
            ov = ov_sc.get(cid) or {}
            if "world_x" in ov and "world_y" in ov:
                wx = float(ov["world_x"])
                wy = float(ov["world_y"])
            elif n == 1:
                wx, wy = 0.0, 0.35
            elif n == 2:
                wx = -0.78 if idx == 0 else 0.78
                wy = 0.35 if idx == 0 else -0.15
            elif n == 3:
                tri = [(-0.92, 0.35), (0.05, 0.95), (0.95, -0.10)]
                wx, wy = tri[idx]
            else:
                spread = min(0.88, 2.50 / float(max(1, n - 1)))
                wx = (idx - (n - 1) / 2.0) * spread
                wy = 0.55 if (idx % 2 == 1) else -0.10

            h_m = float(ov.get("height_m") or _default_char_height_m(cid))
            is_seated = bool(ov["seated"]) if "seated" in ov else scene_seated
            anchors[cid] = CharacterWorldAnchor(
                char_id=cid,
                slot_index=int(ov.get("slot_index", idx)),
                world_x=round(wx, 3),
                world_y=round(wy, 3),
                height_m=round(h_m, 2),
                seated=is_seated,
            )
        result[sc] = anchors
    return result


def _yaw_facing_target(from_xy: tuple[float, float], to_xy: tuple[float, float], fallback_yaw: float) -> float:
    """Compute Blender Z-rotation yaw (deg, 0=+Y, 180=-Y) turning mannequin cleanly toward a conversation partner."""
    dx = float(to_xy[0]) - float(from_xy[0])
    dy = float(to_xy[1]) - float(from_xy[1])
    if math.hypot(dx, dy) < 1e-3:
        return fallback_yaw
    # In Blender mannequin coords: forward face is +Y at yaw=0; rotating +yaw turns +Y toward -X
    return (math.degrees(math.atan2(-dx, dy))) % 360.0


def _compute_mannequins(
    shot: Mapping[str, Any],
    *,
    axis_sign: float,
    cam_base_y: float,
    has_table: bool,
    scene_blocking: Mapping[str, CharacterWorldAnchor | Mapping[str, Any]] | None = None,
) -> list[MannequinBlockingSpec]:
    """Place mannequins strictly honoring Katz A/I/L staging, Persistent Scene Blocking, FM-18 occlusion & mutual facing."""
    vis_raw = [str(c).strip() for c in (shot.get("visible_characters") or []) if str(c).strip()]
    silent_raw = [str(c).strip() for c in (shot.get("silent_characters") or []) if str(c).strip()]
    active_speaker = str(shot.get("active_speaker_id") or "").strip() or None
    sz = str(shot.get("shot_size") or "medium").strip().lower()
    cc = shot.get("camera_continuity") or {}
    if not isinstance(cc, Mapping):
        cc = {}
    pat = str(cc.get("staging_pattern") or "").strip().upper()
    mobile = bool(cc.get("mobile_staging", False))
    eyeline = str(cc.get("eyeline_direction") or "camera_right").strip().lower()
    target_listener = str(cc.get("target_listener_id") or "").strip() or None

    # Deduplicate character roster strictly honoring `visible_characters` when present:
    # NEVER leak an off-screen `active_speaker_id` (e.g. reaction/L-cut shots) or non-visible
    # character into physical 3D mannequins! Put `active_speaker` first ONLY when already visible.
    roster: list[str] = []
    if vis_raw:
        if active_speaker and active_speaker in vis_raw:
            roster.append(active_speaker)
        for cid in vis_raw:
            if cid and cid not in roster:
                roster.append(cid)
    else:
        for cid in ([active_speaker] if active_speaker else []) + silent_raw:
            if cid and cid not in roster:
                roster.append(cid)
    if not roster and sz not in ("extreme_wide", "insert", "extreme_close_up"):
        roster = ["SUBJECT_A"]
    if sz in ("dirty_ots", "over_the_shoulder") and len(roster) == 1:
        fg_id = target_listener or "LISTENER_OTS"
        if fg_id != roster[0]:
            roster.append(fg_id)

    # Insert / ECU prop shots carry zero full-body mannequins
    if sz in ("insert", "extreme_close_up") and not vis_raw:
        return []

    def _get_anchor(cid: str) -> CharacterWorldAnchor | None:
        if not scene_blocking:
            return None
        raw = scene_blocking.get(cid) or scene_blocking.get(cid.upper())
        if raw is None:
            return None
        if isinstance(raw, CharacterWorldAnchor):
            return raw
        if isinstance(raw, Mapping):
            return CharacterWorldAnchor(
                char_id=str(raw.get("char_id") or cid),
                slot_index=int(raw.get("slot_index", 0)),
                world_x=float(raw.get("world_x", 0.0)),
                world_y=float(raw.get("world_y", 0.0)),
                height_m=float(raw.get("height_m") or _default_char_height_m(cid)),
                seated=bool(raw.get("seated", False)),
            )
        return None

    seated_default = has_table and ("dining" in str(shot.get("scene_context") or "").lower() or "table" in str(shot.get("story_beat") or "").lower())
    z_base = 0.0
    look_sign = 1.0 if "right" in eyeline else (-1.0 if "left" in eyeline else 0.0)
    # Default yaw: facing camera (-Y side when axis_sign == +1 -> yaw = 180 deg; +Y side when axis_sign == -1 -> yaw = 0 deg)
    face_cam_yaw = 180.0 if axis_sign > 0 else 0.0
    away_cam_yaw = 0.0 if axis_sign > 0 else 180.0

    # Pre-resolve non-OTS world coordinates when scene_blocking is active so partners face EACH OTHER cleanly!
    persistent_coords: dict[str, tuple[float, float]] = {}
    if scene_blocking and sz not in ("dirty_ots", "over_the_shoulder") and len(roster) >= 2:
        for cid in roster[:5]:
            anc = _get_anchor(cid)
            if anc is not None:
                persistent_coords[cid] = (anc.world_x, anc.world_y)

    mannequins: list[MannequinBlockingSpec] = []
    for idx, cid in enumerate(roster[:5]):
        ci = _stable_char_index(cid)
        ann_rgb = _ANNOTATED_CHAR_PALETTE[ci % len(_ANNOTATED_CHAR_PALETTE)]
        cln_rgb = _CLEAN_CHAR_PALETTE[ci % len(_CLEAN_CHAR_PALETTE)]
        anc = _get_anchor(cid)
        height_m = anc.height_m if anc is not None else _default_char_height_m(cid)
        seated = anc.seated if anc is not None else seated_default

        # Dirty OTS: index 0 is active speaker in midground; index 1 is occluded FG listener framing TRUE opposite edge!
        if sz in ("dirty_ots", "over_the_shoulder") and idx == 1:
            # Directional 180-degree OTS:
            # When scene_blocking is supplied, place FG listener strictly on the side matching their persistent world_x
            # relative to speaker (or opposite speaker's eyeline): if speaker looks camera_right (speaker on left),
            # FG listener stands on SCREEN-RIGHT (+0.30); if speaker looks camera_left (speaker on right),
            # FG listener stands on SCREEN-LEFT (-0.30)! Keeps 100% true shot-reverse-shot geography!
            if scene_blocking is not None:
                spk_anc = _get_anchor(roster[0])
                if spk_anc is not None and anc is not None and abs(anc.world_x - spk_anc.world_x) > 0.05:
                    fg_side_sign = 1.0 if anc.world_x > spk_anc.world_x else -1.0
                else:
                    fg_side_sign = 1.0 if look_sign > 0 else -1.0
                fg_x = 0.30 * fg_side_sign * axis_sign
                occl_yaw = (away_cam_yaw - (28.0 * fg_side_sign * axis_sign)) % 360.0
                head_off_s = -10.0 * fg_side_sign * axis_sign
                head_off_e = -12.0 * fg_side_sign * axis_sign
            else:
                fg_x = -0.26 * axis_sign
                occl_yaw = (away_cam_yaw + (28.0 * axis_sign)) % 360.0
                head_off_s = 10.0 * axis_sign
                head_off_e = 12.0 * axis_sign
            fg_y = cam_base_y * 0.48
            mannequins.append(
                MannequinBlockingSpec(
                    char_id=cid,
                    role_tag="fg_ots_occluded",
                    start_pos=(round(fg_x, 3), round(fg_y, 3), z_base),
                    end_pos=(round(fg_x, 3), round(fg_y, 3), z_base),
                    start_yaw_deg=round(occl_yaw, 1),
                    end_yaw_deg=round(occl_yaw, 1),
                    head_yaw_offset_start_deg=round(head_off_s, 1),
                    head_yaw_offset_end_deg=round(head_off_e, 1),
                    height_m=height_m,
                    seated=seated,
                    mouth_occluded_fm18=True,
                    annotated_rgb=ann_rgb,
                    clean_rgb=cln_rgb,
                )
            )
            continue

        # Persistent Scene Blocking Mode: lock exact world (x, y) & turn characters naturally toward each other!
        if cid in persistent_coords:
            sx, sy = persistent_coords[cid]
            # Turn 55% toward focal partner & 45% open toward camera ("cheating to lens" cinema blocking!)
            others = [xy for k, xy in persistent_coords.items() if k != cid]
            if others:
                tgt_xy = (
                    sum(o[0] for o in others) / len(others),
                    sum(o[1] for o in others) / len(others),
                )
                partner_yaw = _yaw_facing_target((sx, sy), tgt_xy, face_cam_yaw)
                # Blend gracefully toward camera so faces stay 3/4 readable (never flat profile or parallel wax!)
                diff = ((partner_yaw - face_cam_yaw + 180.0) % 360.0) - 180.0
                syaw = (face_cam_yaw + max(-48.0, min(48.0, diff * 0.62))) % 360.0
            else:
                syaw = (face_cam_yaw + look_sign * 16.0) % 360.0
        elif len(roster) == 1 or (sz in ("dirty_ots", "over_the_shoulder") and idx == 0):
            if sz in ("dirty_ots", "over_the_shoulder") and scene_blocking is not None:
                # Offset active speaker slightly toward their true side of frame (opposite FG listener)
                spk_side = -1.0 if look_sign > 0 else 1.0
                sx, sy = 0.14 * spk_side * axis_sign, 0.35 * axis_sign
                syaw = (face_cam_yaw + look_sign * 20.0) % 360.0
            else:
                sx, sy = 0.0, 0.35 * axis_sign
                syaw = (face_cam_yaw + look_sign * 16.0) % 360.0
        elif pat == "L":
            # L-pattern: depth-staggered foreground + midground perpendicular blocking with mutual facing
            coords_l = [(-0.55, 0.85), (0.68, -0.35), (0.10, 1.55), (-1.20, 0.20), (1.35, 0.70)]
            bx, by = coords_l[idx % len(coords_l)]
            sx, sy = bx * axis_sign, by * axis_sign
            syaw = (face_cam_yaw + (-28.0 if bx < 0 else (28.0 if bx > 0.2 else -10.0)) * axis_sign) % 360.0
        elif pat == "A":
            # A-pattern: triangular apex blocking (power speaker upstage center, two flanking)
            coords_a = [(0.0, 1.15), (-0.92, -0.15), (0.92, -0.15), (-1.45, 0.65), (1.45, 0.65)]
            bx, by = coords_a[idx % len(coords_a)]
            sx, sy = bx * axis_sign, by * axis_sign
            syaw = (face_cam_yaw + (0.0 if idx == 0 else (-25.0 if bx < 0 else 25.0))) % 360.0
        else:
            # I-pattern / standard lateral depth staging
            spread = 0.95
            offset = (idx - (min(len(roster), 5) - 1) / 2.0) * spread
            depth_stagger = (0.45 if (idx % 2 == 0) else -0.25) * axis_sign
            sx, sy = offset * axis_sign, depth_stagger
            syaw = (face_cam_yaw + (18.0 if offset < 0 else -18.0)) % 360.0

        # Basic blocking motion ONLY when mobile_staging is enabled (smooth position/head shift, 0 fake arm rig)
        ex, ey, eyaw = sx, sy, syaw
        head_start, head_end = 0.0, 0.0
        is_speaker = active_speaker is not None and cid.upper() == active_speaker.upper()
        if mobile and idx == 0:
            # Hero walks/steps slightly forward & laterally across frame depth on locked/subtle camera
            sx = sx - 0.55 * axis_sign
            sy = sy + 0.95 * axis_sign
            ex = sx + 0.75 * axis_sign
            ey = sy - 1.10 * axis_sign
            eyaw = (syaw + 14.0 * axis_sign) % 360.0
            head_start = -10.0 * axis_sign
            head_end = 8.0 * axis_sign
        elif not is_speaker and len(roster) >= 2 and active_speaker is not None:
            # Silent co-present listener turns 3/4 away slightly to keep FM-18 clear
            head_start = 15.0 * axis_sign
            head_end = 18.0 * axis_sign

        mannequins.append(
            MannequinBlockingSpec(
                char_id=cid,
                role_tag="active_speaker" if is_speaker else ("silent_depth" if idx < 3 else "background"),
                start_pos=(round(sx, 3), round(sy, 3), z_base),
                end_pos=(round(ex, 3), round(ey, 3), z_base),
                start_yaw_deg=round(syaw, 1),
                end_yaw_deg=round(eyaw, 1),
                head_yaw_offset_start_deg=round(head_start, 1),
                head_yaw_offset_end_deg=round(head_end, 1),
                height_m=height_m,
                seated=seated,
                mouth_occluded_fm18=False,
                annotated_rgb=ann_rgb,
                clean_rgb=cln_rgb,
            )
        )
    return mannequins


def _compute_camera_trajectory(
    shot: Mapping[str, Any],
    mannequins: Sequence[MannequinBlockingSpec],
    *,
    axis_sign: float,
) -> CameraTrajectory3DSpec:
    """Resolve all 74 camera movements + 13 emotions + Katz Optical Coupling into 3D camera keyframes."""
    cm = shot.get("camera_movement") or {}
    if not isinstance(cm, Mapping):
        cm = {"movement_id": str(cm or "locked_off_static")}
    mid = str(cm.get("movement_id") or "locked_off_static").strip().lower()
    if mid not in CAMERA_MOVEMENT_REGISTRY:
        mid = "locked_off_static"
    mspec = get_movement(mid)

    lens = shot.get("lens") or {}
    if not isinstance(lens, Mapping):
        lens = {}
    focal_start = _resolve_focal_mm(lens)
    focal_end = focal_start

    sz = str(shot.get("shot_size") or "medium").strip().lower()
    lvl = str(shot.get("camera_level") or "eye_level").strip().lower()
    emo = str(shot.get("emotion") or "calm").strip().lower()
    emo_int = max(0.0, min(1.0, float(shot.get("emotion_intensity") or 0.55)))

    cam_z, tgt_z_off = _CAMERA_LEVEL_HEIGHT_M.get(lvl, (1.56, 0.0))
    base_dist = _SHOT_SIZE_DISTANCE_M.get(sz, 3.0)
    # Compensate camera distance gracefully for telephoto / wide focal lengths so subject stays properly framed
    lens_scale = max(0.65, min(1.65, focal_start / 45.0))
    eff_dist = max(1.05, min(6.8, base_dist * (0.68 + 0.32 * lens_scale)))

    # Primary aim target = active speaker or average of first 2 non-occluded subjects
    focus_chars = [m for m in mannequins if not m.mouth_occluded_fm18] or list(mannequins)
    if focus_chars:
        tx0 = sum(m.start_pos[0] for m in focus_chars[:2]) / min(2, len(focus_chars))
        ty0 = sum(m.start_pos[1] for m in focus_chars[:2]) / min(2, len(focus_chars))
        tx1 = sum(m.end_pos[0] for m in focus_chars[:2]) / min(2, len(focus_chars))
        ty1 = sum(m.end_pos[1] for m in focus_chars[:2]) / min(2, len(focus_chars))
        tz = (1.18 if focus_chars[0].seated else 1.52) + tgt_z_off
    else:
        tx0, ty0, tx1, ty1, tz = 0.0, 0.4 * axis_sign, 0.0, 0.4 * axis_sign, 1.35 + tgt_z_off

    # Camera sits on the -Y side for Axis A (axis_sign=+1), or +Y side for Axis B 180-deg reverse (axis_sign=-1)
    if sz in ("dirty_ots", "over_the_shoulder"):
        # Aim cleanly past foreground listener's sloping shoulder + back-of-head toward active speaker
        # Adapt camera lateral offset dynamically to whichever side the FG occluded shoulder occupies!
        fg_man = next((m for m in mannequins if m.mouth_occluded_fm18), None)
        if fg_man is not None and abs(fg_man.start_pos[0]) > 1e-3:
            fg_side = 1.0 if (fg_man.start_pos[0] * axis_sign) > 0 else -1.0
        else:
            fg_side = -1.0
        cx0 = tx0 + 0.56 * fg_side * axis_sign
        cy0 = ty0 - max(2.85, eff_dist) * axis_sign
        tx0 = tx0 - 0.08 * fg_side * axis_sign
        tx1 = tx1 - 0.08 * fg_side * axis_sign
    else:
        cx0 = tx0
        cy0 = ty0 - eff_dist * axis_sign
    cz0 = cam_z
    cx1, cy1, cz1 = cx0, cy0, cz0

    roll0 = 5.5 if lvl == "dutch_slight" else 0.0
    roll1 = roll0
    arc_deg = 0.0
    handheld_amp = 0.0
    handheld_freq = 0.65
    rack_start: float | None = None
    rack_end: float | None = None

    # Intensity multiplier scaled by movement intensity & emotion intensity
    int_mult = {"static": 0.0, "subtle": 0.72, "moderate": 1.0, "aggressive": 1.38}.get(mspec.motion_intensity, 1.0)
    scale = int_mult * (0.78 + 0.42 * emo_int)

    # Categorized physical 3D camera kinematics across all 74 registry movements
    if mid in ("slow_push_in", "dolly_in", "push_in_to_close_up", "drone_push_in", "through_opening_push"):
        step = min(eff_dist * 0.46, (0.95 if mid == "slow_push_in" else 1.45) * scale)
        cy1 = cy0 + step * axis_sign
        if mid == "through_opening_push":
            cx0 -= 0.18 * axis_sign
    elif mid in ("dolly_out", "slow_pull_back", "pull_back_reveal", "drone_pull_back"):
        step = min(2.4, 1.25 * scale)
        cy1 = cy0 - step * axis_sign
        cz1 = cz0 + (0.28 if "drone" in mid else 0.06)
    elif mid == "foreground_reveal":
        # True Reveal: controlled 0.70m lateral dolly so foreground edge pillar clears screen-left OUT of frame
        cx0 = tx0 - 0.45 * axis_sign
        cx1 = tx0 + 0.25 * axis_sign
        cy1 = cy0 + 0.15 * axis_sign
    elif mid == "depth_reveal":
        # Subtle layered depth reveal (0.35m lateral glide + optical focus shift)
        cx0 = tx0 - 0.20 * axis_sign
        cx1 = tx0 + 0.15 * axis_sign
        rack_start = max(0.75, eff_dist * 0.50)
        rack_end = eff_dist
    elif mid in ("truck_left", "micro_slider_left"):
        dx = (0.42 if "micro" in mid else 1.25) * scale
        cx0 = tx0 + dx * 0.5 * axis_sign
        cx1 = tx0 - dx * 0.5 * axis_sign
    elif mid in ("truck_right", "micro_slider_right"):
        dx = (0.42 if "micro" in mid else 1.25) * scale
        cx0 = tx0 - dx * 0.5 * axis_sign
        cx1 = tx0 + dx * 0.5 * axis_sign
    elif mid in ("parallax_movement", "tracking_follow", "tracking_lead", "steadicam_follow", "gimbal_tracking", "vehicle_tracking", "over_the_shoulder_tracking"):
        dx = (0.55 if "over_the_shoulder" in mid else 1.15) * scale
        cx0 = tx0 - dx * 0.5 * axis_sign
        cx1 = tx1 + dx * 0.5 * axis_sign
        cy1 = ty1 - eff_dist * axis_sign
        handheld_amp = _EMOTION_HANDHELD_AMP.get(emo, 0.010) * 0.65
    elif mid in ("arc_shot", "partial_orbit", "orbit_180", "orbit_360"):
        arc_deg = {"arc_shot": 28.0, "partial_orbit": 45.0, "orbit_180": 150.0, "orbit_360": 320.0}[mid] * axis_sign
    elif mid in ("slow_pan", "pan_reveal", "whip_pan", "whip_pan_transition"):
        span = 1.45 if "whip" in mid else 0.95 * scale
        tx0 = tx0 - span * 0.5 * axis_sign
        tx1 = tx1 + span * 0.5 * axis_sign
    elif mid in ("tilt_up", "tilt_down", "whip_tilt"):
        dz = 0.65 * scale * (1.0 if "up" in mid else -1.0)
        tz_start = tz - dz * 0.45
        tz_end = tz + dz * 0.55
        return CameraTrajectory3DSpec(
            movement_id=mid,
            speed_profile=mspec.speed_profile,
            start_loc=(round(cx0, 3), round(cy0, 3), round(cz0, 3)),
            end_loc=(round(cx1, 3), round(cy1, 3), round(cz1, 3)),
            start_target=(round(tx0, 3), round(ty0, 3), round(tz_start, 3)),
            end_target=(round(tx1, 3), round(ty1, 3), round(tz_end, 3)),
            focal_mm_start=round(focal_start, 1),
            focal_mm_end=round(focal_end, 1),
            roll_deg_start=round(roll0, 2),
            roll_deg_end=round(roll1, 2),
            handheld_amp_m=round(handheld_amp, 4),
            handheld_freq_hz=handheld_freq,
            arc_orbit_deg=0.0,
        )
    elif mid in ("pedestal_up", "crane_up", "drone_fly_over"):
        lift = (0.48 if "pedestal" in mid else 1.15) * scale
        cz0 = max(0.85, cz0 - lift * 0.3)
        cz1 = min(3.05, cz0 + lift)
        if "drone" in mid:
            cy1 = cy0 + 1.4 * axis_sign
    elif mid in ("pedestal_down", "crane_down"):
        drop = (0.48 if "pedestal" in mid else 1.15) * scale
        cz0 = min(2.95, cz0 + drop * 0.5)
        cz1 = max(0.85, cz0 - drop)
    elif mid in ("slow_zoom_in", "crash_zoom"):
        focal_end = min(135.0, focal_start * (1.75 if mid == "crash_zoom" else 1.28))
    elif mid in ("slow_zoom_out",):
        focal_end = max(20.0, focal_start * 0.76)
    elif mid == "dolly_zoom":
        # Hitchcock vertigo counter-dolly + optical focal expansion
        cy1 = cy0 - 1.35 * axis_sign
        focal_end = min(120.0, focal_start * 1.68)
    elif mid in ("rack_focus", "reveal_from_blur"):
        rack_start = max(0.65, eff_dist * 0.45)
        rack_end = eff_dist
    elif mid in ("dutch_roll",):
        roll0 = -4.0
        roll1 = 8.5 * axis_sign
    elif mid in ("subtle_handheld", "aggressive_handheld", "slow_floating_camera", "pov_walking", "body_mounted_snorricam"):
        base_amp = _EMOTION_HANDHELD_AMP.get(emo, 0.012)
        if mid == "aggressive_handheld":
            handheld_amp = max(0.032, base_amp * 1.8)
            handheld_freq = 1.45
        elif mid == "slow_floating_camera":
            handheld_amp = 0.018
            handheld_freq = 0.35
            cx1 = cx0 + 0.35 * axis_sign
        elif mid == "pov_walking":
            handheld_amp = 0.025
            handheld_freq = 1.60
            cy1 = cy0 + 1.25 * axis_sign
        else:
            handheld_amp = base_amp
            handheld_freq = 0.75
    elif mid in ("locked_off_static", "locked_timelapse"):
        pass
    else:
        # Safe subtle cinema motion for any remaining specialized movement_id in the 74-move registry
        if mspec.execution_domain == "CAMERA_TRANSLATION":
            cy1 = cy0 + 0.55 * scale * axis_sign
        elif mspec.execution_domain == "CAMERA_ROTATION":
            tx1 = tx0 + 0.65 * scale * axis_sign

    return CameraTrajectory3DSpec(
        movement_id=mid,
        speed_profile=mspec.speed_profile,
        start_loc=(round(cx0, 3), round(cy0, 3), round(cz0, 3)),
        end_loc=(round(cx1, 3), round(cy1, 3), round(cz1, 3)),
        start_target=(round(tx0, 3), round(ty0, 3), round(tz, 3)),
        end_target=(round(tx1, 3), round(ty1, 3), round(tz, 3)),
        focal_mm_start=round(focal_start, 1),
        focal_mm_end=round(focal_end, 1),
        roll_deg_start=round(roll0, 2),
        roll_deg_end=round(roll1, 2),
        handheld_amp_m=round(handheld_amp, 4),
        handheld_freq_hz=round(handheld_freq, 3),
        arc_orbit_deg=round(arc_deg, 1),
        dof_fstop=2.0 if focal_start >= 75.0 else 2.8,
        rack_focus_start_m=round(rack_start, 3) if rack_start is not None else None,
        rack_focus_end_m=round(rack_end, 3) if rack_end is not None else None,
    )


def compile_shot_3d_spec(
    shot: Mapping[str, Any],
    *,
    fps: int = 24,
    width: int = 960,
    height: int = 540,
    max_duration_sec: float = 8.0,
    scene_blocking: Mapping[str, CharacterWorldAnchor | Mapping[str, Any]] | None = None,
) -> BlenderShot3DSpec:
    """Compile a single `CinematicShotSpec` dict into a deterministic `BlenderShot3DSpec`."""
    sid = str(shot.get("shot_id") or "SC01_SH001").strip()
    sc_id = str(shot.get("scene_id") or sid.split("_")[0] or "SC01").strip()
    cm = shot.get("camera_movement") or {}
    if not isinstance(cm, Mapping):
        cm = {"movement_id": str(cm or "locked_off_static")}
    cc = shot.get("camera_continuity") or {}
    if not isinstance(cc, Mapping):
        cc = {}

    raw_frames = int(
        cm.get("duration_frames")
        or shot.get("planned_duration_frames")
        or round(float(shot.get("duration_sec") or 4.0) * fps)
    )
    clamped_frames = max(int(fps * 2), min(int(round(max_duration_sec * fps)), raw_frames))

    axis_slot = _infer_axis_slot(shot)
    axis_side = str(cc.get("axis_side") or ("right_of_axis" if axis_slot == "axis_b" else "left_of_axis"))
    axis_sign = -1.0 if axis_slot == "axis_b" else 1.0

    sz = str(shot.get("shot_size") or "medium").strip().lower()
    lvl = str(shot.get("camera_level") or "eye_level").strip().lower()
    emo = str(shot.get("emotion") or "calm").strip().lower()
    emo_int = max(0.0, min(1.0, float(shot.get("emotion_intensity") or 0.55)))
    mid = str(cm.get("movement_id") or "locked_off_static").strip().lower()
    lens = shot.get("lens") or {}
    focal_mm = _resolve_focal_mm(lens if isinstance(lens, Mapping) else {})

    is_interior = _infer_is_interior(shot)
    ctx_blob = f"{shot.get('scene_context', '')} {shot.get('story_beat', '')}".lower()
    has_table = is_interior and any(k in ctx_blob for k in ("dining", "table", "desk", "study", "office", "boardroom", "cafe", "bar"))
    explicit_fg_move = mid in ("foreground_reveal", "depth_reveal", "through_opening_push")
    tight_sz = sz in ("close_up", "extreme_close_up", "insert", "medium_close_up")
    if "has_foreground_parallax" in shot and shot.get("has_foreground_parallax") is not None:
        has_fg_parallax = bool(shot["has_foreground_parallax"])
    elif explicit_fg_move:
        has_fg_parallax = True
    elif (not is_interior) or tight_sz:
        has_fg_parallax = False
    else:
        has_fg_parallax = (
            focal_mm <= 38.0
            or mid in ("dolly_in", "slow_push_in", "parallax_movement")
            or sz in ("wide", "medium_wide")
        )

    est_cam_y = -_SHOT_SIZE_DISTANCE_M.get(sz, 3.0) * axis_sign
    mannequins = _compute_mannequins(
        shot,
        axis_sign=axis_sign,
        cam_base_y=est_cam_y,
        has_table=has_table,
        scene_blocking=scene_blocking,
    )
    cam = _compute_camera_trajectory(shot, mannequins, axis_sign=axis_sign)

    pat = str(cc.get("staging_pattern") or "").strip().upper()
    raw_pos = cc.get("staging_position")
    pos_int = int(raw_pos) if raw_pos is not None and str(raw_pos).strip() != "" else None
    mob = bool(cc.get("mobile_staging", False))
    light_dir = str(cc.get("lighting_direction") or "key_left_soft_warm").strip()

    katz_tag = f"Katz:{pat or '-'}{pos_int if pos_int is not None else ''}"
    hud = (
        f"{sid} | {sz.upper()} | {int(round(cam.focal_mm_start))}mm | {lvl} | "
        f"{cam.movement_id} | {katz_tag} | {axis_slot.upper()} | {emo}({emo_int:.2f})"
    )

    return BlenderShot3DSpec(
        shot_id=sid,
        scene_id=sc_id,
        fps=int(fps),
        duration_frames=clamped_frames,
        duration_sec=round(clamped_frames / float(fps), 3),
        width=int(width),
        height=int(height),
        shot_size=sz,
        camera_level=lvl,
        emotion=emo,
        emotion_intensity=round(emo_int, 3),
        axis_side=axis_side,
        staging_pattern=pat,
        staging_position=pos_int,
        mobile_staging=mob,
        lighting_direction=light_dir,
        has_foreground_parallax=bool(has_fg_parallax),
        has_table_block=bool(has_table),
        room_size_m=(11.0, 12.0, 3.6),
        mannequins=mannequins,
        camera=cam,
        hud_label=hud,
        story_beat=str(shot.get("story_beat") or "")[:160],
        is_interior=bool(is_interior),
    )


def compile_plan_to_3d_specs(
    shots: Sequence[Mapping[str, Any]],
    *,
    fps: int = 24,
    width: int = 960,
    height: int = 540,
    max_duration_sec: float = 8.0,
    use_persistent_scene_blocking: bool = True,
    explicit_scene_overrides: Mapping[str, Mapping[str, Mapping[str, Any]]] | None = None,
) -> list[BlenderShot3DSpec]:
    bmap = (
        build_scene_blocking_map(shots, explicit_scene_overrides=explicit_scene_overrides)
        if use_persistent_scene_blocking
        else {}
    )
    out: list[BlenderShot3DSpec] = []
    for s in shots:
        sid = str(s.get("shot_id") or "")
        sc_id = str(s.get("scene_id") or (sid.split("_")[0] if sid else "SC01")).strip()
        out.append(
            compile_shot_3d_spec(
                s,
                fps=fps,
                width=width,
                height=height,
                max_duration_sec=max_duration_sec,
                scene_blocking=bmap.get(sc_id) if use_persistent_scene_blocking else None,
            )
        )
    return out


LOCKED_FRAME_CHECKLIST_ITEMS: tuple[str, ...] = (
    "face_matches_character_ref",
    "wardrobe_matches_character_ref",
    "props_and_set_match_location_ref",
    "surfaces_smooth_zero_greybox_bleed",
    "zero_garbled_or_weird_text",
    "lips_closed_t0",
    "eyeline_direction_correct",
)

CLIP_DECISION_OPTIONS: tuple[str, ...] = (
    "keep",
    "trim",
    "resize",
    "redo_step3_camera_only",
)

_NUMBER_WORDS_EN: dict[int, str] = {
    1: "one",
    2: "two",
    3: "three",
    4: "four",
    5: "five",
    6: "six",
    7: "seven",
    8: "eight",
    9: "nine",
    10: "ten",
    11: "eleven",
    12: "twelve",
}


def audit_previz_geometry_safety(spec: BlenderShot3DSpec) -> dict[str, Any]:
    """Step 1 Previz Geometry Safety Audit BEFORE locking a frame or moving to Step 2.

    Verifies:
    1. Exact 16:9 aspect ratio, 24fps, valid focal length & camera height.
    2. Bounded dolly travel (dolly must not be overly large for interior/reveal framing).
    3. Foreground obstacle clearance (foreground prop/pillar must not sit too close to lens).
    4. End-frame (`t100`) face occlusion clearance (foreground pillar must never block any face at `t100`).
    """
    cam = spec.camera
    issues: list[str] = []
    warnings: list[str] = []

    aspect = float(spec.width) / float(max(1, spec.height))
    aspect_ok = abs(aspect - (16.0 / 9.0)) <= 0.02
    if not aspect_ok:
        issues.append(f"ASPECT_NOT_16_9:{spec.width}x{spec.height}")

    fps_ok = int(spec.fps) == 24
    if not fps_ok:
        issues.append(f"FPS_NOT_24:{spec.fps}")

    focal_ok = 16.0 <= float(cam.focal_mm_start) <= 150.0 and 16.0 <= float(cam.focal_mm_end) <= 150.0
    height_ok = 0.50 <= float(cam.start_loc[2]) <= 3.50 and 0.50 <= float(cam.end_loc[2]) <= 3.50
    if not focal_ok:
        issues.append(f"INVALID_FOCAL_MM:{cam.focal_mm_start}..{cam.focal_mm_end}")
    if not height_ok:
        issues.append(f"INVALID_CAMERA_HEIGHT_M:{cam.start_loc[2]:.2f}..{cam.end_loc[2]:.2f}")

    dolly_xy_m = math.hypot(cam.end_loc[0] - cam.start_loc[0], cam.end_loc[1] - cam.start_loc[1])
    dolly_limit_m = 0.85 if cam.movement_id == "foreground_reveal" else 1.60
    dolly_ok = dolly_xy_m <= dolly_limit_m
    if not dolly_ok:
        issues.append(
            f"EXCESSIVE_DOLLY_TRAVEL:{dolly_xy_m:.2f}m>{dolly_limit_m:.2f}m"
        )

    fg_clearance_m: float | None = None
    fg_clearance_ok = True
    end_frame_face_clear_ok = True
    min_end_face_angle_deg: float | None = None

    if spec.has_foreground_parallax and spec.shot_size not in ("dirty_ots", "over_the_shoulder"):
        ax = -1.0 if spec.axis_side == "right_of_axis" else 1.0
        cx0, cy0, _ = cam.start_loc
        tx0, ty0, _ = cam.start_target
        if cam.movement_id == "foreground_reveal":
            fg_u = 0.48
            fg_x = cx0 + (tx0 - cx0) * fg_u - 0.70 * ax
            fg_y = cy0 + (ty0 - cy0) * fg_u
        else:
            fg_x = cx0 - 0.95 * ax
            fg_y = cy0 + (ty0 - cy0) * 0.42

        dist_start = math.hypot(fg_x - cam.start_loc[0], fg_y - cam.start_loc[1])
        dist_end = math.hypot(fg_x - cam.end_loc[0], fg_y - cam.end_loc[1])
        fg_clearance_m = round(min(dist_start, dist_end), 3)
        if fg_clearance_m < 0.85:
            fg_clearance_ok = False
            issues.append(f"FOREGROUND_TOO_CLOSE_TO_CAMERA:{fg_clearance_m:.2f}m<0.85m")

        # End-frame t100 face occlusion check against foreground pillar
        ex, ey, _ = cam.end_loc
        v_fg_x = fg_x - ex
        v_fg_y = fg_y - ey
        d_fg = math.hypot(v_fg_x, v_fg_y)
        for m in spec.mannequins:
            if m.mouth_occluded_fm18:
                continue
            v_ch_x = m.end_pos[0] - ex
            v_ch_y = m.end_pos[1] - ey
            d_ch = math.hypot(v_ch_x, v_ch_y)
            if d_fg > 1e-4 and d_ch > d_fg + 0.10:
                cos_ang = max(-1.0, min(1.0, (v_fg_x * v_ch_x + v_fg_y * v_ch_y) / (d_fg * d_ch)))
                ang_deg = math.degrees(math.acos(cos_ang))
                if min_end_face_angle_deg is None or ang_deg < min_end_face_angle_deg:
                    min_end_face_angle_deg = round(ang_deg, 2)
                if ang_deg < 6.0:
                    end_frame_face_clear_ok = False
                    issues.append(f"END_FRAME_T100_FACE_OCCLUDED:{m.char_id}({ang_deg:.1f}deg)")

    if cam.movement_id in STATIC_OR_MICRO_MOVEMENTS and not spec.mobile_staging:
        warnings.append("STATIC_CAMERA_CANDIDATE_FOR_SKIP_FAST_PATH")

    return {
        "ok": len(issues) == 0,
        "shot_id": spec.shot_id,
        "scene_set_id": f"{spec.scene_id}_SET",
        "required_inspection_frames": ["t0", "t50", "t100"],
        "issues": issues,
        "warnings": warnings,
        "metrics": {
            "aspect_ratio": round(aspect, 4),
            "fps": int(spec.fps),
            "focal_mm_start": cam.focal_mm_start,
            "camera_height_m": cam.start_loc[2],
            "dolly_travel_m": round(dolly_xy_m, 3),
            "dolly_limit_m": dolly_limit_m,
            "foreground_clearance_m": fg_clearance_m,
            "min_end_face_angle_deg": min_end_face_angle_deg,
            "aspect_16_9_ok": aspect_ok,
            "fps_24_ok": fps_ok,
            "focal_and_height_ok": focal_ok and height_ok,
            "dolly_ok": dolly_ok,
            "foreground_clearance_ok": fg_clearance_ok,
            "end_frame_face_clear_ok": end_frame_face_clear_ok,
        },
    }


def compile_blender_camera_motion_prose(spec: BlenderShot3DSpec) -> str:
    """Emit pure 2D screen-space I2V camera movement + lighting prose derived from Blender 3D keyframes.

    Translates 3D keyframe deltas into pure 2D screen-space directions with explicit 0% / 50% / 100%
    milestones, explicit 1920x1080 (16:9) 24fps format, `strictly` duration phrasing, and foreground
    bounds — strictly ZERO Blender world vectors (`dx=`, `dy=`, `dz=`).
    """
    cam = spec.camera
    axis_sign = -1.0 if spec.axis_side == "right_of_axis" else 1.0
    dx_cam = (cam.end_loc[0] - cam.start_loc[0]) * axis_sign
    dy_cam = (cam.end_loc[1] - cam.start_loc[1]) * axis_sign
    dz_cam = cam.end_loc[2] - cam.start_loc[2]
    df = cam.focal_mm_end - cam.focal_mm_start
    dur_s = max(3, int(round(spec.duration_sec)))

    cam_side = "left" if (dx_cam < -0.05 or cam.movement_id in {"truck_left", "micro_slider_left"}) else "right"
    bg_drift = "screen-right" if cam_side == "left" else "screen-left"
    fg_edge = "right edge" if cam_side == "left" else "left edge"
    opposite_edge = "left edge" if fg_edge == "right edge" else "right edge"

    mid_desc_map = {
        "locked_off_static": f"locked-off static tripod over strictly {dur_s} seconds preserving exact Frame-0 framing with zero drift",
        "slow_push_in": f"slow, steady forward dolly push-in over strictly {dur_s} seconds gradually tightening framing",
        "dolly_in": f"smooth forward dolly-in over strictly {dur_s} seconds with natural foreground-to-background parallax",
        "dolly_out": f"smooth backward dolly pull-out over strictly {dur_s} seconds revealing surrounding room depth",
        "slow_pull_back": f"gentle slow pull-back over strictly {dur_s} seconds creating emotional distance",
        "foreground_reveal": (
            f"smooth lateral dolly reveal moving camera-{cam_side} over strictly {dur_s} seconds so the dark soft-focus "
            f"foreground {fg_edge} clears steadily {bg_drift} out of frame"
        ),
        "depth_reveal": f"controlled layered depth reveal over strictly {dur_s} seconds shifting clarity onto the deeper midground plane",
        "micro_slider_right": f"subtle controlled camera slider glide camera-right over strictly {dur_s} seconds with gentle screen-left parallax",
        "micro_slider_left": f"subtle controlled camera slider glide camera-left over strictly {dur_s} seconds with gentle screen-right parallax",
        "truck_right": f"steady lateral camera truck moving camera-right over strictly {dur_s} seconds",
        "truck_left": f"steady lateral camera truck moving camera-left over strictly {dur_s} seconds",
        "subtle_handheld": f"subtle organic breathing handheld camera over strictly {dur_s} seconds matching emotional tension",
        "arc_shot": f"controlled partial arc orbit ({abs(cam.arc_orbit_deg):.0f} degrees) around the subjects over strictly {dur_s} seconds",
        "rack_focus": f"locked camera over strictly {dur_s} seconds with smooth optical rack focus shift from foreground to midground subject",
        "slow_pan": f"steady horizontal pan over strictly {dur_s} seconds following the eyeline across the room",
        "tilt_up": f"smooth vertical tilt up over strictly {dur_s} seconds",
        "tilt_down": f"smooth vertical tilt down over strictly {dur_s} seconds",
        "pedestal_up": f"smooth vertical pedestal rise over strictly {dur_s} seconds",
        "pedestal_down": f"smooth vertical pedestal descent over strictly {dur_s} seconds",
    }
    motion_clause = mid_desc_map.get(
        cam.movement_id,
        f"controlled {cam.movement_id.replace('_', ' ')} camera movement over strictly {dur_s} seconds",
    )

    lens_note = (
        f"smooth optical lens shift from {cam.focal_mm_start:.0f}mm to {cam.focal_mm_end:.0f}mm"
        if abs(df) > 0.5
        else f"fixed {cam.focal_mm_start:.0f}mm prime"
    )

    if cam.movement_id == "foreground_reveal":
        screenspace_lock = (
            f"Preserve exact Frame-0 scale; 0% foreground column occupies 12% to 15% on the {fg_edge}; "
            f"50% column recedes halfway {bg_drift} as background shifts gently {bg_drift} in true 3D parallax; "
            f"100% foreground edge clears out of frame, never crossing to the {opposite_edge} and never blocking "
            "character faces, with no duplicate foreground columns, no pan, no tilt, no zoom"
        )
    elif cam.movement_id in {"truck_right", "truck_left", "micro_slider_right", "micro_slider_left"} or abs(dx_cam) > 0.12:
        screenspace_lock = (
            f"Preserve exact Frame-0 scale; 0% exact opening composition; 50% steady camera-{cam_side} slide with "
            f"foreground drifting {bg_drift} faster than background; 100% gentle settled end framing with foreground "
            f"staying bounded on its original side, never crossing to the {opposite_edge} and keeping character faces "
            "unobstructed with no duplicate foreground columns, no pan, no tilt, no zoom"
        )
    elif cam.movement_id in {"locked_off_static", "rack_focus", "reveal_from_blur", "locked_timelapse"}:
        screenspace_lock = (
            "Preserve exact Frame-0 framing across 0%, 50%, and 100% with locked screen edges, strictly zero pan, "
            "zero tilt, zero zoom, and zero drift"
        )
    elif dy_cam > 0.15:
        screenspace_lock = (
            "Preserve exact Frame-0 start scale; 0% locked opening frame; 50% smooth forward push-in with foreground "
            "edges clearing outward; 100% subtly tighter framing with background expanded gently in 3D parallax, "
            "keeping faces unobstructed with no sudden crop-in, no pan, no tilt"
        )
    elif dy_cam < -0.15:
        screenspace_lock = (
            "Preserve exact Frame-0 start scale; 0% locked opening frame; 50% steady pull-back revealing room depth; "
            "100% wider settled composition with background contracted gently inward, keeping faces unobstructed "
            "with no pan, no tilt, no zoom jump"
        )
    elif abs(dz_cam) > 0.12:
        vert_bg = "screen-downward" if dz_cam > 0 else "screen-upward"
        screenspace_lock = (
            f"Preserve exact Frame-0 start framing; 0% opening height; 50% smooth vertical glide with foreground "
            f"clearing {vert_bg} faster than background; 100% settled end framing keeping faces unobstructed with no zoom drift"
        )
    else:
        screenspace_lock = (
            "Preserve exact Frame-0 framing and scale across 0%, 50%, and 100% with natural 3D depth parallax, "
            "keeping character faces unobstructed and zero unscripted zoom jumps"
        )

    lvl_prose = {
        "eye_level": f"eye-level ({cam.start_loc[2]:.2f}m height)",
        "slightly_low": f"slightly low power angle ({cam.start_loc[2]:.2f}m height looking gently upward)",
        "low_angle": f"low angle ({cam.start_loc[2]:.2f}m height)",
        "slightly_high": f"slightly high vulnerability angle ({cam.start_loc[2]:.2f}m height looking gently down)",
        "high_angle": f"high angle ({cam.start_loc[2]:.2f}m height)",
        "overhead": "overhead top-down angle",
        "dutch_slight": f"subtle {cam.roll_deg_start:+.1f}-degree Dutch tilt",
    }.get(spec.camera_level, spec.camera_level.replace("_", " "))

    ld = spec.lighting_direction.lower()
    key_side = "left" if "left" in ld else ("right" if "right" in ld else "left")
    rim_side = "right" if key_side == "left" else "left"
    tone = "warm amber tungsten" if "warm" in ld else "cool twilight"
    light_clause = (
        f"Lighting: soft {tone} key light from the {key_side}, subtle {tone} rim separation from the {rim_side}, "
        f"deep chiaroscuro 4:1–6:1 contrast, Kodak 2383 35mm cinema film look."
    )

    char_notes: list[str] = []
    for m in spec.mannequins:
        side = "screen-left" if m.start_pos[0] < -0.15 else ("screen-right" if m.start_pos[0] > 0.15 else "center")
        if m.mouth_occluded_fm18:
            char_notes.append(f"{m.char_id} in blurred foreground {side} seen strictly 3/4 from behind (mouth occluded)")
        else:
            posture = "seated" if m.seated else "standing"
            move_txt = " stepping smoothly forward" if m.start_pos != m.end_pos else ""
            char_notes.append(f"{m.char_id} ({posture} {side}{move_txt})")

    blocking_clause = f"Blocking: {'; '.join(char_notes)}." if char_notes else ""
    return (
        f"Camera: 1920x1080 (16:9) 24fps, {lens_note}, {lvl_prose}, {motion_clause}. "
        f"Screen-Space Parallax Lock: {screenspace_lock}. "
        f"Single unbroken shot, strictly zero internal scene cuts. "
        f"{blocking_clause} {light_clause}"
    ).strip()


def build_muse_pa3_storyboard_prompt(
    spec: BlenderShot3DSpec,
    *,
    blender_still_filename: str,
    location_ref_filename: str,
    character_ref_map: Mapping[str, str],
    scene_action_description: str,
    is_silent_or_t0_closed_mouth: bool = True,
    eyeline_note: str = "",
) -> str:
    """Step 2 Locked-Frame Prompt: single-pass image from Blender t0 + Character Ref + Location Ref.

    Strictly separates roles:
    - Blender t0 PNG -> ONLY composition, camera angle, lens perspective, & lighting direction.
    - Character Ref PNGs -> ONLY real human faces, hair, age, & exact wardrobe.
    - Location Ref PNG -> ONLY real walls, architecture, furniture, & material surfaces.
    Enforces smooth real surfaces, zero garbled text, closed lips, and exact eyeline; fix frame HERE before Step 3 I2V.
    """
    char_lines: list[str] = []
    for m in spec.mannequins:
        ref_fname = character_ref_map.get(m.char_id) or character_ref_map.get(m.char_id.upper()) or ""
        side = "left side of frame" if m.start_pos[0] < -0.15 else ("right side of frame" if m.start_pos[0] > 0.15 else "center of frame")
        posture = "seated at the table" if m.seated else "standing"
        if m.mouth_occluded_fm18:
            role_note = f"blurred foreground {side}, seen strictly 3/4 from behind (back of head & shoulder only, mouth hidden)"
        else:
            role_note = f"{posture} on the {side}"
        if ref_fname:
            char_lines.append(
                f"  - `{ref_fname}` = **{m.char_id}** ({role_note}): copy 100% EXACT face, skin tone, ethnicity, age, hair, and exact outfit from `{ref_fname}`."
            )
        else:
            char_lines.append(f"  - **{m.char_id}** ({role_note}).")

    char_block = "\n".join(char_lines) if char_lines else "  - No foreground characters."
    axis_sign_lr = -1.0 if spec.axis_side == "right_of_axis" else 1.0
    ordered_lr = sorted(spec.mannequins, key=lambda m: float(m.start_pos[0]) * axis_sign_lr)
    lr_lock = (
        f"STRICT SCREEN-SPACE LEFT-TO-RIGHT ORDER LOCK (180-DEGREE RULE): From screen-left to screen-right, place "
        f"{' -> '.join(m.char_id for m in ordered_lr)} in this EXACT horizontal order matching `{blender_still_filename}` (NEVER swap left/right positions)."
        if len(ordered_lr) >= 2
        else ""
    )
    mouth_lock = (
        "Pre-action t=0 pose: ALL visible characters MUST have lips completely closed and still (zero mid-speech open mouths)."
        if is_silent_or_t0_closed_mouth
        else ""
    )
    eyeline_clause = (
        f"Eyeline lock: {eyeline_note.strip()}."
        if eyeline_note.strip()
        else "Eyeline lock: match the exact gaze direction and 180-degree axis from the Blender t0 framing."
    )
    cam_prose = compile_blender_camera_motion_prose(spec)

    return (
        f"PHOTOREALISTIC 1920x1080 35mm LIVE-ACTION FILM STILL (STEP 2 SINGLE-PASS LOCKED OPENING FRAME t=0 — STRICTLY ZERO 3D/CGI/GREYBOX/MANNEQUIN LOOK).\n\n"
        f"MANDATORY PER-IMAGE ROLE SEPARATION (CREATE ONCE FROM BLENDER t0 + CHARACTER REF + LOCATION REF — DO NOT MIX ROLES):\n"
        f"1. `{blender_still_filename}` (3D Blender t0 layout guide): Use THIS image EXCLUSIVELY for composition, camera angle, "
        f"{spec.camera.focal_mm_start:.0f}mm lens perspective, framing scale, character screen positions/heights/eyelines, "
        f"foreground column/table placement, and directional shadow/light angle. "
        f"STRICTLY FORBIDDEN to copy its grey clay surfaces, blank walls, or plastic mannequin bodies!\n"
        f"2. `{location_ref_filename}` (Location Reference): Use THIS image EXCLUSIVELY for walls, room architecture, "
        f"furniture, props, smooth realistic surface textures, practical lights, and Kodak 2383 color palette.\n"
        f"3. Character References (ONLY source for real human face & wardrobe):\n"
        f"{char_block}\n\n"
        f"SCENE & OPENING FRAME ACTION (t=0):\n"
        f"{scene_action_description.strip()}\n"
        f"{lr_lock}\n"
        f"{mouth_lock}\n"
        f"{eyeline_clause}\n\n"
        f"CINEMATOGRAPHY & LIGHTING SPECIFICATION:\n"
        f"{cam_prose}\n\n"
        f"STEP 2 LOCKED-FRAME QUALITY LOCK: Render smooth, physically realistic walls/furniture/skin textures with zero artifacts, "
        f"zero garbled or alien text, exact props, closed lips, and true eyelines. Fix any frame defect here before Step 3 video generation.\n"
        f"NEGATIVE CONSTRAINTS: Zero 3D greybox look, zero plastic/clay mannequin skin, zero garbled text or signage, "
        f"zero floating text, zero watermarks, zero subtitles, zero open mouths at t=0, zero mismatched face/wardrobe/props, zero extra unscripted people."
    ).strip()


def build_locked_frame_qc_checklist(
    spec: BlenderShot3DSpec,
    *,
    locked_frame_path: Path | str | None = None,
) -> dict[str, Any]:
    """Step 2 Pre-I2V Visual Verification Gate: fix flawed locked frame HERE, never generate video from a bad frame."""
    p = Path(locked_frame_path).resolve() if locked_frame_path else None
    return {
        "shot_id": spec.shot_id,
        "step": "step2_locked_frame_gate",
        "locked_frame_path": str(p) if p else "",
        "file_exists": bool(p and p.is_file()),
        "block_step3_i2v_on_any_fail": True,
        "checklist": {item: None for item in LOCKED_FRAME_CHECKLIST_ITEMS},
        "rule": (
            "Inspect face, wardrobe, props, smooth real surfaces (zero greybox bleed), zero weird text, "
            "closed lips, and exact eyeline. Fix the locked frame before Step 3 I2V — NEVER generate video from a flawed frame."
        ),
    }


def validate_locked_frame_i2v_payload(
    locked_frame_path: Path | str | None,
    *,
    extra_ref_images: Sequence[Path | str] = (),
    video_ref: Path | str | None = None,
    prompt: str = "",
) -> dict[str, Any]:
    """Step 3 Single-Locked-Frame I2V Guard.

    Enforces:
    1. Strictly ONE image attachment = the approved Step 2 `locked_frame` (ZERO extra character/location refs).
    2. Strictly ZERO direct Blender MP4/greybox video_ref attached to I2V (prevents 3-tasks-at-once compounding errors).
    3. When `prompt` is provided, verifies explicit `1920x1080`, `strictly` duration phrasing, `0% / 50% / 100%`
       screen-space milestones, and ZERO Blender `dx=/dy=/dz=` vectors.
    """
    errors: list[str] = []
    lf = str(locked_frame_path or "").strip()
    if not lf:
        errors.append("STEP3_MISSING_LOCKED_FRAME: Step 3 I2V requires exactly 1 approved Step 2 locked frame.")
    else:
        lf_norm = lf.replace("\\", "/").lower()
        if "00_previz/" in lf_norm or "_clean_t0" in lf_norm or "_annotated_t0" in lf_norm:
            errors.append(
                "STEP3_RAW_BLENDER_FRAME_FORBIDDEN: Do not pass raw Blender greybox frame into I2V; "
                "create and lock the photoreal Step 2 frame first."
            )

    extras = [str(x).strip() for x in extra_ref_images if str(x).strip()]
    if extras:
        errors.append(
            f"STEP3_EXTRA_REFS_FORBIDDEN: I2V must use strictly 1 locked frame ONLY (got {len(extras)} extra refs). "
            "Never attach character/location/Blender refs alongside the locked frame."
        )

    if str(video_ref or "").strip():
        errors.append(
            "STEP3_DIRECT_BLENDER_VIDEO_FORBIDDEN: Never go directly from Blender + refs to video; "
            "lock the Step 2 frame first and run Step 3 I2V strictly from that 1 locked frame."
        )

    if prompt.strip():
        p_low = prompt.lower()
        if "1920x1080" not in p_low:
            errors.append("STEP3_MISSING_EXPLICIT_1920X1080: Prompt must explicitly state 1920x1080 (not only 16:9).")
        if "strictly" not in p_low:
            errors.append("STEP3_MISSING_STRICTLY_DURATION: Prompt must specify duration using the word 'strictly'.")
        for pct in ("0%", "50%", "100%"):
            if pct not in prompt:
                errors.append(f"STEP3_MISSING_SCREENSPACE_MILESTONE:{pct}")
        for forbidden in ("dx=", "dy=", "dz=", "blender vector"):
            if forbidden in p_low:
                errors.append(f"STEP3_FORBIDDEN_BLENDER_VECTOR:{forbidden}")

    return {
        "ok": len(errors) == 0,
        "errors": errors,
        "locked_frame_count": 1 if lf else 0,
        "extra_ref_count": len(extras),
        "has_direct_video_ref": bool(str(video_ref or "").strip()),
    }


def build_locked_frame_i2v_prompt(
    spec: BlenderShot3DSpec,
    *,
    locked_frame_filename: str,
    action_and_dialogue: str,
    speaker_id: str | None = None,
    foreground_element: str = "",
    foreground_edge: str = "",
    foreground_width_pct: str = "12% to 15%",
    forbidden_edge: str = "",
    width: int = 1920,
    height: int = 1080,
) -> str:
    """Step 3 Single-Locked-Frame I2V Prompt Builder (Zero extra refs, pure screen-space 0%/50%/100%).

    Enforces every battle-tested Step 3 rule:
    - Input: strictly 1 locked frame ONLY (zero extra refs, never Blender + refs straight to video).
    - Scope: one shot, at most one speaker, single unbroken camera move, zero cuts.
    - Audio/Overlay: ambient production sound only, strictly no music, strictly no on-screen text.
    - Camera: pure 2D screen-space timeline (`0%`, `50%`, `100%`) with explicit foreground object location,
      width, never-cross-edge, never-block-face, and no pan/tilt/zoom bounds; ZERO Blender `dx/dy/dz` vectors.
    - Format: explicit `1920x1080` resolution and duration written with `strictly` (digit + word).
    """
    cam = spec.camera
    dur_s = max(3, int(round(spec.duration_sec)))
    dur_word = _NUMBER_WORDS_EN.get(dur_s, str(dur_s))
    axis_sign = -1.0 if spec.axis_side == "right_of_axis" else 1.0
    dx_cam = (cam.end_loc[0] - cam.start_loc[0]) * axis_sign
    cam_side = "left" if (dx_cam < -0.05 or cam.movement_id in {"truck_left", "micro_slider_left"}) else "right"
    bg_drift = "screen-right" if cam_side == "left" else "screen-left"

    fg_side = foreground_edge.strip() or ("right edge" if cam_side == "left" else "left edge")
    forb_side = forbidden_edge.strip() or ("left edge" if "right" in fg_side.lower() else "right edge")
    fg_obj = foreground_element.strip() or "foreground architectural column"

    speaker_clause = (
        f"One shot, one speaker ONLY ({speaker_id.strip()}); all other visible characters remain silent with closed lips."
        if (speaker_id and speaker_id.strip())
        else "One shot, silent reaction/blocking (zero spoken dialogue, lips remain closed)."
    )

    if cam.movement_id in {"locked_off_static", "rack_focus", "reveal_from_blur", "locked_timelapse"}:
        timeline_block = (
            f"0%: exact opening composition from `{locked_frame_filename}`, framing locked. "
            f"50%: framing stays identically locked with natural subject motion only. "
            f"100%: exact same frame borders as 0%, with {fg_obj} anchored on the {fg_side} "
            f"(width {foreground_width_pct} of frame), never crossing to the {forb_side}, never blocking any face, "
            "no pan, no tilt, no zoom."
        )
    elif cam.movement_id == "foreground_reveal":
        timeline_block = (
            f"0%: exact opening composition from `{locked_frame_filename}`; soft-focus {fg_obj} sits along the "
            f"{fg_side}, occupying {foreground_width_pct} of frame width while faces stay fully clear. "
            f"50%: smooth lateral camera-{cam_side} dolly shifts background gently {bg_drift} while {fg_obj} glides "
            f"halfway {bg_drift} toward exit. "
            f"100%: {fg_obj} clears cleanly off the {fg_side} out of frame, never crossing to the {forb_side}, "
            "never blocking any character face, no duplicate columns, no pan, no tilt, no zoom."
        )
    elif cam.movement_id in {"truck_right", "truck_left", "micro_slider_right", "micro_slider_left"} or abs(dx_cam) > 0.12:
        timeline_block = (
            f"0%: exact opening composition from `{locked_frame_filename}`; {fg_obj} stays strictly on the {fg_side} "
            f"(width {foreground_width_pct} of frame). "
            f"50%: steady lateral camera-{cam_side} glide moves foreground {bg_drift} slightly faster than background "
            "in subtle 3D parallax. "
            f"100%: smooth settled end frame; {fg_obj} never crosses to the {forb_side} and never blocks any face, "
            "no pan, no tilt, no zoom."
        )
    else:
        base_motion = compile_blender_camera_motion_prose(spec)
        timeline_block = (
            f"0%: exact opening composition from `{locked_frame_filename}`. "
            f"50%: steady midpoint of the single unbroken move ({base_motion}). "
            f"100%: settled end framing with {fg_obj} bounded on the {fg_side} (width {foreground_width_pct} of frame), "
            f"never crossing to the {forb_side}, never blocking any character face, no unscripted pan, tilt, or zoom."
        )

    return (
        f"SINGLE-LOCKED-FRAME I2V VIDEO GENERATION (STEP 3 — USE ONLY `{locked_frame_filename}`, ZERO EXTRA REFS).\n"
        f"FORMAT & DURATION: Resolution strictly {int(width)}x{int(height)} (16:9 widescreen), 24fps, "
        f"duration strictly {dur_s} seconds (strictly {dur_word} seconds). Single unbroken camera move, zero cuts.\n"
        f"SHOT & AUDIO SCOPE: {speaker_clause} "
        f"Natural on-set ambient production audio only; strictly no music, no score, no on-screen text, no subtitles, no watermarks.\n"
        f"SCREEN-SPACE CAMERA MOTION (0% / 50% / 100%): {timeline_block}\n"
        f"ACTION & PERFORMANCE: {action_and_dialogue.strip()}\n"
        f"NEGATIVE LOCK: Strictly no extra scene cuts, no music, no text/subtitles, no face/wardrobe morphing from "
        f"`{locked_frame_filename}`, no foreground element crossing to the {forb_side} or covering faces, no pan, no tilt, no zoom."
    ).strip()


def _find_ffprobe_exe() -> str | None:
    found = shutil.which("ffprobe")
    if found:
        return found
    try:
        ffmpeg_p = Path(_find_ffmpeg_exe())
        cand = ffmpeg_p.with_name("ffprobe.exe" if os.name == "nt" else "ffprobe")
        if cand.is_file():
            return str(cand)
    except Exception:
        pass
    return None


def inspect_locked_frame_video_clip(
    video_path: Path | str,
    *,
    expected_duration_sec: float,
    expected_width: int = 1920,
    expected_height: int = 1080,
    expected_fps: float = 24.0,
    inspect_out_dir: Path | str | None = None,
    duration_tolerance_sec: float = 0.35,
    fps_tolerance: float = 0.6,
) -> dict[str, Any]:
    """Step 4 Non-Destructive Clip Inspection (`ffprobe` + `0% / 50% / 90%` frames -> user decision gate).

    NEVER modifies, overwrites, trims, or deletes `video_path`. Reports all measured deviations bluntly
    and leaves the source file intact while awaiting user decision: keep | trim | resize | redo_step3_camera_only.
    """
    import cv2

    vp = Path(video_path).resolve()
    if not vp.is_file():
        raise BlenderPrevizError(f"Clip not found for Step 4 inspection: {vp}")

    src_sha = _sha256_file(vp)
    probe_source = "opencv"
    width = 0
    height = 0
    fps = 0.0
    duration_sec = 0.0
    has_audio = False
    audio_codec = ""
    audio_sample_rate = 0

    ffprobe = _find_ffprobe_exe()
    if ffprobe:
        try:
            proc = subprocess.run(
                [
                    ffprobe,
                    "-v",
                    "error",
                    "-show_entries",
                    "format=duration:stream=codec_type,codec_name,width,height,r_frame_rate,avg_frame_rate,sample_rate",
                    "-of",
                    "json",
                    str(vp),
                ],
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                data = json.loads(proc.stdout)
                probe_source = "ffprobe"
                fmt = data.get("format") or {}
                if fmt.get("duration"):
                    duration_sec = float(fmt["duration"])
                for st in data.get("streams") or []:
                    ctype = str(st.get("codec_type") or "").lower()
                    if ctype == "video" and width == 0:
                        width = int(st.get("width") or 0)
                        height = int(st.get("height") or 0)
                        rate_raw = str(st.get("avg_frame_rate") or st.get("r_frame_rate") or "0/1")
                        if "/" in rate_raw:
                            num, den = rate_raw.split("/", 1)
                            if float(den or 0) > 0:
                                fps = float(num) / float(den)
                        elif rate_raw:
                            fps = float(rate_raw)
                    elif ctype == "audio" and not has_audio:
                        has_audio = True
                        audio_codec = str(st.get("codec_name") or "")
                        audio_sample_rate = int(st.get("sample_rate") or 0)
        except Exception:
            probe_source = "opencv"

    cap = cv2.VideoCapture(str(vp))
    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    if width == 0:
        width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
    if height == 0:
        height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
    if fps <= 0.0:
        fps = float(cap.get(cv2.CAP_PROP_FPS) or 0.0)
    if duration_sec <= 0.0 and fps > 0.0 and total_frames > 0:
        duration_sec = float(total_frames) / float(fps)

    # Extract 0% / 50% / 90% inspection frames (non-destructive, into inspect_out_dir if supplied)
    extracted_frames: dict[str, str] = {}
    strip_path = ""
    sampled_rgb: list[tuple[str, Image.Image]] = []
    if total_frames > 0:
        pct_indices = (
            ("0%", 0),
            ("50%", min(total_frames - 1, int(round((total_frames - 1) * 0.50)))),
            ("90%", min(total_frames - 1, int(round((total_frames - 1) * 0.90)))),
        )
        out_dir_p = Path(inspect_out_dir).resolve() if inspect_out_dir else None
        if out_dir_p:
            out_dir_p.mkdir(parents=True, exist_ok=True)
        for label, fidx in pct_indices:
            cap.set(cv2.CAP_PROP_POS_FRAMES, int(fidx))
            ok_r, bgr = cap.read()
            if not ok_r or bgr is None:
                continue
            rgb_img = Image.fromarray(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB))
            sampled_rgb.append((label, rgb_img))
            if out_dir_p:
                tag = label.replace("%", "pct").zfill(5)
                fp = out_dir_p / f"{vp.stem}_check_{tag}.png"
                rgb_img.save(fp, format="PNG")
                extracted_frames[label] = str(fp)
        if out_dir_p and sampled_rgb:
            cw, ch = 480, 270
            strip = Image.new("RGB", (cw * len(sampled_rgb), ch), color=(5, 14, 11))
            draw = ImageDraw.Draw(strip, "RGBA")
            font_b = _load_font(14, bold=True)
            for idx, (label, im) in enumerate(sampled_rgb):
                x0 = idx * cw
                strip.paste(im.resize((cw, ch), Image.Resampling.LANCZOS), (x0, 0))
                draw.rectangle([(x0, ch - 26), (x0 + cw, ch)], fill=(5, 14, 11, 210))
                draw.text((x0 + 10, ch - 22), f"{vp.stem} • {label}", fill=(110, 231, 183, 255), font=font_b)
            sp_out = out_dir_p / f"{vp.stem}_check_0_50_90_strip.png"
            strip.save(sp_out, format="PNG")
            strip_path = str(sp_out)
    cap.release()

    deviations: list[str] = []
    dur_delta = round(duration_sec - float(expected_duration_sec), 3)
    if abs(dur_delta) > float(duration_tolerance_sec):
        deviations.append(
            f"DURATION_MISMATCH:actual={duration_sec:.2f}s_expected={float(expected_duration_sec):.2f}s_delta={dur_delta:+.2f}s"
        )
    if width != int(expected_width) or height != int(expected_height):
        deviations.append(
            f"RESOLUTION_MISMATCH:actual={width}x{height}_expected={int(expected_width)}x{int(expected_height)}"
        )
    if expected_fps > 0 and abs(fps - float(expected_fps)) > float(fps_tolerance):
        deviations.append(f"FPS_MISMATCH:actual={fps:.2f}_expected={float(expected_fps):.2f}")
    if probe_source == "ffprobe" and not has_audio:
        deviations.append("MISSING_PRODUCTION_AUDIO_STREAM")

    return {
        "ok": len(deviations) == 0,
        "probe_source": probe_source,
        "video_path": str(vp),
        "source_sha256": src_sha,
        "source_preserved": True,
        "measured": {
            "width": width,
            "height": height,
            "fps": round(fps, 3),
            "duration_sec": round(duration_sec, 3),
            "total_frames": total_frames,
            "has_audio": has_audio,
            "audio_codec": audio_codec,
            "audio_sample_rate": audio_sample_rate,
        },
        "expected": {
            "width": int(expected_width),
            "height": int(expected_height),
            "fps": float(expected_fps),
            "duration_sec": float(expected_duration_sec),
        },
        "deviations": deviations,
        "inspection_frames": extracted_frames,
        "inspection_strip": strip_path,
        "manual_visual_checks": [
            "duration",
            "resolution_1920x1080",
            "camera_direction_0_50_90",
            "face_identity",
            "wardrobe_consistency",
            "production_audio_no_music",
        ],
        "decision_required": True,
        "decision_options": list(CLIP_DECISION_OPTIONS),
        "redo_guidance": (
            "Leave original clip untouched and await user decision (keep / trim / resize / redo_step3_camera_only). "
            "If Step 2 locked frame was clean, redo ONLY Step 3 camera prompt — never redo both frame and video."
        ),
    }


# =============================================================================
# 3. Headless Blender 4.2.8 Script Generator & Multi-Pass Batch Renderer
# =============================================================================


@dataclass
class BlenderPrevizConfig:
    """Configuration for headless Blender Pure-Abstract-Greybox previz generation (opt-in, disabled by default)."""

    enabled: bool = False  # Opt-in only for flow_film_studio (disabled by default for Meta Muse live-action)
    fps: int = 24
    width: int = 960
    height: int = 540
    pa3_stills_only: bool = True  # Muse PA 3 default: 3 clean stills (t0/t50/tend) + 2 annotated stills (~0.7s/shot!)
    render_annotated: bool = True
    annotated_stills_only: bool = False  # Used when pa3_stills_only=False (MP4 mode)
    render_clean: bool = True
    render_depth: bool = False  # Enable True for Omni 1.2 A/B or Depth inspection
    save_blend_files: bool = False
    eevee_samples: int = 2  # Fast anti-aliased EEVEE Next (~0.10-0.18s/frame on RTX 3050)
    blender_exe: str | None = None
    cache_root: str | None = None
    timeout_per_shot_sec: float = 90.0


def build_blender_render_script() -> str:
    """Return a self-contained Blender 4.2 Python (`bpy`) headless multi-pass batch renderer.

    Uses EEVEE Next (`BLENDER_EEVEE_NEXT`) with `taa_render_samples` (default 4) so headless
    `-b` mode renders fast AND natively supports directional Key Light shading + smooth
    anti-aliased `Mist` Depth Map pass + crisp Annotated pass (grid + 180-deg axis line +
    color-coded mannequins) in a SINGLE Blender startup!
    """
    return r'''# Auto-generated headless Blender 4.2 Pure-Abstract-Greybox Previz Renderer
import json
import math
import os
import sys
from pathlib import Path
import bpy
from mathutils import Vector

argv = sys.argv
if "--" not in argv:
    raise SystemExit("Expected '-- <spec_json_path>'")
spec_path = Path(argv[argv.index("--") + 1]).resolve()
payload = json.loads(spec_path.read_text(encoding="utf-8"))
out_root = Path(payload["out_root"]).resolve()
cfg = payload["config"]
shots = payload["shots"]


def clear_scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)


def make_mat(name, rgba, roughness=0.72, emission=0.0):
    mat = bpy.data.materials.new(name=name)
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.inputs["Base Color"].default_value = (rgba[0], rgba[1], rgba[2], 1.0)
    bsdf.inputs["Roughness"].default_value = roughness
    if emission > 0.0 and "Emission Strength" in bsdf.inputs:
        bsdf.inputs["Emission Color"].default_value = (rgba[0], rgba[1], rgba[2], 1.0)
        bsdf.inputs["Emission Strength"].default_value = emission
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    return mat


def add_box(name, loc, scale, mat, collection):
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=loc)
    obj = bpy.context.active_object
    obj.name = name
    obj.scale = scale
    obj.data.materials.append(mat)
    return obj


def add_cylinder(name, loc, radius, depth, mat):
    bpy.ops.mesh.primitive_cylinder_add(vertices=32, radius=radius, depth=depth, location=loc)
    obj = bpy.context.active_object
    obj.name = name
    obj.data.materials.append(mat)
    for poly in obj.data.polygons:
        poly.use_smooth = True
    return obj


def add_sphere(name, loc, radius, mat):
    bpy.ops.mesh.primitive_uv_sphere_add(segments=28, ring_count=18, radius=radius, location=loc)
    obj = bpy.context.active_object
    obj.name = name
    obj.data.materials.append(mat)
    for poly in obj.data.polygons:
        poly.use_smooth = True
    return obj


def ease_t(u, profile):
    u = max(0.0, min(1.0, float(u)))
    if profile == "linear":
        return u
    if profile == "ease_in":
        return u * u
    if profile == "ease_out":
        return 1.0 - (1.0 - u) * (1.0 - u)
    # Default smooth cinema ease_in_out (cubic Hermite)
    return u * u * (3.0 - 2.0 * u)


def build_room(shot, mat_floor, mat_wall, mat_prop, mat_fg, mat_axis, mat_grid, mat_trim):
    rx, ry, rz = shot["room_size_m"]
    coll = bpy.context.scene.collection

    # Annotated-only visual guides (hidden during Clean & Depth passes!)
    annotated_only = []
    is_interior_room = shot.get("is_interior", True) is not False

    # Floor (always present as ground horizon plane); enclosed 4 walls/ceiling ONLY for interior shots!
    add_box("Floor", (0.0, 0.0, -0.05), (rx, ry, 0.10), mat_floor, coll)
    if is_interior_room:
        add_box("Wall_Back", (0.0, ry * 0.5, rz * 0.5), (rx, 0.15, rz), mat_wall, coll)
        add_box("Wall_Front", (0.0, -ry * 0.5, rz * 0.5), (rx, 0.15, rz), mat_wall, coll)
        add_box("Wall_Left", (-rx * 0.5, 0.0, rz * 0.5), (0.15, ry, rz), mat_wall, coll)
        add_box("Wall_Right", (rx * 0.5, 0.0, rz * 0.5), (0.15, ry, rz), mat_wall, coll)
        add_box("Ceiling", (0.0, 0.0, rz + 0.05), (rx, ry, 0.10), mat_wall, coll)

        # Keep wainscoting/picture-frame landmarks STRICTLY annotated_only so Clean greybox NEVER leaks
        # fake picture frames/cottage paneling into Muse locked-frame generation!
        for w_sign, w_tag in ((1.0, "Back"), (-1.0, "Front")):
            wy = w_sign * (ry * 0.5 - 0.10)
            annotated_only.append(add_box(f"ANN_Trim_Rail_{w_tag}", (0.0, wy, 1.02), (rx - 0.3, 0.06, 0.07), mat_trim, coll))
            annotated_only.append(add_box(f"ANN_Trim_Crown_{w_tag}", (0.0, wy, rz - 0.12), (rx - 0.3, 0.08, 0.12), mat_trim, coll))
            for px in (-3.6, -1.6, 0.4, 2.4, 4.0):
                annotated_only.append(add_box(f"ANN_Pilaster_{w_tag}_{px}", (px, wy, rz * 0.5), (0.14, 0.08, rz - 0.2), mat_trim, coll))

        # Mullioned window frames on Left & Right walls + Doorway landmark kept annotated_only
        for x_sign, x_tag in ((-1.0, "Left"), (1.0, "Right")):
            wx = x_sign * (rx * 0.5 - 0.10)
            annotated_only.append(add_box(f"ANN_WinSill_{x_tag}", (wx, 0.6, 0.96), (0.18, 2.5, 0.08), mat_trim, coll))
            annotated_only.append(add_box(f"ANN_WinTop_{x_tag}", (wx, 0.6, 2.72), (0.16, 2.5, 0.08), mat_trim, coll))
        annotated_only.append(add_box("ANN_Landmark_DoorFrame", (3.2, ry * 0.5 - 0.11, 1.15), (1.15, 0.14, 2.3), mat_trim, coll))

    # Central dining/study table + subtle centerpiece & tableware silhouettes
    if shot.get("has_table_block"):
        add_box("Prop_TableTop", (0.0, 0.15, 0.74), (2.5, 1.15, 0.07), mat_prop, coll)
        for lx in (-1.10, 1.10):
            for ly in (-0.32, 0.62):
                add_box(f"Prop_TableLeg_{lx}_{ly}", (lx, ly, 0.36), (0.08, 0.08, 0.72), mat_trim, coll)
        # Subtle dining centerpiece & glasses so camera scale reads immediately as real interior
        add_cylinder("Prop_CenterLampBase", (0.0, 0.15, 0.88), 0.07, 0.22, mat_trim)
        add_cylinder("Prop_CenterLampShade", (0.0, 0.15, 1.04), 0.14, 0.16, mat_prop)
        for gx, gy in ((-0.72, -0.15), (0.72, -0.15), (-0.72, 0.45), (0.72, 0.45)):
            add_cylinder(f"Prop_Glass_{gx}_{gy}", (gx, gy, 0.85), 0.035, 0.15, mat_trim)

    # 3-Layer Foreground Parallax Pillar/Lamp block when wide lens or Z-dolly active (Katz Optical Coupling)
    if shot.get("has_foreground_parallax") and shot.get("shot_size") not in ("dirty_ots", "over_the_shoulder"):
        cam = shot["camera"]
        ax = -1.0 if shot.get("axis_side") == "right_of_axis" else 1.0
        cx0, cy0, _ = cam["start_loc"]
        tx0, ty0, _ = cam["start_target"]
        if cam.get("movement_id") == "foreground_reveal":
            # True Reveal geometry: single slim pillar on screen-left edge at 48% camera-to-subject depth
            # so a moderate camera-right dolly clears it cleanly screen-left OUT of frame (never occludes faces)
            fg_u = 0.48
            ray_x = cx0 + (tx0 - cx0) * fg_u
            fg_y = cy0 + (ty0 - cy0) * fg_u
            fg_x = ray_x - 0.70 * ax
            add_box("FG_Parallax_Pillar", (fg_x, fg_y, 1.55), (0.22, 0.22, 3.1), mat_fg, coll)
        else:
            fg_x = cx0 - 0.95 * ax
            fg_y = cy0 + (ty0 - cy0) * 0.42
            add_box("FG_Parallax_Pillar", (fg_x, fg_y, 1.55), (0.26, 0.26, 3.1), mat_fg, coll)
            add_cylinder("FG_Parallax_Lamp", (cx0 + 1.35 * ax, cy0 + (ty0 - cy0) * 0.46, 1.05), 0.14, 0.48, mat_fg)

    # Annotated-only floor axis & grid guides (appended to existing annotated_only list)
    axis_bar = add_box("ANN_Axis180_Line", (0.0, 0.0, 0.012), (rx * 0.85, 0.04, 0.01), mat_axis, coll)
    annotated_only.append(axis_bar)
    for gx in range(-4, 5):
        gline = add_box(f"ANN_GridX_{gx}", (float(gx), 0.0, 0.006), (0.015, ry * 0.82, 0.005), mat_grid, coll)
        annotated_only.append(gline)
    for gy in range(-4, 5):
        gline = add_box(f"ANN_GridY_{gy}", (0.0, float(gy), 0.006), (rx * 0.82, 0.015, 0.005), mat_grid, coll)
        annotated_only.append(gline)
    return annotated_only


def build_mannequin(m_spec, idx, mat_ann, mat_clean, mat_hair_ann, mat_hair_clean, mat_visor_ann, mat_chair):
    """Build an anatomical low-poly human mannequin (oval head + nose/jaw + hair cap + sloping shoulders + arms).

    Zero VR-visor boxes on Clean or Depth passes: the front visor is strictly Annotated-only!
    """
    h = float(m_spec.get("height_m") or 1.72)
    seated = bool(m_spec.get("seated", False))
    coll = bpy.context.scene.collection
    root = bpy.data.objects.new(f"CharRoot_{m_spec['char_id']}_{idx}", None)
    coll.objects.link(root)

    hip_z = h * (0.30 if seated else 0.50)
    torso_h = h * 0.31
    shoulder_z = hip_z + torso_h * 0.92
    head_r = h * 0.064

    parts = []
    ann_only_local = []

    # Pelvis / legs silhouette
    if seated:
        pelvis = add_cylinder(f"CharPelvis_{idx}", (0.0, 0.0, hip_z * 0.55), 0.16, hip_z * 0.9, mat_ann)
        pelvis.parent = root
        parts.append((pelvis, mat_ann, mat_clean))
        # Dining chair directly behind seated character (instant real-room silhouette!)
        c_seat = add_box(f"ChairSeat_{idx}", (0.0, -0.05, hip_z - 0.04), (0.46, 0.44, 0.05), mat_chair, coll)
        c_seat.parent = root
        c_back = add_box(f"ChairBack_{idx}", (0.0, -0.25, hip_z + 0.34), (0.44, 0.05, 0.72), mat_chair, coll)
        c_back.parent = root
        bev_c = c_back.modifiers.new(name="Bevel", type="BEVEL")
        bev_c.width = 0.015
        bev_c.segments = 2
    else:
        for lx_s, l_tag in ((-0.095, "L"), (0.095, "R")):
            leg = add_cylinder(f"CharLeg{l_tag}_{idx}", (lx_s, 0.0, hip_z * 0.5), 0.072, hip_z, mat_ann)
            leg.parent = root
            parts.append((leg, mat_ann, mat_clean))

    # Tapered anatomical upper torso (narrower waist, wider chest, beveled smooth edges)
    torso_z = hip_z + torso_h * 0.50
    torso = add_box(f"CharTorso_{idx}", (0.0, 0.0, torso_z), (0.36, 0.19, torso_h), mat_ann, coll)
    torso.parent = root
    bev = torso.modifiers.new(name="Bevel", type="BEVEL")
    bev.width = 0.055
    bev.segments = 3
    for poly in torso.data.polygons:
        poly.use_smooth = True
    parts.append((torso, mat_ann, mat_clean))

    # Sloping human shoulders (deltoid spheres + clavicle bridge -> unmistakable human OTS contour!)
    clavicle = add_cylinder(f"CharClavicle_{idx}", (0.0, 0.0, shoulder_z - 0.02), 0.075, 0.39, mat_ann)
    clavicle.rotation_euler = (0.0, math.radians(90.0), 0.0)
    clavicle.parent = root
    parts.append((clavicle, mat_ann, mat_clean))

    for s_sign, s_tag in ((-1.0, "L"), (1.0, "R")):
        deltoid = add_sphere(f"CharShoulder{s_tag}_{idx}", (s_sign * 0.21, 0.0, shoulder_z - 0.03), 0.078, mat_ann)
        deltoid.scale = (1.0, 0.92, 1.05)
        deltoid.parent = root
        parts.append((deltoid, mat_ann, mat_clean))

        # Natural upper arm & forearm
        u_arm = add_cylinder(
            f"CharUpperArm{s_tag}_{idx}",
            (s_sign * 0.235, 0.03 if seated else 0.0, shoulder_z - 0.17),
            0.050,
            0.27,
            mat_ann,
        )
        u_arm.rotation_euler = (math.radians(-18.0 if seated else -5.0), math.radians(s_sign * -7.0), 0.0)
        u_arm.parent = root
        parts.append((u_arm, mat_ann, mat_clean))

        f_arm = add_cylinder(
            f"CharForeArm{s_tag}_{idx}",
            (s_sign * 0.21, 0.18 if seated else 0.04, shoulder_z - 0.30 if seated else shoulder_z - 0.40),
            0.042,
            0.25,
            mat_ann,
        )
        f_arm.rotation_euler = (math.radians(-78.0 if seated else -16.0), math.radians(s_sign * 8.0), 0.0)
        f_arm.parent = root
        parts.append((f_arm, mat_ann, mat_clean))

    # Natural neck cylinder
    neck = add_cylinder(f"CharNeck_{idx}", (0.0, 0.0, shoulder_z + 0.065), 0.052, 0.12, mat_ann)
    neck.parent = root
    parts.append((neck, mat_ann, mat_clean))

    # Head pivot for subtle natural turn
    head_z = shoulder_z + 0.12 + head_r * 1.12
    head_pivot = bpy.data.objects.new(f"CharHeadPivot_{idx}", None)
    head_pivot.location = (0.0, 0.0, head_z)
    head_pivot.parent = root
    coll.objects.link(head_pivot)

    # Oval anatomical cranium (human proportions, NOT a giant round ball!)
    head = add_sphere(f"CharHead_{idx}", (0.0, 0.0, 0.0), head_r, mat_ann)
    head.scale = (0.86, 0.98, 1.16)
    head.parent = head_pivot
    parts.append((head, mat_ann, mat_clean))

    # Subtle chin/jaw + nose silhouette pointing along +Y (natural face orientation without VR visor!)
    jaw = add_sphere(f"CharJaw_{idx}", (0.0, head_r * 0.24, -head_r * 0.62), head_r * 0.56, mat_ann)
    jaw.scale = (0.84, 0.88, 0.95)
    jaw.parent = head_pivot
    parts.append((jaw, mat_ann, mat_clean))

    nose = add_box(f"CharNose_{idx}", (0.0, head_r * 0.98, -head_r * 0.08), (0.024, 0.036, 0.042), mat_ann, coll)
    nose.rotation_euler = (math.radians(-14.0), 0.0, 0.0)
    nose.parent = head_pivot
    parts.append((nose, mat_ann, mat_clean))

    # Back/top hair volume cap (slightly darker tone -> makes 3/4-back OTS immediately obvious!)
    hair = add_sphere(f"CharHairCap_{idx}", (0.0, -head_r * 0.14, head_r * 0.14), head_r * 1.03, mat_hair_ann)
    hair.scale = (0.90, 0.96, 1.08)
    hair.parent = head_pivot
    parts.append((hair, mat_hair_ann, mat_hair_clean))

    # Subtle ears on +/-X sides
    for e_sign, e_tag in ((-1.0, "L"), (1.0, "R")):
        ear = add_sphere(f"CharEar{e_tag}_{idx}", (e_sign * head_r * 0.86, -0.005, -0.005), 0.018, mat_ann)
        ear.scale = (0.55, 0.85, 1.35)
        ear.parent = head_pivot
        parts.append((ear, mat_ann, mat_clean))

    # Annotated-only front eye-direction indicator bar (STRICTLY HIDDEN in Clean & Depth passes!)
    visor = add_box(
        f"ANN_CharVisor_{idx}",
        (0.0, head_r * 0.94, head_r * 0.12),
        (head_r * 0.95, 0.025, head_r * 0.32),
        mat_visor_ann,
        coll,
    )
    visor.parent = head_pivot
    ann_only_local.append(visor)

    return root, head_pivot, parts, ann_only_local


def setup_lights(lighting_direction):
    ld = str(lighting_direction or "key_left_soft_warm").lower()
    key_x = -3.2 if "left" in ld else (3.2 if "right" in ld else -2.2)

    # Key directional area light (defines chiaroscuro modeling)
    key_data = bpy.data.lights.new(name="KeyLight", type="AREA")
    key_data.energy = 420.0
    key_data.size = 1.6
    key_data.color = (1.0, 0.94, 0.86) if "warm" in ld else (0.88, 0.94, 1.0)
    key_obj = bpy.data.objects.new("KeyLight", key_data)
    key_obj.location = (key_x, -1.8, 2.75)
    direction = Vector((0.0, 0.2, 1.35)) - key_obj.location
    key_obj.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()
    bpy.context.scene.collection.objects.link(key_obj)

    # Soft rim light (separates silhouettes in greybox)
    rim_data = bpy.data.lights.new(name="RimLight", type="AREA")
    rim_data.energy = 140.0
    rim_data.size = 1.8
    rim_data.color = (0.82, 0.90, 1.0)
    rim_obj = bpy.data.objects.new("RimLight", rim_data)
    rim_obj.location = (-key_x * 0.75, 3.2, 2.6)
    direction_r = Vector((0.0, 0.2, 1.45)) - rim_obj.location
    rim_obj.rotation_euler = direction_r.to_track_quat("-Z", "Y").to_euler()
    bpy.context.scene.collection.objects.link(rim_obj)

    # Low ambient world so shadows keep 4:1 cinema contrast
    world = bpy.data.worlds.new("PrevizWorld")
    world.use_nodes = True
    bg = world.node_tree.nodes.get("Background")
    if bg:
        bg.inputs[0].default_value = (0.045, 0.055, 0.062, 1.0)
        bg.inputs[1].default_value = 0.75
    bpy.context.scene.world = world


def configure_camera_and_animate(shot, mannequin_rigs):
    scene = bpy.context.scene
    n_frames = int(shot["duration_frames"])
    fps = int(shot["fps"])
    scene.frame_start = 1
    scene.frame_end = n_frames
    scene.render.fps = fps

    cam_data = bpy.data.cameras.new("CinemaCam")
    cam_data.sensor_width = 36.0
    cam_data.clip_start = 0.1
    cam_data.clip_end = 50.0
    cam_obj = bpy.data.objects.new("CinemaCam", cam_data)
    cam_obj.rotation_mode = "YXZ"
    scene.collection.objects.link(cam_obj)
    scene.camera = cam_obj

    c_spec = shot["camera"]
    s_loc = Vector(c_spec["start_loc"])
    e_loc = Vector(c_spec["end_loc"])
    s_tgt = Vector(c_spec["start_target"])
    e_tgt = Vector(c_spec["end_target"])
    f0 = float(c_spec["focal_mm_start"])
    f1 = float(c_spec["focal_mm_end"])
    r0 = math.radians(float(c_spec.get("roll_deg_start", 0.0)))
    r1 = math.radians(float(c_spec.get("roll_deg_end", 0.0)))
    hh_amp = float(c_spec.get("handheld_amp_m", 0.0))
    hh_freq = float(c_spec.get("handheld_freq_hz", 0.65))
    arc_rad = math.radians(float(c_spec.get("arc_orbit_deg", 0.0)))
    speed_prof = str(c_spec.get("speed_profile", "ease_in_out"))

    for frame in range(1, n_frames + 1):
        u_lin = (frame - 1) / float(max(1, n_frames - 1))
        u = ease_t(u_lin, speed_prof)
        t_sec = (frame - 1) / float(fps)

        tgt = s_tgt.lerp(e_tgt, u)
        if abs(arc_rad) > 1e-4:
            rel0 = s_loc - s_tgt
            ang = arc_rad * u
            ca, sa = math.cos(ang), math.sin(ang)
            rx = rel0.x * ca - rel0.y * sa
            ry = rel0.x * sa + rel0.y * ca
            loc = Vector((tgt.x + rx, tgt.y + ry, s_loc.z + (e_loc.z - s_loc.z) * u))
        else:
            loc = s_loc.lerp(e_loc, u)

        if hh_amp > 0.0:
            loc = loc + Vector((
                hh_amp * math.sin(2.0 * math.pi * hh_freq * t_sec + 0.3),
                hh_amp * 0.45 * math.cos(2.0 * math.pi * (hh_freq * 0.73) * t_sec),
                hh_amp * 0.75 * math.sin(2.0 * math.pi * (hh_freq * 1.17) * t_sec + 1.1),
            ))

        cam_obj.location = loc
        look_vec = tgt - loc
        quat = look_vec.to_track_quat("-Z", "Y")
        eul = quat.to_euler("YXZ")
        eul.rotate_axis("Z", r0 + (r1 - r0) * u)
        cam_obj.rotation_euler = eul
        cam_obj.keyframe_insert(data_path="location", frame=frame)
        cam_obj.keyframe_insert(data_path="rotation_euler", frame=frame)

        cam_data.lens = f0 + (f1 - f0) * u
        cam_data.keyframe_insert(data_path="lens", frame=frame)

        # Mannequin basic blocking keyframes (root translation + head orientation only)
        for m_spec, root, head_pivot in mannequin_rigs:
            ms = Vector(m_spec["start_pos"])
            me = Vector(m_spec["end_pos"])
            root.location = ms.lerp(me, u)
            y0 = math.radians(float(m_spec["start_yaw_deg"]))
            y1 = math.radians(float(m_spec["end_yaw_deg"]))
            root.rotation_euler = (0.0, 0.0, y0 + (y1 - y0) * u)
            root.keyframe_insert(data_path="location", frame=frame)
            root.keyframe_insert(data_path="rotation_euler", frame=frame)

            hy0 = math.radians(float(m_spec.get("head_yaw_offset_start_deg", 0.0)))
            hy1 = math.radians(float(m_spec.get("head_yaw_offset_end_deg", 0.0)))
            head_pivot.rotation_euler = (0.0, 0.0, hy0 + (hy1 - hy0) * u)
            head_pivot.keyframe_insert(data_path="rotation_euler", frame=frame)

    return cam_obj


def configure_render_engine(width, height, samples):
    scene = bpy.context.scene
    # Blender 4.2 EEVEE Next: blazing fast anti-aliased shading + native Mist depth pass in headless mode
    scene.render.engine = "BLENDER_EEVEE_NEXT"
    scene.eevee.taa_render_samples = max(1, int(samples))
    if hasattr(scene.eevee, "use_raytracing"):
        scene.eevee.use_raytracing = False
    scene.render.resolution_x = int(width)
    scene.render.resolution_y = int(height)
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGB"
    scene.render.image_settings.compression = 15
    scene.view_settings.view_transform = "Standard"
    scene.view_settings.look = "None"


def configure_depth_compositor(enable_depth):
    scene = bpy.context.scene
    vl = scene.view_layers[0]
    vl.use_pass_mist = bool(enable_depth)
    scene.world.mist_settings.use_mist = bool(enable_depth)
    scene.world.mist_settings.start = 0.65
    scene.world.mist_settings.depth = 9.5
    scene.world.mist_settings.falloff = "LINEAR"

    scene.use_nodes = bool(enable_depth)
    if enable_depth:
        nt = scene.node_tree
        nt.nodes.clear()
        rl = nt.nodes.new("CompositorNodeRLayers")
        inv = nt.nodes.new("CompositorNodeInvert")
        inv.invert_rgb = True
        comp = nt.nodes.new("CompositorNodeComposite")
        # Near = bright white (1.0), Far = black (0.0) — standard ControlNet/Depth-video convention
        nt.links.new(rl.outputs["Mist"], inv.inputs["Color"])
        nt.links.new(inv.outputs["Color"], comp.inputs["Image"])


summary = {"shots": []}
for shot in shots:
    sid = shot["shot_id"]
    clear_scene()
    configure_render_engine(shot["width"], shot["height"], cfg.get("eevee_samples", 4))
    setup_lights(shot.get("lighting_direction", "key_left_soft_warm"))

    mat_floor = make_mat("Mat_Floor", (0.16, 0.17, 0.18), roughness=0.85)
    mat_wall = make_mat("Mat_Wall", (0.28, 0.29, 0.31), roughness=0.88)
    mat_trim = make_mat("Mat_Trim", (0.19, 0.20, 0.22), roughness=0.78)
    mat_prop = make_mat("Mat_Prop", (0.23, 0.22, 0.21), roughness=0.75)
    mat_chair = make_mat("Mat_Chair", (0.17, 0.17, 0.18), roughness=0.80)
    mat_fg = make_mat("Mat_FG_Parallax", (0.10, 0.11, 0.12), roughness=0.82)
    mat_axis = make_mat("Mat_Axis180", (0.95, 0.18, 0.18), roughness=0.4, emission=1.8)
    mat_grid = make_mat("Mat_Grid", (0.08, 0.72, 0.52), roughness=0.5, emission=0.45)
    mat_visor_ann = make_mat("Mat_Visor_Ann", (0.96, 0.96, 0.98), roughness=0.35, emission=0.35)

    ann_only_objs = build_room(shot, mat_floor, mat_wall, mat_prop, mat_fg, mat_axis, mat_grid, mat_trim)

    mannequin_rigs = []
    swappable_parts = []
    for idx, m_spec in enumerate(shot["mannequins"]):
        a_rgb = m_spec["annotated_rgb"]
        c_rgb = m_spec["clean_rgb"]
        m_ann = make_mat(f"Mat_CharAnn_{idx}", a_rgb, roughness=0.55)
        m_cln = make_mat(f"Mat_CharClean_{idx}", c_rgb, roughness=0.78)
        m_hair_ann = make_mat(f"Mat_HairAnn_{idx}", (a_rgb[0] * 0.45, a_rgb[1] * 0.45, a_rgb[2] * 0.45), roughness=0.72)
        m_hair_cln = make_mat(f"Mat_HairClean_{idx}", (c_rgb[0] * 0.42, c_rgb[1] * 0.42, c_rgb[2] * 0.42), roughness=0.85)
        root, hp, parts, ann_local = build_mannequin(
            m_spec, idx, m_ann, m_cln, m_hair_ann, m_hair_cln, mat_visor_ann, mat_chair
        )
        mannequin_rigs.append((m_spec, root, hp))
        swappable_parts.extend(parts)
        ann_only_objs.extend(ann_local)

    configure_camera_and_animate(shot, mannequin_rigs)

    if cfg.get("save_blend_files"):
        bdir = out_root / "blend"
        bdir.mkdir(parents=True, exist_ok=True)
        bpy.ops.wm.save_as_mainfile(filepath=str(bdir / f"{sid}.blend"))

    shot_rec = {"shot_id": sid, "passes": {}}
    stills_only = bool(cfg.get("pa3_stills_only", False))
    n_f = int(shot["duration_frames"])
    mid_f = max(1, n_f // 2)

    def _render_selected_frames(fdir, frame_indices):
        for fidx in frame_indices:
            bpy.context.scene.frame_set(int(fidx))
            bpy.context.scene.render.filepath = str(fdir / f"frame_{int(fidx):04d}.png")
            bpy.ops.render.render(write_still=True)

    # Pass 1: ANNOTATED (grid + 180-deg red axis + color-coded mannequins)
    if cfg.get("render_annotated", True):
        configure_depth_compositor(False)
        for obj in ann_only_objs:
            obj.hide_render = False
        for obj, m_ann, _ in swappable_parts:
            obj.data.materials[0] = m_ann
        fdir = out_root / "_frames" / f"{sid}_annotated"
        fdir.mkdir(parents=True, exist_ok=True)
        if stills_only or cfg.get("annotated_stills_only", False):
            _render_selected_frames(fdir, (1, mid_f, n_f))
        else:
            bpy.context.scene.render.filepath = str(fdir / "frame_")
            bpy.ops.render.render(animation=True)
        shot_rec["passes"]["annotated_frames_dir"] = str(fdir)

    # Pass 2: CLEAN GREYBOX (zero grid, zero axis, zero VR visor, anatomical silhouettes + room landmarks)
    if cfg.get("render_clean", True):
        configure_depth_compositor(False)
        for obj in ann_only_objs:
            obj.hide_render = True
        for obj, _, m_cln in swappable_parts:
            obj.data.materials[0] = m_cln
        fdir = out_root / "_frames" / f"{sid}_clean"
        fdir.mkdir(parents=True, exist_ok=True)
        if stills_only:
            _render_selected_frames(fdir, (1, mid_f, n_f))
        else:
            bpy.context.scene.render.filepath = str(fdir / "frame_")
            bpy.ops.render.render(animation=True)
        shot_rec["passes"]["clean_frames_dir"] = str(fdir)

    # Pass 3: DEPTH MAP (normalized grayscale Mist pass: near=white, far=black, 0 color bleed)
    if cfg.get("render_depth", False):
        for obj in ann_only_objs:
            obj.hide_render = True
        configure_depth_compositor(True)
        fdir = out_root / "_frames" / f"{sid}_depth"
        fdir.mkdir(parents=True, exist_ok=True)
        if stills_only:
            _render_selected_frames(fdir, (1, mid_f, n_f))
        else:
            bpy.context.scene.render.filepath = str(fdir / "frame_")
            bpy.ops.render.render(animation=True)
        shot_rec["passes"]["depth_frames_dir"] = str(fdir)

    summary["shots"].append(shot_rec)

(out_root / "_blender_render_receipt.json").write_text(
    json.dumps(summary, indent=2, ensure_ascii=False),
    encoding="utf-8",
)
'''


def _burn_hud_on_png(src_png: Path, dst_png: Path, hud_text: str, sub_text: str = "") -> None:
    """Stamp crisp Emerald/Gold cinema telemetry HUD bar onto an Annotated frame (Unicode-safe)."""
    with Image.open(src_png) as im:
        rgb = im.convert("RGB")
    w, h = rgb.size
    draw = ImageDraw.Draw(rgb, "RGBA")
    bar_h = max(32, int(h * 0.075))
    draw.rectangle([(0, 0), (w, bar_h)], fill=(5, 14, 11, 210))
    draw.line([(0, bar_h), (w, bar_h)], fill=(16, 185, 129, 255), width=2)
    font_b = _load_font(max(13, int(h * 0.028)), bold=True)
    draw.text((12, max(6, int(bar_h * 0.22))), hud_text, fill=(110, 231, 183, 255), font=font_b)
    if sub_text:
        b2 = max(24, int(h * 0.055))
        draw.rectangle([(0, h - b2), (w, h)], fill=(5, 14, 11, 195))
        font_s = _load_font(max(11, int(h * 0.022)), bold=False)
        draw.text((12, h - b2 + 5), sub_text[:115], fill=(253, 230, 138, 255), font=font_s)
    dst_png.parent.mkdir(parents=True, exist_ok=True)
    rgb.save(dst_png, format="PNG")


def _encode_png_seq_to_mp4(frames_dir: Path, out_mp4: Path, *, fps: int = 24) -> Path:
    """Encode Blender `frame_%04d.png` sequence into exact 24fps BT.709 H.264 MP4."""
    ffmpeg = _find_ffmpeg_exe()
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        ffmpeg,
        "-y",
        "-framerate",
        str(int(fps)),
        "-i",
        str(frames_dir / "frame_%04d.png"),
        "-c:v",
        "libx264",
        "-preset",
        "fast",
        "-crf",
        "18",
        "-pix_fmt",
        "yuv420p",
        "-colorspace",
        "bt709",
        "-color_primaries",
        "bt709",
        "-color_trc",
        "bt709",
        "-movflags",
        "+faststart",
        str(out_mp4),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=180, check=False)
    if proc.returncode != 0 or not out_mp4.is_file():
        raise BlenderPrevizError(f"FFmpeg encode failed for {out_mp4.name}: {(proc.stderr or '')[-400:]}")
    return out_mp4


def build_previz_contact_sheet(
    shot_entries: Sequence[Mapping[str, Any]],
    out_png: Path | str,
    *,
    cell_w: int = 384,
    cell_h: int = 216,
) -> Path | None:
    """Build a 4-column visual Gate-2 inspection strip (adapts cleanly for both PA 3 stills-only and Depth modes)."""
    if not shot_entries:
        return None
    rows_imgs: list[Image.Image] = []
    font_b = _load_font(13, bold=True)
    has_any_depth = any(bool((e.get("stills") or {}).get("depth_t50")) for e in shot_entries)
    col_titles = (
        ("ANNOTATED t=0", "ANNOTATED t=end", "CLEAN GUIDE t=50%", "DEPTH MAP t=50%")
        if has_any_depth
        else ("ANNOTATED t=0", "CLEAN GUIDE t=0", "CLEAN GUIDE t=50%", "CLEAN GUIDE t=end")
    )

    for entry in shot_entries:
        sid = str(entry.get("shot_id") or "")
        stills = entry.get("stills") or {}
        paths = (
            [
                stills.get("annotated_t0"),
                stills.get("annotated_tend"),
                stills.get("clean_t50"),
                stills.get("depth_t50"),
            ]
            if has_any_depth
            else [
                stills.get("annotated_t0"),
                stills.get("clean_t0"),
                stills.get("clean_t50"),
                stills.get("clean_tend"),
            ]
        )
        row = Image.new("RGB", (cell_w * 4, cell_h), color=(8, 22, 18))
        draw = ImageDraw.Draw(row, "RGBA")
        for ci, p_raw in enumerate(paths):
            x0 = ci * cell_w
            p = Path(str(p_raw)) if p_raw else None
            if p and p.is_file():
                with Image.open(p) as tile:
                    resized = tile.convert("RGB").resize((cell_w, cell_h), Image.Resampling.LANCZOS)
                row.paste(resized, (x0, 0))
            else:
                draw.rectangle([(x0, 0), (x0 + cell_w - 1, cell_h - 1)], fill=(12, 33, 27))
            draw.rectangle([(x0, cell_h - 22), (x0 + cell_w, cell_h)], fill=(5, 14, 11, 200))
            draw.text((x0 + 8, cell_h - 19), f"{sid} • {col_titles[ci]}", fill=(110, 231, 183, 255), font=font_b)
            draw.rectangle([(x0, 0), (x0 + cell_w - 1, cell_h - 1)], outline=(20, 184, 166, 160), width=1)
        rows_imgs.append(row)

    total_h = cell_h * len(rows_imgs)
    canvas = Image.new("RGB", (cell_w * 4, total_h), color=(5, 14, 11))
    for ri, rim in enumerate(rows_imgs):
        canvas.paste(rim, (0, ri * cell_h))

    out_p = Path(out_png).resolve()
    out_p.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out_p, format="PNG")
    return out_p


def render_blender_previz_batch(
    specs: Sequence[BlenderShot3DSpec],
    out_dir: Path | str,
    *,
    config: BlenderPrevizConfig | None = None,
    cleanup_raw_frames: bool = True,
) -> dict[str, Any]:
    """Execute headless Blender 4.2.8 once for the whole shot list and produce MP4s, stills, contact sheet & SHA-256 manifest."""
    cfg = config or BlenderPrevizConfig()
    out_root = Path(out_dir).resolve()
    out_root.mkdir(parents=True, exist_ok=True)

    exe = find_blender_executable(cfg.blender_exe)
    if exe is None:
        raise BlenderPrevizError(f"Blender executable not found (default: {DEFAULT_BLENDER_EXE}).")

    spec_list = list(specs)
    if not spec_list:
        return {"ok": True, "shot_count": 0, "shots": [], "out_dir": str(out_root)}

    payload = {
        "out_root": str(out_root),
        "config": asdict(cfg),
        "shots": [s.to_dict() for s in spec_list],
    }
    spec_json = out_root / "_previz_render_spec.json"
    spec_json.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")

    bpy_script = out_root / "_render_previz_bpy.py"
    bpy_script.write_text(build_blender_render_script(), encoding="utf-8")

    env = build_contained_blender_env(cfg.cache_root)
    t0 = time.monotonic()
    timeout_total = max(120.0, float(cfg.timeout_per_shot_sec) * len(spec_list))
    proc = subprocess.run(
        [str(exe), "-b", "--factory-startup", "-P", str(bpy_script), "--", str(spec_json)],
        capture_output=True,
        text=True,
        timeout=timeout_total,
        env=env,
        check=False,
    )
    blender_elapsed = round(time.monotonic() - t0, 2)
    if proc.returncode != 0:
        raise BlenderPrevizError(
            f"Blender headless render exited {proc.returncode}: {(proc.stderr or proc.stdout or '')[-800:]}"
        )

    ann_dir = out_root / "annotated"
    cln_dir = out_root / "clean"
    dep_dir = out_root / "depth"
    stills_dir = out_root / "stills"
    for d in (ann_dir, cln_dir, dep_dir, stills_dir):
        d.mkdir(parents=True, exist_ok=True)

    shot_entries: list[dict[str, Any]] = []
    for sp in spec_list:
        sid = sp.shot_id
        n_f = sp.duration_frames
        mid_f = max(1, n_f // 2)
        entry: dict[str, Any] = {
            "shot_id": sid,
            "scene_id": sp.scene_id,
            "fps": sp.fps,
            "duration_frames": n_f,
            "duration_sec": sp.duration_sec,
            "movement_id": sp.camera.movement_id,
            "shot_size": sp.shot_size,
            "camera_level": sp.camera_level,
            "focal_mm_start": sp.camera.focal_mm_start,
            "focal_mm_end": sp.camera.focal_mm_end,
            "axis_side": sp.axis_side,
            "hud_label": sp.hud_label,
            "scene_set_id": f"{sp.scene_id}_SET",
            "geometry_safety": audit_previz_geometry_safety(sp),
            "camera_motion_prose": compile_blender_camera_motion_prose(sp),
            "videos": {},
            "sha256": {},
            "stills": {},
            "still_sha256": {},
        }

        # Annotated pass: stamp HUD onto frames, save t0/t50/tend stills, encode MP4 (unless stills-only)
        ann_fdir = out_root / "_frames" / f"{sid}_annotated"
        if cfg.render_annotated and ann_fdir.is_dir():
            for fp in sorted(ann_fdir.glob("frame_*.png")):
                _burn_hud_on_png(fp, fp, sp.hud_label, sp.story_beat)
            for tag, fidx in (("annotated_t0", 1), ("annotated_t50", mid_f), ("annotated_tend", n_f)):
                src = ann_fdir / f"frame_{fidx:04d}.png"
                if src.is_file():
                    dst = stills_dir / f"{sid}_{tag}.png"
                    shutil.copy2(src, dst)
                    entry["stills"][tag] = str(dst)
                    entry["still_sha256"][tag] = _sha256_file(dst)
            if (not cfg.pa3_stills_only) and (not cfg.annotated_stills_only):
                mp4 = _encode_png_seq_to_mp4(ann_fdir, ann_dir / f"{sid}_annotated.mp4", fps=sp.fps)
                entry["videos"]["annotated"] = str(mp4)
                entry["sha256"]["annotated"] = _sha256_file(mp4)

        # Clean Greybox pass: save t0, t50, tend stills (PA 3 primary Muse guides!) & optional MP4
        cln_fdir = out_root / "_frames" / f"{sid}_clean"
        if cfg.render_clean and cln_fdir.is_dir():
            for tag, fidx in (("clean_t0", 1), ("clean_t50", mid_f), ("clean_tend", n_f)):
                src = cln_fdir / f"frame_{fidx:04d}.png"
                if src.is_file():
                    dst = stills_dir / f"{sid}_{tag}.png"
                    shutil.copy2(src, dst)
                    entry["stills"][tag] = str(dst)
                    entry["still_sha256"][tag] = _sha256_file(dst)
            if not cfg.pa3_stills_only:
                mp4 = _encode_png_seq_to_mp4(cln_fdir, cln_dir / f"{sid}_clean.mp4", fps=sp.fps)
                entry["videos"]["clean"] = str(mp4)
                entry["sha256"]["clean"] = _sha256_file(mp4)

        # Depth Map pass: save t0, t50, tend stills & optional MP4
        dep_fdir = out_root / "_frames" / f"{sid}_depth"
        if cfg.render_depth and dep_fdir.is_dir():
            for tag, fidx in (("depth_t0", 1), ("depth_t50", mid_f), ("depth_tend", n_f)):
                src = dep_fdir / f"frame_{fidx:04d}.png"
                if src.is_file():
                    dst = stills_dir / f"{sid}_{tag}.png"
                    shutil.copy2(src, dst)
                    entry["stills"][tag] = str(dst)
                    entry["still_sha256"][tag] = _sha256_file(dst)
            if not cfg.pa3_stills_only:
                mp4 = _encode_png_seq_to_mp4(dep_fdir, dep_dir / f"{sid}_depth.mp4", fps=sp.fps)
                entry["videos"]["depth"] = str(mp4)
                entry["sha256"]["depth"] = _sha256_file(mp4)

        shot_entries.append(entry)

    contact_sheet = build_previz_contact_sheet(shot_entries, out_root / "previz_contact_sheet.png")

    if cleanup_raw_frames:
        shutil.rmtree(out_root / "_frames", ignore_errors=True)

    total_elapsed = round(time.monotonic() - t0, 2)
    appdata_blender = Path(os.environ.get("APPDATA", "")) / "Blender Foundation"
    manifest = {
        "schema_version": "1.0.0",
        "created_at": _utc_now(),
        "blender_exe": str(exe),
        "containment_c_appdata_clean": not appdata_blender.exists(),
        "shot_count": len(shot_entries),
        "blender_render_sec": blender_elapsed,
        "total_elapsed_sec": total_elapsed,
        "sec_per_shot_avg": round(total_elapsed / float(len(shot_entries)), 2),
        "contact_sheet": str(contact_sheet) if contact_sheet else "",
        "shots": shot_entries,
    }
    manifest_path = out_root / "previz_manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
    return manifest


# =============================================================================
# 4. Gate 4 Optical-Flow Camera Match + Scene Anchor Color + Greybox Bleed QA
# =============================================================================


def _sample_video_frames(video_path: Path, max_samples: int = 16) -> list[np.ndarray]:
    import cv2

    cap = cv2.VideoCapture(str(video_path))
    n = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    if n <= 1:
        cap.release()
        return []
    indices = np.linspace(0, n - 1, min(max_samples, n), dtype=int)
    frames: list[np.ndarray] = []
    for idx in indices:
        cap.set(cv2.CAP_PROP_POS_FRAMES, int(idx))
        ok, fr = cap.read()
        if ok and fr is not None:
            frames.append(cv2.resize(fr, (320, 180), interpolation=cv2.INTER_AREA))
    cap.release()
    return frames


def _compute_camera_flow_signature(frames: Sequence[np.ndarray]) -> np.ndarray:
    """Compute edge/motion-weighted per-interval (dx, dy, radial_div) camera optical-flow signature.

    Uses gradient-active pixels (Sobel edges or non-trivial flow) so smooth untextured greybox/depth
    walls do not collapse the median camera translation vector to zero.
    """
    import cv2

    if len(frames) < 2:
        return np.zeros((1, 3), dtype=np.float32)
    h, w = frames[0].shape[:2]
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    rx = (xx - w * 0.5) / max(1.0, w * 0.5)
    ry = (yy - h * 0.5) / max(1.0, h * 0.5)

    sigs: list[tuple[float, float, float]] = []
    prev_g = cv2.cvtColor(frames[0], cv2.COLOR_BGR2GRAY)
    for fr in frames[1:]:
        cur_g = cv2.cvtColor(fr, cv2.COLOR_BGR2GRAY)
        flow = cv2.calcOpticalFlowFarneback(prev_g, cur_g, None, 0.5, 3, 15, 3, 5, 1.2, 0)
        mag = np.hypot(flow[..., 0], flow[..., 1])
        gx = cv2.Sobel(prev_g, cv2.CV_32F, 1, 0, ksize=3)
        gy = cv2.Sobel(prev_g, cv2.CV_32F, 0, 1, ksize=3)
        edge = np.hypot(gx, gy)
        mask = (edge > 8.0) | (mag > 0.15)
        if int(np.count_nonzero(mask)) < 64:
            dx = float(np.mean(flow[..., 0]))
            dy = float(np.mean(flow[..., 1]))
            radial = float(np.mean(flow[..., 0] * rx + flow[..., 1] * ry))
        else:
            dx = float(np.median(flow[..., 0][mask]))
            dy = float(np.median(flow[..., 1][mask]))
            radial = float(np.mean((flow[..., 0] * rx + flow[..., 1] * ry)[mask]))
        sigs.append((dx, dy, radial))
        prev_g = cur_g
    return np.asarray(sigs, dtype=np.float32)


def evaluate_blender_video_ref_adherence(
    rendered_mp4: Path | str,
    guide_mp4: Path | str,
    scene_anchor_png: Path | str | None = None,
) -> dict[str, Any]:
    """Objective Gate-4 / A-B Probe evaluator: camera flow adherence, Scene Anchor palette match & 3D greybox bleed."""
    import cv2

    ren_p = Path(rendered_mp4).resolve()
    gui_p = Path(guide_mp4).resolve()
    ren_frames = _sample_video_frames(ren_p, max_samples=14)
    gui_frames = _sample_video_frames(gui_p, max_samples=14)
    if len(ren_frames) < 2 or len(gui_frames) < 2:
        return {
            "ok": False,
            "error": "insufficient_frames_for_optical_flow",
            "camera_flow_cosine": 0.0,
            "anchor_lab_distance": 999.0,
            "greybox_bleed_risk": "HIGH",
        }

    sig_r = _compute_camera_flow_signature(ren_frames)
    sig_g = _compute_camera_flow_signature(gui_frames)
    m_len = min(len(sig_r), len(sig_g))
    vr = sig_r[:m_len].ravel()
    vg = sig_g[:m_len].ravel()
    nr = float(np.linalg.norm(vr))
    ng = float(np.linalg.norm(vg))
    if ng < 0.08 and nr < 0.25:
        flow_cos = 1.0  # Both cleanly static
    elif nr < 1e-5 or ng < 1e-5:
        flow_cos = 0.0
    else:
        flow_cos = float(np.dot(vr, vg) / (nr * ng))

    # Color / saturation richness (catches flat monochrome 3D greybox plastic bleed!)
    hsv_sats = [float(np.mean(cv2.cvtColor(fr, cv2.COLOR_BGR2HSV)[..., 1])) for fr in ren_frames]
    mean_sat = float(np.mean(hsv_sats))
    lap_vars = [float(cv2.Laplacian(cv2.cvtColor(fr, cv2.COLOR_BGR2GRAY), cv2.CV_64F).var()) for fr in ren_frames]
    mean_tex = float(np.mean(lap_vars))

    anchor_lab_dist = 0.0
    anchor_sat = mean_sat
    if scene_anchor_png and Path(scene_anchor_png).is_file():
        anc_bytes = Path(scene_anchor_png).read_bytes()
        anc_bgr = cv2.imdecode(np.frombuffer(anc_bytes, np.uint8), cv2.IMREAD_COLOR)
        if anc_bgr is not None:
            anc_small = cv2.resize(anc_bgr, (320, 180), interpolation=cv2.INTER_AREA)
            anc_lab = cv2.cvtColor(anc_small, cv2.COLOR_BGR2LAB).astype(np.float32)
            anc_mean = np.mean(anc_lab.reshape(-1, 3), axis=0)
            anchor_sat = float(np.mean(cv2.cvtColor(anc_small, cv2.COLOR_BGR2HSV)[..., 1]))
            ren_means = [
                np.mean(cv2.cvtColor(fr, cv2.COLOR_BGR2LAB).astype(np.float32).reshape(-1, 3), axis=0)
                for fr in ren_frames
            ]
            ren_mean = np.mean(ren_means, axis=0)
            anchor_lab_dist = float(np.linalg.norm(ren_mean - anc_mean))

    # Heuristic greybox bleed detection: rendered saturation collapsed < 35% of anchor saturation or ultra-flat texture
    sat_ratio = mean_sat / max(10.0, anchor_sat)
    bleed_risk = "HIGH" if (mean_sat < 14.0 or sat_ratio < 0.35 or mean_tex < 25.0) else (
        "MEDIUM" if (sat_ratio < 0.55 or mean_tex < 55.0) else "LOW"
    )
    passed = (flow_cos >= 0.45) and (anchor_lab_dist <= 32.0) and (bleed_risk == "LOW")

    return {
        "ok": True,
        "camera_flow_cosine": round(flow_cos, 3),
        "anchor_lab_distance": round(anchor_lab_dist, 2),
        "rendered_mean_saturation": round(mean_sat, 2),
        "anchor_mean_saturation": round(anchor_sat, 2),
        "rendered_texture_sharpness": round(mean_tex, 2),
        "greybox_bleed_risk": bleed_risk,
        "adherence_pass": bool(passed),
    }


# =============================================================================
# 5. Q7 3-Shot x 2-Variant (6-Run) Live A/B Probe Manifest Builder
# =============================================================================


def build_ab_probe_manifest(
    previz_manifest: Mapping[str, Any],
    shot_configs: Sequence[Mapping[str, Any]],
    out_dir: Path | str,
) -> dict[str, Any]:
    """Build the Q7 3-shot x 2-variant (6 Muse runs) A/B probe manifest comparing Clean Greybox vs Depth Map."""
    out_root = Path(out_dir).resolve()
    out_root.mkdir(parents=True, exist_ok=True)
    by_sid = {str(s.get("shot_id")): s for s in (previz_manifest.get("shots") or []) if isinstance(s, Mapping)}

    items: list[dict[str, Any]] = []
    for cfg in shot_configs:
        base_sid = str(cfg["shot_id"]).strip()
        previz_rec = by_sid.get(base_sid) or {}
        vids = previz_rec.get("videos") or {}
        scene_anchor = str(cfg.get("scene_anchor_image") or "").strip()
        char_refs = [str(p) for p in (cfg.get("character_refs") or []) if str(p).strip()]
        base_prompt = str(cfg.get("prompt") or "").strip()
        dur_s = int(cfg.get("duration_sec") or round(float(previz_rec.get("duration_sec") or 6.0)))
        delivery = str(cfg.get("delivery_mode") or "SILENT")

        for variant_key, video_ref_mode, guide_label in (
            ("clean", "blender_clean_mp4", "neutral 3D greybox camera/blocking reference video"),
            ("depth", "blender_depth_mp4", "grayscale 3D depth-map camera/blocking reference video"),
        ):
            guide_mp4 = str(vids.get(variant_key) or "").strip()
            if not guide_mp4:
                continue
            run_id = f"{base_sid}__{variant_key.upper()}"
            items.append(
                {
                    "shot_id": run_id,
                    "base_shot_id": base_sid,
                    "ab_variant": variant_key,
                    "scene_id": str(cfg.get("scene_id") or previz_rec.get("scene_id") or "SC02"),
                    "aspect_ratio": "16:9",
                    "duration_sec": dur_s,
                    "planned_duration_frames": dur_s * 24,
                    "delivery_mode": delivery,
                    "video_ref_mode": video_ref_mode,
                    "video_ref": guide_mp4,
                    "scene_anchor_image": scene_anchor,
                    "ref_images": char_refs,
                    "out_path": str((out_root / "muse_ab_outputs" / f"{run_id}.mp4").resolve()),
                    "prompt": (
                        f"LIVE-ACTION 35mm CINEMA PHOTOREALISM LOCK (ZERO 3D/CG/GREYBOX STYLE): "
                        f"Use the attached MP4 ({guide_label}) STRICTLY AND EXCLUSIVELY for camera trajectory, "
                        f"framing scale, lens perspective, 180-degree spatial blocking, and parallax timing. "
                        f"NEVER copy its grey/monochrome/3D-mannequin surface appearance! "
                        f"Render 100% live-action photorealistic 35mm Kodak 2383 cinema matching the attached "
                        f"Scene Anchor PNG (identical walls, wood paneling, lighting, warm practicals) and "
                        f"Character Reference PNGs (identical faces, hair, age, wardrobe).\n\n"
                        f"{base_prompt}"
                    ),
                }
            )

    manifest = {
        "schema_version": "1.0.0",
        "probe_name": "q7_blender_clean_vs_depth_6run_ab_probe",
        "created_at": _utc_now(),
        "total_runs": len(items),
        "strict_aspect_ratio_lock": "16:9",
        "pass_criteria": {
            "greybox_bleed_risk": "LOW (0% 3D plastic/greybox bleed)",
            "min_camera_flow_cosine": 0.45,
            "max_anchor_lab_distance": 32.0,
            "min_face_identity_similarity": 0.60,
            "fm18_lipsync_clean": True,
        },
        "items": items,
    }
    out_json = out_root / "probe_6run_manifest.json"
    out_json.write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
    return manifest


# =============================================================================
# 6. 3D-First Hybrid v2: Multi-Angle Cycles OPTIX PBR Master & Single-Angle Polish
# =============================================================================


@dataclass
class PBRCameraAngleSpec:
    """One camera station inside a unified 3D PBR Master Set."""

    angle_key: str
    label: str
    location: tuple[float, float, float]
    target: tuple[float, float, float]
    lens_mm: float = 22.0
    angle_note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class PBRMultiAngleSetSpec:
    """Declarative specification for a 3D-First Cycles OPTIX PBR location master set."""

    location_slug: str
    scene_category: str = "interior_room"
    room_width_m: float = 6.0
    room_length_m: float = 7.6
    room_height_m: float = 3.6
    samples: int = 48
    width: int = 1280
    height: int = 720
    base_blend_path: str = ""
    sun_energy: float = 6.5
    sun_rotation_deg: tuple[float, float, float] = (58.0, -18.0, -82.0)
    cameras: list[PBRCameraAngleSpec] = field(default_factory=list)

    def resolved_cameras(self) -> list[PBRCameraAngleSpec]:
        if self.cameras:
            return list(self.cameras)
        hw = self.room_width_m * 0.5
        length = self.room_length_m
        return [
            PBRCameraAngleSpec("cam_000_axis_a", "0 deg (AXIS_A)", (0.0, length * 0.125, 1.52), (0.0, length * 0.95, 1.48), 22.0),
            PBRCameraAngleSpec("cam_045_diag", "45 deg (DIAGONAL)", (-hw * 0.52, length * 0.20, 1.52), (hw * 0.80, length * 0.82, 1.48), 24.0),
            PBRCameraAngleSpec("cam_090_side", "90 deg (SIDE WALL)", (-hw * 0.58, length * 0.54, 1.52), (hw * 0.96, length * 0.54, 1.45), 26.0),
            PBRCameraAngleSpec("cam_180_axis_b", "180 deg (AXIS_B REVERSE)", (0.0, length * 0.90, 1.52), (0.0, length * 0.05, 1.38), 22.0),
        ]


def select_location_3d_route(
    location_name: str,
    description: str = "",
    *,
    is_interior: bool | None = None,
    era_style: str = "",
    tags: Sequence[str] = (),
    memory: Any | None = None,
) -> dict[str, Any]:
    """Select the empirically optimal 3D-First route (`blender_pbr_cycles` vs `world_360_moge2`) using learned memory."""
    from .spatial_memory import SpatialLearningMemory, classify_location_scene_category

    cat = classify_location_scene_category(location_name, description, is_interior=is_interior)
    mem = memory if memory is not None else SpatialLearningMemory()
    rec = mem.recommend_recipe(
        scene_category=cat,
        location_description=f"{location_name} {description}".strip(),
        era_style=era_style,
        tags=tags,
    )
    return {
        "location_name": location_name,
        "scene_category": cat,
        **rec,
    }


def build_pbr_cycles_set_script(
    spec: PBRMultiAngleSetSpec,
    out_dir: Path | str,
) -> str:
    """Generate a headless Blender 4.2.8 Cycles OPTIX/CUDA PBR multi-angle render script (`Beauty + Z-Depth`).

    Supports two fast production modes:
    - Asset-Bank Reuse Mode (`spec.base_blend_path` exists): opens the verified `.blend` master set directly,
      applies camera stations, and renders crisp multi-angle Beauty + Z-Depth passes in seconds.
    - Procedural PBR Room Mode: builds an architectural Cycles PBR room with herringbone parquet, oak paneling,
      real mullioned window opening, marble vanity, double doors, opposite-wall alcove & unified AgX sun rig.
    """
    out_p = Path(out_dir).resolve()
    cams_payload = [c.to_dict() for c in spec.resolved_cameras()]
    cfg_json = json.dumps(
        {
            "location_slug": spec.location_slug,
            "out_dir": str(out_p),
            "base_blend_path": str(Path(spec.base_blend_path).resolve()) if spec.base_blend_path else "",
            "room_width_m": float(spec.room_width_m),
            "room_length_m": float(spec.room_length_m),
            "room_height_m": float(spec.room_height_m),
            "samples": max(8, int(spec.samples)),
            "width": max(320, int(spec.width)),
            "height": max(180, int(spec.height)),
            "sun_energy": float(spec.sun_energy),
            "sun_rotation_deg": list(spec.sun_rotation_deg),
            "cameras": cams_payload,
        },
        indent=2,
    )
    return f'''"""Auto-generated Blender 4.2.8 Cycles OPTIX PBR Multi-Angle Master Set Script."""
import json
import math
import pathlib
import bpy
from mathutils import Vector

CFG = json.loads(r"""{cfg_json}""")
OUT_DIR = pathlib.Path(CFG["out_dir"])
OUT_DIR.mkdir(parents=True, exist_ok=True)
SLUG = CFG["location_slug"]
BASE_BLEND = pathlib.Path(CFG["base_blend_path"]) if CFG["base_blend_path"] else None

if BASE_BLEND and BASE_BLEND.is_file():
    bpy.ops.wm.open_mainfile(filepath=str(BASE_BLEND))
    scene = bpy.context.scene
else:
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene

scene.render.engine = "CYCLES"
prefs = bpy.context.preferences.addons["cycles"].preferences
for backend in ("OPTIX", "CUDA"):
    try:
        prefs.compute_device_type = backend
        prefs.get_devices()
        gpu_found = False
        for dev in prefs.devices:
            dev.use = True
            if dev.type in ("OPTIX", "CUDA"):
                gpu_found = True
        if gpu_found:
            scene.cycles.device = "GPU"
            break
    except Exception:
        continue

scene.cycles.samples = int(CFG["samples"])
scene.cycles.use_denoising = True
scene.cycles.max_bounces = 8
scene.render.resolution_x = int(CFG["width"])
scene.render.resolution_y = int(CFG["height"])
scene.render.resolution_percentage = 100
scene.render.image_settings.file_format = "PNG"
scene.view_settings.view_transform = "AgX"
scene.view_settings.look = "AgX - Medium High Contrast"

if not (BASE_BLEND and BASE_BLEND.is_file()):
    W = float(CFG["room_width_m"])
    L = float(CFG["room_length_m"])
    H = float(CFG["room_height_m"])
    hw = W * 0.5
    world = bpy.data.worlds.new("UnifiedSky")
    scene.world = world
    world.use_nodes = True
    bg = world.node_tree.nodes.get("Background")
    if bg:
        bg.inputs[0].default_value = (0.74, 0.83, 0.96, 1.0)
        bg.inputs[1].default_value = 1.5

    def _mat(name, col, rough=0.55, metal=0.0):
        m = bpy.data.materials.new(name)
        m.use_nodes = True
        bsdf = m.node_tree.nodes["Principled BSDF"]
        bsdf.inputs["Base Color"].default_value = (*col, 1.0)
        bsdf.inputs["Roughness"].default_value = rough
        bsdf.inputs["Metallic"].default_value = metal
        return m

    def _box(name, loc, size, mat):
        bpy.ops.mesh.primitive_cube_add(size=1.0, location=loc)
        o = bpy.context.active_object
        o.name = name
        o.scale = size
        bpy.ops.object.transform_apply(scale=True)
        o.data.materials.append(mat)
        return o

    m_floor = _mat("ParquetOak", (0.31, 0.19, 0.09), 0.32)
    m_plaster = _mat("WarmPlaster", (0.80, 0.75, 0.67), 0.84)
    m_oak = _mat("CarvedOak", (0.24, 0.14, 0.07), 0.40)
    m_gold = _mat("AntiqueGold", (0.78, 0.58, 0.22), 0.24, 0.92)
    _box("Floor", (0, L * 0.5, -0.05), (W + 0.4, L + 0.4, 0.1), m_floor)
    _box("Ceiling", (0, L * 0.5, H + 0.05), (W + 0.4, L + 0.4, 0.1), m_plaster)
    _box("Wall_N", (0, L + 0.05, H * 0.5), (W + 0.2, 0.15, H), m_plaster)
    _box("Wall_S", (0, -0.05, H * 0.5), (W + 0.2, 0.15, H), m_plaster)
    _box("Wall_E", (hw + 0.05, L * 0.5, H * 0.5), (0.15, L + 0.2, H), m_plaster)
    _box("Wall_W_S", (-hw - 0.05, L * 0.22, H * 0.5), (0.15, L * 0.44, H), m_plaster)
    _box("Wall_W_N", (-hw - 0.05, L * 0.84, H * 0.5), (0.15, L * 0.32, H), m_plaster)
    _box("Wall_W_Low", (-hw - 0.05, L * 0.56, 0.45), (0.15, L * 0.30, 0.90), m_oak)
    _box("Wall_W_Top", (-hw - 0.05, L * 0.56, H - 0.22), (0.15, L * 0.30, 0.45), m_plaster)
    _box("North_Focal_Frame", (0, L - 0.06, H * 0.58), (1.6, 0.08, 1.1), m_gold)
    _box("East_Double_Door", (hw - 0.04, L * 0.54, 1.48), (0.08, 1.9, 2.95), m_oak)
    _box("South_Wardrobe_L", (-hw * 0.55, 0.42, 1.52), (1.6, 0.78, 3.04), m_oak)
    _box("South_Wardrobe_R", (hw * 0.55, 0.42, 1.52), (1.6, 0.78, 3.04), m_oak)

    sun_d = bpy.data.lights.new("UnifiedSun", type="SUN")
    sun_d.energy = float(CFG["sun_energy"])
    sun_d.color = (1.0, 0.89, 0.74)
    sun_o = bpy.data.objects.new("UnifiedSun", sun_d)
    bpy.context.collection.objects.link(sun_o)
    rx, ry, rz = CFG["sun_rotation_deg"]
    sun_o.rotation_euler = (math.radians(rx), math.radians(ry), math.radians(rz))

bpy.context.view_layer.use_pass_z = True
scene.use_nodes = True
tree = scene.node_tree
tree.nodes.clear()
rl = tree.nodes.new("CompositorNodeRLayers")
comp = tree.nodes.new("CompositorNodeComposite")
tree.links.new(rl.outputs["Image"], comp.inputs["Image"])
map_r = tree.nodes.new("CompositorNodeMapRange")
map_r.use_clamp = True
map_r.inputs["From Min"].default_value = 0.6
map_r.inputs["From Max"].default_value = max(8.5, float(CFG["room_length_m"]) * 1.15)
map_r.inputs["To Min"].default_value = 1.0
map_r.inputs["To Max"].default_value = 0.0
tree.links.new(rl.outputs["Depth"], map_r.inputs["Value"])
fout = tree.nodes.new("CompositorNodeOutputFile")
fout.base_path = str(OUT_DIR)
fout.format.file_format = "PNG"
fout.format.color_mode = "BW"
tree.links.new(map_r.outputs["Value"], fout.inputs[0])

for cam_cfg in CFG["cameras"]:
    cname = cam_cfg["angle_key"]
    cd = bpy.data.cameras.new(cname)
    cd.lens = float(cam_cfg.get("lens_mm", 22.0))
    cd.sensor_width = 36.0
    co = bpy.data.objects.new(cname, cd)
    bpy.context.collection.objects.link(co)
    loc = Vector(cam_cfg["location"])
    tgt = Vector(cam_cfg["target"])
    co.location = loc
    co.rotation_euler = (tgt - loc).to_track_quat("-Z", "Y").to_euler()
    scene.camera = co
    fout.file_slots[0].path = f"{{SLUG}}_{{cname}}_depth_"
    scene.render.filepath = str(OUT_DIR / f"{{SLUG}}_{{cname}}_beauty.png")
    bpy.ops.render.render(write_still=True)
    raw_d = OUT_DIR / f"{{SLUG}}_{{cname}}_depth_0001.png"
    clean_d = OUT_DIR / f"{{SLUG}}_{{cname}}_depth.png"
    if raw_d.is_file():
        if clean_d.is_file():
            clean_d.unlink()
        raw_d.rename(clean_d)

bpy.ops.wm.save_as_mainfile(filepath=str(OUT_DIR / f"{{SLUG}}_pbr_master.blend"))
print("PBR_MULTI_ANGLE_SET_DONE")
'''


def render_pbr_multi_angle_set(
    spec: PBRMultiAngleSetSpec,
    out_dir: Path | str,
    *,
    blender_exe: Path | str | None = None,
    cache_root: Path | str | None = None,
    timeout_sec: int = 360,
) -> dict[str, Any]:
    """Execute Blender 4.2.8 headlessly (D:\\ contained) to render Beauty + Z-Depth for all set angles."""
    exe = find_blender_executable(blender_exe)
    if exe is None:
        raise BlenderPrevizError("Blender 4.2.8 executable not found for PBR multi-angle set render.")
    out_p = Path(out_dir).resolve()
    out_p.mkdir(parents=True, exist_ok=True)
    script_text = build_pbr_cycles_set_script(spec, out_p)
    script_path = out_p / f"_render_{spec.location_slug}_pbr.py"
    script_path.write_text(script_text, encoding="utf-8")

    env = build_contained_blender_env(cache_root)
    t0 = time.monotonic()
    proc = subprocess.run(
        [str(exe), "--background", "--python", str(script_path)],
        capture_output=True,
        text=True,
        timeout=timeout_sec,
        env=env,
        check=False,
    )
    elapsed = round(time.monotonic() - t0, 2)
    if proc.returncode != 0:
        raise BlenderPrevizError(
            f"Blender PBR set render failed (rc={proc.returncode}): {(proc.stderr or proc.stdout)[-800:]}"
        )

    angles_out: dict[str, dict[str, str]] = {}
    for cam in spec.resolved_cameras():
        bp = out_p / f"{spec.location_slug}_{cam.angle_key}_beauty.png"
        dp = out_p / f"{spec.location_slug}_{cam.angle_key}_depth.png"
        if not bp.is_file():
            raise BlenderPrevizError(f"Expected PBR beauty render missing: {bp}")
        angles_out[cam.angle_key] = {
            "beauty_path": str(bp),
            "beauty_sha256": _sha256_file(bp),
            "depth_path": str(dp) if dp.is_file() else "",
        }
    blend_p = out_p / f"{spec.location_slug}_pbr_master.blend"
    manifest = {
        "schema_version": "1.0.0",
        "location_slug": spec.location_slug,
        "scene_category": spec.scene_category,
        "blend_path": str(blend_p) if blend_p.is_file() else "",
        "elapsed_sec": elapsed,
        "angles": angles_out,
        "created_at": _utc_now(),
    }
    (out_p / f"{spec.location_slug}_pbr_manifest.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    return manifest


def build_single_angle_pixel_lock_jobs(
    beauty_paths_by_angle: Mapping[str, Path | str],
    common_prompt: str,
    angle_notes: Mapping[str, str],
    out_dir: Path | str,
    *,
    location_slug: str,
    scene_category: str = "interior_room",
    scene_id: str = "SET_3D",
    memory: Any | None = None,
) -> dict[str, Any]:
    """Build strictly isolated single-angle MusePoolJob specs consulting SpatialLearningMemory.

    Enforces two hard invariants learned from COMBO #1:
    1. Each angle attaches STRICTLY 1 reference image — its OWN 3D Cycles beauty render (never AXIS_A->AXIS_B).
    2. Automatically strips learned defect tokens (e.g., `dust motes`) and appends unified geometry + color locks.
    """
    from .muse_pool import MusePoolJob
    from .spatial_memory import SpatialLearningMemory

    mem = memory if memory is not None else SpatialLearningMemory()
    rec = mem.recommend_recipe(scene_category=scene_category, location_description=common_prompt)
    cleaned_common, removed_tokens = mem.sanitize_polish_prompt(common_prompt, scene_category=scene_category)
    lock_prefix = " ".join(rec.get("required_prompt_clauses") or [])

    out_p = Path(out_dir).resolve()
    out_p.mkdir(parents=True, exist_ok=True)
    jobs: list[MusePoolJob] = []
    ref_audit_map: dict[str, list[str]] = {}

    for ang_key, raw_beauty in beauty_paths_by_angle.items():
        bp = Path(raw_beauty).resolve()
        if not bp.is_file():
            raise BlenderPrevizError(f"Missing 3D beauty plate for angle '{ang_key}': {bp}")
        note_clean, note_removed = mem.sanitize_polish_prompt(
            str(angle_notes.get(ang_key) or ""), scene_category=scene_category
        )
        removed_tokens.extend(note_removed)
        full_prompt = " ".join(part for part in (lock_prefix, cleaned_common, note_clean) if part).strip()
        dst_png = out_p / f"{location_slug}_{ang_key}_polished.png"
        jobs.append(
            MusePoolJob(
                shot_id=f"{location_slug.upper()}_{ang_key.upper()}",
                media_kind="image",
                prompt=full_prompt,
                out_path=str(dst_png),
                aspect_ratio="16:9",
                duration_sec=0,
                first_frame=None,
                ref_images=[str(bp)],
                expected_duration_frames=1,
                scene_id=scene_id,
                delivery_mode="REFERENCE",
                metadata={
                    "location_slug": location_slug,
                    "angle_key": ang_key,
                    "single_angle_isolated": True,
                    "source_3d_beauty": str(bp),
                },
            )
        )
        ref_audit_map[ang_key] = [str(bp)]

    return {
        "jobs": jobs,
        "ref_images_by_angle": ref_audit_map,
        "removed_banned_tokens": sorted(set(removed_tokens)),
        "applied_rules": rec.get("active_rules_applied") or [],
        "recommended_route": rec.get("recommended_route"),
    }
