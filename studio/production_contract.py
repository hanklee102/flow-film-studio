"""Phase 1 — Versioned Single Production Contract with Integer Frame Math.

Provides a single source of truth for film specifications, dialogue manifests,
character/prop/scene registries, editorial constraints, and unified QA policies.
Uses integer frame counts over rational time bases (fps_num / fps_den) to avoid
floating-point boundary drift.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from fractions import Fraction
import hashlib
import json
from pathlib import Path
from typing import Any

__all__ = [
    "CONTRACT_SCHEMA_VERSION",
    "CROWD_STATES",
    "seconds_to_frames",
    "frames_to_seconds",
    "frames_to_fraction",
    "compute_screenplay_hash",
    "ResolutionSpec",
    "AudioDeliverySpec",
    "EditorialConstraints",
    "QAPolicy",
    "CharacterSpec",
    "PropSpec",
    "SceneSpec",
    "DialogueLineSpec",
    "ShotContractSpec",
    "ProductionContract",
    "ContractIssue",
    "ContractValidationReport",
    "validate_contract",
    "verify_screenplay_integrity",
    "import_legacy_story_bible",
    "render_validation_report",
]

CONTRACT_SCHEMA_VERSION = "4.0.0"

CROWD_STATES: frozenset[str] = frozenset(
    {"unspecified", "empty", "sparse_background", "full_audience"}
)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def seconds_to_frames(seconds: float | int | Fraction, fps_num: int = 24, fps_den: int = 1) -> int:
    """Convert seconds into exact integer frame count using rational fps_num/fps_den."""
    if fps_num <= 0 or fps_den <= 0:
        raise ValueError(f"Invalid rational frame rate: {fps_num}/{fps_den}")
    sec_frac = seconds if isinstance(seconds, Fraction) else Fraction(str(seconds))
    fps_frac = Fraction(fps_num, fps_den)
    return int(round(sec_frac * fps_frac))


def frames_to_fraction(frames: int, fps_num: int = 24, fps_den: int = 1) -> Fraction:
    """Convert integer frames to exact rational seconds."""
    if fps_num <= 0 or fps_den <= 0:
        raise ValueError(f"Invalid rational frame rate: {fps_num}/{fps_den}")
    return Fraction(int(frames) * int(fps_den), int(fps_num))


def frames_to_seconds(frames: int, fps_num: int = 24, fps_den: int = 1) -> float:
    """Convert integer frames to float seconds for display or external CLI arguments."""
    return float(frames_to_fraction(frames, fps_num, fps_den))


def compute_screenplay_hash(dialogue_lines: list[dict[str, Any]] | list[DialogueLineSpec]) -> str:
    """Compute a canonical SHA-256 hash over the approved dialogue sequence."""
    canonical_rows: list[dict[str, Any]] = []
    for item in dialogue_lines:
        if isinstance(item, DialogueLineSpec):
            row = {
                "line_id": item.line_id,
                "scene_id": item.scene_id,
                "shot_id": item.shot_id,
                "speaker_id": item.speaker_id,
                "text": item.approved_text.strip(),
            }
        else:
            row = {
                "line_id": str(item.get("line_id") or ""),
                "scene_id": str(item.get("scene_id") or ""),
                "shot_id": str(item.get("shot_id") or ""),
                "speaker_id": str(item.get("speaker_id") or ""),
                "text": str(item.get("approved_text") or item.get("text") or "").strip(),
            }
        canonical_rows.append(row)
    payload = json.dumps(canonical_rows, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class ResolutionSpec:
    width: int = 1920
    height: int = 1080
    aspect_ratio: str = "16:9"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class AudioDeliverySpec:
    sample_rate: int = 48000
    channels: int = 2
    target_lufs: float = -16.0
    lufs_tolerance: float = 1.0
    max_true_peak_dbtp: float = -1.5
    max_lra_lu: float = 12.0
    music_duck_db: float = -18.0
    music_base_db: float = -10.0
    max_stream_delta_frames: int = 2  # ~83ms at 24fps (covers AAC priming)
    require_soundtrack: bool = True
    # Strict Muse raw-clip audio & overlay hygiene policy (BGM & subtitles belong ONLY in post EDL)
    forbid_in_model_bgm: bool = True
    forbid_in_model_narration: bool = True
    forbid_secondary_voices: bool = True
    forbid_burned_in_subtitles: bool = True
    require_clean_raw_dialogue_stem: bool = True

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class EditorialConstraints:
    allow_dialogue_truncation: bool = False
    allow_silent_pause_deletion: bool = False
    max_technical_pad_trim_frames: int = 48  # Up to 2.0s of pure technical lead/tail padding per shot
    min_dialogue_lead_frames: int = 3  # 125ms pre-speech breath cushion
    min_dialogue_tail_frames: int = 4  # 167ms post-speech decay cushion
    protected_pause_types: tuple[str, ...] = ("DRAMATIC_PAUSE", "ACTION_BEAT", "SCENE_TRANSITION")

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["protected_pause_types"] = list(self.protected_pause_types)
        return d


@dataclass(frozen=True)
class QAPolicy:
    """Unified, single-source-of-truth QA policy eliminating conflicting thresholds."""

    policy_version: str = "4.0.0"
    duration_tolerance_frames: int = 24  # 1.0s at 24fps (default max error per Phase 9)
    max_wpm: float = 160.0
    target_wpm: float = 145.0
    hard_shot_max_wpm: float = 200.0
    min_line_similarity: float = 0.80
    review_line_similarity: float = 0.90
    min_asr_confidence: float = 0.65
    require_zero_missing_lines: bool = True
    require_zero_duplicate_lines: bool = True
    min_visual_similarity: float = 0.75
    require_subtitles_for_dialogue: bool = True
    allow_cloud_subagent_bypass: bool = False
    max_unintended_black_frames: int = 6
    # Stage 2 Hollywood Cinema QA thresholds (all additive with safe defaults)
    max_freeze_frame_ratio: float = 0.45
    max_splice_jumpcut_ratio: float = 3.0
    max_subtitle_cps: float = 20.0
    min_subtitle_duration_sec: float = 1.2
    enable_strict_content_word_check: bool = True
    min_face_identity_similarity: float = 0.60
    enforce_netflix_subtitles: bool = True
    block_on_face_identity_fail: bool = True
    require_extended_production_gates: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> QAPolicy:
        valid_fields = cls.__dataclass_fields__
        filtered = {k: v for k, v in dict(data).items() if k in valid_fields}
        return cls(**filtered)


@dataclass(frozen=True)
class CharacterSpec:
    character_id: str
    display_name: str
    role: str = ""
    voice_profile: str = ""
    reference_asset_path: str = ""
    visual_description: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class PropSpec:
    prop_id: str
    name: str
    description: str = ""
    reference_asset_path: str = ""
    required: bool = True

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class SceneSpec:
    scene_id: str
    scene_num: int
    title: str
    location_id: str = ""
    target_frames: int = 0
    crowd_state: str = "unspecified"  # unspecified | empty | sparse_background | full_audience
    expected_background_people_range: tuple[int, int] | None = None

    def __post_init__(self) -> None:
        cs = str(self.crowd_state or "unspecified").strip().lower()
        if cs not in CROWD_STATES:
            raise ValueError(f"Invalid crowd_state '{self.crowd_state}'. Allowed: {sorted(CROWD_STATES)}")
        object.__setattr__(self, "crowd_state", cs)
        if self.expected_background_people_range is not None:
            raw = self.expected_background_people_range
            if len(raw) < 2:
                raise ValueError("expected_background_people_range must be a (min, max) pair")
            object.__setattr__(self, "expected_background_people_range", (int(raw[0]), int(raw[1])))

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        if d["expected_background_people_range"] is not None:
            d["expected_background_people_range"] = list(d["expected_background_people_range"])
        return d

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SceneSpec:
        raw_range = data.get("expected_background_people_range")
        parsed_range: tuple[int, int] | None = None
        if isinstance(raw_range, (list, tuple)) and len(raw_range) >= 2:
            parsed_range = (int(raw_range[0]), int(raw_range[1]))
        return cls(
            scene_id=str(data["scene_id"]),
            scene_num=int(data.get("scene_num") or 1),
            title=str(data.get("title") or ""),
            location_id=str(data.get("location_id") or ""),
            target_frames=int(data.get("target_frames") or 0),
            crowd_state=str(data.get("crowd_state") or "unspecified"),
            expected_background_people_range=parsed_range,
        )


@dataclass(frozen=True)
class DialogueLineSpec:
    line_id: str
    scene_id: str
    shot_id: str
    speaker_id: str
    approved_text: str
    order_index: int
    planned_speaking_frames: int = 0
    emotion: str = "neutral"
    dramatic_pause_after_frames: int = 0
    required: bool = True

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class ShotContractSpec:
    shot_id: str
    shot_num: int
    scene_id: str
    planned_duration_frames: int
    character_ids: tuple[str, ...] = ()
    prop_ids: tuple[str, ...] = ()
    dialogue_line_ids: tuple[str, ...] = ()
    action: str = ""
    framing: str = ""
    camera: str = ""
    dramatic_pause_frames: int = 0
    action_beat_frames: int = 0
    speaker_ownership: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["character_ids"] = list(self.character_ids)
        d["prop_ids"] = list(self.prop_ids)
        d["dialogue_line_ids"] = list(self.dialogue_line_ids)
        return d


@dataclass
class ProductionContract:
    """Single validated, versioned production contract."""

    production_id: str
    title: str
    contract_version: str = CONTRACT_SCHEMA_VERSION
    screenplay_version: str = "1.0.0"
    screenplay_hash: str = ""
    approved_dialogue_manifest: list[DialogueLineSpec] = field(default_factory=list)
    target_duration_frames: int = 5760  # 240s @ 24fps
    fps_num: int = 24
    fps_den: int = 1
    duration_tolerance_frames: int = 24
    resolution: ResolutionSpec = field(default_factory=ResolutionSpec)
    audio_delivery_spec: AudioDeliverySpec = field(default_factory=AudioDeliverySpec)
    character_registry: dict[str, CharacterSpec] = field(default_factory=dict)
    prop_registry: dict[str, PropSpec] = field(default_factory=dict)
    scene_registry: list[SceneSpec] = field(default_factory=list)
    shots: list[ShotContractSpec] = field(default_factory=list)
    editorial_constraints: EditorialConstraints = field(default_factory=EditorialConstraints)
    qa_policy: QAPolicy = field(default_factory=QAPolicy)
    approval_status: str = "DRAFT"  # DRAFT | SCRIPT_APPROVED | PLAN_VALIDATED | LOCKED
    # Preserves raw legacy declared budget (e.g. story_bible.json budget.total_sec=248) for auditing
    declared_budget_frames: int | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.screenplay_hash and self.approved_dialogue_manifest:
            self.screenplay_hash = compute_screenplay_hash(self.approved_dialogue_manifest)

    @property
    def fps_fraction(self) -> Fraction:
        return Fraction(self.fps_num, self.fps_den)

    @property
    def target_duration_sec(self) -> float:
        return frames_to_seconds(self.target_duration_frames, self.fps_num, self.fps_den)

    @property
    def total_planned_shot_frames(self) -> int:
        return sum(s.planned_duration_frames for s in self.shots)

    def contract_hash(self) -> str:
        d = self.to_dict()
        # Preserve backward-compatible SHA-256 contract_hash on existing signed EDLs
        # whenever Stage 2 additive SceneSpec/QAPolicy fields remain at their defaults.
        qa_defaults = {
            "max_freeze_frame_ratio": 0.45,
            "max_splice_jumpcut_ratio": 3.0,
            "max_subtitle_cps": 20.0,
            "min_subtitle_duration_sec": 1.2,
            "enable_strict_content_word_check": True,
            "min_face_identity_similarity": 0.60,
            "enforce_netflix_subtitles": True,
            "block_on_face_identity_fail": True,
            "require_extended_production_gates": False,
        }
        qa_dict = dict(d.get("qa_policy") or {})
        for k, dv in qa_defaults.items():
            if qa_dict.get(k) == dv:
                qa_dict.pop(k, None)
        d["qa_policy"] = qa_dict

        cleaned_scenes: list[dict[str, Any]] = []
        for sc in d.get("scene_registry") or []:
            sc_copy = dict(sc)
            if sc_copy.get("crowd_state") == "unspecified":
                sc_copy.pop("crowd_state", None)
            if sc_copy.get("expected_background_people_range") is None:
                sc_copy.pop("expected_background_people_range", None)
            cleaned_scenes.append(sc_copy)
        d["scene_registry"] = cleaned_scenes

        payload = json.dumps(d, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def to_dict(self) -> dict[str, Any]:
        return {
            "production_id": self.production_id,
            "title": self.title,
            "contract_version": self.contract_version,
            "screenplay_version": self.screenplay_version,
            "screenplay_hash": self.screenplay_hash,
            "approved_dialogue_manifest": [d.to_dict() for d in self.approved_dialogue_manifest],
            "target_duration_frames": self.target_duration_frames,
            "fps_num": self.fps_num,
            "fps_den": self.fps_den,
            "duration_tolerance_frames": self.duration_tolerance_frames,
            "resolution": self.resolution.to_dict(),
            "audio_delivery_spec": self.audio_delivery_spec.to_dict(),
            "character_registry": {k: v.to_dict() for k, v in self.character_registry.items()},
            "prop_registry": {k: v.to_dict() for k, v in self.prop_registry.items()},
            "scene_registry": [s.to_dict() for s in self.scene_registry],
            "shots": [s.to_dict() for s in self.shots],
            "editorial_constraints": self.editorial_constraints.to_dict(),
            "qa_policy": self.qa_policy.to_dict(),
            "approval_status": self.approval_status,
            "declared_budget_frames": self.declared_budget_frames,
            "metadata": self.metadata,
        }

    def save(self, path: Path | str) -> Path:
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(self.to_dict(), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        return p

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ProductionContract:
        res_raw = data.get("resolution") or {}
        aud_raw = data.get("audio_delivery_spec") or {}
        ed_raw = dict(data.get("editorial_constraints") or {})
        if "protected_pause_types" in ed_raw and isinstance(ed_raw["protected_pause_types"], list):
            ed_raw["protected_pause_types"] = tuple(ed_raw["protected_pause_types"])
        qa_raw = data.get("qa_policy") or {}

        chars = {
            k: CharacterSpec(**v)
            for k, v in (data.get("character_registry") or {}).items()
        }
        props = {
            k: PropSpec(**v)
            for k, v in (data.get("prop_registry") or {}).items()
        }
        scenes = [SceneSpec.from_dict(s) for s in (data.get("scene_registry") or [])]
        lines = [DialogueLineSpec(**d) for d in (data.get("approved_dialogue_manifest") or [])]
        shots = []
        for s in data.get("shots") or []:
            s_copy = dict(s)
            for tkey in ("character_ids", "prop_ids", "dialogue_line_ids"):
                if tkey in s_copy and isinstance(s_copy[tkey], list):
                    s_copy[tkey] = tuple(s_copy[tkey])
            shots.append(ShotContractSpec(**s_copy))

        return cls(
            production_id=str(data["production_id"]),
            title=str(data.get("title") or data["production_id"]),
            contract_version=str(data.get("contract_version") or CONTRACT_SCHEMA_VERSION),
            screenplay_version=str(data.get("screenplay_version") or "1.0.0"),
            screenplay_hash=str(data.get("screenplay_hash") or ""),
            approved_dialogue_manifest=lines,
            target_duration_frames=int(data["target_duration_frames"]),
            fps_num=int(data.get("fps_num", 24)),
            fps_den=int(data.get("fps_den", 1)),
            duration_tolerance_frames=int(data.get("duration_tolerance_frames", 24)),
            resolution=ResolutionSpec(**res_raw) if res_raw else ResolutionSpec(),
            audio_delivery_spec=AudioDeliverySpec(**aud_raw) if aud_raw else AudioDeliverySpec(),
            character_registry=chars,
            prop_registry=props,
            scene_registry=scenes,
            shots=shots,
            editorial_constraints=EditorialConstraints(**ed_raw) if ed_raw else EditorialConstraints(),
            qa_policy=QAPolicy.from_dict(qa_raw) if qa_raw else QAPolicy(),
            approval_status=str(data.get("approval_status") or "DRAFT"),
            declared_budget_frames=(
                int(data["declared_budget_frames"])
                if data.get("declared_budget_frames") is not None
                else None
            ),
            metadata=dict(data.get("metadata") or {}),
        )

    @classmethod
    def load(cls, path: Path | str) -> ProductionContract:
        return cls.from_dict(json.loads(Path(path).read_text(encoding="utf-8")))


@dataclass(frozen=True)
class ContractIssue:
    code: str
    severity: str  # ERROR | WARNING
    field: str
    message: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ContractValidationReport:
    production_id: str
    contract_version: str
    valid: bool
    status: str  # PASS | FAIL | REVIEW_REQUIRED
    target_duration_frames: int
    total_planned_shot_frames: int
    declared_budget_frames: int | None
    fps_num: int
    fps_den: int
    issues: list[ContractIssue] = field(default_factory=list)
    metrics: dict[str, Any] = field(default_factory=dict)
    validated_at: str = field(default_factory=_utc_now)

    def to_dict(self) -> dict[str, Any]:
        return {
            "production_id": self.production_id,
            "contract_version": self.contract_version,
            "valid": self.valid,
            "status": self.status,
            "target_duration_frames": self.target_duration_frames,
            "total_planned_shot_frames": self.total_planned_shot_frames,
            "declared_budget_frames": self.declared_budget_frames,
            "fps_num": self.fps_num,
            "fps_den": self.fps_den,
            "issues": [i.to_dict() for i in self.issues],
            "metrics": self.metrics,
            "validated_at": self.validated_at,
        }


def verify_screenplay_integrity(contract: ProductionContract) -> tuple[bool, str, str]:
    """Verify approved dialogue manifest has not been modified without authorization."""
    computed = compute_screenplay_hash(contract.approved_dialogue_manifest)
    expected = (contract.screenplay_hash or "").strip()
    if not expected:
        return False, expected, computed
    return (computed == expected), expected, computed


def validate_contract(
    contract: ProductionContract,
    *,
    strict_dramaturgy: bool = False,
) -> ContractValidationReport:
    """Validate all mathematical, structural, and referential invariants of a ProductionContract."""
    issues: list[ContractIssue] = []

    if not contract.production_id.strip():
        issues.append(ContractIssue("EMPTY_PRODUCTION_ID", "ERROR", "production_id", "production_id must be non-empty."))

    if contract.fps_num <= 0 or contract.fps_den <= 0:
        issues.append(ContractIssue("INVALID_FPS", "ERROR", "fps", f"Invalid rational fps {contract.fps_num}/{contract.fps_den}."))

    if contract.target_duration_frames <= 0:
        issues.append(ContractIssue("NON_POSITIVE_TARGET", "ERROR", "target_duration_frames", "target_duration_frames must be > 0."))

    if contract.duration_tolerance_frames < 0:
        issues.append(ContractIssue("NEGATIVE_TOLERANCE", "ERROR", "duration_tolerance_frames", "duration_tolerance_frames must be >= 0."))

    # 1. Screenplay hash integrity
    sp_ok, sp_exp, sp_act = verify_screenplay_integrity(contract)
    if not sp_ok:
        issues.append(
            ContractIssue(
                "UNAUTHORIZED_SCREENPLAY_MODIFICATION",
                "ERROR",
                "screenplay_hash",
                f"Screenplay hash mismatch: expected '{sp_exp[:12]}', computed '{sp_act[:12]}'.",
            )
        )

    # 2. Unique Scene IDs
    scene_ids: set[str] = set()
    for sc in contract.scene_registry:
        if not sc.scene_id:
            issues.append(ContractIssue("EMPTY_SCENE_ID", "ERROR", "scene_registry", "Scene missing scene_id."))
        elif sc.scene_id in scene_ids:
            issues.append(ContractIssue("DUPLICATE_SCENE_ID", "ERROR", "scene_registry", f"Duplicate scene_id '{sc.scene_id}'."))
        scene_ids.add(sc.scene_id)
        if sc.target_frames < 0:
            issues.append(ContractIssue("NEGATIVE_SCENE_DURATION", "ERROR", f"scene:{sc.scene_id}", "Scene target_frames cannot be negative."))
        if sc.expected_background_people_range is not None:
            lo, hi = sc.expected_background_people_range
            if lo < 0 or hi < lo:
                issues.append(
                    ContractIssue(
                        "INVALID_CROWD_RANGE",
                        "ERROR",
                        f"scene:{sc.scene_id}",
                        f"Invalid expected_background_people_range=({lo}, {hi}).",
                    )
                )
            elif sc.crowd_state == "empty" and hi > 0:
                issues.append(
                    ContractIssue(
                        "CROWD_RANGE_CONFLICT",
                        "ERROR",
                        f"scene:{sc.scene_id}",
                        f"Scene '{sc.scene_id}' has crowd_state='empty' with max background people {hi} > 0.",
                    )
                )

    # 3. Unique Shot IDs & non-negative durations & valid references
    shot_ids: set[str] = set()
    total_shot_frames = 0
    char_keys = set(contract.character_registry.keys())
    char_names_lower = {c.display_name.strip().lower(): cid for cid, c in contract.character_registry.items()}
    prop_keys = set(contract.prop_registry.keys())

    for sh in contract.shots:
        if not sh.shot_id:
            issues.append(ContractIssue("EMPTY_SHOT_ID", "ERROR", "shots", "Shot missing shot_id."))
        elif sh.shot_id in shot_ids:
            issues.append(ContractIssue("DUPLICATE_SHOT_ID", "ERROR", "shots", f"Duplicate shot_id '{sh.shot_id}'."))
        shot_ids.add(sh.shot_id)

        if sh.planned_duration_frames <= 0:
            issues.append(
                ContractIssue(
                    "INVALID_SHOT_DURATION",
                    "ERROR",
                    f"shot:{sh.shot_id}",
                    f"Shot '{sh.shot_id}' planned_duration_frames={sh.planned_duration_frames} must be > 0.",
                )
            )
        if sh.dramatic_pause_frames < 0 or sh.action_beat_frames < 0:
            issues.append(
                ContractIssue(
                    "NEGATIVE_PAUSE_BUDGET",
                    "ERROR",
                    f"shot:{sh.shot_id}",
                    f"Shot '{sh.shot_id}' pause/action frames cannot be negative.",
                )
            )
        total_shot_frames += max(0, sh.planned_duration_frames)

        if scene_ids and sh.scene_id not in scene_ids:
            issues.append(
                ContractIssue(
                    "INVALID_SCENE_REF",
                    "ERROR",
                    f"shot:{sh.shot_id}",
                    f"Shot '{sh.shot_id}' references unknown scene_id '{sh.scene_id}'.",
                )
            )

        for cid in sh.character_ids:
            if cid not in char_keys:
                issues.append(
                    ContractIssue(
                        "INVALID_CHARACTER_REF",
                        "ERROR",
                        f"shot:{sh.shot_id}",
                        f"Shot '{sh.shot_id}' references unregistered character_id '{cid}'.",
                    )
                )

        for pid in sh.prop_ids:
            if pid not in prop_keys:
                issues.append(
                    ContractIssue(
                        "INVALID_PROP_REF",
                        "ERROR",
                        f"shot:{sh.shot_id}",
                        f"Shot '{sh.shot_id}' references unregistered prop_id '{pid}'.",
                    )
                )

    # 4. Unique Dialogue Line IDs & valid speaker/shot/scene refs & speech timing budgets
    line_ids: set[str] = set()
    shot_line_map: dict[str, list[DialogueLineSpec]] = {}
    for ln in contract.approved_dialogue_manifest:
        if not ln.line_id:
            issues.append(ContractIssue("EMPTY_LINE_ID", "ERROR", "approved_dialogue_manifest", "Dialogue line missing line_id."))
        elif ln.line_id in line_ids:
            issues.append(
                ContractIssue("DUPLICATE_LINE_ID", "ERROR", "approved_dialogue_manifest", f"Duplicate line_id '{ln.line_id}'.")
            )
        line_ids.add(ln.line_id)

        if ln.speaker_id not in char_keys and ln.speaker_id.strip().lower() not in char_names_lower:
            issues.append(
                ContractIssue(
                    "INVALID_SPEAKER_REF",
                    "ERROR",
                    f"line:{ln.line_id}",
                    f"Dialogue line '{ln.line_id}' references unknown speaker '{ln.speaker_id}'.",
                )
            )
        if shot_ids and ln.shot_id not in shot_ids:
            issues.append(
                ContractIssue(
                    "INVALID_LINE_SHOT_REF",
                    "ERROR",
                    f"line:{ln.line_id}",
                    f"Dialogue line '{ln.line_id}' references unknown shot_id '{ln.shot_id}'.",
                )
            )
        if scene_ids and ln.scene_id not in scene_ids:
            issues.append(
                ContractIssue(
                    "INVALID_LINE_SCENE_REF",
                    "ERROR",
                    f"line:{ln.line_id}",
                    f"Dialogue line '{ln.line_id}' references unknown scene_id '{ln.scene_id}'.",
                )
            )
        if ln.planned_speaking_frames < 0 or ln.dramatic_pause_after_frames < 0:
            issues.append(
                ContractIssue(
                    "NEGATIVE_SPEECH_BUDGET",
                    "ERROR",
                    f"line:{ln.line_id}",
                    f"Dialogue line '{ln.line_id}' has negative frame budget.",
                )
            )
        shot_line_map.setdefault(ln.shot_id, []).append(ln)

    # Check shot-level explicit speech budget vs shot duration
    for sh in contract.shots:
        sh_lines = shot_line_map.get(sh.shot_id, [])
        speech_sum = sum(l.planned_speaking_frames + l.dramatic_pause_after_frames for l in sh_lines)
        if speech_sum > sh.planned_duration_frames:
            issues.append(
                ContractIssue(
                    "SHOT_SPEECH_OVERFLOW",
                    "ERROR",
                    f"shot:{sh.shot_id}",
                    f"Shot '{sh.shot_id}' speech+pause budget ({speech_sum}f) exceeds shot duration ({sh.planned_duration_frames}f).",
                )
            )

    # 5. Total Duration Budget Consistency (Integer Frame Exactness!)
    if contract.declared_budget_frames is not None and contract.declared_budget_frames != contract.target_duration_frames:
        issues.append(
            ContractIssue(
                "DECLARED_BUDGET_MISMATCH",
                "ERROR",
                "declared_budget_frames",
                (
                    f"Declared budget ({contract.declared_budget_frames}f / "
                    f"{frames_to_seconds(contract.declared_budget_frames, contract.fps_num, contract.fps_den):.2f}s) "
                    f"contradicts target_duration_frames ({contract.target_duration_frames}f / "
                    f"{contract.target_duration_sec:.2f}s)."
                ),
            )
        )

    if contract.shots and total_shot_frames != contract.target_duration_frames:
        delta_frames = total_shot_frames - contract.target_duration_frames
        issues.append(
            ContractIssue(
                "SHOT_SUM_MISMATCH",
                "ERROR",
                "shots",
                (
                    f"Sum of shot planned_duration_frames ({total_shot_frames}f / "
                    f"{frames_to_seconds(total_shot_frames, contract.fps_num, contract.fps_den):.2f}s) "
                    f"!= target_duration_frames ({contract.target_duration_frames}f / "
                    f"{contract.target_duration_sec:.2f}s); delta={delta_frames:+d} frames."
                ),
            )
        )

    if contract.declared_budget_frames is not None and contract.shots and contract.declared_budget_frames != total_shot_frames:
        issues.append(
            ContractIssue(
                "BUDGET_VS_SHOT_SUM_MISMATCH",
                "ERROR",
                "budget",
                f"Declared budget ({contract.declared_budget_frames}f) != sum of shots ({total_shot_frames}f).",
            )
        )

    # 6. Policy consistency warning
    if contract.duration_tolerance_frames != contract.qa_policy.duration_tolerance_frames:
        issues.append(
            ContractIssue(
                "TOLERANCE_POLICY_DRIFT",
                "WARNING",
                "duration_tolerance_frames",
                f"Contract tolerance ({contract.duration_tolerance_frames}f) differs from qa_policy ({contract.qa_policy.duration_tolerance_frames}f).",
            )
        )

    # 7. Speaker ownership & consecutive dialogue uniqueness validation (when configured on shots)
    ownership_specs = []
    if any(sh.speaker_ownership for sh in contract.shots):
        from .speaker_isolation import (
            SpeakerOwnershipSpec,
            validate_consecutive_dialogue_uniqueness,
            validate_speaker_ownership,
        )

        lines_by_id = {ln.line_id: ln for ln in contract.approved_dialogue_manifest}
        for sh in contract.shots:
            if not sh.speaker_ownership:
                continue
            sp_dict = dict(sh.speaker_ownership)
            sp_dict.setdefault("shot_id", sh.shot_id)
            spec = SpeakerOwnershipSpec.from_dict(sp_dict)
            ownership_specs.append(spec)
            ov = validate_speaker_ownership(
                spec,
                character_registry=contract.character_registry,
                dialogue_lines_by_id=lines_by_id,
            )
            for err in ov.errors:
                issues.append(ContractIssue("SPEAKER_OWNERSHIP_ERROR", "ERROR", f"shot:{sh.shot_id}", err))
            for wrn in ov.warnings:
                issues.append(ContractIssue("SPEAKER_ISOLATION_RISK", "WARNING", f"shot:{sh.shot_id}", wrn))

        if ownership_specs:
            dup_check = validate_consecutive_dialogue_uniqueness(ownership_specs)
            if not dup_check["ok"]:
                for dup in dup_check["duplicates"]:
                    issues.append(
                        ContractIssue(
                            "DUPLICATE_DIALOGUE_ACROSS_SHOTS",
                            "ERROR",
                            "speaker_ownership",
                            f"Duplicate spoken line across shots: {dup}",
                        )
                    )

    # 8. Wave 5/6 Dramaturgy & Subtext Audit hook when extended production gates or strict_dramaturgy are active
    dramaturgy_metrics: dict[str, Any] = {}
    if bool(getattr(contract.qa_policy, "require_extended_production_gates", False)) or strict_dramaturgy:
        from .dialogue_timing import audit_dramaturgy_and_subtext

        dram_rep = audit_dramaturgy_and_subtext(contract, strict=strict_dramaturgy)
        dram_sev = "ERROR" if strict_dramaturgy else "WARNING"
        for idx, code in enumerate(dram_rep.issue_codes):
            msg = dram_rep.warnings[idx] if idx < len(dram_rep.warnings) else f"{code} detected in contract dramaturgy audit."
            issues.append(
                ContractIssue(
                    code=code,
                    severity=dram_sev,
                    field="dramaturgy",
                    message=msg,
                )
            )
        dramaturgy_metrics = {
            "dramaturgy_status": dram_rep.status,
            "dramaturgy_issue_codes": list(dram_rep.issue_codes),
        }

    has_errors = any(i.severity == "ERROR" for i in issues)
    has_warnings = any(i.severity == "WARNING" for i in issues)
    status = "FAIL" if has_errors else ("REVIEW_REQUIRED" if has_warnings else "PASS")

    total_words = sum(len(ln.approved_text.split()) for ln in contract.approved_dialogue_manifest)
    est_wpm = (total_words / contract.target_duration_sec) * 60.0 if contract.target_duration_sec > 0 else 0.0

    return ContractValidationReport(
        production_id=contract.production_id,
        contract_version=contract.contract_version,
        valid=not has_errors,
        status=status,
        target_duration_frames=contract.target_duration_frames,
        total_planned_shot_frames=total_shot_frames,
        declared_budget_frames=contract.declared_budget_frames,
        fps_num=contract.fps_num,
        fps_den=contract.fps_den,
        issues=issues,
        metrics={
            "scene_count": len(contract.scene_registry),
            "shot_count": len(contract.shots),
            "dialogue_line_count": len(contract.approved_dialogue_manifest),
            "total_dialogue_words": total_words,
            "required_wpm_for_target": round(est_wpm, 2),
            "screenplay_hash_verified": sp_ok,
            **dramaturgy_metrics,
        },
    )


def import_legacy_story_bible(
    story_bible: dict[str, Any] | Path | str,
    *,
    target_duration_sec: float | None = None,
    fps_num: int = 24,
    fps_den: int = 1,
    production_id: str | None = None,
    assets_dir: Path | str | None = None,
) -> ProductionContract:
    """Import a legacy story_bible.json into a versioned ProductionContract without losing contradictions."""
    if isinstance(story_bible, (str, Path)):
        bible_path = Path(story_bible)
        data = json.loads(bible_path.read_text(encoding="utf-8"))
        if assets_dir is None:
            assets_dir = bible_path.parent / "00_nhan_vat_dao_cu"
    else:
        data = dict(story_bible)

    slug = str(data.get("slug") or data.get("title") or "legacy_film").strip().lower().replace(" ", "_")
    prod_id = production_id or f"prod_{slug}"
    budget = data.get("budget") or {}

    if target_duration_sec is not None:
        target_sec = float(target_duration_sec)
    elif budget.get("minutes") is not None:
        target_sec = float(budget["minutes"]) * 60.0
    elif budget.get("total_sec") is not None:
        target_sec = float(budget["total_sec"])
    else:
        target_sec = sum(float(s.get("duration_sec") or 8.0) for s in (data.get("shots") or [])) or 240.0

    target_frames = seconds_to_frames(target_sec, fps_num, fps_den)
    declared_budget_frames = (
        seconds_to_frames(float(budget["total_sec"]), fps_num, fps_den)
        if budget.get("total_sec") is not None
        else None
    )

    # Characters
    chars: dict[str, CharacterSpec] = {}
    name_to_id: dict[str, str] = {}
    raw_chars = data.get("characters") or []
    for idx, ch in enumerate(raw_chars):
        if not isinstance(ch, dict):
            continue
        cid = str(ch.get("id") or ch.get("character_id") or ch.get("name") or f"char_{idx+1}").strip().lower()
        cid = cid.split()[0] if " " in cid and not ch.get("id") else cid
        dname = str(ch.get("name") or cid).strip()
        ref_path = str(ch.get("reference_image") or ch.get("ref_path") or "")
        if not ref_path and assets_dir:
            cand = Path(assets_dir) / f"char_{cid}.png"
            if cand.is_file():
                ref_path = str(cand)
        chars[cid] = CharacterSpec(
            character_id=cid,
            display_name=dname,
            role=str(ch.get("role") or ""),
            voice_profile=str(ch.get("voice") or ch.get("voice_profile") or ""),
            reference_asset_path=ref_path,
            visual_description=str(ch.get("appearance") or ch.get("visual_description") or ""),
        )
        name_to_id[cid.lower()] = cid
        name_to_id[dname.lower()] = cid
        name_to_id[dname.split()[0].lower()] = cid

    # Props
    props: dict[str, PropSpec] = {}
    for idx, pr in enumerate(data.get("props") or []):
        if not isinstance(pr, dict):
            continue
        pid = str(pr.get("id") or pr.get("prop_id") or f"prop_{idx+1}").strip().lower()
        ref_path = str(pr.get("reference_image") or pr.get("ref_path") or "")
        if not ref_path and assets_dir:
            cand = Path(assets_dir) / f"prop_{pid}.png"
            if cand.is_file():
                ref_path = str(cand)
        props[pid] = PropSpec(
            prop_id=pid,
            name=str(pr.get("name") or pid),
            description=str(pr.get("description") or ""),
            reference_asset_path=ref_path,
        )

    # Scenes
    scenes: list[SceneSpec] = []
    scene_num_to_id: dict[int, str] = {}
    for idx, sc in enumerate(data.get("scenes") or []):
        if not isinstance(sc, dict):
            continue
        snum = int(sc.get("scene_num") or (idx + 1))
        sid = str(sc.get("scene_id") or f"scene_{snum:02d}")
        scene_num_to_id[snum] = sid
        raw_range = sc.get("expected_background_people_range")
        parsed_range = (
            (int(raw_range[0]), int(raw_range[1]))
            if isinstance(raw_range, (list, tuple)) and len(raw_range) >= 2
            else None
        )
        scenes.append(
            SceneSpec(
                scene_id=sid,
                scene_num=snum,
                title=str(sc.get("title") or f"Scene {snum}"),
                location_id=str(sc.get("location_id") or ""),
                crowd_state=str(sc.get("crowd_state") or "unspecified"),
                expected_background_people_range=parsed_range,
            )
        )

    # Shots & Dialogue lines
    shots: list[ShotContractSpec] = []
    dialogue_manifest: list[DialogueLineSpec] = []
    line_order = 0

    for idx, sh in enumerate(data.get("shots") or []):
        if not isinstance(sh, dict):
            continue
        shot_num = int(sh.get("shot_num") or (idx + 1))
        shot_id = str(sh.get("shot_id") or f"shot_{shot_num:02d}")
        snum = int(sh.get("scene_num") or 1)
        scene_id = scene_num_to_id.get(snum, f"scene_{snum:02d}")
        if snum not in scene_num_to_id:
            scene_num_to_id[snum] = scene_id
            scenes.append(SceneSpec(scene_id=scene_id, scene_num=snum, title=f"Scene {snum}"))

        dur_sec = float(sh.get("duration_sec") or budget.get("shot_sec") or 8.0)
        dur_frames = seconds_to_frames(dur_sec, fps_num, fps_den)

        raw_sh_chars = [str(c).strip().lower() for c in (sh.get("characters") or [])]
        resolved_chars = tuple(name_to_id.get(c, c) for c in raw_sh_chars)
        raw_sh_props = tuple(str(p).strip().lower() for p in (sh.get("prop_ids") or []))

        shot_line_ids: list[str] = []
        for l_idx, ln in enumerate(sh.get("lines") or []):
            if not isinstance(ln, dict):
                continue
            txt = str(ln.get("text") or "").strip()
            if not txt:
                continue
            line_order += 1
            lid = str(ln.get("line_id") or f"L{line_order:03d}_{shot_id}")
            raw_spk = str(ln.get("speaker") or ln.get("speaker_id") or "unknown").strip()
            spk_id = name_to_id.get(raw_spk.lower(), raw_spk.lower())
            shot_line_ids.append(lid)
            dialogue_manifest.append(
                DialogueLineSpec(
                    line_id=lid,
                    scene_id=scene_id,
                    shot_id=shot_id,
                    speaker_id=spk_id,
                    approved_text=txt,
                    order_index=line_order,
                    emotion=str(ln.get("emotion") or "neutral"),
                )
            )

        shots.append(
            ShotContractSpec(
                shot_id=shot_id,
                shot_num=shot_num,
                scene_id=scene_id,
                planned_duration_frames=dur_frames,
                character_ids=resolved_chars,
                prop_ids=raw_sh_props,
                dialogue_line_ids=tuple(shot_line_ids),
                action=str(sh.get("action") or ""),
                framing=str(sh.get("framing") or ""),
                camera=str(sh.get("camera") or ""),
            )
        )

    aspect = str(data.get("aspect_ratio") or "16:9")
    res = ResolutionSpec(width=1920, height=1080, aspect_ratio=aspect)
    if aspect == "9:16":
        res = ResolutionSpec(width=1080, height=1920, aspect_ratio=aspect)

    return ProductionContract(
        production_id=prod_id,
        title=str(data.get("title") or prod_id),
        contract_version=CONTRACT_SCHEMA_VERSION,
        screenplay_version="1.0.0-legacy-import",
        screenplay_hash=compute_screenplay_hash(dialogue_manifest),
        approved_dialogue_manifest=dialogue_manifest,
        target_duration_frames=target_frames,
        fps_num=fps_num,
        fps_den=fps_den,
        duration_tolerance_frames=24,
        resolution=res,
        audio_delivery_spec=AudioDeliverySpec(),
        character_registry=chars,
        prop_registry=props,
        scene_registry=scenes,
        shots=shots,
        editorial_constraints=EditorialConstraints(),
        qa_policy=QAPolicy(),
        approval_status="DRAFT",
        declared_budget_frames=declared_budget_frames,
        metadata={"imported_from": "legacy_story_bible", "legacy_budget": budget},
    )


def render_validation_report(report: ContractValidationReport) -> str:
    """Render a human-readable pre-generation Markdown validation report."""
    lines = [
        f"# Pre-Generation Production Contract Validation Report",
        f"- **Production ID:** `{report.production_id}`",
        f"- **Contract Version:** `{report.contract_version}`",
        f"- **Overall Status:** **`{report.status}`** (Valid: `{report.valid}`)",
        f"- **Time Base:** `{report.fps_num}/{report.fps_den} fps`",
        f"- **Target Duration:** `{report.target_duration_frames} frames` ({frames_to_seconds(report.target_duration_frames, report.fps_num, report.fps_den):.3f}s)",
        f"- **Planned Shot Sum:** `{report.total_planned_shot_frames} frames` ({frames_to_seconds(report.total_planned_shot_frames, report.fps_num, report.fps_den):.3f}s)",
    ]
    if report.declared_budget_frames is not None:
        lines.append(
            f"- **Declared Budget:** `{report.declared_budget_frames} frames` ({frames_to_seconds(report.declared_budget_frames, report.fps_num, report.fps_den):.3f}s)"
        )
    lines.append(f"- **Metrics:** `{json.dumps(report.metrics)}`")
    lines.append("")
    lines.append("## Issues")
    if not report.issues:
        lines.append("- None. Contract is mathematically and structurally valid.")
    else:
        for iss in report.issues:
            lines.append(f"- **[{iss.severity}] `{iss.code}`** (`{iss.field}`): {iss.message}")
    return "\n".join(lines) + "\n"
