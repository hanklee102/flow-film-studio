"""Canonical V3 10-stage state machine, legacy mapping, and pipeline mode configs."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

from .config import V3_PIPELINE_MODES, V3_STAGES, V3_STATUSES

__all__ = [
    "V3_STAGES",
    "V3_STATUSES",
    "V3_PIPELINE_MODES",
    "LEGACY_STEPS",
    "STAGE_ORDER",
    "STAGE_SPECS",
    "ALLOWED_TRANSITIONS",
    "PIPELINE_MODE_CONFIGS",
    "StageSpec",
    "PipelineModeConfig",
    "InvalidStageError",
    "InvalidTransitionError",
    "normalize_stage_name",
    "normalize_status",
    "can_transition",
    "validate_transition",
    "is_technically_complete",
    "is_artistically_approved",
    "evaluate_stage_outcome",
    "stage_to_legacy_step",
    "legacy_step_to_stages",
    "legacy_status_to_v3",
    "v3_status_to_legacy",
    "compute_film_progress_from_stages",
    "get_pipeline_mode_config",
    "build_initial_stage_states",
]

LEGACY_STEPS: tuple[str, ...] = ("script", "refs", "frames", "clips", "render")


class InvalidStageError(ValueError):
    """Raised when an unknown V3 stage name or legacy step is referenced."""


class InvalidTransitionError(ValueError):
    """Raised when a stage state transition violates V3 state machine rules."""


@dataclass(frozen=True)
class StageSpec:
    """Metadata describing one canonical V3 pipeline stage."""

    code: str
    order: int
    title: str
    title_vi: str
    legacy_step: str
    supports_human_approval: bool = True
    requires_hard_gate: bool = True
    description: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


STAGE_SPECS: dict[str, StageSpec] = {
    "stage_01_concept": StageSpec(
        code="stage_01_concept",
        order=1,
        title="Concept & Story Design",
        title_vi="Ý tưởng & Thiết kế câu chuyện",
        legacy_step="script",
        supports_human_approval=True,
        requires_hard_gate=True,
        description="Premise, logline, theme, stakes, B-story, and ending strategy lock.",
    ),
    "stage_02_script": StageSpec(
        code="stage_02_script",
        order=2,
        title="Script Development & Story QC",
        title_vi="Phát triển kịch bản & Kiểm tra logic",
        legacy_step="script",
        supports_human_approval=True,
        requires_hard_gate=True,
        description="Structured treatment, beats, dialogue, character bible, and story QC.",
    ),
    "stage_03_breakdown": StageSpec(
        code="stage_03_breakdown",
        order=3,
        title="Script Breakdown",
        title_vi="Phân rã kịch bản (Act/Scene/Shot)",
        legacy_step="script",
        supports_human_approval=True,
        requires_hard_gate=True,
        description="Film -> Acts -> Sequences -> Scenes -> Shots hierarchy and timing budget.",
    ),
    "stage_04_world_bible": StageSpec(
        code="stage_04_world_bible",
        order=4,
        title="Character & World Bible",
        title_vi="Hồ sơ nhân vật & Thế giới phim",
        legacy_step="refs",
        supports_human_approval=True,
        requires_hard_gate=True,
        description="Identity locks, costume/state tracking, locations, lighting variants, props.",
    ),
    "stage_05_storyboard": StageSpec(
        code="stage_05_storyboard",
        order=5,
        title="Storyboard & Shot Design",
        title_vi="Thiết kế Storyboard & Bố cục Shot",
        legacy_step="frames",
        supports_human_approval=True,
        requires_hard_gate=True,
        description="Per-shot framing, start/end descriptions, composition, and storyboard QC.",
    ),
    "stage_06_refs_frames": StageSpec(
        code="stage_06_refs_frames",
        order=6,
        title="Reference & Frame Generation",
        title_vi="Tạo ảnh tham chiếu & Khung hình đầu",
        legacy_step="frames",
        supports_human_approval=True,
        requires_hard_gate=True,
        description="Versioned reference asset registry and start/end frame synthesis.",
    ),
    "stage_07_video_gen": StageSpec(
        code="stage_07_video_gen",
        order=7,
        title="Video & Dialogue Generation",
        title_vi="Tạo video & Lời thoại",
        legacy_step="clips",
        supports_human_approval=False,
        requires_hard_gate=True,
        description="Idempotent generation jobs, attempt tracking, and verified clip downloads.",
    ),
    "stage_08_multimodal_qc": StageSpec(
        code="stage_08_multimodal_qc",
        order=8,
        title="Multimodal Quality Control",
        title_vi="Kiểm định chất lượng đa phương thức",
        legacy_step="clips",
        supports_human_approval=True,
        requires_hard_gate=True,
        description="Visual continuity, temporal flicker, speech/ASR, and PASS/WARN/FAIL/NEEDS_REVIEW gate.",
    ),
    "stage_09_postprod": StageSpec(
        code="stage_09_postprod",
        order=9,
        title="Professional Post-Production",
        title_vi="Hậu kỳ chuyên nghiệp",
        legacy_step="render",
        supports_human_approval=False,
        requires_hard_gate=True,
        description="Timeline assembly, foley, BGM ducking, configurable LUFS, and subtitles.",
    ),
    "stage_10_final_master": StageSpec(
        code="stage_10_final_master",
        order=10,
        title="Final Master Validation",
        title_vi="Nghiệm thu & Phê duyệt Master",
        legacy_step="render",
        supports_human_approval=True,
        requires_hard_gate=True,
        description="FFprobe, decode, silence/black-frame validation, and final director approval.",
    ),
}

STAGE_ORDER: dict[str, int] = {spec.code: spec.order for spec in STAGE_SPECS.values()}

_LEGACY_STEP_TO_STAGES: dict[str, tuple[str, ...]] = {
    "script": ("stage_01_concept", "stage_02_script", "stage_03_breakdown"),
    "refs": ("stage_04_world_bible",),
    "frames": ("stage_05_storyboard", "stage_06_refs_frames"),
    "clips": ("stage_07_video_gen", "stage_08_multimodal_qc"),
    "render": ("stage_09_postprod", "stage_10_final_master"),
}

_STAGE_TO_LEGACY_STEP: dict[str, str] = {
    spec.code: spec.legacy_step for spec in STAGE_SPECS.values()
}

# Allowed forward/recovery state transitions.
# Note: APPROVED cannot be entered directly from NOT_STARTED, IN_PROGRESS, BLOCKED, or FAILED
# without passing through COMPLETED or NEEDS_REVIEW (unless explicit override on FAILED).
ALLOWED_TRANSITIONS: dict[str, frozenset[str]] = {
    "NOT_STARTED": frozenset({"IN_PROGRESS", "BLOCKED"}),
    "BLOCKED": frozenset({"NOT_STARTED", "IN_PROGRESS", "FAILED"}),
    "IN_PROGRESS": frozenset({"NOT_STARTED", "BLOCKED", "NEEDS_REVIEW", "COMPLETED", "FAILED"}),
    "NEEDS_REVIEW": frozenset({"NOT_STARTED", "BLOCKED", "IN_PROGRESS", "APPROVED", "FAILED"}),
    "COMPLETED": frozenset({"NOT_STARTED", "BLOCKED", "IN_PROGRESS", "NEEDS_REVIEW", "APPROVED", "FAILED"}),
    "APPROVED": frozenset({"NOT_STARTED", "BLOCKED", "IN_PROGRESS", "NEEDS_REVIEW"}),
    "FAILED": frozenset({"NOT_STARTED", "BLOCKED", "IN_PROGRESS", "NEEDS_REVIEW"}),
}

_SYSTEM_ACTORS: frozenset[str] = frozenset({"system", "pipeline", "auto", "worker", "bot"})

_LEGACY_TO_V3_STATUS: dict[str, str] = {
    "idle": "NOT_STARTED",
    "pending": "NOT_STARTED",
    "not_started": "NOT_STARTED",
    "queued": "NOT_STARTED",
    "running": "IN_PROGRESS",
    "in_progress": "IN_PROGRESS",
    "stopped": "BLOCKED",
    "paused": "BLOCKED",
    "blocked": "BLOCKED",
    "waiting_network": "BLOCKED",
    "needs_review": "NEEDS_REVIEW",
    "review": "NEEDS_REVIEW",
    "approved": "APPROVED",
    "completed": "COMPLETED",
    "done": "COMPLETED",
    "error": "FAILED",
    "failed": "FAILED",
}

_V3_TO_LEGACY_STATUS: dict[str, str] = {
    "NOT_STARTED": "idle",
    "IN_PROGRESS": "running",
    "BLOCKED": "stopped",
    "NEEDS_REVIEW": "needs_review",
    "APPROVED": "completed",
    "COMPLETED": "completed",
    "FAILED": "error",
}


def _is_system_actor(actor: str) -> bool:
    return (actor or "").strip().lower() in _SYSTEM_ACTORS


def normalize_stage_name(stage_name: str) -> str:
    """Validate and return canonical V3 stage identifier."""
    clean = str(stage_name or "").strip().lower()
    if clean not in STAGE_SPECS:
        raise InvalidStageError(
            f"Unknown V3 stage '{stage_name}'. Valid stages: {', '.join(V3_STAGES)}"
        )
    return clean


def normalize_status(status: str) -> str:
    """Validate and return canonical uppercase V3 status."""
    clean = str(status or "").strip().upper()
    if clean not in V3_STATUSES:
        raise InvalidTransitionError(
            f"Unknown V3 status '{status}'. Valid statuses: {', '.join(V3_STATUSES)}"
        )
    return clean


def can_transition(
    current_status: str,
    target_status: str,
    *,
    allow_same: bool = False,
    allow_override: bool = False,
    actor: str = "human",
) -> bool:
    """Return True if transitioning from current_status to target_status is permitted.

    Separates technical completion (COMPLETED) from human artistic approval (APPROVED):
    - Automated/system actors cannot assign APPROVED.
    - Direct jumps from NOT_STARTED, IN_PROGRESS, or BLOCKED into APPROVED are disallowed.
    - FAILED -> APPROVED requires allow_override=True and a human actor.
    """
    src = normalize_status(current_status)
    dst = normalize_status(target_status)

    if src == dst:
        return bool(allow_same)

    if dst == "APPROVED" and _is_system_actor(actor):
        return False

    if src == "FAILED" and dst == "APPROVED":
        return bool(allow_override and not _is_system_actor(actor))

    return dst in ALLOWED_TRANSITIONS.get(src, frozenset())


def validate_transition(
    current_status: str,
    target_status: str,
    *,
    allow_same: bool = False,
    allow_override: bool = False,
    actor: str = "human",
    reason: str = "",
    require_override_reason: bool = False,
) -> str:
    """Validate a stage status transition and return normalized target_status or raise."""
    src = normalize_status(current_status)
    dst = normalize_status(target_status)

    if src == dst:
        if allow_same:
            return dst
        raise InvalidTransitionError(f"Redundant transition {src} -> {dst} is not allowed")

    if dst == "APPROVED" and _is_system_actor(actor):
        raise InvalidTransitionError(
            f"Automated actor '{actor}' cannot grant artistic APPROVED status; "
            "use COMPLETED or NEEDS_REVIEW instead"
        )

    if src == "FAILED" and dst == "APPROVED":
        if not allow_override:
            raise InvalidTransitionError(
                "Transition FAILED -> APPROVED requires explicit exception override (allow_override=True)"
            )
        if require_override_reason and not str(reason or "").strip():
            raise InvalidTransitionError(
                "Transition FAILED -> APPROVED with override requires a non-empty reason"
            )
        return dst

    if not can_transition(
        src,
        dst,
        allow_same=allow_same,
        allow_override=allow_override,
        actor=actor,
    ):
        allowed = sorted(ALLOWED_TRANSITIONS.get(src, frozenset()))
        raise InvalidTransitionError(
            f"Invalid stage transition {src} -> {dst} (allowed from {src}: {allowed})"
        )

    return dst


def is_technically_complete(status: str) -> bool:
    """Return True when technical hard gates have passed (COMPLETED or APPROVED)."""
    return normalize_status(status) in {"COMPLETED", "APPROVED"}


def is_artistically_approved(status: str) -> bool:
    """Return True only when human artistic approval (APPROVED) has been granted."""
    return normalize_status(status) == "APPROVED"


def evaluate_stage_outcome(
    *,
    technical_passed: bool,
    requires_human_approval: bool = False,
    has_warnings: bool = False,
) -> str:
    """Determine technical outcome status after automated execution/QC.

    Automated checks never return APPROVED; subjective/artistic approval is always separate.
    """
    if not technical_passed:
        return "FAILED"
    if requires_human_approval or has_warnings:
        return "NEEDS_REVIEW"
    return "COMPLETED"


def stage_to_legacy_step(stage_name: str) -> str:
    """Map a V3 stage identifier to its primary legacy 5-step pipeline name."""
    clean = normalize_stage_name(stage_name)
    return _STAGE_TO_LEGACY_STEP[clean]


def legacy_step_to_stages(step: str) -> tuple[str, ...]:
    """Map a legacy 5-step name ('script'|'refs'|'frames'|'clips'|'render') to V3 stages."""
    clean = str(step or "").strip().lower()
    if clean not in _LEGACY_STEP_TO_STAGES:
        raise InvalidStageError(
            f"Unknown legacy step '{step}'. Valid legacy steps: {', '.join(LEGACY_STEPS)}"
        )
    return _LEGACY_STEP_TO_STAGES[clean]


def legacy_status_to_v3(legacy_status: str) -> str:
    """Map a legacy film/shot status string to its closest canonical V3 status."""
    clean = str(legacy_status or "").strip().lower()
    return _LEGACY_TO_V3_STATUS.get(clean, "NOT_STARTED")


def v3_status_to_legacy(v3_status: str) -> str:
    """Map a canonical V3 status back to a legacy film status string."""
    clean = normalize_status(v3_status)
    return _V3_TO_LEGACY_STATUS[clean]


def compute_film_progress_from_stages(stage_states: list[dict[str, Any]] | dict[str, str]) -> float:
    """Compute 0.0..100.0 completion percentage across the 10 V3 stages."""
    if isinstance(stage_states, dict):
        statuses = {str(k): str(v) for k, v in stage_states.items()}
    else:
        statuses = {
            str(item.get("stage_name", "")): str(item.get("status", "NOT_STARTED"))
            for item in (stage_states or [])
        }
    total = float(len(V3_STAGES))
    score = 0.0
    for st in V3_STAGES:
        val = str(statuses.get(st, "NOT_STARTED")).upper()
        if val in ("COMPLETED", "APPROVED"):
            score += 1.0
        elif val == "NEEDS_REVIEW":
            score += 0.85
        elif val == "IN_PROGRESS":
            score += 0.4
    return round((score / total) * 100.0, 1)


@dataclass(frozen=True)
class PipelineModeConfig:
    """Structured production rules for short_film, feature_film, and series modes."""

    mode: str
    label: str
    label_vi: str
    default_minutes: float
    min_minutes: float
    max_minutes: float
    act_structure: str
    require_acts: bool
    require_sequences: bool
    max_characters_recommended: int
    prioritize_hook: bool
    prioritize_payoff: bool
    track_character_arcs: bool
    track_character_states: bool
    enforce_scene_dependency: bool
    enable_production_batching: bool
    require_series_bible: bool
    require_episode_bible: bool
    persistent_character_identity: bool
    track_relationship_progression: bool
    cross_episode_continuity: bool
    track_cliffhangers: bool
    enable_episode_recap: bool
    default_shot_sec_range: tuple[float, float] = (3.0, 8.0)
    notes: str = ""
    stage_defaults: dict[str, dict[str, Any]] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


PIPELINE_MODE_CONFIGS: dict[str, PipelineModeConfig] = {
    "short_film": PipelineModeConfig(
        mode="short_film",
        label="Short Film",
        label_vi="Phim Ngắn",
        default_minutes=2.0,
        min_minutes=0.25,
        max_minutes=15.0,
        act_structure="compact_3beat",
        require_acts=False,
        require_sequences=False,
        max_characters_recommended=4,
        prioritize_hook=True,
        prioritize_payoff=True,
        track_character_arcs=False,
        track_character_states=True,
        enforce_scene_dependency=True,
        enable_production_batching=False,
        require_series_bible=False,
        require_episode_bible=False,
        persistent_character_identity=True,
        track_relationship_progression=False,
        cross_episode_continuity=False,
        track_cliffhangers=False,
        enable_episode_recap=False,
        default_shot_sec_range=(3.0, 8.0),
        notes="Flexible compact structure prioritizing fast hook, tight conflict, and strong payoff.",
        stage_defaults={
            "stage_02_script": {"allow_compact_structure": True},
            "stage_03_breakdown": {"auto_create_single_act": True},
        },
    ),
    "feature_film": PipelineModeConfig(
        mode="feature_film",
        label="Feature Film",
        label_vi="Phim Dài",
        default_minutes=90.0,
        min_minutes=20.0,
        max_minutes=180.0,
        act_structure="three_act",
        require_acts=True,
        require_sequences=True,
        max_characters_recommended=16,
        prioritize_hook=True,
        prioritize_payoff=True,
        track_character_arcs=True,
        track_character_states=True,
        enforce_scene_dependency=True,
        enable_production_batching=True,
        require_series_bible=False,
        require_episode_bible=False,
        persistent_character_identity=True,
        track_relationship_progression=True,
        cross_episode_continuity=False,
        track_cliffhangers=False,
        enable_episode_recap=False,
        default_shot_sec_range=(3.0, 8.0),
        notes="Full 3-act / sequence planning, character arc & long-form continuity, and sequence batching.",
        stage_defaults={
            "stage_02_script": {"allow_compact_structure": False, "require_three_act_beats": True},
            "stage_03_breakdown": {"require_acts": True, "require_sequences": True},
        },
    ),
    "series": PipelineModeConfig(
        mode="series",
        label="Episodic Series",
        label_vi="Phim Bộ Nhiều Tập",
        default_minutes=3.0,
        min_minutes=0.5,
        max_minutes=60.0,
        act_structure="episodic_arc",
        require_acts=True,
        require_sequences=False,
        max_characters_recommended=12,
        prioritize_hook=True,
        prioritize_payoff=True,
        track_character_arcs=True,
        track_character_states=True,
        enforce_scene_dependency=True,
        enable_production_batching=True,
        require_series_bible=True,
        require_episode_bible=True,
        persistent_character_identity=True,
        track_relationship_progression=True,
        cross_episode_continuity=True,
        track_cliffhangers=True,
        enable_episode_recap=True,
        default_shot_sec_range=(3.0, 8.0),
        notes="Series + episode bibles, shared character vault, relationship arcs, cliffhangers, and recaps.",
        stage_defaults={
            "stage_01_concept": {"sync_series_bible": True},
            "stage_04_world_bible": {"use_shared_vault": True},
            "stage_09_postprod": {"attach_recap_and_next_card": True},
        },
    ),
}


def get_pipeline_mode_config(mode: str | None, *, strict: bool = False) -> PipelineModeConfig:
    """Return PipelineModeConfig for short_film, feature_film, or series."""
    clean = str(mode or "short_film").strip().lower()
    if clean in PIPELINE_MODE_CONFIGS:
        return PIPELINE_MODE_CONFIGS[clean]
    if strict:
        raise ValueError(
            f"Unknown pipeline_mode '{mode}'. Expected one of: {', '.join(V3_PIPELINE_MODES)}"
        )
    return PIPELINE_MODE_CONFIGS["short_film"]


def build_initial_stage_states(film_id: int) -> list[dict[str, Any]]:
    """Build initial 10-stage state dictionaries for a newly created or migrated film."""
    return [
        {
            "film_id": int(film_id),
            "stage_name": spec.code,
            "stage_order": spec.order,
            "status": "NOT_STARTED",
            "technical_status": "NOT_STARTED",
            "approval_status": "PENDING",
            "dirty": False,
            "dirty_reason": "",
            "blocked_reason": "",
            "error_message": "",
        }
        for spec in sorted(STAGE_SPECS.values(), key=lambda s: s.order)
    ]
