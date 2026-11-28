"""Phases 2–5 — Speaker Ownership Model, Single-Speaker Planner & Structured Muse Prompt Generator.

Permanently eliminates multi-character lip-sync contamination by:
1. Encoding explicit SpeakerOwnershipSpec metadata on every dialogue & reaction shot.
2. Defaulting dialogue exchanges to single-speaker framing (CU/MCU/OTS) with dedicated
   silent reaction shots and computing a multi-face lip-sync risk score.
3. Generating structured 5-section Muse prompts (Scene Context, Camera, Active Speaker,
   Silent Characters, Technical Constraints) adapted to provider capabilities.
4. Splitting multi-speaker conversations into shot/reverse-shot + reaction sequences
   without duplicating spoken lines or sacrificing essential dialogue/acting.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

from .dialogue_timing import estimate_line_speaking_frames
from .production_contract import (
    CharacterSpec,
    DialogueLineSpec,
    ProductionContract,
    frames_to_seconds,
)

__all__ = [
    "SHOT_TYPES",
    "SILENT_MOUTH_MODES",
    "MuseModelCapabilities",
    "DEFAULT_MUSE_CAPABILITIES",
    "SpeakerOwnershipSpec",
    "SpeakerOwnershipValidationResult",
    "MultiFaceRiskAssessment",
    "PlannedDialogueShot",
    "StructuredMusePrompt",
    "validate_speaker_ownership",
    "validate_consecutive_dialogue_uniqueness",
    "compute_multi_face_risk",
    "build_structured_muse_prompt",
    "plan_dialogue_shots",
    "audit_legacy_story_bible_speaker_isolation",
]

SHOT_TYPES: frozenset[str] = frozenset(
    {
        "SINGLE_SPEAKER",
        "SILENT_REACTION",
        "OFFSCREEN_DIALOGUE",
        "ESTABLISHING_SILENT",
        "MULTI_SPEAKER_APPROVED",
    }
)

SILENT_MOUTH_MODES: frozenset[str] = frozenset({"NONE", "NATURAL_BREATH_ONLY"})


@dataclass(frozen=True)
class MuseModelCapabilities:
    """Explicit capability declaration for a Muse video generation backend."""

    model_name: str = "muse_video_default"
    reliable_multi_speaker_lipsync: bool = False
    max_reliable_visible_faces_during_speech: int = 1
    supports_reference_images: bool = True
    max_reference_images: int = 4
    supports_native_audio: bool = True
    supports_silent_generation: bool = True
    supported_durations_sec: tuple[int, ...] = (6, 8, 10)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


DEFAULT_MUSE_CAPABILITIES = MuseModelCapabilities()


@dataclass
class SpeakerOwnershipSpec:
    """Phase 2 — Explicit speaker ownership metadata attached to every shot."""

    shot_id: str
    shot_type: str = "SINGLE_SPEAKER"
    active_speaker_id: str | None = None
    visible_character_ids: list[str] = field(default_factory=list)
    silent_character_ids: list[str] = field(default_factory=list)
    dialogue_line_ids: list[str] = field(default_factory=list)
    camera_target: str = ""
    speaker_lip_sync_required: bool = True
    silent_character_mouth_motion: str = "NONE"
    speaker_audio_source: str | None = None
    reaction_character: str | None = None
    framing: str = "medium close-up"
    over_the_shoulder_occluded: bool = False
    explicitly_approved_two_shot: bool = False
    use_external_dialogue_track: bool = False
    # P5 Katz multi-character depth staging & Indirection metadata (backward-compatible)
    katz_depth_staged: bool = False
    staging_pattern: str = ""
    staging_position: int | None = None
    indirection_mode: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> SpeakerOwnershipSpec:
        raw_pos = d.get("staging_position")
        return cls(
            shot_id=str(d["shot_id"]),
            shot_type=str(d.get("shot_type") or "SINGLE_SPEAKER"),
            active_speaker_id=d.get("active_speaker_id"),
            visible_character_ids=list(d.get("visible_character_ids") or []),
            silent_character_ids=list(d.get("silent_character_ids") or []),
            dialogue_line_ids=list(d.get("dialogue_line_ids") or []),
            camera_target=str(d.get("camera_target") or ""),
            speaker_lip_sync_required=bool(d.get("speaker_lip_sync_required", False)),
            silent_character_mouth_motion=str(d.get("silent_character_mouth_motion") or "NONE"),
            speaker_audio_source=d.get("speaker_audio_source"),
            reaction_character=d.get("reaction_character"),
            framing=str(d.get("framing") or "medium close-up"),
            over_the_shoulder_occluded=bool(d.get("over_the_shoulder_occluded", False)),
            explicitly_approved_two_shot=bool(d.get("explicitly_approved_two_shot", False)),
            use_external_dialogue_track=bool(d.get("use_external_dialogue_track", False)),
            katz_depth_staged=bool(d.get("katz_depth_staged", False)),
            staging_pattern=str(d.get("staging_pattern") or ""),
            staging_position=(int(raw_pos) if raw_pos is not None and str(raw_pos).strip() != "" else None),
            indirection_mode=str(d.get("indirection_mode") or ""),
        )


@dataclass
class MultiFaceRiskAssessment:
    shot_id: str
    risk_score: float  # 0.0 (safe isolated single speaker) .. 1.0 (severe contamination risk)
    risk_level: str  # LOW | MEDIUM | HIGH | CRITICAL
    visible_face_count: int
    has_active_dialogue: bool
    speaker_count: int
    factors: list[str] = field(default_factory=list)
    recommended_action: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def compute_multi_face_risk(
    spec: SpeakerOwnershipSpec,
    *,
    speaker_count_in_lines: int | None = None,
    capabilities: MuseModelCapabilities = DEFAULT_MUSE_CAPABILITIES,
) -> MultiFaceRiskAssessment:
    """Phase 3 — Compute lip-sync cross-contamination risk score for a dialogue shot."""
    vis_count = len(dict.fromkeys(spec.visible_character_ids))
    has_dialogue = bool(spec.dialogue_line_ids) or (spec.active_speaker_id is not None)
    spk_cnt = (
        speaker_count_in_lines
        if speaker_count_in_lines is not None
        else (1 if spec.active_speaker_id else 0)
    )

    score = 0.0
    factors: list[str] = []

    if not has_dialogue:
        # Silent reaction or establishing shot has low lip-sync cross-contamination risk
        score = 0.05 if vis_count >= 2 else 0.0
        if vis_count >= 2:
            factors.append("silent_multi_character_shot_requires_closed_mouth_check")
        return MultiFaceRiskAssessment(
            shot_id=spec.shot_id,
            risk_score=round(score, 3),
            risk_level="LOW",
            visible_face_count=vis_count,
            has_active_dialogue=False,
            speaker_count=0,
            factors=factors,
            recommended_action="Verify silent mouth discipline during QA.",
        )

    # Multi-speaker in one prompt is CRITICAL unless model proves reliable multi-speaker support
    if spk_cnt >= 2:
        score += 0.70 if not capabilities.reliable_multi_speaker_lipsync else 0.25
        factors.append(f"multiple_speakers_in_single_prompt:{spk_cnt}")

    if spec.shot_type == "OFFSCREEN_DIALOGUE":
        # Speaker is offscreen (Katz Indirection); visible silent listener(s) keep lips completely sealed
        if spec.use_external_dialogue_track or spec.silent_character_mouth_motion == "NONE":
            score += 0.25 if vis_count <= 1 else 0.35
        else:
            score += 0.25 if vis_count == 1 else 0.45
        factors.append("offscreen_dialogue_visible_listener_must_not_lip_sync")
    elif vis_count > capabilities.max_reliable_visible_faces_during_speech:
        extra_faces = vis_count - 1
        if spec.over_the_shoulder_occluded and extra_faces == 1:
            score += 0.20
            factors.append("over_the_shoulder_listener_back_of_head_partially_occluded")
        elif spec.katz_depth_staged and spec.silent_character_mouth_motion == "NONE" and extra_faces <= 2:
            score += 0.22
            factors.append("katz_depth_staged_silent_listeners_3_4_back_occluded")
        else:
            score += min(0.65, 0.45 + 0.15 * (extra_faces - 1))
            factors.append(f"multiple_visible_faces_during_dialogue:{vis_count}")

    framing_low = (spec.framing or "").lower()
    if (
        any(k in framing_low for k in ("two-shot", "three-shot", "wide"))
        and vis_count >= 2
        and not (spec.katz_depth_staged or spec.over_the_shoulder_occluded or spec.shot_type == "OFFSCREEN_DIALOGUE")
    ):
        score += 0.15
        factors.append(f"multi_face_framing:{spec.framing}")

    if spec.silent_character_ids and spec.silent_character_mouth_motion != "NONE":
        score += 0.15
        factors.append("silent_character_mouth_motion_not_locked_to_NONE")

    score = min(1.0, max(0.0, score))
    if score >= 0.75:
        level = "CRITICAL"
        rec = "Split into single-speaker close-ups + dedicated silent reaction shots immediately."
    elif score >= 0.45:
        level = "HIGH"
        rec = "Remove silent listener from frame (CU/MCU on active speaker) or use OTS back-of-head occlusion."
    elif score >= 0.20:
        level = "MEDIUM"
        rec = "Enforce explicit 5-section Muse prompt + mandatory post-gen lip-sync QA."
    else:
        level = "LOW"
        rec = "Optimal isolated single-speaker framing."

    return MultiFaceRiskAssessment(
        shot_id=spec.shot_id,
        risk_score=round(score, 3),
        risk_level=level,
        visible_face_count=vis_count,
        has_active_dialogue=has_dialogue,
        speaker_count=spk_cnt,
        factors=factors,
        recommended_action=rec,
    )


@dataclass
class SpeakerOwnershipValidationResult:
    shot_id: str
    valid: bool
    status: str  # PASS | FAIL | REVIEW_REQUIRED
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    risk: MultiFaceRiskAssessment | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "shot_id": self.shot_id,
            "valid": self.valid,
            "status": self.status,
            "errors": list(self.errors),
            "warnings": list(self.warnings),
            "risk": self.risk.to_dict() if self.risk else None,
        }


def _canon_id(raw: str | None) -> str:
    return str(raw or "").strip().lower()


def validate_speaker_ownership(
    spec: SpeakerOwnershipSpec,
    *,
    character_registry: dict[str, CharacterSpec],
    dialogue_lines_by_id: dict[str, DialogueLineSpec],
    capabilities: MuseModelCapabilities = DEFAULT_MUSE_CAPABILITIES,
) -> SpeakerOwnershipValidationResult:
    """Validate all Phase 2 & Phase 3 speaker ownership invariants for one shot."""
    errors: list[str] = []
    warnings: list[str] = []

    reg_lower = {_canon_id(k): k for k in character_registry.keys()}

    if spec.shot_type not in SHOT_TYPES:
        errors.append(f"Unknown shot_type '{spec.shot_type}'. Allowed: {sorted(SHOT_TYPES)}")

    if spec.silent_character_mouth_motion not in SILENT_MOUTH_MODES:
        errors.append(f"Invalid silent_character_mouth_motion '{spec.silent_character_mouth_motion}'.")

    # 1. Registry validation for every referenced character ID
    for cid in spec.visible_character_ids:
        if _canon_id(cid) not in reg_lower:
            errors.append(f"Unregistered visible_character_id '{cid}'.")
    for cid in spec.silent_character_ids:
        if _canon_id(cid) not in reg_lower:
            errors.append(f"Unregistered silent_character_id '{cid}'.")
    if spec.active_speaker_id is not None and _canon_id(spec.active_speaker_id) not in reg_lower:
        errors.append(f"Unregistered active_speaker_id '{spec.active_speaker_id}'.")
    if spec.reaction_character is not None and _canon_id(spec.reaction_character) not in reg_lower:
        errors.append(f"Unregistered reaction_character '{spec.reaction_character}'.")
    if spec.camera_target and _canon_id(spec.camera_target) not in reg_lower and spec.shot_type != "ESTABLISHING_SILENT":
        errors.append(f"Unregistered camera_target '{spec.camera_target}'.")

    # 2. Dialogue line ownership validation (each spoken line belongs to exactly one speaker)
    speakers_from_lines: list[str] = []
    for lid in spec.dialogue_line_ids:
        ln = dialogue_lines_by_id.get(lid)
        if ln is None:
            errors.append(f"Unknown dialogue_line_id '{lid}' not found in dialogue manifest.")
            continue
        spk_key = _canon_id(ln.speaker_id)
        if spk_key not in reg_lower:
            errors.append(f"Line '{lid}' references unregistered speaker '{ln.speaker_id}'.")
        if spk_key and spk_key not in speakers_from_lines:
            speakers_from_lines.append(spk_key)

    # 3. Shot-type specific invariants
    vis_lower = [_canon_id(c) for c in spec.visible_character_ids]
    sil_lower = [_canon_id(c) for c in spec.silent_character_ids]
    act_lower = _canon_id(spec.active_speaker_id) if spec.active_speaker_id else ""

    if act_lower and act_lower in sil_lower:
        errors.append(f"active_speaker_id '{spec.active_speaker_id}' cannot also be in silent_character_ids.")

    if spec.shot_type == "SINGLE_SPEAKER":
        if not act_lower:
            errors.append("SINGLE_SPEAKER shot must define active_speaker_id.")
        if not spec.dialogue_line_ids:
            errors.append("SINGLE_SPEAKER shot must reference at least one dialogue_line_id.")
        if act_lower and act_lower not in vis_lower:
            errors.append(f"SINGLE_SPEAKER active_speaker_id '{spec.active_speaker_id}' is missing from visible_character_ids.")
        if not spec.speaker_lip_sync_required:
            errors.append("SINGLE_SPEAKER shot must have speaker_lip_sync_required=True.")
        if len(speakers_from_lines) > 1:
            errors.append(
                f"SINGLE_SPEAKER shot cannot contain multiple speakers ({speakers_from_lines}); split into separate shots."
            )
        elif speakers_from_lines and act_lower and speakers_from_lines[0] != act_lower:
            errors.append(
                f"Dialogue line speaker '{speakers_from_lines[0]}' mismatches active_speaker_id '{spec.active_speaker_id}'."
            )
        # Ensure all other visible characters are explicitly declared silent
        for vc in vis_lower:
            if vc != act_lower and vc not in sil_lower:
                errors.append(f"Visible non-speaking character '{vc}' must be listed in silent_character_ids.")

    elif spec.shot_type in ("SILENT_REACTION", "ESTABLISHING_SILENT"):
        if act_lower:
            errors.append(f"{spec.shot_type} shot must have active_speaker_id=None, got '{spec.active_speaker_id}'.")
        if spec.dialogue_line_ids:
            errors.append(f"{spec.shot_type} shot must not contain dialogue_line_ids ({spec.dialogue_line_ids}).")
        if spec.speaker_lip_sync_required:
            errors.append(f"{spec.shot_type} shot must have speaker_lip_sync_required=False.")
        for vc in vis_lower:
            if vc not in sil_lower:
                errors.append(f"Visible character '{vc}' in {spec.shot_type} must be in silent_character_ids.")

    elif spec.shot_type == "OFFSCREEN_DIALOGUE":
        if not act_lower:
            errors.append("OFFSCREEN_DIALOGUE shot must specify active_speaker_id (the offscreen speaker).")
        if act_lower and act_lower in vis_lower:
            errors.append("OFFSCREEN_DIALOGUE active_speaker_id must NOT be in visible_character_ids.")
        if spec.speaker_lip_sync_required:
            errors.append("OFFSCREEN_DIALOGUE must have speaker_lip_sync_required=False (speaker is offscreen).")
        if not spec.dialogue_line_ids:
            errors.append("OFFSCREEN_DIALOGUE must reference dialogue_line_ids.")
        if speakers_from_lines and act_lower and any(s != act_lower for s in speakers_from_lines):
            errors.append(f"OFFSCREEN_DIALOGUE line speaker mismatch: {speakers_from_lines} vs {act_lower}.")
        for vc in vis_lower:
            if vc not in sil_lower:
                errors.append(f"Visible listener '{vc}' in OFFSCREEN_DIALOGUE must be listed in silent_character_ids.")

    elif spec.shot_type == "MULTI_SPEAKER_APPROVED":
        if not spec.explicitly_approved_two_shot or not capabilities.reliable_multi_speaker_lipsync:
            errors.append(
                "MULTI_SPEAKER_APPROVED is forbidden unless BOTH explicitly_approved_two_shot=True "
                "AND the selected Muse model demonstrates reliable_multi_speaker_lipsync=True."
            )

    risk = compute_multi_face_risk(
        spec,
        speaker_count_in_lines=len(speakers_from_lines) if speakers_from_lines else (1 if act_lower else 0),
        capabilities=capabilities,
    )
    if risk.risk_level in ("HIGH", "CRITICAL") and not spec.explicitly_approved_two_shot:
        warnings.append(
            f"Multi-face lip-sync risk is {risk.risk_level} (score={risk.risk_score}): {risk.recommended_action}"
        )

    status = "FAIL" if errors else ("REVIEW_REQUIRED" if warnings else "PASS")
    return SpeakerOwnershipValidationResult(
        shot_id=spec.shot_id,
        valid=len(errors) == 0,
        status=status,
        errors=errors,
        warnings=warnings,
        risk=risk,
    )


def validate_consecutive_dialogue_uniqueness(specs: list[SpeakerOwnershipSpec]) -> dict[str, Any]:
    """Ensure the same spoken dialogue line_id is never duplicated across consecutive shots or reaction shots."""
    duplicates: list[dict[str, Any]] = []
    seen_all: dict[str, str] = {}

    for prev, cur in zip(specs, specs[1:]):
        overlap = sorted(set(prev.dialogue_line_ids) & set(cur.dialogue_line_ids))
        if overlap:
            duplicates.append(
                {
                    "kind": "consecutive_duplicate",
                    "prev_shot_id": prev.shot_id,
                    "curr_shot_id": cur.shot_id,
                    "duplicate_line_ids": overlap,
                }
            )

    for sp in specs:
        for lid in sp.dialogue_line_ids:
            if lid in seen_all and seen_all[lid] != sp.shot_id:
                duplicates.append(
                    {
                        "kind": "global_duplicate",
                        "first_shot_id": seen_all[lid],
                        "duplicate_shot_id": sp.shot_id,
                        "line_id": lid,
                    }
                )
            else:
                seen_all[lid] = sp.shot_id

    return {"ok": len(duplicates) == 0, "duplicates": duplicates}


@dataclass
class StructuredMusePrompt:
    """Phase 4 — Explicit 5-section Muse prompt with attached reference manifest."""

    shot_id: str
    section_a_scene_context: str
    section_b_camera: str
    section_c_active_speaker: str
    section_d_silent_characters: str
    section_e_technical_constraints: str
    full_prompt: str
    attached_reference_paths: list[str]
    risk: MultiFaceRiskAssessment
    capabilities_used: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "shot_id": self.shot_id,
            "section_a_scene_context": self.section_a_scene_context,
            "section_b_camera": self.section_b_camera,
            "section_c_active_speaker": self.section_c_active_speaker,
            "section_d_silent_characters": self.section_d_silent_characters,
            "section_e_technical_constraints": self.section_e_technical_constraints,
            "full_prompt": self.full_prompt,
            "attached_reference_paths": list(self.attached_reference_paths),
            "risk": self.risk.to_dict(),
            "capabilities_used": self.capabilities_used,
        }


def build_structured_muse_prompt(
    spec: SpeakerOwnershipSpec,
    *,
    character_registry: dict[str, CharacterSpec],
    dialogue_lines_by_id: dict[str, DialogueLineSpec],
    scene_context: dict[str, Any],
    duration_sec: float = 8.0,
    camera_movement: str = "locked-off static tripod",
    camera_level: str = "eye-level",
    acting_direction: str = "",
    location_reference_path: str = "",
    prop_reference_paths: list[str] | None = None,
    capabilities: MuseModelCapabilities = DEFAULT_MUSE_CAPABILITIES,
) -> StructuredMusePrompt:
    """Phase 4 — Build a structured 5-section Muse prompt with strict speaker isolation.

    Only attaches reference images for characters that are ACTUALLY visible in this shot
    (preventing Muse from hallucinating an out-of-frame listener's face into the shot!).
    """
    reg_lower = {_canon_id(k): v for k, v in character_registry.items()}

    def _char_label(cid: str) -> str:
        c = reg_lower.get(_canon_id(cid))
        return f"{cid.upper()} ({c.display_name})" if c else cid.upper()

    def _char_voice(cid: str) -> str:
        c = reg_lower.get(_canon_id(cid))
        return (c.voice_profile or "natural clear dramatic voice") if c else "natural clear dramatic voice"

    # Reference asset selection: ONLY visible characters + location + props (bounded by model max_refs)
    attached_refs: list[str] = []
    ref_bindings: list[str] = []
    for cid in spec.visible_character_ids:
        c = reg_lower.get(_canon_id(cid))
        if c and c.reference_asset_path:
            attached_refs.append(c.reference_asset_path)
            ref_bindings.append(f"Image {len(attached_refs)} = {_char_label(cid)} visual identity & wardrobe")
    if location_reference_path:
        attached_refs.append(location_reference_path)
        ref_bindings.append(f"Image {len(attached_refs)} = location setting reference")
    for ppath in prop_reference_paths or []:
        if ppath and len(attached_refs) < capabilities.max_reference_images:
            attached_refs.append(ppath)
            ref_bindings.append(f"Image {len(attached_refs)} = hero prop reference")
    attached_refs = attached_refs[: capabilities.max_reference_images]

    # Section A: Scene Context
    loc_name = str(scene_context.get("location") or "consistent interior film set")
    tod = str(scene_context.get("time_of_day") or "DAY")
    atmosphere = str(scene_context.get("atmosphere") or "photorealistic 35mm cinematic lighting")
    continuity = str(scene_context.get("continuity") or "strict visual, wardrobe, and lighting continuity with previous shot")
    sec_a = (
        f"A. SCENE CONTEXT\n"
        f"Location: {loc_name} ({tod}).\n"
        f"Atmosphere: {atmosphere}.\n"
        f"Continuity: {continuity}."
    )

    # Section B: Camera
    target_label = _char_label(spec.camera_target) if spec.camera_target else "scene composition"
    katz_tag = ""
    if spec.staging_pattern or spec.staging_position is not None:
        bits = []
        if spec.staging_pattern:
            bits.append(f"Katz {spec.staging_pattern}-pattern")
        if spec.staging_position is not None:
            bits.append(f"Pos {spec.staging_position}")
        katz_tag = f" [{' / '.join(bits)}]"

    if spec.shot_type == "SINGLE_SPEAKER":
        if len(spec.visible_character_ids) == 1:
            vis_note = f"Single-speaker isolated framing focused exclusively on {target_label}; listening character kept out of frame."
        elif spec.over_the_shoulder_occluded and not spec.katz_depth_staged:
            vis_note = (
                f"Dirty Over-the-Shoulder framing{katz_tag} focused on {target_label} "
                f"(foreground listener seen strictly from behind shoulder/head, mouth and jaw occluded)."
            )
        elif spec.katz_depth_staged:
            vis_note = (
                f"Katz Depth-Staged Multi-Character framing{katz_tag} focused on {target_label}; "
                f"silent co-present character(s) staged 3/4-back or depth-separated with mouths occluded/strictly closed."
            )
        else:
            vis_note = f"Framing focused on {target_label}; secondary character remains strictly silent in background/edge."
    elif spec.shot_type == "OFFSCREEN_DIALOGUE":
        vis_note = (
            f"Katz Indirection (OFFSCREEN_DIALOGUE){katz_tag} holding on silent listener framing focused on {target_label}; "
            f"NO speaking character face in frame (zero on-camera speaking faces; strict mouth-closed lock on visible listener)."
        )
    elif spec.shot_type == "SILENT_REACTION":
        vis_note = f"Silent listener reaction framing focused on {target_label}; NO speaking character face in frame."
    else:
        vis_note = f"Multi-character staging framing{katz_tag} focused on {target_label}."

    sec_b = (
        f"B. CAMERA\n"
        f"Shot Type: {spec.shot_type} ({spec.framing}).\n"
        f"Camera Level & Movement: {camera_level}, {camera_movement}, single unbroken continuous shot (no cuts).\n"
        f"Camera Target: {target_label}. {vis_note}"
    )

    # Section C: Active Speaker
    lines = [dialogue_lines_by_id[lid] for lid in spec.dialogue_line_ids if lid in dialogue_lines_by_id]
    if spec.shot_type == "SINGLE_SPEAKER" and spec.active_speaker_id:
        spk_id = spec.active_speaker_id.upper()
        spk_label = _char_label(spec.active_speaker_id)
        exact_text = " ".join(l.approved_text.strip() for l in lines)
        emotion = ", ".join(dict.fromkeys(l.emotion for l in lines if l.emotion)) or "dramatic"
        voice_note = _char_voice(spec.active_speaker_id)
        act_dir = acting_direction or "expressive natural facial acting aligned with spoken cadence"
        sec_c = (
            f"C. ACTIVE SPEAKER\n"
            f"ACTIVE SPEAKER: {spk_id} ONLY ({spk_label}).\n"
            f"Voice & Emotion: {voice_note}; vocal emotion: {emotion}.\n"
            f"Acting Direction: {act_dir}.\n"
            f"{spk_id} speaks the following exact line:\n"
            f"\"{exact_text}\"\n"
            f"{spk_id} is the only character permitted to articulate speech."
        )
    elif spec.shot_type == "OFFSCREEN_DIALOGUE" and spec.active_speaker_id:
        spk_id = spec.active_speaker_id.upper()
        exact_text = " ".join(l.approved_text.strip() for l in lines)
        if spec.use_external_dialogue_track:
            audio_note = (
                f"External dialogue track ({spec.speaker_audio_source or ','.join(spec.dialogue_line_ids)}) will be overlaid in editing. "
                f"Generate ZERO spoken audio in this clip; room tone only."
            )
        else:
            audio_note = (
                f"Offscreen voice of {spk_id} speaks: \"{exact_text}\". "
                f"Visible characters MUST NOT lip-sync to the offscreen voice."
            )
        sec_c = (
            f"C. ACTIVE SPEAKER\n"
            f"ACTIVE SPEAKER: {spk_id} (OFFSCREEN — NOT VISIBLE IN FRAME).\n"
            f"{audio_note}"
        )
    else:
        sec_c = (
            f"C. ACTIVE SPEAKER\n"
            f"ACTIVE SPEAKER: NONE (SILENT SHOT — ZERO SPOKEN DIALOGUE).\n"
            f"NO character speaks. Generate natural room tone and subtle diegetic foley only."
        )

    # Section D: Silent Characters
    if spec.silent_character_ids:
        sil_lines: list[str] = []
        for sid in spec.silent_character_ids:
            sid_u = sid.upper()
            slabel = _char_label(sid)
            sil_lines.append(
                f"{sid_u} ({slabel}) listens silently. Lips remain completely closed (silent_character_mouth_motion={spec.silent_character_mouth_motion}). "
                f"Reacts strictly with eyes, micro-expressions, breathing, and posture — NEVER speaks or articulates words."
            )
        sec_d = "D. SILENT CHARACTERS\n" + "\n".join(sil_lines)
    else:
        sec_d = (
            "D. SILENT CHARACTERS\n"
            "No other characters visible in frame (isolated single-subject composition)."
        )

    # Section E: Technical Constraints
    audio_expectation = (
        "Silent room tone and diegetic foley ONLY; ZERO generated speech."
        if (spec.shot_type in ("SILENT_REACTION", "ESTABLISHING_SILENT") or spec.use_external_dialogue_track)
        else "Clean native spoken dialogue for ACTIVE SPEAKER only, diegetic room tone, NO background music."
    )
    ref_clause = "; ".join(ref_bindings) if ref_bindings else "Maintain approved character and location reference consistency."
    sec_e = (
        f"E. TECHNICAL CONSTRAINTS\n"
        f"Target Duration: {duration_sec:.1f}s (model={capabilities.model_name}).\n"
        f"Reference Bindings: {ref_clause}.\n"
        f"Audio Expectation: {audio_expectation}\n"
        f"NO SECOND SPEAKER.\n"
        f"NO DUPLICATE LIP SYNCHRONIZATION.\n"
        f"NO BACKGROUND CHARACTER SPEECH.\n"
        f"NO burned-in subtitles, NO on-screen text, NO watermarks."
    )

    full_prompt = "\n\n".join([sec_a, sec_b, sec_c, sec_d, sec_e])
    risk = compute_multi_face_risk(spec, capabilities=capabilities)

    return StructuredMusePrompt(
        shot_id=spec.shot_id,
        section_a_scene_context=sec_a,
        section_b_camera=sec_b,
        section_c_active_speaker=sec_c,
        section_d_silent_characters=sec_d,
        section_e_technical_constraints=sec_e,
        full_prompt=full_prompt,
        attached_reference_paths=attached_refs,
        risk=risk,
        capabilities_used=capabilities.model_name,
    )


@dataclass
class PlannedDialogueShot:
    shot_id: str
    scene_id: str
    order_index: int
    estimated_duration_frames: int
    ownership: SpeakerOwnershipSpec
    muse_prompt: StructuredMusePrompt

    def to_dict(self) -> dict[str, Any]:
        return {
            "shot_id": self.shot_id,
            "scene_id": self.scene_id,
            "order_index": self.order_index,
            "estimated_duration_frames": self.estimated_duration_frames,
            "ownership": self.ownership.to_dict(),
            "muse_prompt": self.muse_prompt.to_dict(),
        }


def plan_dialogue_shots(
    dialogue_lines: list[DialogueLineSpec],
    *,
    character_registry: dict[str, CharacterSpec],
    scene_context: dict[str, Any],
    fps_num: int = 24,
    fps_den: int = 1,
    base_wpm: float = 145.0,
    insert_listener_reactions: bool = True,
    reaction_duration_frames: int = 48,  # 2.0s silent reaction beat
    location_reference_path: str = "",
    capabilities: MuseModelCapabilities = DEFAULT_MUSE_CAPABILITIES,
    use_external_dialogue_track: bool = False,
    framing_mode: str = "isolated",  # isolated (legacy default) | katz_balanced
    enable_katz_staging: bool = False,
) -> list[PlannedDialogueShot]:
    """Phase 5 + P5 Katz Staging — Convert a dialogue sequence into FM-18-safe shots.

    - `framing_mode="isolated"` (default for full backward compatibility):
      Produces strict single-speaker CU/MCU + dedicated SILENT_REACTION shots.
    - `framing_mode="katz_balanced"` or `enable_katz_staging=True`:
      Elevates Dirty OTS (`over_the_shoulder_occluded=True`), Depth-Staged Two-Shot/Three-Shot
      (`katz_depth_staged=True`, Katz A/I/L + Pos 4-10), and Katz Indirection (`OFFSCREEN_DIALOGUE`)
      as first-class planning modes alternating cleanly with single MCU/CU punctuation on a
      locked-off static tripod baseline — >= 50% multi-character / Indirection coverage with
      0 FM-18 lip-sync violations and 0 duplicated spoken lines.
    """
    if not dialogue_lines:
        return []

    use_katz = bool(enable_katz_staging or str(framing_mode or "isolated").strip().lower() in {"katz_balanced", "katz", "multi_char"})

    reg_lower = {_canon_id(k): k for k in character_registry.keys()}
    lines_by_id = {ln.line_id: ln for ln in dialogue_lines}
    sorted_lines = sorted(dialogue_lines, key=lambda l: l.order_index)

    # Identify scene participants to pair speakers with listeners for reaction & multi-char shots
    participants: list[str] = []
    for ln in sorted_lines:
        spk = _canon_id(ln.speaker_id)
        if spk not in reg_lower:
            raise ValueError(f"Line '{ln.line_id}' references unregistered speaker '{ln.speaker_id}'.")
        if spk not in participants:
            participants.append(spk)

    planned: list[PlannedDialogueShot] = []
    shot_counter = 0

    for idx, ln in enumerate(sorted_lines):
        spk_id = reg_lower[_canon_id(ln.speaker_id)]
        # Determine primary listener (next speaker if different, otherwise first other participant)
        next_spk = reg_lower[_canon_id(sorted_lines[idx + 1].speaker_id)] if idx + 1 < len(sorted_lines) else None
        if next_spk and _canon_id(next_spk) != _canon_id(spk_id):
            listener_id = next_spk
        else:
            others = [reg_lower[p] for p in participants if p != _canon_id(spk_id)]
            listener_id = others[0] if others else None
        other_participants = [reg_lower[p].upper() for p in participants if p != _canon_id(spk_id)]

        # Speech duration calculated from full approved text (never truncating dialogue!)
        est_frames = estimate_line_speaking_frames(
            ln.approved_text,
            fps_num=fps_num,
            fps_den=fps_den,
            base_wpm=base_wpm,
            emotion=ln.emotion,
            dramatic_pause_after_frames=ln.dramatic_pause_after_frames,
        )
        # Add breath cushion (12 frames = 0.5s) and minimum cinematic hold (48 frames = 2.0s)
        shot_frames = max(48, est_frames + 12)
        shot_counter += 1
        sc_prefix = ln.scene_id.upper()
        spk_shot_id = f"{sc_prefix}_SH{shot_counter:03d}"

        if use_katz and listener_id is not None and len(participants) >= 2:
            slot = idx % 4
            if slot == 0:
                # 1. Dirty OTS (FG listener back-of-head/shoulder occluded, BG speaker unoccluded)
                spk_spec = SpeakerOwnershipSpec(
                    shot_id=spk_shot_id,
                    shot_type="SINGLE_SPEAKER",
                    active_speaker_id=spk_id.upper(),
                    visible_character_ids=[spk_id.upper(), listener_id.upper()],
                    silent_character_ids=[listener_id.upper()],
                    dialogue_line_ids=[ln.line_id],
                    camera_target=spk_id.upper(),
                    speaker_lip_sync_required=True,
                    silent_character_mouth_motion="NONE",
                    speaker_audio_source=ln.line_id,
                    reaction_character=listener_id.upper(),
                    framing="dirty over-the-shoulder medium close-up",
                    over_the_shoulder_occluded=True,
                    katz_depth_staged=False,
                    staging_pattern="A",
                    staging_position=6,
                    use_external_dialogue_track=use_external_dialogue_track,
                )
            elif slot == 2:
                # 2. Depth-Staged Two-Shot / Three-Shot (Katz A/I/L + Pos 4-9, silent co-present 3/4-back)
                vis_depth = [spk_id.upper()] + other_participants[:2]
                sil_depth = list(other_participants[:2])
                is_three = len(vis_depth) >= 3
                spk_spec = SpeakerOwnershipSpec(
                    shot_id=spk_shot_id,
                    shot_type="SINGLE_SPEAKER",
                    active_speaker_id=spk_id.upper(),
                    visible_character_ids=vis_depth,
                    silent_character_ids=sil_depth,
                    dialogue_line_ids=[ln.line_id],
                    camera_target=spk_id.upper(),
                    speaker_lip_sync_required=True,
                    silent_character_mouth_motion="NONE",
                    speaker_audio_source=ln.line_id,
                    reaction_character=listener_id.upper(),
                    framing="depth-staged three-shot" if is_three else "depth-staged two-shot",
                    over_the_shoulder_occluded=True,
                    katz_depth_staged=True,
                    staging_pattern="L" if is_three else "I",
                    staging_position=9 if is_three else 4,
                    use_external_dialogue_track=use_external_dialogue_track,
                )
            elif slot == 3:
                # 3. Katz Indirection (OFFSCREEN_DIALOGUE over silent listener / 2-shot)
                vis_ind = other_participants[:2] if len(other_participants) >= 2 else [listener_id.upper()]
                spk_spec = SpeakerOwnershipSpec(
                    shot_id=spk_shot_id,
                    shot_type="OFFSCREEN_DIALOGUE",
                    active_speaker_id=spk_id.upper(),
                    visible_character_ids=vis_ind,
                    silent_character_ids=list(vis_ind),
                    dialogue_line_ids=[ln.line_id],
                    camera_target=listener_id.upper(),
                    speaker_lip_sync_required=False,
                    silent_character_mouth_motion="NONE",
                    speaker_audio_source=ln.line_id,
                    reaction_character=listener_id.upper(),
                    framing="indirection silent two-shot" if len(vis_ind) >= 2 else "indirection silent listener reaction",
                    over_the_shoulder_occluded=False,
                    katz_depth_staged=len(vis_ind) >= 2,
                    staging_pattern="A",
                    staging_position=6,
                    indirection_mode="offscreen_speaker_on_listener",
                    use_external_dialogue_track=use_external_dialogue_track,
                )
            else:
                # 4. Earned Single-Speaker Punctuation (MCU/CU)
                framing = "close-up" if len(ln.approved_text.split()) <= 18 else "medium close-up"
                spk_spec = SpeakerOwnershipSpec(
                    shot_id=spk_shot_id,
                    shot_type="SINGLE_SPEAKER",
                    active_speaker_id=spk_id.upper(),
                    visible_character_ids=[spk_id.upper()],
                    silent_character_ids=[],
                    dialogue_line_ids=[ln.line_id],
                    camera_target=spk_id.upper(),
                    speaker_lip_sync_required=True,
                    silent_character_mouth_motion="NONE",
                    speaker_audio_source=ln.line_id,
                    reaction_character=listener_id.upper(),
                    framing=framing,
                    staging_pattern="A",
                    staging_position=1,
                    use_external_dialogue_track=use_external_dialogue_track,
                )
        else:
            framing = "close-up" if len(ln.approved_text.split()) <= 18 else "medium close-up"
            spk_spec = SpeakerOwnershipSpec(
                shot_id=spk_shot_id,
                shot_type="SINGLE_SPEAKER",
                active_speaker_id=spk_id.upper(),
                visible_character_ids=[spk_id.upper()],
                silent_character_ids=[],
                dialogue_line_ids=[ln.line_id],
                camera_target=spk_id.upper(),
                speaker_lip_sync_required=True,
                silent_character_mouth_motion="NONE",
                speaker_audio_source=ln.line_id,
                reaction_character=listener_id.upper() if listener_id else None,
                framing=framing,
                use_external_dialogue_track=use_external_dialogue_track,
            )

        spk_prompt = build_structured_muse_prompt(
            spk_spec,
            character_registry=character_registry,
            dialogue_lines_by_id=lines_by_id,
            scene_context=scene_context,
            duration_sec=frames_to_seconds(shot_frames, fps_num, fps_den),
            camera_movement="locked-off static tripod",
            location_reference_path=location_reference_path,
            capabilities=capabilities,
        )
        planned.append(
            PlannedDialogueShot(
                shot_id=spk_shot_id,
                scene_id=ln.scene_id,
                order_index=shot_counter,
                estimated_duration_frames=shot_frames,
                ownership=spk_spec,
                muse_prompt=spk_prompt,
            )
        )

        # Insert dedicated SILENT_REACTION shot on speaker handoff or emotional beat
        # (Skip redundant standalone reaction if current shot was already OFFSCREEN_DIALOGUE on listener)
        is_turn_change = (next_spk is not None and _canon_id(next_spk) != _canon_id(spk_id)) or (idx == len(sorted_lines) - 1)
        if insert_listener_reactions and listener_id and is_turn_change and spk_spec.shot_type != "OFFSCREEN_DIALOGUE":
            shot_counter += 1
            reac_shot_id = f"{sc_prefix}_SH{shot_counter:03d}"
            reac_vis = (
                [listener_id.upper(), spk_id.upper()]
                if (use_katz and len(participants) >= 2 and (idx % 2 == 1 or idx == len(sorted_lines) - 1))
                else [listener_id.upper()]
            )
            reac_spec = SpeakerOwnershipSpec(
                shot_id=reac_shot_id,
                shot_type="SILENT_REACTION",
                active_speaker_id=None,
                visible_character_ids=reac_vis,
                silent_character_ids=list(reac_vis),
                dialogue_line_ids=[],  # NEVER duplicate spoken line across reaction shot!
                camera_target=listener_id.upper(),
                speaker_lip_sync_required=False,
                silent_character_mouth_motion="NONE",
                speaker_audio_source=None,
                reaction_character=listener_id.upper(),
                framing="silent two-shot reaction" if len(reac_vis) >= 2 else "close-up reaction",
                katz_depth_staged=len(reac_vis) >= 2,
                use_external_dialogue_track=use_external_dialogue_track,
            )
            reac_prompt = build_structured_muse_prompt(
                reac_spec,
                character_registry=character_registry,
                dialogue_lines_by_id=lines_by_id,
                scene_context=scene_context,
                duration_sec=frames_to_seconds(reaction_duration_frames, fps_num, fps_den),
                camera_movement="locked-off static tripod",
                acting_direction=f"Silent emotional reaction to {spk_id.upper()}'s statement; lips remain closed.",
                location_reference_path=location_reference_path,
                capabilities=capabilities,
            )
            planned.append(
                PlannedDialogueShot(
                    shot_id=reac_shot_id,
                    scene_id=ln.scene_id,
                    order_index=shot_counter,
                    estimated_duration_frames=reaction_duration_frames,
                    ownership=reac_spec,
                    muse_prompt=reac_prompt,
                )
            )

    return planned


def audit_legacy_story_bible_speaker_isolation(
    contract: ProductionContract,
    *,
    capabilities: MuseModelCapabilities = DEFAULT_MUSE_CAPABILITIES,
) -> dict[str, Any]:
    """Read-only diagnostic identifying every shot in a legacy contract that must be flagged or restructured."""
    lines_by_id = {l.line_id: l for l in contract.approved_dialogue_manifest}
    flagged_shots: list[dict[str, Any]] = []
    clean_shots: list[str] = []

    for sh in contract.shots:
        sh_lines = [lines_by_id[lid] for lid in sh.dialogue_line_ids if lid in lines_by_id]
        speakers = list(dict.fromkeys(_canon_id(l.speaker_id) for l in sh_lines if l.speaker_id))
        vis_chars = list(dict.fromkeys(_canon_id(c) for c in sh.character_ids))
        silent_chars = [c for c in vis_chars if c not in speakers]

        if len(speakers) >= 2:
            stype = "MULTI_SPEAKER_APPROVED"
            active = speakers[0].upper()
        elif len(speakers) == 1 and speakers[0] not in vis_chars:
            stype = "OFFSCREEN_DIALOGUE"
            active = speakers[0].upper()
        elif len(speakers) == 1:
            stype = "SINGLE_SPEAKER"
            active = speakers[0].upper()
        else:
            stype = "SILENT_REACTION"
            active = None

        framing_low = str(sh.framing or "").strip().lower()
        is_explicit_katz_ots = any(
            tok in framing_low
            for tok in ("dirty over-the-shoulder", "dirty ots", "shoulder-occluded", "back-of-head", "mouth occluded")
        )
        is_explicit_katz_depth = any(
            tok in framing_low
            for tok in ("depth-staged", "katz depth", "3/4-back", "katz two-shot", "katz three-shot")
        )
        is_explicit_katz_indirection = (
            stype == "OFFSCREEN_DIALOGUE"
            and (len(vis_chars) <= 1 or "indirection" in framing_low or "katz" in framing_low)
        )

        spec = SpeakerOwnershipSpec(
            shot_id=sh.shot_id,
            shot_type=stype,
            active_speaker_id=active,
            visible_character_ids=[c.upper() for c in vis_chars],
            silent_character_ids=[c.upper() for c in silent_chars],
            dialogue_line_ids=list(sh.dialogue_line_ids),
            camera_target=(active or (vis_chars[0].upper() if vis_chars else "")),
            speaker_lip_sync_required=(stype == "SINGLE_SPEAKER"),
            silent_character_mouth_motion="NONE",
            framing=sh.framing or "medium shot",
            over_the_shoulder_occluded=(
                is_explicit_katz_ots
                or is_explicit_katz_depth
                or ("over-the-shoulder" in framing_low)
            ),
            katz_depth_staged=is_explicit_katz_depth,
            explicitly_approved_two_shot=False,
        )
        risk = compute_multi_face_risk(spec, speaker_count_in_lines=len(speakers), capabilities=capabilities)
        val = validate_speaker_ownership(
            spec,
            character_registry=contract.character_registry,
            dialogue_lines_by_id=lines_by_id,
            capabilities=capabilities,
        )

        # P5.5 F-H3: Exempt valid FM-18-safe Katz Dirty OTS / Depth Two-Shot / Three-Shot / Indirection
        # while still flagging unoccluded legacy multi-face shots (preserving legacy 28/3 LWG audit)!
        is_valid_katz_exempt = bool(
            val.valid
            and risk.risk_level in ("LOW", "MEDIUM")
            and len(speakers) <= 1
            and (is_explicit_katz_ots or is_explicit_katz_depth or is_explicit_katz_indirection)
        )

        if (
            not is_valid_katz_exempt
            and (
                not val.valid
                or risk.risk_level in ("HIGH", "CRITICAL")
                or len(speakers) >= 2
                or (len(vis_chars) >= 2 and len(speakers) == 1)
            )
        ):
            action = (
                f"RESTRUCTURE: Split {len(speakers)}-speaker exchange into {len(sh_lines)} single-speaker shot(s) + silent reactions"
                if len(speakers) >= 2
                else f"ISOLATE: Remove silent listener(s) {silent_chars} from frame (CU/MCU on {active}) + dedicated reaction shot"
            )
            flagged_shots.append(
                {
                    "shot_id": sh.shot_id,
                    "shot_num": sh.shot_num,
                    "scene_id": sh.scene_id,
                    "visible_characters": vis_chars,
                    "speakers": speakers,
                    "silent_characters": silent_chars,
                    "framing": sh.framing,
                    "risk_score": risk.risk_score,
                    "risk_level": risk.risk_level,
                    "validation_status": val.status,
                    "recommended_restructure": action,
                }
            )
        else:
            clean_shots.append(sh.shot_id)

    return {
        "production_id": contract.production_id,
        "total_shots": len(contract.shots),
        "flagged_count": len(flagged_shots),
        "clean_count": len(clean_shots),
        "flagged_shots": flagged_shots,
        "clean_shots": clean_shots,
    }
