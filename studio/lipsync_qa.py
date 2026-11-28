"""Phases 6 & 7 — Lip-Sync Quality Assurance & Provider-Aware Fallback Recovery.

Inspects generated video clips for speaker isolation and lip-sync contamination:
- Measures mouth-region motion across visible face tracks and aligns with speech timing.
- Flags simultaneous mouth articulation across silent + speaking characters.
- Distinguishes speech-like periodic mouth oscillation from natural non-speech breathing.
- Flags unintended second speakers or stray speech in silent reaction shots.
- Never treats face/mouth motion alone as proof of correctness: returns REVIEW_REQUIRED
  and produces a timecoded visual inspection clip whenever automated evidence is uncertain.
- Implements bounded provider-aware fallback strategies (Options A, B, C, D) to recover
  individual defective shots without regenerating the entire film.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
import subprocess
from typing import Any, Callable

import cv2
import numpy as np

from .artifact_registry import ArtifactRecord, ArtifactRegistry, compute_sha256, inspect_media_file
from .dialogue_timing import verify_dialogue_against_asr
from .postprod import _popen_kwargs, find_ffmpeg
from .production_contract import CharacterSpec, DialogueLineSpec, QAPolicy, frames_to_seconds
from .provider_adapters import MediaProviderAdapter, ProviderGenerationRequest
from .speaker_isolation import (
    DEFAULT_MUSE_CAPABILITIES,
    MuseModelCapabilities,
    SpeakerOwnershipSpec,
    build_structured_muse_prompt,
    validate_speaker_ownership,
)

__all__ = [
    "FALLBACK_OPTIONS",
    "FaceTrackMouthSignal",
    "LipSyncQAReport",
    "FallbackAttemptRecord",
    "ShotRecoveryResult",
    "measure_mouth_motion_for_regions",
    "generate_timecoded_inspection_clip",
    "evaluate_lipsync_qa",
    "SpeakerIsolationRecoveryManager",
]

FALLBACK_OPTIONS: tuple[str, ...] = (
    "OPTION_A_ISOLATE_SPEAKER",
    "OPTION_B_SILENT_REACTION_AUDIO_OVERLAY",
    "OPTION_C_EXTERNAL_LIPSYNC",
    "OPTION_D_SHOT_REVERSE_SHOT_RECOMPOSE",
)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass
class FaceTrackMouthSignal:
    """Supporting visual signal for one tracked face's mouth region across a clip."""

    track_id: str
    character_id: str | None  # Matched character ID if known, else None
    bbox: tuple[int, int, int, int] = (0, 0, 0, 0)  # (x, y, w, h)
    mean_mouth_motion: float = 0.0  # Normalized [0..1]
    speech_like_oscillation_score: float = 0.0  # Periodic cadence [0..1] (separates speech from micro-twitch/breath)
    audio_motion_correlation: float = 0.0  # [-1..1] correlation with speech RMS envelope
    active_speaking_ratio: float = 0.0  # Fraction of dialogue frames showing speech-like mouth articulation
    identity_confidence: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class LipSyncQAReport:
    shot_id: str
    status: str  # PASS | FAIL | REVIEW_REQUIRED | UNKNOWN
    blocks_approval: bool
    expected_speaker_id: str | None
    visible_face_count: int
    apparent_speaking_faces: list[str]
    simultaneous_articulation_detected: bool
    silent_character_speech_motion_detected: bool
    unintended_second_speaker_audio: bool
    missing_active_speaker: bool
    dialogue_verified: bool | None
    inspection_clip_path: str = ""
    face_signals: list[FaceTrackMouthSignal] = field(default_factory=list)
    findings: list[str] = field(default_factory=list)
    recommended_fallback: str = ""
    evaluated_at: str = field(default_factory=_utc_now)

    def to_dict(self) -> dict[str, Any]:
        return {
            "shot_id": self.shot_id,
            "status": self.status,
            "blocks_approval": self.blocks_approval,
            "expected_speaker_id": self.expected_speaker_id,
            "visible_face_count": self.visible_face_count,
            "apparent_speaking_faces": list(self.apparent_speaking_faces),
            "simultaneous_articulation_detected": self.simultaneous_articulation_detected,
            "silent_character_speech_motion_detected": self.silent_character_speech_motion_detected,
            "unintended_second_speaker_audio": self.unintended_second_speaker_audio,
            "missing_active_speaker": self.missing_active_speaker,
            "dialogue_verified": self.dialogue_verified,
            "inspection_clip_path": self.inspection_clip_path,
            "face_signals": [f.to_dict() for f in self.face_signals],
            "findings": list(self.findings),
            "recommended_fallback": self.recommended_fallback,
            "evaluated_at": self.evaluated_at,
        }


def measure_mouth_motion_for_regions(
    video_path: Path | str,
    face_regions: list[dict[str, Any]],
    *,
    speech_window_sec: tuple[float, float] | None = None,
) -> list[FaceTrackMouthSignal]:
    """Measure frame-to-frame mouth-region motion & speech-like oscillation using OpenCV.

    Each entry in `face_regions`:
        {"track_id": "face_0", "character_id": "ETHAN", "bbox": (x, y, w, h)}
    The lower third of each face bbox is sampled as the mouth ROI.
    """
    p = Path(video_path)
    if not p.is_file() or not face_regions:
        return []

    cap = cv2.VideoCapture(str(p))
    if not cap.isOpened():
        return []

    fps = float(cap.get(cv2.CAP_PROP_FPS) or 24.0)
    prev_rois: dict[str, np.ndarray] = {}
    motion_series: dict[str, list[float]] = {str(r["track_id"]): [] for r in face_regions}
    frame_times: list[float] = []

    frame_idx = 0
    try:
        while True:
            ret, frame = cap.read()
            if not ret or frame is None:
                break
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            h_img, w_img = gray.shape[:2]
            frame_times.append(frame_idx / max(1.0, fps))

            for r in face_regions:
                tid = str(r["track_id"])
                x, y, w, h = [int(v) for v in r["bbox"]]
                # Mouth ROI = lower 38% of face bounding box, centered horizontally
                mx1 = max(0, min(w_img - 1, x + int(w * 0.20)))
                mx2 = max(mx1 + 1, min(w_img, x + int(w * 0.80)))
                my1 = max(0, min(h_img - 1, y + int(h * 0.58)))
                my2 = max(my1 + 1, min(h_img, y + int(h * 0.96)))
                roi = gray[my1:my2, mx1:mx2].astype(np.float32)

                if tid in prev_rois and prev_rois[tid].shape == roi.shape:
                    diff = float(np.mean(np.abs(roi - prev_rois[tid]))) / 255.0
                    motion_series[tid].append(diff)
                prev_rois[tid] = roi
            frame_idx += 1
    finally:
        cap.release()

    signals: list[FaceTrackMouthSignal] = []
    for r in face_regions:
        tid = str(r["track_id"])
        series = np.array(motion_series.get(tid) or [], dtype=np.float32)
        if len(series) < 3:
            signals.append(
                FaceTrackMouthSignal(
                    track_id=tid,
                    character_id=r.get("character_id"),
                    bbox=tuple(int(v) for v in r["bbox"]),
                    identity_confidence=r.get("identity_confidence"),
                )
            )
            continue

        # Filter to speech window if provided
        if speech_window_sec is not None and len(frame_times) > 1:
            t_arr = np.array(frame_times[1 : len(series) + 1], dtype=np.float32)
            mask = (t_arr >= speech_window_sec[0]) & (t_arr <= speech_window_sec[1])
            active_slice = series[mask] if np.any(mask) else series
        else:
            active_slice = series

        mean_m = float(np.mean(active_slice))
        std_m = float(np.std(active_slice))
        # Periodic speech-like oscillation: counts sign changes / peaks above baseline noise
        # Distinguishes sustained articulation from a single brief breath or twitch!
        speech_thresh = 0.025
        active_frames_ratio = float(np.mean(active_slice >= speech_thresh))
        centered = active_slice - float(np.mean(active_slice))
        zero_crossings = int(np.sum((centered[:-1] * centered[1:]) < 0)) if len(centered) > 2 else 0
        osc_rate_hz = (zero_crossings / 2.0) / max(0.1, len(active_slice) / max(1.0, fps))
        # Natural speech syllable oscillation sits around 2..8 Hz
        osc_score = min(1.0, active_frames_ratio * (1.0 if 1.2 <= osc_rate_hz <= 10.0 else 0.45) + min(0.3, std_m * 3.0))

        # Audio-window alignment proxy (higher when motion concentrates inside speech_window_sec)
        if speech_window_sec is not None and len(frame_times) > 1:
            t_arr = np.array(frame_times[1 : len(series) + 1], dtype=np.float32)
            in_m = (t_arr >= speech_window_sec[0]) & (t_arr <= speech_window_sec[1])
            if np.any(in_m) and np.any(~in_m):
                in_mean = float(np.mean(series[in_m]))
                out_mean = float(np.mean(series[~in_m]))
                corr = max(-1.0, min(1.0, (in_mean - out_mean) / max(0.02, in_mean + out_mean)))
            else:
                corr = 0.5 if active_frames_ratio >= 0.35 else 0.0
        else:
            corr = 0.5 if active_frames_ratio >= 0.35 else 0.0

        signals.append(
            FaceTrackMouthSignal(
                track_id=tid,
                character_id=r.get("character_id"),
                bbox=tuple(int(v) for v in r["bbox"]),
                mean_mouth_motion=round(mean_m, 4),
                speech_like_oscillation_score=round(osc_score, 4),
                audio_motion_correlation=round(corr, 4),
                active_speaking_ratio=round(active_frames_ratio, 4),
                identity_confidence=r.get("identity_confidence"),
            )
        )

    return signals


def generate_timecoded_inspection_clip(
    source_video: Path | str,
    out_clip_path: Path | str,
    *,
    shot_id: str,
    expected_speaker_id: str | None,
    face_signals: list[FaceTrackMouthSignal],
    reason: str = "REVIEW_REQUIRED",
    max_frames: int = 120,
) -> Path:
    """Produce a timecoded visual inspection MP4 clip with face/mouth overlays for human review."""
    src = Path(source_video)
    out = Path(out_clip_path)
    out.parent.mkdir(parents=True, exist_ok=True)

    cap = cv2.VideoCapture(str(src))
    if not cap.isOpened():
        raise RuntimeError(f"Cannot open video for inspection clip: {src}")

    fps = float(cap.get(cv2.CAP_PROP_FPS) or 24.0)
    w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 640)
    h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 360)

    tmp_avi = out.with_suffix(".tmp.avi")
    fourcc = cv2.VideoWriter_fourcc(*"MJPG")
    writer = cv2.VideoWriter(str(tmp_avi), fourcc, fps, (w, h))

    frame_idx = 0
    try:
        while frame_idx < max_frames:
            ret, frame = cap.read()
            if not ret or frame is None:
                break
            sec = frame_idx / max(1.0, fps)
            mins = int(sec // 60)
            rem_s = sec - mins * 60
            tc = f"{mins:02d}:{rem_s:06.3f} (F{frame_idx:04d})"

            # Dark banner at top
            cv2.rectangle(frame, (0, 0), (w, 46), (10, 22, 18), -1)
            cv2.putText(
                frame,
                f"QA INSPECT | {shot_id} | {tc} | EXP SPEAKER: {expected_speaker_id or 'NONE'} | {reason}",
                (10, 29),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.48,
                (110, 231, 183),
                1,
                cv2.LINE_AA,
            )

            # Overlay face bounding boxes & mouth motion scores
            for fs in face_signals:
                x, y, bw, bh = fs.bbox
                if bw > 0 and bh > 0:
                    is_exp = bool(expected_speaker_id and fs.character_id and fs.character_id.upper() == expected_speaker_id.upper())
                    col = (16, 185, 129) if is_exp else (68, 68, 239)  # Green for expected speaker, red for silent
                    cv2.rectangle(frame, (x, y), (x + bw, y + bh), col, 2)
                    lbl = f"{fs.character_id or fs.track_id} osc={fs.speech_like_oscillation_score:.2f}"
                    cv2.putText(frame, lbl, (x, max(60, y - 6)), cv2.FONT_HERSHEY_SIMPLEX, 0.45, col, 1, cv2.LINE_AA)

            writer.write(frame)
            frame_idx += 1
    finally:
        cap.release()
        writer.release()

    # Re-encode cleanly to H.264 MP4 for universal browser/player preview
    ff = find_ffmpeg()
    subprocess.run(
        [
            ff,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(tmp_avi),
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-pix_fmt",
            "yuv420p",
            str(out),
        ],
        check=True,
        timeout=60,
        **_popen_kwargs(),
    )
    tmp_avi.unlink(missing_ok=True)
    return out


def _is_speech_like(sig: FaceTrackMouthSignal) -> bool:
    """Distinguish sustained speech-like mouth articulation from brief natural breath/micro-motion."""
    return sig.speech_like_oscillation_score >= 0.45 and sig.active_speaking_ratio >= 0.30


def evaluate_lipsync_qa(
    spec: SpeakerOwnershipSpec,
    video_path: Path | str,
    *,
    character_registry: dict[str, CharacterSpec],
    dialogue_lines_by_id: dict[str, DialogueLineSpec],
    face_signals: list[FaceTrackMouthSignal] | None = None,
    face_regions: list[dict[str, Any]] | None = None,
    speech_window_sec: tuple[float, float] | None = None,
    asr_entry: dict[str, Any] | None = None,
    detected_audio_speaker_count: int | None = None,
    policy: QAPolicy | None = None,
    inspection_output_dir: Path | str | None = None,
    capabilities: MuseModelCapabilities = DEFAULT_MUSE_CAPABILITIES,
) -> LipSyncQAReport:
    """Phase 6 — Comprehensive Lip-Sync & Speaker Isolation QA Gate.

    - Flags simultaneous multi-face articulation as FAIL.
    - Flags silent character speech-like mouth motion as FAIL.
    - Flags missing active speaker or unintended second speaker in audio as FAIL.
    - Never classifies minor breathing/micro-motion as speech.
    - Never treats mouth motion alone as proof of lip-sync correctness: when ASR/identity
      evidence is missing or uncertain, returns REVIEW_REQUIRED + generates timecoded inspection clip!
    """
    pol = policy or QAPolicy()
    p = Path(video_path)
    findings: list[str] = []

    # 1. Validate speaker ownership metadata itself first
    own_val = validate_speaker_ownership(
        spec,
        character_registry=character_registry,
        dialogue_lines_by_id=dialogue_lines_by_id,
        capabilities=capabilities,
    )
    if not own_val.valid:
        return LipSyncQAReport(
            shot_id=spec.shot_id,
            status="FAIL",
            blocks_approval=True,
            expected_speaker_id=spec.active_speaker_id,
            visible_face_count=0,
            apparent_speaking_faces=[],
            simultaneous_articulation_detected=False,
            silent_character_speech_motion_detected=False,
            unintended_second_speaker_audio=False,
            missing_active_speaker=False,
            dialogue_verified=False,
            findings=[f"ownership_invalid: {e}" for e in own_val.errors],
            recommended_fallback="OPTION_D_SHOT_REVERSE_SHOT_RECOMPOSE",
        )

    if not p.is_file():
        return LipSyncQAReport(
            shot_id=spec.shot_id,
            status="FAIL",
            blocks_approval=True,
            expected_speaker_id=spec.active_speaker_id,
            visible_face_count=0,
            apparent_speaking_faces=[],
            simultaneous_articulation_detected=False,
            silent_character_speech_motion_detected=False,
            unintended_second_speaker_audio=False,
            missing_active_speaker=True,
            dialogue_verified=False,
            findings=[f"video_missing:{p}"],
            recommended_fallback="OPTION_A_ISOLATE_SPEAKER",
        )

    # 2. Extract visual mouth motion signals from real video if regions supplied
    signals = list(face_signals) if face_signals is not None else (
        measure_mouth_motion_for_regions(p, face_regions, speech_window_sec=speech_window_sec)
        if face_regions
        else []
    )

    exp_spk = (spec.active_speaker_id or "").strip().upper() or None
    silent_set = {c.strip().upper() for c in spec.silent_character_ids}

    apparent_speaking: list[str] = []
    silent_speaking_hits: list[str] = []
    active_speaker_found = False
    active_speaker_articulating = False
    uncertain_visual = False

    for sig in signals:
        cid_u = (sig.character_id or "").strip().upper()
        speaking_now = _is_speech_like(sig)
        if speaking_now:
            apparent_speaking.append(cid_u or sig.track_id)

        if exp_spk and cid_u == exp_spk:
            active_speaker_found = True
            if speaking_now:
                active_speaker_articulating = True
        elif cid_u in silent_set or (spec.shot_type in ("SILENT_REACTION", "OFFSCREEN_DIALOGUE", "ESTABLISHING_SILENT")):
            if speaking_now:
                silent_speaking_hits.append(cid_u or sig.track_id)
        elif not cid_u:
            uncertain_visual = True

        if sig.identity_confidence is not None and sig.identity_confidence < 0.70:
            uncertain_visual = True

    # 3. Evaluate Lip-Sync Defect Conditions
    simultaneous = len(apparent_speaking) >= 2 and spec.shot_type != "MULTI_SPEAKER_APPROVED"
    silent_speech = len(silent_speaking_hits) > 0

    missing_active = False
    if spec.shot_type == "SINGLE_SPEAKER" and signals and not active_speaker_found:
        missing_active = True
        findings.append(f"Expected active speaker '{exp_spk}' missing from detected visible faces.")

    if simultaneous:
        findings.append(
            f"SIMULTANEOUS_MULTI_FACE_LIP_SYNC: {len(apparent_speaking)} faces show speech-like mouth articulation "
            f"({apparent_speaking}) during single-speaker shot."
        )
    if silent_speech:
        findings.append(
            f"SILENT_CHARACTER_SPEECH_MOTION: silent character(s) {silent_speaking_hits} show speech-like mouth motion."
        )

    # 4. Audio & Dialogue Verification
    unintended_second_audio = False
    dialogue_verified: bool | None = None
    uncertain_dialogue = False

    if detected_audio_speaker_count is not None:
        if spec.shot_type in ("SILENT_REACTION", "ESTABLISHING_SILENT") and detected_audio_speaker_count > 0:
            unintended_second_audio = True
            findings.append(f"SILENT_SHOT_AUDIO_CONTAMINATION: detected {detected_audio_speaker_count} speaker(s) in silent shot.")
        elif spec.shot_type == "SINGLE_SPEAKER" and detected_audio_speaker_count > 1:
            unintended_second_audio = True
            findings.append(f"UNINTENDED_SECOND_SPEAKER_AUDIO: detected {detected_audio_speaker_count} voices in single-speaker shot.")

    shot_lines = [dialogue_lines_by_id[lid] for lid in spec.dialogue_line_ids if lid in dialogue_lines_by_id]
    if spec.shot_type in ("SILENT_REACTION", "ESTABLISHING_SILENT"):
        if asr_entry is not None:
            spoken = str(asr_entry.get("spoken_text") or "").strip()
            if len(spoken.split()) >= 2:
                unintended_second_audio = True
                dialogue_verified = False
                findings.append(f"STRANGE_SPEECH_IN_SILENT_SHOT: ASR heard '{spoken[:60]}' in silent reaction shot.")
            else:
                dialogue_verified = True
        else:
            dialogue_verified = True if detected_audio_speaker_count == 0 else None
    elif shot_lines:
        if asr_entry is not None:
            d_rep = verify_dialogue_against_asr(shot_lines, {spec.shot_id: asr_entry}, policy=pol)
            if d_rep.status == "FAIL":
                dialogue_verified = False
                findings.append(f"DIALOGUE_VERIFICATION_FAILED: missing={d_rep.missing_line_ids}, dup={d_rep.duplicate_line_ids}")
            elif d_rep.status == "REVIEW_REQUIRED":
                dialogue_verified = None
                uncertain_dialogue = True
                findings.append(f"DIALOGUE_UNCERTAIN: ASR review required for {d_rep.review_line_ids}")
            else:
                dialogue_verified = True
        else:
            dialogue_verified = None
            uncertain_dialogue = True
            findings.append("No ASR transcript provided — mouth motion alone is insufficient proof of lip-sync correctness.")

    # 5. Check active speaker lip-sync alignment (if SINGLE_SPEAKER with visual signals)
    if spec.shot_type == "SINGLE_SPEAKER" and spec.speaker_lip_sync_required and active_speaker_found:
        if not active_speaker_articulating:
            uncertain_visual = True
            findings.append(f"Active speaker '{exp_spk}' mouth motion below speech threshold during dialogue.")

    if not signals:
        uncertain_visual = True
        findings.append("No face/mouth tracking signals available; automated visual lip-sync verification is uncertain.")

    # 6. Final Verdict & Timecoded Inspection Clip on REVIEW_REQUIRED / FAIL
    hard_fail = simultaneous or silent_speech or missing_active or unintended_second_audio or (dialogue_verified is False)

    if hard_fail:
        status = "FAIL"
        blocks = True
        if simultaneous or silent_speech:
            rec_fb = "OPTION_A_ISOLATE_SPEAKER" if len(spec.visible_character_ids) >= 2 else "OPTION_B_SILENT_REACTION_AUDIO_OVERLAY"
        elif missing_active:
            rec_fb = "OPTION_A_ISOLATE_SPEAKER"
        else:
            rec_fb = "OPTION_D_SHOT_REVERSE_SHOT_RECOMPOSE"
    elif uncertain_visual or uncertain_dialogue or dialogue_verified is None:
        status = "REVIEW_REQUIRED"
        blocks = True  # Uncertain lip-sync CANNOT be silently promoted to PASS!
        rec_fb = "HUMAN_VISUAL_INSPECTION"
    else:
        status = "PASS"
        blocks = False
        rec_fb = ""

    inspection_clip = ""
    if status in ("REVIEW_REQUIRED", "FAIL") and inspection_output_dir is not None:
        try:
            insp_out = Path(inspection_output_dir) / f"inspect_{spec.shot_id}_{status.lower()}.mp4"
            generate_timecoded_inspection_clip(
                p,
                insp_out,
                shot_id=spec.shot_id,
                expected_speaker_id=exp_spk,
                face_signals=signals,
                reason=status,
            )
            inspection_clip = str(insp_out)
        except Exception as exc:
            findings.append(f"inspection_clip_error:{exc}")

    return LipSyncQAReport(
        shot_id=spec.shot_id,
        status=status,
        blocks_approval=blocks,
        expected_speaker_id=exp_spk,
        visible_face_count=len(signals),
        apparent_speaking_faces=apparent_speaking,
        simultaneous_articulation_detected=simultaneous,
        silent_character_speech_motion_detected=silent_speech,
        unintended_second_speaker_audio=unintended_second_audio,
        missing_active_speaker=missing_active,
        dialogue_verified=dialogue_verified,
        inspection_clip_path=inspection_clip,
        face_signals=signals,
        findings=findings,
        recommended_fallback=rec_fb,
    )


@dataclass
class FallbackAttemptRecord:
    attempt_index: int
    strategy: str
    artifact_id: str
    qa_status: str
    findings: list[str]
    timestamp: str = field(default_factory=_utc_now)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ShotRecoveryResult:
    shot_id: str
    recovered: bool
    final_status: str  # RECOVERED | BLOCKED | REVIEW_REQUIRED
    winning_strategy: str
    approved_artifact_ids: list[str]
    replacement_specs: list[SpeakerOwnershipSpec]
    attempts: list[FallbackAttemptRecord]
    prior_attempts_preserved: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "shot_id": self.shot_id,
            "recovered": self.recovered,
            "final_status": self.final_status,
            "winning_strategy": self.winning_strategy,
            "approved_artifact_ids": list(self.approved_artifact_ids),
            "replacement_specs": [s.to_dict() for s in self.replacement_specs],
            "attempts": [a.to_dict() for a in self.attempts],
            "prior_attempts_preserved": self.prior_attempts_preserved,
        }


class SpeakerIsolationRecoveryManager:
    """Phase 7 — Bounded, traceable single-shot recovery from Muse multi-character lip-sync defects.

    Recovers ONLY the defective shot(s) without regenerating the entire film, preserves all
    prior failed attempts in ArtifactRegistry, and NEVER silently accepts repeated contamination.
    """

    def __init__(
        self,
        *,
        max_fallback_attempts: int = 3,
        external_lipsync_processor: Callable[[SpeakerOwnershipSpec, Path, Path], Path] | None = None,
    ) -> None:
        self.max_fallback_attempts = max(1, int(max_fallback_attempts))
        self.external_lipsync_processor = external_lipsync_processor

    def build_fallback_specs(
        self,
        failed_spec: SpeakerOwnershipSpec,
        strategy: str,
    ) -> list[SpeakerOwnershipSpec]:
        """Rewrite a defective shot spec according to the chosen fallback strategy."""
        if strategy == "OPTION_A_ISOLATE_SPEAKER":
            spk = failed_spec.active_speaker_id
            return [
                SpeakerOwnershipSpec(
                    shot_id=failed_spec.shot_id,
                    shot_type="SINGLE_SPEAKER",
                    active_speaker_id=spk,
                    visible_character_ids=[spk] if spk else [],
                    silent_character_ids=[],
                    dialogue_line_ids=list(failed_spec.dialogue_line_ids),
                    camera_target=spk or "",
                    speaker_lip_sync_required=True,
                    silent_character_mouth_motion="NONE",
                    speaker_audio_source=failed_spec.speaker_audio_source,
                    reaction_character=None,
                    framing="close-up",
                    over_the_shoulder_occluded=False,
                    explicitly_approved_two_shot=False,
                )
            ]

        if strategy == "OPTION_B_SILENT_REACTION_AUDIO_OVERLAY":
            listener = failed_spec.reaction_character or (
                failed_spec.silent_character_ids[0] if failed_spec.silent_character_ids else None
            )
            return [
                SpeakerOwnershipSpec(
                    shot_id=failed_spec.shot_id,
                    shot_type="OFFSCREEN_DIALOGUE",
                    active_speaker_id=failed_spec.active_speaker_id,
                    visible_character_ids=[listener] if listener else [],
                    silent_character_ids=[listener] if listener else [],
                    dialogue_line_ids=list(failed_spec.dialogue_line_ids),
                    camera_target=listener or "",
                    speaker_lip_sync_required=False,
                    silent_character_mouth_motion="NONE",
                    speaker_audio_source=failed_spec.speaker_audio_source or (
                        failed_spec.dialogue_line_ids[0] if failed_spec.dialogue_line_ids else None
                    ),
                    reaction_character=listener,
                    framing="close-up reaction",
                    use_external_dialogue_track=True,
                )
            ]

        if strategy == "OPTION_D_SHOT_REVERSE_SHOT_RECOMPOSE":
            spk = failed_spec.active_speaker_id
            listener = failed_spec.reaction_character or (
                failed_spec.silent_character_ids[0] if failed_spec.silent_character_ids else None
            )
            shot_a = SpeakerOwnershipSpec(
                shot_id=f"{failed_spec.shot_id}_A",
                shot_type="SINGLE_SPEAKER",
                active_speaker_id=spk,
                visible_character_ids=[spk] if spk else [],
                silent_character_ids=[],
                dialogue_line_ids=list(failed_spec.dialogue_line_ids),
                camera_target=spk or "",
                speaker_lip_sync_required=True,
                silent_character_mouth_motion="NONE",
                speaker_audio_source=failed_spec.speaker_audio_source,
                reaction_character=listener,
                framing="close-up",
            )
            out = [shot_a]
            if listener:
                shot_b = SpeakerOwnershipSpec(
                    shot_id=f"{failed_spec.shot_id}_B",
                    shot_type="SILENT_REACTION",
                    active_speaker_id=None,
                    visible_character_ids=[listener],
                    silent_character_ids=[listener],
                    dialogue_line_ids=[],  # Never duplicate dialogue on reaction shot!
                    camera_target=listener,
                    speaker_lip_sync_required=False,
                    silent_character_mouth_motion="NONE",
                    speaker_audio_source=None,
                    reaction_character=listener,
                    framing="close-up reaction",
                )
                out.append(shot_b)
            return out

        return [failed_spec]

    def recover_shot(
        self,
        *,
        production_id: str,
        failed_spec: SpeakerOwnershipSpec,
        expected_duration_frames: int,
        character_registry: dict[str, CharacterSpec],
        dialogue_lines_by_id: dict[str, DialogueLineSpec],
        scene_context: dict[str, Any],
        adapter: MediaProviderAdapter,
        registry: ArtifactRegistry,
        qa_evaluator: Callable[[SpeakerOwnershipSpec, Path, str], LipSyncQAReport],
        work_dir: Path | str,
        fps_num: int = 24,
        fps_den: int = 1,
        width: int = 640,
        height: int = 360,
        strategy_order: list[str] | None = None,
        capabilities: MuseModelCapabilities = DEFAULT_MUSE_CAPABILITIES,
    ) -> ShotRecoveryResult:
        """Execute bounded fallback retries on a single defective shot while preserving all prior attempts."""
        strategies = strategy_order or [
            "OPTION_A_ISOLATE_SPEAKER",
            "OPTION_B_SILENT_REACTION_AUDIO_OVERLAY",
            "OPTION_D_SHOT_REVERSE_SHOT_RECOMPOSE",
        ]
        if self.external_lipsync_processor is not None and "OPTION_C_EXTERNAL_LIPSYNC" not in strategies:
            strategies.insert(2, "OPTION_C_EXTERNAL_LIPSYNC")

        out_root = Path(work_dir)
        out_root.mkdir(parents=True, exist_ok=True)
        attempts: list[FallbackAttemptRecord] = []

        prior_count = len(registry.list_artifacts(production_id=production_id, shot_id=failed_spec.shot_id))

        for attempt_idx, strat in enumerate(strategies[: self.max_fallback_attempts], start=1):
            candidate_specs = self.build_fallback_specs(failed_spec, strat)
            all_passed = True
            approved_ids: list[str] = []

            for sub_spec in candidate_specs:
                prompt_obj = build_structured_muse_prompt(
                    sub_spec,
                    character_registry=character_registry,
                    dialogue_lines_by_id=dialogue_lines_by_id,
                    scene_context=scene_context,
                    duration_sec=frames_to_seconds(expected_duration_frames, fps_num, fps_den),
                    capabilities=capabilities,
                )

                if strat == "OPTION_C_EXTERNAL_LIPSYNC" and self.external_lipsync_processor is not None:
                    ext_out = out_root / f"{sub_spec.shot_id}_ext_lipsync_{attempt_idx}.mp4"
                    # Pick latest attempt clip as source for external lipsync processor
                    prev_recs = registry.list_artifacts(production_id=production_id, shot_id=failed_spec.shot_id)
                    src_clip = Path(prev_recs[-1].path_or_uri) if prev_recs else ext_out
                    out_p = self.external_lipsync_processor(sub_spec, src_clip, ext_out)
                    rec = registry.ingest_and_verify_media(
                        production_id=production_id,
                        artifact_type="video_clip",
                        local_path=out_p,
                        shot_id=sub_spec.shot_id,
                        generator_provider="external_lipsync_processor",
                        expected_duration_frames=expected_duration_frames,
                        fps_num=fps_num,
                        fps_den=fps_den,
                    )
                else:
                    req = ProviderGenerationRequest(
                        request_id=f"fb_{sub_spec.shot_id}_{attempt_idx}_{strat[:8]}",
                        production_id=production_id,
                        shot_id=sub_spec.shot_id,
                        prompt_text=prompt_obj.full_prompt,
                        expected_duration_frames=expected_duration_frames,
                        fps_num=fps_num,
                        fps_den=fps_den,
                        width=width,
                        height=height,
                        reference_paths=tuple(prompt_obj.attached_reference_paths),
                        output_dir=str(out_root),
                    )
                    gen_res, rec = adapter.generate_and_register(req, registry, max_retries=0)
                    if gen_res.generation_status != "SUCCEEDED" or rec is None:
                        all_passed = False
                        attempts.append(
                            FallbackAttemptRecord(
                                attempt_index=attempt_idx,
                                strategy=strat,
                                artifact_id=rec.artifact_id if rec else "",
                                qa_status="FAIL",
                                findings=gen_res.errors or ["provider_generation_failed"],
                            )
                        )
                        break

                qa_rep = qa_evaluator(sub_spec, Path(rec.path_or_uri), strat)
                attempts.append(
                    FallbackAttemptRecord(
                        attempt_index=attempt_idx,
                        strategy=strat,
                        artifact_id=rec.artifact_id,
                        qa_status=qa_rep.status,
                        findings=qa_rep.findings,
                    )
                )

                if qa_rep.status == "PASS" and not qa_rep.blocks_approval:
                    promoted = registry.promote_artifact(rec.artifact_id, replace_existing_approved=True)
                    approved_ids.append(promoted.artifact_id)
                else:
                    registry.mark_validation_status(rec.artifact_id, "REJECTED", notes="; ".join(qa_rep.findings))
                    all_passed = False
                    break

            if all_passed and approved_ids:
                return ShotRecoveryResult(
                    shot_id=failed_spec.shot_id,
                    recovered=True,
                    final_status="RECOVERED",
                    winning_strategy=strat,
                    approved_artifact_ids=approved_ids,
                    replacement_specs=candidate_specs,
                    attempts=attempts,
                    prior_attempts_preserved=prior_count + len(attempts) - len(approved_ids),
                )

        # Bounded retries exhausted -> NEVER silently accept repeated speaker contamination!
        return ShotRecoveryResult(
            shot_id=failed_spec.shot_id,
            recovered=False,
            final_status="BLOCKED",
            winning_strategy="",
            approved_artifact_ids=[],
            replacement_specs=[],
            attempts=attempts,
            prior_attempts_preserved=prior_count + len(attempts),
        )
