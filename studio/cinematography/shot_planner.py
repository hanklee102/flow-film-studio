"""Phase 5 & Phase 14 — Structured Cinematic Shot Planning & Selective Invalidation.

Defines typed, JSON-serializable shot-level cinematography specifications
(`CinematicShotSpec`), film-level plans (`CinematicShotPlan`), frame-accurate
duration budget validation, and deterministic selective invalidation so changing
one shot's camera movement invalidates ONLY that shot's asset and QA without
forcing unrelated approved shots to regenerate.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import hashlib
import json
from typing import Any

from .katz_staging import KATZ_SHOT_SIZES
from .movement_registry import CAMERA_MOVEMENT_REGISTRY, get_movement

__all__ = [
    "SHOT_SIZES",
    "KATZ_SHOT_SIZES",
    "EXTENDED_SHOT_SIZES",
    "CAMERA_LEVELS",
    "DIRECTOR_MODES",
    "CameraMovementInstruction",
    "LensSpec",
    "CameraContinuitySpec",
    "ShotAudioSpec",
    "GenerationPolicySpec",
    "CinematicShotSpec",
    "CinematicShotPlan",
    "SelectiveInvalidationResult",
    "compute_selective_invalidation",
]

SHOT_SIZES: tuple[str, ...] = (
    "extreme_wide",
    "wide",
    "medium_wide",
    "medium",
    "medium_close_up",
    "close_up",
    "extreme_close_up",
    "over_the_shoulder",
    "insert",
)

EXTENDED_SHOT_SIZES: tuple[str, ...] = SHOT_SIZES + KATZ_SHOT_SIZES

CAMERA_LEVELS: tuple[str, ...] = (
    "eye_level",
    "slightly_low",
    "low_angle",
    "slightly_high",
    "high_angle",
    "overhead",
    "dutch_slight",
)

DIRECTOR_MODES: frozenset[str] = frozenset({"auto", "manual", "hybrid"})


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass
class CameraMovementInstruction:
    movement_id: str
    category: str
    execution_domain: str
    motion_intensity: str
    speed_profile: str
    start_framing: str
    end_framing: str
    direction: str
    duration_frames: int
    subject_tracking: str
    background_motion_expectation: str
    prefer_in_editing: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_registry(
        cls,
        movement_id: str,
        *,
        duration_frames: int,
        start_framing: str | None = None,
        end_framing: str | None = None,
        direction: str | None = None,
        motion_intensity: str | None = None,
        speed_profile: str | None = None,
    ) -> "CameraMovementInstruction":
        spec = get_movement(movement_id)
        return cls(
            movement_id=spec.movement_id,
            category=spec.category,
            execution_domain=spec.execution_domain,
            motion_intensity=motion_intensity or spec.motion_intensity,
            speed_profile=speed_profile or spec.speed_profile,
            start_framing=start_framing or spec.default_start_framing,
            end_framing=end_framing or spec.default_end_framing,
            direction=direction or spec.camera_direction,
            duration_frames=int(duration_frames),
            subject_tracking=spec.subject_tracking_rules,
            background_motion_expectation=spec.expected_background_motion,
            prefer_in_editing=bool(spec.prefer_in_editing),
        )

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "CameraMovementInstruction":
        return cls(
            movement_id=str(data["movement_id"]),
            category=str(data["category"]),
            execution_domain=str(data.get("execution_domain", "CAMERA_TRANSLATION")),
            motion_intensity=str(data.get("motion_intensity", "subtle")),
            speed_profile=str(data.get("speed_profile", "ease_in_out")),
            start_framing=str(data.get("start_framing", "medium")),
            end_framing=str(data.get("end_framing", "medium")),
            direction=str(data.get("direction", "static")),
            duration_frames=int(data.get("duration_frames", 120)),
            subject_tracking=str(data.get("subject_tracking", "subject centered")),
            background_motion_expectation=str(data.get("background_motion_expectation", "stable")),
            prefer_in_editing=bool(data.get("prefer_in_editing", False)),
        )


@dataclass
class LensSpec:
    focal_length_feel: str = "50mm_natural"  # 24mm_wide | 35mm_story | 50mm_natural | 85mm_portrait | 105mm_telephoto
    depth_of_field: str = "shallow"  # deep | medium | shallow | very_shallow
    focus_target: str = ""
    rack_focus_from: str | None = None
    rack_focus_to: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "LensSpec":
        return cls(
            focal_length_feel=str(data.get("focal_length_feel", "50mm_natural")),
            depth_of_field=str(data.get("depth_of_field", "shallow")),
            focus_target=str(data.get("focus_target", "")),
            rack_focus_from=data.get("rack_focus_from"),
            rack_focus_to=data.get("rack_focus_to"),
        )


@dataclass
class CameraContinuitySpec:
    axis_side: str = "left_of_axis"  # left_of_axis | right_of_axis | center_axis
    eyeline_direction: str = "camera_right"  # camera_left | camera_right | camera_center | off_screen_left | off_screen_right
    screen_direction: str = "stationary"  # left_to_right | right_to_left | toward_camera | away_from_camera | stationary
    matches_previous_shot: bool = True
    intentional_axis_cross: bool = False
    axis_cross_justification: str = ""
    lighting_direction: str = "key_left_soft_warm"
    background_landmark: str = ""
    costume_state: dict[str, str] = field(default_factory=dict)
    prop_state: list[str] = field(default_factory=list)
    previous_end_framing: str = ""
    next_start_framing: str = ""
    # P5 Steven Katz Staging, 3+ Char Axis, Off-Center Rhythm & Editorial Continuity fields
    staging_pattern: str = ""  # "" | A | I | L
    staging_position: int | None = None  # 1..10 (4..9 withheld eyeline)
    mobile_staging: bool = False
    indirection_mode: str = ""  # "" | none | offscreen_speaker_on_listener | hands_or_prop_reaction | hold_wide_at_climax
    withheld_eyeline: bool = False
    frame_third: str = ""  # "" | left_third | center | right_third
    look_room_side: str = ""  # "" | left | right | balanced
    crossing_method: str = ""  # "" | pivot_shot | character_cross | traveling_camera | neutral_on_line
    world_lighting_key: str = ""
    target_listener_id: str = ""
    editorial_transition_meta: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "CameraContinuitySpec":
        raw_pos = data.get("staging_position")
        return cls(
            axis_side=str(data.get("axis_side", "left_of_axis")),
            eyeline_direction=str(data.get("eyeline_direction", "camera_right")),
            screen_direction=str(data.get("screen_direction", "stationary")),
            matches_previous_shot=bool(data.get("matches_previous_shot", True)),
            intentional_axis_cross=bool(data.get("intentional_axis_cross", False)),
            axis_cross_justification=str(data.get("axis_cross_justification", "")),
            lighting_direction=str(data.get("lighting_direction", "key_left_soft_warm")),
            background_landmark=str(data.get("background_landmark", "")),
            costume_state=dict(data.get("costume_state") or {}),
            prop_state=list(data.get("prop_state") or []),
            previous_end_framing=str(data.get("previous_end_framing", "")),
            next_start_framing=str(data.get("next_start_framing", "")),
            staging_pattern=str(data.get("staging_pattern", "")),
            staging_position=(int(raw_pos) if raw_pos is not None and str(raw_pos).strip() != "" else None),
            mobile_staging=bool(data.get("mobile_staging", False)),
            indirection_mode=str(data.get("indirection_mode", "")),
            withheld_eyeline=bool(data.get("withheld_eyeline", False)),
            frame_third=str(data.get("frame_third", "")),
            look_room_side=str(data.get("look_room_side", "")),
            crossing_method=str(data.get("crossing_method", "")),
            world_lighting_key=str(data.get("world_lighting_key", "")),
            target_listener_id=str(data.get("target_listener_id", "")),
            editorial_transition_meta=dict(data.get("editorial_transition_meta") or {}),
        )


@dataclass
class ShotAudioSpec:
    audio_mode: str = "single_speaker_dialogue"  # single_speaker_dialogue | reaction_silent | phone_offscreen | ambient_only
    dialogue_text: str = ""
    speaker_audio_source: str = ""
    ambience_cues: list[str] = field(default_factory=list)
    music_cue: str = "subtle_tension_bed"
    sound_bridge: str = "none"  # none | j_cut_in | l_cut_out | pre_lap

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ShotAudioSpec":
        return cls(
            audio_mode=str(data.get("audio_mode", "single_speaker_dialogue")),
            dialogue_text=str(data.get("dialogue_text", "")),
            speaker_audio_source=str(data.get("speaker_audio_source", "")),
            ambience_cues=list(data.get("ambience_cues") or []),
            music_cue=str(data.get("music_cue", "subtle_tension_bed")),
            sound_bridge=str(data.get("sound_bridge", "none")),
        )


@dataclass
class GenerationPolicySpec:
    provider: str = "muse_video_default"
    prefer_in_editing: bool = False
    lipsync_risk: str = "low"
    continuity_risk: str = "low"
    fallback_movement_id: str = "locked_off_static"
    downgraded_from: str | None = None
    downgrade_reason: str = ""
    allow_experimental: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "GenerationPolicySpec":
        return cls(
            provider=str(data.get("provider", "muse_video_default")),
            prefer_in_editing=bool(data.get("prefer_in_editing", False)),
            lipsync_risk=str(data.get("lipsync_risk", "low")),
            continuity_risk=str(data.get("continuity_risk", "low")),
            fallback_movement_id=str(data.get("fallback_movement_id", "locked_off_static")),
            downgraded_from=data.get("downgraded_from"),
            downgrade_reason=str(data.get("downgrade_reason", "")),
            allow_experimental=bool(data.get("allow_experimental", False)),
        )


@dataclass
class CinematicShotSpec:
    """Complete Phase 5 shot-level cinematography, speaker, continuity, and audio specification."""

    shot_id: str
    scene_id: str
    story_beat: str
    emotion: str
    emotion_intensity: float  # 0.0 .. 1.0
    active_speaker_id: str | None
    visible_characters: list[str]
    silent_characters: list[str]
    dialogue_line_ids: list[str]
    shot_size: str
    camera_level: str
    camera_movement: CameraMovementInstruction
    lens: LensSpec
    camera_continuity: CameraContinuitySpec
    audio: ShotAudioSpec
    generation_policy: GenerationPolicySpec
    director_mode: str = "auto"  # auto | manual
    camera_locked: bool = False
    emotional_rationale: str = ""
    cinematography_style: str = "prestige_drama"
    transition_in: str = "cut"
    transition_out: str = "cut"
    acting_direction: str = ""
    scene_context: str = ""
    katz_staging: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.camera_movement.movement_id not in CAMERA_MOVEMENT_REGISTRY:
            raise ValueError(f"Unknown movement_id '{self.camera_movement.movement_id}'")
        if self.camera_movement.duration_frames <= 0:
            raise ValueError(f"Shot '{self.shot_id}' must have positive duration_frames")
        self.emotion_intensity = max(0.0, min(1.0, float(self.emotion_intensity)))
        if self.active_speaker_id and self.active_speaker_id in self.silent_characters:
            self.silent_characters = [c for c in self.silent_characters if c != self.active_speaker_id]

    @property
    def planned_duration_frames(self) -> int:
        return int(self.camera_movement.duration_frames)

    def cinematography_hash(self) -> str:
        """Stable SHA-256 hash of shot cinematography inputs for selective invalidation."""
        payload: dict[str, Any] = {
            "shot_id": self.shot_id,
            "scene_id": self.scene_id,
            "active_speaker_id": self.active_speaker_id,
            "visible_characters": self.visible_characters,
            "silent_characters": self.silent_characters,
            "dialogue_line_ids": self.dialogue_line_ids,
            "shot_size": self.shot_size,
            "camera_level": self.camera_level,
            "camera_movement": self.camera_movement.to_dict(),
            "lens": self.lens.to_dict(),
            "camera_continuity": self.camera_continuity.to_dict(),
            "audio": self.audio.to_dict(),
            "generation_policy": self.generation_policy.to_dict(),
            "acting_direction": self.acting_direction,
            "scene_context": self.scene_context,
            "cinematography_style": self.cinematography_style,
        }
        if self.katz_staging:
            payload["katz_staging"] = self.katz_staging
        raw = json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
        return hashlib.sha256(raw).hexdigest()

    def to_dict(self) -> dict[str, Any]:
        return {
            "shot_id": self.shot_id,
            "scene_id": self.scene_id,
            "story_beat": self.story_beat,
            "emotion": self.emotion,
            "emotion_intensity": round(self.emotion_intensity, 3),
            "active_speaker_id": self.active_speaker_id,
            "visible_characters": list(self.visible_characters),
            "silent_characters": list(self.silent_characters),
            "dialogue_line_ids": list(self.dialogue_line_ids),
            "shot_size": self.shot_size,
            "camera_level": self.camera_level,
            "camera_movement": self.camera_movement.to_dict(),
            "lens": self.lens.to_dict(),
            "camera_continuity": self.camera_continuity.to_dict(),
            "audio": self.audio.to_dict(),
            "generation_policy": self.generation_policy.to_dict(),
            "director_mode": self.director_mode,
            "camera_locked": self.camera_locked,
            "emotional_rationale": self.emotional_rationale,
            "cinematography_style": self.cinematography_style,
            "transition_in": self.transition_in,
            "transition_out": self.transition_out,
            "acting_direction": self.acting_direction,
            "scene_context": self.scene_context,
            "katz_staging": dict(self.katz_staging),
            "cinematography_hash": self.cinematography_hash(),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "CinematicShotSpec":
        return cls(
            shot_id=str(data["shot_id"]),
            scene_id=str(data["scene_id"]),
            story_beat=str(data.get("story_beat", "")),
            emotion=str(data.get("emotion", "rising_tension")),
            emotion_intensity=float(data.get("emotion_intensity", 0.5)),
            active_speaker_id=data.get("active_speaker_id"),
            visible_characters=list(data.get("visible_characters") or []),
            silent_characters=list(data.get("silent_characters") or []),
            dialogue_line_ids=list(data.get("dialogue_line_ids") or []),
            shot_size=str(data.get("shot_size", "medium_close_up")),
            camera_level=str(data.get("camera_level", "eye_level")),
            camera_movement=CameraMovementInstruction.from_dict(data["camera_movement"]),
            lens=LensSpec.from_dict(data.get("lens") or {}),
            camera_continuity=CameraContinuitySpec.from_dict(data.get("camera_continuity") or {}),
            audio=ShotAudioSpec.from_dict(data.get("audio") or {}),
            generation_policy=GenerationPolicySpec.from_dict(data.get("generation_policy") or {}),
            director_mode=str(data.get("director_mode", "auto")),
            camera_locked=bool(data.get("camera_locked", False)),
            emotional_rationale=str(data.get("emotional_rationale", "")),
            cinematography_style=str(data.get("cinematography_style", "prestige_drama")),
            transition_in=str(data.get("transition_in", "cut")),
            transition_out=str(data.get("transition_out", "cut")),
            acting_direction=str(data.get("acting_direction", "")),
            scene_context=str(data.get("scene_context", "")),
            katz_staging=dict(data.get("katz_staging") or {}),
        )


@dataclass
class CinematicShotPlan:
    """Film-level cinematography plan tied to a production contract's FPS and duration budget."""

    production_id: str
    fps: int
    target_duration_frames: int
    provider: str = "muse_video_default"
    director_mode: str = "auto"
    cinematography_style: str = "prestige_drama"
    shots: list[CinematicShotSpec] = field(default_factory=list)
    intensity_budget_summary: dict[str, Any] = field(default_factory=dict)
    continuity_report: dict[str, Any] = field(default_factory=dict)
    created_at: str = field(default_factory=_utc_now)
    updated_at: str = field(default_factory=_utc_now)

    @property
    def total_planned_frames(self) -> int:
        return sum(s.planned_duration_frames for s in self.shots)

    def get_shot(self, shot_id: str) -> CinematicShotSpec | None:
        for s in self.shots:
            if s.shot_id == shot_id:
                return s
        return None

    def validate_duration_budget(self, tolerance_frames: int = 0) -> dict[str, Any]:
        total = self.total_planned_frames
        delta = total - self.target_duration_frames
        within = abs(delta) <= tolerance_frames
        return {
            "valid": within,
            "fps": self.fps,
            "target_duration_frames": self.target_duration_frames,
            "total_planned_frames": total,
            "delta_frames": delta,
            "target_duration_s": round(self.target_duration_frames / max(1, self.fps), 3),
            "total_planned_s": round(total / max(1, self.fps), 3),
        }

    def plan_hash(self) -> str:
        payload = {
            "production_id": self.production_id,
            "fps": self.fps,
            "target_duration_frames": self.target_duration_frames,
            "provider": self.provider,
            "shots": [s.cinematography_hash() for s in self.shots],
        }
        return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()

    def to_dict(self) -> dict[str, Any]:
        return {
            "production_id": self.production_id,
            "fps": self.fps,
            "target_duration_frames": self.target_duration_frames,
            "total_planned_frames": self.total_planned_frames,
            "duration_budget": self.validate_duration_budget(),
            "provider": self.provider,
            "director_mode": self.director_mode,
            "cinematography_style": self.cinematography_style,
            "intensity_budget_summary": dict(self.intensity_budget_summary),
            "continuity_report": dict(self.continuity_report),
            "plan_hash": self.plan_hash(),
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "shots": [s.to_dict() for s in self.shots],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "CinematicShotPlan":
        return cls(
            production_id=str(data["production_id"]),
            fps=int(data.get("fps", 24)),
            target_duration_frames=int(data.get("target_duration_frames", 5760)),
            provider=str(data.get("provider", "muse_video_default")),
            director_mode=str(data.get("director_mode", "auto")),
            cinematography_style=str(data.get("cinematography_style", "prestige_drama")),
            shots=[CinematicShotSpec.from_dict(s) for s in (data.get("shots") or [])],
            intensity_budget_summary=dict(data.get("intensity_budget_summary") or {}),
            continuity_report=dict(data.get("continuity_report") or {}),
            created_at=str(data.get("created_at") or _utc_now()),
            updated_at=str(data.get("updated_at") or _utc_now()),
        )


@dataclass
class SelectiveInvalidationResult:
    """Tracks exactly which shots need regeneration vs. which approved shots are preserved."""

    invalidated_shot_ids: list[str]
    preserved_shot_ids: list[str]
    invalidated_artifact_ids: list[str]
    preserved_artifact_ids: list[str]
    reason_by_shot: dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def compute_selective_invalidation(
    old_plan: CinematicShotPlan,
    new_plan: CinematicShotPlan,
    *,
    artifact_ids_by_shot: dict[str, list[str]] | None = None,
) -> SelectiveInvalidationResult:
    """Compare two plans and invalidate ONLY shots whose cinematography_hash changed.

    Unrelated approved shots remain intact and do NOT require re-generation.
    """
    old_map = {s.shot_id: s for s in old_plan.shots}
    new_map = {s.shot_id: s for s in new_plan.shots}
    artifacts = artifact_ids_by_shot or {}

    invalidated_shots: list[str] = []
    preserved_shots: list[str] = []
    invalidated_artifacts: list[str] = []
    preserved_artifacts: list[str] = []
    reasons: dict[str, str] = {}

    for sid, new_shot in new_map.items():
        old_shot = old_map.get(sid)
        if old_shot is None:
            invalidated_shots.append(sid)
            reasons[sid] = "new_shot_added"
            invalidated_artifacts.extend(artifacts.get(sid, []))
            continue
        if old_shot.cinematography_hash() != new_shot.cinematography_hash():
            invalidated_shots.append(sid)
            diffs: list[str] = []
            if old_shot.camera_movement.movement_id != new_shot.camera_movement.movement_id:
                diffs.append(
                    f"movement:{old_shot.camera_movement.movement_id}->{new_shot.camera_movement.movement_id}"
                )
            if old_shot.shot_size != new_shot.shot_size:
                diffs.append(f"shot_size:{old_shot.shot_size}->{new_shot.shot_size}")
            if old_shot.camera_level != new_shot.camera_level:
                diffs.append(f"camera_level:{old_shot.camera_level}->{new_shot.camera_level}")
            if old_shot.camera_movement.duration_frames != new_shot.camera_movement.duration_frames:
                diffs.append(
                    f"duration:{old_shot.camera_movement.duration_frames}->{new_shot.camera_movement.duration_frames}"
                )
            reasons[sid] = ", ".join(diffs) if diffs else "cinematography_spec_modified"
            invalidated_artifacts.extend(artifacts.get(sid, []))
        else:
            preserved_shots.append(sid)
            preserved_artifacts.extend(artifacts.get(sid, []))

    return SelectiveInvalidationResult(
        invalidated_shot_ids=invalidated_shots,
        preserved_shot_ids=preserved_shots,
        invalidated_artifact_ids=invalidated_artifacts,
        preserved_artifact_ids=preserved_artifacts,
        reason_by_shot=reasons,
    )
