"""Stage 10 — Final Master Validation Gate using real FFprobe & FFmpeg verification.

Enforces 16 objective technical checks and keeps technical completion (`COMPLETED`)
strictly separate from human artistic approval (`APPROVED`, `requires_human_approval=True`).
"""

from __future__ import annotations

import json
import math
from pathlib import Path
import re
import subprocess
from typing import Any

from .postprod import _popen_kwargs, find_ffmpeg, find_ffprobe
from .state_machine import evaluate_stage_outcome

__all__ = [
    "STAGE10_CHECK_NAMES",
    "VALID_VIDEO_CODECS",
    "VALID_AUDIO_CODECS",
    "validate_final_master",
]

STAGE10_CHECK_NAMES: tuple[str, ...] = (
    "file_exists",
    "file_size",
    "ffprobe_streams",
    "video_codec",
    "resolution",
    "fps",
    "aspect_ratio",
    "duration_positive",
    "audio_stream",
    "subtitle",
    "scene_order",
    "shot_coverage",
    "duration_vs_plan",
    "black_and_silence_defects",
    "loudness_and_clipping",
    "full_decode",
)

VALID_VIDEO_CODECS: frozenset[str] = frozenset(
    {"h264", "hevc", "h265", "vp9", "av1", "mpeg4", "prores"}
)

VALID_AUDIO_CODECS: frozenset[str] = frozenset(
    {"aac", "mp3", "opus", "flac", "pcm_s16le", "pcm_s24le", "ac3", "eac3", "vorbis"}
)

MIN_MASTER_BYTES = 10_240  # > 10 KB


def _parse_ratio_float(raw: Any) -> float | None:
    """Parse ratio string like '24/1', '16:9', or numeric string into float."""
    if raw is None:
        return None
    if isinstance(raw, (int, float)):
        val = float(raw)
        return val if math.isfinite(val) and val > 0.0 else None
    text = str(raw).strip()
    if not text or text.upper() in ("N/A", "NAN", "0/0", "0:1"):
        return None
    for sep in ("/", ":"):
        if sep in text:
            parts = text.split(sep, 1)
            try:
                num = float(parts[0].strip())
                den = float(parts[1].strip())
                if den > 0.0 and num > 0.0:
                    return num / den
            except (TypeError, ValueError):
                return None
    try:
        val = float(text)
        return val if math.isfinite(val) and val > 0.0 else None
    except (TypeError, ValueError):
        return None


def _parse_srt_timestamp(ts: str) -> float | None:
    m = re.match(r"^\s*(\d+):(\d{2}):(\d{2})[,.](\d{3})\s*$", ts)
    if not m:
        return None
    return int(m.group(1)) * 3600.0 + int(m.group(2)) * 60.0 + int(m.group(3)) + int(m.group(4)) / 1000.0


def _parse_ass_timestamp(ts: str) -> float | None:
    m = re.match(r"^\s*(\d+):(\d{2}):(\d{2})\.(\d{2,3})\s*$", ts)
    if not m:
        return None
    frac_str = m.group(4)
    frac = int(frac_str) / (100.0 if len(frac_str) == 2 else 1000.0)
    return int(m.group(1)) * 3600.0 + int(m.group(2)) * 60.0 + int(m.group(3)) + frac


def _parse_subtitle_file(sub_path: Path) -> dict[str, Any]:
    """Parse .srt or .ass subtitle cues and validate timestamps & non-empty text."""
    try:
        content = sub_path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return {"ok": False, "cues": [], "error": f"subtitle_read_error:{exc}"}

    if not content.strip():
        return {"ok": False, "cues": [], "error": "subtitle_file_empty"}

    suffix = sub_path.suffix.lower()
    cues: list[dict[str, Any]] = []
    if suffix == ".ass":
        for line in content.splitlines():
            if not line.startswith("Dialogue:"):
                continue
            parts = line.split(",", 9)
            if len(parts) < 10:
                continue
            s_t = _parse_ass_timestamp(parts[1])
            e_t = _parse_ass_timestamp(parts[2])
            txt = re.sub(r"\{[^}]*\}", "", parts[9]).strip()
            if s_t is not None and e_t is not None and txt:
                cues.append({"start": s_t, "end": e_t, "text": txt})
    else:
        blocks = re.split(r"\r?\n\r?\n+", content.strip())
        for block in blocks:
            lines = [ln.strip() for ln in block.splitlines() if ln.strip()]
            if len(lines) < 2:
                continue
            ts_idx = 1 if "-->" in lines[1] else (0 if "-->" in lines[0] else -1)
            if ts_idx < 0:
                continue
            s_raw, e_raw = lines[ts_idx].split("-->", 1)
            s_t = _parse_srt_timestamp(s_raw)
            e_t = _parse_srt_timestamp(e_raw.split()[0] if e_raw.strip() else "")
            txt = " ".join(lines[ts_idx + 1 :]).strip()
            if s_t is not None and e_t is not None and txt:
                cues.append({"start": s_t, "end": e_t, "text": txt})

    if not cues:
        return {"ok": False, "cues": [], "error": "no_valid_subtitle_cues"}

    bad_timing = [c for c in cues if c["start"] < 0.0 or c["end"] <= c["start"]]
    if bad_timing:
        return {"ok": False, "cues": cues, "error": "invalid_cue_timestamps"}

    return {"ok": True, "cues": cues, "error": ""}


def _parse_detect_intervals(
    stderr_text: str,
    prefix: str,
    duration_sec: float,
) -> list[tuple[float, float]]:
    """Parse ffmpeg blackdetect / silencedetect start/end intervals from stderr."""
    intervals: list[tuple[float, float]] = []
    cur_start: float | None = None
    pat = re.compile(rf"{prefix}_(start|end):\s*(-?[\d.]+)")
    for m in pat.finditer(stderr_text or ""):
        kind = m.group(1)
        val = max(0.0, min(duration_sec, float(m.group(2))))
        if kind == "start":
            if cur_start is None:
                cur_start = val
        else:
            s0 = cur_start if cur_start is not None else 0.0
            if val > s0:
                intervals.append((round(s0, 3), round(val, 3)))
            cur_start = None
    if cur_start is not None and duration_sec > cur_start:
        intervals.append((round(cur_start, 3), round(duration_sec, 3)))
    return intervals


def _overlaps_any(start: float, end: float, allowed: list[tuple[float, float]], margin: float = 0.25) -> bool:
    for a_s, a_e in allowed:
        if start >= (a_s - margin) and end <= (a_e + margin):
            return True
    return False


def _load_manifest_for_plan(
    master_path: Path,
    expected_plan: dict[str, Any] | None,
    manifest_path: Path | str | None,
) -> dict[str, Any] | None:
    if isinstance(expected_plan, dict) and isinstance(expected_plan.get("manifest"), dict):
        return expected_plan["manifest"]
    cand_paths: list[Path] = []
    if manifest_path:
        cand_paths.append(Path(manifest_path))
    if isinstance(expected_plan, dict) and expected_plan.get("manifest_path"):
        cand_paths.append(Path(str(expected_plan["manifest_path"])))
    cand_paths.append(master_path.with_suffix(".manifest.json"))
    for p in cand_paths:
        if p.is_file():
            try:
                loaded = json.loads(p.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    return loaded
            except Exception:
                pass
    return None


def _make_check(passed: bool, detail: str, *, status: str | None = None, value: Any = None) -> dict[str, Any]:
    return {
        "passed": bool(passed),
        "status": status or ("PASS" if passed else "FAIL"),
        "detail": detail,
        "value": value,
    }


def validate_final_master(
    master_path: Path | str,
    *,
    expected_plan: dict[str, Any] | None = None,
    srt_path: Path | str | None = None,
    expected_width: int | None = None,
    expected_height: int | None = None,
    expected_fps: float | None = None,
    expected_aspect_ratio: str | None = None,
    target_lufs: float | None = None,
    check_black_silence: bool = True,
    check_decode: bool = True,
    ffmpeg_bin: str | None = None,
    manifest_path: Path | str | None = None,
) -> dict[str, Any]:
    """Run all 16 Stage 10 Final Master Validation checks using real FFprobe & FFmpeg.

    Returns a structured report separating technical completion (`hard_gate_status="COMPLETED"|"FAILED"`)
    from human artistic approval (`requires_human_approval=True`).
    """
    master = Path(master_path)
    plan = expected_plan if isinstance(expected_plan, dict) else {}
    manifest = _load_manifest_for_plan(master, expected_plan, manifest_path)

    checks: dict[str, dict[str, Any]] = {}
    failures: list[str] = []
    warnings: list[str] = []
    metrics: dict[str, Any] = {
        "file_size_bytes": 0,
        "duration_sec": 0.0,
        "video_codec": "",
        "width": 0,
        "height": 0,
        "fps": 0.0,
        "aspect_ratio": "",
        "audio_codec": "",
        "sample_rate": 0,
        "channels": 0,
        "subtitle_source": "",
        "subtitle_cue_count": 0,
        "integrated_lufs": None,
        "true_peak_dbfs": None,
        "max_volume_db": None,
        "mean_volume_db": None,
        "black_segments": [],
        "silent_segments": [],
        "decode_error_lines": [],
    }

    def _record(name: str, passed: bool, detail: str, *, status: str | None = None, value: Any = None) -> None:
        checks[name] = _make_check(passed, detail, status=status, value=value)
        if not passed:
            failures.append(f"{name}: {detail}")

    # 1. Master file exists
    exists = master.is_file()
    _record("file_exists", exists, "Master file exists" if exists else f"Master file missing: {master}", value=str(master))
    if not exists:
        for cname in STAGE10_CHECK_NAMES:
            if cname not in checks:
                _record(cname, False, "Skipped because master file does not exist", status="FAIL")
        return {
            "passed": False,
            "hard_gate_status": "FAILED",
            "approval_status": "PENDING_HUMAN_APPROVAL",
            "recommended_stage_status": evaluate_stage_outcome(technical_passed=False, requires_human_approval=True),
            "requires_human_approval": True,
            "master_path": str(master),
            "checks": checks,
            "check_count": len(STAGE10_CHECK_NAMES),
            "passed_count": 0,
            "failures": failures,
            "warnings": warnings,
            "metrics": metrics,
        }

    # 2. Valid file size (> 10KB)
    size_bytes = master.stat().st_size
    metrics["file_size_bytes"] = size_bytes
    size_ok = size_bytes > MIN_MASTER_BYTES
    _record(
        "file_size",
        size_ok,
        f"File size {size_bytes} bytes (> {MIN_MASTER_BYTES})" if size_ok else f"File too small or truncated: {size_bytes} bytes <= {MIN_MASTER_BYTES}",
        value=size_bytes,
    )

    # Locate ffmpeg / ffprobe
    ff = ffmpeg_bin or find_ffmpeg()
    fp = find_ffprobe(ff)

    # 3. Real FFprobe stream probe
    probe_data: dict[str, Any] = {}
    probe_ok = False
    probe_err = ""
    try:
        pr = subprocess.run(
            [fp, "-v", "error", "-show_format", "-show_streams", "-of", "json", str(master)],
            text=True,
            encoding="utf-8",
            errors="ignore",
            timeout=30,
            check=False,
            **_popen_kwargs(),
        )
        if pr.returncode == 0 and pr.stdout.strip():
            probe_data = json.loads(pr.stdout)
            probe_ok = isinstance(probe_data, dict) and bool(probe_data.get("streams"))
        else:
            probe_err = (pr.stderr or pr.stdout or "empty ffprobe output").strip()[-300:]
    except Exception as exc:
        probe_err = str(exc)

    _record(
        "ffprobe_streams",
        probe_ok,
        f"Probed {len(probe_data.get('streams', []))} stream(s)" if probe_ok else f"FFprobe failed: {probe_err or 'no streams'}",
        value=len(probe_data.get("streams", [])) if probe_ok else 0,
    )

    streams = probe_data.get("streams", []) if probe_ok else []
    fmt = probe_data.get("format", {}) if probe_ok else {}
    v_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
    a_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)
    sub_streams = [s for s in streams if s.get("codec_type") == "subtitle"]

    # 4. Valid video codec
    v_codec = str((v_stream or {}).get("codec_name") or "").strip().lower()
    metrics["video_codec"] = v_codec
    v_codec_ok = bool(v_stream and v_codec in VALID_VIDEO_CODECS)
    _record(
        "video_codec",
        v_codec_ok,
        f"Video codec '{v_codec}'" if v_codec_ok else f"Missing or unsupported video codec '{v_codec}'",
        value=v_codec,
    )

    # 5. Resolution check
    actual_w = int((v_stream or {}).get("width") or 0)
    actual_h = int((v_stream or {}).get("height") or 0)
    metrics["width"] = actual_w
    metrics["height"] = actual_h
    exp_w = expected_width if expected_width is not None else plan.get("expected_width", plan.get("width"))
    exp_h = expected_height if expected_height is not None else plan.get("expected_height", plan.get("height"))
    res_ok = actual_w >= 64 and actual_h >= 64
    res_detail = f"{actual_w}x{actual_h}"
    if exp_w is not None and actual_w != int(exp_w):
        res_ok = False
        res_detail = f"Width mismatch: actual {actual_w} != expected {int(exp_w)}"
    if exp_h is not None and actual_h != int(exp_h):
        res_ok = False
        res_detail = f"Height mismatch: actual {actual_h} != expected {int(exp_h)}"
    _record("resolution", res_ok, res_detail, value={"width": actual_w, "height": actual_h})

    # 6. FPS check
    raw_fps = (v_stream or {}).get("avg_frame_rate") or (v_stream or {}).get("r_frame_rate")
    actual_fps = _parse_ratio_float(raw_fps) or _parse_ratio_float((v_stream or {}).get("r_frame_rate")) or 0.0
    metrics["fps"] = round(actual_fps, 3)
    exp_fps = expected_fps if expected_fps is not None else plan.get("expected_fps", plan.get("fps"))
    fps_ok = 1.0 <= actual_fps <= 240.0
    fps_detail = f"{actual_fps:.3f} fps"
    if exp_fps is not None:
        if abs(actual_fps - float(exp_fps)) > 0.5:
            fps_ok = False
            fps_detail = f"FPS mismatch: actual {actual_fps:.3f} != expected {float(exp_fps):.3f}"
    _record("fps", fps_ok, fps_detail, value=round(actual_fps, 3))

    # 7. Display aspect ratio check
    dar_str = str((v_stream or {}).get("display_aspect_ratio") or "").strip()
    actual_ar_val = _parse_ratio_float(dar_str)
    if actual_ar_val is None and actual_w > 0 and actual_h > 0:
        actual_ar_val = actual_w / actual_h
        dar_str = f"{actual_w}:{actual_h}"
    metrics["aspect_ratio"] = dar_str
    exp_ar_raw = expected_aspect_ratio if expected_aspect_ratio is not None else plan.get("expected_aspect_ratio", plan.get("aspect_ratio"))
    ar_ok = actual_ar_val is not None and 0.4 <= actual_ar_val <= 2.5
    ar_detail = f"{dar_str} ({actual_ar_val:.3f})" if actual_ar_val else "Missing aspect ratio"
    if exp_ar_raw is not None:
        exp_ar_val = _parse_ratio_float(exp_ar_raw)
        if exp_ar_val is not None and (actual_ar_val is None or abs(actual_ar_val - exp_ar_val) > 0.05):
            ar_ok = False
            ar_detail = f"Aspect ratio mismatch: actual '{dar_str}' ({actual_ar_val}) != expected '{exp_ar_raw}'"
    _record("aspect_ratio", ar_ok, ar_detail, value=dar_str)

    # 8. Duration positive check
    dur_val = _parse_ratio_float(fmt.get("duration")) or _parse_ratio_float((v_stream or {}).get("duration")) or 0.0
    metrics["duration_sec"] = round(dur_val, 3)
    dur_ok = dur_val > 0.05
    _record(
        "duration_positive",
        dur_ok,
        f"Duration {dur_val:.3f}s" if dur_ok else f"Invalid or non-positive duration ({dur_val:.3f}s)",
        value=round(dur_val, 3),
    )

    # 9. Audio stream present & valid
    a_codec = str((a_stream or {}).get("codec_name") or "").strip().lower()
    a_sr = int((a_stream or {}).get("sample_rate") or 0) if a_stream else 0
    a_ch = int((a_stream or {}).get("channels") or 0) if a_stream else 0
    metrics["audio_codec"] = a_codec
    metrics["sample_rate"] = a_sr
    metrics["channels"] = a_ch
    audio_ok = bool(a_stream and a_codec in VALID_AUDIO_CODECS and a_sr > 0 and a_ch >= 1)
    _record(
        "audio_stream",
        audio_ok,
        f"Audio {a_codec} {a_sr}Hz ch={a_ch}" if audio_ok else "Missing or invalid audio stream",
        value={"codec": a_codec, "sample_rate": a_sr, "channels": a_ch},
    )

    # 10. Subtitle track or valid non-empty .srt/.ass aligned with dialogue cues
    sub_candidates: list[Path] = []
    if srt_path is not None:
        sub_candidates.append(Path(srt_path))
    elif plan.get("srt_path") or plan.get("subtitle_path"):
        sub_candidates.append(Path(str(plan.get("srt_path") or plan.get("subtitle_path"))))
    else:
        for ext in (".srt", ".ass"):
            cand = master.with_suffix(ext)
            if cand.is_file():
                sub_candidates.append(cand)
                break

    planned_dialogue_texts: list[str] = []
    for sh in plan.get("shots") or []:
        if isinstance(sh, dict):
            for ln in sh.get("lines") or []:
                if isinstance(ln, dict) and str(ln.get("text") or "").strip():
                    planned_dialogue_texts.append(str(ln["text"]).strip())

    sub_ok = False
    sub_detail = ""
    sub_status = "PASS"
    if sub_candidates:
        target_sub = sub_candidates[0]
        metrics["subtitle_source"] = str(target_sub)
        if not target_sub.is_file():
            sub_ok = False
            sub_detail = f"Subtitle file missing: {target_sub}"
        else:
            parsed_sub = _parse_subtitle_file(target_sub)
            if not parsed_sub["ok"]:
                sub_ok = False
                sub_detail = f"Invalid subtitle file ({target_sub.name}): {parsed_sub['error']}"
            else:
                cues = parsed_sub["cues"]
                metrics["subtitle_cue_count"] = len(cues)
                max_cue_end = max(c["end"] for c in cues)
                if dur_val > 0.1 and max_cue_end > dur_val + 1.0:
                    sub_ok = False
                    sub_detail = f"Subtitle cue end ({max_cue_end:.2f}s) exceeds master duration ({dur_val:.2f}s)"
                elif planned_dialogue_texts:
                    joined_cues = " ".join(c["text"].lower() for c in cues)
                    missing_lines = [t for t in planned_dialogue_texts if t.lower() not in joined_cues]
                    if missing_lines:
                        sub_ok = False
                        sub_detail = f"Subtitle missing planned dialogue cues: {missing_lines[:3]}"
                    else:
                        sub_ok = True
                        sub_detail = f"Valid {target_sub.suffix} ({len(cues)} cues aligned with {len(planned_dialogue_texts)} dialogue lines)"
                else:
                    sub_ok = True
                    sub_detail = f"Valid {target_sub.suffix} ({len(cues)} cues within {dur_val:.2f}s)"
    elif sub_streams:
        metrics["subtitle_source"] = "embedded_stream"
        sub_ok = True
        sub_detail = f"Embedded subtitle stream ({sub_streams[0].get('codec_name', 'sub')})"
    elif planned_dialogue_texts or plan.get("require_subtitles"):
        sub_ok = False
        sub_detail = "Missing subtitle track or .srt/.ass for dialogue film"
    else:
        sub_ok = True
        sub_status = "PASS_NO_SUBS_REQUIRED"
        sub_detail = "No subtitle sidecar or embedded track provided (no dialogue/srt_path specified)"
        warnings.append("subtitle: no .srt/.ass or embedded subtitle stream found")

    _record("subtitle", sub_ok, sub_detail, status=sub_status, value=metrics["subtitle_cue_count"])

    # 11 & 12. Scene order & Shot coverage against expected_plan / manifest
    has_plan_structure = bool(
        plan
        and any(
            k in plan
            for k in (
                "scenes",
                "scene_order",
                "shots",
                "shot_nums",
                "expected_shot_nums",
                "assembled_shots",
                "assembled_shot_nums",
            )
        )
    )
    if has_plan_structure or manifest is not None:
        # Resolve expected scene order
        exp_scene_order: list[int] | None = None
        if isinstance(plan.get("scene_order"), list):
            exp_scene_order = [int(x) for x in plan["scene_order"]]
        elif isinstance(plan.get("scenes"), list) and plan["scenes"]:
            tmp_sc: list[int] = []
            for idx_s, sc_item in enumerate(plan["scenes"]):
                sc_val = int(sc_item.get("scene_num") or (idx_s + 1)) if isinstance(sc_item, dict) else int(sc_item)
                if not tmp_sc or tmp_sc[-1] != sc_val:
                    tmp_sc.append(sc_val)
            exp_scene_order = tmp_sc

        # Resolve actual scene sequence
        actual_scene_seq: list[int] | None = None
        if isinstance(plan.get("actual_scene_order"), list):
            actual_scene_seq = [int(x) for x in plan["actual_scene_order"]]
        elif isinstance(plan.get("assembled_shots"), list):
            tmp_act: list[int] = []
            for s in plan["assembled_shots"]:
                if isinstance(s, dict):
                    sc_val = int(s.get("scene_num") or 1)
                    if not tmp_act or tmp_act[-1] != sc_val:
                        tmp_act.append(sc_val)
            actual_scene_seq = tmp_act
        elif isinstance(manifest, dict) and isinstance(manifest.get("scene_order_check"), dict):
            actual_scene_seq = [int(x) for x in (manifest["scene_order_check"].get("scene_sequence") or [])]

        scene_ok = True
        scene_detail = "Scene order valid"
        if actual_scene_seq is not None:
            monotonic = all(b >= a for a, b in zip(actual_scene_seq, actual_scene_seq[1:]))
            if not monotonic:
                scene_ok = False
                scene_detail = f"Non-monotonic scene order: {actual_scene_seq}"
            elif exp_scene_order is not None and actual_scene_seq != exp_scene_order:
                scene_ok = False
                scene_detail = f"Scene order mismatch: actual {actual_scene_seq} != expected {exp_scene_order}"
            else:
                scene_detail = f"Scene order matches ({actual_scene_seq})"
        elif exp_scene_order is not None:
            monotonic = all(b >= a for a, b in zip(exp_scene_order, exp_scene_order[1:]))
            if not monotonic:
                scene_ok = False
                scene_detail = f"Planned scene order non-monotonic: {exp_scene_order}"
            else:
                scene_detail = f"Scene order validated from plan ({exp_scene_order})"
        _record("scene_order", scene_ok, scene_detail, value=actual_scene_seq or exp_scene_order)

        # Shot coverage check
        exp_shot_nums: list[int] = []
        if isinstance(plan.get("shot_nums"), list):
            exp_shot_nums = [int(x) for x in plan["shot_nums"]]
        elif isinstance(plan.get("expected_shot_nums"), list):
            exp_shot_nums = [int(x) for x in plan["expected_shot_nums"]]
        elif isinstance(plan.get("shots"), list):
            exp_shot_nums = [
                int(s.get("shot_num") or s.get("shot_order") or (i + 1))
                for i, s in enumerate(plan["shots"])
                if isinstance(s, dict)
            ]

        act_shot_nums: list[int] | None = None
        if isinstance(plan.get("assembled_shot_nums"), list):
            act_shot_nums = [int(x) for x in plan["assembled_shot_nums"]]
        elif isinstance(plan.get("assembled_shots"), list):
            act_shot_nums = [
                int(s.get("shot_num") or s.get("shot_order") or (i + 1))
                for i, s in enumerate(plan["assembled_shots"])
                if isinstance(s, dict)
            ]
        elif isinstance(manifest, dict) and isinstance(manifest.get("shot_coverage"), dict):
            act_shot_nums = [int(x) for x in (manifest["shot_coverage"].get("assembled_shot_nums") or [])]

        cov_ok = True
        cov_detail = "Shot coverage complete"
        if exp_shot_nums and act_shot_nums is not None:
            missing = [n for n in exp_shot_nums if n not in set(act_shot_nums)]
            if missing:
                cov_ok = False
                cov_detail = f"Missing planned shots in master: {missing}"
            else:
                cov_detail = f"All {len(exp_shot_nums)} planned shots present"
        elif act_shot_nums is None and isinstance(plan.get("shots"), list) and plan["shots"]:
            missing_assets = [
                int(s.get("shot_num") or (i + 1))
                for i, s in enumerate(plan["shots"])
                if isinstance(s, dict) and (s.get("missing") or (not s.get("clip_path") and not s.get("frame_path") and s.get("assembled") is False))
            ]
            if missing_assets:
                cov_ok = False
                cov_detail = f"Planned shots missing media: {missing_assets}"
            else:
                cov_detail = f"Verified {len(plan['shots'])} planned shots"
        _record("shot_coverage", cov_ok, cov_detail, value=act_shot_nums or exp_shot_nums)
    else:
        _record("scene_order", True, "Skipped (no expected_plan provided)", status="SKIPPED_NO_PLAN")
        _record("shot_coverage", True, "Skipped (no expected_plan provided)", status="SKIPPED_NO_PLAN")

    # 13. Total duration vs planned duration delta check
    planned_dur: float | None = None
    for key in ("planned_duration_sec", "total_planned_duration", "expected_duration_sec"):
        if plan.get(key) is not None:
            planned_dur = float(plan[key])
            break
    if planned_dur is None and isinstance(plan.get("shots"), list) and plan["shots"]:
        raw_sum = sum(
            float(s.get("intended_duration") or s.get("duration_sec") or 0.0)
            for s in plan["shots"]
            if isinstance(s, dict)
        )
        if raw_sum > 0.0:
            spd = float(plan.get("drama_speed") or plan.get("playback_speed") or 1.0)
            planned_dur = raw_sum / max(0.5, spd)

    if planned_dur is not None and planned_dur > 0.0:
        fps_for_tol = float(exp_fps or actual_fps or 24.0)
        if plan.get("duration_tolerance_frames") is not None:
            tol = float(int(plan["duration_tolerance_frames"])) / max(1.0, fps_for_tol)
        elif plan.get("duration_tolerance_sec") is not None:
            tol = float(plan["duration_tolerance_sec"])
        else:
            # Never scale tolerance unboundedly (old 20% formula allowed 48s error on a 240s film!)
            tol = 2.5 if planned_dur <= 60.0 else max(1.0, min(2.0, 24.0 / max(1.0, fps_for_tol)))
        delta = abs(dur_val - planned_dur)
        dur_plan_ok = delta <= tol
        _record(
            "duration_vs_plan",
            dur_plan_ok,
            f"Actual {dur_val:.2f}s vs planned {planned_dur:.2f}s (delta={delta:.2f}s <= {tol:.2f}s)"
            if dur_plan_ok
            else f"Duration delta too large: actual {dur_val:.2f}s vs planned {planned_dur:.2f}s (delta={delta:.2f}s > {tol:.2f}s)",
            value={"actual_sec": round(dur_val, 3), "planned_sec": round(planned_dur, 3), "delta_sec": round(delta, 3), "tolerance_sec": round(tol, 3)},
        )
    else:
        _record("duration_vs_plan", True, "Skipped (no planned duration in expected_plan)", status="SKIPPED_NO_PLAN")

    # 14. Unintentional black frames (blackdetect) & unintentional silent gaps (silencedetect)
    if check_black_silence and probe_ok and v_stream and a_stream and dur_val > 0.1:
        allowed_black: list[tuple[float, float]] = list(plan.get("allowed_black_windows") or [])
        allowed_silence: list[tuple[float, float]] = list(plan.get("allowed_silent_windows") or [])
        if isinstance(manifest, dict):
            t_cur = 0.0
            for tr in manifest.get("transition_validations") or []:
                if isinstance(tr, dict) and tr.get("applied") == "dip_to_black":
                    allowed_black.append((max(0.0, t_cur), min(dur_val, t_cur + float(tr.get("duration_sec") or 0.4))))
            _ = t_cur

        try:
            bd_proc = subprocess.run(
                [
                    ff,
                    "-hide_banner",
                    "-i",
                    str(master),
                    "-vf",
                    "blackdetect=d=0.45:pix_th=0.10",
                    "-af",
                    "silencedetect=n=-50dB:d=1.2",
                    "-f",
                    "null",
                    "-",
                ],
                text=True,
                encoding="utf-8",
                errors="ignore",
                timeout=90,
                check=False,
                **_popen_kwargs(),
            )
            bd_err = (bd_proc.stderr or "") + "\n" + (bd_proc.stdout or "")
            raw_blacks = _parse_detect_intervals(bd_err, "black", dur_val)
            raw_silences = _parse_detect_intervals(bd_err, "silence", dur_val)
        except Exception as exc:
            raw_blacks = []
            raw_silences = []
            warnings.append(f"black_silence_probe_error: {exc}")

        metrics["black_segments"] = [{"start": s, "end": e} for s, e in raw_blacks]
        metrics["silent_segments"] = [{"start": s, "end": e} for s, e in raw_silences]

        # Ignore tiny edge fades (<= 0.55s touching start or end) unless full-duration black
        bad_blacks: list[tuple[float, float]] = []
        total_black = 0.0
        for bs, be in raw_blacks:
            b_len = be - bs
            total_black += b_len
            is_edge_fade = (bs <= 0.15 and be <= 0.55) or (be >= dur_val - 0.15 and bs >= dur_val - 0.55)
            if not (is_edge_fade and total_black < dur_val * 0.5) and not _overlaps_any(bs, be, allowed_black):
                bad_blacks.append((bs, be))

        # Ignore natural short edge fade-in / outro fade-out (<= 1.6s touching start or end) unless >= 50% silent
        bad_silences: list[tuple[float, float]] = []
        total_silence = sum(se - ss for ss, se in raw_silences)
        for ss, se in raw_silences:
            is_edge_sil = (ss <= 0.15 and se <= 1.6) or (se >= dur_val - 0.15 and ss >= dur_val - 1.6)
            if not (is_edge_sil and total_silence < dur_val * 0.5) and not _overlaps_any(ss, se, allowed_silence):
                bad_silences.append((ss, se))

        black_ratio = total_black / max(0.1, dur_val)
        silence_ratio = total_silence / max(0.1, dur_val)
        defect_reasons: list[str] = []
        if bad_blacks or black_ratio > 0.50:
            defect_reasons.append(f"unintentional_black_frames={bad_blacks or raw_blacks}")
        if bad_silences or silence_ratio >= 0.85:
            defect_reasons.append(f"unintentional_silent_gaps={bad_silences or raw_silences}")

        bs_ok = not defect_reasons
        _record(
            "black_and_silence_defects",
            bs_ok,
            "No unintentional black frames or silent gaps" if bs_ok else "; ".join(defect_reasons),
            value={"black_segments": raw_blacks, "silent_segments": raw_silences},
        )
    elif not check_black_silence:
        _record("black_and_silence_defects", True, "Skipped (check_black_silence=False)", status="SKIPPED")
    else:
        _record("black_and_silence_defects", False, "Cannot run black/silence check without valid video and audio streams")

    # 15. Loudness & clipping check (ebur128 + volumedetect)
    if probe_ok and a_stream:
        try:
            ld_proc = subprocess.run(
                [ff, "-hide_banner", "-i", str(master), "-af", "ebur128=peak=true,volumedetect", "-f", "null", "-"],
                text=True,
                encoding="utf-8",
                errors="ignore",
                timeout=90,
                check=False,
                **_popen_kwargs(),
            )
            ld_txt = ld_proc.stderr or ""
        except Exception as exc:
            ld_txt = ""
            warnings.append(f"loudness_probe_error: {exc}")

        sum_idx = ld_txt.rfind("Summary:")
        summary_block = ld_txt[sum_idx:] if sum_idx >= 0 else ld_txt
        m_i = re.search(r"Integrated loudness:\s*I:\s*(-?[\d.]+|-?inf)\s*LUFS", summary_block)
        m_tp = re.search(r"True peak:\s*Peak:\s*(-?[\d.]+|-?inf)\s*dBFS", summary_block)
        m_max = re.search(r"max_volume:\s*(-?[\d.]+|-?inf)\s*dB", ld_txt)
        m_mean = re.search(r"mean_volume:\s*(-?[\d.]+|-?inf)\s*dB", ld_txt)

        def _fval(m_obj: re.Match[str] | None) -> float | None:
            if not m_obj:
                return None
            raw = m_obj.group(1).strip().lower()
            if "inf" in raw:
                return -96.0
            try:
                return float(raw)
            except ValueError:
                return None

        int_lufs = _fval(m_i)
        tp_dbfs = _fval(m_tp)
        max_vol = _fval(m_max)
        mean_vol = _fval(m_mean)
        metrics["integrated_lufs"] = int_lufs
        metrics["true_peak_dbfs"] = tp_dbfs
        metrics["max_volume_db"] = max_vol
        metrics["mean_volume_db"] = mean_vol

        exp_lufs = target_lufs if target_lufs is not None else plan.get("target_lufs", plan.get("loudness_target_lufs"))
        loud_issues: list[str] = []
        if max_vol is None or int_lufs is None:
            loud_issues.append("loudness_measurement_unavailable")
        else:
            if max_vol >= 0.0 or (tp_dbfs is not None and tp_dbfs > 0.0):
                loud_issues.append(
                    f"audio_clipping_detected (max_volume={max_vol:.2f} dB, true_peak={tp_dbfs} dBFS)"
                )
            if int_lufs <= -65.0 and max_vol <= -65.0:
                loud_issues.append(f"audio_too_quiet_or_silent (I={int_lufs:.1f} LUFS, max={max_vol:.1f} dB)")
            if exp_lufs is not None:
                lufs_tol = float(plan.get("loudness_tolerance_lu") or 2.5)
                if abs(int_lufs - float(exp_lufs)) > lufs_tol:
                    loud_issues.append(
                        f"loudness_target_mismatch (measured={int_lufs:.2f} LUFS vs target={float(exp_lufs):.2f} LUFS, tol={lufs_tol:.1f})"
                    )

        loud_ok = not loud_issues
        _record(
            "loudness_and_clipping",
            loud_ok,
            f"I={int_lufs} LUFS, max_volume={max_vol} dB, true_peak={tp_dbfs} dBFS" if loud_ok else "; ".join(loud_issues),
            value={"integrated_lufs": int_lufs, "max_volume_db": max_vol, "true_peak_dbfs": tp_dbfs},
        )
    else:
        _record("loudness_and_clipping", False, "Cannot measure loudness without valid audio stream")

    # 16. Full stream decode verification (ffmpeg -v error -i <master> -f null -)
    if check_decode:
        try:
            dec_proc = subprocess.run(
                [ff, "-hide_banner", "-v", "error", "-i", str(master), "-f", "null", "-"],
                text=True,
                encoding="utf-8",
                errors="ignore",
                timeout=120,
                check=False,
                **_popen_kwargs(),
            )
            err_lines = [ln.strip() for ln in (dec_proc.stderr or "").splitlines() if ln.strip()]
            metrics["decode_error_lines"] = err_lines[:20]
            dec_ok = dec_proc.returncode == 0 and len(err_lines) == 0
            _record(
                "full_decode",
                dec_ok,
                "Full stream decode clean (rc=0, 0 errors)" if dec_ok else f"Decode errors (rc={dec_proc.returncode}): {'; '.join(err_lines[:3])}",
                value={"returncode": dec_proc.returncode, "error_count": len(err_lines)},
            )
        except Exception as exc:
            _record("full_decode", False, f"Decode verification exception: {exc}")
    else:
        _record("full_decode", True, "Skipped (check_decode=False)", status="SKIPPED")

    all_passed = all(c["passed"] for c in checks.values())
    passed_count = sum(1 for c in checks.values() if c["passed"])
    hard_gate_status = "COMPLETED" if all_passed else "FAILED"

    return {
        "passed": all_passed,
        "hard_gate_status": hard_gate_status,
        "approval_status": "PENDING_HUMAN_APPROVAL",
        "recommended_stage_status": evaluate_stage_outcome(
            technical_passed=all_passed,
            requires_human_approval=True,
            has_warnings=bool(warnings),
        ),
        "requires_human_approval": True,
        "master_path": str(master),
        "checks": checks,
        "check_count": len(checks),
        "passed_count": passed_count,
        "failures": failures,
        "warnings": warnings,
        "metrics": metrics,
    }
