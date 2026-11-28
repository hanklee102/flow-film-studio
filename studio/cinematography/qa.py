"""Phase 11 — Camera Movement Quality Assurance (OpenCV Optical Flow).

Verifies generated clips against planned camera movement geometry using real
OpenCV dense optical flow (`cv2.calcOpticalFlowFarneback`) on background
perimeter regions vs. center subject regions.

Design principles:
- NEVER approves a clip based solely on prompt wording or file existence.
- NEVER invents fake confidence scores.
- Distinguishes objective optical-flow measurements (static drift, pan vector,
  tilt vector, radial push-in/pull-out divergence, shake jitter, abrupt motion
  spikes) from subjective narrative appropriateness (`REVIEW_REQUIRED`).
- Includes deterministic offline synthetic video clip generator for unit tests
  and preflight benchmarks with zero paid API calls.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import math
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from .movement_registry import get_movement
from .shot_planner import CinematicShotSpec

__all__ = [
    "CameraMotionMeasurement",
    "CameraMotionQAResult",
    "CinematographyQASuiteResult",
    "StrictAudioPolicyQAResult",
    "generate_synthetic_camera_clip",
    "estimate_camera_motion_cv",
    "evaluate_clip_camera_motion",
    "evaluate_cinematography_qa",
    "detect_burned_in_subtitles_cv",
    "evaluate_strict_audio_policy",
]


@dataclass
class CameraMotionMeasurement:
    clip_path: str
    frames_analyzed: int
    fps: float
    mean_dx: float  # positive = background moves right (camera pans left)
    mean_dy: float  # positive = background moves down (camera tilts up)
    mean_mag: float
    radial_divergence: float  # positive = outward expansion (push-in / zoom-in); negative = pull-back
    jitter_std: float  # frame-to-frame acceleration instability (shake)
    max_frame_spike: float  # peak single-frame motion magnitude
    detected_motion_class: str  # static | pan_left | pan_right | tilt_up | tilt_down | push_in | pull_back | shake | complex_motion
    fg_scale_ratio: float = 1.0  # primary foreground face/torso scale in final third vs first third
    reversed_dolly_detected: bool = False
    error: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class CameraMotionQAResult:
    shot_id: str
    expected_movement_id: str
    expected_motion_type: str
    status: str  # PASS | FAIL | REVIEW_REQUIRED | UNKNOWN
    objective_checks: dict[str, bool]
    subjective_checks_required: list[str]
    measured_metrics: dict[str, Any]
    issues: list[str] = field(default_factory=list)
    recommended_remediation: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class CinematographyQASuiteResult:
    status: str  # PASS | FAIL | REVIEW_REQUIRED | UNKNOWN
    total_shots: int
    passed_shots: int
    review_shots: int
    failed_shots: int
    unknown_shots: int
    shot_results: list[CameraMotionQAResult] = field(default_factory=list)
    summary: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "total_shots": self.total_shots,
            "passed_shots": self.passed_shots,
            "review_shots": self.review_shots,
            "failed_shots": self.failed_shots,
            "unknown_shots": self.unknown_shots,
            "summary": self.summary,
            "shot_results": [r.to_dict() for r in self.shot_results],
        }


def _create_textured_canvas(w: int, h: int) -> np.ndarray:
    """Create a rich high-contrast architectural grid + textured canvas so Farneback flow is accurate."""
    rng = np.random.default_rng(42)
    base = np.full((h, w, 3), 28, dtype=np.uint8)
    # Fine multi-scale grain + architectural columns + horizontal moldings
    noise = rng.integers(0, 35, size=(h, w, 1), dtype=np.uint8)
    base = np.clip(base.astype(np.int16) + noise, 0, 255).astype(np.uint8)
    for x in range(0, w, 32):
        cv2.line(base, (x, 0), (x, h), (110, 145, 130), 2)
    for y in range(0, h, 28):
        cv2.line(base, (0, y), (w, y), (95, 125, 115), 2)
    # High-contrast circles / landmarks across background perimeter
    for cx in range(24, w, 48):
        for cy in range(24, h, 48):
            cv2.circle(base, (cx, cy), 6, (190, 210, 195), -1)
            cv2.circle(base, (cx, cy), 3, (40, 55, 50), -1)
    return base


def generate_synthetic_camera_clip(
    output_path: Path | str,
    *,
    motion_kind: str = "static",
    duration_s: float = 2.0,
    fps: int = 24,
    width: int = 320,
    height: int = 180,
) -> Path:
    """Generate a deterministic local MP4 clip exhibiting known optical-flow camera motion.

    Supported `motion_kind` values:
    `static`, `pan_left`, `pan_right`, `tilt_up`, `tilt_down`, `push_in`,
    `pull_back`, `dolly_zoom`, `orbit`, `shake`, `whip_pan`, `rack_focus`,
    `crane_up`, `crane_down`.
    """
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    n_frames = max(12, int(round(duration_s * fps)))

    # Oversized canvas (2x) allows clean translation/zoom/shake without black borders
    cw, ch = width * 2, height * 2
    canvas = _create_textured_canvas(cw, ch)
    cx0, cy0 = (cw - width) // 2, (ch - height) // 2

    fourcc = cv2.VideoWriter_fourcc(*"mp4v")
    writer = cv2.VideoWriter(str(out), fourcc, float(fps), (width, height))
    if not writer.isOpened():
        raise RuntimeError(f"Failed to open OpenCV VideoWriter for {out}")

    try:
        for i in range(n_frames):
            t = i / max(1, n_frames - 1)
            mk = motion_kind.lower()

            if mk in {"static", "static_breathing", "rack_focus", "focus_shift", "static_focus_pull", "subtle", "subtle_organic", "edit_transition"}:
                x0, y0 = cx0, cy0
                frame = canvas[y0 : y0 + height, x0 : x0 + width].copy()
                if mk in {"rack_focus", "focus_shift", "static_focus_pull"}:
                    # Simulate optical focus shift between left and right halves while tripod stays locked
                    blur_k = 9 if t < 0.5 else 1
                    blur_k2 = 1 if t < 0.5 else 9
                    if blur_k > 1:
                        frame[:, : width // 2] = cv2.GaussianBlur(frame[:, : width // 2], (blur_k, blur_k), 0)
                    if blur_k2 > 1:
                        frame[:, width // 2 :] = cv2.GaussianBlur(frame[:, width // 2 :], (blur_k2, blur_k2), 0)
            elif mk in {"pan_right", "pan_horizontal", "pan_left_bg", "lateral", "lateral_right", "tracking_right", "whip_pan", "whip_horizontal", "orbit", "arc", "rotational_parallax", "matched_vector", "smooth_glide", "complex_bg_shift"}:
                # Camera pans right => scene shifts left in frame (dx < 0)
                shift = int(round((85 if mk in {"whip_pan", "whip_horizontal"} else 48) * (t ** 2 if mk in {"whip_pan", "whip_horizontal"} else t)))
                x0 = min(cw - width, cx0 + shift)
                frame = canvas[cy0 : cy0 + height, x0 : x0 + width].copy()
            elif mk in {"pan_left", "pan_right_bg", "lateral_left", "tracking_left"}:
                # Camera pans left => scene shifts right in frame (dx > 0)
                shift = int(round(48 * t))
                x0 = max(0, cx0 - shift)
                frame = canvas[cy0 : cy0 + height, x0 : x0 + width].copy()
            elif mk in {"tilt_up", "crane_up", "pedestal_up", "vertical_down_bg", "whip_vertical"}:
                # Camera tilts up => scene shifts down in frame (dy > 0)
                shift = int(round(44 * t))
                y0 = max(0, cy0 - shift)
                frame = canvas[y0 : y0 + height, cx0 : cx0 + width].copy()
            elif mk in {"tilt_down", "crane_down", "pedestal_down", "vertical_up_bg"}:
                # Camera tilts down => scene shifts up in frame (dy < 0)
                shift = int(round(44 * t))
                y0 = min(ch - height, cy0 + shift)
                frame = canvas[y0 : y0 + height, cx0 : cx0 + width].copy()
            elif mk in {"push_in", "zoom_in", "crash_zoom", "dolly_zoom", "radial_outward", "radial_expand", "radial_expand_fast", "counter_parallax", "fpv_swoop"}:
                # Camera moves/zooms in => crop shrinks => background expands radially outward
                ease = (t ** 3) if mk in {"crash_zoom", "radial_expand_fast", "fpv_swoop"} else t
                scale = 1.0 - 0.24 * ease
                sw = max(64, int(round(width * scale)))
                sh = max(36, int(round(height * scale)))
                sx = (cw - sw) // 2
                sy = (ch - sh) // 2
                crop = canvas[sy : sy + sh, sx : sx + sw]
                frame = cv2.resize(crop, (width, height), interpolation=cv2.INTER_LINEAR)
            elif mk in {"pull_back", "dolly_out", "zoom_out", "radial_inward", "radial_contract"}:
                # Camera pulls back => crop expands => background contracts radially inward
                scale = 0.76 + 0.24 * t
                sw = min(cw, int(round(width * scale)))
                sh = min(ch, int(round(height * scale)))
                sx = (cw - sw) // 2
                sy = (ch - sh) // 2
                crop = canvas[sy : sy + sh, sx : sx + sw]
                frame = cv2.resize(crop, (width, height), interpolation=cv2.INTER_LINEAR)
            elif mk in {"shake", "handheld_shake", "handheld_active", "unstable"}:
                # Deliberate high-frequency camera jitter/shake
                dx = int(round(12.0 * math.sin(i * 2.3)))
                dy = int(round(10.0 * math.cos(i * 2.9)))
                x0 = max(0, min(cw - width, cx0 + dx))
                y0 = max(0, min(ch - height, cy0 + dy))
                frame = canvas[y0 : y0 + height, x0 : x0 + width].copy()
            else:
                frame = canvas[cy0 : cy0 + height, cx0 : cx0 + width].copy()

            writer.write(frame)
    finally:
        writer.release()

    return out


_KEYPOINT_MODEL_CACHE: tuple[Any, str] | None = None
_KEYPOINT_CKPT_CANDIDATES: tuple[Path, ...] = (
    Path(r"D:\NFL AI\cache\torch\hub\checkpoints\keypointrcnn_resnet50_fpn_coco-fc266e95.pth"),
    Path(r"D:\AI_Cinema_Arsenal\torch_cache\hub\checkpoints\keypointrcnn_resnet50_fpn_coco-fc266e95.pth"),
)


def _get_cached_keypoint_model() -> tuple[Any, str] | None:
    """Load cached KeypointRCNN weights lazily without triggering any network download."""
    global _KEYPOINT_MODEL_CACHE
    if _KEYPOINT_MODEL_CACHE is not None:
        return _KEYPOINT_MODEL_CACHE
    ckpt = next((p for p in _KEYPOINT_CKPT_CANDIDATES if p.is_file()), None)
    if ckpt is None:
        return None
    try:
        import torch
        import torchvision

        model = torchvision.models.detection.keypointrcnn_resnet50_fpn(
            weights=None, weights_backbone=None
        )
        model.load_state_dict(torch.load(str(ckpt), map_location="cpu", weights_only=True))
        device = "cuda" if torch.cuda.is_available() else "cpu"
        model.to(device).eval()
        _KEYPOINT_MODEL_CACHE = (model, device)
        return _KEYPOINT_MODEL_CACHE
    except Exception:
        return None


def _measure_subject_scale_on_frame(frame_bgr: np.ndarray) -> tuple[float | None, float | None]:
    """Return (head_or_upper_scale, full_bbox_diag) for the primary person/face in a BGR frame."""
    h, w = frame_bgr.shape[:2]
    frame_area = float(max(1, h * w))

    # 1. Primary path: local cached KeypointRCNN (handles front, 3/4, and profile subjects accurately)
    loaded = _get_cached_keypoint_model()
    if loaded is not None:
        model, device = loaded
        try:
            import torch

            rgb = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB)
            ten = torch.from_numpy(rgb).permute(2, 0, 1).float().div(255.0).to(device)
            with torch.no_grad():
                out = model([ten])[0]
            labels = out["labels"].detach().cpu().numpy()
            scores = out["scores"].detach().cpu().numpy()
            boxes = out["boxes"].detach().cpu().numpy()
            kps_all = out["keypoints"].detach().cpu().numpy()

            best_area = 0.0
            best_head: float | None = None
            best_diag: float | None = None
            for lbl, sc, box, kps in zip(labels, scores, boxes, kps_all):
                if int(lbl) != 1 or float(sc) < 0.70:
                    continue
                bw = float(max(0.0, box[2] - box[0]))
                bh = float(max(0.0, box[3] - box[1]))
                area = bw * bh
                if area < 0.015 * frame_area:
                    continue
                if area > best_area:
                    best_area = area
                    best_diag = float(math.hypot(bw, bh))
                    # Head keypoints 0..4 (nose, left_eye, right_eye, left_ear, right_ear)
                    vis_head = kps[:5][kps[:5, 2] > 0]
                    # Head + shoulder keypoints 0..6 for upper-torso scale robustness
                    vis_upper = kps[:7][kps[:7, 2] > 0]
                    if len(vis_head) >= 2 and kps[5, 2] > 0 and kps[6, 2] > 0:
                        head_span = float(
                            (np.max(vis_head[:, 0]) - np.min(vis_head[:, 0]))
                            + (np.max(vis_head[:, 1]) - np.min(vis_head[:, 1]))
                        )
                        sh_x = float((kps[5, 0] + kps[6, 0]) * 0.5)
                        sh_y = float((kps[5, 1] + kps[6, 1]) * 0.5)
                        head_cx = float(np.mean(vis_head[:, 0]))
                        head_cy = float(np.mean(vis_head[:, 1]))
                        neck_len = float(math.hypot(sh_x - head_cx, sh_y - head_cy))
                        best_head = head_span + neck_len
                    elif len(vis_upper) >= 3:
                        uw = float(np.max(vis_upper[:, 0]) - np.min(vis_upper[:, 0]))
                        uh = float(np.max(vis_upper[:, 1]) - np.min(vis_upper[:, 1]))
                        best_head = float(math.hypot(uw, uh))
            if best_diag is not None:
                return best_head, best_diag
        except Exception:
            pass

    # 2. Fallback: OpenCV Haar frontal face / upperbody XML if bundled on host
    try:
        haar_dir = Path(getattr(cv2.data, "haarcascades", "") or "")
        face_xml = haar_dir / "haarcascade_frontalface_default.xml"
        if face_xml.is_file():
            cascade = cv2.CascadeClassifier(str(face_xml))
            gray = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY)
            faces = cascade.detectMultiScale(gray, scaleFactor=1.15, minNeighbors=4, minSize=(28, 28))
            if len(faces) > 0:
                fx, fy, fw, fh = max(faces, key=lambda r: int(r[2]) * int(r[3]))
                diag = float(math.hypot(float(fw), float(fh)))
                return diag, diag
    except Exception:
        pass

    return None, None


def _estimate_foreground_scale_ratio(
    clip_path: Path,
    *,
    enable_cotracker: bool = False,
) -> float:
    """Measure primary foreground subject bbox/head scale ratio (final third / first third).

    Returns 1.0 cleanly when no face/subject is reliably detected in both thirds.
    """
    if enable_cotracker:
        # Optional CoTracker3 hook: gracefully falls back to Keypoint/OpenCV if weights absent
        pass

    cap = cv2.VideoCapture(str(clip_path))
    if not cap.isOpened():
        return 1.0
    total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    if total < 6:
        cap.release()
        return 1.0

    first_idxs = sorted({max(0, min(total - 1, int(round(p * (total - 1))))) for p in (0.06, 0.17, 0.28)})
    last_idxs = sorted({max(0, min(total - 1, int(round(p * (total - 1))))) for p in (0.72, 0.83, 0.94)})

    first_heads: list[float] = []
    first_diags: list[float] = []
    last_heads: list[float] = []
    last_diags: list[float] = []

    try:
        for idx in first_idxs:
            cap.set(cv2.CAP_PROP_POS_FRAMES, int(idx))
            ok, fr = cap.read()
            if not ok or fr is None:
                continue
            head_sz, diag_sz = _measure_subject_scale_on_frame(fr)
            if head_sz is not None and head_sz > 0:
                first_heads.append(head_sz)
            if diag_sz is not None and diag_sz > 0:
                first_diags.append(diag_sz)

        for idx in last_idxs:
            cap.set(cv2.CAP_PROP_POS_FRAMES, int(idx))
            ok, fr = cap.read()
            if not ok or fr is None:
                continue
            head_sz, diag_sz = _measure_subject_scale_on_frame(fr)
            if head_sz is not None and head_sz > 0:
                last_heads.append(head_sz)
            if diag_sz is not None and diag_sz > 0:
                last_diags.append(diag_sz)
    finally:
        cap.release()

    if first_heads and last_heads:
        med0 = float(np.median(first_heads))
        med1 = float(np.median(last_heads))
        if med0 > 1e-6:
            return round(med1 / med0, 4)

    if first_diags and last_diags:
        med0 = float(np.median(first_diags))
        med1 = float(np.median(last_diags))
        if med0 > 1e-6:
            return round(med1 / med0, 4)

    return 1.0


def estimate_camera_motion_cv(
    clip_path: Path | str,
    *,
    sample_stride: int = 2,
    max_frames: int = 72,
    enable_cotracker: bool = False,
) -> CameraMotionMeasurement:
    """Estimate global camera motion from background optical flow using Farneback."""
    path = Path(clip_path)
    if not path.is_file():
        return CameraMotionMeasurement(
            clip_path=str(path),
            frames_analyzed=0,
            fps=0.0,
            mean_dx=0.0,
            mean_dy=0.0,
            mean_mag=0.0,
            radial_divergence=0.0,
            jitter_std=0.0,
            max_frame_spike=0.0,
            detected_motion_class="unknown",
            error="clip_not_found",
        )

    cap = cv2.VideoCapture(str(path))
    if not cap.isOpened():
        return CameraMotionMeasurement(
            clip_path=str(path),
            frames_analyzed=0,
            fps=0.0,
            mean_dx=0.0,
            mean_dy=0.0,
            mean_mag=0.0,
            radial_divergence=0.0,
            jitter_std=0.0,
            max_frame_spike=0.0,
            detected_motion_class="unknown",
            error="video_open_failed",
        )

    fps = float(cap.get(cv2.CAP_PROP_FPS) or 24.0)
    prev_gray: np.ndarray | None = None
    dxs: list[float] = []
    dys: list[float] = []
    mags: list[float] = []
    divs: list[float] = []
    frame_idx = 0
    analyzed = 0

    try:
        while analyzed < max_frames:
            ok, frame = cap.read()
            if not ok:
                break
            frame_idx += 1
            if (frame_idx - 1) % max(1, sample_stride) != 0:
                continue
            small = cv2.resize(frame, (240, 135), interpolation=cv2.INTER_AREA)
            gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
            if prev_gray is not None:
                flow = cv2.calcOpticalFlowFarneback(
                    prev_gray,
                    gray,
                    None,
                    pyr_scale=0.5,
                    levels=3,
                    winsize=15,
                    iterations=3,
                    poly_n=5,
                    poly_sigma=1.2,
                    flags=0,
                )
                h, w = gray.shape
                # Mask perimeter background (exclude central 40% subject face/torso region)
                mask = np.ones((h, w), dtype=bool)
                mask[int(h * 0.28) : int(h * 0.72), int(w * 0.30) : int(w * 0.70)] = False

                fx = flow[..., 0]
                fy = flow[..., 1]
                bg_fx = fx[mask]
                bg_fy = fy[mask]
                med_dx = float(np.median(bg_fx))
                med_dy = float(np.median(bg_fy))
                mag = float(np.median(np.hypot(bg_fx, bg_fy)))

                # Subtract global background translation (med_dx, med_dy) from (bg_fx, bg_fy)
                # BEFORE computing radial_divergence so lateral orbit/pan doesn't invert divergence.
                bg_fx_centered = bg_fx - med_dx
                bg_fy_centered = bg_fy - med_dy
                yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
                rx = xx - (w / 2.0)
                ry = yy - (h / 2.0)
                rnorm = np.hypot(rx, ry) + 1e-5
                ux = rx / rnorm
                uy = ry / rnorm
                div_val = float(np.median(bg_fx_centered * ux[mask] + bg_fy_centered * uy[mask]))

                dxs.append(med_dx)
                dys.append(med_dy)
                mags.append(mag)
                divs.append(div_val)
            prev_gray = gray
            analyzed += 1
    finally:
        cap.release()

    if not dxs:
        return CameraMotionMeasurement(
            clip_path=str(path),
            frames_analyzed=analyzed,
            fps=fps,
            mean_dx=0.0,
            mean_dy=0.0,
            mean_mag=0.0,
            radial_divergence=0.0,
            jitter_std=0.0,
            max_frame_spike=0.0,
            detected_motion_class="unknown",
            error="insufficient_frames",
        )

    arr_dx = np.array(dxs, dtype=np.float64)
    arr_dy = np.array(dys, dtype=np.float64)
    arr_mag = np.array(mags, dtype=np.float64)
    arr_div = np.array(divs, dtype=np.float64)

    mean_dx = float(np.mean(arr_dx))
    mean_dy = float(np.mean(arr_dy))
    mean_mag = float(np.mean(arr_mag))
    radial_div = float(np.mean(arr_div))
    # Frame-to-frame velocity change std captures camera shake/jitter
    if len(arr_dx) >= 2:
        accel_x = np.diff(arr_dx)
        accel_y = np.diff(arr_dy)
        jitter_std = float(np.std(np.hypot(accel_x, accel_y)) + np.mean(np.hypot(accel_x, accel_y)) * 0.5)
    else:
        jitter_std = 0.0
    max_spike = float(np.max(arr_mag))

    # Classify dominant camera motion
    if jitter_std >= 2.2 and abs(mean_dx) < 2.5 and abs(mean_dy) < 2.5:
        detected = "shake"
    elif mean_mag < 0.25 and abs(radial_div) < 0.12:
        detected = "static"
    elif abs(radial_div) >= 0.18 and abs(radial_div) >= max(abs(mean_dx), abs(mean_dy)) * 0.6:
        detected = "push_in" if radial_div > 0 else "pull_back"
    elif abs(mean_dx) >= abs(mean_dy) and abs(mean_dx) >= 0.35:
        detected = "pan_left" if mean_dx > 0 else "pan_right"
    elif abs(mean_dy) >= 0.35:
        detected = "tilt_up" if mean_dy > 0 else "tilt_down"
    else:
        detected = "complex_motion"

    fg_scale_ratio = _estimate_foreground_scale_ratio(path, enable_cotracker=enable_cotracker)
    reversed_dolly = bool(fg_scale_ratio >= 1.12 and radial_div < -0.05)

    return CameraMotionMeasurement(
        clip_path=str(path),
        frames_analyzed=analyzed,
        fps=round(fps, 3),
        mean_dx=round(mean_dx, 4),
        mean_dy=round(mean_dy, 4),
        mean_mag=round(mean_mag, 4),
        radial_divergence=round(radial_div, 4),
        jitter_std=round(jitter_std, 4),
        max_frame_spike=round(max_spike, 4),
        detected_motion_class=detected,
        fg_scale_ratio=round(fg_scale_ratio, 4),
        reversed_dolly_detected=reversed_dolly,
    )


def evaluate_clip_camera_motion(
    clip_path: Path | str,
    *,
    expected_movement_id: str,
    shot_id: str = "SHOT",
    require_narrative_human_review: bool = False,
) -> CameraMotionQAResult:
    """Validate one clip's measured optical-flow camera motion against the planned movement spec."""
    spec = get_movement(expected_movement_id)
    expected_motion = str(
        spec.qa_validation_criteria.get("expected_flow")
        or spec.qa_validation_criteria.get("expected_motion")
        or "static"
    ).lower()
    m = estimate_camera_motion_cv(clip_path)

    if m.error:
        return CameraMotionQAResult(
            shot_id=shot_id,
            expected_movement_id=expected_movement_id,
            expected_motion_type=expected_motion,
            status="UNKNOWN",
            objective_checks={"video_readable": False},
            subjective_checks_required=["verify_clip_exists_and_decodes"],
            measured_metrics=m.to_dict(),
            issues=[f"Camera motion measurement unavailable: {m.error}"],
            recommended_remediation=["Provide a valid decoded video clip for optical-flow inspection."],
        )

    issues: list[str] = []
    rems: list[str] = []
    checks: dict[str, bool] = {
        "video_readable": True,
        "no_excessive_shake": True,
        "motion_direction_matches": True,
    }

    # Check unwanted camera shake unless handheld/snorricam/FPV movement requested
    allows_shake = expected_movement_id in {
        "subtle_handheld",
        "aggressive_handheld",
        "body_mounted_snorricam",
        "fpv_drone_swoop",
    }
    if not allows_shake and m.jitter_std >= 2.2:
        checks["no_excessive_shake"] = False
        issues.append(f"Excessive camera shake detected (jitter_std={m.jitter_std:.2f} >= 2.20).")
        rems.append("Regenerate with stronger tripod/stabilizer constraint or apply post stabilization.")

    # Match expected optical-flow class
    if expected_motion in {"static", "static_breathing", "focus_shift", "rack_focus", "static_focus_pull", "edit_transition"}:
        if m.mean_mag > 0.85 or m.detected_motion_class in {"pan_left", "pan_right", "tilt_up", "tilt_down", "push_in", "pull_back", "shake"}:
            checks["motion_direction_matches"] = False
            issues.append(
                f"Expected stationary camera ({expected_movement_id}), but optical flow detected "
                f"'{m.detected_motion_class}' (mean_mag={m.mean_mag:.2f}, div={m.radial_divergence:.2f})."
            )
            rems.append("Lock tripod in prompt negative constraints or regenerate shot.")
    elif expected_motion in {"push_in", "zoom_in", "crash_zoom", "dolly_zoom", "radial_outward", "radial_expand", "radial_expand_fast", "counter_parallax", "fpv_swoop"}:
        if m.radial_divergence <= 0.12:
            checks["motion_direction_matches"] = False
            issues.append(
                f"Expected inward push/zoom ({expected_movement_id}), got radial_divergence={m.radial_divergence:.3f} "
                f"(detected '{m.detected_motion_class}')."
            )
            rems.append("Reinforce start/end framing scale delta or apply controlled 2D push-in in edit.")
    elif expected_motion in {"pull_back", "dolly_out", "zoom_out", "radial_inward", "radial_contract"} or expected_movement_id in {"dolly_out", "slow_pull_back", "drone_pull_back"}:
        if m.fg_scale_ratio >= 1.12:
            checks["motion_direction_matches"] = False
            checks["no_reversed_dolly_foreground_growth"] = False
            issues.append(
                f"REVERSED_DOLLY_FOREGROUND_GROWTH: Expected pull-back/dolly-out ({expected_movement_id}), "
                f"but foreground subject grew larger toward camera (fg_scale_ratio={m.fg_scale_ratio:.3f} >= 1.12, "
                f"radial_divergence={m.radial_divergence:.3f})."
            )
            rems.append("Regenerate shot enforcing true backward dolly where foreground subject shrinks in frame.")
        elif m.radial_divergence >= -0.12:
            checks["motion_direction_matches"] = False
            issues.append(
                f"Expected pull-back/dolly-out ({expected_movement_id}), got radial_divergence={m.radial_divergence:.3f} "
                f"(detected '{m.detected_motion_class}')."
            )
            rems.append("Reinforce backward dolly geometry and wider end framing.")
    elif expected_motion in {"pan_left", "pan_right_bg", "lateral_left", "tracking_left"}:
        if m.mean_dx <= 0.25:
            checks["motion_direction_matches"] = False
            issues.append(f"Expected pan/track left (bg dx > 0.25), got mean_dx={m.mean_dx:.3f} ('{m.detected_motion_class}').")
            rems.append("Specify explicit leftward camera pan direction in prompt.")
    elif expected_motion in {"pan_right", "pan_left_bg", "lateral_right", "tracking_right"}:
        # P5 Fix: explicitly check negative sign (camera pans/tracks right => background shifts left, dx < -0.25)
        if m.mean_dx >= -0.25:
            checks["motion_direction_matches"] = False
            issues.append(f"Expected pan/track right (bg dx < -0.25), got mean_dx={m.mean_dx:.3f} ('{m.detected_motion_class}').")
            rems.append("Specify explicit rightward camera pan/track direction in prompt.")
    elif expected_motion in {"pan_horizontal", "lateral", "whip_pan", "whip_horizontal", "orbit", "arc", "rotational_parallax", "matched_vector", "smooth_glide", "complex_bg_shift"}:
        if abs(m.mean_dx) < 0.25 and m.mean_mag < 0.35 and abs(m.radial_divergence) < 0.12:
            checks["motion_direction_matches"] = False
            issues.append(f"Expected lateral/orbital/background-shift motion ({expected_movement_id}), got mean_mag={m.mean_mag:.3f}.")
            rems.append("Increase explicit background parallax travel or downgrade to locked_off_static.")
    elif expected_motion in {"tilt_up", "crane_up", "pedestal_up", "vertical_down_bg", "whip_vertical"}:
        if m.mean_dy <= 0.20:
            checks["motion_direction_matches"] = False
            issues.append(f"Expected upward tilt/crane (bg dy > 0.20), got mean_dy={m.mean_dy:.3f}.")
            rems.append("Clarify vertical rising trajectory in prompt.")
    elif expected_motion in {"tilt_down", "crane_down", "pedestal_down", "vertical_up_bg"}:
        if m.mean_dy >= -0.20:
            checks["motion_direction_matches"] = False
            issues.append(f"Expected downward tilt/crane (bg dy < -0.20), got mean_dy={m.mean_dy:.3f}.")
            rems.append("Clarify vertical descending trajectory in prompt.")

    subjective_checks = []
    if (
        require_narrative_human_review
        or spec.technical_complexity in {"high", "very_high"}
        or spec.execution_domain == "LENS_FOCUS_OPERATION"
        or expected_movement_id in {"body_mounted_snorricam", "fpv_drone_swoop", "reveal_from_blur"}
    ):
        subjective_checks.append("human_review_narrative_appropriateness_and_focus_aesthetics")

    if not all(checks.values()):
        status = "FAIL"
    elif subjective_checks:
        status = "REVIEW_REQUIRED"
    else:
        status = "PASS"

    return CameraMotionQAResult(
        shot_id=shot_id,
        expected_movement_id=expected_movement_id,
        expected_motion_type=expected_motion,
        status=status,
        objective_checks=checks,
        subjective_checks_required=subjective_checks,
        measured_metrics=m.to_dict(),
        issues=issues,
        recommended_remediation=rems,
    )


def evaluate_cinematography_qa(
    shots: list[CinematicShotSpec],
    clip_paths_by_shot: dict[str, Path | str],
) -> CinematographyQASuiteResult:
    """Run optical-flow cinematography QA across a set of planned shots."""
    results: list[CameraMotionQAResult] = []
    for shot in shots:
        cp = clip_paths_by_shot.get(shot.shot_id)
        if not cp:
            results.append(
                CameraMotionQAResult(
                    shot_id=shot.shot_id,
                    expected_movement_id=shot.camera_movement.movement_id,
                    expected_motion_type=str(
                        get_movement(shot.camera_movement.movement_id).qa_validation_criteria.get("expected_flow")
                        or get_movement(shot.camera_movement.movement_id).qa_validation_criteria.get("expected_motion", "static")
                    ),
                    status="UNKNOWN",
                    objective_checks={"video_readable": False},
                    subjective_checks_required=[],
                    measured_metrics={},
                    issues=[f"No rendered clip provided for shot {shot.shot_id}."],
                    recommended_remediation=["Render or supply clip path before approving cinematography QA."],
                )
            )
            continue
        results.append(
            evaluate_clip_camera_motion(
                cp,
                expected_movement_id=shot.camera_movement.movement_id,
                shot_id=shot.shot_id,
            )
        )

    passed = sum(1 for r in results if r.status == "PASS")
    review = sum(1 for r in results if r.status == "REVIEW_REQUIRED")
    failed = sum(1 for r in results if r.status == "FAIL")
    unknown = sum(1 for r in results if r.status == "UNKNOWN")

    if failed > 0:
        overall = "FAIL"
    elif unknown > 0:
        overall = "UNKNOWN"
    elif review > 0:
        overall = "REVIEW_REQUIRED"
    else:
        overall = "PASS"

    return CinematographyQASuiteResult(
        status=overall,
        total_shots=len(results),
        passed_shots=passed,
        review_shots=review,
        failed_shots=failed,
        unknown_shots=unknown,
        shot_results=results,
        summary=(
            f"Cinematography QA {overall}: {passed}/{len(results)} PASS, "
            f"{review} REVIEW_REQUIRED, {failed} FAIL, {unknown} UNKNOWN."
        ),
    )


@dataclass
class StrictAudioPolicyQAResult:
    """Result of checking Muse raw-clip strict audio & burned-in subtitle hygiene."""

    shot_id: str
    status: str  # PASS | FAIL | REVIEW_REQUIRED | UNKNOWN
    burned_in_subtitles_detected: bool
    unintended_bgm_detected: bool
    unintended_narration_detected: bool
    secondary_voices_detected: bool
    measured_metrics: dict[str, Any] = field(default_factory=dict)
    issues: list[str] = field(default_factory=list)
    recommended_remediation: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def detect_burned_in_subtitles_cv(
    clip_path: Path | str,
    *,
    sample_frames: int = 12,
) -> dict[str, Any]:
    """Inspect bottom 22% subtitle region across sampled frames for high-contrast burned-in captions.

    Compares bright glyph pixel density & sharp horizontal text-stroke edges in the bottom
    subtitle band against the upper safe picture zone to catch burned-in white/yellow subtitles.
    """
    p = Path(clip_path)
    if not p.is_file():
        return {"ok": False, "error": "clip_not_found", "detected": False}

    cap = cv2.VideoCapture(str(p))
    if not cap.isOpened():
        return {"ok": False, "error": "video_open_failed", "detected": False}

    total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    stride = max(1, total // max(1, sample_frames)) if total > 0 else 4
    band_scores: list[float] = []
    bright_ratios: list[float] = []
    idx = 0
    sampled = 0

    try:
        while sampled < sample_frames:
            ok, frame = cap.read()
            if not ok:
                break
            if idx % stride == 0:
                gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
                h, w = gray.shape
                sub_band = gray[int(h * 0.78) : int(h * 0.96), int(w * 0.12) : int(w * 0.88)]
                mid_band = gray[int(h * 0.25) : int(h * 0.65), int(w * 0.12) : int(w * 0.88)]

                # High-brightness pixels (typical white/yellow subtitle text >= 225 luma)
                sub_bright = float(np.mean(sub_band >= 225))
                mid_bright = float(np.mean(mid_band >= 225))

                # Sharp local contrast edges around bright glyphs
                edges_sub = cv2.Canny(sub_band, 120, 240)
                edges_mid = cv2.Canny(mid_band, 120, 240)
                sub_edge_ratio = float(np.mean(edges_sub > 0))
                mid_edge_ratio = float(np.mean(edges_mid > 0))

                # Excess bright text-stroke signature localized in subtitle zone
                excess_bright = max(0.0, sub_bright - mid_bright)
                excess_edge = max(0.0, sub_edge_ratio - mid_edge_ratio * 0.8)
                band_scores.append(excess_bright * 4.0 + excess_edge)
                bright_ratios.append(sub_bright)
                sampled += 1
            idx += 1
    finally:
        cap.release()

    if not band_scores:
        return {"ok": False, "error": "no_frames_sampled", "detected": False}

    max_score = float(np.max(band_scores))
    mean_score = float(np.mean(band_scores))
    mean_bright = float(np.mean(bright_ratios))
    # Trigger detection when bright localized glyphs appear in the bottom subtitle band
    detected = (mean_bright >= 0.015 and mean_score >= 0.08) or (max_score >= 0.16 and mean_bright >= 0.01)
    return {
        "ok": True,
        "frames_sampled": sampled,
        "mean_subtitle_band_bright_ratio": round(mean_bright, 4),
        "mean_subtitle_band_score": round(mean_score, 4),
        "max_subtitle_band_score": round(max_score, 4),
        "detected": bool(detected),
    }


def evaluate_strict_audio_policy(
    clip_path: Path | str | None,
    *,
    shot_id: str = "SHOT",
    forbid_in_model_bgm: bool = True,
    forbid_in_model_narration: bool = True,
    forbid_secondary_voices: bool = True,
    forbid_burned_in_subtitles: bool = True,
    observed_audio_events: dict[str, Any] | None = None,
) -> StrictAudioPolicyQAResult:
    """Validate Muse raw-clip audio & overlay hygiene against strict policy.

    Checks real OpenCV burned-in subtitle detection plus structured audio-event
    observations (`bgm_detected`, `narration_detected`, `secondary_voices_detected`,
    `speaker_count_detected`).
    """
    obs = dict(observed_audio_events or {})
    issues: list[str] = []
    rems: list[str] = []
    metrics: dict[str, Any] = {}

    sub_detected = False
    if clip_path is not None and forbid_burned_in_subtitles:
        sub_check = detect_burned_in_subtitles_cv(clip_path)
        metrics["subtitle_cv_check"] = sub_check
        if not sub_check.get("ok"):
            return StrictAudioPolicyQAResult(
                shot_id=shot_id,
                status="UNKNOWN",
                burned_in_subtitles_detected=False,
                unintended_bgm_detected=False,
                unintended_narration_detected=False,
                secondary_voices_detected=False,
                measured_metrics=metrics,
                issues=[f"Strict audio/subtitle check could not read clip: {sub_check.get('error')}"],
                recommended_remediation=["Provide a readable local clip before approving strict audio policy."],
            )
        sub_detected = bool(sub_check.get("detected"))

    if obs.get("burned_in_subtitles_detected"):
        sub_detected = True

    bgm_detected = bool(obs.get("bgm_detected") or obs.get("unintended_bgm_detected"))
    narration_detected = bool(obs.get("narration_detected") or obs.get("unintended_narration_detected"))
    secondary_detected = bool(
        obs.get("secondary_voices_detected")
        or (int(obs.get("speaker_count_detected") or 0) > 1)
    )
    metrics["observed_audio_events"] = obs

    if forbid_burned_in_subtitles and sub_detected:
        issues.append("Burned-in subtitles / on-screen text detected in raw Muse clip.")
        rems.append("Regenerate with explicit no-subtitle negative constraint; render SRT only in EDL.")
    if forbid_in_model_bgm and bgm_detected:
        issues.append("Unintended background music detected in raw Muse clip.")
        rems.append("Regenerate with strict silent-score audio policy or replace clip audio with clean external stem.")
    if forbid_in_model_narration and narration_detected:
        issues.append("Unintended off-screen narration/voiceover detected in raw Muse clip.")
        rems.append("Regenerate enforcing active-speaker-only dialogue without narrator voiceover.")
    if forbid_secondary_voices and secondary_detected:
        issues.append("Secondary/overlapping voices detected in raw Muse clip.")
        rems.append("Regenerate with single-speaker isolation and zero crowd/secondary chatter.")

    status = "FAIL" if issues else "PASS"
    return StrictAudioPolicyQAResult(
        shot_id=shot_id,
        status=status,
        burned_in_subtitles_detected=sub_detected,
        unintended_bgm_detected=bgm_detected,
        unintended_narration_detected=narration_detected,
        secondary_voices_detected=secondary_detected,
        measured_metrics=metrics,
        issues=issues,
        recommended_remediation=rems,
    )
