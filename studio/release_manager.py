"""Phase 9 — Independent Release Manager.

Sole authority permitted to grant RELEASE_APPROVED status. Independently verifies
production contract integrity, screenplay hash, exact scene/shot coverage,
dialogue coverage, render stream & audio conformance, frame-based runtime
tolerance, artifact hashes, and untrusted cloud subagent claims.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .artifact_registry import ArtifactRegistry, compute_sha256
from .edl_engine import EditDecisionList
from .production_contract import ProductionContract, verify_screenplay_integrity
from .provider_adapters import verify_cloud_subagent_report
from .qa_engine import CentralQAEngine, QASuiteReport

__all__ = [
    "ReleaseBlockedError",
    "ReleaseDecision",
    "ReleaseManager",
]


class ReleaseBlockedError(RuntimeError):
    """Raised when an attempt is made to release a production that failed release gating."""


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass
class ReleaseDecision:
    production_id: str
    contract_version: str
    screenplay_version: str
    screenplay_hash: str
    release_status: str  # RELEASE_APPROVED | BLOCKED | FAILED | REVIEW_REQUIRED
    approved: bool
    master_path: str
    master_sha256: str
    edl_signature: str
    qa_report: QASuiteReport
    blocking_reasons: list[str] = field(default_factory=list)
    release_checks: dict[str, bool] = field(default_factory=dict)
    decided_at: str = field(default_factory=_utc_now)

    def to_dict(self) -> dict[str, Any]:
        return {
            "production_id": self.production_id,
            "contract_version": self.contract_version,
            "screenplay_version": self.screenplay_version,
            "screenplay_hash": self.screenplay_hash,
            "release_status": self.release_status,
            "approved": self.approved,
            "master_path": self.master_path,
            "master_sha256": self.master_sha256,
            "edl_signature": self.edl_signature,
            "qa_report": self.qa_report.to_dict(),
            "blocking_reasons": list(self.blocking_reasons),
            "release_checks": dict(self.release_checks),
            "decided_at": self.decided_at,
        }


class ReleaseManager:
    """Independent release gatekeeper that cannot be bypassed by cloud subagents."""

    def __init__(self, qa_engine: CentralQAEngine | None = None) -> None:
        self.qa_engine = qa_engine or CentralQAEngine()

    def evaluate_release(
        self,
        *,
        contract: ProductionContract,
        registry: ArtifactRegistry,
        edl: EditDecisionList | None,
        master_path: Path | str | None,
        srt_path: Path | str | None = None,
        asr_by_shot: dict[str, dict[str, Any]] | None = None,
        visual_scores: dict[str, float] | None = None,
        visual_override_metadata: dict[str, Any] | None = None,
        lipsync_reports: dict[str, Any] | None = None,
        cinematography_reports: dict[str, Any] | None = None,
        strict_audio_reports: dict[str, Any] | None = None,
        cast_voice_report: dict[str, Any] | None = None,
        atomic_clip_reports: dict[str, dict[str, Any]] | None = None,
        blackbox_audit_report: dict[str, Any] | None = None,
        inspection_receipt: Any = None,
        require_blackbox_audit: bool = False,
        require_inspection_proof: bool = True,
        soundtrack_present: bool | None = None,
        cloud_subagent_report: dict[str, Any] | None = None,
        expected_master_sha256: str | None = None,
        require_existing_ref_files: bool = False,
        require_extended_gates: bool | None = None,
        reject_automated_actor: bool = True,
    ) -> ReleaseDecision:
        """Independently run all QA gates and release-level checks before granting approval."""
        blocking_reasons: list[str] = []
        checks: dict[str, bool] = {}

        # 1. Screenplay version & hash integrity
        sp_ok, sp_exp, sp_act = verify_screenplay_integrity(contract)
        checks["screenplay_hash_intact"] = sp_ok
        if not sp_ok:
            blocking_reasons.append(f"Screenplay hash mismatch (expected {sp_exp[:12]}, got {sp_act[:12]}).")

        # 2. Exact required scenes & shots in EDL (no missing AND no unexplained extra media!)
        if edl is not None and "picture" in edl.tracks:
            edl_shot_ids = [it.shot_id for it in edl.tracks["picture"].items]
            req_shot_ids = [sh.shot_id for sh in contract.shots]
            missing_sh = [s for s in req_shot_ids if s not in set(edl_shot_ids)]
            extra_sh = [s for s in edl_shot_ids if s not in set(req_shot_ids)]
            exact_shots = (not missing_sh) and (not extra_sh) and (edl_shot_ids == req_shot_ids)
            checks["exact_required_shots_and_order"] = exact_shots
            if not exact_shots:
                blocking_reasons.append(
                    f"EDL shot mismatch: missing={missing_sh}, extra={extra_sh}, order_match={edl_shot_ids == req_shot_ids}"
                )

            req_scene_ids = [sc.scene_id for sc in contract.scene_registry]
            shot_scene_map = {sh.shot_id: sh.scene_id for sh in contract.shots}
            present_scenes: list[str] = []
            for sid in edl_shot_ids:
                sc_id = shot_scene_map.get(sid)
                if sc_id and (not present_scenes or present_scenes[-1] != sc_id):
                    present_scenes.append(sc_id)
            scenes_ok = (not req_scene_ids) or (set(req_scene_ids).issubset(set(present_scenes)))
            checks["exact_required_scenes"] = scenes_ok
            if not scenes_ok:
                blocking_reasons.append(f"Missing required scenes in EDL: expected {req_scene_ids}, got {present_scenes}")
        else:
            checks["exact_required_shots_and_order"] = False
            checks["exact_required_scenes"] = False
            blocking_reasons.append("Missing validated EDL picture track.")

        # 3. Master file & SHA-256 verification
        m_path_str = str(master_path or "")
        m_path = Path(m_path_str) if m_path_str else None
        master_sha = compute_sha256(m_path) if (m_path and m_path.is_file()) else ""
        checks["master_artifact_hash_verified"] = bool(master_sha) and (
            expected_master_sha256 is None or master_sha.lower() == expected_master_sha256.lower()
        )
        if not checks["master_artifact_hash_verified"]:
            blocking_reasons.append("Master file missing or SHA-256 hash mismatch.")

        # 4. Untrusted cloud subagent claim verification (can NEVER bypass local validation!)
        if cloud_subagent_report is not None:
            sub_ver = verify_cloud_subagent_report(
                cloud_subagent_report,
                contract,
                local_master_path=m_path,
                edl_signature=edl.edl_signature if edl else None,
            )
            checks["cloud_subagent_claim_verified"] = sub_ver.trusted
            if not sub_ver.trusted:
                blocking_reasons.append(
                    f"Cloud subagent claim rejected ({sub_ver.claimed_status}): {'; '.join(sub_ver.discrepancies)}"
                )

        # 5. Run full Central QA Engine (hard-gating face drift, Netflix SRT & optional strict extended gates)
        qa_report = self.qa_engine.run_all_gates(
            contract=contract,
            registry=registry,
            edl=edl,
            master_path=m_path,
            srt_path=srt_path,
            asr_by_shot=asr_by_shot,
            visual_scores=visual_scores,
            visual_override_metadata=visual_override_metadata,
            lipsync_reports=lipsync_reports,
            cinematography_reports=cinematography_reports,
            strict_audio_reports=strict_audio_reports,
            cast_voice_report=cast_voice_report,
            atomic_clip_reports=atomic_clip_reports,
            blackbox_audit_report=blackbox_audit_report,
            inspection_receipt=inspection_receipt,
            master_sha256=master_sha or None,
            require_blackbox_audit=require_blackbox_audit,
            require_inspection_proof=require_inspection_proof,
            soundtrack_present=soundtrack_present,
            require_existing_ref_files=require_existing_ref_files,
            require_extended_gates=require_extended_gates,
            reject_automated_actor=reject_automated_actor,
        )

        if "QA_12_BLACKBOX_POSTMASTER_AUDIT" in qa_report.gates:
            checks["blackbox_postmaster_verified"] = (
                qa_report.gates["QA_12_BLACKBOX_POSTMASTER_AUDIT"].status == "PASS"
            )

        for gid in qa_report.blocking_gate_ids:
            g = qa_report.gates[gid]
            blocking_reasons.append(f"{gid} [{g.status}]: {g.summary}")

        from .blackbox_audit import is_automated_actor

        # Surface unapproved REVIEW_REQUIRED gates even if non-critical so release cannot silently pass
        review_only_gates = [
            gid
            for gid, g in qa_report.gates.items()
            if g.status == "REVIEW_REQUIRED"
            and gid not in qa_report.blocking_gate_ids
            and not (
                isinstance(g.override_metadata, dict)
                and g.override_metadata.get("authorized") is not False
                and bool(str(g.override_metadata.get("approved_by") or "").strip())
                and not (reject_automated_actor and is_automated_actor(str(g.override_metadata.get("approved_by") or "")))
            )
        ]
        for gid in review_only_gates:
            g = qa_report.gates[gid]
            blocking_reasons.append(f"{gid} [REVIEW_REQUIRED]: {g.summary}")

        checks["all_critical_qa_gates_passed"] = len(qa_report.blocking_gate_ids) == 0
        checks["all_reviews_signed_off"] = len(review_only_gates) == 0

        # Decide final release status
        has_hard_fail = any(
            qa_report.gates[gid].status == "FAIL" for gid in qa_report.blocking_gate_ids
        ) or any(
            not checks[k]
            for k in (
                "screenplay_hash_intact",
                "exact_required_shots_and_order",
                "exact_required_scenes",
                "master_artifact_hash_verified",
            )
        ) or (cloud_subagent_report is not None and not checks.get("cloud_subagent_claim_verified", False))

        has_unknown = any(qa_report.gates[gid].status == "UNKNOWN" for gid in qa_report.blocking_gate_ids)
        has_review_only = (
            (not has_hard_fail)
            and (not has_unknown)
            and (bool(qa_report.blocking_gate_ids) or bool(review_only_gates) or qa_report.overall_status == "REVIEW_REQUIRED")
        )

        if not blocking_reasons and qa_report.overall_status == "PASS":
            rel_status = "RELEASE_APPROVED"
            approved = True
        elif has_review_only:
            rel_status = "REVIEW_REQUIRED"
            approved = False
        elif has_unknown and not has_hard_fail:
            rel_status = "BLOCKED"
            approved = False
        else:
            rel_status = "FAILED" if has_hard_fail else "BLOCKED"
            approved = False

        return ReleaseDecision(
            production_id=contract.production_id,
            contract_version=contract.contract_version,
            screenplay_version=contract.screenplay_version,
            screenplay_hash=contract.screenplay_hash,
            release_status=rel_status,
            approved=approved,
            master_path=m_path_str,
            master_sha256=master_sha,
            edl_signature=edl.edl_signature if edl else "",
            qa_report=qa_report,
            blocking_reasons=blocking_reasons,
            release_checks=checks,
        )

    def assert_release_approved(self, decision: ReleaseDecision) -> ReleaseDecision:
        """Hard guard raising ReleaseBlockedError if decision is not RELEASE_APPROVED."""
        if not decision.approved or decision.release_status != "RELEASE_APPROVED":
            raise ReleaseBlockedError(
                f"Release BLOCKED ({decision.release_status}) for '{decision.production_id}': "
                + "; ".join(decision.blocking_reasons)
            )
        return decision
