"""Phase 2 — Stateful Production Orchestrator with Persistent Checkpoints & Idempotent Resume.

Enforces the explicit finite state machine:
    DRAFT -> SCRIPT_APPROVED -> PLAN_VALIDATED -> ASSETS_GENERATING
    -> ASSETS_VALIDATED -> TIMELINE_READY -> RENDERING -> MASTER_VALIDATING
    -> RELEASE_APPROVED

Supports side states: FAILED, BLOCKED, REVIEW_REQUIRED, RETRY_PENDING, CANCELLED.
Disallows arbitrary state jumps, logs every transition with artifact references
and validation results, persists checkpoints atomically, and ensures retries
never duplicate or overwrite approved assets.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from enum import Enum
import json
import os
from pathlib import Path
import tempfile
from typing import Any, Mapping
import uuid

from .artifact_registry import ArtifactRecord, ArtifactRegistry
from .edl_engine import EditDecisionList, ShotMediaTimingInput, build_edl_from_contract
from .hollywood_pipeline import (
    HOLLYWOOD_STAGE_SEQUENCE,
    HollywoodStage,
    StageOrderViolationError,
    verify_hollywood_stage_chain,
)
from .postprod import assemble_from_edl
from .production_contract import (
    ProductionContract,
    compute_screenplay_hash,
    render_validation_report,
    validate_contract,
    verify_screenplay_integrity,
)
from .provider_adapters import MediaProviderAdapter, ProviderGenerationRequest, ProviderGenerationResult
from .qa_engine import CentralQAEngine
from .release_manager import ReleaseDecision, ReleaseManager

__all__ = [
    "ProductionState",
    "ALLOWED_PRODUCTION_TRANSITIONS",
    "IllegalStateTransitionError",
    "OrchestratorError",
    "TransitionEvent",
    "ProductionCheckpoint",
    "ProductionOrchestrator",
    "run_wave5_cinema_preflight_and_master_plan",
    "HollywoodStage",
    "HOLLYWOOD_STAGE_SEQUENCE",
    "StageOrderViolationError",
    "verify_hollywood_stage_chain",
]


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class ProductionState(str, Enum):
    DRAFT = "DRAFT"
    SCRIPT_APPROVED = "SCRIPT_APPROVED"
    PLAN_VALIDATED = "PLAN_VALIDATED"
    ASSETS_GENERATING = "ASSETS_GENERATING"
    ASSETS_VALIDATED = "ASSETS_VALIDATED"
    TIMELINE_READY = "TIMELINE_READY"
    RENDERING = "RENDERING"
    MASTER_VALIDATING = "MASTER_VALIDATING"
    RELEASE_APPROVED = "RELEASE_APPROVED"
    # Failure / recovery / review states
    FAILED = "FAILED"
    BLOCKED = "BLOCKED"
    REVIEW_REQUIRED = "REVIEW_REQUIRED"
    RETRY_PENDING = "RETRY_PENDING"
    CANCELLED = "CANCELLED"


ALLOWED_PRODUCTION_TRANSITIONS: dict[ProductionState, frozenset[ProductionState]] = {
    ProductionState.DRAFT: frozenset(
        {
            ProductionState.SCRIPT_APPROVED,
            ProductionState.BLOCKED,
            ProductionState.REVIEW_REQUIRED,
            ProductionState.FAILED,
            ProductionState.CANCELLED,
        }
    ),
    ProductionState.SCRIPT_APPROVED: frozenset(
        {
            ProductionState.PLAN_VALIDATED,
            ProductionState.BLOCKED,
            ProductionState.REVIEW_REQUIRED,
            ProductionState.FAILED,
            ProductionState.CANCELLED,
        }
    ),
    ProductionState.PLAN_VALIDATED: frozenset(
        {
            ProductionState.ASSETS_GENERATING,
            ProductionState.BLOCKED,
            ProductionState.REVIEW_REQUIRED,
            ProductionState.FAILED,
            ProductionState.CANCELLED,
        }
    ),
    ProductionState.ASSETS_GENERATING: frozenset(
        {
            ProductionState.ASSETS_VALIDATED,
            ProductionState.RETRY_PENDING,
            ProductionState.BLOCKED,
            ProductionState.REVIEW_REQUIRED,
            ProductionState.FAILED,
            ProductionState.CANCELLED,
        }
    ),
    ProductionState.ASSETS_VALIDATED: frozenset(
        {
            ProductionState.TIMELINE_READY,
            ProductionState.ASSETS_GENERATING,  # targeted single-shot regen
            ProductionState.BLOCKED,
            ProductionState.REVIEW_REQUIRED,
            ProductionState.FAILED,
            ProductionState.CANCELLED,
        }
    ),
    ProductionState.TIMELINE_READY: frozenset(
        {
            ProductionState.RENDERING,
            ProductionState.BLOCKED,
            ProductionState.REVIEW_REQUIRED,
            ProductionState.FAILED,
            ProductionState.CANCELLED,
        }
    ),
    ProductionState.RENDERING: frozenset(
        {
            ProductionState.MASTER_VALIDATING,
            ProductionState.RETRY_PENDING,
            ProductionState.BLOCKED,
            ProductionState.FAILED,
            ProductionState.CANCELLED,
        }
    ),
    ProductionState.MASTER_VALIDATING: frozenset(
        {
            ProductionState.RELEASE_APPROVED,
            ProductionState.BLOCKED,
            ProductionState.REVIEW_REQUIRED,
            ProductionState.FAILED,
            ProductionState.CANCELLED,
        }
    ),
    ProductionState.RELEASE_APPROVED: frozenset(
        {
            ProductionState.CANCELLED,
        }
    ),
    ProductionState.RETRY_PENDING: frozenset(
        {
            ProductionState.ASSETS_GENERATING,
            ProductionState.RENDERING,
            ProductionState.FAILED,
            ProductionState.BLOCKED,
            ProductionState.CANCELLED,
        }
    ),
    ProductionState.REVIEW_REQUIRED: frozenset(
        {
            ProductionState.SCRIPT_APPROVED,
            ProductionState.PLAN_VALIDATED,
            ProductionState.ASSETS_GENERATING,
            ProductionState.ASSETS_VALIDATED,
            ProductionState.TIMELINE_READY,
            ProductionState.MASTER_VALIDATING,
            ProductionState.BLOCKED,
            ProductionState.FAILED,
            ProductionState.CANCELLED,
        }
    ),
    ProductionState.BLOCKED: frozenset(
        {
            ProductionState.DRAFT,
            ProductionState.SCRIPT_APPROVED,
            ProductionState.PLAN_VALIDATED,
            ProductionState.ASSETS_GENERATING,
            ProductionState.TIMELINE_READY,
            ProductionState.RENDERING,
            ProductionState.MASTER_VALIDATING,
            ProductionState.RETRY_PENDING,
            ProductionState.CANCELLED,
        }
    ),
    ProductionState.FAILED: frozenset(
        {
            ProductionState.RETRY_PENDING,
            ProductionState.SCRIPT_APPROVED,
            ProductionState.PLAN_VALIDATED,
            ProductionState.ASSETS_GENERATING,
            ProductionState.TIMELINE_READY,
            ProductionState.RENDERING,
            ProductionState.MASTER_VALIDATING,
            ProductionState.CANCELLED,
        }
    ),
    ProductionState.CANCELLED: frozenset(),
}


class OrchestratorError(RuntimeError):
    """Base error for ProductionOrchestrator."""


class IllegalStateTransitionError(OrchestratorError):
    """Raised when attempting an illegal state jump in the production state machine."""


@dataclass
class TransitionEvent:
    production_id: str
    previous_state: str
    new_state: str
    event_timestamp: str
    triggering_component: str
    artifact_references: list[str] = field(default_factory=list)
    validation_result: dict[str, Any] = field(default_factory=dict)
    reason_for_failure: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ProductionCheckpoint:
    production_id: str
    state: str
    last_good_stage: str = "DRAFT"
    contract_path: str = ""
    edl_path: str = ""
    master_path: str = ""
    srt_path: str = ""
    approved_shot_artifacts: dict[str, str] = field(default_factory=dict)
    retry_counts: dict[str, int] = field(default_factory=dict)
    latest_qa_report: dict[str, Any] = field(default_factory=dict)
    latest_release_decision: dict[str, Any] = field(default_factory=dict)
    transitions: list[dict[str, Any]] = field(default_factory=list)
    updated_at: str = field(default_factory=_utc_now)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> ProductionCheckpoint:
        return cls(**d)


class ProductionOrchestrator:
    """Stateful, checkpoint-persisted orchestrator governing a single production workspace."""

    def __init__(
        self,
        workspace_dir: Path | str,
        *,
        qa_engine: CentralQAEngine | None = None,
        release_manager: ReleaseManager | None = None,
    ) -> None:
        self.workspace_dir = Path(workspace_dir)
        self.workspace_dir.mkdir(parents=True, exist_ok=True)
        self.checkpoint_path = self.workspace_dir / "production_checkpoint.json"
        self.registry = ArtifactRegistry(self.workspace_dir / "artifact_registry.json")
        self.qa_engine = qa_engine or CentralQAEngine()
        self.release_manager = release_manager or ReleaseManager(qa_engine=self.qa_engine)
        self._checkpoint: ProductionCheckpoint | None = self._load_checkpoint()

    def _load_checkpoint(self) -> ProductionCheckpoint | None:
        if not self.checkpoint_path.is_file():
            return None
        try:
            return ProductionCheckpoint.from_dict(json.loads(self.checkpoint_path.read_text(encoding="utf-8")))
        except Exception:
            return None

    def _save_checkpoint(self) -> None:
        if self._checkpoint is None:
            return
        self._checkpoint.updated_at = _utc_now()
        data = (json.dumps(self._checkpoint.to_dict(), indent=2, ensure_ascii=False) + "\n").encode("utf-8")
        fd, tmp_name = tempfile.mkstemp(dir=str(self.workspace_dir), prefix=".ckpt.", suffix=".tmp")
        tmp_path = Path(tmp_name)
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(data)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp_path, self.checkpoint_path)
        except Exception:
            tmp_path.unlink(missing_ok=True)
            raise

    @property
    def checkpoint(self) -> ProductionCheckpoint:
        if self._checkpoint is None:
            raise OrchestratorError("Production has not been initialized. Call initialize_production() first.")
        return self._checkpoint

    @property
    def state(self) -> ProductionState:
        return ProductionState(self.checkpoint.state)

    def transition(
        self,
        new_state: ProductionState,
        *,
        triggering_component: str,
        artifact_references: list[str] | None = None,
        validation_result: dict[str, Any] | None = None,
        reason_for_failure: str = "",
    ) -> TransitionEvent:
        """Strictly validate and persist one finite-state transition."""
        prev = self.state
        allowed = ALLOWED_PRODUCTION_TRANSITIONS.get(prev, frozenset())
        if new_state not in allowed:
            raise IllegalStateTransitionError(
                f"Illegal state transition {prev.value} -> {new_state.value} "
                f"(allowed from {prev.value}: {sorted(s.value for s in allowed)})."
            )

        ev = TransitionEvent(
            production_id=self.checkpoint.production_id,
            previous_state=prev.value,
            new_state=new_state.value,
            event_timestamp=_utc_now(),
            triggering_component=triggering_component,
            artifact_references=list(artifact_references or []),
            validation_result=dict(validation_result or {}),
            reason_for_failure=reason_for_failure,
        )
        self.checkpoint.state = new_state.value
        if new_state in (
            ProductionState.DRAFT,
            ProductionState.SCRIPT_APPROVED,
            ProductionState.PLAN_VALIDATED,
            ProductionState.ASSETS_VALIDATED,
            ProductionState.TIMELINE_READY,
            ProductionState.MASTER_VALIDATING,
            ProductionState.RELEASE_APPROVED,
        ):
            self.checkpoint.last_good_stage = new_state.value
        self.checkpoint.transitions.append(ev.to_dict())
        self._save_checkpoint()
        self._notify_studio_floor(new_state, triggering_component)
        return ev

    def _notify_studio_floor(self, new_state: ProductionState, component: str) -> None:
        """Auto-wake matching Studio Floor employees when running inside active OUTPUT_DIR."""
        try:
            from . import config as cfg
            from .studio_floor import report_employee_status

            ws_resolved = self.workspace_dir.resolve()
            out_resolved = Path(cfg.OUTPUT_DIR).resolve()
            if not ws_resolved.is_relative_to(out_resolved) or ws_resolved == out_resolved:
                return
            slug = ws_resolved.relative_to(out_resolved).parts[0]
            state_actions: dict[ProductionState, list[tuple[str, str]]] = {
                ProductionState.SCRIPT_APPROVED: [
                    ("screenwriter", "done"),
                    ("director-dp", "working"),
                    ("art-designer", "working"),
                    ("sound-architect", "working"),
                ],
                ProductionState.PLAN_VALIDATED: [
                    ("director-dp", "done"),
                    ("art-designer", "done"),
                    ("sound-architect", "done"),
                    ("visual-qa", "working"),
                ],
                ProductionState.ASSETS_GENERATING: [
                    ("set-producer", "working"),
                    ("gen-operator", "working"),
                ],
                ProductionState.ASSETS_VALIDATED: [
                    ("set-producer", "done"),
                    ("gen-operator", "done"),
                    ("audio-engineer", "working"),
                    ("film-editor", "working"),
                ],
                ProductionState.TIMELINE_READY: [
                    ("audio-engineer", "done"),
                    ("film-editor", "done"),
                    ("di-colorist", "working"),
                ],
                ProductionState.RENDERING: [("di-colorist", "working")],
                ProductionState.MASTER_VALIDATING: [
                    ("di-colorist", "done"),
                    ("visual-qa", "working"),
                    ("audio-blackbox-qa", "working"),
                ],
                ProductionState.RELEASE_APPROVED: [
                    ("visual-qa", "done"),
                    ("audio-blackbox-qa", "done"),
                ],
                ProductionState.BLOCKED: [
                    ("visual-qa", "blocked"),
                    ("audio-blackbox-qa", "blocked"),
                ],
                ProductionState.FAILED: [
                    ("visual-qa", "blocked"),
                    ("audio-blackbox-qa", "blocked"),
                ],
            }
            for emp_id, emp_state in state_actions.get(new_state, []):
                report_employee_status(
                    emp_id,
                    emp_state,
                    task=f"FSM -> {new_state.value} ({component})",
                    project_id=slug,
                    source="orchestrator_fsm",
                )
        except Exception:
            pass

    def initialize_production(self, contract: ProductionContract) -> ProductionCheckpoint:
        """Create initial DRAFT checkpoint and persist production contract."""
        contract_file = self.workspace_dir / "production_contract.json"
        contract.save(contract_file)
        self._checkpoint = ProductionCheckpoint(
            production_id=contract.production_id,
            state=ProductionState.DRAFT.value,
            last_good_stage=ProductionState.DRAFT.value,
            contract_path=str(contract_file),
        )
        self._save_checkpoint()
        return self._checkpoint

    def load_contract(self) -> ProductionContract:
        return ProductionContract.load(self.checkpoint.contract_path)

    def approve_script(self, contract: ProductionContract, *, actor: str = "director") -> ProductionContract:
        """Lock screenplay SHA-256 hash and transition DRAFT -> SCRIPT_APPROVED."""
        contract.screenplay_hash = compute_screenplay_hash(contract.approved_dialogue_manifest)
        contract.approval_status = "SCRIPT_APPROVED"
        contract.save(self.checkpoint.contract_path)
        self.transition(
            ProductionState.SCRIPT_APPROVED,
            triggering_component=f"approve_script:{actor}",
            artifact_references=[self.checkpoint.contract_path],
            validation_result={"screenplay_hash": contract.screenplay_hash},
        )
        return contract

    def validate_plan(
        self,
        contract: ProductionContract,
        *,
        require_existing_ref_files: bool = False,
        cinematography_plan: Any = None,
        enable_wave5_cinema_pipeline: bool = True,
        strict_wave5: bool = False,
    ) -> dict[str, Any]:
        """Run Pre-Generation Gates (QA_01, QA_02, QA_03) and write human-readable report."""
        g1 = self.qa_engine.gate_01_screenplay_feasibility(contract)
        g2 = self.qa_engine.gate_02_plan_math_consistency(contract)
        g3 = self.qa_engine.gate_03_registry_integrity(
            contract, require_existing_ref_files=require_existing_ref_files
        )

        val_rep = validate_contract(contract, strict_dramaturgy=strict_wave5)
        md_report = render_validation_report(val_rep)
        report_path = self.workspace_dir / "pre_generation_validation_report.md"
        report_path.write_text(md_report, encoding="utf-8")

        gates = {g.gate_id: g.to_dict() for g in (g1, g2, g3)}
        wave5_preflight: dict[str, Any] | None = None
        if enable_wave5_cinema_pipeline:
            w5_raw = run_wave5_cinema_preflight_and_master_plan(
                contract,
                cinematography_plan=cinematography_plan,
                strict=strict_wave5,
            )
            wave5_preflight = {k: v for k, v in w5_raw.items() if k != "edl"}
        self.checkpoint.latest_qa_report = {
            "plan_gates": gates,
            **(
                {"wave5_preflight": wave5_preflight}
                if wave5_preflight is not None
                else {}
            ),
        }

        if any(g.status == "FAIL" for g in (g1, g2, g3)) or (
            strict_wave5 and wave5_preflight is not None and wave5_preflight.get("status") == "FAIL"
        ):
            reasons = [f"{g.gate_id}: {g.summary}" for g in (g1, g2, g3) if g.status == "FAIL"]
            if strict_wave5 and wave5_preflight is not None and wave5_preflight.get("status") == "FAIL":
                reasons.append(f"WAVE5_PREFLIGHT: {', '.join(wave5_preflight.get('issue_codes') or [])}")
            self.transition(
                ProductionState.BLOCKED,
                triggering_component="validate_plan",
                artifact_references=[str(report_path)],
                validation_result=gates,
                reason_for_failure="; ".join(reasons),
            )
            return {
                "ok": False,
                "state": self.state.value,
                "gates": gates,
                "wave5_preflight": wave5_preflight,
                "report_path": str(report_path),
            }

        if any(g.status == "REVIEW_REQUIRED" for g in (g1, g2, g3)):
            reasons = [f"{g.gate_id}: {g.summary}" for g in (g1, g2, g3) if g.status == "REVIEW_REQUIRED"]
            self.transition(
                ProductionState.REVIEW_REQUIRED,
                triggering_component="validate_plan",
                artifact_references=[str(report_path)],
                validation_result=gates,
                reason_for_failure="; ".join(reasons),
            )
            return {
                "ok": False,
                "state": self.state.value,
                "gates": gates,
                "wave5_preflight": wave5_preflight,
                "report_path": str(report_path),
            }

        contract.approval_status = "PLAN_VALIDATED"
        contract.save(self.checkpoint.contract_path)
        self.transition(
            ProductionState.PLAN_VALIDATED,
            triggering_component="validate_plan",
            artifact_references=[str(report_path), self.checkpoint.contract_path],
            validation_result=gates,
        )
        return {
            "ok": True,
            "state": self.state.value,
            "gates": gates,
            "wave5_preflight": wave5_preflight,
            "report_path": str(report_path),
        }

    def generate_assets(
        self,
        contract: ProductionContract,
        adapter: MediaProviderAdapter,
        *,
        max_retries: int = 2,
        require_audio: bool = True,
        shot_ids_subset: list[str] | None = None,
    ) -> dict[str, Any]:
        """Generate missing/unapproved shot clips idempotently with bounded retries & resume support."""
        if self.state in (ProductionState.FAILED, ProductionState.RETRY_PENDING):
            if self.state == ProductionState.FAILED:
                self.transition(ProductionState.RETRY_PENDING, triggering_component="generate_assets:resume")
            self.transition(ProductionState.ASSETS_GENERATING, triggering_component="generate_assets:retry")
        elif self.state != ProductionState.ASSETS_GENERATING:
            self.transition(ProductionState.ASSETS_GENERATING, triggering_component="generate_assets")

        clips_dir = self.workspace_dir / "clips"
        clips_dir.mkdir(parents=True, exist_ok=True)
        target_shots = [
            sh for sh in contract.shots if shot_ids_subset is None or sh.shot_id in set(shot_ids_subset)
        ]

        results: dict[str, ProviderGenerationResult] = {}
        failed_shots: list[str] = []

        for sh in target_shots:
            # Skip already-approved shots on resume!
            approved = self.registry.get_approved_for_shot(contract.production_id, sh.shot_id, "video_clip")
            if approved is not None:
                self.checkpoint.approved_shot_artifacts[sh.shot_id] = approved.artifact_id
                continue

            req = ProviderGenerationRequest(
                request_id=f"req_{sh.shot_id}_{uuid.uuid4().hex[:8]}",
                production_id=contract.production_id,
                shot_id=sh.shot_id,
                prompt_text=sh.action or f"Shot {sh.shot_num}",
                expected_duration_frames=sh.planned_duration_frames,
                fps_num=contract.fps_num,
                fps_den=contract.fps_den,
                width=contract.resolution.width,
                height=contract.resolution.height,
                aspect_ratio=contract.resolution.aspect_ratio,
                output_dir=str(clips_dir),
            )
            gen_res, rec = adapter.generate_and_register(
                req,
                self.registry,
                max_retries=max_retries,
                require_audio=require_audio,
            )
            results[sh.shot_id] = gen_res
            self.checkpoint.retry_counts[sh.shot_id] = self.checkpoint.retry_counts.get(sh.shot_id, 0) + gen_res.retry_count
            self._save_checkpoint()

            if gen_res.generation_status != "SUCCEEDED" or rec is None or rec.validation_status != "VERIFIED":
                failed_shots.append(sh.shot_id)

        if failed_shots:
            self.transition(
                ProductionState.FAILED,
                triggering_component="generate_assets",
                validation_result={"failed_shots": failed_shots},
                reason_for_failure=f"Asset generation failed for shots: {failed_shots}",
            )
            return {
                "ok": False,
                "state": self.state.value,
                "failed_shots": failed_shots,
                "results": {k: v.to_dict() for k, v in results.items()},
            }

        return {
            "ok": True,
            "state": self.state.value,
            "failed_shots": [],
            "results": {k: v.to_dict() for k, v in results.items()},
        }

    def validate_and_promote_assets(
        self,
        contract: ProductionContract,
        *,
        asr_by_shot: dict[str, dict[str, Any]] | None = None,
        visual_scores: dict[str, float] | None = None,
    ) -> dict[str, Any]:
        """Run QA_04, QA_05, QA_06 and promote VERIFIED shot artifacts to APPROVED only if gates pass."""
        g4 = self.qa_engine.gate_04_source_media_integrity(contract, self.registry)
        g5 = self.qa_engine.gate_05_dialogue_coverage(contract, asr_by_shot)
        g6 = self.qa_engine.gate_06_visual_continuity(contract, visual_scores)

        gates = {g.gate_id: g.to_dict() for g in (g4, g5, g6)}
        self.checkpoint.latest_qa_report["asset_gates"] = gates

        if g4.status == "FAIL" or g5.status == "FAIL":
            reasons = [f"{g.gate_id}: {g.summary}" for g in (g4, g5) if g.status == "FAIL"]
            self.transition(
                ProductionState.FAILED,
                triggering_component="validate_and_promote_assets",
                validation_result=gates,
                reason_for_failure="; ".join(reasons),
            )
            return {"ok": False, "state": self.state.value, "gates": gates}

        if g5.status in ("REVIEW_REQUIRED", "UNKNOWN"):
            target_st = ProductionState.REVIEW_REQUIRED if g5.status == "REVIEW_REQUIRED" else ProductionState.BLOCKED
            self.transition(
                target_st,
                triggering_component="validate_and_promote_assets",
                validation_result=gates,
                reason_for_failure=g5.summary,
            )
            return {"ok": False, "state": self.state.value, "gates": gates}

        # Promote verified clips to APPROVED (idempotent — skips already approved)
        promoted_ids: list[str] = []
        for sh in contract.shots:
            existing = self.registry.get_approved_for_shot(contract.production_id, sh.shot_id, "video_clip")
            if existing is not None:
                self.checkpoint.approved_shot_artifacts[sh.shot_id] = existing.artifact_id
                promoted_ids.append(existing.artifact_id)
                continue
            verified = self.registry.list_artifacts(
                production_id=contract.production_id,
                shot_id=sh.shot_id,
                artifact_type="video_clip",
                validation_status="VERIFIED",
            )
            if not verified:
                raise OrchestratorError(f"Expected verified clip for {sh.shot_id} after QA_04 passed.")
            promoted = self.registry.promote_artifact(verified[-1].artifact_id)
            self.checkpoint.approved_shot_artifacts[sh.shot_id] = promoted.artifact_id
            promoted_ids.append(promoted.artifact_id)

        self.transition(
            ProductionState.ASSETS_VALIDATED,
            triggering_component="validate_and_promote_assets",
            artifact_references=promoted_ids,
            validation_result=gates,
        )
        return {"ok": True, "state": self.state.value, "gates": gates, "approved_artifacts": promoted_ids}

    def build_timeline(
        self,
        contract: ProductionContract,
        *,
        timing_inputs: dict[str, ShotMediaTimingInput] | None = None,
        music_path: str = "",
        enable_wave5_cinema_pipeline: bool = True,
        foley_out_dir: Path | str | None = None,
    ) -> tuple[EditDecisionList, dict[str, Any]]:
        """Compile signed EDL from APPROVED shot artifacts and run QA_08 feasibility gate."""
        if timing_inputs is None:
            timing_inputs = {}
            for sh in contract.shots:
                rec = self.registry.get_approved_for_shot(contract.production_id, sh.shot_id, "video_clip")
                if rec is not None:
                    timing_inputs[sh.shot_id] = ShotMediaTimingInput(shot_id=sh.shot_id, asset=rec)

        edl = build_edl_from_contract(contract, timing_inputs, music_path=music_path)
        wave5_timeline: dict[str, Any] | None = None
        if enable_wave5_cinema_pipeline:
            bgm_cand = music_path if (music_path and Path(music_path).is_file()) else None
            w5_res = run_wave5_cinema_preflight_and_master_plan(
                contract,
                edl=edl,
                bgm_wav=bgm_cand,
                foley_out_dir=foley_out_dir,
            )
            edl = w5_res["edl"]
            wave5_timeline = {k: v for k, v in w5_res.items() if k != "edl"}

        edl_file = self.workspace_dir / "approved_timeline.edl.json"
        edl.save(edl_file)
        self.checkpoint.edl_path = str(edl_file)

        g8 = self.qa_engine.gate_08_timeline_feasibility(contract, edl)
        self.checkpoint.latest_qa_report["timeline_gate"] = g8.to_dict()
        if wave5_timeline is not None:
            self.checkpoint.latest_qa_report["wave5_timeline"] = wave5_timeline

        if g8.status == "FAIL":
            self.transition(
                ProductionState.FAILED,
                triggering_component="build_timeline",
                artifact_references=[str(edl_file)],
                validation_result=g8.to_dict(),
                reason_for_failure=g8.summary,
            )
            return edl, {"ok": False, "state": self.state.value, "gate": g8.to_dict()}

        if g8.status == "REVIEW_REQUIRED":
            self.transition(
                ProductionState.REVIEW_REQUIRED,
                triggering_component="build_timeline",
                artifact_references=[str(edl_file)],
                validation_result=g8.to_dict(),
                reason_for_failure=g8.summary,
            )
            return edl, {"ok": False, "state": self.state.value, "gate": g8.to_dict()}

        self.transition(
            ProductionState.TIMELINE_READY,
            triggering_component="build_timeline",
            artifact_references=[str(edl_file)],
            validation_result=g8.to_dict(),
        )
        return edl, {"ok": True, "state": self.state.value, "gate": g8.to_dict()}

    def render_master(
        self,
        contract: ProductionContract,
        edl: EditDecisionList,
        *,
        bgm_mood: str = "dramatic",
    ) -> dict[str, Any]:
        """Render master video strictly from signed EDL and transition TIMELINE_READY -> RENDERING -> MASTER_VALIDATING."""
        self.transition(
            ProductionState.RENDERING,
            triggering_component="render_master",
            artifact_references=[self.checkpoint.edl_path],
        )

        out_dir = self.workspace_dir / "master"
        out_dir.mkdir(parents=True, exist_ok=True)
        master_mp4 = out_dir / f"{contract.production_id}_MASTER.mp4"
        master_srt = out_dir / f"{contract.production_id}_MASTER.srt"
        manifest_json = out_dir / f"{contract.production_id}_RENDER_MANIFEST.json"

        try:
            render_res = assemble_from_edl(
                edl,
                contract,
                master_mp4,
                srt_path=master_srt,
                bgm_mood=bgm_mood,
                work_dir=self.workspace_dir / "_render_work",
                manifest_out_path=manifest_json,
            )
        except Exception as exc:
            self.transition(
                ProductionState.FAILED,
                triggering_component="render_master",
                reason_for_failure=f"Render error: {exc}",
            )
            raise

        self.checkpoint.master_path = str(master_mp4)
        self.checkpoint.srt_path = str(master_srt)
        master_rec = self.registry.ingest_and_verify_media(
            production_id=contract.production_id,
            artifact_type="master_video",
            local_path=master_mp4,
            source_asset_ids=list(self.checkpoint.approved_shot_artifacts.values()),
            generator_provider="local_ffmpeg_edl",
            model_id="ffmpeg_edl_v4",
            expected_duration_frames=contract.target_duration_frames,
            fps_num=contract.fps_num,
            fps_den=contract.fps_den,
            require_audio=True,
            require_video=True,
        )

        self.transition(
            ProductionState.MASTER_VALIDATING,
            triggering_component="render_master",
            artifact_references=[master_rec.artifact_id, str(master_mp4), str(master_srt)],
            validation_result={"master_sha256": render_res["master_sha256"], "soundtrack_mixed": render_res["soundtrack_mixed"]},
        )
        return render_res

    def evaluate_and_release(
        self,
        contract: ProductionContract,
        edl: EditDecisionList | None,
        *,
        master_path: Path | str | None = None,
        srt_path: Path | str | None = None,
        asr_by_shot: dict[str, dict[str, Any]] | None = None,
        visual_scores: dict[str, float] | None = None,
        soundtrack_present: bool | None = None,
        cloud_subagent_report: dict[str, Any] | None = None,
    ) -> ReleaseDecision:
        """Invoke independent ReleaseManager; only transitions to RELEASE_APPROVED if ALL critical gates pass."""
        if self.state != ProductionState.MASTER_VALIDATING:
            raise IllegalStateTransitionError(
                f"Release evaluation requires state MASTER_VALIDATING, current state is {self.state.value}."
            )

        m_path = master_path or self.checkpoint.master_path
        s_path = srt_path or self.checkpoint.srt_path

        decision = self.release_manager.evaluate_release(
            contract=contract,
            registry=self.registry,
            edl=edl,
            master_path=m_path,
            srt_path=s_path,
            asr_by_shot=asr_by_shot,
            visual_scores=visual_scores,
            soundtrack_present=soundtrack_present,
            cloud_subagent_report=cloud_subagent_report,
        )

        self.checkpoint.latest_qa_report["final_suite"] = decision.qa_report.to_dict()
        self.checkpoint.latest_release_decision = decision.to_dict()

        target_state = ProductionState(decision.release_status)
        self.transition(
            target_state,
            triggering_component="ReleaseManager",
            artifact_references=[str(m_path)] if m_path else [],
            validation_result={"approved": decision.approved, "blocking_reasons": decision.blocking_reasons},
            reason_for_failure="; ".join(decision.blocking_reasons) if not decision.approved else "",
        )
        return decision

    def verify_hollywood_stage_chain(
        self,
        audit_dir: Path | str | None = None,
        *,
        up_to_stage: HollywoodStage | int | str | None = None,
    ) -> dict[str, Any]:
        """Verify sequential Stage 0->4 Hollywood audit receipt chain inside workspace or audit_dir."""
        target_dir = Path(audit_dir) if audit_dir is not None else (self.workspace_dir / "07_hollywood_audit")
        return verify_hollywood_stage_chain(target_dir, up_to_stage=up_to_stage)

    def run_wave5_cinema_preflight_and_master_plan(
        self,
        contract: ProductionContract,
        cinematography_plan: Any = None,
        edl: EditDecisionList | None = None,
        bgm_wav: Path | str | None = None,
        *,
        foley_out_dir: Path | str | None = None,
        strict: bool = False,
    ) -> dict[str, Any]:
        """Execute and persist Wave 5 & 5.5 cinema preflight and master planning on this orchestrator."""
        res = run_wave5_cinema_preflight_and_master_plan(
            contract,
            cinematography_plan=cinematography_plan,
            edl=edl,
            bgm_wav=bgm_wav,
            foley_out_dir=foley_out_dir,
            strict=strict,
        )
        if self._checkpoint is not None:
            self._checkpoint.latest_qa_report["wave5_cinema_pipeline"] = {
                k: v for k, v in res.items() if k != "edl"
            }
            self._save_checkpoint()
        return res


def run_wave5_cinema_preflight_and_master_plan(
    contract: ProductionContract,
    cinematography_plan: Any = None,
    edl: EditDecisionList | None = None,
    bgm_wav: Path | str | None = None,
    *,
    foley_out_dir: Path | str | None = None,
    strict: bool = False,
) -> dict[str, Any]:
    """Wave 5 & 5.5 Canonical End-to-End Cinema Artistry & Audio/Editorial Wiring Entry Point.

    Executes and aggregates in one canonical entry point:
      1. `audit_dramaturgy_and_subtext(contract, strict=strict)`
      2. `audit_cinematography_variety(cinematography_plan, strict=strict)` (when provided)
      3. `apply_cinematic_rhythm_and_jl_cuts(edl, contract)` (when provided)
      4. `build_thematic_score_blueprint(contract, edl)` + `audit_bgm_loop_fatigue(bgm_wav, strict=strict)` (when provided)
      5. `build_living_foley_tracks_from_edl(edl, contract, foley_out_dir)` (when `edl` & `foley_out_dir` provided)
    """
    from .cinematography import audit_cinematography_variety
    from .dialogue_timing import audit_dramaturgy_and_subtext
    from .edl_engine import apply_cinematic_rhythm_and_jl_cuts
    from .hollywood_audio import (
        audit_bgm_loop_fatigue,
        build_living_foley_tracks_from_edl,
        build_thematic_score_blueprint,
    )

    dram_rep = audit_dramaturgy_and_subtext(contract, strict=strict)
    dram_dict = dram_rep.to_dict()

    cinema_var_rep: dict[str, Any] | None = None
    if cinematography_plan is not None:
        raw_plan = cinematography_plan
        if isinstance(cinematography_plan, Mapping) and isinstance(cinematography_plan.get("shots"), list):
            raw_plan = cinematography_plan["shots"]
        fps_val = float(contract.fps_num) / float(max(1, contract.fps_den))
        cinema_var_rep = audit_cinematography_variety(raw_plan, fps=fps_val, strict=strict)

    updated_edl = edl
    jl_summary: dict[str, Any] | None = None
    if edl is not None:
        updated_edl = apply_cinematic_rhythm_and_jl_cuts(edl, contract)
        pic_items = list(updated_edl.tracks["picture"].items) if "picture" in updated_edl.tracks else []
        first_meta = dict(pic_items[0].metadata) if pic_items else {}
        jl_summary = {
            "j_cut_count": int(first_meta.get("edl_j_cut_count", 0)),
            "l_cut_count": int(first_meta.get("edl_l_cut_count", 0)),
            "auto_added": dict(first_meta.get("edl_jl_auto_added") or {}),
            "edl_signature": updated_edl.edl_signature,
        }

    score_blueprint = build_thematic_score_blueprint(contract, updated_edl)

    bgm_fatigue_rep: dict[str, Any] | None = None
    if bgm_wav is not None and Path(bgm_wav).is_file():
        bgm_fatigue_rep = audit_bgm_loop_fatigue(bgm_wav, strict=strict)

    foley_tracks: list[dict[str, Any]] = []
    if updated_edl is not None and foley_out_dir is not None:
        foley_tracks = build_living_foley_tracks_from_edl(updated_edl, contract, foley_out_dir)

    issue_codes: list[str] = list(dram_rep.issue_codes)
    warnings: list[str] = list(dram_rep.warnings)
    if cinema_var_rep is not None:
        for c in cinema_var_rep.get("issue_codes") or []:
            if c not in issue_codes:
                issue_codes.append(c)
        warnings.extend(cinema_var_rep.get("warnings") or [])
    if bgm_fatigue_rep is not None:
        for c in bgm_fatigue_rep.get("issue_codes") or []:
            if c not in issue_codes:
                issue_codes.append(c)
        warnings.extend(bgm_fatigue_rep.get("warnings") or [])

    sub_statuses = [dram_rep.status]
    if cinema_var_rep is not None:
        sub_statuses.append(str(cinema_var_rep.get("status") or "PASS"))
    if bgm_fatigue_rep is not None:
        sub_statuses.append(str(bgm_fatigue_rep.get("status") or "PASS"))

    if "FAIL" in sub_statuses:
        status = "FAIL"
    elif "REVIEW_REQUIRED" in sub_statuses or issue_codes:
        status = "FAIL" if strict else "REVIEW_REQUIRED"
    else:
        status = "PASS"

    return {
        "ok": status == "PASS",
        "status": status,
        "strict": strict,
        "issue_codes": issue_codes,
        "warnings": warnings,
        "dramaturgy_report": dram_dict,
        "cinematography_variety_report": cinema_var_rep,
        "edl": updated_edl,
        "jl_cuts_summary": jl_summary,
        "thematic_score_blueprint": score_blueprint,
        "recommended_silence_pockets": list(score_blueprint.get("recommended_silence_pockets") or []),
        "bgm_fatigue_report": bgm_fatigue_rep,
        "living_foley_tracks": foley_tracks,
        "foley_count": len(foley_tracks),
    }
