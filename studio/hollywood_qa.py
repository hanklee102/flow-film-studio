"""Stage 2 — Hollywood Automated Visual Identity, Crowd, Freeze/Jump-Cut & Word-Drift QA.

Provides deterministic, offline-capable computer vision and linguistic QA modules:
1. `compute_visual_identity_scores`: Automated Face-ID / visual embedding similarity for `QA_06_VISUAL_CONTINUITY`.
2. `audit_scene_crowd_consistency`: Scene-level background person/crowd counting catching `CROWD_TELEPORT_DETECTED`.
3. `detect_freeze_and_jumpcuts`: Frame-to-frame luminance MAD analysis catching `FROZEN_SHOT_DETECTED` and `SPLICE_JUMPCUT_DETECTED`.
4. `detect_content_word_substitutions`: Anchor/content word substitution detector catching `CONTENT_WORD_DRIFT` (e.g. "There's" -> "It's") even when string similarity >= 0.90.
"""

from __future__ import annotations

from difflib import SequenceMatcher
import math
from pathlib import Path
import re
from typing import Any, Mapping, Sequence

import cv2
import numpy as np

from .dialogue_timing import normalize_dialogue_text
from .hollywood_arsenal import ensure_vendor_paths

__all__ = [
    "compute_visual_identity_scores",
    "compute_multiframe_visual_continuity",
    "resolve_contract_character_ref_map",
    "extract_visual_scores_from_atomic_reports",
    "audit_scene_crowd_consistency",
    "detect_freeze_and_jumpcuts",
    "detect_content_word_substitutions",
    "evaluate_atomic_clip_qc",
    "audit_cast_voice_consistency",
]

_VIDEO_EXTS: frozenset[str] = frozenset({".mp4", ".mov", ".avi", ".mkv", ".webm", ".m4v"})
_FILLER_WORDS: frozenset[str] = frozenset({"um", "uh", "er", "ah", "hmm", "mm"})

_KEYPOINT_CKPTS: tuple[Path, ...] = (
    Path(r"D:\NFL AI\cache\torch\hub\checkpoints\keypointrcnn_resnet50_fpn_coco-fc266e95.pth"),
    Path(r"D:\AI_Cinema_Arsenal\torch_cache\hub\checkpoints\keypointrcnn_resnet50_fpn_coco-fc266e95.pth"),
)
_FASTERRCNN_CKPTS: tuple[Path, ...] = (
    Path(r"D:\NFL AI\cache\torch\hub\checkpoints\fasterrcnn_resnet50_fpn_coco-258fb6c6.pth"),
    Path(r"D:\AI_Cinema_Arsenal\torch_cache\hub\checkpoints\fasterrcnn_resnet50_fpn_coco-258fb6c6.pth"),
)

_MODEL_CACHE: dict[str, Any] = {}


def _l2_normalize(vec: np.ndarray) -> np.ndarray:
    norm = float(np.linalg.norm(vec))
    if norm <= 1e-12:
        return vec
    return (vec / norm).astype(np.float32)


def _cosine_clamped(a: np.ndarray, b: np.ndarray) -> float:
    val = float(np.dot(_l2_normalize(a), _l2_normalize(b)))
    return max(0.0, min(1.0, val))


def _load_keypoint_model() -> tuple[Any, str] | None:
    if "keypoint" in _MODEL_CACHE:
        return _MODEL_CACHE["keypoint"]
    ckpt = next((p for p in _KEYPOINT_CKPTS if p.is_file()), None)
    if ckpt is None:
        _MODEL_CACHE["keypoint"] = None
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
        _MODEL_CACHE["keypoint"] = (model, device)
        return _MODEL_CACHE["keypoint"]
    except Exception:
        _MODEL_CACHE["keypoint"] = None
        return None


def _load_fasterrcnn_model() -> tuple[Any, str] | None:
    if "fasterrcnn" in _MODEL_CACHE:
        return _MODEL_CACHE["fasterrcnn"]
    ckpt = next((p for p in _FASTERRCNN_CKPTS if p.is_file()), None)
    if ckpt is None:
        _MODEL_CACHE["fasterrcnn"] = None
        return None
    try:
        import torch
        import torchvision

        model = torchvision.models.detection.fasterrcnn_resnet50_fpn(
            weights=None, weights_backbone=None
        )
        model.load_state_dict(torch.load(str(ckpt), map_location="cpu", weights_only=True))
        device = "cuda" if torch.cuda.is_available() else "cpu"
        model.to(device).eval()
        _MODEL_CACHE["fasterrcnn"] = (model, device)
        return _MODEL_CACHE["fasterrcnn"]
    except Exception:
        _MODEL_CACHE["fasterrcnn"] = None
        return None


def _find_cached_insightface_root() -> Path | None:
    candidates = [
        Path.home() / ".insightface",
        Path(r"D:\NFL AI\cache\insightface"),
        Path(r"D:\AI_Cinema_Arsenal\insightface"),
    ]
    for root in candidates:
        pack = root / "models" / "buffalo_l"
        if pack.is_dir() and any(pack.glob("*.onnx")):
            return root
    return None


def _load_insightface_app() -> Any | None:
    if "insightface" in _MODEL_CACHE:
        return _MODEL_CACHE["insightface"]
    root = _find_cached_insightface_root()
    if root is None:
        _MODEL_CACHE["insightface"] = None
        return None
    try:
        ensure_vendor_paths()
        from insightface.app import FaceAnalysis

        app = FaceAnalysis(name="buffalo_l", root=str(root), providers=["CUDAExecutionProvider", "CPUExecutionProvider"])
        app.prepare(ctx_id=0, det_size=(640, 640))
        _MODEL_CACHE["insightface"] = app
        return app
    except Exception:
        _MODEL_CACHE["insightface"] = None
        return None


def _sample_frames_from_path(
    path: Path,
    *,
    max_frames: int = 3,
    fractions: Sequence[float] | None = None,
) -> list[np.ndarray]:
    """Load BGR image or evenly-spaced keyframes from a video clip (Windows Unicode-safe)."""
    if not path.is_file():
        return []
    if path.suffix.lower() not in _VIDEO_EXTS:
        img = cv2.imread(str(path))
        if img is None:
            try:
                raw = path.read_bytes()
                if raw:
                    img = cv2.imdecode(np.frombuffer(raw, dtype=np.uint8), cv2.IMREAD_COLOR)
            except OSError:
                img = None
        return [img] if img is not None else []

    cap = cv2.VideoCapture(str(path))
    if not cap.isOpened():
        return []
    frames: list[np.ndarray] = []
    try:
        total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        if total <= 0:
            ok, fr = cap.read()
            if ok and fr is not None:
                frames.append(fr)
            return frames
        if fractions is not None and len(fractions) > 0:
            fracs = [max(0.0, min(1.0, float(f))) for f in fractions]
            idxs = [max(0, min(total - 1, int(round(f * (total - 1))))) for f in fracs]
        elif max_frames == 1:
            idxs = [total // 2]
        else:
            fracs_arr = np.linspace(0.10, 0.90, max_frames)
            idxs = sorted({max(0, min(total - 1, int(round(f * (total - 1))))) for f in fracs_arr})
        for idx in idxs:
            cap.set(cv2.CAP_PROP_POS_FRAMES, int(idx))
            ok, fr = cap.read()
            if ok and fr is not None:
                frames.append(fr)
    finally:
        cap.release()
    return frames


def _opencv_visual_descriptor(bgr: np.ndarray) -> np.ndarray:
    """Deterministic OpenCV multi-cue visual descriptor (Lab histogram + Sobel orientation + spatial luma)."""
    resized = cv2.resize(bgr, (64, 64), interpolation=cv2.INTER_AREA)
    lab = cv2.cvtColor(resized, cv2.COLOR_BGR2LAB)
    hist_ab = cv2.calcHist([lab], [1, 2], None, [8, 8], [0, 256, 0, 256]).flatten().astype(np.float32)
    hist_l = cv2.calcHist([lab], [0], None, [16], [0, 256]).flatten().astype(np.float32)

    gray = cv2.cvtColor(resized, cv2.COLOR_BGR2GRAY).astype(np.float32) / 255.0
    gx = cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3)
    mag = np.hypot(gx, gy)
    ang = (np.arctan2(gy, gx) + np.pi) / (2.0 * np.pi)
    grad_hist = np.zeros(16, dtype=np.float32)
    bins = np.clip((ang * 16).astype(np.int32), 0, 15)
    np.add.at(grad_hist, bins, mag)

    tiny = cv2.resize(gray, (16, 16), interpolation=cv2.INTER_AREA).flatten()
    tiny_centered = tiny - float(np.mean(tiny))

    vec = np.concatenate(
        [
            _l2_normalize(hist_ab) * 0.45,
            _l2_normalize(hist_l) * 0.25,
            _l2_normalize(grad_hist) * 0.65,
            _l2_normalize(tiny_centered) * 0.85,
        ]
    )
    return _l2_normalize(vec)


def _resnet_fpn_crop_embedding(model: Any, device: str, rgb_crop: np.ndarray) -> np.ndarray:
    import torch
    import torch.nn.functional as F

    patch = cv2.resize(rgb_crop, (128, 128), interpolation=cv2.INTER_AREA)
    ten = torch.from_numpy(patch).permute(2, 0, 1).float().div(255.0).unsqueeze(0).to(device)
    mean = torch.tensor([0.485, 0.456, 0.406], device=device).view(1, 3, 1, 1)
    std = torch.tensor([0.229, 0.224, 0.225], device=device).view(1, 3, 1, 1)
    ten = (ten - mean) / std
    with torch.no_grad():
        feats = model.backbone.body(ten)
        last = list(feats.values())[-1]
        emb = torch.cat([last.mean(dim=(2, 3)), last.amax(dim=(2, 3))], dim=1)
        emb = emb - emb.mean(dim=1, keepdim=True)
        emb = F.normalize(emb, dim=1)
    return emb.squeeze(0).detach().cpu().numpy().astype(np.float32)


def _extract_face_embeddings_from_bgr(
    bgr: np.ndarray,
    *,
    backend: str = "auto",
    yunet_model_path: str | Path | None = None,
    sf_model_path: str | Path | None = None,
) -> tuple[list[np.ndarray], str]:
    """Extract normalized face/subject embeddings from a BGR image across tiered backends."""
    b_norm = str(backend or "auto").strip().lower()

    # Tier 1: InsightFace ArcFace (only if weights exist locally or explicitly requested)
    if b_norm in {"auto", "insightface"}:
        app = _load_insightface_app()
        if app is not None:
            faces = app.get(bgr)
            embs = [
                _l2_normalize(np.asarray(f.normed_embedding, dtype=np.float32))
                for f in faces
                if getattr(f, "normed_embedding", None) is not None
            ]
            if embs:
                return embs, "insightface"

    # Tier 2: OpenCV FaceDetectorYN + FaceRecognizerSF (when model paths supplied/found)
    if b_norm in {"auto", "opencv_sf", "yunet"} and yunet_model_path and sf_model_path:
        yp = Path(yunet_model_path)
        sp = Path(sf_model_path)
        if yp.is_file() and sp.is_file() and hasattr(cv2, "FaceDetectorYN") and hasattr(cv2, "FaceRecognizerSF"):
            h, w = bgr.shape[:2]
            det = cv2.FaceDetectorYN.create(str(yp), "", (w, h))
            rec = cv2.FaceRecognizerSF.create(str(sp), "")
            _, faces = det.detect(bgr)
            if faces is not None and len(faces) > 0:
                embs = []
                for row in faces:
                    aligned = rec.alignCrop(bgr, row)
                    feat = rec.feature(aligned).flatten().astype(np.float32)
                    embs.append(_l2_normalize(feat))
                if embs:
                    return embs, "opencv_sf"

    # Tier 3: KeypointRCNN head crop + centered ResNet50 FPN embedding
    if b_norm in {"auto", "keypoint_resnet", "torch"}:
        loaded = _load_keypoint_model()
        if loaded is not None:
            import torch

            model, device = loaded
            rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
            h, w = rgb.shape[:2]
            ten = torch.from_numpy(rgb).permute(2, 0, 1).float().div(255.0).to(device)
            with torch.no_grad():
                out = model([ten])[0]
            embs = []
            for lbl, sc, box, kps in zip(
                out["labels"].detach().cpu().numpy(),
                out["scores"].detach().cpu().numpy(),
                out["boxes"].detach().cpu().numpy(),
                out["keypoints"].detach().cpu().numpy(),
            ):
                if int(lbl) != 1 or float(sc) < 0.70:
                    continue
                vis_head = kps[:5][kps[:5, 2] > 0]
                if len(vis_head) >= 2:
                    x1, y1 = float(vis_head[:, 0].min()), float(vis_head[:, 1].min())
                    x2, y2 = float(vis_head[:, 0].max()), float(vis_head[:, 1].max())
                    pad = max(16.0, max(x2 - x1, y2 - y1) * 0.75)
                    fx1 = max(0, int(x1 - pad))
                    fy1 = max(0, int(y1 - pad))
                    fx2 = min(w, int(x2 + pad))
                    fy2 = min(h, int(y2 + pad))
                    if fx2 - fx1 >= 16 and fy2 - fy1 >= 16:
                        embs.append(_resnet_fpn_crop_embedding(model, device, rgb[fy1:fy2, fx1:fx2]))
            if embs:
                return embs, "keypoint_resnet"
            # Full-frame centered ResNet50 FPN fallback for non-person or synthetic frames
            return [_resnet_fpn_crop_embedding(model, device, rgb)], "keypoint_resnet_global"

    # Tier 4: Pure OpenCV multi-cue visual embedding fallback
    return [_opencv_visual_descriptor(bgr)], "opencv_fallback"


def compute_visual_identity_scores(
    shot_frames: Mapping[str, Any],
    character_refs: Mapping[str, Any],
    backend: str = "auto",
    *,
    yunet_model_path: str | Path | None = None,
    sf_model_path: str | Path | None = None,
) -> dict[str, float]:
    """Compute deterministic per-shot visual/face identity similarity scores in [0.0, 1.0].

    Supports image paths, video clip paths, lists of frame paths, or dicts with
    `{"path": ..., "character_ids": [...]}` so `CentralQAEngine.gate_06_visual_continuity`
    receives real numeric scores rather than `None`.
    """
    if not shot_frames:
        return {}

    # Extract embeddings for every character reference image
    ref_embs_by_char: dict[str, list[np.ndarray]] = {}
    for cid, raw_ref in character_refs.items():
        paths = list(raw_ref) if isinstance(raw_ref, (list, tuple)) else [raw_ref]
        char_embs: list[np.ndarray] = []
        for rp in paths:
            if not rp:
                continue
            for fr in _sample_frames_from_path(Path(rp), max_frames=1):
                embs, _ = _extract_face_embeddings_from_bgr(
                    fr,
                    backend=backend,
                    yunet_model_path=yunet_model_path,
                    sf_model_path=sf_model_path,
                )
                char_embs.extend(embs)
        if char_embs:
            ref_embs_by_char[str(cid)] = char_embs

    all_ref_embs = [e for lst in ref_embs_by_char.values() for e in lst]
    scores: dict[str, float] = {}

    for shot_id, raw_val in shot_frames.items():
        expected_chars: list[str] = []
        if isinstance(raw_val, Mapping):
            raw_paths = raw_val.get("paths") or (
                [raw_val["path"]] if raw_val.get("path") else []
            )
            expected_chars = [str(c) for c in (raw_val.get("character_ids") or [])]
        elif isinstance(raw_val, (list, tuple)):
            raw_paths = list(raw_val)
        else:
            raw_paths = [raw_val]

        shot_embs: list[np.ndarray] = []
        for sp in raw_paths:
            if not sp:
                continue
            for fr in _sample_frames_from_path(Path(sp), max_frames=3):
                embs, _ = _extract_face_embeddings_from_bgr(
                    fr,
                    backend=backend,
                    yunet_model_path=yunet_model_path,
                    sf_model_path=sf_model_path,
                )
                shot_embs.extend(embs)

        cand_refs: list[np.ndarray] = []
        if expected_chars:
            for ec in expected_chars:
                if ec in ref_embs_by_char:
                    cand_refs.extend(ref_embs_by_char[ec])
                else:
                    for rk, rv in ref_embs_by_char.items():
                        if rk.upper() == ec.upper():
                            cand_refs.extend(rv)
        if not cand_refs:
            cand_refs = all_ref_embs

        if not shot_embs or not cand_refs:
            scores[str(shot_id)] = 0.0
            continue

        # Only compare embeddings of matching dimensionality
        best = 0.0
        for se in shot_embs:
            for re_vec in cand_refs:
                if se.shape == re_vec.shape:
                    sim = _cosine_clamped(se, re_vec)
                    if sim > best:
                        best = sim
        scores[str(shot_id)] = round(float(best), 4)

    return scores


def compute_multiframe_visual_continuity(
    clip_path: Path | str,
    reference_paths: Sequence[Path | str],
    *,
    sample_fractions: Sequence[float] = (0.0, 0.25, 0.50, 0.75, 0.95),
    min_frame_similarity: float = 0.60,
    max_start_to_min_drop: float = 0.22,
    backend: str = "auto",
) -> dict[str, Any]:
    """Evaluate 5-point visual/face identity across a clip (0%, 25%, 50%, 75%, 95%).

    Catches mid-clip overacting/face morphing (e.g. Noah sobbing mid-clip) and tail-frame
    hallucinations (e.g. phone screen lighting up with autumn street wallpaper at the end)
    that frame-0-only or max-pooled similarity checks miss completely.
    """
    p = Path(clip_path)
    if not p.is_file():
        return {
            "ok": False,
            "status": "UNKNOWN",
            "clip_path": str(p),
            "frame_scores": [],
            "start_score": 0.0,
            "mid_score": 0.0,
            "end_score": 0.0,
            "min_score": 0.0,
            "mean_score": 0.0,
            "max_drop_from_start": 0.0,
            "mid_or_tail_drift_detected": False,
            "issue_codes": [],
            "issues": [f"clip_not_found:{p}"],
        }

    ref_embs: list[np.ndarray] = []
    for rp in reference_paths:
        if not rp:
            continue
        for rfr in _sample_frames_from_path(Path(rp), max_frames=1):
            embs, _ = _extract_face_embeddings_from_bgr(rfr, backend=backend)
            ref_embs.extend(embs)

    clip_frames = _sample_frames_from_path(p, fractions=sample_fractions)
    if not clip_frames or not ref_embs:
        return {
            "ok": False,
            "status": "UNKNOWN",
            "clip_path": str(p),
            "frame_scores": [],
            "start_score": 0.0,
            "mid_score": 0.0,
            "end_score": 0.0,
            "min_score": 0.0,
            "mean_score": 0.0,
            "max_drop_from_start": 0.0,
            "mid_or_tail_drift_detected": False,
            "issue_codes": [],
            "issues": ["missing_frames_or_references"],
        }

    frame_scores: list[float] = []
    for fr in clip_frames:
        f_embs, _ = _extract_face_embeddings_from_bgr(fr, backend=backend)
        best = 0.0
        for fe in f_embs:
            for re_vec in ref_embs:
                if fe.shape == re_vec.shape:
                    sim = _cosine_clamped(fe, re_vec)
                    if sim > best:
                        best = sim
        frame_scores.append(round(float(best), 4))

    start_sc = frame_scores[0]
    mid_sc = frame_scores[len(frame_scores) // 2]
    end_sc = frame_scores[-1]
    min_sc = min(frame_scores)
    mean_sc = round(float(np.mean(frame_scores)), 4)
    drop_from_start = round(max(0.0, start_sc - min_sc), 4)

    low_min = min_sc < float(min_frame_similarity)
    sharp_drop = drop_from_start >= float(max_start_to_min_drop)
    drift = bool(low_min or sharp_drop)

    issue_codes: list[str] = []
    issues: list[str] = []
    if drift:
        issue_codes.append("MID_OR_TAIL_VISUAL_DRIFT")
        issues.append(
            f"MID_OR_TAIL_VISUAL_DRIFT: 5-point scores={frame_scores} "
            f"(start={start_sc:.3f}, min={min_sc:.3f}, end={end_sc:.3f}, drop={drop_from_start:.3f})."
        )

    return {
        "ok": not drift,
        "status": "FAIL" if drift else "PASS",
        "clip_path": str(p),
        "sample_fractions": [float(f) for f in sample_fractions],
        "frame_scores": frame_scores,
        "start_score": start_sc,
        "mid_score": mid_sc,
        "end_score": end_sc,
        "min_score": min_sc,
        "mean_score": mean_sc,
        "max_drop_from_start": drop_from_start,
        "mid_or_tail_drift_detected": drift,
        "issue_codes": issue_codes,
        "issues": issues,
    }


def _dedupe_nested_boxes(boxes: list[np.ndarray], scores: list[float]) -> list[np.ndarray]:
    """Suppress redundant smaller boxes mostly contained inside a larger person box."""
    if len(boxes) <= 1:
        return boxes
    order = sorted(range(len(boxes)), key=lambda i: float((boxes[i][2] - boxes[i][0]) * (boxes[i][3] - boxes[i][1])), reverse=True)
    kept: list[np.ndarray] = []
    for idx in order:
        bx = boxes[idx]
        bx_area = max(1e-6, float((bx[2] - bx[0]) * (bx[3] - bx[1])))
        redundant = False
        for kb in kept:
            ix1 = max(float(bx[0]), float(kb[0]))
            iy1 = max(float(bx[1]), float(kb[1]))
            ix2 = min(float(bx[2]), float(kb[2]))
            iy2 = min(float(bx[3]), float(kb[3]))
            inter = max(0.0, ix2 - ix1) * max(0.0, iy2 - iy1)
            if inter / bx_area >= 0.60:
                redundant = True
                break
        if not redundant:
            kept.append(bx)
    return kept


def _count_people_on_frame(
    bgr: np.ndarray,
    *,
    backend: str = "auto",
) -> tuple[int, int, str]:
    """Return (total_people_count, background_people_count, backend_used) on a BGR frame."""
    h, w = bgr.shape[:2]
    frame_area = float(max(1, h * w))
    b_norm = str(backend or "auto").strip().lower()

    if b_norm in {"auto", "fasterrcnn", "torch", "sam2"}:
        loaded = _load_fasterrcnn_model()
        if loaded is not None:
            import torch

            model, device = loaded
            rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
            ten = torch.from_numpy(rgb).permute(2, 0, 1).float().div(255.0).to(device)
            with torch.no_grad():
                out = model([ten])[0]
            raw_boxes: list[np.ndarray] = []
            raw_scores: list[float] = []
            for lbl, sc, box in zip(
                out["labels"].detach().cpu().numpy(),
                out["scores"].detach().cpu().numpy(),
                out["boxes"].detach().cpu().numpy(),
            ):
                if int(lbl) == 1 and float(sc) >= 0.60:
                    raw_boxes.append(box)
                    raw_scores.append(float(sc))
            boxes = _dedupe_nested_boxes(raw_boxes, raw_scores)
            bg_boxes = [
                b for b in boxes
                if ((float(b[3] - b[1]) / max(1, h)) < 0.55)
                and (((float(b[2] - b[0]) * float(b[3] - b[1])) / frame_area) < 0.10)
            ]
            return len(boxes), len(bg_boxes), "fasterrcnn_resnet50_fpn"

    # OpenCV fallback: face cascade (if bundled) or calibrated skin-head oval clustering
    haar_dir = Path(getattr(cv2.data, "haarcascades", "") or "")
    face_xml = haar_dir / "haarcascade_frontalface_default.xml"
    if face_xml.is_file():
        cascade = cv2.CascadeClassifier(str(face_xml))
        gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
        faces = cascade.detectMultiScale(gray, scaleFactor=1.12, minNeighbors=5, minSize=(20, 20))
        tot = len(faces)
        bg = sum(1 for (_x, _y, fw, fh) in faces if (fh / max(1, h)) < 0.16)
        return tot, bg, "opencv_haar"

    ycrcb = cv2.cvtColor(bgr, cv2.COLOR_BGR2YCrCb)
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    skin_ycrcb = cv2.inRange(ycrcb, np.array([50, 138, 85]), np.array([240, 170, 125]))
    skin_hsv = cv2.inRange(hsv, np.array([0, 30, 50]), np.array([25, 175, 250]))
    skin = cv2.bitwise_and(skin_ycrcb, skin_hsv)
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
    skin = cv2.morphologyEx(skin, cv2.MORPH_OPEN, kernel)
    contours, _ = cv2.findContours(skin, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    total_blobs = 0
    bg_blobs = 0
    for c in contours:
        _, _, cw, ch = cv2.boundingRect(c)
        rect_area = cw * ch
        cnt_area = cv2.contourArea(c)
        if rect_area <= 0 or cnt_area < 0.0012 * frame_area:
            continue
        aspect = ch / max(1, cw)
        solidity = cnt_area / float(rect_area)
        if not (0.7 <= aspect <= 2.1 and solidity >= 0.45):
            continue
        total_blobs += 1
        if (ch / max(1, h)) < 0.25 and (cnt_area / frame_area) < 0.03:
            bg_blobs += 1
    return total_blobs, bg_blobs, "opencv_skin_contour"


def audit_scene_crowd_consistency(
    scene_clips: Sequence[Path | str] | Mapping[str, Path | str],
    backend: str = "auto",
    *,
    sample_frames: int = 5,
    min_crowd_spike: int = 4,
) -> dict[str, Any]:
    """Audit background crowd counts across shots in the same scene.

    Flags `CROWD_TELEPORT_DETECTED` when background crowd count jumps from `0` to `>= 4`
    across shots within the same scene (e.g., empty chairs -> applauding wedding guests).
    """
    if isinstance(scene_clips, Mapping):
        clip_items = [(str(k), Path(v)) for k, v in scene_clips.items()]
    else:
        clip_items = [(Path(p).stem, Path(p)) for p in scene_clips]

    if not clip_items:
        return {
            "ok": True,
            "status": "PASS",
            "crowd_teleport_detected": False,
            "issue_codes": [],
            "issues": [],
            "per_clip": [],
            "min_background_count": 0,
            "max_background_count": 0,
            "crowd_jump": 0,
            "backend": backend,
        }

    per_clip: list[dict[str, Any]] = []
    backend_used = backend

    for cid, clip_path in clip_items:
        frames = _sample_frames_from_path(clip_path, max_frames=max(1, sample_frames))
        if not frames:
            per_clip.append(
                {
                    "clip_id": cid,
                    "clip_path": str(clip_path),
                    "frames_sampled": 0,
                    "total_counts": [],
                    "background_counts": [],
                    "median_total_count": 0,
                    "median_background_count": 0,
                    "max_background_count": 0,
                    "error": "unreadable_or_missing",
                }
            )
            continue

        tot_list: list[int] = []
        bg_list: list[int] = []
        for fr in frames:
            tot, bg, used = _count_people_on_frame(fr, backend=backend)
            backend_used = used
            tot_list.append(tot)
            bg_list.append(bg)

        per_clip.append(
            {
                "clip_id": cid,
                "clip_path": str(clip_path),
                "frames_sampled": len(frames),
                "total_counts": tot_list,
                "background_counts": bg_list,
                "median_total_count": int(round(float(np.median(tot_list)))),
                "median_background_count": int(round(float(np.median(bg_list)))),
                "max_background_count": max(bg_list),
            }
        )

    valid_clips = [c for c in per_clip if c["frames_sampled"] > 0]
    med_bgs = [int(c["median_background_count"]) for c in valid_clips]
    min_bg = min(med_bgs) if med_bgs else 0
    max_bg = max(med_bgs) if med_bgs else 0
    jump = max_bg - min_bg

    # Flag teleport when a shot with 0 background crowd co-exists in the same scene with a shot having >= 4
    teleport = bool(valid_clips and min_bg == 0 and max_bg >= int(min_crowd_spike))
    # Also catch severe intra-clip crowd jump (e.g. 0 -> >= 6 inside one continuous shot)
    if not teleport and any(
        min(c["background_counts"]) == 0 and max(c["background_counts"]) >= max(6, int(min_crowd_spike))
        for c in valid_clips
    ):
        teleport = True

    issue_codes: list[str] = []
    issues: list[str] = []
    if teleport:
        issue_codes.append("CROWD_TELEPORT_DETECTED")
        issues.append(
            f"CROWD_TELEPORT_DETECTED: Scene background crowd jumps from {min_bg} to {max_bg} "
            f"across clips ({[(c['clip_id'], c['median_background_count']) for c in valid_clips]})."
        )

    return {
        "ok": not teleport,
        "status": "FAIL" if teleport else "PASS",
        "crowd_teleport_detected": teleport,
        "issue_codes": issue_codes,
        "issues": issues,
        "per_clip": per_clip,
        "min_background_count": min_bg,
        "max_background_count": max_bg,
        "crowd_jump": jump,
        "backend": backend_used,
    }


def detect_freeze_and_jumpcuts(
    clip_path: Path | str,
    freeze_diff_thresh: float = 0.35,
    jump_ratio_thresh: float = 3.0,
    *,
    max_freeze_frame_ratio: float = 0.45,
    min_jump_diff: float = 1.5,
    check_flicker_and_internal_cuts: bool = True,
    internal_cut_mad_thresh: float = 22.0,
    internal_cut_hist_thresh: float = 0.45,
    flicker_luma_delta_thresh: float = 6.0,
    min_flicker_oscillations: int = 6,
) -> dict[str, Any]:
    """Detect frozen/near-still shots, splice jump-cuts, unintended internal cuts & strobe flicker."""
    p = Path(clip_path)
    if not p.is_file():
        return {
            "ok": False,
            "status": "UNKNOWN",
            "clip_path": str(p),
            "frames_analyzed": 0,
            "frozen_shot_detected": False,
            "splice_jumpcut_detected": False,
            "strobe_flicker_detected": False,
            "unintended_internal_cuts_detected": False,
            "internal_cut_count": 0,
            "luma_oscillation_count": 0,
            "issue_codes": [],
            "issues": [f"clip_not_found:{p}"],
        }

    cap = cv2.VideoCapture(str(p))
    if not cap.isOpened():
        return {
            "ok": False,
            "status": "UNKNOWN",
            "clip_path": str(p),
            "frames_analyzed": 0,
            "frozen_shot_detected": False,
            "splice_jumpcut_detected": False,
            "strobe_flicker_detected": False,
            "unintended_internal_cuts_detected": False,
            "internal_cut_count": 0,
            "luma_oscillation_count": 0,
            "issue_codes": [],
            "issues": [f"video_open_failed:{p}"],
        }

    prev_gray: np.ndarray | None = None
    prev_hist: np.ndarray | None = None
    diffs: list[float] = []
    hist_deltas: list[float] = []
    mean_lumas: list[float] = []
    frames_count = 0
    try:
        while True:
            ok, frame = cap.read()
            if not ok or frame is None:
                break
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY).astype(np.float32)
            mean_lumas.append(float(np.mean(gray)))
            small_hsv = cv2.cvtColor(cv2.resize(frame, (160, 90), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2HSV)
            cur_hist = cv2.calcHist([small_hsv], [0, 1], None, [16, 16], [0, 180, 0, 256]).astype(np.float32)
            cur_hist /= max(float(cur_hist.sum()), 1e-9)
            if prev_gray is not None:
                diffs.append(float(np.mean(np.abs(gray - prev_gray))))
            if prev_hist is not None:
                hist_deltas.append(float(cv2.compareHist(prev_hist, cur_hist, cv2.HISTCMP_BHATTACHARYYA)))
            prev_gray = gray
            prev_hist = cur_hist
            frames_count += 1
    finally:
        cap.release()

    if not diffs:
        return {
            "ok": False,
            "status": "UNKNOWN",
            "clip_path": str(p),
            "frames_analyzed": frames_count,
            "frozen_shot_detected": False,
            "splice_jumpcut_detected": False,
            "strobe_flicker_detected": False,
            "unintended_internal_cuts_detected": False,
            "internal_cut_count": 0,
            "luma_oscillation_count": 0,
            "issue_codes": [],
            "issues": ["insufficient_frames"],
        }

    arr = np.asarray(diffs, dtype=np.float64)
    near_still_ratio = float(np.mean(arr < float(freeze_diff_thresh)))
    median_diff = float(np.median(arr))
    mean_diff = float(np.mean(arr))
    max_diff = float(np.max(arr))
    max_idx = int(np.argmax(arr))
    jump_ratio = float(max_diff / max(median_diff, 1e-6))

    frozen = bool(near_still_ratio > float(max_freeze_frame_ratio))
    jumpcut = bool(jump_ratio >= float(jump_ratio_thresh) and max_diff >= float(min_jump_diff))

    # Wave 3: Unintended internal scene-cut counter & strobe luma flicker detector (e.g. SC05 train flicker)
    internal_cut_indices: list[int] = []
    luma_oscillations = 0
    luma_delta_std = 0.0
    strobe_flicker = False
    internal_cuts_flag = False

    if check_flicker_and_internal_cuts:
        h_arr = np.asarray(hist_deltas, dtype=np.float64) if hist_deltas else np.zeros_like(arr)
        last_cut_i = -10
        for idx_f in range(len(arr)):
            mad_i = float(arr[idx_f])
            hd_i = float(h_arr[idx_f]) if idx_f < len(h_arr) else 0.0
            is_cut_peak = (
                mad_i >= float(internal_cut_mad_thresh)
                and hd_i >= float(internal_cut_hist_thresh)
                and mad_i >= max(median_diff * 3.5, 12.0)
            )
            if is_cut_peak and (idx_f - last_cut_i) >= 4:
                internal_cut_indices.append(idx_f)
                last_cut_i = idx_f

        luma_arr = np.asarray(mean_lumas, dtype=np.float64)
        if len(luma_arr) >= 4:
            dl = np.diff(luma_arr)
            luma_delta_std = float(np.std(dl))
            prev_sign = 0
            for d_val in dl:
                if abs(float(d_val)) >= float(flicker_luma_delta_thresh):
                    cur_sign = 1 if d_val > 0 else -1
                    if prev_sign != 0 and cur_sign != prev_sign:
                        luma_oscillations += 1
                    prev_sign = cur_sign

        strobe_flicker = bool(
            luma_oscillations >= int(min_flicker_oscillations)
            and luma_delta_std >= float(flicker_luma_delta_thresh) * 0.65
        )
        internal_cuts_flag = len(internal_cut_indices) >= 1

    issue_codes: list[str] = []
    issues: list[str] = []
    if frozen:
        issue_codes.append("FROZEN_SHOT_DETECTED")
        issues.append(
            f"FROZEN_SHOT_DETECTED: near_still_ratio={near_still_ratio:.3f} > {max_freeze_frame_ratio:.2f} "
            f"(median_mad={median_diff:.4f}, freeze_diff_thresh={freeze_diff_thresh})."
        )
    if jumpcut:
        issue_codes.append("SPLICE_JUMPCUT_DETECTED")
        issues.append(
            f"SPLICE_JUMPCUT_DETECTED: jump_ratio={jump_ratio:.2f} >= {jump_ratio_thresh:.2f} "
            f"(max_mad={max_diff:.3f} at frame_pair={max_idx}, median_mad={median_diff:.3f})."
        )
    if internal_cuts_flag:
        issue_codes.append("UNINTENDED_INTERNAL_CUTS")
        issues.append(
            f"UNINTENDED_INTERNAL_CUTS: {len(internal_cut_indices)} unintended cut(s) inside single clip "
            f"at frame indices {internal_cut_indices[:8]}."
        )
    if strobe_flicker:
        issue_codes.append("STROBE_FLICKER_DETECTED")
        issues.append(
            f"STROBE_FLICKER_DETECTED: {luma_oscillations} rapid luma sign-reversals "
            f"(luma_delta_std={luma_delta_std:.2f} >= {flicker_luma_delta_thresh * 0.65:.2f})."
        )

    ok_flag = not (frozen or jumpcut or internal_cuts_flag or strobe_flicker)
    return {
        "ok": ok_flag,
        "status": "PASS" if ok_flag else "FAIL",
        "clip_path": str(p),
        "frames_analyzed": frames_count,
        "near_still_ratio": round(near_still_ratio, 4),
        "median_diff": round(median_diff, 4),
        "mean_diff": round(mean_diff, 4),
        "max_diff": round(max_diff, 4),
        "max_diff_frame_index": max_idx,
        "jump_ratio": round(jump_ratio, 4),
        "frozen_shot_detected": frozen,
        "splice_jumpcut_detected": jumpcut,
        "unintended_internal_cuts_detected": internal_cuts_flag,
        "internal_cut_count": len(internal_cut_indices),
        "internal_cut_indices": internal_cut_indices,
        "strobe_flicker_detected": strobe_flicker,
        "luma_oscillation_count": luma_oscillations,
        "luma_delta_std": round(luma_delta_std, 4),
        "issue_codes": issue_codes,
        "issues": issues,
    }


def detect_content_word_substitutions(
    expected_text: str,
    asr_text: str,
) -> dict[str, Any]:
    """Detect anchor/content word substitutions (e.g. "There's" vs "It's") even at high string similarity."""
    exp_raw = str(expected_text or "").strip()
    asr_raw = str(asr_text or "").strip()

    exp_norm = normalize_dialogue_text(exp_raw)
    asr_norm = normalize_dialogue_text(asr_raw)
    exp_tokens = [t for t in exp_norm.split() if t not in _FILLER_WORDS]
    asr_tokens = [t for t in asr_norm.split() if t not in _FILLER_WORDS]

    raw_sim = SequenceMatcher(None, exp_raw.lower(), asr_raw.lower()).ratio() if (exp_raw or asr_raw) else 1.0
    norm_sim = SequenceMatcher(None, exp_norm, asr_norm).ratio() if (exp_norm or asr_norm) else 1.0

    substitutions: list[dict[str, str]] = []
    if exp_tokens or asr_tokens:
        sm = SequenceMatcher(None, exp_tokens, asr_tokens)
        for tag, i1, i2, j1, j2 in sm.get_opcodes():
            if tag == "equal":
                continue
            exp_span = exp_tokens[i1:i2]
            asr_span = asr_tokens[j1:j2]
            # Ignore compound word join/split with identical letters (e.g. "good bye" vs "goodbye")
            if "".join(exp_span) == "".join(asr_span):
                continue
            substitutions.append(
                {
                    "op": tag,
                    "expected": " ".join(exp_span),
                    "actual": " ".join(asr_span),
                }
            )

    drift = len(substitutions) > 0
    issue_codes = ["CONTENT_WORD_DRIFT"] if drift else []
    issues = (
        [
            f"CONTENT_WORD_DRIFT: {len(substitutions)} word substitution/drift(s) "
            f"(sim={norm_sim:.3f}): {substitutions}"
        ]
        if drift
        else []
    )

    return {
        "ok": not drift,
        "status": "FAIL" if drift else "PASS",
        "content_word_drift_detected": drift,
        "raw_similarity": round(float(raw_sim), 4),
        "normalized_similarity": round(float(norm_sim), 4),
        "expected_normalized": exp_norm,
        "asr_normalized": asr_norm,
        "substitutions": substitutions,
        "issue_codes": issue_codes,
        "issues": issues,
    }


def evaluate_atomic_clip_qc(
    shot_id: str,
    clip_path: Path | str,
    *,
    reference_paths: Sequence[Path | str] | None = None,
    check_motion: bool = True,
    min_motion_delta: float = 3.5,
    min_step_delta: float = 1.5,
    min_frame_similarity: float = 0.60,
    max_start_to_min_drop: float = 0.22,
    max_freeze_frame_ratio: float = 0.45,
    jump_ratio_thresh: float = 3.0,
    backend: str = "auto",
    expected_movement_id: str | None = None,
    planned_static: bool = False,
    mobile_staging: bool = False,
) -> dict[str, Any]:
    """Wave 3 Full-Clip Atomic Video QC Gate (run on every raw clip BEFORE EDL assembly).

    Combines in one deterministic pass:
    1. Temporal scan (`detect_freeze_and_jumpcuts`): freeze, splice jump-cut, unintended internal cuts, strobe flicker.
    2. 5-point visual/face continuity (`compute_multiframe_visual_continuity`): 0%, 25%, 50%, 75%, 95%.
    3. Anti-static / anti-Ken-Burns motion check (`visual_qc.evaluate_clip_motion_qc`, optional).
    """
    p = Path(clip_path)
    issue_codes: list[str] = []
    issues: list[str] = []

    temporal = detect_freeze_and_jumpcuts(
        p,
        jump_ratio_thresh=jump_ratio_thresh,
        max_freeze_frame_ratio=max_freeze_frame_ratio,
        check_flicker_and_internal_cuts=True,
    )
    issue_codes.extend(temporal.get("issue_codes") or [])
    issues.extend(temporal.get("issues") or [])

    visual_mf: dict[str, Any] | None = None
    if reference_paths:
        visual_mf = compute_multiframe_visual_continuity(
            p,
            reference_paths,
            min_frame_similarity=min_frame_similarity,
            max_start_to_min_drop=max_start_to_min_drop,
            backend=backend,
        )
        issue_codes.extend(visual_mf.get("issue_codes") or [])
        issues.extend(visual_mf.get("issues") or [])

    motion_rep: dict[str, Any] | None = None
    if check_motion:
        from .visual_qc import evaluate_clip_motion_qc

        motion_rep = evaluate_clip_motion_qc(
            p,
            min_motion_delta=min_motion_delta,
            min_step_delta=min_step_delta,
            movement_id=expected_movement_id,
            planned_static=planned_static,
            mobile_staging=mobile_staging,
        )
        if motion_rep.get("status") == "static_risk":
            issue_codes.append("STATIC_MOTION_RISK")
            issues.append(f"STATIC_MOTION_RISK: {motion_rep.get('reason')}")
        elif motion_rep.get("status") in {"missing", "probe_error"}:
            issue_codes.append("CLIP_MOTION_PROBE_ERROR")
            issues.append(f"CLIP_MOTION_PROBE_ERROR: {motion_rep.get('reason')}")

    dedup_codes = list(dict.fromkeys(issue_codes))
    hard_fail_codes = {
        "FROZEN_SHOT_DETECTED",
        "SPLICE_JUMPCUT_DETECTED",
        "UNINTENDED_INTERNAL_CUTS",
        "STROBE_FLICKER_DETECTED",
        "MID_OR_TAIL_VISUAL_DRIFT",
        "CLIP_MOTION_PROBE_ERROR",
    }
    if any(c in hard_fail_codes for c in dedup_codes) or temporal.get("status") == "UNKNOWN":
        status = "FAIL"
    elif dedup_codes:
        status = "REVIEW_REQUIRED"
    else:
        status = "PASS"

    return {
        "shot_id": str(shot_id),
        "clip_path": str(p),
        "ok": status == "PASS",
        "status": status,
        "issue_codes": dedup_codes,
        "issues": issues,
        "temporal": temporal,
        "visual_multiframe": visual_mf,
        "motion": motion_rep,
    }


def resolve_contract_character_ref_map(
    contract: Any,
    *,
    base_dir: Path | str | None = None,
    extra_refs_by_character: Mapping[str, Sequence[Path | str]] | None = None,
    strict: bool = False,
) -> dict[str, list[str]]:
    """Resolve verified on-disk character reference paths directly from `contract.character_registry`.

    Eliminates hand-typed filename bugs (e.g. `REF_06_VICTOR_SUIT.png` vs `REF_06_VICTOR_BESPOKE.png`)
    that silently skip 5-point visual continuity checks.
    """
    base = Path(base_dir) if base_dir is not None else Path.cwd()
    char_reg = getattr(contract, "character_registry", {}) or {}
    out: dict[str, list[str]] = {}
    missing: list[str] = []

    def _resolve_one(raw: Path | str) -> Path | None:
        p = Path(str(raw))
        if p.is_file():
            return p.resolve()
        cand = base / p
        if cand.is_file():
            return cand.resolve()
        return None

    for cid, spec in char_reg.items():
        raw_p = str(getattr(spec, "reference_asset_path", "") or "").strip()
        resolved_list: list[str] = []
        if raw_p:
            hit = _resolve_one(raw_p)
            if hit is not None:
                resolved_list.append(str(hit))
            else:
                missing.append(f"{cid}:{raw_p}")
        for extra in (extra_refs_by_character or {}).get(cid, ()):
            hit = _resolve_one(extra)
            if hit is not None and str(hit) not in resolved_list:
                resolved_list.append(str(hit))
            elif hit is None and extra:
                missing.append(f"{cid}:{extra}")
        out[str(cid)] = resolved_list

    if strict and missing:
        raise FileNotFoundError(
            f"Missing registered character reference file(s) on disk: {missing}"
        )
    return out


def extract_visual_scores_from_atomic_reports(
    atomic_clip_reports: Mapping[str, Mapping[str, Any]],
    *,
    contract: Any = None,
    use_min_similarity: bool = True,
) -> tuple[dict[str, float], list[str]]:
    """Extract real per-shot visual continuity scores from `evaluate_atomic_clip_qc()` outputs.

    Reads `visual_multiframe.min_similarity` (or mean of `point_similarities` when
    `use_min_similarity=False`) without EVER substituting a fake fallback like `0.85`.
    Returns `(visual_scores_by_shot, missing_visual_shots)`.
    """
    scores: dict[str, float] = {}
    missing_shots: list[str] = []
    shots_with_chars: set[str] | None = None
    if contract is not None:
        shots_with_chars = {
            str(sh.shot_id)
            for sh in (getattr(contract, "shots", None) or [])
            if getattr(sh, "character_ids", None)
        }

    for sid, rep in atomic_clip_reports.items():
        vm = rep.get("visual_multiframe") if isinstance(rep, Mapping) else None
        score: float | None = None
        if isinstance(vm, Mapping):
            min_val = vm.get("min_score") if vm.get("min_score") is not None else vm.get("min_similarity")
            mean_val = vm.get("mean_score") if vm.get("mean_score") is not None else vm.get("mean_similarity")
            pts_raw = vm.get("frame_scores") if isinstance(vm.get("frame_scores"), list) else vm.get("point_similarities")
            start_val = vm.get("start_score") if vm.get("start_score") is not None else vm.get("start_similarity")
            mid_val = vm.get("mid_score") if vm.get("mid_score") is not None else vm.get("mid_similarity")
            end_val = vm.get("end_score") if vm.get("end_score") is not None else vm.get("end_similarity")
            pts = [float(x) for x in pts_raw if x is not None] if isinstance(pts_raw, list) and pts_raw else []
            anchor_vals = [float(v) for v in (start_val, mid_val, end_val) if v is not None]
            if use_min_similarity:
                cands: list[float] = []
                if min_val is not None:
                    cands.append(float(min_val))
                if pts:
                    cands.append(min(pts))
                if anchor_vals:
                    cands.append(min(anchor_vals))
                if cands:
                    score = min(cands)
            else:
                if mean_val is not None:
                    score = float(mean_val)
                elif pts:
                    score = sum(pts) / len(pts)
                elif anchor_vals:
                    score = sum(anchor_vals) / len(anchor_vals)
                elif min_val is not None:
                    score = float(min_val)

        if score is not None:
            scores[str(sid)] = round(score, 4)
        elif shots_with_chars is None or str(sid) in shots_with_chars:
            missing_shots.append(str(sid))

    return scores, missing_shots


def _canonical_speaker_base(speaker_id: str, speaker_aliases: Mapping[str, str] | None = None) -> str:
    if speaker_aliases:
        if speaker_id in speaker_aliases:
            return str(speaker_aliases[speaker_id]).strip().upper()
        if speaker_id.upper() in speaker_aliases:
            return str(speaker_aliases[speaker_id.upper()]).strip().upper()
    cleaned = re.sub(r"(?:_VO|_VOICE|_ADR|_NAR|_NARRATOR)$", "", str(speaker_id).strip(), flags=re.IGNORECASE)
    return (cleaned or str(speaker_id)).upper()


def audit_cast_voice_consistency(
    clips_by_speaker: Mapping[str, Sequence[Path | str]],
    *,
    speaker_aliases: Mapping[str, str] | None = None,
    min_voiceprint_similarity: float = 0.72,
    max_pitch_drift_semitones: float = 2.5,
    max_pitch_drift_hz: float = 20.0,
    min_cast_f0_cluster_span_hz: float = 8.0,
    max_vo_live_noise_floor_diff_db: float = 22.0,
    ffmpeg_bin: str | None = None,
) -> dict[str, Any]:
    """Wave 3/4.5 Cross-Clip Speaker Voiceprint, F0 Pitch, Register Separation & VO-vs-Live Acoustic Audit.

    Merges voice-over and on-screen IDs belonging to the same character (e.g. `CLARA` and
    `CLARA_VO`) via canonical base names, extracts 24-band spectral voiceprints + YIN F0 pitch +
    ambient noise floor from every clip/WAV, and flags:
    - `VOICE_TIMBRE_MISMATCH`: voiceprint cosine below threshold
    - `VOICE_PITCH_DRIFT`: F0 shift >= semitone or Hz limit
    - `VO_LIVE_ACOUSTIC_MISMATCH`: studio-dry TTS VO stem paired with noisy live room dialogue
    - `CAST_PITCH_BUCKET_COLLAPSE`: >= 3 distinct cast speakers compressed into the same narrow F0 band
    """
    from .postprod import find_ffmpeg
    from .speech_qc import (
        _compute_frame_features,
        _cosine_similarity,
        _decode_pcm_16k_mono,
        _estimate_f0_yin,
        extract_voiceprint,
    )

    ff = ffmpeg_bin or find_ffmpeg()
    grouped: dict[str, list[tuple[str, Path]]] = {}
    for raw_spk, paths in clips_by_speaker.items():
        base = _canonical_speaker_base(raw_spk, speaker_aliases)
        for p in paths:
            if p:
                grouped.setdefault(base, []).append((str(raw_spk), Path(p)))

    per_speaker: dict[str, dict[str, Any]] = {}
    issue_codes: list[str] = []
    issues: list[str] = []
    _vo_tag_re = re.compile(r"(?:_VO|_VOICE|_ADR|_NAR|_NARRATOR)$", re.IGNORECASE)

    for base_spk, entries in grouped.items():
        measured: list[dict[str, Any]] = []
        for orig_spk, clip_p in entries:
            pcm, ok_dec = _decode_pcm_16k_mono(clip_p, ff)
            if not ok_dec or len(pcm) < 320:
                continue
            feats = _compute_frame_features(pcm, sr=16000)
            fdb = feats["frame_db"]
            if len(fdb) == 0 or float(np.max(fdb)) <= -58.0:
                continue
            nf = float(np.percentile(fdb, 15))
            thr = max(-42.0, min(nf + 6.0, float(np.percentile(fdb, 90)) - 3.0))
            active_idx = np.where(fdb > thr)[0]
            if len(active_idx) == 0:
                active_idx = np.where(fdb > -55.0)[0]
            f0_hz = _estimate_f0_yin(pcm, active_idx, sr=16000, hop_len=feats["hop_len"], win_len=feats["win_len"])
            vp = extract_voiceprint(pcm, sr=16000)
            measured.append(
                {
                    "speaker_tag": orig_spk,
                    "is_vo_tag": bool(_vo_tag_re.search(orig_spk)),
                    "path": str(clip_p),
                    "name": clip_p.name,
                    "f0_hz": round(float(f0_hz), 2),
                    "noise_floor_db": round(nf, 2),
                    "voiceprint": vp,
                }
            )

        pair_reports: list[dict[str, Any]] = []
        spk_issues: list[str] = []
        spk_codes: list[str] = []

        for i in range(len(measured)):
            for j in range(i + 1, len(measured)):
                a, b = measured[i], measured[j]
                vp_sim = _cosine_similarity(a["voiceprint"], b["voiceprint"]) if (a["voiceprint"] and b["voiceprint"]) else 1.0
                f0_a, f0_b = float(a["f0_hz"]), float(b["f0_hz"])
                pitch_hz_diff = abs(f0_a - f0_b) if (f0_a > 0 and f0_b > 0) else 0.0
                pitch_semi = (
                    abs(12.0 * math.log2(max(f0_a, 1e-6) / max(f0_b, 1e-6)))
                    if (f0_a > 0 and f0_b > 0)
                    else 0.0
                )
                nf_diff = abs(float(a["noise_floor_db"]) - float(b["noise_floor_db"]))

                timbre_bad = bool(a["voiceprint"] and b["voiceprint"] and vp_sim < float(min_voiceprint_similarity))
                pitch_bad = bool(
                    f0_a > 0
                    and f0_b > 0
                    and (pitch_semi >= float(max_pitch_drift_semitones) or pitch_hz_diff >= float(max_pitch_drift_hz))
                )
                vo_live_mismatch = bool(
                    a["is_vo_tag"] != b["is_vo_tag"]
                    and nf_diff >= float(max_vo_live_noise_floor_diff_db)
                    and vp_sim < 0.96
                )

                pair_reports.append(
                    {
                        "clip_a": a["name"],
                        "clip_b": b["name"],
                        "tag_a": a["speaker_tag"],
                        "tag_b": b["speaker_tag"],
                        "voiceprint_similarity": round(float(vp_sim), 4),
                        "f0_a_hz": f0_a,
                        "f0_b_hz": f0_b,
                        "pitch_delta_hz": round(pitch_hz_diff, 2),
                        "pitch_delta_semitones": round(pitch_semi, 2),
                        "noise_floor_diff_db": round(nf_diff, 2),
                        "timbre_mismatch": timbre_bad,
                        "pitch_drift": pitch_bad,
                        "vo_live_acoustic_mismatch": vo_live_mismatch,
                    }
                )
                if timbre_bad:
                    spk_codes.append("VOICE_TIMBRE_MISMATCH")
                    spk_issues.append(
                        f"VOICE_TIMBRE_MISMATCH [{base_spk}]: '{a['name']}' ({a['speaker_tag']}) vs "
                        f"'{b['name']}' ({b['speaker_tag']}) voiceprint_sim={vp_sim:.3f} < {min_voiceprint_similarity:.2f}."
                    )
                if pitch_bad:
                    spk_codes.append("VOICE_PITCH_DRIFT")
                    spk_issues.append(
                        f"VOICE_PITCH_DRIFT [{base_spk}]: '{a['name']}' ({f0_a:.1f}Hz) vs "
                        f"'{b['name']}' ({f0_b:.1f}Hz), delta={pitch_hz_diff:.1f}Hz / {pitch_semi:.2f}st."
                    )
                if vo_live_mismatch:
                    spk_codes.append("VO_LIVE_ACOUSTIC_MISMATCH")
                    spk_issues.append(
                        f"VO_LIVE_ACOUSTIC_MISMATCH [{base_spk}]: '{a['name']}' ({a['speaker_tag']}, floor={a['noise_floor_db']:.1f}dB) vs "
                        f"'{b['name']}' ({b['speaker_tag']}, floor={b['noise_floor_db']:.1f}dB), diff={nf_diff:.1f}dB "
                        "(dry synthetic TTS VO vs live room dialogue)."
                    )

        dedup_spk_codes = list(dict.fromkeys(spk_codes))
        issue_codes.extend(dedup_spk_codes)
        issues.extend(spk_issues)
        per_speaker[base_spk] = {
            "status": "FAIL" if dedup_spk_codes else "PASS",
            "clips_measured": len(measured),
            "median_f0_hz": round(float(np.median([m["f0_hz"] for m in measured if m["f0_hz"] > 0])), 2)
            if any(m["f0_hz"] > 0 for m in measured)
            else 0.0,
            "issue_codes": dedup_spk_codes,
            "issues": spk_issues,
            "pairs": pair_reports,
        }

    # Cross-speaker register collapse check (prevents pitch-shifting >= 3 distinct cast members into one narrow F0 bucket)
    ranked_f0 = sorted(
        [(spk, float(info["median_f0_hz"])) for spk, info in per_speaker.items() if float(info["median_f0_hz"]) > 40.0],
        key=lambda x: x[1],
    )
    collapsed_groups: list[dict[str, Any]] = []
    if len(ranked_f0) >= 3 and float(min_cast_f0_cluster_span_hz) > 0.0:
        for i in range(len(ranked_f0) - 2):
            window = ranked_f0[i : i + 3]
            span_hz = window[-1][1] - window[0][1]
            if span_hz < float(min_cast_f0_cluster_span_hz):
                collapsed_groups.append(
                    {
                        "speakers": [w[0] for w in window],
                        "median_f0_hz": [w[1] for w in window],
                        "span_hz": round(span_hz, 2),
                    }
                )
    if collapsed_groups:
        issue_codes.append("CAST_PITCH_BUCKET_COLLAPSE")
        g0 = collapsed_groups[0]
        issues.append(
            f"CAST_PITCH_BUCKET_COLLAPSE: {len(g0['speakers'])} distinct cast speakers {g0['speakers']} "
            f"compressed into a {g0['span_hz']:.2f}Hz F0 band ({g0['median_f0_hz']}Hz < {min_cast_f0_cluster_span_hz:.1f}Hz) — "
            "causes voices to blur/merge across characters."
        )

    dedup_all_codes = list(dict.fromkeys(issue_codes))
    return {
        "ok": len(dedup_all_codes) == 0,
        "status": "FAIL" if dedup_all_codes else "PASS",
        "speakers_audited": list(per_speaker.keys()),
        "issue_codes": dedup_all_codes,
        "issues": issues,
        "collapsed_f0_groups": collapsed_groups,
        "per_speaker": per_speaker,
    }
