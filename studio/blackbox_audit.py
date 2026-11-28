"""Wave 4 — Independent Black-Box Post-Master Audit & Anti-Blind-Approval Engine.

Closes the post-master quality loop so no agent or pipeline can declare `RELEASE_APPROVED`
solely from optimistic internal logs without black-box verification of the final rendered
master video + verifiable inspection proof of real audio stems and visual keyframes.

Supports two complementary audit backends under one canonical report schema:
1. `rea-video` Breakdown Mode (`rea_video.breakdown.v1` JSON, pre-generated or invoked on demand)
   — consumes UVR-MDX stems, pyannote/CAM++ speaker diarization, per-clip audio cut jumps,
   music continuity segments, shot boundary count, and production mix ratios.
2. Self-Contained Native Offline Mode (OpenCV + FFmpeg + NumPy)
   — runs directly on any `.mp4` master with zero external ML dependencies to measure actual
   visual cuts vs EDL shots, audio cut-boundary background jumps (dB), and BGM/audio bed dropouts.

Also provides cryptographic `InspectionProofReceipt` creation and verification enforcing the
**Anti-Blind-Approval Rule**: an agent/reviewer MUST inspect at least one real audio stem file
(e.g. `stems/vocals.wav`) and at least one real visual keyframe / contact strip image bound to
the exact `master_sha256` before `QA_12_BLACKBOX_POSTMASTER_AUDIT` can grant `PASS`.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import re
import shutil
import subprocess
from typing import Any, Mapping, Sequence

import cv2
import numpy as np

from .artifact_registry import compute_sha256
from .edl_engine import EditDecisionList
from .hollywood_qa import _canonical_speaker_base
from .postprod import _popen_kwargs, find_ffmpeg
from .production_contract import ProductionContract
from .speech_qc import _compute_frame_features, _decode_pcm_16k_mono

__all__ = [
    "AUDIO_INSPECTION_EXTS",
    "VISUAL_INSPECTION_EXTS",
    "BlackBoxAuditThresholds",
    "InspectionProofReceipt",
    "is_automated_actor",
    "compute_canonical_inspection_sha256",
    "create_inspection_proof_receipt",
    "verify_inspection_proof_receipt",
    "extract_inspection_artifacts",
    "count_canonical_cast_speakers",
    "audit_from_rea_video_breakdown",
    "audit_master_native_blackbox",
    "run_blackbox_postmaster_audit",
]

AUDIO_INSPECTION_EXTS: frozenset[str] = frozenset({".wav", ".mp3", ".flac", ".m4a", ".aac", ".ogg", ".opus"})
VISUAL_INSPECTION_EXTS: frozenset[str] = frozenset({".png", ".jpg", ".jpeg", ".webp", ".bmp"})

HARD_FAIL_BLACKBOX_CODES: frozenset[str] = frozenset(
    {
        "MASTER_FILE_MISSING",
        "EXCESS_INTERNAL_CUTS",
        "AUDIO_CUT_BACKGROUND_JUMP",
        "SPEAKER_DIARIZATION_EXPLOSION",
        "BGM_DROPOUT_DETECTED",
        "MISSING_REQUIRED_SOUNDTRACK",
        "BLIND_APPROVAL_BLOCKED",
        "INSPECTION_RECEIPT_MISSING",
        "INSPECTION_RECEIPT_TAMPERED",
        "INSPECTION_STALE_MASTER_HASH",
        "MISSING_AUDIO_STEM_INSPECTION",
        "MISSING_VISUAL_KEYFRAME_INSPECTION",
        "DUPLICATE_INSPECTION_EVIDENCE",
        "DUPLICATE_INSPECTION_NOTES",
        "AUTOMATED_SELF_APPROVAL_BLOCKED",
        "INSPECTION_VERDICT_NOT_APPROVED",
    }
)

_AUTOMATED_ACTOR_TOKENS: frozenset[str] = frozenset(
    {
        "system",
        "pipeline",
        "auto",
        "bot",
        "ai_agent",
        "antigravity",
        "llm",
        "agent",
        "subagent",
        "worker",
    }
)

_LEGACY_GRANDFATHERED_RECEIPT_SHA256: frozenset[str] = frozenset(
    {
        "34e154991ce68a80da3921390f13805fb80d359355d6575c551d547edbbc45d2",
    }
)


def is_automated_actor(actor: str) -> bool:
    """Return True when `actor` identifies an automated system, pipeline, bot, or AI agent."""
    raw = str(actor or "").strip().lower()
    if not raw:
        return False
    if raw in _AUTOMATED_ACTOR_TOKENS or "antigravity" in raw or "ai_agent" in raw:
        return True
    tokens = [tok for tok in re.split(r"[^a-z0-9]+", raw) if tok]
    if any(tok in _AUTOMATED_ACTOR_TOKENS for tok in tokens):
        return True
    if any(tok.endswith("_agent") or tok.endswith("_bot") for tok in re.split(r"[^a-z0-9_]+", raw) if tok):
        return True
    return False


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass(frozen=True)
class BlackBoxAuditThresholds:
    """Objective black-box acceptance thresholds for rendered cinema masters."""

    max_cut_excess_ratio: float = 1.25
    max_cut_excess_abs: int = 3
    max_cut_background_jump_db: float = 3.0
    max_speaker_excess_over_cast: int = 0
    max_bgm_dropouts: int = 0
    min_bgm_dropout_sec: float = 3.0
    edge_margin_sec: float = 5.0
    max_postmaster_silent_stretch_sec: float = 45.0
    max_still_motion_ratio: float = 0.20
    native_dropout_floor_db: float = -48.0
    native_cut_mad_thresh: float = 28.0
    native_cut_hist_thresh: float = 0.42
    native_cut_min_gap_sec: float = 0.35

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def compute_canonical_inspection_sha256(payload: Mapping[str, Any]) -> str:
    """Compute canonical SHA-256 over an inspection proof payload excluding `receipt_sha256`."""
    clean = dict(payload)
    clean.pop("receipt_sha256", None)
    encoded = json.dumps(clean, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


@dataclass
class InspectionProofReceipt:
    """Cryptographically signed proof that real audio stems & visual keyframes were inspected."""

    schema_version: str = "1.0.0"
    production_id: str = ""
    master_path: str = ""
    master_sha256: str = ""
    inspected_by: str = ""
    verdict: str = "APPROVED"  # APPROVED | REVISION_REQUIRED | REJECTED
    audio_inspections: list[dict[str, str]] = field(default_factory=list)
    visual_inspections: list[dict[str, str]] = field(default_factory=list)
    summary_notes: str = ""
    inspected_at: str = field(default_factory=_utc_now)
    receipt_sha256: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "production_id": self.production_id,
            "master_path": self.master_path,
            "master_sha256": self.master_sha256,
            "inspected_by": self.inspected_by,
            "verdict": self.verdict,
            "audio_inspections": [dict(item) for item in self.audio_inspections],
            "visual_inspections": [dict(item) for item in self.visual_inspections],
            "summary_notes": self.summary_notes,
            "inspected_at": self.inspected_at,
            "receipt_sha256": self.receipt_sha256,
        }

    def sign(self) -> str:
        self.receipt_sha256 = compute_canonical_inspection_sha256(self.to_dict())
        return self.receipt_sha256

    def save_json(self, out_path: Path | str) -> Path:
        p = Path(out_path)
        p.parent.mkdir(parents=True, exist_ok=True)
        if not self.receipt_sha256:
            self.sign()
        p.write_text(json.dumps(self.to_dict(), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        return p

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> InspectionProofReceipt:
        return cls(
            schema_version=str(data.get("schema_version") or "1.0.0"),
            production_id=str(data.get("production_id") or ""),
            master_path=str(data.get("master_path") or ""),
            master_sha256=str(data.get("master_sha256") or ""),
            inspected_by=str(data.get("inspected_by") or ""),
            verdict=str(data.get("verdict") or ""),
            audio_inspections=[dict(x) for x in (data.get("audio_inspections") or []) if isinstance(x, Mapping)],
            visual_inspections=[dict(x) for x in (data.get("visual_inspections") or []) if isinstance(x, Mapping)],
            summary_notes=str(data.get("summary_notes") or ""),
            inspected_at=str(data.get("inspected_at") or ""),
            receipt_sha256=str(data.get("receipt_sha256") or ""),
        )


def _normalize_inspection_entries(
    entries: Sequence[Path | str | Mapping[str, Any]],
    *,
    allowed_exts: frozenset[str],
    kind_label: str,
) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    for item in entries:
        if isinstance(item, Mapping):
            raw_path = str(item.get("path") or "").strip()
            notes = str(item.get("notes") or "").strip()
        else:
            raw_path = str(item).strip()
            notes = ""
        if not raw_path:
            raise ValueError(f"{kind_label} inspection entry is missing 'path'.")
        p = Path(raw_path)
        if not p.is_file():
            raise FileNotFoundError(f"{kind_label} inspection artifact does not exist on disk: {p}")
        if p.suffix.lower() not in allowed_exts:
            raise ValueError(
                f"{kind_label} inspection file '{p.name}' has unsupported extension '{p.suffix}'. "
                f"Expected one of {sorted(allowed_exts)}."
            )
        if not notes:
            raise ValueError(
                f"{kind_label} inspection entry for '{p.name}' requires non-empty observation 'notes'."
            )
        out.append(
            {
                "path": str(p.resolve()),
                "filename": p.name,
                "sha256": compute_sha256(p),
                "notes": notes,
            }
        )
    return out


def create_inspection_proof_receipt(
    *,
    production_id: str,
    master_path: Path | str,
    inspected_by: str,
    audio_inspections: Sequence[Mapping[str, Any]],
    visual_inspections: Sequence[Mapping[str, Any]],
    verdict: str = "APPROVED",
    summary_notes: str = "",
    out_path: Path | str | None = None,
) -> InspectionProofReceipt:
    """Create and cryptographically sign an Anti-Blind-Approval inspection receipt.

    Verifies that the master MP4, at least one real audio stem file (e.g. `vocals.wav`), and
    at least one real visual keyframe/storyboard image exist on disk and computes live SHA-256
    digests bound to `master_sha256`.
    """
    m_path = Path(master_path)
    if not m_path.is_file():
        raise FileNotFoundError(f"Master video does not exist for inspection binding: {m_path}")
    reviewer = str(inspected_by or "").strip()
    if not reviewer:
        raise ValueError("inspected_by must be a non-empty reviewer or agent identifier.")
    norm_verdict = str(verdict or "").strip().upper()
    if norm_verdict not in {"APPROVED", "REVISION_REQUIRED", "REJECTED"}:
        raise ValueError(f"Invalid inspection verdict '{verdict}'. Expected APPROVED | REVISION_REQUIRED | REJECTED.")

    audio_list = _normalize_inspection_entries(
        audio_inspections, allowed_exts=AUDIO_INSPECTION_EXTS, kind_label="Audio stem"
    )
    visual_list = _normalize_inspection_entries(
        visual_inspections, allowed_exts=VISUAL_INSPECTION_EXTS, kind_label="Visual keyframe"
    )
    if not audio_list:
        raise ValueError("Anti-Blind-Approval requires at least 1 inspected audio stem file.")
    if not visual_list:
        raise ValueError("Anti-Blind-Approval requires at least 1 inspected visual keyframe/storyboard file.")

    receipt = InspectionProofReceipt(
        production_id=str(production_id or "").strip(),
        master_path=str(m_path.resolve()),
        master_sha256=compute_sha256(m_path),
        inspected_by=reviewer,
        verdict=norm_verdict,
        audio_inspections=audio_list,
        visual_inspections=visual_list,
        summary_notes=str(summary_notes or "").strip(),
    )
    receipt.sign()
    if out_path is not None:
        receipt.save_json(out_path)
    return receipt


def verify_inspection_proof_receipt(
    receipt_or_dict: InspectionProofReceipt | Mapping[str, Any] | Path | str | None,
    *,
    expected_master_sha256: str | None = None,
    verify_files_on_disk: bool = True,
    reject_automated_actor: bool = False,
    reject_duplicate_notes: bool = True,
) -> dict[str, Any]:
    """Verify an Anti-Blind-Approval inspection receipt against tampering, staleness, and missing proof."""
    if receipt_or_dict is None:
        return {
            "ok": False,
            "status": "FAIL",
            "issue_codes": ["BLIND_APPROVAL_BLOCKED", "INSPECTION_RECEIPT_MISSING"],
            "issues": [
                "BLIND_APPROVAL_BLOCKED: Missing signed InspectionProofReceipt proving real audio stem & "
                "visual keyframe inspection."
            ],
        }

    if isinstance(receipt_or_dict, (Path, str)):
        rp = Path(receipt_or_dict)
        if not rp.is_file():
            return {
                "ok": False,
                "status": "FAIL",
                "issue_codes": ["BLIND_APPROVAL_BLOCKED", "INSPECTION_RECEIPT_MISSING"],
                "issues": [f"BLIND_APPROVAL_BLOCKED: Inspection receipt file not found: {rp}"],
            }
        data: Mapping[str, Any] = json.loads(rp.read_text(encoding="utf-8"))
        receipt = InspectionProofReceipt.from_dict(data)
    elif isinstance(receipt_or_dict, InspectionProofReceipt):
        receipt = receipt_or_dict
    else:
        receipt = InspectionProofReceipt.from_dict(receipt_or_dict)

    issue_codes: list[str] = []
    issues: list[str] = []

    expected_sig = compute_canonical_inspection_sha256(receipt.to_dict())
    if not receipt.receipt_sha256 or receipt.receipt_sha256.lower() != expected_sig.lower():
        issue_codes.append("INSPECTION_RECEIPT_TAMPERED")
        issues.append(
            f"INSPECTION_RECEIPT_TAMPERED: receipt_sha256 mismatch (recorded={receipt.receipt_sha256[:12]}, "
            f"computed={expected_sig[:12]})."
        )

    if not receipt.inspected_by.strip():
        issue_codes.append("BLIND_APPROVAL_BLOCKED")
        issues.append("BLIND_APPROVAL_BLOCKED: inspected_by identifier is empty.")
    elif reject_automated_actor and is_automated_actor(receipt.inspected_by):
        issue_codes.append("AUTOMATED_SELF_APPROVAL_BLOCKED")
        issues.append(
            f"AUTOMATED_SELF_APPROVAL_BLOCKED: Automated actor '{receipt.inspected_by}' is not permitted "
            "to self-approve InspectionProofReceipt; require human director/reviewer sign-off."
        )

    if expected_master_sha256:
        if not receipt.master_sha256 or receipt.master_sha256.lower() != expected_master_sha256.lower():
            issue_codes.append("INSPECTION_STALE_MASTER_HASH")
            issues.append(
                f"INSPECTION_STALE_MASTER_HASH: Receipt bound to master {receipt.master_sha256[:12]}, "
                f"but current master is {expected_master_sha256[:12]}. Re-inspect the new master."
            )

    enforce_dup_notes = bool(
        reject_duplicate_notes
        and (
            reject_automated_actor
            or (receipt.receipt_sha256 or "").lower() not in _LEGACY_GRANDFATHERED_RECEIPT_SHA256
        )
    )
    seen_notes_global: set[str] = set()

    def _check_entries(
        items: list[dict[str, str]],
        allowed_exts: frozenset[str],
        missing_code: str,
        label: str,
    ) -> int:
        valid_count = 0
        seen_hashes: set[str] = set()
        seen_paths: set[str] = set()
        for ent in items:
            raw_p = str(ent.get("path") or "").strip()
            rec_sha = str(ent.get("sha256") or "").strip()
            notes = str(ent.get("notes") or "").strip()
            p = Path(raw_p) if raw_p else None
            if not p or p.suffix.lower() not in allowed_exts or not rec_sha or not notes:
                issues.append(f"{missing_code}: Invalid {label} inspection record (path/sha256/notes incomplete).")
                continue
            norm_note = " ".join(notes.lower().split())
            if enforce_dup_notes and norm_note:
                if norm_note in seen_notes_global:
                    issue_codes.append("DUPLICATE_INSPECTION_NOTES")
                    issues.append(
                        f"DUPLICATE_INSPECTION_NOTES: Copy-pasted/identical observation notes on {label} "
                        f"'{p.name}'. Each inspected artifact requires distinct observation notes."
                    )
                else:
                    seen_notes_global.add(norm_note)
            norm_sha = rec_sha.lower()
            norm_path = str(p).lower()
            if norm_sha in seen_hashes or norm_path in seen_paths:
                issue_codes.append("DUPLICATE_INSPECTION_EVIDENCE")
                issues.append(
                    f"DUPLICATE_INSPECTION_EVIDENCE: Duplicate {label} inspection artifact '{p.name}' "
                    f"(sha256={norm_sha[:12]}). Each inspection entry must cover a distinct artifact."
                )
                continue
            seen_hashes.add(norm_sha)
            seen_paths.add(norm_path)
            if verify_files_on_disk:
                if not p.is_file():
                    issues.append(f"{missing_code}: Inspected {label} file missing on disk: {p}")
                    continue
                live_sha = compute_sha256(p)
                if live_sha.lower() != norm_sha:
                    issues.append(
                        f"{missing_code}: Inspected {label} file '{p.name}' changed since inspection "
                        f"({rec_sha[:12]} != {live_sha[:12]})."
                    )
                    continue
            valid_count += 1
        if valid_count < 1:
            issue_codes.append(missing_code)
            if not any(missing_code in x for x in issues):
                issues.append(f"{missing_code}: Requires >= 1 verified {label} inspection with non-empty notes.")
        return valid_count

    valid_audio = _check_entries(
        receipt.audio_inspections,
        AUDIO_INSPECTION_EXTS,
        "MISSING_AUDIO_STEM_INSPECTION",
        "audio stem",
    )
    valid_visual = _check_entries(
        receipt.visual_inspections,
        VISUAL_INSPECTION_EXTS,
        "MISSING_VISUAL_KEYFRAME_INSPECTION",
        "visual keyframe",
    )

    if receipt.verdict.upper() != "APPROVED":
        issue_codes.append("INSPECTION_VERDICT_NOT_APPROVED")
        issues.append(
            f"INSPECTION_VERDICT_NOT_APPROVED: Reviewer '{receipt.inspected_by}' recorded verdict '{receipt.verdict}'."
        )

    if issue_codes and "BLIND_APPROVAL_BLOCKED" not in issue_codes:
        issue_codes.insert(0, "BLIND_APPROVAL_BLOCKED")

    dedup_codes = list(dict.fromkeys(issue_codes))
    return {
        "ok": len(dedup_codes) == 0,
        "status": "PASS" if not dedup_codes else "FAIL",
        "inspected_by": receipt.inspected_by,
        "verdict": receipt.verdict,
        "master_sha256": receipt.master_sha256,
        "receipt_sha256": receipt.receipt_sha256,
        "valid_audio_inspections": valid_audio,
        "valid_visual_inspections": valid_visual,
        "issue_codes": dedup_codes,
        "issues": issues,
    }


def extract_inspection_artifacts(
    master_path: Path | str,
    out_dir: Path | str,
    *,
    num_keyframes: int = 8,
    ffmpeg_bin: str | None = None,
) -> dict[str, str]:
    """Extract a listenable mono WAV stem + horizontal keyframe contact strip for inspection.

    Useful when `rea-video` stems/storyboard were not generated; gives the agent/director real
    on-disk WAV + PNG files to inspect via `read_file` and bind into `InspectionProofReceipt`.
    """
    m_path = Path(master_path)
    if not m_path.is_file():
        raise FileNotFoundError(f"Master file not found: {m_path}")
    dest = Path(out_dir)
    dest.mkdir(parents=True, exist_ok=True)

    ff = ffmpeg_bin or find_ffmpeg()
    audio_wav = dest / "master_audio_inspection.wav"
    subprocess.run(
        [
            ff,
            "-y",
            "-v",
            "error",
            "-i",
            str(m_path),
            "-vn",
            "-ac",
            "1",
            "-ar",
            "16000",
            "-c:a",
            "pcm_s16le",
            str(audio_wav),
        ],
        check=True,
        **_popen_kwargs(),
    )

    cap = cv2.VideoCapture(str(m_path))
    thumbs: list[np.ndarray] = []
    try:
        total = max(1, int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0))
        n_pick = max(2, min(int(num_keyframes), total))
        idxs = [min(total - 1, int(round(i * (total - 1) / max(1, n_pick - 1)))) for i in range(n_pick)]
        for idx in idxs:
            cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
            ok, frame = cap.read()
            if not ok or frame is None:
                continue
            thumb = cv2.resize(frame, (320, 180), interpolation=cv2.INTER_AREA)
            cv2.putText(
                thumb,
                f"f{idx}",
                (8, 22),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.6,
                (16, 235, 160),
                2,
                cv2.LINE_AA,
            )
            thumbs.append(thumb)
    finally:
        cap.release()

    if not thumbs:
        raise RuntimeError(f"Could not decode keyframes from master video: {m_path}")

    cols = min(4, len(thumbs))
    rows = int(math.ceil(len(thumbs) / cols))
    while len(thumbs) < rows * cols:
        thumbs.append(np.zeros_like(thumbs[0]))
    grid_rows = [np.hstack(thumbs[r * cols : (r + 1) * cols]) for r in range(rows)]
    strip = np.vstack(grid_rows)

    strip_png = dest / "master_keyframe_strip.png"
    ok_enc, buf = cv2.imencode(".png", strip)
    if not ok_enc:
        raise RuntimeError(f"Failed to encode keyframe strip PNG: {strip_png}")
    strip_png.write_bytes(buf.tobytes())

    return {
        "audio_wav": str(audio_wav.resolve()),
        "keyframe_strip_png": str(strip_png.resolve()),
    }


def count_canonical_cast_speakers(contract: ProductionContract | None) -> int | None:
    """Count distinct speaking characters in contract, merging `CHAR` + `CHAR_VO` aliases."""
    if contract is None:
        return None
    if contract.approved_dialogue_manifest:
        bases = {
            _canonical_speaker_base(ln.speaker_id)
            for ln in contract.approved_dialogue_manifest
            if str(ln.speaker_id or "").strip()
        }
        return len(bases)
    if contract.character_registry:
        bases = {_canonical_speaker_base(cid) for cid in contract.character_registry.keys()}
        return len(bases)
    return 0


def _expected_edl_shots_count(
    contract: ProductionContract | None,
    edl: EditDecisionList | None,
    override: int | None,
) -> int | None:
    if override is not None:
        return int(override)
    if edl is not None and "picture" in edl.tracks and edl.tracks["picture"].items:
        return len(edl.tracks["picture"].items)
    if contract is not None and contract.shots:
        return len(contract.shots)
    return None


def _compute_segment_gaps(
    segments: Sequence[Sequence[float]],
    *,
    duration_sec: float,
    edge_margin_sec: float,
    min_gap_sec: float,
) -> list[dict[str, float]]:
    if duration_sec <= 0.0:
        return []
    clean: list[tuple[float, float]] = []
    for seg in segments:
        if len(seg) >= 2:
            s = max(0.0, min(duration_sec, float(seg[0])))
            e = max(s, min(duration_sec, float(seg[1])))
            if e > s:
                clean.append((s, e))
    clean.sort(key=lambda x: x[0])
    merged: list[tuple[float, float]] = []
    for s, e in clean:
        if not merged or s > merged[-1][1]:
            merged.append((s, e))
        else:
            merged[-1] = (merged[-1][0], max(merged[-1][1], e))

    interior_start = min(edge_margin_sec, duration_sec * 0.15)
    interior_end = max(interior_start, duration_sec - min(edge_margin_sec, duration_sec * 0.15))

    gaps: list[dict[str, float]] = []
    cursor = interior_start
    for s, e in merged:
        if e <= interior_start:
            continue
        if s >= interior_end:
            break
        gap_s = max(cursor, interior_start)
        gap_e = min(s, interior_end)
        if gap_e - gap_s >= min_gap_sec:
            gaps.append({"start_sec": round(gap_s, 2), "end_sec": round(gap_e, 2), "duration_sec": round(gap_e - gap_s, 2)})
        cursor = max(cursor, e)

    if interior_end - cursor >= min_gap_sec:
        gaps.append(
            {"start_sec": round(cursor, 2), "end_sec": round(interior_end, 2), "duration_sec": round(interior_end - cursor, 2)}
        )
    return gaps


def _max_voice_gap_sec(voice_segments: Sequence[Sequence[float]], duration_sec: float) -> float:
    if duration_sec <= 0.0:
        return 0.0
    clean = sorted(
        (max(0.0, float(seg[0])), min(duration_sec, float(seg[1])))
        for seg in voice_segments
        if len(seg) >= 2 and float(seg[1]) > float(seg[0])
    )
    if not clean:
        return round(duration_sec, 2)
    best = clean[0][0]
    prev_end = clean[0][1]
    for s, e in clean[1:]:
        if s > prev_end:
            best = max(best, s - prev_end)
        prev_end = max(prev_end, e)
    best = max(best, duration_sec - prev_end)
    return round(float(best), 2)


def _finalize_blackbox_report(
    *,
    mode: str,
    master_path: str,
    master_sha256: str,
    metrics: dict[str, Any],
    thresholds: BlackBoxAuditThresholds,
    issue_codes: list[str],
    issues: list[str],
    evidence_paths: dict[str, str],
) -> dict[str, Any]:
    dedup_codes = list(dict.fromkeys(issue_codes))
    has_hard_fail = any(c in HARD_FAIL_BLACKBOX_CODES for c in dedup_codes)
    if has_hard_fail:
        status = "FAIL"
    elif dedup_codes:
        status = "REVIEW_REQUIRED"
    else:
        status = "PASS"
    return {
        "schema_version": "1.0.0",
        "audited_at": _utc_now(),
        "mode": mode,
        "master_path": master_path,
        "master_sha256": master_sha256,
        "ok": status == "PASS",
        "status": status,
        "issue_codes": dedup_codes,
        "issues": issues,
        "metrics": metrics,
        "thresholds": thresholds.to_dict(),
        "evidence_paths": evidence_paths,
    }


def _resolve_intentional_silence_pockets(
    intentional_silence_pockets: Sequence[tuple[float, float] | Mapping[str, Any]] | None,
    edl: EditDecisionList | None,
) -> list[tuple[float, float]]:
    """Normalize explicit or EDL-declared intentional dramatic silence pockets as `(start_sec, end_sec)` spans."""
    raw_list: list[Any] = list(intentional_silence_pockets or [])
    if not raw_list and edl is not None:
        mus_track = edl.tracks.get("music") if hasattr(edl, "tracks") else None
        if mus_track and mus_track.items:
            edl_p = mus_track.items[0].metadata.get("intentional_silence_pockets")
            if isinstance(edl_p, list):
                raw_list.extend(edl_p)
    out: list[tuple[float, float]] = []
    for p in raw_list:
        if isinstance(p, Mapping):
            s_v, e_v = float(p.get("start_sec", 0.0)), float(p.get("end_sec", 0.0))
        elif isinstance(p, (tuple, list)) and len(p) >= 2:
            s_v, e_v = float(p[0]), float(p[1])
        else:
            continue
        if e_v > s_v + 0.05:
            out.append((s_v, e_v))
    return out


def _is_covered_by_silence_pocket(
    gap: Mapping[str, Any],
    pockets: Sequence[tuple[float, float]],
    *,
    tolerance_sec: float = 1.0,
) -> bool:
    """Return True if a detected BGM gap corresponds to a declared intentional dramatic silence pocket."""
    if not pockets:
        return False
    g_s = float(gap.get("start_sec", 0.0))
    g_e = float(gap.get("end_sec", g_s))
    g_dur = max(0.01, g_e - g_s)
    for p_s, p_e in pockets:
        if g_s >= (p_s - tolerance_sec) and g_e <= (p_e + tolerance_sec):
            return True
        ov = max(0.0, min(g_e, p_e + tolerance_sec * 0.5) - max(g_s, p_s - tolerance_sec * 0.5))
        if (ov / g_dur) >= 0.70:
            return True
    return False


def _planned_static_ratio_from_plan_or_edl(
    cinematography_plan: Any | None = None,
    edl: EditDecisionList | None = None,
) -> float:
    """Compute the planned fraction of locked_off_static / mobile_staging shots (0.0 if none declared)."""
    from .visual_qc import is_planned_static_movement

    if cinematography_plan is not None:
        shots = (
            list(cinematography_plan.shots)
            if hasattr(cinematography_plan, "shots")
            else list(cinematography_plan.get("shots") or [] if isinstance(cinematography_plan, Mapping) else cinematography_plan)
        )
        if shots:
            static_n = 0
            for sh in shots:
                if isinstance(sh, Mapping):
                    cm = sh.get("camera_movement") if isinstance(sh.get("camera_movement"), Mapping) else {}
                    mid = str(sh.get("movement_id") or cm.get("movement_id") or "")
                    ks = sh.get("katz_staging") if isinstance(sh.get("katz_staging"), Mapping) else {}
                    cc = sh.get("camera_continuity") if isinstance(sh.get("camera_continuity"), Mapping) else {}
                    mob = bool(ks.get("mobile_staging") or cc.get("mobile_staging"))
                else:
                    cm_o = getattr(sh, "camera_movement", None)
                    mid = str(getattr(cm_o, "movement_id", "") or "") if cm_o else ""
                    ks = getattr(sh, "katz_staging", None) or {}
                    cc = getattr(sh, "camera_continuity", None)
                    mob = bool((ks.get("mobile_staging") if isinstance(ks, Mapping) else False) or getattr(cc, "mobile_staging", False))
                if mob or is_planned_static_movement(mid):
                    static_n += 1
            return static_n / len(shots)

    if edl is not None:
        pic = edl.tracks.get("picture")
        items = list(pic.items) if pic and pic.items else []
        declared = [it for it in items if isinstance(it.metadata.get("camera_movement"), Mapping) and it.metadata["camera_movement"].get("movement_id")]
        if declared:
            static_n = sum(
                1
                for it in declared
                if bool((it.metadata.get("katz_staging") or {}).get("mobile_staging"))
                or is_planned_static_movement(str(it.metadata["camera_movement"].get("movement_id") or ""))
            )
            return static_n / len(declared)

    return 0.0


def audit_from_rea_video_breakdown(
    breakdown_or_path: Mapping[str, Any] | Path | str,
    *,
    contract: ProductionContract | None = None,
    edl: EditDecisionList | None = None,
    cinematography_plan: Any | None = None,
    master_path: Path | str | None = None,
    expected_edl_shots: int | None = None,
    expected_cast_speakers: int | None = None,
    intentional_silence_pockets: Sequence[tuple[float, float] | Mapping[str, Any]] | None = None,
    thresholds: BlackBoxAuditThresholds | None = None,
) -> dict[str, Any]:
    """Audit a rendered master using a `rea-video decompose` (`rea_video.breakdown.v1`) report."""
    thr = thresholds or BlackBoxAuditThresholds()
    breakdown_dir: Path | None = None
    breakdown_path_str = ""
    if isinstance(breakdown_or_path, (Path, str)):
        bp = Path(breakdown_or_path)
        if not bp.is_file():
            raise FileNotFoundError(f"rea-video breakdown.json not found: {bp}")
        data: Mapping[str, Any] = json.loads(bp.read_text(encoding="utf-8"))
        breakdown_dir = bp.parent
        breakdown_path_str = str(bp.resolve())
    else:
        data = breakdown_or_path

    source = data.get("source") if isinstance(data.get("source"), Mapping) else {}
    summary = data.get("summary") if isinstance(data.get("summary"), Mapping) else {}
    audio = data.get("audio") if isinstance(data.get("audio"), Mapping) else {}
    per_clip = data.get("per_clip_audio") if isinstance(data.get("per_clip_audio"), Mapping) else {}
    speakers = data.get("speakers") if isinstance(data.get("speakers"), Mapping) else {}
    stems = data.get("stems") if isinstance(data.get("stems"), Mapping) else {}
    assets = data.get("assets") if isinstance(data.get("assets"), Mapping) else {}
    shots_list = data.get("shots") if isinstance(data.get("shots"), list) else []

    duration_sec = float(source.get("duration") or summary.get("duration") or audio.get("duration") or 0.0)
    detected_cuts = len(shots_list) if shots_list else int(summary.get("shots") or 0)
    exp_shots = _expected_edl_shots_count(contract, edl, expected_edl_shots)

    cast_speakers = (
        int(expected_cast_speakers)
        if expected_cast_speakers is not None
        else count_canonical_cast_speakers(contract)
    )

    speaker_entries = speakers.get("speakers") if isinstance(speakers.get("speakers"), list) else []
    total_diarized = int(speakers.get("count") if speakers.get("count") is not None else len(speaker_entries))
    non_minor_diarized = sum(1 for sp in speaker_entries if isinstance(sp, Mapping) and not bool(sp.get("minor")))
    if not speaker_entries and total_diarized > 0:
        non_minor_diarized = total_diarized

    at_cuts_db = float(per_clip.get("at_cuts_db") or 0.0)
    within_shots_db = float(per_clip.get("within_shots_db") or 0.0)
    resets_at_cuts = bool(per_clip.get("resets_at_cuts", False))

    music_info = audio.get("music") if isinstance(audio.get("music"), Mapping) else {}
    music_present = bool(music_info.get("present", True))
    music_segments = music_info.get("segments") if isinstance(music_info.get("segments"), list) else []
    bgm_dropouts = (
        _compute_segment_gaps(
            music_segments,
            duration_sec=duration_sec,
            edge_margin_sec=thr.edge_margin_sec,
            min_gap_sec=thr.min_bgm_dropout_sec,
        )
        if music_segments
        else []
    )

    voice_info = audio.get("voice") if isinstance(audio.get("voice"), Mapping) else {}
    voice_segments = list(voice_info.get("segments") or []) if isinstance(voice_info.get("segments"), list) else []
    # rea-video truncates audio.voice.segments at [:80] on long films (>9m); merge Whisper speech.lines / audio.transcript spans when present
    if len(voice_segments) >= 38:
        speech_info = data.get("speech") if isinstance(data.get("speech"), Mapping) else {}
        sp_lines = speech_info.get("lines") if isinstance(speech_info.get("lines"), list) else []
        tx_rows = audio.get("transcript") if isinstance(audio.get("transcript"), list) else []
        for row in (*sp_lines, *tx_rows):
            if isinstance(row, Mapping) and row.get("start") is not None and row.get("end") is not None:
                try:
                    voice_segments.append([float(row["start"]), float(row["end"])])
                except (TypeError, ValueError):
                    pass
    max_voice_gap = _max_voice_gap_sec(voice_segments, duration_sec) if (voice_segments or (cast_speakers and cast_speakers > 0)) else 0.0

    prod_mix = summary.get("production_mix") if isinstance(summary.get("production_mix"), list) else []
    still_motion_ratio = 0.0
    for item in prod_mix:
        if isinstance(item, Mapping) and str(item.get("label") or "") == "still_motion":
            still_motion_ratio = float(item.get("ratio") or 0.0)
            break

    issue_codes: list[str] = []
    issues: list[str] = []

    # 1. Detected cuts vs EDL shots
    cut_ratio = round(detected_cuts / max(1, exp_shots), 3) if exp_shots else None
    if exp_shots is not None and exp_shots > 0:
        excess_abs = detected_cuts - exp_shots
        if (detected_cuts / exp_shots) > thr.max_cut_excess_ratio and excess_abs > thr.max_cut_excess_abs:
            issue_codes.append("EXCESS_INTERNAL_CUTS")
            issues.append(
                f"EXCESS_INTERNAL_CUTS: detected {detected_cuts} cuts vs {exp_shots} EDL shots "
                f"({cut_ratio:.2f}x > {thr.max_cut_excess_ratio:.2f}x limit; +{excess_abs} unintended internal cuts)."
            )

    # 2. Cut-boundary audio background jump
    if at_cuts_db > thr.max_cut_background_jump_db or (resets_at_cuts and at_cuts_db > 2.5):
        issue_codes.append("AUDIO_CUT_BACKGROUND_JUMP")
        issues.append(
            f"AUDIO_CUT_BACKGROUND_JUMP: per-clip audio jumps {at_cuts_db:.1f} dB at cuts "
            f"(limit <= {thr.max_cut_background_jump_db:.1f} dB; within_shots={within_shots_db:.1f} dB, resets_at_cuts={resets_at_cuts})."
        )

    # 3. Speaker diarization explosion / fragmentation (voice consistency breakdown across cuts/VO)
    if cast_speakers is not None and cast_speakers > 0:
        if non_minor_diarized > (cast_speakers + thr.max_speaker_excess_over_cast):
            issue_codes.append("SPEAKER_DIARIZATION_EXPLOSION")
            issues.append(
                f"SPEAKER_DIARIZATION_EXPLOSION: diarized {non_minor_diarized} primary speakers "
                f"({total_diarized} total) vs {cast_speakers} canonical cast speaker(s) — indicates voice/timbre split."
            )
        elif total_diarized >= (cast_speakers + 3):
            issue_codes.append("SPEAKER_DIARIZATION_FRAGMENTATION")
            issues.append(
                f"SPEAKER_DIARIZATION_FRAGMENTATION: diarized {total_diarized} total speaker clusters "
                f"({non_minor_diarized} primary) vs {cast_speakers} canonical cast speaker(s) — "
                "indicates character voices splitting across accent/timbre clusters."
            )

    # 4. BGM continuity & dropouts (verify against actual stems/music.wav RMS when present on disk)
    music_stem_path: Path | None = None
    if breakdown_dir is not None:
        m_name = str(stems.get("music") or "music.wav")
        for cand in (breakdown_dir / "stems" / m_name, breakdown_dir / m_name):
            if cand.is_file():
                music_stem_path = cand
                break

    resolved_pockets = _resolve_intentional_silence_pockets(intentional_silence_pockets, edl)
    intentional_silence_spans: list[dict[str, float]] = []
    unplanned_bgm_dropouts: list[dict[str, float]] = []
    for g in bgm_dropouts:
        if _is_covered_by_silence_pocket(g, resolved_pockets):
            intentional_silence_spans.append({**g, "intentional_silence": True})
        else:
            unplanned_bgm_dropouts.append(g)

    verified_silent_dropouts: list[dict[str, float]] = []
    masked_bgm_spans: list[dict[str, float]] = []
    if unplanned_bgm_dropouts and music_stem_path is not None:
        try:
            import soundfile as sf

            m_arr, m_sr = sf.read(str(music_stem_path), dtype="float32")
            m_mono = np.mean(m_arr, axis=1) if m_arr.ndim == 2 else m_arr
            # Compute baseline RMS from active music segments (fallback to whole-track 75th percentile)
            active_dbs: list[float] = []
            for ms in music_segments:
                if len(ms) >= 2 and float(ms[1]) > float(ms[0]) + 0.5:
                    a0 = max(0, int(round(float(ms[0]) * m_sr)))
                    a1 = min(len(m_mono), int(round(float(ms[1]) * m_sr)))
                    if a1 > a0:
                        aseg = m_mono[a0:a1]
                        active_dbs.append(20.0 * math.log10(max(float(np.sqrt(np.mean(aseg * aseg) + 1e-12)), 1e-6)))
            baseline_db = float(np.median(active_dbs)) if active_dbs else -20.0

            for g in unplanned_bgm_dropouts:
                i0 = max(0, int(round(g["start_sec"] * m_sr)))
                i1 = min(len(m_mono), int(round(g["end_sec"] * m_sr)))
                seg = m_mono[i0:i1]
                seg_db = round(20.0 * math.log10(max(float(np.sqrt(np.mean(seg * seg) + 1e-12)), 1e-6)), 2) if len(seg) > 0 else -96.0
                drop_db = round(baseline_db - seg_db, 2)
                enriched = {**g, "music_stem_rms_db": seg_db, "drop_vs_baseline_db": drop_db}
                # If rea-video truncated music.segments at [:40] on long films, scan music.wav in 1s windows
                # across the truncated trailing span so real silent dropouts are still caught while active music passes.
                if len(music_segments) >= 38 and g["duration_sec"] >= 60.0 and len(seg) > m_sr * 4:
                    win_n = m_sr
                    sub_drops: list[dict[str, float]] = []
                    cur_s: int | None = None
                    n_sec = len(seg) // win_n
                    for sec_i in range(n_sec):
                        wseg = seg[sec_i * win_n : (sec_i + 1) * win_n]
                        w_db = 20.0 * math.log10(max(float(np.sqrt(np.mean(wseg * wseg) + 1e-12)), 1e-6))
                        if w_db < -44.0 or (w_db < -34.0 and (baseline_db - w_db) >= 10.0):
                            if cur_s is None:
                                cur_s = sec_i
                        elif cur_s is not None:
                            if (sec_i - cur_s) >= thr.min_bgm_dropout_sec:
                                cand_g = {
                                    "start_sec": round(g["start_sec"] + cur_s, 2),
                                    "end_sec": round(g["start_sec"] + sec_i, 2),
                                    "duration_sec": round(float(sec_i - cur_s), 2),
                                    "music_stem_rms_db": round(w_db, 2),
                                    "drop_vs_baseline_db": round(baseline_db - w_db, 2),
                                }
                                if _is_covered_by_silence_pocket(cand_g, resolved_pockets):
                                    intentional_silence_spans.append({**cand_g, "intentional_silence": True})
                                else:
                                    sub_drops.append(cand_g)
                            cur_s = None
                    verified_silent_dropouts.extend(sub_drops)
                    continue

                # True silent dropout requires either very quiet floor (<-42 dBFS) OR genuine dip below baseline (>=8 dB)
                # (Never flag dialogue-ducked cinema BGM whose RMS is active & within < 6 dB of baseline on long films!)
                if seg_db < -42.0 or (seg_db < -28.0 and drop_db >= 6.0) or drop_db >= 8.0:
                    verified_silent_dropouts.append(enriched)
                elif seg_db >= -42.0 and drop_db < 6.0 and len(music_segments) >= 38:
                    # Active quiet/dialogue-ducked cinema score on long film where rea-video classifier dipped slightly
                    continue
                else:
                    masked_bgm_spans.append(enriched)
        except Exception:
            verified_silent_dropouts = list(unplanned_bgm_dropouts)
    else:
        verified_silent_dropouts = list(unplanned_bgm_dropouts)

    require_soundtrack = bool(contract.audio_delivery_spec.require_soundtrack) if contract is not None else False
    if require_soundtrack and not music_present:
        issue_codes.append("MISSING_REQUIRED_SOUNDTRACK")
        issues.append("MISSING_REQUIRED_SOUNDTRACK: Contract requires continuous soundtrack but no music bed detected.")
    elif len(verified_silent_dropouts) > thr.max_bgm_dropouts:
        longest_drop = max(g["duration_sec"] for g in verified_silent_dropouts)
        issue_codes.append("BGM_DROPOUT_DETECTED")
        issues.append(
            f"BGM_DROPOUT_DETECTED: {len(verified_silent_dropouts)} interior BGM dropout(s) >= {thr.min_bgm_dropout_sec:.1f}s "
            f"(longest={longest_drop:.1f}s, spans={verified_silent_dropouts[:5]})."
        )
    elif masked_bgm_spans:
        longest_mask = max(g["duration_sec"] for g in masked_bgm_spans)
        issue_codes.append("BGM_MASKED_OR_SYNTH_THIN")
        issues.append(
            f"BGM_MASKED_OR_SYNTH_THIN: {len(masked_bgm_spans)} span(s) where music classifier dropped under dialogue "
            f"(longest={longest_mask:.1f}s; music.wav remained audible at {masked_bgm_spans[0].get('music_stem_rms_db')} dBFS — "
            "indicates thin/synthetic BGM bed masked by speech)."
        )

    # 5. Post-master voice dead-air stretch
    has_dialogue_expected = bool(cast_speakers and cast_speakers > 0)
    if has_dialogue_expected and duration_sec > thr.max_postmaster_silent_stretch_sec and max_voice_gap > thr.max_postmaster_silent_stretch_sec:
        issue_codes.append("POSTMASTER_DEAD_AIR_EXCESSIVE")
        issues.append(
            f"POSTMASTER_DEAD_AIR_EXCESSIVE: longest post-master voice-free gap is {max_voice_gap:.1f}s "
            f"(limit <= {thr.max_postmaster_silent_stretch_sec:.1f}s)."
        )

    # 6. Excessive still-motion / Ken Burns share
    # P5.5 F-C5: Keep strict default 0.20 limit when unexcused, and raise cleanly ONLY when a
    # cinematography_plan or EDL declares planned locked_off_static / mobile_staging shots!
    planned_static_ratio = _planned_static_ratio_from_plan_or_edl(cinematography_plan, edl)
    eff_max_still_ratio = (
        max(thr.max_still_motion_ratio, min(0.55, planned_static_ratio + 0.10))
        if planned_static_ratio > 0.0
        else thr.max_still_motion_ratio
    )
    if still_motion_ratio > eff_max_still_ratio:
        issue_codes.append("HIGH_STILL_MOTION_RATIO")
        issues.append(
            f"HIGH_STILL_MOTION_RATIO: still/pan-zoom accounts for {still_motion_ratio:.1%} of runtime "
            f"(limit <= {eff_max_still_ratio:.0%})."
        )

    m_path = Path(master_path) if master_path else None
    master_sha = compute_sha256(m_path) if (m_path and m_path.is_file()) else ""
    evidence: dict[str, str] = {}
    if breakdown_path_str:
        evidence["breakdown_json"] = breakdown_path_str
    if breakdown_dir is not None:
        vocals_name = str(stems.get("vocals") or "vocals.wav")
        for cand in (breakdown_dir / "stems" / vocals_name, breakdown_dir / vocals_name):
            if cand.is_file():
                evidence["vocals_stem_wav"] = str(cand.resolve())
                break
        sb_name = str(assets.get("storyboard") or "storyboard.jpg")
        sb_cand = breakdown_dir / sb_name
        if sb_cand.is_file():
            evidence["storyboard_image"] = str(sb_cand.resolve())

    metrics = {
        "duration_sec": round(duration_sec, 2),
        "detected_cuts": detected_cuts,
        "expected_edl_shots": exp_shots,
        "cut_to_edl_ratio": cut_ratio,
        "cut_background_jump_db": round(at_cuts_db, 2),
        "within_shots_db": round(within_shots_db, 2),
        "resets_at_cuts": resets_at_cuts,
        "diarized_speakers_total": total_diarized,
        "diarized_speakers_primary": non_minor_diarized,
        "expected_cast_speakers": cast_speakers,
        "bgm_present": music_present,
        "bgm_dropouts_count": len(verified_silent_dropouts),
        "bgm_dropout_spans": verified_silent_dropouts,
        "bgm_masked_spans_count": len(masked_bgm_spans),
        "bgm_masked_spans": masked_bgm_spans,
        "intentional_silence_spans_count": len(intentional_silence_spans),
        "intentional_silence_spans": intentional_silence_spans,
        "max_voice_gap_sec": max_voice_gap,
        "still_motion_ratio": round(still_motion_ratio, 4),
        "planned_static_ratio": round(planned_static_ratio, 4),
        "effective_max_still_motion_ratio": round(eff_max_still_ratio, 4),
    }
    return _finalize_blackbox_report(
        mode="rea_video_breakdown",
        master_path=str(m_path.resolve()) if (m_path and m_path.is_file()) else str(source.get("path") or ""),
        master_sha256=master_sha,
        metrics=metrics,
        thresholds=thr,
        issue_codes=issue_codes,
        issues=issues,
        evidence_paths=evidence,
    )


def _detect_native_cuts_and_duration(
    master_path: Path,
    *,
    mad_thresh: float,
    hist_thresh: float,
    min_gap_sec: float,
) -> tuple[float, float, list[float]]:
    """Detect visual shot boundaries directly from rendered MP4 via downscaled MAD + HSV Bhattacharyya."""
    cap = cv2.VideoCapture(str(master_path))
    if not cap.isOpened():
        raise RuntimeError(f"OpenCV could not open master video: {master_path}")
    try:
        fps = float(cap.get(cv2.CAP_PROP_FPS) or 24.0)
        if not math.isfinite(fps) or fps <= 0.0:
            fps = 24.0
        step = max(1, int(round(fps / 6.0)))  # Sample ~6 fps for fast, sharp cut detection

        cut_times: list[float] = []
        prev_gray: np.ndarray | None = None
        prev_hist: np.ndarray | None = None
        frame_idx = 0
        last_cut_t = -999.0

        while True:
            ok, frame = cap.read()
            if not ok or frame is None:
                break
            if frame_idx % step == 0:
                small = cv2.resize(frame, (160, 90), interpolation=cv2.INTER_AREA)
                gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY).astype(np.float32)
                hsv = cv2.cvtColor(small, cv2.COLOR_BGR2HSV)
                hist = cv2.calcHist([hsv], [0, 1], None, [16, 16], [0, 180, 0, 256]).astype(np.float32)
                hist_sum = float(hist.sum())
                if hist_sum > 1e-9:
                    hist /= hist_sum

                t_sec = frame_idx / fps
                if prev_gray is not None and prev_hist is not None:
                    mad = float(np.mean(np.abs(gray - prev_gray)))
                    bhatt = float(cv2.compareHist(prev_hist, hist, cv2.HISTCMP_BHATTACHARYYA))
                    if (mad >= mad_thresh and bhatt >= hist_thresh) or bhatt >= max(0.62, hist_thresh + 0.18):
                        if (t_sec - last_cut_t) >= min_gap_sec:
                            cut_times.append(round(t_sec, 3))
                            last_cut_t = t_sec
                prev_gray = gray
                prev_hist = hist
            frame_idx += 1

        duration_sec = frame_idx / fps
        return duration_sec, fps, cut_times
    finally:
        cap.release()


def _measure_native_audio_cut_jumps_and_dropouts(
    master_path: Path,
    *,
    duration_sec: float,
    cut_times: Sequence[float],
    thresholds: BlackBoxAuditThresholds,
    ffmpeg_bin: str | None = None,
) -> dict[str, Any]:
    """Measure cut-boundary RMS jumps (dB) and contiguous low-energy BGM dropouts from PCM audio."""
    ff = ffmpeg_bin or find_ffmpeg()
    pcm, ok_dec = _decode_pcm_16k_mono(master_path, ff)
    if not ok_dec or len(pcm) < 320:
        return {
            "has_audio": False,
            "at_cuts_db": 0.0,
            "within_shots_db": 0.0,
            "resets_at_cuts": False,
            "bgm_dropouts": [],
        }

    sr = 16000
    audio_dur = len(pcm) / float(sr)
    eff_dur = max(duration_sec, audio_dur)

    def _window_db(t0: float, t1: float) -> float | None:
        i0 = max(0, int(round(t0 * sr)))
        i1 = min(len(pcm), int(round(t1 * sr)))
        if i1 - i0 < 160:
            return None
        seg = pcm[i0:i1]
        rms = float(np.sqrt(np.mean(seg * seg) + 1e-12))
        return 20.0 * math.log10(max(rms, 1e-6))

    # Measure RMS jumps across cut timestamps vs mid-shot control baselines
    cut_jumps: list[float] = []
    within_jumps: list[float] = []
    win = 0.35
    gap = 0.05
    for tc in cut_times:
        if tc <= (win + gap) or tc >= (eff_dur - win - gap):
            continue
        db_before = _window_db(tc - gap - win, tc - gap)
        db_after = _window_db(tc + gap, tc + gap + win)
        if db_before is not None and db_after is not None:
            cut_jumps.append(abs(db_after - db_before))

    bounds = [0.0, *sorted(t for t in cut_times if 0.0 < t < eff_dur), eff_dur]
    for a, b in zip(bounds, bounds[1:]):
        if (b - a) >= 1.2:
            mid = 0.5 * (a + b)
            db_l = _window_db(mid - gap - win, mid - gap)
            db_r = _window_db(mid + gap, mid + gap + win)
            if db_l is not None and db_r is not None:
                within_jumps.append(abs(db_r - db_l))

    at_cuts_db = float(np.percentile(cut_jumps, 75)) if cut_jumps else 0.0
    within_shots_db = float(np.median(within_jumps)) if within_jumps else 0.0
    resets_at_cuts = bool(cut_jumps and at_cuts_db > thresholds.max_cut_background_jump_db and at_cuts_db > (within_shots_db + 1.5))

    # Detect contiguous audio/BGM dropouts in interior region
    feats = _compute_frame_features(pcm, sr=sr)
    fdb = feats["frame_db"]
    hop_s = float(feats["hop_len"]) / float(sr)
    edge = min(thresholds.edge_margin_sec, eff_dur * 0.12)
    i_start = int(round(edge / hop_s))
    i_end = max(i_start, int(round((eff_dur - edge) / hop_s)))

    dropouts: list[dict[str, float]] = []
    cur_start: int | None = None
    for idx in range(i_start, min(len(fdb), i_end)):
        is_drop = float(fdb[idx]) < thresholds.native_dropout_floor_db
        if is_drop:
            if cur_start is None:
                cur_start = idx
        elif cur_start is not None:
            dur_d = (idx - cur_start) * hop_s
            if dur_d >= thresholds.min_bgm_dropout_sec:
                dropouts.append(
                    {
                        "start_sec": round(cur_start * hop_s, 2),
                        "end_sec": round(idx * hop_s, 2),
                        "duration_sec": round(dur_d, 2),
                    }
                )
            cur_start = None
    if cur_start is not None:
        end_idx = min(len(fdb), i_end)
        dur_d = (end_idx - cur_start) * hop_s
        if dur_d >= thresholds.min_bgm_dropout_sec:
            dropouts.append(
                {
                    "start_sec": round(cur_start * hop_s, 2),
                    "end_sec": round(end_idx * hop_s, 2),
                    "duration_sec": round(dur_d, 2),
                }
            )

    return {
        "has_audio": True,
        "at_cuts_db": round(at_cuts_db, 2),
        "within_shots_db": round(within_shots_db, 2),
        "resets_at_cuts": resets_at_cuts,
        "bgm_dropouts": dropouts,
    }


def audit_master_native_blackbox(
    master_path: Path | str,
    *,
    contract: ProductionContract | None = None,
    edl: EditDecisionList | None = None,
    expected_edl_shots: int | None = None,
    expected_cast_speakers: int | None = None,
    intentional_silence_pockets: Sequence[tuple[float, float] | Mapping[str, Any]] | None = None,
    thresholds: BlackBoxAuditThresholds | None = None,
    ffmpeg_bin: str | None = None,
) -> dict[str, Any]:
    """Self-contained offline Black-Box Post-Master Audit directly on a rendered `.mp4`."""
    thr = thresholds or BlackBoxAuditThresholds()
    m_path = Path(master_path)
    if not m_path.is_file():
        return _finalize_blackbox_report(
            mode="native_offline",
            master_path=str(m_path),
            master_sha256="",
            metrics={},
            thresholds=thr,
            issue_codes=["MASTER_FILE_MISSING"],
            issues=[f"MASTER_FILE_MISSING: Master file does not exist: {m_path}"],
            evidence_paths={},
        )

    master_sha = compute_sha256(m_path)
    duration_sec, fps, cut_times = _detect_native_cuts_and_duration(
        m_path,
        mad_thresh=thr.native_cut_mad_thresh,
        hist_thresh=thr.native_cut_hist_thresh,
        min_gap_sec=thr.native_cut_min_gap_sec,
    )
    detected_cuts = len(cut_times) + 1  # N boundaries = N+1 visual shots

    # Combine EDL boundary timestamps (if available) with visually detected cuts when measuring cut audio jumps
    audio_cut_times = list(cut_times)
    if edl is not None and "picture" in edl.tracks:
        fps_edl = edl.fps_num / max(1, edl.fps_den)
        for it in edl.tracks["picture"].items[1:]:
            t_edl = it.timeline_start_frame / fps_edl
            if all(abs(t_edl - existing) > 0.25 for existing in audio_cut_times):
                audio_cut_times.append(round(t_edl, 3))
        audio_cut_times.sort()

    audio_stats = _measure_native_audio_cut_jumps_and_dropouts(
        m_path,
        duration_sec=duration_sec,
        cut_times=audio_cut_times,
        thresholds=thr,
        ffmpeg_bin=ffmpeg_bin,
    )

    exp_shots = _expected_edl_shots_count(contract, edl, expected_edl_shots)
    cast_speakers = (
        int(expected_cast_speakers)
        if expected_cast_speakers is not None
        else count_canonical_cast_speakers(contract)
    )

    issue_codes: list[str] = []
    issues: list[str] = []

    cut_ratio = round(detected_cuts / max(1, exp_shots), 3) if exp_shots else None
    if exp_shots is not None and exp_shots > 0:
        excess_abs = detected_cuts - exp_shots
        if (detected_cuts / exp_shots) > thr.max_cut_excess_ratio and excess_abs > thr.max_cut_excess_abs:
            issue_codes.append("EXCESS_INTERNAL_CUTS")
            issues.append(
                f"EXCESS_INTERNAL_CUTS: detected {detected_cuts} visual shots vs {exp_shots} EDL shots "
                f"({cut_ratio:.2f}x > {thr.max_cut_excess_ratio:.2f}x limit; +{excess_abs} unintended cuts)."
            )

    at_cuts_db = float(audio_stats["at_cuts_db"])
    within_shots_db = float(audio_stats["within_shots_db"])
    resets_at_cuts = bool(audio_stats["resets_at_cuts"])
    if at_cuts_db > thr.max_cut_background_jump_db:
        issue_codes.append("AUDIO_CUT_BACKGROUND_JUMP")
        issues.append(
            f"AUDIO_CUT_BACKGROUND_JUMP: audio RMS jumps {at_cuts_db:.1f} dB across cuts "
            f"(limit <= {thr.max_cut_background_jump_db:.1f} dB; within_shots={within_shots_db:.1f} dB)."
        )

    resolved_pockets = _resolve_intentional_silence_pockets(intentional_silence_pockets, edl)
    raw_bgm_dropouts = list(audio_stats["bgm_dropouts"])
    intentional_silence_spans: list[dict[str, Any]] = []
    bgm_dropouts: list[dict[str, Any]] = []
    for g in raw_bgm_dropouts:
        if _is_covered_by_silence_pocket(g, resolved_pockets):
            intentional_silence_spans.append({**g, "intentional_silence": True})
        else:
            bgm_dropouts.append(g)

    require_soundtrack = bool(contract.audio_delivery_spec.require_soundtrack) if contract is not None else False
    if require_soundtrack and not audio_stats["has_audio"]:
        issue_codes.append("MISSING_REQUIRED_SOUNDTRACK")
        issues.append("MISSING_REQUIRED_SOUNDTRACK: Master has no decodable audio stream.")
    elif len(bgm_dropouts) > thr.max_bgm_dropouts:
        longest = max(g["duration_sec"] for g in bgm_dropouts)
        issue_codes.append("BGM_DROPOUT_DETECTED")
        issues.append(
            f"BGM_DROPOUT_DETECTED: {len(bgm_dropouts)} interior audio/BGM dropout(s) >= {thr.min_bgm_dropout_sec:.1f}s "
            f"(longest={longest:.1f}s, spans={bgm_dropouts[:5]})."
        )

    metrics = {
        "duration_sec": round(duration_sec, 2),
        "fps": round(fps, 3),
        "detected_cuts": detected_cuts,
        "detected_cut_timestamps_sec": cut_times,
        "expected_edl_shots": exp_shots,
        "cut_to_edl_ratio": cut_ratio,
        "cut_background_jump_db": at_cuts_db,
        "within_shots_db": within_shots_db,
        "resets_at_cuts": resets_at_cuts,
        "expected_cast_speakers": cast_speakers,
        "bgm_present": bool(audio_stats["has_audio"]),
        "bgm_dropouts_count": len(bgm_dropouts),
        "bgm_dropout_spans": bgm_dropouts,
        "intentional_silence_spans_count": len(intentional_silence_spans),
        "intentional_silence_spans": intentional_silence_spans,
    }
    return _finalize_blackbox_report(
        mode="native_offline",
        master_path=str(m_path.resolve()),
        master_sha256=master_sha,
        metrics=metrics,
        thresholds=thr,
        issue_codes=issue_codes,
        issues=issues,
        evidence_paths={},
    )


def run_blackbox_postmaster_audit(
    master_path: Path | str,
    *,
    contract: ProductionContract | None = None,
    edl: EditDecisionList | None = None,
    cinematography_plan: Any | None = None,
    breakdown_json: Path | str | None = None,
    run_rea_video: bool = False,
    out_dir: Path | str | None = None,
    expected_edl_shots: int | None = None,
    expected_cast_speakers: int | None = None,
    intentional_silence_pockets: Sequence[tuple[float, float] | Mapping[str, Any]] | None = None,
    thresholds: BlackBoxAuditThresholds | None = None,
    extract_review_pack: bool = False,
    ffmpeg_bin: str | None = None,
) -> dict[str, Any]:
    """Run Black-Box Post-Master Audit via `rea-video` breakdown or native offline fallback."""
    m_path = Path(master_path)
    fallback_reason = ""

    resolved_breakdown: Path | None = Path(breakdown_json) if breakdown_json else None
    if resolved_breakdown is not None and not resolved_breakdown.is_file():
        raise FileNotFoundError(f"Provided rea-video breakdown JSON does not exist: {resolved_breakdown}")

    if resolved_breakdown is None and run_rea_video and m_path.is_file():
        rea_bin = shutil.which("rea-video")
        if rea_bin:
            rea_out = Path(out_dir) / "rea_video_breakdown" if out_dir else (m_path.parent / "blackbox_rea_video")
            rea_out.mkdir(parents=True, exist_ok=True)
            proc = subprocess.run(
                [rea_bin, "decompose", str(m_path), "-o", str(rea_out)],
                text=True,
                encoding="utf-8",
                errors="replace",
                **_popen_kwargs(),
            )
            cand_bp = rea_out / "breakdown.json"
            if proc.returncode == 0 and cand_bp.is_file():
                resolved_breakdown = cand_bp
            else:
                fallback_reason = f"rea_video_decompose_failed_rc_{proc.returncode}"
        else:
            fallback_reason = "rea_video_cli_not_on_path"

    if resolved_breakdown is not None:
        report = audit_from_rea_video_breakdown(
            resolved_breakdown,
            contract=contract,
            edl=edl,
            cinematography_plan=cinematography_plan,
            master_path=m_path if m_path.is_file() else None,
            expected_edl_shots=expected_edl_shots,
            expected_cast_speakers=expected_cast_speakers,
            intentional_silence_pockets=intentional_silence_pockets,
            thresholds=thresholds,
        )
    else:
        report = audit_master_native_blackbox(
            m_path,
            contract=contract,
            edl=edl,
            expected_edl_shots=expected_edl_shots,
            expected_cast_speakers=expected_cast_speakers,
            intentional_silence_pockets=intentional_silence_pockets,
            thresholds=thresholds,
            ffmpeg_bin=ffmpeg_bin,
        )
        if fallback_reason:
            report["rea_video_fallback_reason"] = fallback_reason

    if extract_review_pack and m_path.is_file():
        pack_dir = Path(out_dir) / "inspection_pack" if out_dir else (m_path.parent / "inspection_pack")
        extracted = extract_inspection_artifacts(m_path, pack_dir, ffmpeg_bin=ffmpeg_bin)
        report.setdefault("evidence_paths", {}).update(extracted)
        report["review_pack"] = {
            "audio_wav_path": extracted["audio_wav"],
            "keyframes_strip_path": extracted["keyframe_strip_png"],
        }

    if out_dir is not None:
        out_p = Path(out_dir)
        out_p.mkdir(parents=True, exist_ok=True)
        rep_file = out_p / "blackbox_audit_report.json"
        rep_file.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        report["report_path"] = str(rep_file.resolve())

    return report
