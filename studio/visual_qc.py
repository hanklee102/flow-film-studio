"""Visual & Motion Quality Control Gate (Anti-Static / Anti-Ken-Burns).

Inspects generated video clips by extracting evenly spaced frames via headless
FFmpeg and computing pixel-level motion deltas so frozen / "wax-statue" clips
(fake Ken Burns feel) are automatically caught and retried before assembly.
"""

from __future__ import annotations

from pathlib import Path
import subprocess
import tempfile
from typing import Any

import numpy as np
from PIL import Image

from .postprod import _inspect_media, _popen_kwargs, find_ffmpeg


DEFAULT_MIN_MOTION_DELTA = 10.0
DEFAULT_MIN_STEP_DELTA = 5.0


def evaluate_clip_motion_qc(
    clip_path: Path | str,
    *,
    min_motion_delta: float = DEFAULT_MIN_MOTION_DELTA,
    min_step_delta: float = DEFAULT_MIN_STEP_DELTA,
    expected_duration_sec: float | None = None,
    num_samples: int = 5,
    ffmpeg_bin: str | None = None,
) -> dict[str, Any]:
    """Evaluate real visual motion in a generated video clip.

    Returns a structured dict:
        {
            "passed": bool,
            "motion_delta": float,
            "consecutive_deltas": list[float],
            "duration_sec": float,
            "has_audio": bool,
            "status": "ok" | "static_risk" | "missing" | "probe_error",
            "reason": str,
        }
    """
    p = Path(clip_path)
    if not p.is_file() or p.stat().st_size < 50_000:
        return {
            "passed": False,
            "motion_delta": 0.0,
            "consecutive_deltas": [],
            "duration_sec": 0.0,
            "has_audio": False,
            "status": "missing",
            "reason": f"Clip file missing or too small: {p.name}",
        }

    ff = ffmpeg_bin or find_ffmpeg()
    dur, has_audio = _inspect_media(ff, p)
    if dur <= 0.5:
        return {
            "passed": False,
            "motion_delta": 0.0,
            "consecutive_deltas": [],
            "duration_sec": float(dur),
            "has_audio": bool(has_audio),
            "status": "probe_error",
            "reason": f"Invalid clip duration ({dur:.2f}s).",
        }

    n = max(3, int(num_samples))
    # Sample from 15% to 85% of clip duration to avoid black fade-in/out edges
    t_start = max(0.2, dur * 0.15)
    t_end = max(t_start + 0.6, dur * 0.85)
    timestamps = [t_start + (t_end - t_start) * i / (n - 1) for i in range(n)]

    frames: list[np.ndarray] = []
    kw = _popen_kwargs()
    with tempfile.TemporaryDirectory(prefix="vqc_") as tmp:
        tmp_dir = Path(tmp)
        for idx, ts in enumerate(timestamps):
            out_img = tmp_dir / f"f_{idx:02d}.jpg"
            cmd = [
                ff,
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-ss",
                f"{ts:.3f}",
                "-i",
                str(p),
                "-vframes",
                "1",
                "-vf",
                "scale=320:-2",
                "-q:v",
                "3",
                str(out_img),
            ]
            try:
                subprocess.run(cmd, timeout=20, check=False, **kw)
            except Exception:
                continue
            if out_img.is_file() and out_img.stat().st_size > 500:
                try:
                    arr = np.array(Image.open(out_img).convert("L"), dtype=np.float32)
                    frames.append(arr)
                except Exception:
                    continue

    if len(frames) < 2:
        return {
            "passed": False,
            "motion_delta": 0.0,
            "consecutive_deltas": [],
            "duration_sec": float(dur),
            "has_audio": bool(has_audio),
            "status": "probe_error",
            "reason": "Could not extract enough frames for motion verification.",
        }

    consecutive = [
        round(float(np.mean(np.abs(frames[i + 1] - frames[i]))), 2)
        for i in range(len(frames) - 1)
    ]
    total_delta = round(float(np.mean(np.abs(frames[-1] - frames[0]))), 2)
    max_step = max(consecutive) if consecutive else 0.0
    min_step = min(consecutive) if consecutive else 0.0
    median_step = round(float(np.median(consecutive)), 2) if consecutive else 0.0
    effective_delta = round(max(total_delta, max_step), 2)

    passed = (
        effective_delta >= float(min_motion_delta)
        and min_step >= float(min_step_delta)
        and median_step >= 7.5
    )
    status = "ok" if passed else "static_risk"
    reason_parts = [
        f"motion_delta={effective_delta:.2f} (min={min_motion_delta:.1f})",
        f"min_step={min_step:.2f} (min={min_step_delta:.1f})",
        f"median_step={median_step:.2f}",
    ]
    if expected_duration_sec and dur + 1.5 < float(expected_duration_sec):
        reason_parts.append(f"short_clip={dur:.1f}s/{expected_duration_sec:.1f}s")
    if not passed:
        reason_parts.append("clip quá tĩnh / có đoạn đông cứng giống Ken Burns giả lập")

    return {
        "passed": passed,
        "motion_delta": effective_delta,
        "min_step_delta": min_step,
        "median_step_delta": median_step,
        "consecutive_deltas": consecutive,
        "duration_sec": round(float(dur), 3),
        "has_audio": bool(has_audio),
        "status": status,
        "reason": "; ".join(reason_parts),
    }
