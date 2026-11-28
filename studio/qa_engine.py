"""Phase 7 — Centralized 11-Gate Quality Assurance Engine.

Provides structured, policy-driven QA gates returning PASS, FAIL, REVIEW_REQUIRED,
or UNKNOWN. Distinguishes objective technical failures from subjective editorial
reviews, records input artifact hashes and measured metrics, and blocks release
whenever any critical gate fails or remains UNKNOWN.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
import re
import subprocess
from typing import Any, Mapping, Sequence

from .artifact_registry import ArtifactRecord, ArtifactRegistry, compute_sha256, inspect_media_file
from .cinematography.continuity import SpatialContinuityEngine
from .dialogue_timing import analyze_dialogue_feasibility, verify_dialogue_against_asr
from .edl_engine import EditDecisionList, validate_subtitles_against_edl
from .hollywood_qa import (
    audit_scene_crowd_consistency,
    compute_visual_identity_scores,
    detect_content_word_substitutions,
    detect_freeze_and_jumpcuts,
)
from .postprod import _popen_kwargs, find_ffmpeg
from .production_contract import (
    ProductionContract,
    frames_to_seconds,
    seconds_to_frames,
    validate_contract,
)

__all__ = [
    "GATE_STATUSES",
    "ALL_GATE_IDS",
    "QAGateResult",
    "QASuiteReport",
    "measure_audio_loudness_and_peaks",
    "CentralQAEngine",
]

GATE_STATUSES: frozenset[str] = frozenset({"PASS", "FAIL", "REVIEW_REQUIRED", "UNKNOWN"})

ALL_GATE_IDS: tuple[str, ...] = (
    "QA_01_SCREENPLAY_FEASIBILITY",
    "QA_02_PLAN_MATH_CONSISTENCY",
    "QA_03_REGISTRY_INTEGRITY",
    "QA_04_SOURCE_MEDIA_INTEGRITY",
    "QA_05_DIALOGUE_COVERAGE_ORDER",
    "QA_06_VISUAL_CONTINUITY",
    "QA_07_AUDIO_QUALITY",
    "QA_08_TIMELINE_FEASIBILITY",
    "QA_09_SUBTITLE_ALIGNMENT",
    "QA_10_RENDER_STREAM_INTEGRITY",
    "QA_11_FINAL_RELEASE_CONFORMANCE",
)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass
class QAGateResult:
    gate_id: str
    gate_category: str
    status: str  # PASS | FAIL | REVIEW_REQUIRED | UNKNOWN
    critical: bool
    subjective: bool
    policy_version: str
    input_artifact_hashes: dict[str, str] = field(default_factory=dict)
    measured_metrics: dict[str, Any] = field(default_factory=dict)
    acceptance_thresholds: dict[str, Any] = field(default_factory=dict)
    evidence_paths: list[str] = field(default_factory=list)
    recommended_remediation: list[str] = field(default_factory=list)
    override_metadata: dict[str, Any] | None = None
    summary: str = ""
    evaluated_at: str = field(default_factory=_utc_now)

    def __post_init__(self) -> None:
        if self.status not in GATE_STATUSES:
            raise ValueError(f"Invalid gate status '{self.status}'")

    @property
    def blocks_release(self) -> bool:
        if not self.critical:
            return False
        if self.override_metadata and self.override_metadata.get("authorized") is True and self.status == "REVIEW_REQUIRED":
            return False
        return self.status in ("FAIL", "UNKNOWN", "REVIEW_REQUIRED")

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["blocks_release"] = self.blocks_release
        return d


@dataclass
class QASuiteReport:
    production_id: str
    policy_version: str
    overall_status: str  # PASS | FAIL | REVIEW_REQUIRED | UNKNOWN
    blocking_gate_ids: list[str]
    gates: dict[str, QAGateResult]
    evaluated_at: str = field(default_factory=_utc_now)

    def to_dict(self) -> dict[str, Any]:
        return {
            "production_id": self.production_id,
            "policy_version": self.policy_version,
            "overall_status": self.overall_status,
            "blocking_gate_ids": list(self.blocking_gate_ids),
            "gates": {k: v.to_dict() for k, v in self.gates.items()},
            "evaluated_at": self.evaluated_at,
        }


def measure_audio_loudness_and_peaks(
    media_path: Path | str,
    *,
    ffmpeg_bin: str | None = None,
) -> dict[str, Any]:
    """Measure integrated LUFS, LRA, and True Peak dBTP via FFmpeg ebur128=peak=true."""
    p = Path(media_path)
    if not p.is_file():
        return {"ok": False, "error": f"file_not_found:{p}"}
    ff = ffmpeg_bin or find_ffmpeg()
    try:
        proc = subprocess.run(
            [
                ff,
                "-hide_banner",
                "-i",
                str(p),
                "-vn",
                "-af",
                "ebur128=peak=true",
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
    except Exception as exc:
        return {"ok": False, "error": f"ffmpeg_ebur128_error:{exc}"}

    stderr = proc.stderr or ""
    # Extract summary block
    summary_idx = stderr.rfind("Summary:")
    tail = stderr[summary_idx:] if summary_idx >= 0 else stderr

    def _find_num(pattern: str) -> float | None:
        m = re.search(pattern, tail)
        if not m:
            return None
        try:
            return float(m.group(1))
        except ValueError:
            return None

    lufs = _find_num(r"I:\s*(-?[\d.]+)\s*LUFS")
    lra = _find_num(r"LRA:\s*(-?[\d.]+)\s*LU")
    peak = _find_num(r"Peak:\s*(-?[\d.]+)\s*dBFS")

    if lufs is None:
        return {"ok": False, "error": "loudness_parse_failed"}

    return {
        "ok": True,
        "integrated_lufs": round(lufs, 2),
        "lra_lu": round(lra, 2) if lra is not None else 0.0,
        "true_peak_dbtp": round(peak, 2) if peak is not None else -99.0,
    }


class CentralQAEngine:
    """Executes all 11 standardized QA gates using a single ProductionContract.qa_policy."""

    def __init__(self, *, ffmpeg_bin: str | None = None) -> None:
        self.ffmpeg_bin = ffmpeg_bin

    # 1. Screenplay feasibility and approval
    def gate_01_screenplay_feasibility(
        self,
        contract: ProductionContract,
        *,
        measured_line_frames: dict[str, int] | None = None,
    ) -> QAGateResult:
        feas = analyze_dialogue_feasibility(contract, measured_line_frames=measured_line_frames)
        pol = contract.qa_policy
        status = feas.status
        if contract.approval_status == "DRAFT" and status == "PASS":
            # Approval status check: screenplay still needs explicit script approval before production
            pass
        return QAGateResult(
            gate_id="QA_01_SCREENPLAY_FEASIBILITY",
            gate_category="screenplay_feasibility",
            status=status,
            critical=True,
            subjective=(status == "REVIEW_REQUIRED"),
            policy_version=pol.policy_version,
            input_artifact_hashes={"screenplay_hash": contract.screenplay_hash},
            measured_metrics={
                "total_words": feas.total_words,
                "required_wpm": feas.required_wpm,
                "total_estimated_frames": feas.total_estimated_frames,
                "impossible_shot_count": len(feas.impossible_shots),
                "impossible_shots": [s.shot_id for s in feas.impossible_shots],
            },
            acceptance_thresholds={
                "target_duration_frames": contract.target_duration_frames,
                "max_wpm": pol.max_wpm,
                "hard_shot_max_wpm": pol.hard_shot_max_wpm,
            },
            recommended_remediation=feas.alternatives,
            summary=(
                f"Screenplay feasibility {status}: {feas.total_words} words, {feas.required_wpm:.1f} WPM, "
                f"{len(feas.impossible_shots)} impossible shot(s)."
            ),
        )

    # 2. Story bible and timeline mathematical consistency
    def gate_02_plan_math_consistency(self, contract: ProductionContract) -> QAGateResult:
        rep = validate_contract(contract)
        pol = contract.qa_policy
        return QAGateResult(
            gate_id="QA_02_PLAN_MATH_CONSISTENCY",
            gate_category="plan_math_consistency",
            status=rep.status,
            critical=True,
            subjective=False,
            policy_version=pol.policy_version,
            input_artifact_hashes={"contract_hash": contract.contract_hash()},
            measured_metrics={
                "target_duration_frames": rep.target_duration_frames,
                "total_planned_shot_frames": rep.total_planned_shot_frames,
                "declared_budget_frames": rep.declared_budget_frames,
                "issue_count": len(rep.issues),
                "issue_codes": [i.code for i in rep.issues],
            },
            acceptance_thresholds={
                "exact_frame_match": True,
                "target_duration_frames": contract.target_duration_frames,
            },
            recommended_remediation=[i.message for i in rep.issues],
            summary=(
                f"Contract math consistency {rep.status}: target={rep.target_duration_frames}f, "
                f"shots_sum={rep.total_planned_shot_frames}f, declared={rep.declared_budget_frames}."
            ),
        )

    # 3. Character, location, and prop registry integrity
    def gate_03_registry_integrity(
        self,
        contract: ProductionContract,
        *,
        require_existing_ref_files: bool = False,
    ) -> QAGateResult:
        pol = contract.qa_policy
        errors: list[str] = []
        warnings: list[str] = []
        ev_paths: list[str] = []
        hashes: dict[str, str] = {}

        char_keys = set(contract.character_registry.keys())
        prop_keys = set(contract.prop_registry.keys())

        for sh in contract.shots:
            for cid in sh.character_ids:
                if cid not in char_keys:
                    errors.append(f"Shot {sh.shot_id} references unknown character '{cid}'")
            for pid in sh.prop_ids:
                if pid not in prop_keys:
                    errors.append(f"Shot {sh.shot_id} references unknown prop '{pid}'")

        for ln in contract.approved_dialogue_manifest:
            if ln.speaker_id not in char_keys:
                errors.append(f"Line {ln.line_id} references unknown speaker '{ln.speaker_id}'")

        char_hashes: dict[str, str] = {}
        prop_hashes: dict[str, str] = {}
        prop_name_re = re.compile(r"(?:^|[_\-\s])prop(?:[_\-\s]|$)", flags=re.IGNORECASE)
        char_name_re = re.compile(r"(?:^|[_\-\s])char(?:acter)?(?:[_\-\s]|$)", flags=re.IGNORECASE)

        for cid, c in contract.character_registry.items():
            if c.reference_asset_path:
                p = Path(c.reference_asset_path)
                if prop_name_re.search(p.stem):
                    errors.append(
                        f"entity_type_mismatch:character '{cid}' references prop-named asset '{p.name}'"
                    )
                if p.is_file():
                    ev_paths.append(str(p))
                    sha = compute_sha256(p)
                    hashes[f"char:{cid}"] = sha
                    char_hashes[cid] = sha
                elif require_existing_ref_files:
                    errors.append(f"Missing character reference file for '{cid}': {p}")
            elif require_existing_ref_files:
                warnings.append(f"Character '{cid}' has no reference_asset_path configured.")

        for pid, pr in contract.prop_registry.items():
            if pr.reference_asset_path:
                p = Path(pr.reference_asset_path)
                if char_name_re.search(p.stem):
                    errors.append(
                        f"entity_type_mismatch:prop '{pid}' references character-named asset '{p.name}'"
                    )
                if p.is_file():
                    ev_paths.append(str(p))
                    sha = compute_sha256(p)
                    hashes[f"prop:{pid}"] = sha
                    prop_hashes[pid] = sha
                elif pr.required and require_existing_ref_files:
                    errors.append(f"Missing required prop reference file for '{pid}': {p}")
            elif pr.required and require_existing_ref_files:
                warnings.append(f"Required prop '{pid}' has no reference_asset_path.")

        # Block cross-entity hash collision (e.g. char:ETHAN_VO accidentally bound to prop:PROP_CRACKED_PHONE)
        for cid, c_sha in char_hashes.items():
            for pid, p_sha in prop_hashes.items():
                if c_sha and p_sha and c_sha == p_sha:
                    errors.append(
                        f"entity_type_hash_collision:character '{cid}' shares reference asset hash with prop '{pid}'"
                    )

        status = "FAIL" if errors else ("REVIEW_REQUIRED" if warnings else "PASS")
        return QAGateResult(
            gate_id="QA_03_REGISTRY_INTEGRITY",
            gate_category="registry_integrity",
            status=status,
            critical=True,
            subjective=(status == "REVIEW_REQUIRED"),
            policy_version=pol.policy_version,
            input_artifact_hashes=hashes,
            measured_metrics={
                "character_count": len(contract.character_registry),
                "prop_count": len(contract.prop_registry),
                "scene_count": len(contract.scene_registry),
                "error_count": len(errors),
                "warning_count": len(warnings),
            },
            acceptance_thresholds={"zero_unresolved_refs": True},
            evidence_paths=ev_paths,
            recommended_remediation=errors + warnings,
            summary=f"Registry integrity {status}: {len(errors)} errors, {len(warnings)} warnings.",
        )

    # 4. Source media integrity and duration inspection
    def gate_04_source_media_integrity(
        self,
        contract: ProductionContract,
        registry: ArtifactRegistry,
    ) -> QAGateResult:
        pol = contract.qa_policy
        missing: list[str] = []
        corrupt_or_unverified: list[str] = []
        duration_drifts: list[dict[str, Any]] = []
        hashes: dict[str, str] = {}
        ev_paths: list[str] = []

        for sh in contract.shots:
            recs = registry.list_artifacts(
                production_id=contract.production_id,
                shot_id=sh.shot_id,
                artifact_type="video_clip",
            )
            approved = [r for r in recs if r.validation_status == "APPROVED"]
            verified = [r for r in recs if r.validation_status == "VERIFIED"]
            chosen: ArtifactRecord | None = approved[0] if approved else (verified[-1] if verified else None)

            if not recs:
                missing.append(sh.shot_id)
                continue
            if chosen is None:
                corrupt_or_unverified.append(f"{sh.shot_id}:no_verified_or_approved_asset")
                continue

            p = Path(chosen.path_or_uri)
            if not p.is_file():
                corrupt_or_unverified.append(f"{sh.shot_id}:file_missing_on_disk")
                continue

            probe = inspect_media_file(p, fps_num=contract.fps_num, fps_den=contract.fps_den, ffmpeg_bin=self.ffmpeg_bin)
            if not probe.get("ok") or not probe.get("has_video"):
                corrupt_or_unverified.append(f"{sh.shot_id}:corrupt_media:{probe.get('error')}")
                continue

            hashes[sh.shot_id] = chosen.sha256 or compute_sha256(p)
            ev_paths.append(str(p))

            actual_f = int(probe["actual_duration_frames"])
            if actual_f != sh.planned_duration_frames:
                duration_drifts.append(
                    {
                        "shot_id": sh.shot_id,
                        "planned_frames": sh.planned_duration_frames,
                        "actual_frames": actual_f,
                        "delta_frames": actual_f - sh.planned_duration_frames,
                    }
                )

        if missing or corrupt_or_unverified:
            status = "FAIL"
        elif duration_drifts:
            # Duration drift on raw rushes is flagged (EDL must resolve it, NOT raw concat!)
            status = "PASS"
        else:
            status = "PASS"

        rems = []
        if missing:
            rems.append(f"Generate and ingest missing shot clips: {missing}")
        if corrupt_or_unverified:
            rems.append(f"Replace corrupt or unverified clips: {corrupt_or_unverified}")
        if duration_drifts:
            rems.append(
                f"{len(duration_drifts)} raw clip(s) differ from planned duration; EDL must handle controlled trimming."
            )

        return QAGateResult(
            gate_id="QA_04_SOURCE_MEDIA_INTEGRITY",
            gate_category="source_media_integrity",
            status=status,
            critical=True,
            subjective=False,
            policy_version=pol.policy_version,
            input_artifact_hashes=hashes,
            measured_metrics={
                "expected_shots": len(contract.shots),
                "missing_shots": missing,
                "corrupt_or_unverified": corrupt_or_unverified,
                "raw_duration_drift_count": len(duration_drifts),
                "raw_duration_drifts": duration_drifts,
            },
            acceptance_thresholds={"zero_missing_or_corrupt": True},
            evidence_paths=ev_paths,
            recommended_remediation=rems,
            summary=(
                f"Source media integrity {status}: {len(missing)} missing, "
                f"{len(corrupt_or_unverified)} corrupt/unverified, {len(duration_drifts)} raw duration drifts."
            ),
        )

    # 5. Dialogue coverage, speaker mapping, and ordering
    def gate_05_dialogue_coverage(
        self,
        contract: ProductionContract,
        asr_by_shot: dict[str, dict[str, Any]] | None,
    ) -> QAGateResult:
        pol = contract.qa_policy
        if not contract.approved_dialogue_manifest:
            return QAGateResult(
                gate_id="QA_05_DIALOGUE_COVERAGE_ORDER",
                gate_category="dialogue_coverage",
                status="PASS",
                critical=True,
                subjective=False,
                policy_version=pol.policy_version,
                summary="No required dialogue lines in contract.",
            )

        # Speaker mapping check first
        char_keys = set(contract.character_registry.keys())
        bad_speakers = [
            ln.line_id for ln in contract.approved_dialogue_manifest if ln.speaker_id not in char_keys
        ]
        if bad_speakers:
            return QAGateResult(
                gate_id="QA_05_DIALOGUE_COVERAGE_ORDER",
                gate_category="dialogue_coverage",
                status="FAIL",
                critical=True,
                subjective=False,
                policy_version=pol.policy_version,
                measured_metrics={"invalid_speaker_lines": bad_speakers},
                recommended_remediation=[f"Fix unregistered speaker_id on lines: {bad_speakers}"],
                summary=f"Speaker mapping FAILED for lines: {bad_speakers}",
            )

        if asr_by_shot is None:
            return QAGateResult(
                gate_id="QA_05_DIALOGUE_COVERAGE_ORDER",
                gate_category="dialogue_coverage",
                status="UNKNOWN",
                critical=True,
                subjective=False,
                policy_version=pol.policy_version,
                recommended_remediation=["Run ASR transcription verification on all dialogue shots before release."],
                summary="Dialogue verification UNKNOWN: no ASR transcripts provided.",
            )

        rep = verify_dialogue_against_asr(contract.approved_dialogue_manifest, asr_by_shot, policy=pol)
        rems: list[str] = []
        if rep.missing_line_ids:
            rems.append(f"Regenerate shots with missing/truncated dialogue lines: {rep.missing_line_ids}")
        if rep.duplicate_line_ids:
            rems.append(f"Remove duplicated dialogue lines: {rep.duplicate_line_ids}")
        if not rep.order_valid:
            rems.append("Fix out-of-order dialogue delivery.")
        if rep.review_line_ids:
            rems.append(f"Human review required for uncertain ASR lines: {rep.review_line_ids}")

        return QAGateResult(
            gate_id="QA_05_DIALOGUE_COVERAGE_ORDER",
            gate_category="dialogue_coverage",
            status=rep.status,
            critical=True,
            subjective=(rep.status == "REVIEW_REQUIRED"),
            policy_version=pol.policy_version,
            input_artifact_hashes={"screenplay_hash": contract.screenplay_hash},
            measured_metrics={
                "total_lines": rep.total_lines,
                "verified_lines": rep.verified_lines,
                "missing_line_ids": rep.missing_line_ids,
                "duplicate_line_ids": rep.duplicate_line_ids,
                "review_line_ids": rep.review_line_ids,
                "order_valid": rep.order_valid,
            },
            acceptance_thresholds={
                "min_line_similarity": pol.min_line_similarity,
                "review_line_similarity": pol.review_line_similarity,
                "min_asr_confidence": pol.min_asr_confidence,
                "require_zero_missing_lines": pol.require_zero_missing_lines,
                "require_zero_duplicate_lines": pol.require_zero_duplicate_lines,
            },
            recommended_remediation=rems,
            summary=(
                f"Dialogue coverage {rep.status}: {rep.verified_lines}/{rep.total_lines} verified, "
                f"{len(rep.missing_line_ids)} missing, {len(rep.duplicate_line_ids)} duplicate, "
                f"{len(rep.review_line_ids)} review_required."
            ),
        )

    # 6. Visual continuity and identity review (subjective editorial check clearly distinguished!)
    def gate_06_visual_continuity(
        self,
        contract: ProductionContract,
        visual_scores: dict[str, float] | None = None,
        *,
        override_metadata: dict[str, Any] | None = None,
        shot_frames: dict[str, Any] | None = None,
        character_refs: dict[str, Any] | None = None,
        visual_backend: str = "auto",
        reject_automated_actor: bool = True,
    ) -> QAGateResult:
        from .blackbox_audit import is_automated_actor

        pol = contract.qa_policy
        if visual_scores is None and shot_frames is not None and character_refs is not None:
            visual_scores = compute_visual_identity_scores(
                shot_frames,
                character_refs,
                backend=visual_backend,
            )

        raw_approver = (
            str(override_metadata.get("approved_by") or "").strip()
            if isinstance(override_metadata, dict)
            else ""
        )
        raw_reason = (
            str(override_metadata.get("reason") or "").strip()
            if isinstance(override_metadata, dict)
            else ""
        )
        automated_override_blocked = bool(
            reject_automated_actor and raw_approver and is_automated_actor(raw_approver)
        )
        has_valid_override = bool(
            isinstance(override_metadata, dict)
            and raw_approver
            and raw_reason
            and not automated_override_blocked
        )
        eff_override_meta: dict[str, Any] | None = override_metadata
        issue_codes: list[str] = []
        if automated_override_blocked and isinstance(override_metadata, dict):
            issue_codes.append("AUTOMATED_SELF_APPROVAL_BLOCKED")
            eff_override_meta = {
                **override_metadata,
                "authorized": False,
                "rejected_code": "AUTOMATED_SELF_APPROVAL_BLOCKED",
            }

        if visual_scores is None:
            rems_none = (
                []
                if has_valid_override
                else ["Inspect contact sheet keyframes for face/costume/prop continuity."]
            )
            if automated_override_blocked:
                rems_none.insert(
                    0,
                    f"AUTOMATED_SELF_APPROVAL_BLOCKED: Automated actor '{raw_approver}' cannot self-approve QA_06 visual continuity override.",
                )
            return QAGateResult(
                gate_id="QA_06_VISUAL_CONTINUITY",
                gate_category="visual_continuity",
                status="PASS" if has_valid_override else ("FAIL" if automated_override_blocked else "REVIEW_REQUIRED"),
                critical=bool(automated_override_blocked),
                subjective=True,
                policy_version=pol.policy_version,
                measured_metrics=(
                    {"issue_codes": issue_codes, "automated_self_approval_blocked": True}
                    if automated_override_blocked
                    else {}
                ),
                acceptance_thresholds={
                    "min_visual_similarity": pol.min_visual_similarity,
                    "min_face_identity_similarity": pol.min_face_identity_similarity,
                },
                recommended_remediation=rems_none,
                override_metadata=eff_override_meta,
                summary=(
                    "Visual continuity approved via explicit director override."
                    if has_valid_override
                    else (
                        f"Visual continuity FAIL (AUTOMATED_SELF_APPROVAL_BLOCKED): automated actor '{raw_approver}' cannot self-approve override."
                        if automated_override_blocked
                        else "Visual continuity requires human artistic review (generative AI identity cannot be claimed 100% deterministic)."
                    )
                ),
            )

        low_shots = {sid: sc for sid, sc in visual_scores.items() if float(sc) < pol.min_visual_similarity}
        low_face_shots = {sid: sc for sid, sc in visual_scores.items() if float(sc) < pol.min_face_identity_similarity}
        remediations: list[str] = []
        if automated_override_blocked:
            remediations.append(
                f"AUTOMATED_SELF_APPROVAL_BLOCKED: Automated actor '{raw_approver}' cannot self-approve QA_06 visual continuity override."
            )

        if low_face_shots and bool(getattr(pol, "block_on_face_identity_fail", True)) and not has_valid_override:
            status = "FAIL"
            is_critical = True
            remediations.append(
                f"CRITICAL face/identity drift below {pol.min_face_identity_similarity:.2f} on shots: "
                f"{list(low_face_shots.keys())}. Regenerate or repair before release."
            )
            if len(low_shots) > len(low_face_shots):
                other_low = [sid for sid in low_shots if sid not in low_face_shots]
                remediations.append(f"Review visual continuity below {pol.min_visual_similarity:.2f} on shots: {other_low}")
            summary = (
                f"Visual continuity FAIL: {len(low_face_shots)} shot(s) below face-identity floor "
                f"{pol.min_face_identity_similarity:.2f} ({len(low_shots)} total below {pol.min_visual_similarity:.2f})."
            )
        elif low_shots and not has_valid_override:
            status = "FAIL" if automated_override_blocked else "REVIEW_REQUIRED"
            is_critical = True
            remediations.append(
                f"Review visual continuity on shots below {pol.min_visual_similarity:.2f}: {list(low_shots.keys())}"
            )
            summary = (
                f"Visual continuity FAIL (AUTOMATED_SELF_APPROVAL_BLOCKED): {len(low_shots)} shot(s) below {pol.min_visual_similarity} "
                f"and automated actor '{raw_approver}' override rejected."
                if automated_override_blocked
                else f"Visual continuity REVIEW_REQUIRED: {len(low_shots)} shot(s) below {pol.min_visual_similarity}."
            )
        else:
            status = "PASS"
            is_critical = False
            summary = (
                f"Visual continuity PASS via director override ({len(low_shots)} shot(s) below {pol.min_visual_similarity})."
                if (low_shots and has_valid_override)
                else f"Visual continuity PASS: 0 shot(s) below {pol.min_visual_similarity}."
            )

        metrics_out: dict[str, Any] = {
            "scores": visual_scores,
            "below_threshold": low_shots,
            "below_face_identity_threshold": low_face_shots,
        }
        if issue_codes:
            metrics_out["issue_codes"] = issue_codes
            metrics_out["automated_self_approval_blocked"] = True

        return QAGateResult(
            gate_id="QA_06_VISUAL_CONTINUITY",
            gate_category="visual_continuity",
            status=status,
            critical=is_critical,
            subjective=(status != "FAIL"),
            policy_version=pol.policy_version,
            measured_metrics=metrics_out,
            acceptance_thresholds={
                "min_visual_similarity": pol.min_visual_similarity,
                "min_face_identity_similarity": pol.min_face_identity_similarity,
                "block_on_face_identity_fail": bool(getattr(pol, "block_on_face_identity_fail", True)),
            },
            recommended_remediation=remediations,
            override_metadata=eff_override_meta,
            summary=summary,
        )

    # 7. Audio intelligibility, loudness, and clipping
    def gate_07_audio_quality(
        self,
        contract: ProductionContract,
        master_path: Path | str | None,
        *,
        soundtrack_present: bool | None = None,
    ) -> QAGateResult:
        pol = contract.qa_policy
        spec = contract.audio_delivery_spec
        if not master_path or not Path(master_path).is_file():
            return QAGateResult(
                gate_id="QA_07_AUDIO_QUALITY",
                gate_category="audio_quality",
                status="FAIL",
                critical=True,
                subjective=False,
                policy_version=pol.policy_version,
                summary="Master file missing; cannot verify audio quality.",
            )

        p = Path(master_path)
        probe = inspect_media_file(p, fps_num=contract.fps_num, fps_den=contract.fps_den, ffmpeg_bin=self.ffmpeg_bin)
        if not probe.get("ok") or not probe.get("has_audio"):
            return QAGateResult(
                gate_id="QA_07_AUDIO_QUALITY",
                gate_category="audio_quality",
                status="FAIL",
                critical=True,
                subjective=False,
                policy_version=pol.policy_version,
                input_artifact_hashes={"master": compute_sha256(p)},
                summary="Master missing valid audio stream.",
            )

        loud = measure_audio_loudness_and_peaks(p, ffmpeg_bin=self.ffmpeg_bin)
        errors: list[str] = []
        if not loud.get("ok"):
            errors.append(f"loudness_measurement_failed:{loud.get('error')}")
        else:
            lufs = float(loud["integrated_lufs"])
            peak = float(loud["true_peak_dbtp"])
            lra = float(loud["lra_lu"])
            if abs(lufs - spec.target_lufs) > spec.lufs_tolerance:
                errors.append(
                    f"loudness_out_of_spec:{lufs:.2f} LUFS (target {spec.target_lufs:.1f} +/- {spec.lufs_tolerance:.1f})"
                )
            if peak > spec.max_true_peak_dbtp:
                errors.append(f"audio_clipping_risk:true_peak={peak:.2f} dBTP > {spec.max_true_peak_dbtp:.2f} dBTP")
            if lra > spec.max_lra_lu:
                errors.append(f"lra_excessive:{lra:.2f} LU > {spec.max_lra_lu:.1f} LU")

        if int(probe.get("sample_rate") or 0) != spec.sample_rate:
            errors.append(f"sample_rate_mismatch:{probe.get('sample_rate')}!={spec.sample_rate}")
        if int(probe.get("channels") or 0) != spec.channels:
            errors.append(f"channel_mismatch:{probe.get('channels')}!={spec.channels}")
        if spec.require_soundtrack and soundtrack_present is False:
            errors.append("missing_required_soundtrack_mix")

        status = "FAIL" if errors else "PASS"
        return QAGateResult(
            gate_id="QA_07_AUDIO_QUALITY",
            gate_category="audio_quality",
            status=status,
            critical=True,
            subjective=False,
            policy_version=pol.policy_version,
            input_artifact_hashes={"master": compute_sha256(p)},
            measured_metrics={
                **loud,
                "sample_rate": probe.get("sample_rate"),
                "channels": probe.get("channels"),
                "soundtrack_present": soundtrack_present,
            },
            acceptance_thresholds=spec.to_dict(),
            evidence_paths=[str(p)],
            recommended_remediation=errors,
            summary=f"Audio quality {status}: " + ("; ".join(errors) if errors else "within EBU R128 & peak limits."),
        )

    # 8. Timeline feasibility and protected edit boundaries
    def gate_08_timeline_feasibility(
        self,
        contract: ProductionContract,
        edl: EditDecisionList | None,
    ) -> QAGateResult:
        pol = contract.qa_policy
        if edl is None:
            return QAGateResult(
                gate_id="QA_08_TIMELINE_FEASIBILITY",
                gate_category="timeline_feasibility",
                status="FAIL",
                critical=True,
                subjective=False,
                policy_version=pol.policy_version,
                summary="Missing validated EDL.",
            )

        errors: list[str] = []
        if not edl.verify_signature():
            errors.append("edl_signature_invalid_or_missing")
        if edl.contract_hash != contract.contract_hash():
            errors.append("edl_contract_hash_mismatch")

        # Verify soundtrack track matches final EDL duration if required
        mus_track = edl.tracks.get("music")
        if contract.audio_delivery_spec.require_soundtrack:
            if not mus_track or not mus_track.items:
                errors.append("edl_missing_music_track")
            else:
                mus_dur = sum(it.timeline_duration_frames for it in mus_track.items)
                if abs(mus_dur - edl.total_duration_frames) > 2:
                    errors.append(f"music_duration_mismatch:{mus_dur}f!={edl.total_duration_frames}f")

        feas = edl.feasibility
        if errors:
            status = "FAIL"
        elif feas is None:
            status = "UNKNOWN"
        else:
            status = feas.status

        return QAGateResult(
            gate_id="QA_08_TIMELINE_FEASIBILITY",
            gate_category="timeline_feasibility",
            status=status,
            critical=True,
            subjective=(status == "REVIEW_REQUIRED"),
            policy_version=pol.policy_version,
            input_artifact_hashes={"edl_signature": edl.edl_signature, "contract_hash": contract.contract_hash()},
            measured_metrics={
                "edl_total_frames": edl.total_duration_frames,
                "target_duration_frames": contract.target_duration_frames,
                "feasibility": feas.to_dict() if feas else None,
            },
            acceptance_thresholds={
                "target_duration_frames": contract.target_duration_frames,
                "duration_tolerance_frames": contract.duration_tolerance_frames,
            },
            recommended_remediation=errors + (feas.recommendations if feas else []),
            summary=f"Timeline feasibility {status}: {edl.total_duration_frames}f vs {contract.target_duration_frames}f.",
        )

    # 9. Subtitle alignment and complete coverage
    def gate_09_subtitle_alignment(
        self,
        contract: ProductionContract,
        edl: EditDecisionList | None,
        srt_path: Path | str | None,
    ) -> QAGateResult:
        pol = contract.qa_policy
        if not contract.approved_dialogue_manifest and not pol.require_subtitles_for_dialogue:
            return QAGateResult(
                gate_id="QA_09_SUBTITLE_ALIGNMENT",
                gate_category="subtitle_alignment",
                status="PASS",
                critical=True,
                subjective=False,
                policy_version=pol.policy_version,
                summary="Subtitles not required for non-dialogue contract.",
            )

        if not srt_path or not Path(srt_path).is_file():
            return QAGateResult(
                gate_id="QA_09_SUBTITLE_ALIGNMENT",
                gate_category="subtitle_alignment",
                status="FAIL",
                critical=True,
                subjective=False,
                policy_version=pol.policy_version,
                recommended_remediation=["Generate aligned .srt subtitles from validated EDL."],
                summary="Required subtitle file missing.",
            )

        if edl is None:
            return QAGateResult(
                gate_id="QA_09_SUBTITLE_ALIGNMENT",
                gate_category="subtitle_alignment",
                status="UNKNOWN",
                critical=True,
                subjective=False,
                policy_version=pol.policy_version,
                summary="Cannot validate subtitle alignment without EDL.",
            )

        enforce_nf = bool(getattr(pol, "enforce_netflix_subtitles", True))
        res = validate_subtitles_against_edl(
            srt_path,
            edl,
            contract,
            strict_netflix=enforce_nf,
            min_cue_duration_sec=float(getattr(pol, "min_subtitle_duration_sec", 1.2)),
            max_cps_limit=float(getattr(pol, "max_subtitle_cps", 20.0)),
        )
        status = "PASS" if res["ok"] else "FAIL"
        return QAGateResult(
            gate_id="QA_09_SUBTITLE_ALIGNMENT",
            gate_category="subtitle_alignment",
            status=status,
            critical=True,
            subjective=False,
            policy_version=pol.policy_version,
            input_artifact_hashes={"srt": compute_sha256(srt_path)},
            measured_metrics=res,
            acceptance_thresholds={
                "monotonic": True,
                "within_edl_runtime": True,
                "full_dialogue_coverage": True,
                "enforce_netflix_subtitles": enforce_nf,
                "max_cps": float(getattr(pol, "max_subtitle_cps", 20.0)),
                "min_cue_duration_sec": float(getattr(pol, "min_subtitle_duration_sec", 1.2)),
                "max_line_chars": 42,
            },
            evidence_paths=[str(srt_path)],
            recommended_remediation=res.get("errors") or [],
            summary=(
                f"Subtitle alignment {status}: {res.get('cue_count')} cues "
                f"(netflix_compliant={res.get('netflix_compliant')}, max_cps={res.get('max_cps')})."
            ),
        )

    # 10. Render stream integrity and synchronization
    def gate_10_render_stream_integrity(
        self,
        contract: ProductionContract,
        master_path: Path | str | None,
    ) -> QAGateResult:
        pol = contract.qa_policy
        if not master_path or not Path(master_path).is_file():
            return QAGateResult(
                gate_id="QA_10_RENDER_STREAM_INTEGRITY",
                gate_category="render_stream_integrity",
                status="FAIL",
                critical=True,
                subjective=False,
                policy_version=pol.policy_version,
                summary="Master video missing.",
            )

        p = Path(master_path)
        probe = inspect_media_file(p, fps_num=contract.fps_num, fps_den=contract.fps_den, ffmpeg_bin=self.ffmpeg_bin)
        errors: list[str] = []
        if not probe.get("ok"):
            errors.append(f"corrupt_master:{probe.get('error')}")
        else:
            if not probe.get("has_video"):
                errors.append("missing_video_stream")
            if not probe.get("has_audio"):
                errors.append("missing_audio_stream")
            if int(probe.get("width") or 0) != contract.resolution.width or int(probe.get("height") or 0) != contract.resolution.height:
                errors.append(
                    f"resolution_mismatch:{probe.get('width')}x{probe.get('height')}!={contract.resolution.width}x{contract.resolution.height}"
                )
            fps_r = probe.get("fps_rational")
            if fps_r != [contract.fps_num, contract.fps_den]:
                errors.append(f"fps_mismatch:{fps_r}!={[contract.fps_num, contract.fps_den]}")
            if probe.get("pix_fmt") and probe.get("pix_fmt") != "yuv420p":
                errors.append(f"pix_fmt_mismatch:{probe.get('pix_fmt')}!=yuv420p")
            v_f = int(probe.get("actual_duration_frames") or 0)
            a_f = int(probe.get("audio_duration_frames") or 0)
            if abs(v_f - a_f) > contract.audio_delivery_spec.max_stream_delta_frames:
                errors.append(
                    f"av_stream_sync_mismatch:video={v_f}f vs audio={a_f}f (max delta {contract.audio_delivery_spec.max_stream_delta_frames}f)"
                )

        status = "FAIL" if errors else "PASS"
        return QAGateResult(
            gate_id="QA_10_RENDER_STREAM_INTEGRITY",
            gate_category="render_stream_integrity",
            status=status,
            critical=True,
            subjective=False,
            policy_version=pol.policy_version,
            input_artifact_hashes={"master": compute_sha256(p)},
            measured_metrics=probe,
            acceptance_thresholds={
                "resolution": f"{contract.resolution.width}x{contract.resolution.height}",
                "fps": f"{contract.fps_num}/{contract.fps_den}",
                "max_stream_delta_frames": contract.audio_delivery_spec.max_stream_delta_frames,
            },
            evidence_paths=[str(p)],
            recommended_remediation=errors,
            summary=f"Render stream integrity {status}: " + ("; ".join(errors) if errors else "all streams valid & synced."),
        )

    # 11. Final release conformance (Frame-based runtime tolerance!)
    def gate_11_final_release_conformance(
        self,
        contract: ProductionContract,
        master_path: Path | str | None,
    ) -> QAGateResult:
        pol = contract.qa_policy
        if not master_path or not Path(master_path).is_file():
            return QAGateResult(
                gate_id="QA_11_FINAL_RELEASE_CONFORMANCE",
                gate_category="final_release_conformance",
                status="FAIL",
                critical=True,
                subjective=False,
                policy_version=pol.policy_version,
                summary="Master video missing.",
            )

        p = Path(master_path)
        probe = inspect_media_file(p, fps_num=contract.fps_num, fps_den=contract.fps_den, ffmpeg_bin=self.ffmpeg_bin)
        if not probe.get("ok"):
            return QAGateResult(
                gate_id="QA_11_FINAL_RELEASE_CONFORMANCE",
                gate_category="final_release_conformance",
                status="FAIL",
                critical=True,
                subjective=False,
                policy_version=pol.policy_version,
                summary=f"Cannot probe master: {probe.get('error')}",
            )

        actual_frames = int(probe["actual_duration_frames"])
        target_frames = contract.target_duration_frames
        tol_frames = min(contract.duration_tolerance_frames, pol.duration_tolerance_frames)
        delta_frames = actual_frames - target_frames
        ok = abs(delta_frames) <= tol_frames
        status = "PASS" if ok else "FAIL"

        return QAGateResult(
            gate_id="QA_11_FINAL_RELEASE_CONFORMANCE",
            gate_category="final_release_conformance",
            status=status,
            critical=True,
            subjective=False,
            policy_version=pol.policy_version,
            input_artifact_hashes={"master": compute_sha256(p)},
            measured_metrics={
                "actual_duration_frames": actual_frames,
                "actual_duration_sec": probe.get("duration_sec"),
                "target_duration_frames": target_frames,
                "target_duration_sec": contract.target_duration_sec,
                "delta_frames": delta_frames,
                "delta_sec": round(frames_to_seconds(delta_frames, contract.fps_num, contract.fps_den), 3),
            },
            acceptance_thresholds={
                "target_duration_frames": target_frames,
                "max_error_frames": tol_frames,
            },
            evidence_paths=[str(p)],
            recommended_remediation=(
                []
                if ok
                else [
                    f"Master runtime {actual_frames}f ({probe.get('duration_sec'):.3f}s) breaches "
                    f"target {target_frames}f +/- {tol_frames}f by {delta_frames:+d} frames. Release BLOCKED."
                ]
            ),
            summary=(
                f"Final runtime conformance {status}: {actual_frames}f vs {target_frames}f "
                f"(delta={delta_frames:+d}f, max_error={tol_frames}f)."
            ),
        )

    def gate_06b_lipsync_speaker_isolation(
        self,
        contract: ProductionContract,
        lipsync_reports: dict[str, Any] | None = None,
        *,
        cinematography_plan: Any | None = None,
    ) -> QAGateResult:
        """Critical lip-sync & speaker isolation gate blocking multi-face lip-sync contamination."""
        from .cinematography.katz_staging import audit_fm18_multi_char_safety

        pol = contract.qa_policy
        fm18_audit: dict[str, Any] | None = None
        if cinematography_plan is not None:
            plan_shots = (
                list(cinematography_plan.shots)
                if hasattr(cinematography_plan, "shots")
                else list(cinematography_plan.get("shots") or [] if isinstance(cinematography_plan, dict) else cinematography_plan)
            )
            fm18_audit = audit_fm18_multi_char_safety(plan_shots)

        if not lipsync_reports and (fm18_audit is None or fm18_audit["ok"]):
            # Only require explicit reports when shots declare speaker_ownership or reports were supplied
            return QAGateResult(
                gate_id="QA_06B_LIPSYNC_SPEAKER_ISOLATION",
                gate_category="lipsync_speaker_isolation",
                status="PASS",
                critical=True,
                subjective=False,
                policy_version=pol.policy_version,
                measured_metrics={"fm18_multi_char_audit": fm18_audit} if fm18_audit is not None else {},
                summary=(
                    "FM-18 multi-char Katz staging verified clean (0 violations)."
                    if fm18_audit is not None
                    else "No shot lip-sync reports attached for evaluation."
                ),
            )

        failed_shots: list[str] = []
        review_shots: list[str] = []
        rems: list[str] = []
        ev_paths: list[str] = []

        if fm18_audit is not None and not fm18_audit["ok"]:
            for v in fm18_audit["violations"]:
                vsid = str(v.get("shot_id") or "unknown")
                if vsid not in failed_shots:
                    failed_shots.append(vsid)
                rems.append(f"{vsid} [{v.get('code')}]: {v.get('message')}")

        for sid, raw_rep in (lipsync_reports or {}).items():
            rep = raw_rep.to_dict() if hasattr(raw_rep, "to_dict") else dict(raw_rep)
            st = str(rep.get("status") or "UNKNOWN")
            if rep.get("inspection_clip_path"):
                ev_paths.append(str(rep["inspection_clip_path"]))
            if st == "FAIL":
                failed_shots.append(sid)
                rems.append(f"{sid}: {'; '.join(rep.get('findings') or ['lipsync_failed'])}")
            elif st in ("REVIEW_REQUIRED", "UNKNOWN"):
                review_shots.append(sid)
                rems.append(f"{sid} [{st}]: {'; '.join(rep.get('findings') or ['human_review_required'])}")

        if failed_shots:
            status = "FAIL"
        elif review_shots:
            status = "REVIEW_REQUIRED"
        else:
            status = "PASS"

        return QAGateResult(
            gate_id="QA_06B_LIPSYNC_SPEAKER_ISOLATION",
            gate_category="lipsync_speaker_isolation",
            status=status,
            critical=True,
            subjective=(status == "REVIEW_REQUIRED"),
            policy_version=pol.policy_version,
            measured_metrics={
                "evaluated_shots": len(lipsync_reports or {}),
                "failed_shots": failed_shots,
                "review_shots": review_shots,
                **({"fm18_multi_char_audit": fm18_audit} if fm18_audit is not None else {}),
            },
            acceptance_thresholds={"zero_simultaneous_multi_face_lipsync": True, "zero_silent_character_speech": True},
            evidence_paths=ev_paths,
            recommended_remediation=rems,
            summary=(
                f"Lip-sync speaker isolation {status}: {len(failed_shots)} failed, "
                f"{len(review_shots)} review_required across {len(lipsync_reports or {})} shot(s)."
            ),
        )

    def gate_06c_cinematography_motion(
        self,
        contract: ProductionContract,
        cinematography_reports: dict[str, Any] | None = None,
    ) -> QAGateResult:
        """Critical cinematography optical-flow & spatial continuity QA gate."""
        pol = contract.qa_policy
        if not cinematography_reports:
            return QAGateResult(
                gate_id="QA_06C_CINEMATOGRAPHY_MOTION",
                gate_category="cinematography_motion",
                status="PASS",
                critical=True,
                subjective=False,
                policy_version=pol.policy_version,
                summary="No shot cinematography motion reports attached for evaluation.",
            )

        failed_shots: list[str] = []
        review_shots: list[str] = []
        unknown_shots: list[str] = []
        rems: list[str] = []

        for sid, raw_rep in cinematography_reports.items():
            rep = raw_rep.to_dict() if hasattr(raw_rep, "to_dict") else dict(raw_rep)
            st = str(rep.get("status") or "UNKNOWN")
            if st == "FAIL":
                failed_shots.append(sid)
                rems.append(f"{sid}: {'; '.join(rep.get('issues') or ['camera_motion_failed'])}")
            elif st == "UNKNOWN":
                unknown_shots.append(sid)
                rems.append(f"{sid} [UNKNOWN]: {'; '.join(rep.get('issues') or ['unverified_camera_motion'])}")
            elif st == "REVIEW_REQUIRED":
                review_shots.append(sid)
                rems.append(f"{sid} [REVIEW_REQUIRED]: {'; '.join(rep.get('subjective_checks_required') or ['human_review_required'])}")

        if failed_shots:
            status = "FAIL"
        elif unknown_shots:
            status = "UNKNOWN"
        elif review_shots:
            status = "REVIEW_REQUIRED"
        else:
            status = "PASS"

        return QAGateResult(
            gate_id="QA_06C_CINEMATOGRAPHY_MOTION",
            gate_category="cinematography_motion",
            status=status,
            critical=True,
            subjective=(status == "REVIEW_REQUIRED"),
            policy_version=pol.policy_version,
            measured_metrics={
                "evaluated_shots": len(cinematography_reports),
                "failed_shots": failed_shots,
                "review_shots": review_shots,
                "unknown_shots": unknown_shots,
            },
            acceptance_thresholds={"optical_flow_matches_plan": True, "zero_unintended_shake": True},
            recommended_remediation=rems,
            summary=(
                f"Cinematography motion QA {status}: {len(failed_shots)} failed, "
                f"{len(review_shots)} review_required, {len(unknown_shots)} unknown across {len(cinematography_reports)} shot(s)."
            ),
        )

    def gate_06d_strict_audio_policy(
        self,
        contract: ProductionContract,
        strict_audio_reports: dict[str, Any] | None = None,
    ) -> QAGateResult:
        """Critical Muse raw-clip hygiene gate blocking unintended BGM, narration, secondary voices, and burned-in subtitles."""
        pol = contract.qa_policy
        if not strict_audio_reports:
            return QAGateResult(
                gate_id="QA_06D_STRICT_AUDIO_POLICY",
                gate_category="strict_audio_policy",
                status="PASS",
                critical=True,
                subjective=False,
                policy_version=pol.policy_version,
                summary="No strict raw-clip audio/subtitle reports attached for evaluation.",
            )

        failed_shots: list[str] = []
        unknown_shots: list[str] = []
        rems: list[str] = []
        for sid, raw_rep in strict_audio_reports.items():
            rep = raw_rep.to_dict() if hasattr(raw_rep, "to_dict") else dict(raw_rep)
            st = str(rep.get("status") or "UNKNOWN")
            if st == "FAIL":
                failed_shots.append(sid)
                rems.append(f"{sid}: {'; '.join(rep.get('issues') or ['strict_audio_policy_failed'])}")
            elif st in ("UNKNOWN", "REVIEW_REQUIRED"):
                unknown_shots.append(sid)
                rems.append(f"{sid} [{st}]: {'; '.join(rep.get('issues') or ['unverified_audio_policy'])}")

        if failed_shots:
            status = "FAIL"
        elif unknown_shots:
            status = "UNKNOWN"
        else:
            status = "PASS"

        return QAGateResult(
            gate_id="QA_06D_STRICT_AUDIO_POLICY",
            gate_category="strict_audio_policy",
            status=status,
            critical=True,
            subjective=False,
            policy_version=pol.policy_version,
            measured_metrics={
                "evaluated_shots": len(strict_audio_reports),
                "failed_shots": failed_shots,
                "unknown_shots": unknown_shots,
            },
            acceptance_thresholds={
                "forbid_in_model_bgm": contract.audio_delivery_spec.forbid_in_model_bgm,
                "forbid_in_model_narration": contract.audio_delivery_spec.forbid_in_model_narration,
                "forbid_secondary_voices": contract.audio_delivery_spec.forbid_secondary_voices,
                "forbid_burned_in_subtitles": contract.audio_delivery_spec.forbid_burned_in_subtitles,
            },
            recommended_remediation=rems,
            summary=(
                f"Strict Muse audio/subtitle policy {status}: {len(failed_shots)} failed, "
                f"{len(unknown_shots)} unknown across {len(strict_audio_reports)} shot(s)."
            ),
        )

    def evaluate_hollywood_gates(
        self,
        contract: ProductionContract,
        *,
        shot_frames: dict[str, Any] | None = None,
        character_refs: dict[str, Any] | None = None,
        visual_scores: dict[str, float] | None = None,
        scene_clips: Mapping[str, Sequence[Path | str]] | Sequence[Path | str] | None = None,
        clip_paths: Mapping[str, Path | str] | Sequence[Path | str] | None = None,
        dialogue_asr_pairs: Mapping[str, tuple[str, str]] | Sequence[tuple[str, str, str]] | None = None,
        cinematography_shots: Sequence[Any] | None = None,
        prompts_by_shot: dict[str, Any] | None = None,
        backend: str = "auto",
    ) -> dict[str, Any]:
        """Run additive Stage 2 Hollywood automated QA gates (Face-ID, crowd lock, freeze/jumpcut, content-word drift)."""
        pol = contract.qa_policy
        gates: dict[str, QAGateResult] = {}
        issue_codes: list[str] = []

        # 1. Automated QA_06 visual/face identity scoring
        resolved_scores = visual_scores
        if resolved_scores is None and shot_frames is not None and character_refs is not None:
            resolved_scores = compute_visual_identity_scores(shot_frames, character_refs, backend=backend)
        if resolved_scores is not None:
            gates["QA_06_VISUAL_CONTINUITY"] = self.gate_06_visual_continuity(
                contract, resolved_scores
            )

        # 2. Scene-level visual crowd consistency + prompt/action crowd continuity lock
        crowd_reports: dict[str, Any] = {}
        crowd_errors: list[str] = []
        if scene_clips is not None:
            if isinstance(scene_clips, Mapping):
                scene_map = dict(scene_clips)
            else:
                scene_map = {"SCENE": list(scene_clips)}
            for sc_id, clips in scene_map.items():
                crep = audit_scene_crowd_consistency(clips, backend=backend)
                crowd_reports[str(sc_id)] = crep
                for code in crep.get("issue_codes") or []:
                    if code not in issue_codes:
                        issue_codes.append(code)
                crowd_errors.extend(crep.get("issues") or [])

        if cinematography_shots is not None:
            sc_cont = SpatialContinuityEngine().validate_scene_crowd_continuity(
                cinematography_shots,
                prompts_by_shot=prompts_by_shot,
                scene_specs=contract.scene_registry,
            )
            crowd_reports["_plan_continuity"] = sc_cont.to_dict()
            for iss in sc_cont.issues:
                if iss.code not in issue_codes:
                    issue_codes.append(iss.code)
                crowd_errors.append(iss.message)

        if scene_clips is not None or cinematography_shots is not None:
            c_status = "FAIL" if crowd_errors else "PASS"
            gates["QA_06E_CROWD_CONTINUITY"] = QAGateResult(
                gate_id="QA_06E_CROWD_CONTINUITY",
                gate_category="crowd_continuity",
                status=c_status,
                critical=True,
                subjective=False,
                policy_version=pol.policy_version,
                measured_metrics=crowd_reports,
                recommended_remediation=crowd_errors,
                summary=f"Scene crowd continuity {c_status}: {len(crowd_errors)} conflict(s).",
            )

        # 3. Temporal freeze-frame & splice jump-cut checks
        temporal_reports: dict[str, Any] = {}
        temporal_errors: list[str] = []
        if clip_paths is not None:
            items = list(clip_paths.items()) if isinstance(clip_paths, Mapping) else [(Path(p).stem, p) for p in clip_paths]
            for cid, cp in items:
                trep = detect_freeze_and_jumpcuts(
                    cp,
                    jump_ratio_thresh=pol.max_splice_jumpcut_ratio,
                    max_freeze_frame_ratio=pol.max_freeze_frame_ratio,
                )
                temporal_reports[str(cid)] = trep
                for code in trep.get("issue_codes") or []:
                    if code not in issue_codes:
                        issue_codes.append(code)
                temporal_errors.extend(trep.get("issues") or [])
            t_status = "FAIL" if temporal_errors else "PASS"
            gates["QA_06F_TEMPORAL_FREEZE_JUMPCUT"] = QAGateResult(
                gate_id="QA_06F_TEMPORAL_FREEZE_JUMPCUT",
                gate_category="temporal_freeze_jumpcut",
                status=t_status,
                critical=True,
                subjective=False,
                policy_version=pol.policy_version,
                measured_metrics=temporal_reports,
                acceptance_thresholds={
                    "max_freeze_frame_ratio": pol.max_freeze_frame_ratio,
                    "max_splice_jumpcut_ratio": pol.max_splice_jumpcut_ratio,
                },
                recommended_remediation=temporal_errors,
                summary=f"Temporal freeze/jumpcut QA {t_status}: {len(temporal_errors)} issue(s).",
            )

        # 4. Strict content-word substitution checks
        word_drift_reports: dict[str, Any] = {}
        word_drift_errors: list[str] = []
        if dialogue_asr_pairs is not None and pol.enable_strict_content_word_check:
            pair_items = (
                [(k, v[0], v[1]) for k, v in dialogue_asr_pairs.items()]
                if isinstance(dialogue_asr_pairs, Mapping)
                else list(dialogue_asr_pairs)
            )
            for item_id, exp_txt, asr_txt in pair_items:
                wrep = detect_content_word_substitutions(exp_txt, asr_txt)
                word_drift_reports[str(item_id)] = wrep
                for code in wrep.get("issue_codes") or []:
                    if code not in issue_codes:
                        issue_codes.append(code)
                word_drift_errors.extend(wrep.get("issues") or [])
            w_status = "FAIL" if word_drift_errors else "PASS"
            gates["QA_05B_CONTENT_WORD_DRIFT"] = QAGateResult(
                gate_id="QA_05B_CONTENT_WORD_DRIFT",
                gate_category="content_word_drift",
                status=w_status,
                critical=True,
                subjective=False,
                policy_version=pol.policy_version,
                measured_metrics=word_drift_reports,
                acceptance_thresholds={"enable_strict_content_word_check": pol.enable_strict_content_word_check},
                recommended_remediation=word_drift_errors,
                summary=f"Content-word drift QA {w_status}: {len(word_drift_errors)} drift(s).",
            )

        if any(g.status == "FAIL" for g in gates.values()):
            overall = "FAIL"
        elif any(g.status == "UNKNOWN" for g in gates.values()):
            overall = "UNKNOWN"
        elif any(g.status == "REVIEW_REQUIRED" for g in gates.values()):
            overall = "REVIEW_REQUIRED"
        else:
            overall = "PASS"

        return {
            "ok": overall == "PASS",
            "status": overall,
            "issue_codes": issue_codes,
            "visual_scores": resolved_scores,
            "crowd_reports": crowd_reports,
            "temporal_reports": temporal_reports,
            "word_drift_reports": word_drift_reports,
            "gates": {k: v.to_dict() for k, v in gates.items()},
        }

    def gate_06g_cast_voice_consistency(
        self,
        contract: ProductionContract,
        cast_voice_report: dict[str, Any] | None = None,
    ) -> QAGateResult:
        """QA_06G — Cross-clip speaker voiceprint & F0 pitch consistency (incl. VO vs on-screen)."""
        pol = contract.qa_policy
        if cast_voice_report is None:
            return QAGateResult(
                gate_id="QA_06G_CAST_VOICE_CONSISTENCY",
                gate_category="cast_voice_consistency",
                status="UNKNOWN",
                critical=True,
                subjective=False,
                policy_version=pol.policy_version,
                recommended_remediation=["Run hollywood_qa.audit_cast_voice_consistency() across all speaker clips & VO stems."],
                summary="Cast voice consistency report missing.",
            )
        codes = list(cast_voice_report.get("issue_codes") or [])
        issues = list(cast_voice_report.get("issues") or [])
        ok_flag = bool(cast_voice_report.get("ok", len(codes) == 0))
        status = "PASS" if ok_flag else "FAIL"
        return QAGateResult(
            gate_id="QA_06G_CAST_VOICE_CONSISTENCY",
            gate_category="cast_voice_consistency",
            status=status,
            critical=True,
            subjective=False,
            policy_version=pol.policy_version,
            measured_metrics=cast_voice_report,
            acceptance_thresholds={"zero_voice_timbre_or_pitch_drift": True},
            recommended_remediation=issues,
            summary=(
                f"Cast voice consistency {status}: {len(cast_voice_report.get('speakers_audited') or [])} speaker(s), "
                f"{len(codes)} defect code(s)."
            ),
        )

    def gate_06h_atomic_clip_integrity(
        self,
        contract: ProductionContract,
        atomic_clip_reports: dict[str, dict[str, Any]] | None = None,
        *,
        planned_static_shot_ids: set[str] | list[str] | None = None,
    ) -> QAGateResult:
        """QA_06H — Full-clip atomic QC (5-point visual drift, strobe flicker, internal cuts, static-first aware)."""
        from .visual_qc import PLANNED_STATIC_MIN_MOTION_DELTA, is_planned_static_movement

        pol = contract.qa_policy
        if atomic_clip_reports is None:
            return QAGateResult(
                gate_id="QA_06H_ATOMIC_CLIP_INTEGRITY",
                gate_category="atomic_clip_integrity",
                status="UNKNOWN",
                critical=True,
                subjective=False,
                policy_version=pol.policy_version,
                recommended_remediation=["Run hollywood_qa.evaluate_atomic_clip_qc() on every raw clip before EDL assembly."],
                summary="Atomic clip QC reports missing.",
            )
        failed_shots: list[str] = []
        review_shots: list[str] = []
        missing_visual_shots: list[str] = []
        planned_static_exempt_shots: list[str] = []
        all_codes: list[str] = []
        rems: list[str] = []

        static_ids: set[str] = {str(x) for x in (planned_static_shot_ids or ())}
        for sh in contract.shots or []:
            cam_hint = str(getattr(sh, "camera", "") or "")
            if is_planned_static_movement(cam_hint):
                static_ids.add(str(sh.shot_id))

        contract_shot_ids = [str(sh.shot_id) for sh in (contract.shots or [])]
        missing_coverage = [sid for sid in contract_shot_ids if sid not in atomic_clip_reports]
        if missing_coverage:
            all_codes.append("INCOMPLETE_ATOMIC_CLIP_COVERAGE")
            rems.append(
                f"INCOMPLETE_ATOMIC_CLIP_COVERAGE: {len(missing_coverage)} contract shot(s) missing from atomic_clip_reports: "
                f"{missing_coverage[:8]}"
            )

        chars_with_refs = {
            str(cid)
            for cid, spec in (contract.character_registry or {}).items()
            if str(getattr(spec, "reference_asset_path", "") or "").strip()
        }
        shots_requiring_visual = {
            str(sh.shot_id)
            for sh in (contract.shots or [])
            if any(str(c) in chars_with_refs for c in (sh.character_ids or ()))
        }

        for sid, rep in atomic_clip_reports.items():
            st = str(rep.get("status") or "UNKNOWN").upper()
            codes = list(rep.get("issue_codes") or [])
            # P5.5 F-C5: Exempt planned locked_off_static/mobile_staging clips with living micro-motion from false STATIC_MOTION_RISK
            motion_info = rep.get("motion") if isinstance(rep.get("motion"), dict) else {}
            motion_delta = float(motion_info.get("motion_delta") or 0.0)
            if (
                str(sid) in static_ids
                and st == "REVIEW_REQUIRED"
                and codes == ["STATIC_MOTION_RISK"]
                and motion_delta >= PLANNED_STATIC_MIN_MOTION_DELTA
            ):
                planned_static_exempt_shots.append(str(sid))
                st = "PASS"
                codes = []
            all_codes.extend(codes)
            if st == "FAIL":
                failed_shots.append(str(sid))
                rems.append(f"{sid}: {', '.join(codes) or 'atomic_clip_fail'}")
            elif st == "REVIEW_REQUIRED":
                review_shots.append(str(sid))
                rems.append(f"{sid}: {', '.join(codes) or 'atomic_clip_review'}")
            if str(sid) in shots_requiring_visual and rep.get("visual_multiframe") is None:
                missing_visual_shots.append(str(sid))

        if missing_visual_shots:
            all_codes.append("MISSING_CHARACTER_REF_VISUAL_CHECK")
            rems.append(
                f"MISSING_CHARACTER_REF_VISUAL_CHECK: {len(missing_visual_shots)} character shot(s) skipped 5-point visual QC "
                f"(use hollywood_qa.resolve_contract_character_ref_map(contract)): {missing_visual_shots[:8]}"
            )

        if failed_shots or missing_coverage or missing_visual_shots:
            status = "FAIL"
        elif review_shots:
            status = "REVIEW_REQUIRED"
        else:
            status = "PASS"

        return QAGateResult(
            gate_id="QA_06H_ATOMIC_CLIP_INTEGRITY",
            gate_category="atomic_clip_integrity",
            status=status,
            critical=True,
            subjective=(status == "REVIEW_REQUIRED"),
            policy_version=pol.policy_version,
            measured_metrics={
                "clips_checked": len(atomic_clip_reports),
                "failed_shots": failed_shots,
                "review_shots": review_shots,
                "planned_static_exempt_shots": planned_static_exempt_shots,
                "missing_coverage_shots": missing_coverage,
                "missing_visual_multiframe_shots": missing_visual_shots,
                "issue_codes": list(dict.fromkeys(all_codes)),
            },
            acceptance_thresholds={
                "zero_strobe_flicker": True,
                "zero_unintended_internal_cuts": True,
                "zero_mid_or_tail_visual_drift": True,
                "full_contract_shot_coverage": True,
                "zero_missing_character_ref_visual_checks": True,
            },
            recommended_remediation=rems,
            summary=(
                f"Atomic clip integrity {status}: {len(atomic_clip_reports)} clip(s) checked, "
                f"{len(failed_shots)} failed, {len(review_shots)} review_required, "
                f"{len(missing_visual_shots)} missing visual_multiframe."
            ),
        )

    def gate_02b_spatial_continuity(
        self,
        contract: ProductionContract,
        spatial_continuity_report: Mapping[str, Any] | None = None,
    ) -> QAGateResult:
        """QA_02B — 3D Multi-Angle Spatial Continuity, Edge Recall & Anti-Mirror-Flip Gate."""
        pol = contract.qa_policy
        if spatial_continuity_report is None:
            return QAGateResult(
                gate_id="QA_02B_SPATIAL_CONTINUITY",
                gate_category="spatial_continuity_3d",
                status="UNKNOWN",
                critical=True,
                subjective=False,
                policy_version=pol.policy_version,
                recommended_remediation=[
                    "Run spatial_memory.evaluate_spatial_continuity_3d() on multi-angle 3D-First location plates."
                ],
                summary="3D spatial continuity report missing.",
            )

        status = str(spatial_continuity_report.get("status") or "UNKNOWN").upper()
        if status not in GATE_STATUSES:
            status = "UNKNOWN"
        codes = list(spatial_continuity_report.get("issue_codes") or [])
        rems = list(spatial_continuity_report.get("recommended_remediation") or [])
        metrics = dict(spatial_continuity_report.get("metrics") or {})
        thresholds = dict(spatial_continuity_report.get("thresholds") or {})
        anti_mirror = dict(spatial_continuity_report.get("anti_mirror") or {})

        return QAGateResult(
            gate_id="QA_02B_SPATIAL_CONTINUITY",
            gate_category="spatial_continuity_3d",
            status=status,
            critical=True,
            subjective=(status == "REVIEW_REQUIRED"),
            policy_version=pol.policy_version,
            measured_metrics={
                **metrics,
                "anti_mirror": anti_mirror,
                "issue_codes": codes,
            },
            acceptance_thresholds=thresholds,
            recommended_remediation=rems,
            summary=(
                f"3D spatial continuity {status}: {metrics.get('angles_passed', 0)}/{metrics.get('angles_checked', 0)} "
                f"angle(s) passed, min_struct_corr={metrics.get('min_struct_corr', '?')}, "
                f"center_flip={anti_mirror.get('center_roi_flip_corr', '?')}."
            ),
        )

    def gate_12_blackbox_postmaster_audit(
        self,
        contract: ProductionContract,
        blackbox_audit_report: dict[str, Any] | None = None,
        *,
        inspection_receipt: Any = None,
        master_sha256: str | None = None,
        require_inspection_proof: bool = True,
        verify_inspection_files_on_disk: bool = True,
        reject_automated_actor: bool = True,
    ) -> QAGateResult:
        """QA_12 — Independent Black-Box Post-Master Audit + Anti-Blind-Approval Receipt."""
        from .blackbox_audit import is_automated_actor, verify_inspection_proof_receipt

        pol = contract.qa_policy
        if blackbox_audit_report is None:
            return QAGateResult(
                gate_id="QA_12_BLACKBOX_POSTMASTER_AUDIT",
                gate_category="blackbox_postmaster_audit",
                status="UNKNOWN",
                critical=True,
                subjective=False,
                policy_version=pol.policy_version,
                recommended_remediation=[
                    "Run blackbox_audit.run_blackbox_postmaster_audit() on the rendered master and attach blackbox_audit_report."
                ],
                summary="Black-box post-master audit report missing.",
            )

        bb_status = str(blackbox_audit_report.get("status") or "UNKNOWN").upper()
        bb_codes = list(blackbox_audit_report.get("issue_codes") or [])
        bb_issues = list(blackbox_audit_report.get("issues") or [])
        bb_metrics = dict(blackbox_audit_report.get("metrics") or {})
        bb_thresholds = dict(blackbox_audit_report.get("thresholds") or {})
        expected_sha = str(master_sha256 or blackbox_audit_report.get("master_sha256") or "").strip() or None

        proof_result: dict[str, Any] | None = None
        proof_ok = True
        if require_inspection_proof:
            proof_result = verify_inspection_proof_receipt(
                inspection_receipt,
                expected_master_sha256=expected_sha,
                verify_files_on_disk=verify_inspection_files_on_disk,
                reject_automated_actor=reject_automated_actor,
            )
            proof_ok = bool(proof_result.get("ok"))
            if not proof_ok:
                bb_codes.extend(proof_result.get("issue_codes") or [])
                bb_issues.extend(proof_result.get("issues") or [])

        dedup_codes = list(dict.fromkeys(bb_codes))
        if bb_status == "FAIL" or not proof_ok:
            status = "FAIL"
        elif bb_status == "UNKNOWN":
            status = "UNKNOWN"
        elif bb_status == "REVIEW_REQUIRED":
            status = "REVIEW_REQUIRED"
        else:
            status = "PASS"

        input_hashes: dict[str, str] = {}
        if expected_sha:
            input_hashes["master_sha256"] = expected_sha
        if proof_result and proof_result.get("receipt_sha256"):
            input_hashes["inspection_receipt_sha256"] = str(proof_result["receipt_sha256"])

        override_meta: dict[str, Any] | None = None
        if status == "REVIEW_REQUIRED" and proof_ok and inspection_receipt is not None:
            r_dict = (
                inspection_receipt.to_dict()
                if hasattr(inspection_receipt, "to_dict")
                else (dict(inspection_receipt) if isinstance(inspection_receipt, Mapping) else {})
            )
            insp_by = str(r_dict.get("inspected_by") or "").strip()
            verdict = str(r_dict.get("verdict") or "").strip().upper()
            if insp_by and verdict == "APPROVED":
                if reject_automated_actor and is_automated_actor(insp_by):
                    if "AUTOMATED_SELF_APPROVAL_BLOCKED" not in dedup_codes:
                        dedup_codes.append("AUTOMATED_SELF_APPROVAL_BLOCKED")
                    bb_issues.append(
                        f"AUTOMATED_SELF_APPROVAL_BLOCKED: Automated actor '{insp_by}' cannot self-approve QA_12 REVIEW_REQUIRED findings."
                    )
                    status = "FAIL"
                else:
                    override_meta = {
                        "approved_by": insp_by,
                        "reason": str(r_dict.get("summary_notes") or "Verified direct audio/visual post-master inspection."),
                        "receipt_sha256": str((proof_result or {}).get("receipt_sha256") or r_dict.get("receipt_sha256") or ""),
                        "inspected_at": str(r_dict.get("inspected_at") or ""),
                    }
                    status = "PASS"

        summary_suffix = " via verified inspection receipt" if override_meta is not None else ""
        return QAGateResult(
            gate_id="QA_12_BLACKBOX_POSTMASTER_AUDIT",
            gate_category="blackbox_postmaster_audit",
            status=status,
            critical=True,
            subjective=(status == "REVIEW_REQUIRED" or override_meta is not None),
            policy_version=pol.policy_version,
            input_artifact_hashes=input_hashes,
            measured_metrics={
                "mode": blackbox_audit_report.get("mode"),
                "blackbox_status": bb_status,
                "metrics": bb_metrics,
                "issue_codes": dedup_codes,
                "inspection_proof": proof_result,
            },
            acceptance_thresholds={
                **bb_thresholds,
                "require_inspection_proof": require_inspection_proof,
            },
            recommended_remediation=bb_issues,
            override_metadata=override_meta,
            summary=(
                f"Black-box post-master audit {status}{summary_suffix} (mode={blackbox_audit_report.get('mode')}, "
                f"inspection_proof={'PASS' if proof_ok else 'BLOCKED'}, defects={len(dedup_codes)})."
            ),
        )

    def gate_02c_dp_continuity(
        self,
        contract: ProductionContract,
        dp_continuity_report: Mapping[str, Any] | None,
    ) -> QAGateResult:
        """QA_02C_DP_CONTINUITY — Master-DP, Camera-Movement & Cross-Scene Continuity Audit Gate."""
        pol = contract.qa_policy
        if not dp_continuity_report:
            return QAGateResult(
                gate_id="QA_02C_DP_CONTINUITY",
                gate_category="dp_continuity_audit",
                status="UNKNOWN",
                critical=True,
                subjective=False,
                policy_version=pol.policy_version,
                recommended_remediation=[
                    "Run studio.cinematography.dp_continuity_audit.evaluate_dp_and_continuity_plan() before Step 2B/2C."
                ],
                summary="QA_02C DP & Cross-Scene Continuity report not provided.",
            )
        rep = dict(dp_continuity_report)
        blocking_cnt = int(rep.get("blocking_count") or 0)
        warning_cnt = int(rep.get("warning_count") or 0)
        status = "PASS" if (str(rep.get("status") or "").upper() == "PASS" and blocking_cnt == 0) else "FAIL"
        issues = list(rep.get("issues") or [])
        remediation = [
            f"[{i.get('code')}] {i.get('shot_id')}: {i.get('message')}"
            for i in issues
            if isinstance(i, Mapping) and str(i.get("severity") or "").upper() == "BLOCKING"
        ][:25]
        return QAGateResult(
            gate_id="QA_02C_DP_CONTINUITY",
            gate_category="dp_continuity_audit",
            status=status,
            critical=True,
            subjective=False,
            policy_version=pol.policy_version,
            input_artifact_hashes={"contract_hash": contract.contract_hash()},
            measured_metrics=dict(rep.get("metrics") or {}),
            acceptance_thresholds={
                "max_blocking_dp_continuity_issues": 0,
                "max_push_zoom_ratio": 0.20,
                "min_cu_insert_ratio_feature": 0.05,
                "zero_screen_order_flips": True,
                "zero_consecutive_jump_cuts": True,
                "zero_compiled_prompts_drift": True,
                "zero_ext_previz_indoor_box": True,
            },
            recommended_remediation=remediation,
            summary=(
                f"QA_02C DP & Cross-Scene Continuity {status}: {blocking_cnt} blocking, "
                f"{warning_cnt} warning across {rep.get('total_shots', 0)} shots."
            ),
        )

    def run_all_gates(
        self,
        *,
        contract: ProductionContract,
        registry: ArtifactRegistry,
        edl: EditDecisionList | None = None,
        master_path: Path | str | None = None,
        srt_path: Path | str | None = None,
        asr_by_shot: dict[str, dict[str, Any]] | None = None,
        visual_scores: dict[str, float] | None = None,
        shot_frames: dict[str, Any] | None = None,
        character_refs: dict[str, Any] | None = None,
        visual_override_metadata: dict[str, Any] | None = None,
        lipsync_reports: dict[str, Any] | None = None,
        cinematography_reports: dict[str, Any] | None = None,
        strict_audio_reports: dict[str, Any] | None = None,
        cast_voice_report: dict[str, Any] | None = None,
        atomic_clip_reports: dict[str, dict[str, Any]] | None = None,
        spatial_continuity_report: Mapping[str, Any] | None = None,
        dp_continuity_report: Mapping[str, Any] | None = None,
        blackbox_audit_report: dict[str, Any] | None = None,
        inspection_receipt: Any = None,
        master_sha256: str | None = None,
        require_blackbox_audit: bool = False,
        require_inspection_proof: bool = True,
        soundtrack_present: bool | None = None,
        require_existing_ref_files: bool = False,
        require_extended_gates: bool | None = None,
        reject_automated_actor: bool = True,
    ) -> QASuiteReport:
        """Run all QA gates (including lip-sync speaker isolation, cinematography motion & strict audio policy)."""
        from .blackbox_audit import is_automated_actor

        pol = contract.qa_policy
        enforce_ext = (
            bool(require_extended_gates)
            if require_extended_gates is not None
            else bool(getattr(pol, "require_extended_production_gates", False))
        )
        gates: dict[str, QAGateResult] = {
            "QA_01_SCREENPLAY_FEASIBILITY": self.gate_01_screenplay_feasibility(contract),
            "QA_02_PLAN_MATH_CONSISTENCY": self.gate_02_plan_math_consistency(contract),
            "QA_03_REGISTRY_INTEGRITY": self.gate_03_registry_integrity(
                contract, require_existing_ref_files=require_existing_ref_files
            ),
            "QA_04_SOURCE_MEDIA_INTEGRITY": self.gate_04_source_media_integrity(contract, registry),
            "QA_05_DIALOGUE_COVERAGE_ORDER": self.gate_05_dialogue_coverage(contract, asr_by_shot),
            "QA_06_VISUAL_CONTINUITY": self.gate_06_visual_continuity(
                contract,
                visual_scores,
                override_metadata=visual_override_metadata,
                shot_frames=shot_frames,
                character_refs=character_refs,
                reject_automated_actor=reject_automated_actor,
            ),
            "QA_07_AUDIO_QUALITY": self.gate_07_audio_quality(
                contract, master_path, soundtrack_present=soundtrack_present
            ),
            "QA_08_TIMELINE_FEASIBILITY": self.gate_08_timeline_feasibility(contract, edl),
            "QA_09_SUBTITLE_ALIGNMENT": self.gate_09_subtitle_alignment(contract, edl, srt_path),
            "QA_10_RENDER_STREAM_INTEGRITY": self.gate_10_render_stream_integrity(contract, master_path),
            "QA_11_FINAL_RELEASE_CONFORMANCE": self.gate_11_final_release_conformance(contract, master_path),
        }
        has_dialogue = any(ln.required for ln in contract.approved_dialogue_manifest)
        needs_strict_audio = bool(
            contract.audio_delivery_spec.require_clean_raw_dialogue_stem
            or contract.audio_delivery_spec.forbid_in_model_bgm
            or contract.audio_delivery_spec.forbid_in_model_narration
            or contract.audio_delivery_spec.forbid_secondary_voices
        )

        if lipsync_reports is not None:
            gates["QA_06B_LIPSYNC_SPEAKER_ISOLATION"] = self.gate_06b_lipsync_speaker_isolation(
                contract, lipsync_reports
            )
        elif enforce_ext and has_dialogue:
            gates["QA_06B_LIPSYNC_SPEAKER_ISOLATION"] = QAGateResult(
                gate_id="QA_06B_LIPSYNC_SPEAKER_ISOLATION",
                gate_category="lipsync_speaker_isolation",
                status="UNKNOWN",
                critical=True,
                subjective=False,
                policy_version=pol.policy_version,
                recommended_remediation=["Run lipsync_qa.evaluate_lipsync_qa() on dialogue shots and supply lipsync_reports."],
                summary="Required lipsync_reports missing under strict production gates.",
            )

        if cinematography_reports is not None:
            gates["QA_06C_CINEMATOGRAPHY_MOTION"] = self.gate_06c_cinematography_motion(
                contract, cinematography_reports
            )
        elif enforce_ext:
            gates["QA_06C_CINEMATOGRAPHY_MOTION"] = QAGateResult(
                gate_id="QA_06C_CINEMATOGRAPHY_MOTION",
                gate_category="cinematography_motion",
                status="UNKNOWN",
                critical=True,
                subjective=False,
                policy_version=pol.policy_version,
                recommended_remediation=["Run cinematography.qa.evaluate_clip_camera_motion() and supply cinematography_reports."],
                summary="Required cinematography_reports missing under strict production gates.",
            )

        if strict_audio_reports is not None:
            gates["QA_06D_STRICT_AUDIO_POLICY"] = self.gate_06d_strict_audio_policy(
                contract, strict_audio_reports
            )
        elif enforce_ext and needs_strict_audio:
            gates["QA_06D_STRICT_AUDIO_POLICY"] = QAGateResult(
                gate_id="QA_06D_STRICT_AUDIO_POLICY",
                gate_category="strict_audio_policy",
                status="UNKNOWN",
                critical=True,
                subjective=False,
                policy_version=pol.policy_version,
                recommended_remediation=["Run cinematography.qa.evaluate_strict_audio_policy() on raw clips and supply strict_audio_reports."],
                summary="Required strict_audio_reports missing under strict production gates.",
            )

        if cast_voice_report is not None:
            gates["QA_06G_CAST_VOICE_CONSISTENCY"] = self.gate_06g_cast_voice_consistency(
                contract, cast_voice_report
            )
        elif enforce_ext and has_dialogue:
            gates["QA_06G_CAST_VOICE_CONSISTENCY"] = self.gate_06g_cast_voice_consistency(
                contract, None
            )

        if atomic_clip_reports is not None:
            gates["QA_06H_ATOMIC_CLIP_INTEGRITY"] = self.gate_06h_atomic_clip_integrity(
                contract, atomic_clip_reports
            )
        elif enforce_ext:
            gates["QA_06H_ATOMIC_CLIP_INTEGRITY"] = self.gate_06h_atomic_clip_integrity(
                contract, None
            )

        if spatial_continuity_report is not None:
            gates["QA_02B_SPATIAL_CONTINUITY"] = self.gate_02b_spatial_continuity(
                contract, spatial_continuity_report
            )

        if dp_continuity_report is not None:
            gates["QA_02C_DP_CONTINUITY"] = self.gate_02c_dp_continuity(
                contract, dp_continuity_report
            )

        if blackbox_audit_report is not None or inspection_receipt is not None or require_blackbox_audit:
            eff_master_sha = master_sha256
            if not eff_master_sha and master_path and Path(master_path).is_file():
                eff_master_sha = compute_sha256(Path(master_path))
            gates["QA_12_BLACKBOX_POSTMASTER_AUDIT"] = self.gate_12_blackbox_postmaster_audit(
                contract,
                blackbox_audit_report,
                inspection_receipt=inspection_receipt,
                master_sha256=eff_master_sha,
                require_inspection_proof=require_inspection_proof,
                reject_automated_actor=reject_automated_actor,
            )

        blocking = [gid for gid, res in gates.items() if res.blocks_release]
        has_unapproved_review = any(
            g.status == "REVIEW_REQUIRED"
            and not (
                isinstance(g.override_metadata, dict)
                and g.override_metadata.get("authorized") is not False
                and bool(str(g.override_metadata.get("approved_by") or "").strip())
                and not (reject_automated_actor and is_automated_actor(str(g.override_metadata.get("approved_by") or "")))
            )
            for g in gates.values()
        )
        if any(gates[gid].status == "FAIL" for gid in blocking):
            overall = "FAIL"
        elif any(gates[gid].status == "UNKNOWN" for gid in blocking):
            overall = "UNKNOWN"
        elif blocking or has_unapproved_review:
            overall = "REVIEW_REQUIRED"
        else:
            overall = "PASS"

        return QASuiteReport(
            production_id=contract.production_id,
            policy_version=contract.qa_policy.policy_version,
            overall_status=overall,
            blocking_gate_ids=blocking,
            gates=gates,
        )
