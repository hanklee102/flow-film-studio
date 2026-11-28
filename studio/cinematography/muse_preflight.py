"""YouMind-Inspired Muse AI Pipeline Integration: Preflight, Controlled A/B Testing & Batch Readiness.

Integrates directly into existing `ProductionContract`, `ArtifactRegistry`,
`CinematicShotSpec`, `compile_cinematic_muse_prompt`, `lipsync_qa`, `qa`, and
`CameraBenchmarkSuite` without creating a parallel pipeline.

Implements:
1. Character, Costume & Scene Reference Preflight (`run_character_reference_preflight`)
2. Dialogue & Lip-Sync Preflight — Single-Speaker + Silent-Listener (`run_dialogue_lipsync_preflight`)
3. Controlled Single-Variable A/B Prompt Testing (`ControlledABPromptTester`)
4. 5-Pillar Provider-Specific Batch Readiness Benchmark (`evaluate_provider_batch_readiness`)
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import subprocess
from typing import Any
import unicodedata

import cv2
import numpy as np

from ..artifact_registry import ArtifactRegistry, compute_sha256
from ..lipsync_qa import evaluate_lipsync_qa, measure_mouth_motion_for_regions
from ..postprod import _popen_kwargs, find_ffmpeg
from ..production_contract import AudioDeliverySpec, CharacterSpec, DialogueLineSpec, ProductionContract
from ..speaker_isolation import SpeakerOwnershipSpec
from .director import CinematographyDirector
from .movement_registry import get_movement
from .prompt_compiler import (
    PROMPT_TEMPLATE_VERSION,
    compile_cinematic_muse_prompt,
    lint_storyboard_start_frame_prompt,
    record_compiled_prompt_version,
)
from .provider_capabilities import (
    CameraBenchmarkSuite,
    PaidProviderCallBlockedError,
    get_provider_profile,
    resolve_movement_for_provider,
)
from .qa import (
    evaluate_clip_camera_motion,
    evaluate_strict_audio_policy,
    generate_synthetic_camera_clip,
)
from .shot_planner import (
    CameraContinuitySpec,
    CameraMovementInstruction,
    CinematicShotSpec,
    GenerationPolicySpec,
    LensSpec,
    ShotAudioSpec,
)

__all__ = [
    "ALLOWED_AB_VARIABLES",
    "MultiVariableMutationError",
    "sanitize_ascii_filename",
    "ReferenceAssetCheck",
    "CastSeparationPair",
    "CastSeparationReport",
    "PairwiseRaccordEntry",
    "ReferencePreflightReport",
    "DialogueLipSyncPreflightClip",
    "DialogueLipSyncPreflightReport",
    "ABExperimentResult",
    "BatchReadinessDecision",
    "FirstFrameCameraFitResult",
    "check_cast_visual_separation",
    "build_pairwise_raccord_strip",
    "run_character_reference_preflight",
    "run_dialogue_lipsync_preflight",
    "ControlledABPromptTester",
    "evaluate_provider_batch_readiness",
    "evaluate_first_frame_camera_fit",
    "validate_step2a_reference_spec_chains",
]

ALLOWED_AB_VARIABLES: frozenset[str] = frozenset(
    {
        "movement_id",
        "shot_size",
        "camera_level",
        "motion_intensity",
        "visible_characters",
        "focal_length_feel",
        "depth_of_field",
        "audio_mode",
        "duration_frames",
        "acting_direction",
    }
)


class MultiVariableMutationError(ValueError):
    """Raised when controlled A/B testing receives multiple simultaneous variable mutations."""


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ---------------------------------------------------------------------------
# 1. Character, Costume & Scene Reference Preflight
# ---------------------------------------------------------------------------


@dataclass
class ReferenceAssetCheck:
    asset_kind: str  # character_ref | scene_ref | prop_ref
    asset_key: str
    path: str
    sha256: str
    status: str  # PASS | FAIL | REVIEW_REQUIRED
    width: int = 0
    height: int = 0
    sharpness_laplacian: float = 0.0
    artifact_id: str | None = None
    issues: list[str] = field(default_factory=list)
    ascii_filename_ok: bool = True
    aspect_ratio_actual: float = 0.0
    aspect_ratio_expected: float = 0.0
    aspect_ratio_ok: bool = True
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class CastSeparationPair:
    char_a: str
    char_b: str
    similarity: float
    threshold: float
    flagged: bool
    backend: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class CastSeparationReport:
    status: str  # PASS | FAIL | REVIEW_REQUIRED
    backend: str
    threshold: float
    pairs: list[CastSeparationPair] = field(default_factory=list)
    lookalike_pairs: list[CastSeparationPair] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    blocking_reasons: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "backend": self.backend,
            "threshold": self.threshold,
            "pairs": [p.to_dict() for p in self.pairs],
            "lookalike_pairs": [p.to_dict() for p in self.lookalike_pairs],
            "warnings": list(self.warnings),
            "blocking_reasons": list(self.blocking_reasons),
        }


@dataclass
class PairwiseRaccordEntry:
    shot_a: str
    shot_b: str
    strip_path: str
    color_shift_delta: float
    threshold: float
    flagged: bool
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ReferencePreflightReport:
    production_id: str
    status: str  # PASS | FAIL | REVIEW_REQUIRED
    checked_characters: int
    checked_scenes: int
    passed_count: int
    failed_count: int
    review_count: int
    reference_asset_hashes: dict[str, str] = field(default_factory=dict)
    checks: list[ReferenceAssetCheck] = field(default_factory=list)
    blocking_reasons: list[str] = field(default_factory=list)
    created_at: str = field(default_factory=_utc_now)
    strict_aspect_ratio_lock: bool = False
    require_ascii_filenames: bool = True
    expected_aspect_ratio: str = "16:9"
    warnings: list[str] = field(default_factory=list)
    cast_separation: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "production_id": self.production_id,
            "status": self.status,
            "checked_characters": self.checked_characters,
            "checked_scenes": self.checked_scenes,
            "passed_count": self.passed_count,
            "failed_count": self.failed_count,
            "review_count": self.review_count,
            "reference_asset_hashes": dict(self.reference_asset_hashes),
            "blocking_reasons": list(self.blocking_reasons),
            "created_at": self.created_at,
            "strict_aspect_ratio_lock": self.strict_aspect_ratio_lock,
            "require_ascii_filenames": self.require_ascii_filenames,
            "expected_aspect_ratio": self.expected_aspect_ratio,
            "warnings": list(self.warnings),
            "cast_separation": self.cast_separation,
            "checks": [c.to_dict() for c in self.checks],
        }


def _ascii_clean_token(text: str) -> str:
    t = text.replace("đ", "d").replace("Đ", "D")
    t = unicodedata.normalize("NFKD", t).encode("ascii", "ignore").decode("ascii")
    t = re.sub(r"[^A-Za-z0-9._-]+", "_", t)
    return re.sub(r"_+", "_", t).strip("_")


def sanitize_ascii_filename(filename: str) -> str:
    """Normalize a filename basename (Vietnamese/Unicode/spaces) into an ASCII-safe name."""
    raw_name = Path(str(filename or "")).name
    p = Path(raw_name)
    had_suffix = bool(p.suffix)
    raw_stem = p.stem if had_suffix else raw_name
    clean_stem = _ascii_clean_token(raw_stem)
    if not clean_stem or not clean_stem.strip(".-"):
        clean_stem = "asset"
    if had_suffix:
        clean_suf = _ascii_clean_token(p.suffix.lstrip(".")).lower()
        suffix = f".{clean_suf}" if clean_suf else ".png"
    else:
        suffix = ""
    return f"{clean_stem}{suffix}"


def _is_ascii_basename(path_str: str) -> bool:
    name = Path(str(path_str or "")).name
    return bool(name) and all(32 <= ord(ch) < 127 for ch in name)


def _parse_aspect_ratio(aspect_ratio: str, width: int = 0, height: int = 0) -> float | None:
    raw = str(aspect_ratio or "").strip()
    if ":" in raw:
        parts = raw.split(":", 1)
        try:
            num = float(parts[0].strip())
            den = float(parts[1].strip())
            if num > 0 and den > 0:
                return num / den
        except ValueError:
            pass
    if width > 0 and height > 0:
        return float(width) / float(height)
    return None


def _inspect_reference_image(
    path_str: str,
    *,
    min_dim: int = 256,
    min_sharpness: float = 12.0,
    require_ascii_filename: bool = True,
    expected_aspect_ratio: float | None = None,
    expected_aspect_label: str = "",
    strict_aspect_ratio_lock: bool = False,
    aspect_ratio_tolerance: float = 0.05,
) -> dict[str, Any]:
    exp_ratio = round(expected_aspect_ratio, 4) if (expected_aspect_ratio and expected_aspect_ratio > 0) else 0.0
    p = Path(path_str) if path_str else None
    ascii_ok = _is_ascii_basename(path_str) if path_str else True
    if p is None or not p.is_file():
        return {
            "ok": False,
            "width": 0,
            "height": 0,
            "sharpness": 0.0,
            "sha256": "",
            "issues": [f"reference_file_missing:{path_str}"],
            "warnings": [],
            "ascii_filename_ok": ascii_ok,
            "aspect_ratio_actual": 0.0,
            "aspect_ratio_expected": exp_ratio,
            "aspect_ratio_ok": True,
        }
    if p.stat().st_size <= 0:
        return {
            "ok": False,
            "width": 0,
            "height": 0,
            "sharpness": 0.0,
            "sha256": "",
            "issues": [f"reference_file_empty:{path_str}"],
            "warnings": [],
            "ascii_filename_ok": ascii_ok,
            "aspect_ratio_actual": 0.0,
            "aspect_ratio_expected": exp_ratio,
            "aspect_ratio_ok": True,
        }

    # cv2.imread fails on Windows paths containing non-ASCII characters; imdecode handles UTF-8 bytes cleanly.
    img = cv2.imread(str(p))
    if img is None:
        try:
            raw_bytes = p.read_bytes()
            if raw_bytes:
                img = cv2.imdecode(np.frombuffer(raw_bytes, dtype=np.uint8), cv2.IMREAD_COLOR)
        except OSError:
            img = None
    if img is None:
        return {
            "ok": False,
            "width": 0,
            "height": 0,
            "sharpness": 0.0,
            "sha256": "",
            "issues": [f"reference_image_unreadable:{path_str}"],
            "warnings": [],
            "ascii_filename_ok": ascii_ok,
            "aspect_ratio_actual": 0.0,
            "aspect_ratio_expected": exp_ratio,
            "aspect_ratio_ok": True,
        }

    h, w = img.shape[:2]
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    sharpness = float(cv2.Laplacian(gray, cv2.CV_64F).var())
    std_luma = float(np.std(gray))
    sha = compute_sha256(p)

    issues: list[str] = []
    warnings: list[str] = []
    if w < min_dim or h < min_dim:
        issues.append(f"resolution_too_low:{w}x{h} (min {min_dim}x{min_dim})")
    if std_luma < 5.0:
        issues.append(f"blank_or_flat_image:luma_std={std_luma:.2f}")
    if sharpness < min_sharpness:
        issues.append(f"blurry_reference:laplacian_var={sharpness:.2f} < {min_sharpness}")

    if not ascii_ok:
        ascii_msg = f"non_ascii_filename:{p.name} (suggested:{sanitize_ascii_filename(p.name)})"
        if require_ascii_filename:
            issues.append(ascii_msg)
        else:
            warnings.append(ascii_msg)

    actual_ratio = round(w / h, 4) if h > 0 else 0.0
    ratio_ok = True
    if w > 0 and h > 0 and expected_aspect_ratio and expected_aspect_ratio > 0:
        rel_diff = abs((w / h) - expected_aspect_ratio) / expected_aspect_ratio
        ratio_ok = rel_diff <= aspect_ratio_tolerance
        if not ratio_ok:
            label = expected_aspect_label or f"{expected_aspect_ratio:.3f}"
            ratio_msg = (
                f"aspect_ratio_mismatch:{w}x{h} "
                f"(actual={w / h:.3f}, expected={label}, tol={aspect_ratio_tolerance:.0%})"
            )
            if strict_aspect_ratio_lock:
                issues.append(ratio_msg)
            else:
                warnings.append(ratio_msg)

    return {
        "ok": len(issues) == 0,
        "width": int(w),
        "height": int(h),
        "sharpness": round(sharpness, 2),
        "sha256": sha,
        "issues": issues,
        "warnings": warnings,
        "ascii_filename_ok": ascii_ok,
        "aspect_ratio_actual": actual_ratio,
        "aspect_ratio_expected": exp_ratio,
        "aspect_ratio_ok": ratio_ok,
    }


def _build_and_register_reference_check(
    *,
    production_id: str,
    asset_kind: str,
    asset_key: str,
    hash_prefix: str,
    ref_path: str,
    inspected: dict[str, Any],
    registry: ArtifactRegistry | None,
    hashes: dict[str, str],
    blocking: list[str],
    all_warnings: list[str],
    scene_id: str | None = None,
) -> ReferenceAssetCheck:
    issues = list(inspected["issues"])
    item_warnings = list(inspected["warnings"])
    sha = str(inspected["sha256"])
    w = int(inspected["width"])
    h = int(inspected["height"])
    sharp = float(inspected["sharpness"])
    status = "PASS" if (inspected["ok"] and not issues) else "FAIL"

    art_id = None
    if registry is not None and sha:
        rec = registry.register(
            production_id=production_id,
            artifact_type=asset_kind,
            path_or_uri=ref_path,
            scene_id=scene_id,
            sha256=sha,
            generator_provider="reference_preflight",
            codec_metadata={
                "width": w,
                "height": h,
                "sharpness_laplacian": sharp,
                "ascii_filename_ok": bool(inspected["ascii_filename_ok"]),
                "aspect_ratio_actual": float(inspected["aspect_ratio_actual"]),
                "aspect_ratio_ok": bool(inspected["aspect_ratio_ok"]),
            },
            validation_status="VERIFIED" if status == "PASS" else "REJECTED",
        )
        art_id = rec.artifact_id

    label = f"{hash_prefix}:{asset_key}"
    if sha:
        hashes[label] = sha
    if status != "PASS":
        blocking.append(f"{label} -> {'; '.join(issues)}")
    if item_warnings:
        all_warnings.append(f"{label} -> {'; '.join(item_warnings)}")

    return ReferenceAssetCheck(
        asset_kind=asset_kind,
        asset_key=asset_key,
        path=ref_path,
        sha256=sha,
        status=status,
        width=w,
        height=h,
        sharpness_laplacian=sharp,
        artifact_id=art_id,
        issues=issues,
        ascii_filename_ok=bool(inspected["ascii_filename_ok"]),
        aspect_ratio_actual=float(inspected["aspect_ratio_actual"]),
        aspect_ratio_expected=float(inspected["aspect_ratio_expected"]),
        aspect_ratio_ok=bool(inspected["aspect_ratio_ok"]),
        warnings=item_warnings,
    )


def _read_image_unicode(path_str: str | Path) -> np.ndarray | None:
    p = Path(path_str)
    if not p.is_file():
        return None
    img = cv2.imread(str(p))
    if img is None:
        try:
            raw = p.read_bytes()
            if raw:
                img = cv2.imdecode(np.frombuffer(raw, dtype=np.uint8), cv2.IMREAD_COLOR)
        except OSError:
            return None
    return img


def _write_image_unicode(out_path: Path, img: np.ndarray) -> Path:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    ext = out_path.suffix.lower() or ".png"
    ok, buf = cv2.imencode(ext, img)
    if not ok:
        raise RuntimeError(f"Failed to encode image to {out_path}")
    out_path.write_bytes(buf.tobytes())
    return out_path


def _canonical_character_base(char_id: str, same_character_groups: dict[str, str] | None = None) -> str:
    if same_character_groups:
        if char_id in same_character_groups:
            return str(same_character_groups[char_id]).strip().upper()
        if char_id.upper() in same_character_groups:
            return str(same_character_groups[char_id.upper()]).strip().upper()
    cleaned = re.sub(r"(?:_VO|_VOICE|_ALT|_COAT|_HOME|_DUSK|_WARM|_YOUNG|_OLD)$", "", str(char_id).strip(), flags=re.IGNORECASE)
    return (cleaned or str(char_id)).upper()


def _extract_face_roi_opencv(img: np.ndarray) -> np.ndarray:
    h, w = img.shape[:2]
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    try:
        cascade_path = Path(cv2.data.haarcascades) / "haarcascade_frontalface_default.xml"
        if cascade_path.is_file():
            clf = cv2.CascadeClassifier(str(cascade_path))
            faces = clf.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=4, minSize=(48, 48))
            if len(faces) > 0:
                x, y, fw, fh = max(faces, key=lambda b: int(b[2]) * int(b[3]))
                pad_x, pad_y = int(fw * 0.15), int(fh * 0.15)
                x0, y0 = max(0, int(x) - pad_x), max(0, int(y) - pad_y)
                x1, y1 = min(w, int(x + fw) + pad_x), min(h, int(y + fh) + pad_y)
                if x1 > x0 and y1 > y0:
                    return img[y0:y1, x0:x1]
    except Exception:
        pass
    # Fallback: central portrait crop (where character headshots sit)
    y0, y1 = int(h * 0.10), int(h * 0.85)
    x0, x1 = int(w * 0.20), int(w * 0.80)
    return img[y0:y1, x0:x1] if (y1 > y0 and x1 > x0) else img


def _opencv_face_similarity(img_a: np.ndarray, img_b: np.ndarray) -> float:
    roi_a = cv2.resize(_extract_face_roi_opencv(img_a), (128, 128), interpolation=cv2.INTER_AREA)
    roi_b = cv2.resize(_extract_face_roi_opencv(img_b), (128, 128), interpolation=cv2.INTER_AREA)

    # Elliptical portrait mask covers face + hair silhouette while trimming outer lamp/background corners
    mask = np.zeros((128, 128), dtype=np.uint8)
    cv2.ellipse(mask, (64, 64), (56, 60), 0, 0, 360, 255, -1)

    hsv_a = cv2.cvtColor(roi_a, cv2.COLOR_BGR2HSV)
    hsv_b = cv2.cvtColor(roi_b, cv2.COLOR_BGR2HSV)
    hist_a = cv2.calcHist([hsv_a], [0, 1], mask, [24, 24], [0, 180, 0, 256]).flatten()
    hist_b = cv2.calcHist([hsv_b], [0, 1], mask, [24, 24], [0, 180, 0, 256]).flatten()
    na, nb = float(np.linalg.norm(hist_a)), float(np.linalg.norm(hist_b))
    hist_sim = float(np.dot(hist_a, hist_b) / (na * nb)) if (na > 1e-9 and nb > 1e-9) else 0.0

    ga = cv2.resize(cv2.cvtColor(roi_a, cv2.COLOR_BGR2GRAY), (64, 64), interpolation=cv2.INTER_AREA).astype(np.float32)
    gb = cv2.resize(cv2.cvtColor(roi_b, cv2.COLOR_BGR2GRAY), (64, 64), interpolation=cv2.INTER_AREA).astype(np.float32)
    mask64 = cv2.resize(mask, (64, 64), interpolation=cv2.INTER_NEAREST) > 0
    ga_m = ga[mask64] - float(ga[mask64].mean())
    gb_m = gb[mask64] - float(gb[mask64].mean())
    nga, ngb = float(np.linalg.norm(ga_m)), float(np.linalg.norm(gb_m))
    struct_sim = max(0.0, float(np.dot(ga_m, gb_m) / (nga * ngb))) if (nga > 1e-6 and ngb > 1e-6) else 0.0

    # Combine inner-face palette + structural facial geometry
    score = 0.40 * max(0.0, min(1.0, hist_sim)) + 0.60 * max(0.0, min(1.0, struct_sim))
    return round(max(0.0, min(1.0, score)), 4)


def check_cast_visual_separation(
    character_ref_paths: dict[str, str | Path],
    *,
    same_character_groups: dict[str, str] | None = None,
    max_similarity: float | None = None,
    backend: str = "auto",
    strict: bool = True,
) -> CastSeparationReport:
    """Detect AI same-face / lookalike collisions across distinct cast members (e.g. Clara vs Maya).

    Automatically skips pairs belonging to the same character base (e.g. CLARA vs CLARA_VO or
    explicit `same_character_groups`). Uses cached InsightFace ArcFace embeddings when available,
    with a deterministic 100%-offline OpenCV facial ROI structural+HSV fallback.
    """
    insight_app = None
    eff_backend = "opencv"
    if backend in {"auto", "insightface"}:
        try:
            from ..hollywood_qa import _load_insightface_app

            insight_app = _load_insightface_app()
            if insight_app is not None:
                eff_backend = "insightface"
        except Exception:
            insight_app = None

    threshold = (
        float(max_similarity)
        if max_similarity is not None
        else (0.65 if eff_backend == "insightface" else 0.86)
    )

    loaded: dict[str, np.ndarray] = {}
    embeddings: dict[str, np.ndarray] = {}
    warnings: list[str] = []
    for cid, raw_p in character_ref_paths.items():
        if not raw_p:
            continue
        img = _read_image_unicode(raw_p)
        if img is None:
            warnings.append(f"cast_separation_unreadable:{cid}")
            continue
        loaded[cid] = img
        if insight_app is not None:
            try:
                faces = insight_app.get(img)
                if faces:
                    best = max(faces, key=lambda f: float((f.bbox[2] - f.bbox[0]) * (f.bbox[3] - f.bbox[1])))
                    emb = np.asarray(best.normed_embedding, dtype=np.float32)
                    embeddings[cid] = emb
            except Exception:
                pass

    cids = list(loaded.keys())
    pairs: list[CastSeparationPair] = []
    lookalikes: list[CastSeparationPair] = []
    blocking: list[str] = []

    for i in range(len(cids)):
        for j in range(i + 1, len(cids)):
            ca, cb = cids[i], cids[j]
            if _canonical_character_base(ca, same_character_groups) == _canonical_character_base(cb, same_character_groups):
                continue
            if eff_backend == "insightface" and ca in embeddings and cb in embeddings:
                sim = round(max(0.0, min(1.0, float(np.dot(embeddings[ca], embeddings[cb])))), 4)
                pair_backend = "insightface"
                pair_thr = threshold
            else:
                sim = _opencv_face_similarity(loaded[ca], loaded[cb])
                pair_backend = "opencv"
                pair_thr = float(max_similarity) if max_similarity is not None else 0.86

            flagged = sim >= pair_thr
            entry = CastSeparationPair(
                char_a=ca,
                char_b=cb,
                similarity=sim,
                threshold=pair_thr,
                flagged=flagged,
                backend=pair_backend,
            )
            pairs.append(entry)
            if flagged:
                lookalikes.append(entry)
                msg = (
                    f"CAST_LOOKALIKE_COLLISION:{ca}~{cb} "
                    f"(similarity={sim:.3f} >= {pair_thr:.2f}, backend={pair_backend}) — "
                    "redesign hair/wardrobe/silhouette so audience can distinguish characters immediately."
                )
                if strict:
                    blocking.append(msg)
                else:
                    warnings.append(msg)

    status = "FAIL" if blocking else ("REVIEW_REQUIRED" if lookalikes else "PASS")
    return CastSeparationReport(
        status=status,
        backend=eff_backend,
        threshold=threshold,
        pairs=pairs,
        lookalike_pairs=lookalikes,
        warnings=warnings,
        blocking_reasons=blocking,
    )


def build_pairwise_raccord_strip(
    ordered_frames: list[tuple[str, str | Path]],
    out_dir: Path | str,
    *,
    panel_width: int = 960,
    panel_height: int = 540,
    color_shift_threshold: float = 0.42,
) -> list[PairwiseRaccordEntry]:
    """Generate high-resolution side-by-side Storyboard Raccord Strips (`SH_N` vs `SH_{N+1}`).

    Replaces tiny 12-tile contact sheets that mask wardrobe color flips, jumping table lamps,
    and 180-degree reverse-shot background collisions prior to locking Start-Frames for video.
    """
    dest = Path(out_dir)
    dest.mkdir(parents=True, exist_ok=True)
    header_h = 60
    entries: list[PairwiseRaccordEntry] = []

    for idx in range(len(ordered_frames) - 1):
        sid_a, path_a = ordered_frames[idx]
        sid_b, path_b = ordered_frames[idx + 1]
        img_a = _read_image_unicode(path_a)
        img_b = _read_image_unicode(path_b)
        if img_a is None or img_b is None:
            continue

        pa = cv2.resize(img_a, (panel_width, panel_height), interpolation=cv2.INTER_AREA)
        pb = cv2.resize(img_b, (panel_width, panel_height), interpolation=cv2.INTER_AREA)

        hsv_a = cv2.cvtColor(pa, cv2.COLOR_BGR2HSV)
        hsv_b = cv2.cvtColor(pb, cv2.COLOR_BGR2HSV)
        ha = cv2.calcHist([hsv_a], [0, 1], None, [24, 24], [0, 180, 0, 256]).astype(np.float32)
        hb = cv2.calcHist([hsv_b], [0, 1], None, [24, 24], [0, 180, 0, 256]).astype(np.float32)
        ha /= max(float(ha.sum()), 1e-9)
        hb /= max(float(hb.sum()), 1e-9)
        delta = round(float(cv2.compareHist(ha, hb, cv2.HISTCMP_BHATTACHARYYA)), 4)
        flagged = delta >= float(color_shift_threshold)

        # Canvas styled in Emerald/Gold/Crimson dark-room palette (#081612 header, #10B981 / #EF4444 accent)
        canvas = np.full((panel_height + header_h, panel_width * 2 + 8, 3), (18, 22, 8), dtype=np.uint8)
        canvas[header_h : header_h + panel_height, 0:panel_width] = pa
        canvas[header_h : header_h + panel_height, panel_width + 8 : panel_width * 2 + 8] = pb
        divider_bgr = (68, 68, 239) if flagged else (129, 185, 16)  # #EF4444 vs #10B981
        canvas[header_h:, panel_width : panel_width + 8] = divider_bgr

        status_lbl = f"REVIEW RACCORD (delta={delta:.2f})" if flagged else f"OK (delta={delta:.2f})"
        cv2.putText(canvas, f"PREV: {sid_a}", (20, 40), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (183, 231, 110), 2, cv2.LINE_AA)
        cv2.putText(canvas, f"NEXT: {sid_b}", (panel_width + 28, 40), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (212, 245, 0), 2, cv2.LINE_AA)
        cv2.putText(canvas, status_lbl, (panel_width - 210, 40), cv2.FONT_HERSHEY_SIMPLEX, 0.78, divider_bgr, 2, cv2.LINE_AA)

        safe_name = sanitize_ascii_filename(f"raccord_{idx + 1:03d}_{sid_a}_to_{sid_b}.jpg")
        out_p = _write_image_unicode(dest / safe_name, canvas)
        entries.append(
            PairwiseRaccordEntry(
                shot_a=sid_a,
                shot_b=sid_b,
                strip_path=str(out_p),
                color_shift_delta=delta,
                threshold=float(color_shift_threshold),
                flagged=flagged,
                note=(
                    "Significant color/lighting/wardrobe shift between adjacent shots — verify raccord before video generation."
                    if flagged
                    else "Adjacent palette continuity within normal range."
                ),
            )
        )
    return entries


def _resolve_preflight_asset_path(raw_path: str | Path, base_dir: Path | str | None = None) -> str:
    """Resolve relative contract asset paths against `base_dir` when present so CLI runs never false-fail."""
    s = str(raw_path or "").strip()
    if not s:
        return ""
    p = Path(s)
    if p.is_absolute() or p.is_file() or base_dir is None:
        return s
    cand = (Path(base_dir) / p).resolve()
    return str(cand) if cand.is_file() else s


def run_character_reference_preflight(
    contract: ProductionContract,
    *,
    registry: ArtifactRegistry | None = None,
    base_dir: Path | str | None = None,
    scene_reference_paths: dict[str, str | Path] | None = None,
    costume_metadata_by_char: dict[str, str] | None = None,
    min_dim: int = 256,
    min_sharpness: float = 12.0,
    require_ascii_filenames: bool = True,
    strict_aspect_ratio_lock: bool = False,
    aspect_ratio_tolerance: float = 0.05,
    check_cast_separation: bool = False,
    max_cast_similarity: float | None = None,
    same_character_groups: dict[str, str] | None = None,
) -> ReferencePreflightReport:
    """Validate character identity, costume metadata, entity-type binding, cast separation, scene & prop refs."""
    checks: list[ReferenceAssetCheck] = []
    hashes: dict[str, str] = {}
    seen_char_hashes: dict[str, str] = {}
    seen_prop_hashes: dict[str, str] = {}
    blocking: list[str] = []
    all_warnings: list[str] = []
    costumes = costume_metadata_by_char or {}
    scene_refs = scene_reference_paths or {}
    prop_name_re = re.compile(r"(?:^|[_\-\s])prop(?:[_\-\s]|$)", flags=re.IGNORECASE)
    char_name_re = re.compile(r"(?:^|[_\-\s])char(?:acter)?(?:[_\-\s]|$)", flags=re.IGNORECASE)

    expected_ratio = _parse_aspect_ratio(
        contract.resolution.aspect_ratio, contract.resolution.width, contract.resolution.height
    )
    expected_label = contract.resolution.aspect_ratio or f"{contract.resolution.width}:{contract.resolution.height}"

    inspect_kwargs = {
        "min_dim": min_dim,
        "min_sharpness": min_sharpness,
        "require_ascii_filename": require_ascii_filenames,
        "expected_aspect_ratio": expected_ratio,
        "expected_aspect_label": expected_label,
        "strict_aspect_ratio_lock": strict_aspect_ratio_lock,
        "aspect_ratio_tolerance": aspect_ratio_tolerance,
    }

    # 1. Character identity & costume references
    char_ref_paths: dict[str, str] = {}
    for cid, cspec in contract.character_registry.items():
        ref_path = _resolve_preflight_asset_path(cspec.reference_asset_path or "", base_dir)
        inspected = _inspect_reference_image(ref_path, **inspect_kwargs)
        costume_desc = costumes.get(cid) or costumes.get(cid.upper()) or cspec.role or ""
        if not str(costume_desc).strip():
            inspected["issues"].append(f"missing_costume_or_identity_metadata:{cid}")
        if ref_path and prop_name_re.search(Path(ref_path).stem):
            inspected["issues"].append(f"entity_type_mismatch:character_{cid}_bound_to_prop_file:{Path(ref_path).name}")
            inspected["ok"] = False
        sha = str(inspected["sha256"])
        if sha and sha in seen_char_hashes and seen_char_hashes[sha] != cid:
            inspected["issues"].append(f"duplicate_character_reference_hash_with:{seen_char_hashes[sha]}")
            inspected["ok"] = False
        elif sha:
            seen_char_hashes[sha] = cid
            char_ref_paths[cid] = ref_path

        checks.append(
            _build_and_register_reference_check(
                production_id=contract.production_id,
                asset_kind="character_ref",
                asset_key=cid,
                hash_prefix="char",
                ref_path=ref_path,
                inspected=inspected,
                registry=registry,
                hashes=hashes,
                blocking=blocking,
                all_warnings=all_warnings,
            )
        )

    # 2. Scene / location reference plates
    checked_scenes = 0
    for sc in contract.scene_registry:
        sc_path = _resolve_preflight_asset_path(
            scene_refs.get(sc.scene_id) or scene_refs.get(sc.location_id) or "",
            base_dir,
        )
        if not sc_path:
            continue
        checked_scenes += 1
        inspected = _inspect_reference_image(sc_path, **inspect_kwargs)
        checks.append(
            _build_and_register_reference_check(
                production_id=contract.production_id,
                asset_kind="scene_ref",
                asset_key=sc.scene_id,
                hash_prefix="scene",
                ref_path=sc_path,
                inspected=inspected,
                registry=registry,
                hashes=hashes,
                blocking=blocking,
                all_warnings=all_warnings,
                scene_id=sc.scene_id,
            )
        )

    # 3. Prop reference assets (when explicitly supplied on PropSpec)
    for pid, pspec in contract.prop_registry.items():
        prop_path = _resolve_preflight_asset_path(pspec.reference_asset_path or "", base_dir)
        if not prop_path:
            continue
        inspected = _inspect_reference_image(prop_path, **inspect_kwargs)
        if char_name_re.search(Path(prop_path).stem):
            inspected["issues"].append(f"entity_type_mismatch:prop_{pid}_bound_to_character_file:{Path(prop_path).name}")
            inspected["ok"] = False
        sha = str(inspected["sha256"])
        if sha and sha in seen_char_hashes:
            inspected["issues"].append(
                f"entity_type_hash_collision:prop_{pid}_shares_hash_with_character:{seen_char_hashes[sha]}"
            )
            inspected["ok"] = False
        elif sha:
            seen_prop_hashes[sha] = pid
        checks.append(
            _build_and_register_reference_check(
                production_id=contract.production_id,
                asset_kind="prop_ref",
                asset_key=pid,
                hash_prefix="prop",
                ref_path=prop_path,
                inspected=inspected,
                registry=registry,
                hashes=hashes,
                blocking=blocking,
                all_warnings=all_warnings,
            )
        )

    # 4. Optional Cross-Cast Visual Separation Check (anti same-face syndrome, e.g. Clara vs Maya)
    cast_sep_dict: dict[str, Any] | None = None
    cast_sep_failed = False
    if check_cast_separation and len(char_ref_paths) >= 2:
        sep_rep = check_cast_visual_separation(
            char_ref_paths,
            same_character_groups=same_character_groups,
            max_similarity=max_cast_similarity,
            strict=True,
        )
        cast_sep_dict = sep_rep.to_dict()
        if sep_rep.warnings:
            all_warnings.extend(sep_rep.warnings)
        if sep_rep.status == "FAIL":
            cast_sep_failed = True
            blocking.extend(sep_rep.blocking_reasons)

    passed = sum(1 for c in checks if c.status == "PASS")
    failed = sum(1 for c in checks if c.status == "FAIL")
    review = sum(1 for c in checks if c.status == "REVIEW_REQUIRED")
    if failed > 0 or cast_sep_failed or not checks:
        overall = "FAIL"
        if not checks:
            blocking.append("no_character_or_scene_references_registered")
    elif review > 0:
        overall = "REVIEW_REQUIRED"
    else:
        overall = "PASS"

    return ReferencePreflightReport(
        production_id=contract.production_id,
        status=overall,
        checked_characters=len(contract.character_registry),
        checked_scenes=checked_scenes,
        passed_count=passed,
        failed_count=failed,
        review_count=review,
        reference_asset_hashes=hashes,
        checks=checks,
        blocking_reasons=blocking,
        strict_aspect_ratio_lock=strict_aspect_ratio_lock,
        require_ascii_filenames=require_ascii_filenames,
        expected_aspect_ratio=expected_label,
        warnings=all_warnings,
        cast_separation=cast_sep_dict,
    )


# ---------------------------------------------------------------------------
# 2. Dialogue & Lip-Sync Preflight (Single-Speaker + Silent-Listener)
# ---------------------------------------------------------------------------


def _generate_synthetic_mouth_test_clip(
    output_path: Path,
    *,
    speaker_mouth_moves: bool,
    silent_mouth_moves: bool,
    two_faces: bool = False,
    burn_subtitle_text: str | None = None,
    duration_s: float = 2.0,
    fps: int = 24,
    width: int = 320,
    height: int = 180,
) -> tuple[Path, dict[str, tuple[int, int, int, int]]]:
    """Create deterministic OpenCV/FFmpeg test clip with explicit mouth ROI activity & audio."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    raw_vid = output_path.with_suffix(".raw.mp4")
    n_frames = max(12, int(round(duration_s * fps)))
    fourcc = cv2.VideoWriter_fourcc(*"mp4v")
    writer = cv2.VideoWriter(str(raw_vid), fourcc, float(fps), (width, height))

    mouth_rois: dict[str, tuple[int, int, int, int]] = {}
    if two_faces:
        mouth_rois["SPEAKER"] = (56, 46, 72, 72)
        mouth_rois["LISTENER"] = (192, 46, 72, 72)
    else:
        mouth_rois["PRIMARY"] = (124, 46, 72, 72)

    try:
        for i in range(n_frames):
            frame = np.full((height, width, 3), (26, 36, 32), dtype=np.uint8)
            # Background landmarks for stable optical flow
            for x in range(16, width, 40):
                cv2.line(frame, (x, 0), (x, height), (55, 72, 65), 1)
            if two_faces:
                # Left face (SPEAKER)
                cv2.circle(frame, (92, 82), 34, (160, 175, 195), -1)
                mh_l = 9 if (speaker_mouth_moves and (i % 4 < 2)) else 2
                cv2.rectangle(frame, (78, 102 - mh_l // 2), (106, 102 + mh_l // 2), (35, 35, 150) if mh_l > 4 else (70, 70, 95), -1)
                # Right face (LISTENER)
                cv2.circle(frame, (228, 82), 34, (150, 170, 188), -1)
                mh_r = 9 if (silent_mouth_moves and (i % 4 < 2)) else 2
                cv2.rectangle(frame, (214, 102 - mh_r // 2), (242, 102 + mh_r // 2), (35, 35, 150) if mh_r > 4 else (70, 70, 95), -1)
            else:
                cv2.circle(frame, (160, 82), 36, (162, 178, 198), -1)
                open_mouth = speaker_mouth_moves and (i % 2 == 0)
                if open_mouth:
                    cv2.rectangle(frame, (138, 92), (182, 114), (15, 15, 25), -1)
                    cv2.rectangle(frame, (144, 94), (176, 100), (245, 245, 245), -1)
                else:
                    cv2.rectangle(frame, (144, 101), (176, 104), (150, 165, 185), -1)

            if burn_subtitle_text:
                cv2.rectangle(frame, (30, 146), (290, 172), (15, 15, 15), -1)
                cv2.putText(frame, burn_subtitle_text, (40, 165), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (255, 255, 255), 2)
            writer.write(frame)
    finally:
        writer.release()

    # Mux clean 48kHz stereo audio track via FFmpeg
    ff = find_ffmpeg()
    tone = "sine=frequency=320:sample_rate=48000" if speaker_mouth_moves else "anullsrc=r=48000:cl=stereo"
    subprocess.run(
        [
            ff,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(raw_vid),
            "-f",
            "lavfi",
            "-t",
            f"{duration_s:.2f}",
            "-i",
            tone,
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-ar",
            "48000",
            "-ac",
            "2",
            "-shortest",
            str(output_path),
        ],
        check=True,
        **_popen_kwargs(),
    )
    raw_vid.unlink(missing_ok=True)
    return output_path, mouth_rois


@dataclass
class DialogueLipSyncPreflightClip:
    case_id: str
    shot_id: str
    clip_path: str
    prompt_version_id: str | None
    artifact_id: str | None
    lipsync_status: str
    strict_audio_status: str
    camera_status: str
    overall_status: str  # PASS | FAIL | REVIEW_REQUIRED
    details: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class DialogueLipSyncPreflightReport:
    production_id: str
    provider_id: str
    execution_mode: str  # OFFLINE_SYNTHETIC | LIVE_PROVIDER
    status: str  # PASS | FAIL | REVIEW_REQUIRED
    paid_calls_executed: int
    clips: list[DialogueLipSyncPreflightClip] = field(default_factory=list)
    caveat: str = ""
    created_at: str = field(default_factory=_utc_now)

    def to_dict(self) -> dict[str, Any]:
        return {
            "production_id": self.production_id,
            "provider_id": self.provider_id,
            "execution_mode": self.execution_mode,
            "status": self.status,
            "paid_calls_executed": self.paid_calls_executed,
            "caveat": self.caveat,
            "created_at": self.created_at,
            "clips": [c.to_dict() for c in self.clips],
        }


def run_dialogue_lipsync_preflight(
    contract: ProductionContract,
    *,
    work_dir: Path | str,
    registry: ArtifactRegistry,
    provider_id: str = "muse_video_default",
    model_identity: str = "muse_video_default_offline_sim",
    reference_asset_paths: dict[str, str | Path] | None = None,
    allow_paid_calls: bool = False,
    live_mode: bool = False,
) -> DialogueLipSyncPreflightReport:
    """Generate & validate single-speaker dialogue and silent-listener preflight test clips."""
    if live_mode and not allow_paid_calls:
        raise PaidProviderCallBlockedError(
            "Live Muse AI dialogue/lip-sync preflight requires explicit user approval (allow_paid_calls=True)."
        )

    out_dir = Path(work_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    char_ids = list(contract.character_registry.keys())
    speaker_id = char_ids[0] if char_ids else "SPEAKER_A"
    listener_id = char_ids[1] if len(char_ids) > 1 else speaker_id
    char_reg_dicts = {
        cid: {
            "appearance": f"{cs.display_name} ({cs.role or 'character'})",
            "reference_asset_path": cs.reference_asset_path,
        }
        for cid, cs in contract.character_registry.items()
    }

    sample_line = (
        contract.approved_dialogue_manifest[0].approved_text
        if contract.approved_dialogue_manifest
        else "I need to speak with you before the ceremony begins."
    )

    test_cases = [
        (
            "PF_01_SINGLE_SPEAKER",
            CinematicShotSpec(
                shot_id="PF_SINGLE_SPEAKER",
                scene_id="PREFLIGHT",
                story_beat="Preflight Single-Speaker Dialogue Test",
                emotion="confrontation",
                emotion_intensity=0.65,
                active_speaker_id=speaker_id,
                visible_characters=[speaker_id],
                silent_characters=[],
                dialogue_line_ids=["PF_DL01"],
                shot_size="medium_close_up",
                camera_level="eye_level",
                camera_movement=CameraMovementInstruction.from_registry("locked_off_static", duration_frames=48),
                lens=LensSpec(focus_target=speaker_id),
                camera_continuity=CameraContinuitySpec(axis_side="left_of_axis", eyeline_direction="camera_right"),
                audio=ShotAudioSpec(audio_mode="single_speaker_dialogue", dialogue_text=sample_line),
                generation_policy=GenerationPolicySpec(provider=provider_id),
            ),
            True,
            False,
            sample_line,
        ),
        (
            "PF_02_SILENT_LISTENER",
            CinematicShotSpec(
                shot_id="PF_SILENT_LISTENER",
                scene_id="PREFLIGHT",
                story_beat="Preflight Silent-Listener Reaction Test",
                emotion="emotional_vulnerability",
                emotion_intensity=0.6,
                active_speaker_id=None,
                visible_characters=[listener_id],
                silent_characters=[listener_id],
                dialogue_line_ids=[],
                shot_size="close_up",
                camera_level="eye_level",
                camera_movement=CameraMovementInstruction.from_registry("locked_off_static", duration_frames=48),
                lens=LensSpec(focus_target=listener_id),
                camera_continuity=CameraContinuitySpec(axis_side="left_of_axis", eyeline_direction="camera_left"),
                audio=ShotAudioSpec(audio_mode="reaction_silent", dialogue_text=""),
                generation_policy=GenerationPolicySpec(provider=provider_id),
            ),
            False,
            False,
            "",
        ),
    ]

    results: list[DialogueLipSyncPreflightClip] = []
    for case_id, shot_spec, spk_moves, sil_moves, exp_dlg in test_cases:
        compiled = compile_cinematic_muse_prompt(
            shot_spec,
            fps=contract.fps_num,
            character_registry=char_reg_dicts,
            all_film_character_ids=char_ids,
            reference_asset_paths=reference_asset_paths,
            audio_delivery_spec=contract.audio_delivery_spec,
        )
        pv = record_compiled_prompt_version(
            registry,
            compiled,
            production_id=contract.production_id,
            model_identity=model_identity,
            generation_params={
                "fps": contract.fps_num,
                "duration_frames": shot_spec.planned_duration_frames,
                "preflight_case": case_id,
            },
        )
        clip_p = out_dir / f"{case_id.lower()}.mp4"
        _, rois = _generate_synthetic_mouth_test_clip(
            clip_p,
            speaker_mouth_moves=spk_moves,
            silent_mouth_moves=sil_moves,
            two_faces=False,
            duration_s=2.0,
            fps=contract.fps_num,
        )
        art = registry.ingest_and_verify_media(
            production_id=contract.production_id,
            artifact_type="preflight_clip",
            local_path=clip_p,
            shot_id=shot_spec.shot_id,
            generator_provider=provider_id,
            model_id=model_identity,
            prompt_hash=compiled.prompt_sha256,
            expected_duration_frames=shot_spec.planned_duration_frames,
            fps_num=contract.fps_num,
            fps_den=contract.fps_den,
        )

        # Real OpenCV mouth-motion measurement + LipSync QA
        target_char = shot_spec.active_speaker_id or listener_id
        face_signals = measure_mouth_motion_for_regions(
            clip_p,
            [{"track_id": "face_0", "character_id": target_char, "bbox": rois["PRIMARY"]}],
        )
        char_specs = dict(contract.character_registry)
        if target_char not in char_specs:
            char_specs[target_char] = CharacterSpec(character_id=target_char, display_name=target_char)
        dl_by_id: dict[str, DialogueLineSpec] = {}
        if shot_spec.active_speaker_id and exp_dlg:
            dl_by_id["PF_DL01"] = DialogueLineSpec(
                line_id="PF_DL01",
                scene_id="PREFLIGHT",
                shot_id=shot_spec.shot_id,
                speaker_id=shot_spec.active_speaker_id,
                approved_text=exp_dlg,
                order_index=1,
            )
        ownership = SpeakerOwnershipSpec(
            shot_id=shot_spec.shot_id,
            shot_type="SINGLE_SPEAKER" if shot_spec.active_speaker_id else "SILENT_REACTION",
            active_speaker_id=shot_spec.active_speaker_id,
            visible_character_ids=list(shot_spec.visible_characters),
            silent_character_ids=list(shot_spec.silent_characters),
            dialogue_line_ids=list(dl_by_id.keys()),
            camera_target=target_char,
            speaker_lip_sync_required=bool(shot_spec.active_speaker_id),
            silent_character_mouth_motion="NONE",
        )
        lip_qa = evaluate_lipsync_qa(
            ownership,
            clip_p,
            character_registry=char_specs,
            dialogue_lines_by_id=dl_by_id,
            face_signals=face_signals,
            asr_entry={"spoken_text": exp_dlg, "confidence": 0.99} if exp_dlg else {"spoken_text": "", "confidence": 0.99},
            detected_audio_speaker_count=1 if spk_moves else 0,
            policy=contract.qa_policy,
        )
        cam_qa = evaluate_clip_camera_motion(
            clip_p,
            expected_movement_id=shot_spec.camera_movement.movement_id,
            shot_id=shot_spec.shot_id,
        )
        aud_qa = evaluate_strict_audio_policy(
            clip_p,
            shot_id=shot_spec.shot_id,
            forbid_in_model_bgm=contract.audio_delivery_spec.forbid_in_model_bgm,
            forbid_in_model_narration=contract.audio_delivery_spec.forbid_in_model_narration,
            forbid_secondary_voices=contract.audio_delivery_spec.forbid_secondary_voices,
            forbid_burned_in_subtitles=contract.audio_delivery_spec.forbid_burned_in_subtitles,
            observed_audio_events={"speaker_count_detected": 1 if spk_moves else 0},
        )

        statuses = {lip_qa.status, cam_qa.status, aud_qa.status}
        if "FAIL" in statuses:
            ov = "FAIL"
        elif "REVIEW_REQUIRED" in statuses or "UNKNOWN" in statuses:
            ov = "REVIEW_REQUIRED"
        else:
            ov = "PASS"

        registry.update_prompt_version_qa(
            pv.version_id,
            artifact_id=art.artifact_id,
            qa_outcome={
                "overall_status": ov,
                "lipsync_status": lip_qa.status,
                "camera_status": cam_qa.status,
                "strict_audio_status": aud_qa.status,
            },
        )
        results.append(
            DialogueLipSyncPreflightClip(
                case_id=case_id,
                shot_id=shot_spec.shot_id,
                clip_path=str(clip_p),
                prompt_version_id=pv.version_id,
                artifact_id=art.artifact_id,
                lipsync_status=lip_qa.status,
                strict_audio_status=aud_qa.status,
                camera_status=cam_qa.status,
                overall_status=ov,
                details={
                    "lipsync": lip_qa.to_dict(),
                    "camera": cam_qa.to_dict(),
                    "strict_audio": aud_qa.to_dict(),
                },
            )
        )

    if any(r.overall_status == "FAIL" for r in results):
        final_st = "FAIL"
    elif any(r.overall_status != "PASS" for r in results):
        final_st = "REVIEW_REQUIRED"
    else:
        final_st = "PASS"

    return DialogueLipSyncPreflightReport(
        production_id=contract.production_id,
        provider_id=provider_id,
        execution_mode="OFFLINE_SYNTHETIC",
        status=final_st,
        paid_calls_executed=0,
        clips=results,
        caveat=(
            "Executed with deterministic offline synthetic clips (0 paid provider calls). "
            "Real Muse AI lip-sync fidelity requires approved live preflight clips."
        ),
    )


# ---------------------------------------------------------------------------
# 3. Controlled Single-Variable A/B Prompt Testing
# ---------------------------------------------------------------------------


@dataclass
class ABExperimentResult:
    experiment_id: str
    production_id: str
    shot_id: str
    changed_variable: str
    old_value: Any
    new_value: Any
    variant_a_version_id: str
    variant_b_version_id: str
    variant_a_artifact_id: str
    variant_b_artifact_id: str
    variant_a_qa: dict[str, Any]
    variant_b_qa: dict[str, Any]
    outcome: str  # IMPROVED | REGRESSED | NEUTRAL | REVIEW_REQUIRED
    recommended_winner: str  # A | B | REVIEW_REQUIRED
    summary: str
    created_at: str = field(default_factory=_utc_now)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _qa_rank(status: str) -> int:
    return {"FAIL": 0, "UNKNOWN": 1, "REVIEW_REQUIRED": 2, "PASS": 3}.get(status, 0)


class ControlledABPromptTester:
    """Runs controlled single-variable prompt A/B tests, preserving both versions & artifacts."""

    def __init__(self, registry: ArtifactRegistry) -> None:
        self.registry = registry

    def apply_single_variable_mutation(
        self,
        baseline: CinematicShotSpec,
        mutations: dict[str, Any],
        *,
        allow_multi_variable: bool = False,
    ) -> tuple[CinematicShotSpec, str, Any, Any]:
        """Mutate exactly ONE allowed variable (unless `allow_multi_variable=True`) and return (new_spec, var, old, new)."""
        if not mutations:
            raise ValueError("Controlled A/B test requires at least one variable mutation.")
        unknown = [k for k in mutations if k not in ALLOWED_AB_VARIABLES]
        if unknown:
            raise ValueError(f"Unsupported A/B test variable(s): {unknown}. Allowed: {sorted(ALLOWED_AB_VARIABLES)}")
        if len(mutations) > 1 and not allow_multi_variable:
            raise MultiVariableMutationError(
                f"Controlled A/B testing requires changing ONE variable at a time; got {sorted(mutations.keys())}. "
                "Set allow_multi_variable=True only with explicit justification."
            )

        mutated = CinematicShotSpec.from_dict(baseline.to_dict())
        var_name = next(iter(mutations.keys()))
        new_val = mutations[var_name]
        old_val: Any = None

        for k, v in mutations.items():
            if k == "movement_id":
                old_val = baseline.camera_movement.movement_id
                mutated.camera_movement = CameraMovementInstruction.from_registry(
                    str(v),
                    duration_frames=mutated.camera_movement.duration_frames,
                    start_framing=mutated.shot_size,
                    end_framing=mutated.shot_size,
                )
            elif k == "shot_size":
                old_val = baseline.shot_size
                mutated.shot_size = str(v)
                mutated.camera_movement.start_framing = str(v)
            elif k == "camera_level":
                old_val = baseline.camera_level
                mutated.camera_level = str(v)
            elif k == "motion_intensity":
                old_val = baseline.camera_movement.motion_intensity
                mutated.camera_movement.motion_intensity = str(v)
            elif k == "visible_characters":
                old_val = list(baseline.visible_characters)
                mutated.visible_characters = [str(c).upper() for c in v]
                mutated.silent_characters = [c for c in mutated.visible_characters if c != mutated.active_speaker_id]
            elif k == "focal_length_feel":
                old_val = baseline.lens.focal_length_feel
                mutated.lens.focal_length_feel = str(v)
            elif k == "depth_of_field":
                old_val = baseline.lens.depth_of_field
                mutated.lens.depth_of_field = str(v)
            elif k == "audio_mode":
                old_val = baseline.audio.audio_mode
                mutated.audio.audio_mode = str(v)
            elif k == "duration_frames":
                old_val = baseline.camera_movement.duration_frames
                mutated.camera_movement.duration_frames = int(v)
            elif k == "acting_direction":
                old_val = baseline.acting_direction
                mutated.acting_direction = str(v)

        label = var_name if len(mutations) == 1 else "+".join(sorted(mutations.keys()))
        return mutated, label, old_val, new_val

    def evaluate_ab_pair(
        self,
        *,
        production_id: str,
        baseline_shot: CinematicShotSpec,
        mutations: dict[str, Any],
        variant_a_clip_path: Path | str,
        variant_b_clip_path: Path | str,
        fps: int = 24,
        model_identity: str = "muse_video_default",
        character_registry: dict[str, dict[str, Any]] | None = None,
        all_film_character_ids: list[str] | None = None,
        reference_asset_paths: dict[str, str | Path] | None = None,
        audio_delivery_spec: AudioDeliverySpec | None = None,
        variant_a_audio_events: dict[str, Any] | None = None,
        variant_b_audio_events: dict[str, Any] | None = None,
        allow_multi_variable: bool = False,
    ) -> ABExperimentResult:
        """Preserve BOTH A and B prompts/artifacts in ArtifactRegistry, run QA on both, and record delta."""
        variant_b_shot, changed_var, old_val, new_val = self.apply_single_variable_mutation(
            baseline_shot, mutations, allow_multi_variable=allow_multi_variable
        )

        comp_a = compile_cinematic_muse_prompt(
            baseline_shot,
            fps=fps,
            character_registry=character_registry,
            all_film_character_ids=all_film_character_ids,
            reference_asset_paths=reference_asset_paths,
            audio_delivery_spec=audio_delivery_spec,
        )
        comp_b = compile_cinematic_muse_prompt(
            variant_b_shot,
            fps=fps,
            character_registry=character_registry,
            all_film_character_ids=all_film_character_ids,
            reference_asset_paths=reference_asset_paths,
            audio_delivery_spec=audio_delivery_spec,
        )

        # Ingest BOTH artifacts (never overwriting or deleting A!)
        art_a = self.registry.ingest_and_verify_media(
            production_id=production_id,
            artifact_type="video_clip",
            local_path=variant_a_clip_path,
            shot_id=baseline_shot.shot_id,
            generator_provider=baseline_shot.generation_policy.provider,
            model_id=model_identity,
            prompt_hash=comp_a.prompt_sha256,
            expected_duration_frames=baseline_shot.planned_duration_frames,
            fps_num=fps,
        )
        art_b = self.registry.ingest_and_verify_media(
            production_id=production_id,
            artifact_type="video_clip",
            local_path=variant_b_clip_path,
            shot_id=variant_b_shot.shot_id,
            generator_provider=variant_b_shot.generation_policy.provider,
            model_id=model_identity,
            prompt_hash=comp_b.prompt_sha256,
            expected_duration_frames=variant_b_shot.planned_duration_frames,
            fps_num=fps,
        )

        # Evaluate objective QA for A and B
        def _eval_one(spec_i: CinematicShotSpec, clip_i: Path | str, obs_aud: dict[str, Any] | None) -> dict[str, Any]:
            c_qa = evaluate_clip_camera_motion(
                clip_i, expected_movement_id=spec_i.camera_movement.movement_id, shot_id=spec_i.shot_id
            )
            a_qa = evaluate_strict_audio_policy(
                clip_i, shot_id=spec_i.shot_id, observed_audio_events=obs_aud
            )
            statuses = {c_qa.status, a_qa.status}
            ov = "FAIL" if "FAIL" in statuses else ("REVIEW_REQUIRED" if "REVIEW_REQUIRED" in statuses or "UNKNOWN" in statuses else "PASS")
            return {
                "overall_status": ov,
                "camera_status": c_qa.status,
                "strict_audio_status": a_qa.status,
                "camera_jitter": c_qa.measured_metrics.get("jitter_std"),
                "camera_detected_class": c_qa.measured_metrics.get("detected_motion_class"),
                "issues": c_qa.issues + a_qa.issues,
            }

        qa_a = _eval_one(baseline_shot, variant_a_clip_path, variant_a_audio_events)
        qa_b = _eval_one(variant_b_shot, variant_b_clip_path, variant_b_audio_events)

        pv_a = record_compiled_prompt_version(
            self.registry,
            comp_a,
            production_id=production_id,
            model_identity=model_identity,
            generation_params={"variant": "A", "fps": fps, "duration_frames": baseline_shot.planned_duration_frames},
            artifact_id=art_a.artifact_id,
            qa_outcome=qa_a,
        )
        pv_b = record_compiled_prompt_version(
            self.registry,
            comp_b,
            production_id=production_id,
            model_identity=model_identity,
            generation_params={"variant": "B", "fps": fps, "duration_frames": variant_b_shot.planned_duration_frames},
            artifact_id=art_b.artifact_id,
            parent_version_id=pv_a.version_id,
            changed_variable=changed_var,
            qa_outcome=qa_b,
        )

        rank_a = _qa_rank(qa_a["overall_status"])
        rank_b = _qa_rank(qa_b["overall_status"])
        if rank_b > rank_a:
            outcome, winner = "IMPROVED", "B"
        elif rank_b < rank_a:
            outcome, winner = "REGRESSED", "A"
        elif qa_a["overall_status"] == "REVIEW_REQUIRED" and qa_b["overall_status"] == "REVIEW_REQUIRED":
            outcome, winner = "REVIEW_REQUIRED", "REVIEW_REQUIRED"
        else:
            outcome, winner = "NEUTRAL", "A"

        exp_id = f"ab_{baseline_shot.shot_id}_{changed_var}_{hashlib.sha256((pv_a.version_id + pv_b.version_id).encode()).hexdigest()[:8]}"
        res = ABExperimentResult(
            experiment_id=exp_id,
            production_id=production_id,
            shot_id=baseline_shot.shot_id,
            changed_variable=changed_var,
            old_value=old_val,
            new_value=new_val,
            variant_a_version_id=pv_a.version_id,
            variant_b_version_id=pv_b.version_id,
            variant_a_artifact_id=art_a.artifact_id,
            variant_b_artifact_id=art_b.artifact_id,
            variant_a_qa=qa_a,
            variant_b_qa=qa_b,
            outcome=outcome,
            recommended_winner=winner,
            summary=(
                f"A/B test ({changed_var}: {old_val} -> {new_val}): "
                f"A={qa_a['overall_status']} vs B={qa_b['overall_status']} => {outcome} (winner={winner})."
            ),
        )
        self.registry.register_ab_experiment(res.to_dict())
        return res


# ---------------------------------------------------------------------------
# 4. 5-Pillar Provider-Specific Batch Readiness Benchmark
# ---------------------------------------------------------------------------


@dataclass
class BatchReadinessDecision:
    production_id: str
    provider_id: str
    prompt_template_version: str
    execution_mode: str  # OFFLINE_SYNTHETIC | LIVE_PROVIDER
    decision: str  # APPROVED_FOR_BATCH | REVIEW_REQUIRED | BLOCKED_FOR_BATCH
    approved_for_batch: bool
    pillars: dict[str, dict[str, Any]]
    blocking_reasons: list[str] = field(default_factory=list)
    reference_asset_hashes: dict[str, str] = field(default_factory=dict)
    paid_calls_executed: int = 0
    decision_signature: str = ""
    created_at: str = field(default_factory=_utc_now)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def validate_step2a_reference_spec_chains(
    ref_specs: dict[str, Any],
    *,
    contract: ProductionContract | dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Re-export Step 2A Anchor-Locked Multi-Wave dependency chain validator for Preflight & Dept 4 QA."""
    from ..muse_pool import validate_step2a_reference_spec_chains as _validate

    return _validate(ref_specs, contract=contract)


def evaluate_provider_batch_readiness(
    contract: ProductionContract,
    *,
    work_dir: Path | str,
    registry: ArtifactRegistry,
    provider_id: str = "muse_video_default",
    base_dir: Path | str | None = None,
    scene_reference_paths: dict[str, str | Path] | None = None,
    costume_metadata_by_char: dict[str, str] | None = None,
    allow_paid_calls: bool = False,
    live_mode: bool = False,
    require_ascii_filenames: bool = True,
    strict_aspect_ratio_lock: bool = False,
    aspect_ratio_tolerance: float = 0.05,
    strict_cast_separation: bool = False,
    max_cast_similarity: float | None = None,
    same_character_groups: dict[str, str] | None = None,
    reference_specs: dict[str, Any] | None = None,
) -> BatchReadinessDecision:
    """Evaluate all 5 YouMind/Muse pillars before approving a prompt configuration for batch production:

    1. identity_consistency (Character, Costume & Scene Reference Preflight)
    2. speaker_isolation (Single-Speaker & Silent-Listener Lip-Sync Preflight)
    3. camera_movement_reliability (12-Movement Core Provider Benchmark across 74-Movement Registry)
    4. dialogue_quality (Strict Audio Policy: zero BGM/narration/secondary voices/burned-in subtitles)
    5. duration_compliance (Contract frame budget & FPS verification)
    """
    if live_mode and not allow_paid_calls:
        raise PaidProviderCallBlockedError(
            "Live provider batch-readiness benchmark requires explicit user approval (allow_paid_calls=True)."
        )

    out_dir = Path(work_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    profile = get_provider_profile(provider_id)

    # Pillar 1: Identity & Reference Preflight
    ref_rep = run_character_reference_preflight(
        contract,
        registry=registry,
        base_dir=base_dir,
        scene_reference_paths=scene_reference_paths,
        costume_metadata_by_char=costume_metadata_by_char,
        require_ascii_filenames=require_ascii_filenames,
        strict_aspect_ratio_lock=strict_aspect_ratio_lock,
        aspect_ratio_tolerance=aspect_ratio_tolerance,
        check_cast_separation=strict_cast_separation,
        max_cast_similarity=max_cast_similarity,
        same_character_groups=same_character_groups,
    )
    if reference_specs is not None:
        chain_rep = validate_step2a_reference_spec_chains(reference_specs, contract=contract)
        if not chain_rep.get("ok"):
            for iss in chain_rep.get("issues") or []:
                ref_rep.blocking_reasons.append(f"{iss.get('code')}:{iss.get('entity')} -> {iss.get('message')}")
            ref_rep.status = "FAIL"

    # Pillar 2 & 4: Dialogue, Speaker Isolation & Strict Audio Policy Preflight
    ref_paths = {
        cid: _resolve_preflight_asset_path(cspec.reference_asset_path, base_dir)
        for cid, cspec in contract.character_registry.items()
        if cspec.reference_asset_path
    }
    lip_rep = run_dialogue_lipsync_preflight(
        contract,
        work_dir=out_dir / "dialogue_lipsync",
        registry=registry,
        provider_id=provider_id,
        reference_asset_paths=ref_paths,
        allow_paid_calls=allow_paid_calls,
        live_mode=live_mode,
    )

    # Pillar 3: Camera Movement Reliability Benchmark
    cam_suite = CameraBenchmarkSuite(provider_id)
    cam_rep = cam_suite.run_offline_synthetic_benchmarks(out_dir / "camera_benchmark")

    # Pillar 4 summary: Strict Audio Policy across preflight clips
    aud_statuses = [c.strict_audio_status for c in lip_rep.clips]
    if "FAIL" in aud_statuses or not aud_statuses:
        dlg_qual_status = "FAIL"
    elif "REVIEW_REQUIRED" in aud_statuses or "UNKNOWN" in aud_statuses:
        dlg_qual_status = "REVIEW_REQUIRED"
    else:
        dlg_qual_status = "PASS"

    # Pillar 5: Duration Compliance
    delta_f = abs(contract.total_planned_shot_frames - contract.target_duration_frames)
    dur_ok = contract.target_duration_frames > 0 and delta_f <= contract.duration_tolerance_frames
    dur_status = "PASS" if dur_ok else "FAIL"

    pillars = {
        "identity_consistency": {
            "status": ref_rep.status,
            "checked_characters": ref_rep.checked_characters,
            "checked_scenes": ref_rep.checked_scenes,
            "blocking_reasons": ref_rep.blocking_reasons,
            "strict_aspect_ratio_lock": strict_aspect_ratio_lock,
            "require_ascii_filenames": require_ascii_filenames,
            "expected_aspect_ratio": ref_rep.expected_aspect_ratio,
            "warnings": ref_rep.warnings,
        },
        "speaker_isolation": {
            "status": lip_rep.status,
            "clips_evaluated": len(lip_rep.clips),
            "execution_mode": lip_rep.execution_mode,
        },
        "camera_movement_reliability": {
            "status": "FAIL" if cam_rep.failed_cases > 0 else ("PASS" if cam_rep.passed_cases > 0 else "REVIEW_REQUIRED"),
            "total_cases": cam_rep.total_cases,
            "passed_cases": cam_rep.passed_cases,
            "review_cases": cam_rep.review_cases,
            "failed_cases": cam_rep.failed_cases,
            "downgraded_cases": cam_rep.downgraded_cases,
            "provider_verification_status": profile.verification_status,
        },
        "dialogue_quality": {
            "status": dlg_qual_status,
            "strict_audio_policy": {
                "forbid_in_model_bgm": contract.audio_delivery_spec.forbid_in_model_bgm,
                "forbid_in_model_narration": contract.audio_delivery_spec.forbid_in_model_narration,
                "forbid_secondary_voices": contract.audio_delivery_spec.forbid_secondary_voices,
                "forbid_burned_in_subtitles": contract.audio_delivery_spec.forbid_burned_in_subtitles,
            },
        },
        "duration_compliance": {
            "status": dur_status,
            "target_duration_frames": contract.target_duration_frames,
            "total_planned_shot_frames": contract.total_planned_shot_frames,
            "delta_frames": delta_f,
            "tolerance_frames": contract.duration_tolerance_frames,
        },
    }

    blocking: list[str] = []
    for pname, pdata in pillars.items():
        if pdata["status"] == "FAIL":
            blocking.append(f"{pname}:FAIL")
        elif pdata["status"] in {"REVIEW_REQUIRED", "UNKNOWN"}:
            blocking.append(f"{pname}:{pdata['status']}")

    if any(p["status"] == "FAIL" for p in pillars.values()):
        dec = "BLOCKED_FOR_BATCH"
        approved = False
    elif any(p["status"] in {"REVIEW_REQUIRED", "UNKNOWN"} for p in pillars.values()):
        dec = "REVIEW_REQUIRED"
        approved = False
    else:
        dec = "APPROVED_FOR_BATCH"
        approved = True

    sig_payload = json.dumps(
        {
            "production_id": contract.production_id,
            "provider_id": provider_id,
            "prompt_template_version": PROMPT_TEMPLATE_VERSION,
            "decision": dec,
            "pillars": pillars,
            "ref_hashes": ref_rep.reference_asset_hashes,
        },
        sort_keys=True,
    )
    sig = hashlib.sha256(sig_payload.encode("utf-8")).hexdigest()

    return BatchReadinessDecision(
        production_id=contract.production_id,
        provider_id=provider_id,
        prompt_template_version=PROMPT_TEMPLATE_VERSION,
        execution_mode="OFFLINE_SYNTHETIC",
        decision=dec,
        approved_for_batch=approved,
        pillars=pillars,
        blocking_reasons=blocking,
        reference_asset_hashes=ref_rep.reference_asset_hashes,
        paid_calls_executed=0,
        decision_signature=sig,
    )


# ---------------------------------------------------------------------------
# 5. First-Frame Camera-Fit Preflight (P2)
# ---------------------------------------------------------------------------

_CLOSED_BARRIER_RE = re.compile(
    r"\b(?:closed|shut|locked|sealed|bolted|solid|barricaded)\s+"
    r"(?:(?:oak|wooden|glass|heavy|metal|frosted|front|double|mahogany|panel)\s+)*"
    r"(?:door|doorway|window|glass|gate|barrier|partition|wall)\b",
    flags=re.IGNORECASE,
)
_OPENING_CUE_RE = re.compile(
    r"\b(?:open(?:ed)?\s+(?:door|doorway|window|gate|arch|curtain)|ajar|archway|threshold|portal|parted\s+curtains?|through\s+(?:the\s+)?(?:door|window|opening|arch)|open\s+aperture)\b",
    flags=re.IGNORECASE,
)
_FG_OCCLUDER_RE = re.compile(
    r"\b(?:foreground|pillar|column|doorframe|doorway|jamb|shoulder|frame\s+edge|floral|glass|curtain|wall\s+edge|railing|table\s+edge|branch|arch|silhouette|occlud)\b",
    flags=re.IGNORECASE,
)
_DEPTH_PLANES_RE = re.compile(
    r"\b(?:foreground|background|shallow|bokeh|depth|two\s+planes|multi[\s-]plane|behind|in\s+front|near|far|prop|midground)\b",
    flags=re.IGNORECASE,
)
_BLUR_START_RE = re.compile(
    r"\b(?:blur(?:ry|red)?|bokeh|out[\s-]of[\s-]focus|defocus(?:ed)?|soft[\s-]focus|hazy)\b",
    flags=re.IGNORECASE,
)
_INTERIOR_CRAMPED_RE = re.compile(
    r"\b(?:int\.|interior|closet|small\s+room|bathroom|elevator|cubicle|tight\s+bedroom|dining\s+room|office|study|hallway|vestibule)\b",
    flags=re.IGNORECASE,
)
_EXTERIOR_OPEN_RE = re.compile(
    r"\b(?:ext\.|exterior|outdoor|skyline|aerial|rooftop|street|avenue|road|highway|coastline|landscape|estate\s+grounds|courtyard|plaza|cityscape)\b",
    flags=re.IGNORECASE,
)
_VEHICLE_CUE_RE = re.compile(
    r"\b(?:car|vehicle|sedan|suv|truck|motorcycle|bike|limousine|taxi|convertible|road|street|highway|lane|avenue|traffic)\b",
    flags=re.IGNORECASE,
)


@dataclass
class FirstFrameCameraFitResult:
    """Preflight compatibility check between a shot's planned camera movement and its t=0 start frame."""

    shot_id: str
    movement_id: str
    provider_id: str
    status: str  # PASS | REVIEW_REQUIRED | FAIL
    provider_reliability: str
    lipsync_risk: str
    has_dialogue: bool
    duration_frames: int
    duration_within_bounds: bool
    geometric_affordance: str
    camera_fit_notes: list[str] = field(default_factory=list)
    blocking_issues: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    recommended_fallback: str | None = None
    image_metrics: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def evaluate_first_frame_camera_fit(
    shot: CinematicShotSpec,
    *,
    start_frame_path: str | Path | None = None,
    start_frame_prompt: str = "",
    provider_id: str | None = None,
    allow_experimental: bool | None = None,
) -> FirstFrameCameraFitResult:
    """Evaluate whether a planned camera movement physically and safely fits the shot's t=0 start frame.

    Checks:
    1. Provider capability reliability & spoken-dialogue lip-sync safety.
    2. Shot duration bounds against the movement's recommended 24fps frame range.
    3. Geometric affordance compatibility against `start_frame_prompt` (e.g., closed-door barrier
       conflict for `through_opening_push`, foreground occluder for `foreground_reveal`/`parallax_movement`,
       dual depth planes for `rack_focus`, out-of-focus start state for `reveal_from_blur`).
    4. Optional OpenCV start-frame image quality & contrast diagnostics when `start_frame_path` is provided.
    """
    eff_provider = str(provider_id or shot.generation_policy.provider or "muse_video_default").strip()
    eff_allow_exp = (
        bool(shot.generation_policy.allow_experimental)
        if allow_experimental is None
        else bool(allow_experimental)
    )
    spec = get_movement(shot.camera_movement.movement_id)
    profile = get_provider_profile(eff_provider)

    has_dialogue = bool(shot.active_speaker_id or (shot.audio.dialogue_text or "").strip())
    is_offscreen_indirection = bool(
        has_dialogue
        and shot.active_speaker_id
        and shot.active_speaker_id not in shot.visible_characters
    )
    multi_face_visible = len(shot.visible_characters) > 1 and not is_offscreen_indirection
    ks = dict(getattr(shot, "katz_staging", None) or {})
    is_fm18_safe_multi = bool(
        shot.shot_size == "over_the_shoulder"
        or ks.get("over_the_shoulder_occluded")
        or ks.get("katz_depth_staged")
    )
    raw_rel = profile.classify_movement(spec)
    resolved = resolve_movement_for_provider(
        eff_provider,
        spec.movement_id,
        has_dialogue=has_dialogue,
        multi_face_visible=(multi_face_visible and not is_fm18_safe_multi),
        allow_experimental=eff_allow_exp,
    )

    notes: list[str] = []
    blocking: list[str] = []
    warnings: list[str] = []
    rec_fallback: str | None = None

    # A) Provider reliability & dialogue lip-sync safety
    if raw_rel == "UNSUPPORTED":
        blocking.append(
            f"PROVIDER_MOVEMENT_UNSUPPORTED: '{spec.movement_id}' is UNSUPPORTED on '{profile.provider_id}'."
        )
        rec_fallback = resolved.resolved_movement_id
    elif raw_rel == "EXPERIMENTAL" and not eff_allow_exp:
        warnings.append(
            f"PROVIDER_MOVEMENT_EXPERIMENTAL: '{spec.movement_id}' is EXPERIMENTAL on '{profile.provider_id}' "
            f"(recommended safe fallback: '{resolved.resolved_movement_id}')."
        )
        rec_fallback = resolved.resolved_movement_id
    elif raw_rel == "PREFER_EDITING":
        notes.append(
            f"Movement '{spec.movement_id}' is routed to POST_PRODUCTION_EDIT for deterministic editorial continuity."
        )
    else:
        notes.append(f"Provider '{profile.provider_id}' rates '{spec.movement_id}' as {raw_rel}.")

    if has_dialogue and not is_offscreen_indirection and spec.lipsync_risk in {"high", "critical"}:
        blocking.append(
            f"DIALOGUE_LIPSYNC_RISK_TOO_HIGH: '{spec.movement_id}' carries lipsync_risk='{spec.lipsync_risk}' "
            f"during active spoken dialogue; downgrade to '{resolved.resolved_movement_id}'."
        )
        rec_fallback = resolved.resolved_movement_id
    elif (
        has_dialogue
        and multi_face_visible
        and not profile.supports_multi_face_dialogue_motion
        and (spec.motion_intensity in {"moderate", "aggressive"} or spec.lipsync_risk != "low")
        and not (is_fm18_safe_multi and spec.lipsync_risk == "low" and spec.motion_intensity in {"static", "subtle"})
    ):
        blocking.append(
            f"MULTI_FACE_DIALOGUE_MOTION_CONFLICT: '{spec.movement_id}' with {len(shot.visible_characters)} visible "
            f"faces risks lip-sync bleeding on '{profile.provider_id}'; isolate speaker or use '{resolved.resolved_movement_id}'."
        )
        rec_fallback = resolved.resolved_movement_id

    # P5.5 F-C8: Wire audit_fm18_multi_char_safety into First-Frame Camera-Fit preflight
    from .katz_staging import audit_fm18_multi_char_safety

    fm18_check = audit_fm18_multi_char_safety([shot])
    if not fm18_check["ok"]:
        for v in fm18_check["violations"]:
            blocking.append(f"{v['code']}: {v['message']}")
        rec_fallback = rec_fallback or "locked_off_static"

    # B) Duration bounds check
    dur_f = int(shot.camera_movement.duration_frames)
    dur_ok = spec.min_duration_frames <= dur_f <= spec.max_duration_frames
    if not dur_ok:
        warnings.append(
            f"DURATION_OUT_OF_BOUNDS: shot duration {dur_f}f is outside recommended "
            f"[{spec.min_duration_frames}f, {spec.max_duration_frames}f] for '{spec.movement_id}'."
        )
    else:
        notes.append(
            f"Duration {dur_f}f fits within recommended range [{spec.min_duration_frames}f, {spec.max_duration_frames}f]."
        )

    # C) Geometric affordance & start-frame prompt compatibility
    prompt_txt = str(start_frame_prompt or "").strip()
    if prompt_txt:
        pre_issues = lint_storyboard_start_frame_prompt(prompt_txt, shot_id=shot.shot_id)
        for pi in pre_issues:
            blocking.append(pi)

        mid = spec.movement_id
        if mid == "through_opening_push":
            m_bar = _CLOSED_BARRIER_RE.search(prompt_txt)
            if m_bar:
                blocking.append(
                    f"GEOMETRIC_BARRIER_CONFLICT: 'through_opening_push' requires an unobstructed OPEN doorway/window, "
                    f"but start_frame_prompt depicts a closed barrier ('{m_bar.group(0)}')."
                )
                rec_fallback = rec_fallback or spec.fallback_movement_id
            elif not _OPENING_CUE_RE.search(prompt_txt):
                warnings.append(
                    "GEOMETRIC_AFFORDANCE_MISSING_OPENING: start_frame_prompt does not explicitly describe an open "
                    "doorway, archway, or open window for 'through_opening_push'."
                )
            else:
                notes.append("Start-frame prompt confirms an unobstructed open aperture for through-opening glide.")
        elif mid in {"foreground_reveal", "parallax_movement", "jib_reveal", "over_the_shoulder_tracking", "foreground_occlusion_transition", "object_wipe"}:
            if not _FG_OCCLUDER_RE.search(prompt_txt):
                warnings.append(
                    f"GEOMETRIC_AFFORDANCE_MISSING_FOREGROUND_OCCLUDER: '{mid}' benefits from a foreground "
                    "pillar, doorway jamb, shoulder, or prop edge in the start frame."
                )
            else:
                notes.append("Start-frame prompt includes foreground framing/occluder cues for real depth parallax.")
        elif mid in {"rack_focus", "depth_reveal"}:
            if not _DEPTH_PLANES_RE.search(prompt_txt):
                warnings.append(
                    f"GEOMETRIC_AFFORDANCE_MISSING_DEPTH_PLANES: '{mid}' needs distinct foreground and background "
                    "depth planes described in the start frame."
                )
            else:
                notes.append("Start-frame prompt describes separated depth planes suitable for optical focus pull.")
        elif mid == "reveal_from_blur":
            if not _BLUR_START_RE.search(prompt_txt):
                warnings.append(
                    "GEOMETRIC_AFFORDANCE_MISSING_BLUR_START_STATE: 'reveal_from_blur' expects an out-of-focus / "
                    "soft-bokeh opening state in the start frame."
                )
            else:
                notes.append("Start-frame prompt specifies soft bokeh / out-of-focus opening state.")
        elif mid in {"drone_push_in", "drone_pull_back", "drone_fly_over", "fpv_drone_swoop", "hyperlapse"}:
            if _INTERIOR_CRAMPED_RE.search(prompt_txt) and not _EXTERIOR_OPEN_RE.search(prompt_txt):
                blocking.append(
                    f"GEOMETRIC_INTERIOR_AERIAL_CONFLICT: '{mid}' requires open exterior airspace, but "
                    "start_frame_prompt describes an enclosed interior room."
                )
                rec_fallback = rec_fallback or ("dolly_out" if mid == "drone_pull_back" else "locked_off_static")
        elif mid == "vehicle_tracking":
            if not _VEHICLE_CUE_RE.search(prompt_txt):
                warnings.append(
                    "GEOMETRIC_AFFORDANCE_MISSING_VEHICLE_CONTEXT: 'vehicle_tracking' expects a vehicle/roadway "
                    "context in the start frame."
                )

    # D) Optional OpenCV start-frame image metrics
    img_metrics: dict[str, Any] = {}
    if start_frame_path is not None and str(start_frame_path).strip():
        p = Path(start_frame_path)
        img = _read_image_unicode(p)
        if img is None:
            blocking.append(f"START_FRAME_IMAGE_UNREADABLE: unable to decode '{p}'.")
        else:
            h, w = img.shape[:2]
            gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
            lap_var = float(cv2.Laplacian(gray, cv2.CV_64F).var())
            mean_luma = float(np.mean(gray))
            std_luma = float(np.std(gray))
            bw = max(1, int(round(w * 0.15)))
            bh = max(1, int(round(h * 0.15)))
            border_mask = np.ones((h, w), dtype=bool)
            border_mask[bh : max(bh + 1, h - bh), bw : max(bw + 1, w - bw)] = False
            border_contrast = float(np.std(gray[border_mask])) if np.any(border_mask) else std_luma
            aspect_ratio = round(w / h, 4) if h > 0 else 0.0

            img_metrics = {
                "path": str(p),
                "width": int(w),
                "height": int(h),
                "aspect_ratio": aspect_ratio,
                "sharpness_laplacian": round(lap_var, 2),
                "brightness_mean": round(mean_luma, 2),
                "brightness_std": round(std_luma, 2),
                "border_contrast": round(border_contrast, 2),
            }
            notes.append(
                f"Start-frame image {w}x{h} (AR {aspect_ratio:.2f}), sharpness={lap_var:.1f}, "
                f"luma={mean_luma:.1f}, border_contrast={border_contrast:.1f}."
            )

            if w < 320 or h < 180:
                blocking.append(f"START_FRAME_RESOLUTION_TOO_LOW: {w}x{h} (min 320x180).")
            if std_luma < 5.0:
                blocking.append(f"START_FRAME_FLAT_OR_BLANK: brightness_std={std_luma:.2f} < 5.0.")
            if mean_luma < 12.0 or mean_luma > 245.0:
                warnings.append(f"START_FRAME_EXTREME_EXPOSURE: brightness_mean={mean_luma:.1f} risks motion smear.")

            if spec.movement_id == "reveal_from_blur":
                if lap_var < 120.0:
                    notes.append("Soft opening sharpness fits 'reveal_from_blur' bokeh start state.")
                else:
                    warnings.append(
                        f"REVEAL_FROM_BLUR_START_ALREADY_SHARP: sharpness={lap_var:.1f} is crisp; soften start frame for true blur-to-sharp pull."
                    )
            elif lap_var < 12.0:
                warnings.append(
                    f"START_FRAME_BLURRY_FOR_CAMERA_MOTION: sharpness_laplacian={lap_var:.2f} < 12.0."
                )

            if spec.movement_id in {"foreground_reveal", "parallax_movement", "through_opening_push"} and border_contrast < 8.0:
                warnings.append(
                    f"LOW_BORDER_CONTRAST_FOR_PARALLAX: border_contrast={border_contrast:.1f} < 8.0; add foreground framing contrast."
                )

    if blocking:
        status = "FAIL"
    elif warnings:
        status = "REVIEW_REQUIRED"
    else:
        status = "PASS"

    return FirstFrameCameraFitResult(
        shot_id=shot.shot_id,
        movement_id=spec.movement_id,
        provider_id=profile.provider_id,
        status=status,
        provider_reliability=raw_rel,
        lipsync_risk=spec.lipsync_risk,
        has_dialogue=has_dialogue,
        duration_frames=dur_f,
        duration_within_bounds=dur_ok,
        geometric_affordance=spec.geometric_affordance,
        camera_fit_notes=notes,
        blocking_issues=blocking,
        warnings=warnings,
        recommended_fallback=rec_fallback,
        image_metrics=img_metrics,
    )
