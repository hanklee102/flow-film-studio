"""Stage 08 — Layered Multimodal Visual + Dialogue Quality Control & Master Gate."""

from __future__ import annotations

from datetime import datetime, timezone
import importlib.util
from pathlib import Path
import re
import subprocess
import tempfile
from typing import Any, Callable

import numpy as np
from PIL import Image

from .db import DB
from .generation_engine import validate_clip_metadata
from .postprod import _popen_kwargs, find_ffmpeg
from .speech_qc import _token_recall, evaluate_clip_speech_qc
from .state_machine import can_transition
from .visual_qc import DEFAULT_MIN_MOTION_DELTA, DEFAULT_MIN_STEP_DELTA, evaluate_clip_motion_qc

__all__ = [
    "QCVerdict",
    "QCMasterGateError",
    "VISUAL_CRITERIA",
    "DIALOGUE_CRITERIA",
    "evaluate_visual_qc_v3",
    "evaluate_dialogue_qc_v3",
    "QCDecisionEngine",
    "can_include_in_master",
    "grant_qc_override",
    "filter_clips_for_master",
]

QCVerdict = str  # "PASS" | "WARN" | "FAIL" | "NEEDS_REVIEW"

VISUAL_CRITERIA: tuple[str, ...] = (
    "character_identity",
    "facial_stability",
    "costume_consistency",
    "object_consistency",
    "scene_continuity",
    "motion_quality",
    "temporal_flicker",
    "unwanted_deformation",
    "camera_movement",
    "shot_composition",
    "action_alignment",
)

DIALOGUE_CRITERIA: tuple[str, ...] = (
    "missing_dialogue",
    "wrong_dialogue",
    "stray_speech",
    "speaker_identity",
    "pronunciation",
    "voice_consistency",
    "dialogue_timing",
    "lip_synchronization",
)

_SYSTEM_ACTORS: frozenset[str] = frozenset({"system", "pipeline", "auto", "worker", "bot"})

_DYNAMIC_ACTION_TOKENS: tuple[str, ...] = (
    "walk",
    "run",
    "turn",
    "reach",
    "grab",
    "open",
    "close",
    "step",
    "stand",
    "sit",
    "nod",
    "shake",
    "move",
    "point",
    "pick",
    "đi",
    "chạy",
    "bước",
    "quay",
    "cầm",
    "nắm",
    "mở",
    "đứng",
    "ngồi",
    "gật",
    "lắc",
    "chỉ",
    "vung",
    "nhìn quanh",
)


class QCMasterGateError(RuntimeError):
    """Raised when a FAIL or unapproved clip attempts to enter master assembly."""


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _extract_dense_gray_frames(
    clip_path: Path,
    duration_sec: float,
    ffmpeg_bin: str,
    *,
    max_frames: int = 24,
) -> list[np.ndarray]:
    """Extract evenly spaced tiny grayscale PNG frames via one fast FFmpeg invocation."""
    if duration_sec <= 0.1:
        return []
    target_fps = min(8.0, max(2.0, float(max_frames) / max(duration_sec, 0.5)))
    frames: list[np.ndarray] = []
    kw = _popen_kwargs()
    with tempfile.TemporaryDirectory(prefix="mqc_") as tmp:
        tmp_dir = Path(tmp)
        pattern = str(tmp_dir / "f_%03d.png")
        cmd = [
            ffmpeg_bin,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(clip_path),
            "-vf",
            f"fps={target_fps:.3f},scale=160:-2",
            "-frames:v",
            str(max_frames),
            pattern,
        ]
        try:
            subprocess.run(cmd, timeout=30, check=False, **kw)
        except Exception:
            return []
        for fp in sorted(tmp_dir.glob("f_*.png")):
            try:
                frames.append(np.array(Image.open(fp).convert("L"), dtype=np.float32))
            except Exception:
                continue
    return frames


def _detect_black_segments(clip_path: Path, ffmpeg_bin: str) -> list[dict[str, float]]:
    """Run FFmpeg blackdetect to catch unintentional black frame spans >= 0.12s."""
    cmd = [
        ffmpeg_bin,
        "-hide_banner",
        "-nostdin",
        "-i",
        str(clip_path),
        "-vf",
        "blackdetect=d=0.12:pix_th=0.08",
        "-an",
        "-f",
        "null",
        "-",
    ]
    kw = _popen_kwargs()
    kw["text"] = True
    kw["encoding"] = "utf-8"
    kw["errors"] = "ignore"
    try:
        proc = subprocess.run(cmd, timeout=30, check=False, **kw)
    except Exception:
        return []
    txt = (proc.stderr or "") + "\n" + (proc.stdout or "")
    segments: list[dict[str, float]] = []
    for m in re.finditer(
        r"black_start:([0-9.]+)\s+black_end:([0-9.]+)\s+black_duration:([0-9.]+)",
        txt,
    ):
        segments.append(
            {
                "start": round(float(m.group(1)), 3),
                "end": round(float(m.group(2)), 3),
                "duration": round(float(m.group(3)), 3),
            }
        )
    return segments


def _detect_scene_cut_spikes(clip_path: Path, ffmpeg_bin: str) -> list[float]:
    """Detect abrupt frame-to-frame scene cuts or deformation glitches across every frame."""
    cmd = [
        ffmpeg_bin,
        "-hide_banner",
        "-nostdin",
        "-i",
        str(clip_path),
        "-vf",
        r"select=gt(scene\,0.35),showinfo",
        "-an",
        "-f",
        "null",
        "-",
    ]
    kw = _popen_kwargs()
    kw["text"] = True
    kw["encoding"] = "utf-8"
    kw["errors"] = "ignore"
    try:
        proc = subprocess.run(cmd, timeout=30, check=False, **kw)
    except Exception:
        return []
    txt = (proc.stderr or "") + "\n" + (proc.stdout or "")
    return [round(float(m.group(1)), 3) for m in re.finditer(r"pts_time:([0-9.]+)", txt)]


def _hist_correlation(a: np.ndarray, b: np.ndarray) -> float:
    ha, _ = np.histogram(a, bins=32, range=(0.0, 256.0))
    hb, _ = np.histogram(b, bins=32, range=(0.0, 256.0))
    va = ha.astype(np.float64) - float(np.mean(ha))
    vb = hb.astype(np.float64) - float(np.mean(hb))
    denom = float(np.linalg.norm(va) * np.linalg.norm(vb))
    if denom < 1e-9:
        return 1.0
    return float(np.clip(np.dot(va, vb) / denom, -1.0, 1.0))


def _record_unverified(
    checks: dict[str, dict[str, Any]],
    unverified_checks: list[str],
    unverified_details: dict[str, str],
    name: str,
    reason: str,
    *,
    category: str = "semantic",
) -> None:
    checks[name] = {
        "status": "unverified",
        "verified": False,
        "passed": None,
        "category": category,
        "reason": reason,
    }
    if name not in unverified_checks:
        unverified_checks.append(name)
    unverified_details[name] = reason


def evaluate_visual_qc_v3(
    clip_path: Path | str,
    *,
    expected_duration_sec: float | None = None,
    expected_width: int | None = None,
    expected_height: int | None = None,
    expected_aspect_ratio: str | None = None,
    expected_action: str = "",
    expected_camera_movement: str = "",
    movement_id: str | None = None,
    planned_static: bool = False,
    mobile_staging: bool = False,
    reference_images: list[Path | str] | None = None,
    vlm_inspector: Callable[..., dict[str, Any]] | None = None,
    min_motion_delta: float = DEFAULT_MIN_MOTION_DELTA,
    min_step_delta: float = DEFAULT_MIN_STEP_DELTA,
    num_samples: int = 5,
    ffmpeg_bin: str | None = None,
    ffprobe_bin: str | None = None,
    is_mock: bool = False,
) -> dict[str, Any]:
    """Layered Stage 08 Visual QC using legacy motion signal + flicker/spike/black/metadata checks.

    Never relies solely on pixel-motion delta, and explicitly lists any semantic checks
    (character identity, facial stability, costume, etc.) in `unverified_checks` when
    a VLM inspector is unavailable.
    """
    p = Path(clip_path)
    ff = ffmpeg_bin or find_ffmpeg()
    checks: dict[str, dict[str, Any]] = {}
    objective_failures: list[str] = []
    subjective_notes: list[str] = []
    warnings: list[str] = []
    unverified_checks: list[str] = []
    unverified_details: dict[str, str] = {}

    probe = validate_clip_metadata(
        p,
        expected_duration_sec=None,  # checked explicitly below with fine-grained reasons
        min_duration_sec=0.2,
        require_audio=False,
        ffprobe_bin=ffprobe_bin,
        ffmpeg_bin=ff,
    )
    if not probe.get("valid"):
        err = str(probe.get("error") or f"Clip unreadable or missing: {p}")
        objective_failures.append(f"media_integrity:{err}")
        checks["media_integrity"] = {"status": "fail", "verified": True, "passed": False, "category": "technical", "reason": err}
        for crit in VISUAL_CRITERIA:
            _record_unverified(checks, unverified_checks, unverified_details, crit, "Skipped because clip file failed integrity/FFprobe probe")
        return {
            "passed": False,
            "technical_passed": False,
            "score": 0.0,
            "checks": checks,
            "objective_failures": objective_failures,
            "subjective_notes": subjective_notes,
            "warnings": warnings,
            "unverified_checks": unverified_checks,
            "unverified_details": unverified_details,
            "motion_signal": {"passed": False, "motion_delta": 0.0, "status": "missing"},
            "probe": probe,
        }

    actual_dur = float(probe.get("duration_sec") or 0.0)
    actual_w = int(probe.get("width") or 0)
    actual_h = int(probe.get("height") or 0)

    # 1. Preserve legacy evaluate_clip_motion_qc as ONE signal (never sole conclusion!)
    # P5.5 F-C5: Forward planned_static / movement_id / mobile_staging so locked_off_static shots aren't false-failed.
    eff_move_hint = str(movement_id or expected_camera_movement or "").strip() or None
    motion_signal = evaluate_clip_motion_qc(
        p,
        min_motion_delta=min_motion_delta,
        min_step_delta=min_step_delta,
        expected_duration_sec=expected_duration_sec,
        num_samples=num_samples,
        ffmpeg_bin=ff,
        movement_id=eff_move_hint,
        planned_static=planned_static,
        mobile_staging=mobile_staging,
    )
    motion_delta = float(motion_signal.get("motion_delta") or 0.0)
    if is_mock and not motion_signal.get("passed"):
        checks["motion_quality"] = {
            "status": "warn",
            "verified": True,
            "passed": True,
            "category": "technical",
            "motion_delta": motion_delta,
            "reason": f"Mock stillimage clip has low motion_delta={motion_delta:.2f} (expected in mock mode)",
        }
        subjective_notes.append("Mock clip uses static frame; real Veo clip requires motion_delta >= 10.0.")
    elif not motion_signal.get("passed"):
        reason = str(motion_signal.get("reason") or "static_risk")
        checks["motion_quality"] = {
            "status": "fail",
            "verified": True,
            "passed": False,
            "category": "technical",
            "motion_delta": motion_delta,
            "reason": reason,
        }
        objective_failures.append(f"motion_quality:{reason}")
    else:
        checks["motion_quality"] = {
            "status": "pass",
            "verified": True,
            "passed": True,
            "category": "technical",
            "motion_delta": motion_delta,
            "reason": str(motion_signal.get("reason") or "ok"),
        }

    # 2. Extract dense frames for temporal flicker, cut/deformation spikes, and black frames
    dense_frames = _extract_dense_gray_frames(p, actual_dur, ff, max_frames=24)
    black_segments = _detect_black_segments(p, ff)

    dark_frame_indices: list[int] = []
    lumas: list[float] = []
    for idx, fr in enumerate(dense_frames):
        mean_l = float(np.mean(fr))
        p95_l = float(np.percentile(fr, 95))
        lumas.append(mean_l)
        if mean_l < 10.0 and p95_l < 22.0:
            dark_frame_indices.append(idx)

    if black_segments or len(dark_frame_indices) >= 2 or (len(dense_frames) > 0 and len(dark_frame_indices) == len(dense_frames)):
        bf_reason = (
            f"Unintentional black frames detected (blackdetect={black_segments}, dark_samples={len(dark_frame_indices)}/{len(dense_frames)})"
        )
        checks["black_frames"] = {
            "status": "fail",
            "verified": True,
            "passed": False,
            "category": "technical",
            "black_segments": black_segments,
            "dark_sample_count": len(dark_frame_indices),
            "reason": bf_reason,
        }
        objective_failures.append(f"black_frames:{bf_reason}")
    else:
        checks["black_frames"] = {
            "status": "pass",
            "verified": True,
            "passed": True,
            "category": "technical",
            "black_segments": [],
            "dark_sample_count": len(dark_frame_indices),
            "reason": "No black frame defects detected",
        }

    # 3. Temporal flicker check (oscillating luminance sign reversals across non-flat steps)
    flicker_reversals = 0
    max_d2l = 0.0
    if len(lumas) >= 4:
        dl = np.diff(np.asarray(lumas, dtype=np.float32))
        d2l = np.diff(np.asarray(lumas, dtype=np.float32), n=2)
        max_d2l = float(np.max(np.abs(d2l))) if len(d2l) > 0 else 0.0
        significant_dl = [float(d) for d in dl if abs(float(d)) >= 12.0]
        for i in range(len(significant_dl) - 1):
            if significant_dl[i] * significant_dl[i + 1] < 0:
                flicker_reversals += 1

    if flicker_reversals >= 3:
        fl_reason = f"Temporal brightness flicker detected ({flicker_reversals} rapid luma reversals, max_d2L={max_d2l:.1f})"
        checks["temporal_flicker"] = {
            "status": "fail",
            "verified": True,
            "passed": False,
            "category": "technical",
            "reversals": flicker_reversals,
            "max_d2l": round(max_d2l, 2),
            "reason": fl_reason,
        }
        objective_failures.append(f"temporal_flicker:{fl_reason}")
    elif flicker_reversals == 2 and max_d2l >= 30.0:
        fl_warn = f"Moderate brightness oscillation ({flicker_reversals} reversals, max_d2L={max_d2l:.1f})"
        checks["temporal_flicker"] = {
            "status": "warn",
            "verified": True,
            "passed": True,
            "category": "technical",
            "reversals": flicker_reversals,
            "max_d2l": round(max_d2l, 2),
            "reason": fl_warn,
        }
        warnings.append(fl_warn)
    else:
        checks["temporal_flicker"] = {
            "status": "pass",
            "verified": True,
            "passed": True,
            "category": "technical",
            "reversals": flicker_reversals,
            "max_d2l": round(max_d2l, 2),
            "reason": "Luminance progression temporally stable",
        }

    # 4. Inter-frame cut / unwanted deformation spike check
    consec_mads: list[float] = []
    min_corr = 1.0
    if len(dense_frames) >= 3:
        for i in range(len(dense_frames) - 1):
            mad = float(np.mean(np.abs(dense_frames[i + 1] - dense_frames[i])))
            consec_mads.append(round(mad, 2))
            corr = _hist_correlation(dense_frames[i], dense_frames[i + 1])
            if corr < min_corr:
                min_corr = corr

    med_mad = float(np.median(consec_mads)) if consec_mads else 0.0
    max_mad = max(consec_mads) if consec_mads else 0.0
    spike_ratio = max_mad / max(med_mad, 3.0) if consec_mads else 1.0
    cut_spikes = _detect_scene_cut_spikes(p, ff)

    if bool(cut_spikes) or (max_mad >= 52.0 and (spike_ratio >= 3.5 or min_corr < 0.35)):
        def_reason = (
            f"Inter-frame cut or deformation spike detected (cut_spikes={cut_spikes[:6]}, "
            f"max_mad={max_mad:.1f}, median_mad={med_mad:.1f}, spike_ratio={spike_ratio:.2f}, min_hist_corr={min_corr:.2f})"
        )
        checks["unwanted_deformation"] = {
            "status": "fail",
            "verified": True,
            "passed": False,
            "category": "technical",
            "cut_spike_times": cut_spikes,
            "max_mad": round(max_mad, 2),
            "median_mad": round(med_mad, 2),
            "spike_ratio": round(spike_ratio, 2),
            "min_hist_corr": round(min_corr, 3),
            "reason": def_reason,
        }
        objective_failures.append(f"unwanted_deformation:{def_reason}")
    else:
        checks["unwanted_deformation"] = {
            "status": "pass",
            "verified": True,
            "passed": True,
            "category": "technical",
            "cut_spike_times": [],
            "max_mad": round(max_mad, 2),
            "median_mad": round(med_mad, 2),
            "spike_ratio": round(spike_ratio, 2),
            "min_hist_corr": round(min_corr, 3),
            "reason": "No abrupt inter-frame jump cut or morph spike detected",
        }

    # 5. Duration match check
    if expected_duration_sec is not None and float(expected_duration_sec) > 0:
        exp_d = float(expected_duration_sec)
        delta_d = abs(actual_dur - exp_d)
        if actual_dur < exp_d * 0.5 or delta_d > max(2.5, exp_d * 0.5):
            d_reason = f"Duration mismatch: actual {actual_dur:.2f}s vs expected {exp_d:.2f}s"
            checks["duration_match"] = {
                "status": "fail",
                "verified": True,
                "passed": False,
                "category": "technical",
                "actual_sec": actual_dur,
                "expected_sec": exp_d,
                "reason": d_reason,
            }
            objective_failures.append(f"duration_match:{d_reason}")
        elif delta_d > 1.2:
            d_warn = f"Minor duration drift: actual {actual_dur:.2f}s vs expected {exp_d:.2f}s"
            checks["duration_match"] = {
                "status": "warn",
                "verified": True,
                "passed": True,
                "category": "technical",
                "actual_sec": actual_dur,
                "expected_sec": exp_d,
                "reason": d_warn,
            }
            warnings.append(d_warn)
        else:
            checks["duration_match"] = {
                "status": "pass",
                "verified": True,
                "passed": True,
                "category": "technical",
                "actual_sec": actual_dur,
                "expected_sec": exp_d,
                "reason": f"Duration {actual_dur:.2f}s matches {exp_d:.2f}s",
            }
    else:
        checks["duration_match"] = {
            "status": "pass",
            "verified": True,
            "passed": True,
            "category": "technical",
            "actual_sec": actual_dur,
            "reason": f"Positive duration {actual_dur:.2f}s",
        }

    # 6. Resolution & aspect ratio match check
    res_check = validate_clip_metadata(
        p,
        expected_width=expected_width,
        expected_height=expected_height,
        expected_aspect_ratio=expected_aspect_ratio,
        ffprobe_bin=ffprobe_bin,
        ffmpeg_bin=ff,
    )
    if not res_check.get("valid"):
        r_reason = str(res_check.get("error") or "Resolution/aspect-ratio mismatch")
        checks["resolution_aspect_match"] = {
            "status": "fail",
            "verified": True,
            "passed": False,
            "category": "technical",
            "width": actual_w,
            "height": actual_h,
            "reason": r_reason,
        }
        objective_failures.append(f"resolution_aspect_match:{r_reason}")
    else:
        checks["resolution_aspect_match"] = {
            "status": "pass",
            "verified": True,
            "passed": True,
            "category": "technical",
            "width": actual_w,
            "height": actual_h,
            "reason": f"{actual_w}x{actual_h} matches target geometry",
        }

    # 7. Action alignment & camera movement heuristics + optional VLM semantic checks
    semantic_criteria = (
        "character_identity",
        "facial_stability",
        "costume_consistency",
        "object_consistency",
        "scene_continuity",
        "shot_composition",
    )
    vlm_results: dict[str, Any] = {}
    if vlm_inspector is not None:
        try:
            vlm_results = vlm_inspector(
                clip_path=p,
                reference_images=reference_images or [],
                expected_action=expected_action,
                expected_camera_movement=expected_camera_movement,
            ) or {}
        except Exception as exc:
            subjective_notes.append(f"VLM inspector raised error: {exc}")
            vlm_results = {}

    # Action alignment
    act_vlm = vlm_results.get("action_alignment") if isinstance(vlm_results, dict) else None
    if isinstance(act_vlm, dict) and "passed" in act_vlm:
        act_ok = bool(act_vlm["passed"])
        checks["action_alignment"] = {
            "status": "pass" if act_ok else "fail",
            "verified": True,
            "passed": act_ok,
            "category": "semantic",
            "reason": str(act_vlm.get("reason") or ""),
        }
        if not act_ok:
            objective_failures.append(f"action_alignment:{act_vlm.get('reason', 'mismatch')}")
    else:
        low_act = str(expected_action or "").lower()
        needs_motion = any(tok in low_act for tok in _DYNAMIC_ACTION_TOKENS)
        if needs_motion and not is_mock and motion_delta < 3.0:
            a_reason = f"Expected dynamic action '{expected_action[:80]}' but clip is effectively static (motion_delta={motion_delta:.2f})"
            checks["action_alignment"] = {
                "status": "fail",
                "verified": True,
                "passed": False,
                "category": "technical",
                "reason": a_reason,
            }
            objective_failures.append(f"action_alignment:{a_reason}")
        else:
            _record_unverified(
                checks,
                unverified_checks,
                unverified_details,
                "action_alignment",
                "VLM action recognition unavailable; only coarse motion-energy heuristic verified",
                category="semantic",
            )

    # Camera movement
    cam_vlm = vlm_results.get("camera_movement") if isinstance(vlm_results, dict) else None
    if isinstance(cam_vlm, dict) and "passed" in cam_vlm:
        cam_ok = bool(cam_vlm["passed"])
        checks["camera_movement"] = {
            "status": "pass" if cam_ok else "warn",
            "verified": True,
            "passed": cam_ok,
            "category": "artistic",
            "reason": str(cam_vlm.get("reason") or ""),
        }
        if not cam_ok:
            subjective_notes.append(f"Camera movement note: {cam_vlm.get('reason', 'differs from brief')}")
    else:
        _record_unverified(
            checks,
            unverified_checks,
            unverified_details,
            "camera_movement",
            "Optical-flow/VLM camera trajectory verification unavailable",
            category="artistic",
        )

    # Remaining 6 semantic/artistic criteria
    for crit in semantic_criteria:
        c_res = vlm_results.get(crit) if isinstance(vlm_results, dict) else None
        if isinstance(c_res, dict) and "passed" in c_res:
            ok_c = bool(c_res["passed"])
            severity = str(c_res.get("severity") or ("fail" if not ok_c else "pass")).lower()
            checks[crit] = {
                "status": "pass" if ok_c else ("warn" if severity == "warn" else "fail"),
                "verified": True,
                "passed": ok_c,
                "category": "artistic" if crit == "shot_composition" else "semantic",
                "reason": str(c_res.get("reason") or ""),
            }
            if not ok_c:
                msg = f"{crit}:{c_res.get('reason', 'mismatch')}"
                if severity == "warn" or crit == "shot_composition":
                    subjective_notes.append(msg)
                    warnings.append(msg)
                else:
                    objective_failures.append(msg)
        else:
            _record_unverified(
                checks,
                unverified_checks,
                unverified_details,
                crit,
                f"VLM semantic inspection unavailable for '{crit}' (cannot verify identity/continuity from pixel statistics alone)",
                category="artistic" if crit == "shot_composition" else "semantic",
            )

    technical_passed = len(objective_failures) == 0
    score = 92.0 if technical_passed else 32.0
    if technical_passed:
        score -= min(18.0, 2.5 * len(warnings) + 0.8 * len(unverified_checks))
    else:
        score = max(0.0, score - 8.0 * max(0, len(objective_failures) - 1))

    return {
        "passed": technical_passed,
        "technical_passed": technical_passed,
        "score": round(max(0.0, min(100.0, score)), 1),
        "checks": checks,
        "objective_failures": objective_failures,
        "subjective_notes": subjective_notes,
        "warnings": warnings,
        "unverified_checks": unverified_checks,
        "unverified_details": unverified_details,
        "motion_signal": motion_signal,
        "probe": probe,
    }


def evaluate_dialogue_qc_v3(
    clip_path: Path | str,
    expected_lines: list[dict[str, Any]] | None = None,
    *,
    expected_gender: str = "",
    speaker_name: str = "",
    character_voiceprints: dict[str, list[float]] | None = None,
    asr_mode: str = "acoustic",
    expected_duration_sec: float | None = None,
    expected_dialogue_window: tuple[float, float] | None = None,
    lip_sync_verifier: Callable[..., dict[str, Any]] | None = None,
    asr_transcriber: Callable[[Path], tuple[str, bool]] | None = None,
    is_mock: bool = False,
    ffmpeg_bin: str | None = None,
    ffprobe_bin: str | None = None,
) -> dict[str, Any]:
    """Layered Stage 08 Dialogue QC covering all 8 criteria & explicit unverified_checks."""
    p = Path(clip_path)
    ff = ffmpeg_bin or find_ffmpeg()

    expected_text = " ".join(
        str(ln.get("text") or "").strip()
        for ln in (expected_lines or [])
        if isinstance(ln, dict) and str(ln.get("text") or "").strip()
    ).strip()
    is_spoken_shot = bool(expected_lines and expected_text)

    checks: dict[str, dict[str, Any]] = {}
    objective_failures: list[str] = []
    subjective_notes: list[str] = []
    warnings: list[str] = []
    unverified_checks: list[str] = []
    unverified_details: dict[str, str] = {}

    requested_asr = str(asr_mode or "acoustic").strip().lower()
    fw_spec_available = importlib.util.find_spec("faster_whisper") is not None

    # Use legacy speech_qc as acoustic + optional ASR engine, without letting it hide unavailable ASR
    effective_speech_asr_mode = (
        "faster_whisper"
        if (requested_asr == "faster_whisper" and asr_transcriber is None and fw_spec_available and not is_mock)
        else "acoustic"
    )
    speech_res = evaluate_clip_speech_qc(
        p,
        expected_lines,
        expected_gender=expected_gender,
        speaker_name=speaker_name,
        character_voiceprints=character_voiceprints,
        asr_mode=effective_speech_asr_mode,
        is_mock=is_mock,
        ffmpeg_bin=ff,
    )

    probe = validate_clip_metadata(p, min_duration_sec=0.1, ffprobe_bin=ffprobe_bin, ffmpeg_bin=ff)
    clip_dur = float(probe.get("duration_sec") or 0.0) if probe.get("valid") else 0.0
    reason = str(speech_res.get("reason") or "")
    voiced_sec = float(speech_res.get("voiced_sec") or 0.0)
    f0_hz = float(speech_res.get("f0_hz") or 0.0)
    voice_sim = float(speech_res.get("voice_sim") if speech_res.get("voice_sim") is not None else 1.0)
    speech_span = list(speech_res.get("speech_span") or [0.0, 0.0])

    if not is_spoken_shot:
        # Silent / Reaction shot: stray_speech is key check
        checks["missing_dialogue"] = {
            "status": "not_applicable",
            "verified": True,
            "passed": True,
            "category": "technical",
            "reason": "No spoken dialogue expected for this shot",
        }
        checks["wrong_dialogue"] = {
            "status": "not_applicable",
            "verified": True,
            "passed": True,
            "category": "technical",
            "reason": "No spoken dialogue expected for this shot",
        }
        if speech_res.get("stray_speech"):
            stray_msg = f"Stray vocal-band speech detected on silent shot (voiced={voiced_sec:.2f}s)"
            checks["stray_speech"] = {
                "status": "warn",
                "verified": True,
                "passed": True,
                "category": "technical",
                "reason": stray_msg,
            }
            warnings.append(stray_msg)
            subjective_notes.append("Stray speech candidate for post-production attenuation/burial.")
        else:
            checks["stray_speech"] = {
                "status": "pass",
                "verified": True,
                "passed": True,
                "category": "technical",
                "reason": "No stray speech detected",
            }
        for crit in ("speaker_identity", "pronunciation", "voice_consistency", "lip_synchronization"):
            checks[crit] = {
                "status": "not_applicable",
                "verified": True,
                "passed": True,
                "category": "technical",
                "reason": "Silent shot (no dialogue line expected)",
            }
        checks["dialogue_timing"] = {
            "status": "pass",
            "verified": True,
            "passed": True,
            "category": "technical",
            "reason": "No dialogue timing window required for silent shot",
        }

        technical_passed = True
        return {
            "passed": technical_passed,
            "technical_passed": technical_passed,
            "qa_score": float(speech_res.get("qa_score") or 98.0),
            "checks": checks,
            "objective_failures": objective_failures,
            "subjective_notes": subjective_notes,
            "warnings": warnings,
            "unverified_checks": unverified_checks,
            "unverified_details": unverified_details,
            "speech_qc": speech_res,
        }

    # Spoken dialogue shot — evaluate all 8 criteria explicitly
    # 1. missing_dialogue
    if reason == "no_speech":
        md_reason = f"Missing expected spoken dialogue (voiced={voiced_sec:.2f}s, rms={speech_res.get('rms_dbfs')}dBFS)"
        checks["missing_dialogue"] = {
            "status": "fail",
            "verified": True,
            "passed": False,
            "category": "technical",
            "reason": md_reason,
        }
        objective_failures.append(f"missing_dialogue:{md_reason}")
    else:
        checks["missing_dialogue"] = {
            "status": "pass",
            "verified": True,
            "passed": True,
            "category": "technical",
            "voiced_sec": voiced_sec,
            "reason": f"Spoken vocal activity detected ({voiced_sec:.2f}s)",
        }

    # 2. stray_speech
    checks["stray_speech"] = {
        "status": "pass",
        "verified": True,
        "passed": True,
        "category": "technical",
        "reason": "Speech activity aligns with spoken-shot expectation",
    }

    # 3. speaker_identity
    has_ref_vp = bool(
        speaker_name
        and isinstance(character_voiceprints, dict)
        and any(str(k).strip().lower() == speaker_name.strip().lower() and v for k, v in character_voiceprints.items())
    )
    if reason == "gender_pitch_mismatch":
        si_reason = f"Speaker gender/pitch mismatch: F0={f0_hz:.1f}Hz vs expected_gender='{expected_gender}'"
        checks["speaker_identity"] = {
            "status": "fail",
            "verified": True,
            "passed": False,
            "category": "technical",
            "f0_hz": f0_hz,
            "reason": si_reason,
        }
        objective_failures.append(f"speaker_identity:{si_reason}")
    elif is_mock:
        _record_unverified(
            checks,
            unverified_checks,
            unverified_details,
            "speaker_identity",
            "Mock mode skips speaker gender/voiceprint identity verification",
            category="technical",
        )
    elif (expected_gender and f0_hz > 0.0) or (has_ref_vp and reason != "no_speech"):
        if has_ref_vp and reason == "voice_drift":
            si_reason = f"Speaker identity drift against voiceprint (sim={voice_sim:.3f} < 0.65)"
            checks["speaker_identity"] = {
                "status": "fail",
                "verified": True,
                "passed": False,
                "category": "technical",
                "voice_sim": voice_sim,
                "reason": si_reason,
            }
            objective_failures.append(f"speaker_identity:{si_reason}")
        else:
            checks["speaker_identity"] = {
                "status": "pass",
                "verified": True,
                "passed": True,
                "category": "technical",
                "f0_hz": f0_hz,
                "voice_sim": voice_sim,
                "reason": f"Pitch F0={f0_hz:.1f}Hz and voiceprint checks plausible",
            }
    else:
        _record_unverified(
            checks,
            unverified_checks,
            unverified_details,
            "speaker_identity",
            "Insufficient reference metadata (no expected_gender or reference voiceprint) to verify speaker identity",
            category="technical",
        )

    # 4. voice_consistency
    if is_mock:
        _record_unverified(
            checks,
            unverified_checks,
            unverified_details,
            "voice_consistency",
            "Mock mode skips cross-shot voiceprint drift verification",
            category="technical",
        )
    elif has_ref_vp and reason != "no_speech":
        if reason == "voice_drift" or voice_sim < 0.65:
            vc_reason = f"Voice timbre drift detected (cosine_sim={voice_sim:.3f} < 0.65)"
            checks["voice_consistency"] = {
                "status": "fail",
                "verified": True,
                "passed": False,
                "category": "technical",
                "voice_sim": voice_sim,
                "reason": vc_reason,
            }
            objective_failures.append(f"voice_consistency:{vc_reason}")
        elif voice_sim < 0.78:
            vc_warn = f"Borderline voice similarity (cosine_sim={voice_sim:.3f})"
            checks["voice_consistency"] = {
                "status": "warn",
                "verified": True,
                "passed": True,
                "category": "artistic",
                "voice_sim": voice_sim,
                "reason": vc_warn,
            }
            warnings.append(vc_warn)
            subjective_notes.append(vc_warn)
        else:
            checks["voice_consistency"] = {
                "status": "pass",
                "verified": True,
                "passed": True,
                "category": "technical",
                "voice_sim": voice_sim,
                "reason": f"Voiceprint cosine_sim={voice_sim:.3f} consistent with character baseline",
            }
    else:
        _record_unverified(
            checks,
            unverified_checks,
            unverified_details,
            "voice_consistency",
            "No baseline character voiceprint available to verify cross-shot voice consistency",
            category="technical",
        )

    # 5. dialogue_timing
    if reason == "no_speech":
        checks["dialogue_timing"] = {
            "status": "fail",
            "verified": True,
            "passed": False,
            "category": "technical",
            "speech_span": speech_span,
            "reason": "No speech window present to align timing",
        }
    else:
        sp_start, sp_end = float(speech_span[0]), float(speech_span[1])
        timing_warnings: list[str] = []
        if clip_dur > 0.5 and sp_end >= clip_dur - 0.04:
            timing_warnings.append(f"Speech extends right to clip end ({sp_end:.2f}s / {clip_dur:.2f}s), risk of clipped syllable")
        if expected_dialogue_window is not None:
            exp_s, exp_e = float(expected_dialogue_window[0]), float(expected_dialogue_window[1])
            if sp_start > exp_s + 1.0 or sp_end > exp_e + 0.75:
                timing_warnings.append(
                    f"Speech span [{sp_start:.2f}s, {sp_end:.2f}s] drifts from expected [{exp_s:.2f}s, {exp_e:.2f}s]"
                )
        if expected_duration_sec is not None and len(expected_text.split()) / 2.5 > max(0.5, float(expected_duration_sec) - 0.5):
            timing_warnings.append("Script line word count is tight for target shot duration")
        if timing_warnings:
            msg = "; ".join(timing_warnings)
            checks["dialogue_timing"] = {
                "status": "warn",
                "verified": True,
                "passed": True,
                "category": "technical",
                "speech_span": speech_span,
                "reason": msg,
            }
            warnings.append(msg)
        else:
            checks["dialogue_timing"] = {
                "status": "pass",
                "verified": True,
                "passed": True,
                "category": "technical",
                "speech_span": speech_span,
                "reason": f"Speech span [{sp_start:.2f}s, {sp_end:.2f}s] fits cleanly inside clip",
            }

    # 6 & 7. wrong_dialogue & pronunciation (ASR verification)
    transcript = str(speech_res.get("transcript") or "")
    text_recall = float(speech_res.get("text_recall") if speech_res.get("text_recall") is not None else 0.0)
    asr_verified = False

    if is_mock:
        asr_unavail_reason = "Mock mode skips faster_whisper ASR transcript and pronunciation checks"
    elif asr_transcriber is not None:
        try:
            tr_text, ok_tr = asr_transcriber(p)
            if ok_tr:
                asr_verified = True
                transcript = str(tr_text or "").strip()
                text_recall = _token_recall(expected_text, transcript)
            else:
                asr_unavail_reason = "Injected ASR transcriber returned unavailable"
        except Exception as exc:
            asr_unavail_reason = f"ASR transcriber failed: {exc}"
    elif requested_asr != "faster_whisper":
        asr_unavail_reason = (
            f"ASR verification skipped because asr_mode='{requested_asr}' (acoustic-only mode); "
            "spoken wording and pronunciation cannot be verified without faster_whisper"
        )
    elif not fw_spec_available:
        asr_unavail_reason = "faster_whisper package is not installed; cannot verify spoken wording or pronunciation"
    elif reason == "wrong_text" or bool(transcript.strip()):
        asr_verified = True
    else:
        asr_unavail_reason = "faster_whisper ASR model unavailable or failed to transcribe clip audio"

    if asr_verified:
        if not transcript.strip() or text_recall < 0.40:
            wd_reason = f"Spoken dialogue mismatch (ASR recall={text_recall:.2f}, transcript={transcript!r})"
            checks["wrong_dialogue"] = {
                "status": "fail",
                "verified": True,
                "passed": False,
                "category": "technical",
                "transcript": transcript,
                "text_recall": round(text_recall, 3),
                "reason": wd_reason,
            }
            checks["pronunciation"] = {
                "status": "fail",
                "verified": True,
                "passed": False,
                "category": "technical",
                "reason": wd_reason,
            }
            objective_failures.append(f"wrong_dialogue:{wd_reason}")
        elif text_recall < 0.72:
            wd_warn = f"Partial dialogue token recall ({text_recall:.2f}); verify wording & pronunciation"
            checks["wrong_dialogue"] = {
                "status": "warn",
                "verified": True,
                "passed": True,
                "category": "technical",
                "transcript": transcript,
                "text_recall": round(text_recall, 3),
                "reason": wd_warn,
            }
            checks["pronunciation"] = {
                "status": "warn",
                "verified": True,
                "passed": True,
                "category": "artistic",
                "reason": wd_warn,
            }
            warnings.append(wd_warn)
            subjective_notes.append(wd_warn)
        else:
            checks["wrong_dialogue"] = {
                "status": "pass",
                "verified": True,
                "passed": True,
                "category": "technical",
                "transcript": transcript,
                "text_recall": round(text_recall, 3),
                "reason": f"ASR transcript matches expected dialogue (recall={text_recall:.2f})",
            }
            checks["pronunciation"] = {
                "status": "pass",
                "verified": True,
                "passed": True,
                "category": "technical",
                "reason": f"Pronunciation intelligible via ASR recall={text_recall:.2f}",
            }
    else:
        _record_unverified(checks, unverified_checks, unverified_details, "wrong_dialogue", asr_unavail_reason, category="technical")
        _record_unverified(checks, unverified_checks, unverified_details, "pronunciation", asr_unavail_reason, category="technical")

    # 8. lip_synchronization
    if lip_sync_verifier is not None and not is_mock:
        try:
            ls_res = lip_sync_verifier(p, speech_span=speech_span, expected_lines=expected_lines) or {}
            ls_ok = bool(ls_res.get("passed", False))
            ls_status = "pass" if ls_ok else ("warn" if ls_res.get("severity") == "warn" else "fail")
            checks["lip_synchronization"] = {
                "status": ls_status,
                "verified": True,
                "passed": ls_ok,
                "category": "technical",
                "reason": str(ls_res.get("reason") or ("Lip sync verified" if ls_ok else "Lip sync desynchronized")),
            }
            if ls_status == "fail":
                objective_failures.append(f"lip_synchronization:{checks['lip_synchronization']['reason']}")
            elif ls_status == "warn":
                warnings.append(checks["lip_synchronization"]["reason"])
        except Exception as exc:
            _record_unverified(
                checks,
                unverified_checks,
                unverified_details,
                "lip_synchronization",
                f"Lip-sync verifier raised error: {exc}",
                category="technical",
            )
    else:
        _record_unverified(
            checks,
            unverified_checks,
            unverified_details,
            "lip_synchronization",
            "Lip-synchronization verifier unavailable (no facial landmark / audio-visual SyncNet model loaded)",
            category="technical",
        )

    technical_passed = len(objective_failures) == 0
    qa_score = float(speech_res.get("qa_score") or 0.0)
    if not technical_passed:
        qa_score = min(qa_score, 42.0)

    return {
        "passed": technical_passed,
        "technical_passed": technical_passed,
        "qa_score": round(qa_score, 1),
        "checks": checks,
        "objective_failures": objective_failures,
        "subjective_notes": subjective_notes,
        "warnings": warnings,
        "unverified_checks": unverified_checks,
        "unverified_details": unverified_details,
        "transcript": transcript,
        "text_recall": round(text_recall, 3) if asr_verified else None,
        "speech_qc": speech_res,
    }


def _sync_qc_stage_state(db: DB, film_id: int, verdict: str) -> None:
    stage_name = "stage_08_multimodal_qc"
    target = "COMPLETED" if verdict == "PASS" else ("FAILED" if verdict == "FAIL" else "NEEDS_REVIEW")
    cur = db.get_stage_state(film_id, stage_name)
    if cur is None:
        db.ensure_film_stage_states(film_id)
        cur = db.get_stage_state(film_id, stage_name)
    if cur is None:
        return
    src = str(cur.get("status") or "NOT_STARTED").upper()
    if src == target or src == "APPROVED":
        return
    if not can_transition(src, target, actor="system"):
        if can_transition(src, "IN_PROGRESS", actor="system"):
            db.transition_stage_state(film_id, stage_name, "IN_PROGRESS", actor="system", reason="multimodal_qc")
            src = "IN_PROGRESS"
    if can_transition(src, target, actor="system"):
        db.transition_stage_state(film_id, stage_name, target, actor="system", reason=f"qc_verdict_{verdict}")


class QCDecisionEngine:
    """Stage 08 decision engine combining Visual & Dialogue QC with DB persistence & master gates."""

    def __init__(self, db: DB | None = None) -> None:
        self.db = db

    @staticmethod
    def decide(
        visual_report: dict[str, Any],
        dialogue_report: dict[str, Any],
        *,
        retries_exhausted: bool = False,
        require_all_verified: bool = False,
        subjective_review_required: bool = False,
    ) -> dict[str, Any]:
        """Combine visual and dialogue reports into PASS | WARN | FAIL | NEEDS_REVIEW."""
        v_fail = list(visual_report.get("objective_failures") or [])
        d_fail = list(dialogue_report.get("objective_failures") or [])
        objective_failures = v_fail + d_fail

        v_warn = list(visual_report.get("warnings") or [])
        d_warn = list(dialogue_report.get("warnings") or [])
        warnings = v_warn + d_warn

        v_notes = list(visual_report.get("subjective_notes") or [])
        d_notes = list(dialogue_report.get("subjective_notes") or [])
        subjective_notes = v_notes + d_notes

        unverified: list[str] = []
        for item in list(visual_report.get("unverified_checks") or []) + list(dialogue_report.get("unverified_checks") or []):
            if item not in unverified:
                unverified.append(item)

        unverified_details = {
            **dict(visual_report.get("unverified_details") or {}),
            **dict(dialogue_report.get("unverified_details") or {}),
        }

        technical_passed = len(objective_failures) == 0
        failure_reasons = list(objective_failures)

        if not technical_passed:
            if retries_exhausted:
                verdict = "NEEDS_REVIEW"
                failure_reasons.append("retry_exhausted_escalated_to_needs_review")
                summary = (
                    f"NEEDS_REVIEW after max retries exhausted; {len(objective_failures)} objective failure(s) preserved: "
                    + "; ".join(objective_failures[:4])
                )
            else:
                verdict = "FAIL"
                summary = f"FAIL ({len(objective_failures)} objective failure(s)): " + "; ".join(objective_failures[:4])
        elif retries_exhausted and (warnings or subjective_notes):
            verdict = "NEEDS_REVIEW"
            summary = "NEEDS_REVIEW after max retries with unresolved warnings."
        elif (require_all_verified and unverified) or subjective_review_required:
            verdict = "NEEDS_REVIEW"
            summary = f"NEEDS_REVIEW ({len(unverified)} unverified check(s) / subjective review required)."
        elif warnings or unverified or subjective_notes:
            verdict = "WARN"
            summary = (
                f"WARN: objective checks passed with {len(warnings)} warning(s) and {len(unverified)} unverified check(s)."
            )
        else:
            verdict = "PASS"
            summary = "PASS: all visual and dialogue QC checks verified and passed."

        v_score = float(visual_report.get("score") if visual_report.get("score") is not None else 0.0)
        d_score = float(dialogue_report.get("qa_score") if dialogue_report.get("qa_score") is not None else 0.0)
        combined_score = round(0.5 * v_score + 0.5 * d_score, 1)

        return {
            "verdict": verdict,
            "technical_passed": technical_passed,
            "score": combined_score,
            "objective_failures": objective_failures,
            "subjective_notes": subjective_notes,
            "warnings": warnings,
            "failure_reasons": failure_reasons,
            "unverified_checks": unverified,
            "unverified_details": unverified_details,
            "retries_exhausted": bool(retries_exhausted),
            "blocked_from_master": verdict == "FAIL" or (verdict == "NEEDS_REVIEW" and not technical_passed),
            "summary": summary,
            "checks": {
                "visual": dict(visual_report.get("checks") or {}),
                "dialogue": dict(dialogue_report.get("checks") or {}),
                "objective_failures": objective_failures,
                "subjective_notes": subjective_notes,
                "warnings": warnings,
                "unverified_details": unverified_details,
                "retries_exhausted": bool(retries_exhausted),
            },
        }

    def evaluate_and_record(
        self,
        *,
        film_id: int,
        shot_id: int | None = None,
        attempt_id: int | None = None,
        clip_path: Path | str,
        expected_lines: list[dict[str, Any]] | None = None,
        expected_duration_sec: float | None = None,
        expected_width: int | None = None,
        expected_height: int | None = None,
        expected_aspect_ratio: str | None = None,
        expected_action: str = "",
        expected_camera_movement: str = "",
        expected_gender: str = "",
        speaker_name: str = "",
        character_voiceprints: dict[str, list[float]] | None = None,
        asr_mode: str = "acoustic",
        reference_images: list[Path | str] | None = None,
        vlm_inspector: Callable[..., dict[str, Any]] | None = None,
        lip_sync_verifier: Callable[..., dict[str, Any]] | None = None,
        asr_transcriber: Callable[[Path], tuple[str, bool]] | None = None,
        retries_exhausted: bool = False,
        require_all_verified: bool = False,
        subjective_review_required: bool = False,
        is_mock: bool = False,
        ffmpeg_bin: str | None = None,
        ffprobe_bin: str | None = None,
        sync_stage_state: bool = False,
        db: DB | None = None,
    ) -> dict[str, Any]:
        """Run layered visual + dialogue QC, compute decision, and persist report to `qc_reports`."""
        target_db = db or self.db
        vis = evaluate_visual_qc_v3(
            clip_path,
            expected_duration_sec=expected_duration_sec,
            expected_width=expected_width,
            expected_height=expected_height,
            expected_aspect_ratio=expected_aspect_ratio,
            expected_action=expected_action,
            expected_camera_movement=expected_camera_movement,
            reference_images=reference_images,
            vlm_inspector=vlm_inspector,
            ffmpeg_bin=ffmpeg_bin,
            ffprobe_bin=ffprobe_bin,
            is_mock=is_mock,
        )
        dlg = evaluate_dialogue_qc_v3(
            clip_path,
            expected_lines,
            expected_gender=expected_gender,
            speaker_name=speaker_name,
            character_voiceprints=character_voiceprints,
            asr_mode=asr_mode,
            expected_duration_sec=expected_duration_sec,
            lip_sync_verifier=lip_sync_verifier,
            asr_transcriber=asr_transcriber,
            is_mock=is_mock,
            ffmpeg_bin=ffmpeg_bin,
            ffprobe_bin=ffprobe_bin,
        )
        decision = self.decide(
            vis,
            dlg,
            retries_exhausted=retries_exhausted,
            require_all_verified=require_all_verified,
            subjective_review_required=subjective_review_required,
        )

        report_row: dict[str, Any] | None = None
        if target_db is not None:
            report_row = target_db.create_qc_report(
                int(film_id),
                shot_id=int(shot_id) if shot_id is not None else None,
                attempt_id=int(attempt_id) if attempt_id is not None else None,
                stage_name="stage_08_multimodal_qc",
                qc_domain="multimodal",
                verdict=decision["verdict"],
                technical_passed=decision["technical_passed"],
                score=decision["score"],
                checks=decision["checks"],
                failure_reasons=decision["failure_reasons"],
                unverified_checks=decision["unverified_checks"],
                summary=decision["summary"],
                is_selected=True,
            )
            if sync_stage_state:
                _sync_qc_stage_state(target_db, int(film_id), decision["verdict"])

        return {
            **decision,
            "visual_report": vis,
            "dialogue_report": dlg,
            "report": report_row,
        }


def _find_qc_override_record(
    db: DB,
    film_id: int,
    shot_id: int,
    report_id: int | None = None,
) -> dict[str, Any] | None:
    records = db.list_approval_records(int(film_id), stage_name="stage_08_multimodal_qc")
    for rec in reversed(records):
        decision = str(rec.get("decision") or "").strip().upper()
        actor = str(rec.get("actor") or "").strip().lower()
        reason = str(rec.get("reason") or "").strip()
        if decision not in ("EXCEPTION_OVERRIDE", "OVERRIDE", "APPROVED"):
            continue
        if not reason or actor in _SYSTEM_ACTORS:
            continue
        t_type = str(rec.get("target_type") or "").strip().lower()
        t_id = rec.get("target_id")
        if t_type in ("shot", "clip") and t_id is not None and int(t_id) == int(shot_id):
            return rec
        if t_type == "qc_report" and report_id is not None and t_id is not None and int(t_id) == int(report_id):
            return rec
    return None


def grant_qc_override(
    db: DB,
    film_id: int,
    shot_id: int,
    *,
    actor: str,
    reason: str,
    decision: str = "EXCEPTION_OVERRIDE",
    report_id: int | None = None,
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Record an explicit human approval_records exception allowing a failed QC clip into master."""
    clean_actor = str(actor or "").strip()
    clean_reason = str(reason or "").strip()
    if not clean_actor or clean_actor.lower() in _SYSTEM_ACTORS:
        raise ValueError("QC override requires a non-system human actor.")
    if not clean_reason:
        raise ValueError("QC override requires an explicit non-empty reason.")
    meta = dict(metadata or {})
    if report_id is not None:
        meta["report_id"] = int(report_id)
    return db.create_approval_record(
        int(film_id),
        "stage_08_multimodal_qc",
        str(decision or "EXCEPTION_OVERRIDE").strip().upper(),
        target_type="shot",
        target_id=int(shot_id),
        actor=clean_actor,
        reason=clean_reason,
        metadata=meta,
    )


def can_include_in_master(
    db: DB,
    film_id: int,
    shot_id: int,
    *,
    allow_missing_report: bool = True,
) -> dict[str, Any]:
    """Enforce hard master-assembly block on FAIL clips unless an explicit approval_records exception exists."""
    reports = db.list_qc_reports(
        int(film_id),
        shot_id=int(shot_id),
        stage_name="stage_08_multimodal_qc",
    )
    if not reports:
        if allow_missing_report:
            return {"allowed": True, "verdict": "UNASSESSED", "overridden": False, "reason": "no_qc_report"}
        return {
            "allowed": False,
            "verdict": "MISSING_QC",
            "overridden": False,
            "reason": f"No multimodal QC report recorded for shot #{shot_id}",
        }

    selected = [r for r in reports if r.get("is_selected")]
    latest = selected[-1] if selected else reports[-1]
    verdict = str(latest.get("verdict") or "NEEDS_REVIEW").upper()
    tech_ok = bool(latest.get("technical_passed"))

    if verdict in ("PASS", "WARN"):
        return {
            "allowed": True,
            "verdict": verdict,
            "overridden": False,
            "report_id": latest["id"],
            "reason": str(latest.get("summary") or verdict),
        }

    if verdict == "NEEDS_REVIEW" and tech_ok:
        override = _find_qc_override_record(db, int(film_id), int(shot_id), report_id=int(latest["id"]))
        if override is not None:
            return {
                "allowed": True,
                "verdict": verdict,
                "overridden": True,
                "approval_record": override,
                "report_id": latest["id"],
                "reason": str(override.get("reason") or "approved"),
            }
        return {
            "allowed": False,
            "verdict": verdict,
            "overridden": False,
            "report_id": latest["id"],
            "reason": f"Shot #{shot_id} is NEEDS_REVIEW and awaits human approval",
        }

    # FAIL or technically failed NEEDS_REVIEW -> hard block unless explicit approval_records exception exists
    override = _find_qc_override_record(db, int(film_id), int(shot_id), report_id=int(latest["id"]))
    if override is not None:
        return {
            "allowed": True,
            "verdict": verdict,
            "overridden": True,
            "approval_record": override,
            "report_id": latest["id"],
            "reason": f"Overridden by {override.get('actor')}: {override.get('reason')}",
        }

    return {
        "allowed": False,
        "verdict": verdict,
        "overridden": False,
        "report_id": latest["id"],
        "reason": f"Blocked from master assembly: shot #{shot_id} QC verdict={verdict} without approval_records exception",
    }


def filter_clips_for_master(
    db: DB,
    film_id: int,
    shots: list[dict[str, Any]],
    *,
    raise_on_blocked: bool = True,
    allow_missing_report: bool = True,
) -> dict[str, Any]:
    """Validate all shots against the Stage 08 QC master gate before post-production."""
    allowed: list[dict[str, Any]] = []
    blocked: list[dict[str, Any]] = []
    overridden: list[dict[str, Any]] = []

    for sh in shots:
        sid = int(sh.get("id") or 0)
        gate = can_include_in_master(
            db,
            int(film_id),
            sid,
            allow_missing_report=allow_missing_report,
        )
        if gate["allowed"]:
            allowed.append(sh)
            if gate.get("overridden"):
                overridden.append({"shot_id": sid, **gate})
        else:
            blocked.append({"shot_id": sid, **gate})

    if blocked and raise_on_blocked:
        desc = ", ".join(f"shot#{b['shot_id']}({b['verdict']})" for b in blocked)
        raise QCMasterGateError(
            f"Master assembly blocked by Stage 08 QC gate for {len(blocked)} clip(s): {desc}"
        )

    return {
        "ok": len(blocked) == 0,
        "allowed_shots": allowed,
        "blocked_shots": blocked,
        "overridden_shots": overridden,
    }
