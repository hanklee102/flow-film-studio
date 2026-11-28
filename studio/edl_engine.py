"""Phase 5 & Phase 8 — Frame-Accurate Multi-Track Edit Decision List (EDL) Engine.

Implements an OTIO-compatible, signed timeline abstraction using integer frames.
Decouples raw generated media duration from approved timeline duration, trims
only classified TECHNICAL_PADDING while strictly protecting spoken words,
reaction shots, intentional DRAMATIC_PAUSE beats, ACTION_BEAT spans, and scene
transitions. Derives music duration and aligned subtitles directly from the
validated EDL.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import re
import textwrap
from typing import Any

from .artifact_registry import ArtifactRecord
from .production_contract import (
    ProductionContract,
    frames_to_seconds,
    seconds_to_frames,
)

__all__ = [
    "TRACK_IDS",
    "PAUSE_TYPES",
    "EDIT_TRANSITION_KINDS",
    "TransitionSpec",
    "PauseSpan",
    "TimelineItem",
    "Track",
    "TimelineFeasibilityReport",
    "EditDecisionList",
    "ShotMediaTimingInput",
    "plan_adaptive_rhythm_trimming",
    "build_edl_from_contract",
    "apply_cinematography_plan_to_edl",
    "apply_cinematic_rhythm_and_jl_cuts",
    "generate_subtitles_from_edl",
    "validate_subtitles_against_edl",
    "format_srt_from_frames",
]

TRACK_IDS: tuple[str, ...] = (
    "picture",
    "dialogue",
    "room_tone",
    "sfx",
    "music",
    "subtitles",
)

PAUSE_TYPES: frozenset[str] = frozenset(
    {"TECHNICAL_PADDING", "DRAMATIC_PAUSE", "ACTION_BEAT", "SCENE_TRANSITION"}
)

EDIT_TRANSITION_KINDS: frozenset[str] = frozenset(
    {
        "cut",
        "crossfade",
        "dip_to_black",
        "fade_out",
        "j_cut",
        "l_cut",
        "reaction_insert",
        "match_cut",
        "motion_matched_cut",
        "whip_pan_transition",
        "object_wipe",
        "controlled_push_in",
        # P5 Katz editorial continuity & transition vocabulary
        "soft_cut",
        "dissolve",
        "match_dissolve",
        "action_wipe",
        "overlap_action",
        "graphic_match",
        "spatial_match",
    }
)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass(frozen=True)
class TransitionSpec:
    kind: str = "cut"  # see EDIT_TRANSITION_KINDS
    duration_frames: int = 0
    audio_offset_frames: int = 0  # negative for J-cut pre-lap, positive for L-cut carry-over
    prefer_in_editing: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class PauseSpan:
    """Explicit classification of a non-speech interval within a source clip."""

    start_frame: int
    end_frame: int
    classification: str  # TECHNICAL_PADDING | DRAMATIC_PAUSE | ACTION_BEAT | SCENE_TRANSITION
    reason: str = ""

    def __post_init__(self) -> None:
        if self.classification not in PAUSE_TYPES:
            raise ValueError(f"Unknown pause classification '{self.classification}'. Allowed: {sorted(PAUSE_TYPES)}")
        if self.start_frame < 0 or self.end_frame < self.start_frame:
            raise ValueError(f"Invalid pause span [{self.start_frame}, {self.end_frame}]")

    @property
    def duration_frames(self) -> int:
        return self.end_frame - self.start_frame

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class TimelineItem:
    item_id: str
    shot_id: str
    source_asset_id: str
    source_path: str
    source_in_frame: int
    source_out_frame: int
    timeline_start_frame: int
    timeline_duration_frames: int
    track_id: str
    dialogue_line_ids: list[str] = field(default_factory=list)
    transition_in: TransitionSpec = field(default_factory=TransitionSpec)
    transition_out: TransitionSpec = field(default_factory=TransitionSpec)
    pause_classifications: list[PauseSpan] = field(default_factory=list)
    visual_continuity_constraints: dict[str, Any] = field(default_factory=dict)
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def timeline_end_frame(self) -> int:
        return self.timeline_start_frame + self.timeline_duration_frames

    def to_dict(self) -> dict[str, Any]:
        return {
            "item_id": self.item_id,
            "shot_id": self.shot_id,
            "source_asset_id": self.source_asset_id,
            "source_path": self.source_path,
            "source_in_frame": self.source_in_frame,
            "source_out_frame": self.source_out_frame,
            "timeline_start_frame": self.timeline_start_frame,
            "timeline_duration_frames": self.timeline_duration_frames,
            "track_id": self.track_id,
            "dialogue_line_ids": list(self.dialogue_line_ids),
            "transition_in": self.transition_in.to_dict(),
            "transition_out": self.transition_out.to_dict(),
            "pause_classifications": [p.to_dict() for p in self.pause_classifications],
            "visual_continuity_constraints": dict(self.visual_continuity_constraints),
            "metadata": dict(self.metadata),
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> TimelineItem:
        return cls(
            item_id=str(d["item_id"]),
            shot_id=str(d["shot_id"]),
            source_asset_id=str(d["source_asset_id"]),
            source_path=str(d.get("source_path") or ""),
            source_in_frame=int(d["source_in_frame"]),
            source_out_frame=int(d["source_out_frame"]),
            timeline_start_frame=int(d["timeline_start_frame"]),
            timeline_duration_frames=int(d["timeline_duration_frames"]),
            track_id=str(d["track_id"]),
            dialogue_line_ids=list(d.get("dialogue_line_ids") or []),
            transition_in=TransitionSpec(**(d.get("transition_in") or {})),
            transition_out=TransitionSpec(**(d.get("transition_out") or {})),
            pause_classifications=[PauseSpan(**p) for p in (d.get("pause_classifications") or [])],
            visual_continuity_constraints=dict(d.get("visual_continuity_constraints") or {}),
            metadata=dict(d.get("metadata") or {}),
        )


@dataclass
class Track:
    track_id: str
    kind: str  # video | audio | subtitle
    items: list[TimelineItem] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "track_id": self.track_id,
            "kind": self.kind,
            "items": [it.to_dict() for it in self.items],
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> Track:
        return cls(
            track_id=str(d["track_id"]),
            kind=str(d["kind"]),
            items=[TimelineItem.from_dict(x) for x in (d.get("items") or [])],
        )


@dataclass
class TimelineFeasibilityReport:
    status: str  # PASS | REVIEW_REQUIRED | FAIL
    target_duration_frames: int
    tolerance_frames: int
    raw_total_frames: int
    trimmed_total_frames: int
    technical_padding_trimmed_frames: int
    protected_pause_frames_preserved: int
    delta_frames: int
    reasons: list[str] = field(default_factory=list)
    recommendations: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class EditDecisionList:
    """OTIO-compatible, cryptographically signed multi-track timeline specification."""

    production_id: str
    contract_version: str
    contract_hash: str
    edl_version: str = "4.0.0"
    fps_num: int = 24
    fps_den: int = 1
    tracks: dict[str, Track] = field(default_factory=dict)
    feasibility: TimelineFeasibilityReport | None = None
    created_at: str = field(default_factory=_utc_now)
    edl_signature: str = ""

    @property
    def total_duration_frames(self) -> int:
        pic = self.tracks.get("picture")
        if not pic or not pic.items:
            return 0
        return max(it.timeline_end_frame for it in pic.items)

    @property
    def total_duration_sec(self) -> float:
        return frames_to_seconds(self.total_duration_frames, self.fps_num, self.fps_den)

    def _unsigned_payload(self) -> dict[str, Any]:
        return {
            "production_id": self.production_id,
            "contract_version": self.contract_version,
            "contract_hash": self.contract_hash,
            "edl_version": self.edl_version,
            "fps_num": self.fps_num,
            "fps_den": self.fps_den,
            "tracks": {k: v.to_dict() for k, v in sorted(self.tracks.items())},
            "feasibility": self.feasibility.to_dict() if self.feasibility else None,
        }

    def sign(self) -> str:
        payload = json.dumps(self._unsigned_payload(), sort_keys=True, ensure_ascii=False, separators=(",", ":"))
        self.edl_signature = hashlib.sha256(payload.encode("utf-8")).hexdigest()
        return self.edl_signature

    def verify_signature(self) -> bool:
        if not self.edl_signature:
            return False
        payload = json.dumps(self._unsigned_payload(), sort_keys=True, ensure_ascii=False, separators=(",", ":"))
        expected = hashlib.sha256(payload.encode("utf-8")).hexdigest()
        return self.edl_signature == expected

    def to_dict(self) -> dict[str, Any]:
        d = self._unsigned_payload()
        d["created_at"] = self.created_at
        d["edl_signature"] = self.edl_signature
        d["total_duration_frames"] = self.total_duration_frames
        return d

    def save(self, path: Path | str) -> Path:
        if not self.edl_signature:
            self.sign()
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(self.to_dict(), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        return p

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> EditDecisionList:
        tracks = {k: Track.from_dict(v) for k, v in (d.get("tracks") or {}).items()}
        feas_raw = d.get("feasibility")
        feas = TimelineFeasibilityReport(**feas_raw) if isinstance(feas_raw, dict) else None
        return cls(
            production_id=str(d["production_id"]),
            contract_version=str(d.get("contract_version") or "4.0.0"),
            contract_hash=str(d.get("contract_hash") or ""),
            edl_version=str(d.get("edl_version") or "4.0.0"),
            fps_num=int(d.get("fps_num", 24)),
            fps_den=int(d.get("fps_den", 1)),
            tracks=tracks,
            feasibility=feas,
            created_at=str(d.get("created_at") or _utc_now()),
            edl_signature=str(d.get("edl_signature") or ""),
        )

    @classmethod
    def load(cls, path: Path | str) -> EditDecisionList:
        return cls.from_dict(json.loads(Path(path).read_text(encoding="utf-8")))


@dataclass
class ShotMediaTimingInput:
    """Measured media boundaries & pause annotations for one approved shot asset."""

    shot_id: str
    asset: ArtifactRecord
    speech_start_frame: int | None = None
    speech_end_frame: int | None = None
    pauses: list[PauseSpan] = field(default_factory=list)
    transition_in: TransitionSpec = field(default_factory=TransitionSpec)
    transition_out: TransitionSpec = field(default_factory=TransitionSpec)
    external_dialogue_audio_path: str = ""


def _compute_protected_bounds(
    raw_frames: int,
    timing: ShotMediaTimingInput,
    contract: ProductionContract,
) -> tuple[int, int, list[PauseSpan], int]:
    """Compute the tightest editorially safe [min_in, max_out] that protects ALL speech and editorial pauses.

    Returns (protected_in_frame, protected_out_frame, normalized_pauses, protected_pause_frames).
    """
    ec = contract.editorial_constraints
    pauses = list(timing.pauses)
    protected_spans: list[tuple[int, int]] = []
    protected_pause_total = 0

    # 1. Spoken dialogue span + lead/tail breath cushion
    if timing.speech_start_frame is not None and timing.speech_end_frame is not None:
        s_in = max(0, timing.speech_start_frame - ec.min_dialogue_lead_frames)
        s_out = min(raw_frames, timing.speech_end_frame + ec.min_dialogue_tail_frames)
        if s_out > s_in:
            protected_spans.append((s_in, s_out))

    # 2. Protected editorial pause spans (DRAMATIC_PAUSE, ACTION_BEAT, SCENE_TRANSITION)
    for p in pauses:
        if p.classification in ec.protected_pause_types:
            p_in = max(0, p.start_frame)
            p_out = min(raw_frames, p.end_frame)
            if p_out > p_in:
                protected_spans.append((p_in, p_out))
                protected_pause_total += p_out - p_in

    if not protected_spans:
        # If no explicit speech window or pauses were measured, do NOT guess what is disposable!
        return 0, raw_frames, pauses, protected_pause_total

    prot_in = min(s for s, _ in protected_spans)
    prot_out = max(e for _, e in protected_spans)

    # Classify leading/trailing non-protected margins as TECHNICAL_PADDING if not already annotated
    has_lead_ann = any(p.start_frame == 0 and p.end_frame <= prot_in for p in pauses)
    if prot_in > 0 and not has_lead_ann:
        pauses.insert(0, PauseSpan(0, prot_in, "TECHNICAL_PADDING", "leading_non_speech_margin"))
    has_tail_ann = any(p.start_frame >= prot_out and p.end_frame == raw_frames for p in pauses)
    if prot_out < raw_frames and not has_tail_ann:
        pauses.append(PauseSpan(prot_out, raw_frames, "TECHNICAL_PADDING", "trailing_non_speech_margin"))

    return prot_in, prot_out, pauses, protected_pause_total


def plan_adaptive_rhythm_trimming(
    raw_frames: int,
    timing: ShotMediaTimingInput,
    contract: ProductionContract,
    *,
    head_cushion_frames: int = 10,
    tail_cushion_frames: int = 14,
    min_shot_frames: int = 36,
    max_silent_reaction_frames: int | None = None,
) -> tuple[int, int, int]:
    """Compute tight editorial [in_frame, out_frame] bounds that trim dead technical padding
    around measured speech while strictly preserving every spoken word and protected editorial pause.

    When `max_silent_reaction_frames` is provided, silent reaction shots without protected
    editorial pauses (`DRAMATIC_PAUSE`, `ACTION_BEAT`, `SCENE_TRANSITION`) tighten smoothly
    to `max_silent_reaction_frames` while retaining natural head/tail handles.

    Returns `(in_frame, out_frame, trimmed_frames)`.
    """
    prot_in, prot_out, _pauses, prot_pause_f = _compute_protected_bounds(raw_frames, timing, contract)
    has_speech = timing.speech_start_frame is not None and timing.speech_end_frame is not None

    if not has_speech and prot_pause_f == 0 and max_silent_reaction_frames is not None:
        cap_f = max(int(min_shot_frames), int(max_silent_reaction_frames))
        if raw_frames > cap_f:
            lead_trim = min(max(0, int(head_cushion_frames)), (raw_frames - cap_f) // 4)
            in_f = lead_trim
            out_f = min(raw_frames, in_f + cap_f)
            trimmed = max(0, raw_frames - (out_f - in_f))
            return in_f, out_f, trimmed
        return 0, raw_frames, 0

    # Apply editorial cushions around protected speech/pause window
    in_f = max(0, prot_in - max(0, int(head_cushion_frames)))
    out_f = min(raw_frames, prot_out + max(0, int(tail_cushion_frames)))

    # Guarantee minimum readable shot floor without exceeding raw media length
    if (out_f - in_f) < min(raw_frames, int(min_shot_frames)):
        need = min(raw_frames, int(min_shot_frames)) - (out_f - in_f)
        add_tail = min(need, raw_frames - out_f)
        out_f += add_tail
        need -= add_tail
        if need > 0:
            in_f = max(0, in_f - need)

    trimmed = max(0, raw_frames - (out_f - in_f))
    return in_f, out_f, trimmed


def build_edl_from_contract(
    contract: ProductionContract,
    shot_inputs: dict[str, ShotMediaTimingInput],
    *,
    music_asset_id: str = "bgm_edl_aligned",
    music_path: str = "",
    room_tone_asset_id: str = "",
    room_tone_path: str = "",
    sfx_items: list[TimelineItem] | None = None,
    adaptive_rhythm_trim: bool = False,
    head_cushion_frames: int = 10,
    tail_cushion_frames: int = 14,
    max_silent_reaction_frames: int | None = None,
    target_duration_range_frames: tuple[int, int] | None = None,
) -> EditDecisionList:
    """Compile a multi-track frame-accurate EDL from validated contract & approved media assets.

    - Only trims TECHNICAL_PADDING (bounded by EditorialConstraints.max_technical_pad_trim_frames
      in fixed-budget mode, or down to editorial head/tail cushions when `adaptive_rhythm_trim=True`).
    - Strictly preserves spoken dialogue and all DRAMATIC_PAUSE / ACTION_BEAT / SCENE_TRANSITION spans.
    - Supports an optional Target Runtime Band (`target_duration_range_frames=(min_f, max_f)`).
    - Returns feasibility.status == 'REVIEW_REQUIRED' if protected content cannot fit target runtime.
    """
    ec = contract.editorial_constraints
    reasons: list[str] = []
    recommendations: list[str] = []

    missing_shots = [sh.shot_id for sh in contract.shots if sh.shot_id not in shot_inputs]
    unapproved_shots = [
        sh.shot_id
        for sh in contract.shots
        if sh.shot_id in shot_inputs and shot_inputs[sh.shot_id].asset.validation_status not in ("VERIFIED", "APPROVED")
    ]

    if missing_shots or unapproved_shots:
        if missing_shots:
            reasons.append(f"Missing source assets for shots: {missing_shots}")
        if unapproved_shots:
            reasons.append(f"Unverified/rejected assets blocked from timeline: {unapproved_shots}")
        edl = EditDecisionList(
            production_id=contract.production_id,
            contract_version=contract.contract_version,
            contract_hash=contract.contract_hash(),
            fps_num=contract.fps_num,
            fps_den=contract.fps_den,
            tracks={
                "picture": Track("picture", "video"),
                "dialogue": Track("dialogue", "audio"),
                "room_tone": Track("room_tone", "audio"),
                "sfx": Track("sfx", "audio"),
                "music": Track("music", "audio"),
                "subtitles": Track("subtitles", "subtitle"),
            },
            feasibility=TimelineFeasibilityReport(
                status="FAIL",
                target_duration_frames=contract.target_duration_frames,
                tolerance_frames=contract.duration_tolerance_frames,
                raw_total_frames=0,
                trimmed_total_frames=0,
                technical_padding_trimmed_frames=0,
                protected_pause_frames_preserved=0,
                delta_frames=-contract.target_duration_frames,
                reasons=reasons,
                recommendations=["Verify and approve all shot source assets before compiling EDL."],
            ),
        )
        edl.sign()
        return edl

    # First pass: inspect raw durations and compute safe trimmable technical padding per shot
    plan_rows: list[dict[str, Any]] = []
    raw_total_frames = 0
    total_protected_pauses = 0

    for sh in contract.shots:
        si = shot_inputs[sh.shot_id]
        raw_frames = int(si.asset.actual_duration_frames or 0)
        if raw_frames <= 0:
            raw_frames = sh.planned_duration_frames
        raw_total_frames += raw_frames

        prot_in, prot_out, norm_pauses, prot_pause_f = _compute_protected_bounds(raw_frames, si, contract)
        total_protected_pauses += prot_pause_f

        # Available pure technical padding at head and tail (never encroaching on protected spans)
        avail_lead_trim = min(prot_in, ec.max_technical_pad_trim_frames)
        avail_tail_trim = min(raw_frames - prot_out, max(0, ec.max_technical_pad_trim_frames - avail_lead_trim))

        plan_rows.append(
            {
                "shot": sh,
                "input": si,
                "raw_frames": raw_frames,
                "in_frame": 0,
                "out_frame": raw_frames,
                "prot_in": prot_in,
                "prot_out": prot_out,
                "avail_lead_trim": avail_lead_trim,
                "avail_tail_trim": avail_tail_trim,
                "pauses": norm_pauses,
            }
        )

    # Controlled trimming:
    # - In `adaptive_rhythm_trim=True` mode, proactively strip dead slack beyond editorial cushions
    #   on dialogue shots while preserving every spoken word and DRAMATIC_PAUSE / ACTION_BEAT span.
    # - In standard fixed-target mode, trim TECHNICAL_PADDING only when clips overshoot plan/target.
    trimmed_total = 0

    if adaptive_rhythm_trim:
        n_rows = len(plan_rows)
        for r_idx, row in enumerate(plan_rows):
            si = row["input"]
            has_speech = si.speech_start_frame is not None and si.speech_end_frame is not None
            if not has_speech and max_silent_reaction_frames is None:
                continue
            eff_silent_cap: int | None = None
            if not has_speech and max_silent_reaction_frames is not None:
                base_cap = int(max_silent_reaction_frames)
                if n_rows >= 4:
                    prog = r_idx / float(max(1, n_rows - 1))
                    climax_w = max(0.0, min(1.0, (prog - 0.60) / 0.40))
                    eff_silent_cap = max(36, int(round(base_cap * (1.0 - 0.16 * climax_w))))
                else:
                    eff_silent_cap = base_cap
            new_in, new_out, t_cnt = plan_adaptive_rhythm_trimming(
                row["raw_frames"],
                si,
                contract,
                head_cushion_frames=head_cushion_frames,
                tail_cushion_frames=tail_cushion_frames,
                max_silent_reaction_frames=eff_silent_cap,
            )
            row["in_frame"] = new_in
            row["out_frame"] = new_out
            row["avail_lead_trim"] = max(0, row["prot_in"] - new_in)
            row["avail_tail_trim"] = max(0, new_out - row["prot_out"])
            if not has_speech and t_cnt > 0:
                extra_pauses = list(row["pauses"])
                if new_in > 0 and not any(p.start_frame == 0 and p.end_frame <= new_in for p in extra_pauses):
                    extra_pauses.insert(0, PauseSpan(0, new_in, "TECHNICAL_PADDING", "adaptive_silent_head_trim"))
                if new_out < row["raw_frames"] and not any(
                    p.start_frame >= new_out and p.end_frame == row["raw_frames"] for p in extra_pauses
                ):
                    extra_pauses.append(
                        PauseSpan(new_out, row["raw_frames"], "TECHNICAL_PADDING", "adaptive_silent_tail_trim")
                    )
                row["pauses"] = extra_pauses
            trimmed_total += t_cnt
    else:
        # Pass A: Trim excess technical padding on clips that overshot their planned_duration_frames (e.g., 10s clip for 8s plan)
        for row in plan_rows:
            sh_plan = row["shot"].planned_duration_frames
            clip_over = max(0, row["raw_frames"] - sh_plan)
            if clip_over <= 0:
                continue
            trim_target = clip_over
            # Trim tail technical padding first, then lead technical padding
            t_tail = min(trim_target, row["avail_tail_trim"])
            row["out_frame"] -= t_tail
            row["avail_tail_trim"] -= t_tail
            trimmed_total += t_tail
            trim_target -= t_tail

            t_lead = min(trim_target, row["avail_lead_trim"])
            row["in_frame"] += t_lead
            row["avail_lead_trim"] -= t_lead
            trimmed_total += t_lead

        # Pass B: If timeline STILL exceeds target_duration_frames, trim remaining TECHNICAL_PADDING across shots
        current_total = sum(r["out_frame"] - r["in_frame"] for r in plan_rows)
        still_over = max(0, current_total - contract.target_duration_frames)
        if still_over > 0:
            for row in plan_rows:
                if still_over <= 0:
                    break
                t_tail = min(still_over, row["avail_tail_trim"])
                if t_tail > 0:
                    row["out_frame"] -= t_tail
                    row["avail_tail_trim"] -= t_tail
                    trimmed_total += t_tail
                    still_over -= t_tail
                if still_over <= 0:
                    break
                t_lead = min(still_over, row["avail_lead_trim"])
                if t_lead > 0:
                    row["in_frame"] += t_lead
                    row["avail_lead_trim"] -= t_lead
                    trimmed_total += t_lead
                    still_over -= t_lead

    # Build multi-track timeline items
    pic_track = Track("picture", "video")
    dlg_track = Track("dialogue", "audio")
    rt_track = Track("room_tone", "audio")
    sfx_track = Track("sfx", "audio", items=list(sfx_items or []))
    mus_track = Track("music", "audio")
    sub_track = Track("subtitles", "subtitle")

    cursor = 0
    for idx, row in enumerate(plan_rows):
        sh = row["shot"]
        si: ShotMediaTimingInput = row["input"]
        in_f = row["in_frame"]
        out_f = row["out_frame"]
        dur_f = out_f - in_f

        # Adjust pause spans to remain within [in_f, out_f] for full traceability
        kept_pauses = [
            PauseSpan(
                start_frame=max(in_f, p.start_frame),
                end_frame=min(out_f, p.end_frame),
                classification=p.classification,
                reason=p.reason,
            )
            for p in row["pauses"]
            if min(out_f, p.end_frame) > max(in_f, p.start_frame)
        ]

        tr_out = si.transition_out
        if idx == len(plan_rows) - 1 and tr_out.kind == "cut":
            # Default clean 1.0s fade out on final picture/audio unless specified
            tr_out = TransitionSpec(kind="fade_out", duration_frames=min(24, max(0, dur_f // 4)))

        continuity = {
            "character_ids": list(sh.character_ids),
            "prop_ids": list(sh.prop_ids),
            "scene_id": sh.scene_id,
            "framing": sh.framing,
        }

        own_meta = dict(sh.speaker_ownership) if isinstance(sh.speaker_ownership, dict) else None
        pic_item = TimelineItem(
            item_id=f"pic_{sh.shot_id}",
            shot_id=sh.shot_id,
            source_asset_id=si.asset.artifact_id,
            source_path=si.asset.path_or_uri,
            source_in_frame=in_f,
            source_out_frame=out_f,
            timeline_start_frame=cursor,
            timeline_duration_frames=dur_f,
            track_id="picture",
            dialogue_line_ids=list(sh.dialogue_line_ids),
            transition_in=si.transition_in,
            transition_out=tr_out,
            pause_classifications=kept_pauses,
            visual_continuity_constraints=continuity,
            metadata={
                "raw_source_frames": row["raw_frames"],
                "planned_frames": sh.planned_duration_frames,
                "speaker_ownership": own_meta,
            },
        )
        pic_track.items.append(pic_item)

        use_ext_audio = bool(si.external_dialogue_audio_path)
        dlg_item = TimelineItem(
            item_id=f"dlg_{sh.shot_id}",
            shot_id=sh.shot_id,
            source_asset_id=(f"ext_audio:{sh.shot_id}" if use_ext_audio else si.asset.artifact_id),
            source_path=(si.external_dialogue_audio_path if use_ext_audio else si.asset.path_or_uri),
            source_in_frame=(0 if use_ext_audio else in_f),
            source_out_frame=(dur_f if use_ext_audio else out_f),
            timeline_start_frame=cursor,
            timeline_duration_frames=dur_f,
            track_id="dialogue",
            dialogue_line_ids=list(sh.dialogue_line_ids),
            pause_classifications=kept_pauses,
            metadata={
                "speech_start_in_source": si.speech_start_frame,
                "speech_end_in_source": si.speech_end_frame,
                "speaker_ownership": own_meta,
                "external_audio_overlay": use_ext_audio,
            },
        )
        dlg_track.items.append(dlg_item)

        # Subtitle items mapped to exact EDL timeline slice for this shot's dialogue lines
        shot_lines = [l for l in contract.approved_dialogue_manifest if l.shot_id == sh.shot_id]
        if shot_lines:
            # Distribute cues strictly within the shot's dialogue window (protected inside [cursor, cursor + dur_f])
            rel_start = max(0, (si.speech_start_frame - in_f) if si.speech_start_frame is not None else 0)
            rel_end = min(dur_f, (si.speech_end_frame - in_f) if si.speech_end_frame is not None else dur_f)
            if rel_end <= rel_start:
                rel_start, rel_end = 0, dur_f
            avail_span = max(1, rel_end - rel_start)
            total_w = sum(max(1, len(l.approved_text.split())) for l in shot_lines)
            sub_cur = cursor + rel_start
            for l_i, ln in enumerate(shot_lines):
                w = max(1, len(ln.approved_text.split()))
                if l_i == len(shot_lines) - 1:
                    ln_dur = max(1, (cursor + rel_end) - sub_cur)
                else:
                    ln_dur = max(1, int(round(avail_span * (w / total_w))))
                sub_track.items.append(
                    TimelineItem(
                        item_id=f"sub_{ln.line_id}",
                        shot_id=sh.shot_id,
                        source_asset_id=f"dialogue_manifest:{ln.line_id}",
                        source_path="",
                        source_in_frame=0,
                        source_out_frame=ln_dur,
                        timeline_start_frame=sub_cur,
                        timeline_duration_frames=ln_dur,
                        track_id="subtitles",
                        dialogue_line_ids=[ln.line_id],
                        metadata={"speaker_id": ln.speaker_id, "text": ln.approved_text},
                    )
                )
                sub_cur = min(cursor + rel_end, sub_cur + ln_dur)

        cursor += dur_f

    final_total_frames = cursor

    # Music track duration ALWAYS follows final approved EDL duration, NEVER outdated story bible budget!
    if contract.audio_delivery_spec.require_soundtrack or music_path:
        mus_track.items.append(
            TimelineItem(
                item_id="music_master_bed",
                shot_id="ALL",
                source_asset_id=music_asset_id,
                source_path=music_path,
                source_in_frame=0,
                source_out_frame=final_total_frames,
                timeline_start_frame=0,
                timeline_duration_frames=final_total_frames,
                track_id="music",
                metadata={
                    "duck_under_dialogue_db": contract.audio_delivery_spec.music_duck_db,
                    "base_level_db": contract.audio_delivery_spec.music_base_db,
                    "derived_from_edl_frames": final_total_frames,
                },
            )
        )

    if room_tone_path:
        rt_track.items.append(
            TimelineItem(
                item_id="room_tone_bed",
                shot_id="ALL",
                source_asset_id=room_tone_asset_id or "room_tone_bed",
                source_path=room_tone_path,
                source_in_frame=0,
                source_out_frame=final_total_frames,
                timeline_start_frame=0,
                timeline_duration_frames=final_total_frames,
                track_id="room_tone",
            )
        )

    delta_frames = final_total_frames - contract.target_duration_frames
    tol_frames = contract.duration_tolerance_frames

    if target_duration_range_frames is not None:
        min_band_f = int(target_duration_range_frames[0])
        max_band_f = int(target_duration_range_frames[1])
        fits_target = min_band_f <= final_total_frames <= max_band_f
        target_desc = (
            f"runtime band [{min_band_f}f..{max_band_f}f] "
            f"({frames_to_seconds(min_band_f, contract.fps_num, contract.fps_den):.1f}s.."
            f"{frames_to_seconds(max_band_f, contract.fps_num, contract.fps_den):.1f}s)"
        )
    else:
        fits_target = abs(delta_frames) <= tol_frames
        target_desc = f"target {contract.target_duration_frames}f +/- {tol_frames}f"

    if fits_target:
        feas_status = "PASS"
        reasons.append(
            f"EDL duration {final_total_frames}f ({frames_to_seconds(final_total_frames, contract.fps_num, contract.fps_den):.2f}s) "
            f"fits within {target_desc} "
            f"(trimmed {trimmed_total}f of technical padding; preserved {total_protected_pauses}f of protected editorial pauses)."
        )
    else:
        feas_status = "REVIEW_REQUIRED"
        reasons.append(
            f"Approved content ({final_total_frames}f / "
            f"{frames_to_seconds(final_total_frames, contract.fps_num, contract.fps_den):.2f}s) cannot fit {target_desc} "
            f"without destroying protected dialogue or dramatic pauses "
            f"(delta={delta_frames:+d}f after trimming {trimmed_total}f technical padding)."
        )
        recommendations.append(
            "Do NOT truncate spoken dialogue or delete protected DRAMATIC_PAUSE beats automatically."
        )
        recommendations.append(
            "Director review required: either approve updated runtime target, re-record tighter performances, "
            "or explicitly authorize a screenplay revision."
        )

    feas = TimelineFeasibilityReport(
        status=feas_status,
        target_duration_frames=contract.target_duration_frames,
        tolerance_frames=tol_frames,
        raw_total_frames=raw_total_frames,
        trimmed_total_frames=final_total_frames,
        technical_padding_trimmed_frames=trimmed_total,
        protected_pause_frames_preserved=total_protected_pauses,
        delta_frames=delta_frames,
        reasons=reasons,
        recommendations=recommendations,
    )

    edl = EditDecisionList(
        production_id=contract.production_id,
        contract_version=contract.contract_version,
        contract_hash=contract.contract_hash(),
        fps_num=contract.fps_num,
        fps_den=contract.fps_den,
        tracks={
            "picture": pic_track,
            "dialogue": dlg_track,
            "room_tone": rt_track,
            "sfx": sfx_track,
            "music": mus_track,
            "subtitles": sub_track,
        },
        feasibility=feas,
    )
    edl.sign()
    return edl


def format_srt_from_frames(frames: int, fps_num: int = 24, fps_den: int = 1) -> str:
    """Format an exact integer frame position into SRT HH:MM:SS,mmm timestamp."""
    total_ms = int(round(frames_to_seconds(max(0, frames), fps_num, fps_den) * 1000.0))
    hours, rem = divmod(total_ms, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    seconds, ms = divmod(rem, 1000)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d},{ms:03d}"


_HONORIFIC_ABBREVS: frozenset[str] = frozenset(
    {
        "mr.",
        "mrs.",
        "ms.",
        "miss.",
        "dr.",
        "prof.",
        "st.",
        "lt.",
        "capt.",
        "sgt.",
        "gen.",
        "hon.",
        "rev.",
    }
)

_NON_TERMINAL_ABBREVS: frozenset[str] = _HONORIFIC_ABBREVS | frozenset(
    {
        "sr.",
        "jr.",
        "inc.",
        "ltd.",
        "corp.",
        "co.",
        "vs.",
        "etc.",
        "u.s.",
        "u.k.",
        "a.m.",
        "p.m.",
        "no.",
    }
)


def _is_non_terminal_abbrev(token: str) -> bool:
    cleaned = str(token or "").strip().strip("\"'“”‘’()[]").lower()
    return cleaned in _NON_TERMINAL_ABBREVS


def _is_honorific_abbrev(token: str) -> bool:
    cleaned = str(token or "").strip().strip("\"'“”‘’()[]").lower()
    return cleaned in _HONORIFIC_ABBREVS


def _wrap_netflix_two_lines(text: str, max_line_chars: int = 42) -> list[str]:
    """Wrap subtitle text into balanced <=2 lines of <=max_line_chars when possible."""
    cleaned = " ".join(str(text or "").split())
    if not cleaned:
        return []
    if len(cleaned) <= max_line_chars:
        return [cleaned]

    words = cleaned.split(" ")
    best_split: list[str] | None = None
    best_cost = 10**9
    for k in range(1, len(words)):
        left = " ".join(words[:k])
        right = " ".join(words[k:])
        if len(left) <= max_line_chars and len(right) <= max_line_chars:
            cost = abs(len(left) - len(right))
            if _is_honorific_abbrev(words[k - 1]):
                cost += 20
            if cost < best_cost:
                best_cost = cost
                best_split = [left, right]
    if best_split is not None:
        return best_split

    return textwrap.wrap(
        cleaned,
        width=max_line_chars,
        break_long_words=True,
        break_on_hyphens=False,
    )


def _split_text_into_netflix_cues(text: str, max_line_chars: int = 42) -> list[list[str]]:
    """Split long dialogue cleanly into sequential <=2-line chunks of <=max_line_chars."""
    wrapped = _wrap_netflix_two_lines(text, max_line_chars)
    if len(wrapped) <= 2 and all(len(ln) <= max_line_chars for ln in wrapped):
        return [wrapped] if wrapped else []

    words = " ".join(str(text or "").split()).split(" ")
    if len(words) <= 1:
        return [wrapped[:2]] if wrapped else []

    total_len = len(" ".join(words))
    for n_chunks in range(2, len(words) + 1):
        target_len = total_len / float(n_chunks)
        chunks: list[list[str]] = []
        idx = 0
        ok = True
        for ci in range(n_chunks):
            if ci == n_chunks - 1:
                tail_w = _wrap_netflix_two_lines(" ".join(words[idx:]), max_line_chars)
                if len(tail_w) <= 2 and all(len(ln) <= max_line_chars for ln in tail_w):
                    chunks.append(tail_w)
                else:
                    ok = False
                break

            best_j: int | None = None
            best_score = 1e9
            for j in range(idx + 1, len(words)):
                cand = " ".join(words[idx:j])
                w = _wrap_netflix_two_lines(cand, max_line_chars)
                if len(w) > 2 or any(len(ln) > max_line_chars for ln in w):
                    break
                score = abs(len(cand) - target_len)
                last_word = words[j - 1]
                last_ch = last_word[-1]
                if _is_non_terminal_abbrev(last_word):
                    # Strongly penalize splitting across titles/abbreviations (e.g. "Mr. | Sterling")
                    score += 45.0
                elif last_ch in ".?!":
                    score -= 25.0
                elif last_ch in ",;:-":
                    score -= 12.0
                if score < best_score:
                    best_score = score
                    best_j = j
            if best_j is None:
                ok = False
                break
            chunks.append(_wrap_netflix_two_lines(" ".join(words[idx:best_j]), max_line_chars))
            idx = best_j
        if ok and len(chunks) == n_chunks:
            return chunks

    # Ultra-rare fallback if a single word > 2*max_line_chars
    return [wrapped[i : i + 2] for i in range(0, len(wrapped), 2)]


def generate_subtitles_from_edl(
    edl: EditDecisionList,
    contract: ProductionContract,
    out_srt_path: Path | str,
    *,
    netflix_mode: bool = False,
    include_speaker_prefix: bool | None = None,
    min_cue_duration_sec: float | None = None,
    max_cps: float | None = None,
    max_line_chars: int = 42,
) -> Path:
    """Generate ordered, runtime-bounded SRT subtitles directly from EDL subtitle track & approved dialogue."""
    sub_track = edl.tracks.get("subtitles")
    items = sorted(sub_track.items, key=lambda it: (it.timeline_start_frame, it.item_id)) if sub_track else []
    max_frame = edl.total_duration_frames

    char_names = {cid: c.display_name for cid, c in contract.character_registry.items()}
    use_prefix = (not netflix_mode) if include_speaker_prefix is None else bool(include_speaker_prefix)

    if not netflix_mode:
        blocks: list[str] = []
        cue_idx = 0
        for it in items:
            start_f = max(0, min(it.timeline_start_frame, max(0, max_frame - 1)))
            end_f = max(start_f + 1, min(it.timeline_end_frame, max_frame))
            spk_id = str(it.metadata.get("speaker_id") or "")
            spk_label = char_names.get(spk_id, spk_id)
            txt = str(it.metadata.get("text") or "").strip()
            if not txt:
                continue
            cue_idx += 1
            start_ts = format_srt_from_frames(start_f, edl.fps_num, edl.fps_den)
            end_ts = format_srt_from_frames(end_f, edl.fps_num, edl.fps_den)
            line_str = f"{spk_label}: {txt}" if (use_prefix and spk_label) else txt
            blocks.append(f"{cue_idx}\n{start_ts} --> {end_ts}\n{line_str}\n")

        p = Path(out_srt_path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("\n".join(blocks), encoding="utf-8")
        return p

    # Netflix timed-text mode: strip redundant speaker prefixes, split/wrap <=42c x 2 lines,
    # enforce >=2-frame inter-cue gap, and expand short/fast cues into safe trailing/leading gap.
    fps = float(edl.fps_num) / float(edl.fps_den)
    min_dur_s = 1.2 if min_cue_duration_sec is None else float(min_cue_duration_sec)
    cps_limit = 20.0 if max_cps is None else float(max_cps)
    line_limit = max(16, int(max_line_chars))
    min_gap_frames = 2
    min_dur_frames = max(1, math.ceil(min_dur_s * fps - 1e-9))

    approved_by_id = {ln.line_id: ln.approved_text.strip() for ln in contract.approved_dialogue_manifest}
    cues: list[dict[str, Any]] = []

    for it in items:
        start_f = max(0, min(it.timeline_start_frame, max(0, max_frame - 1)))
        end_f = max(start_f + 1, min(it.timeline_end_frame, max_frame))
        spk_id = str(it.metadata.get("speaker_id") or "")
        spk_label = char_names.get(spk_id, spk_id)
        txt = str(it.metadata.get("text") or "").strip()
        if not txt:
            continue

        if not use_prefix and spk_label:
            # Strip redundant "Name: " prefix only when not part of approved screenplay text
            approved_ref = approved_by_id.get(it.dialogue_line_ids[0], "") if it.dialogue_line_ids else ""
            pref = f"{spk_label}:"
            if txt.lower().startswith(pref.lower()) and not approved_ref.lower().startswith(pref.lower()):
                txt = txt[len(pref) :].strip()
        elif use_prefix and spk_label:
            txt = f"{spk_label}: {txt}"

        parts = _split_text_into_netflix_cues(txt, line_limit)
        if len(parts) <= 1:
            cues.append({"s": start_f, "e": end_f, "lines": parts[0] if parts else [txt]})
            continue

        total_chars = sum(len(" ".join(p)) for p in parts)
        avail = max(len(parts), end_f - start_f - min_gap_frames * (len(parts) - 1))
        cur = start_f
        for pi, p_lines in enumerate(parts):
            if pi == len(parts) - 1:
                pe = max(cur + 1, end_f)
            else:
                rem_parts = len(parts) - 1 - pi
                prop_f = int(round(avail * (len(" ".join(p_lines)) / max(1, total_chars))))
                dur_p = max(min_dur_frames, prop_f)
                max_pe = end_f - rem_parts * (min_gap_frames + min_dur_frames)
                pe = max(cur + 1, min(max_pe, cur + dur_p))
            cues.append({"s": cur, "e": pe, "lines": p_lines})
            cur = pe + min_gap_frames

    def _req_frames(cue: dict[str, Any]) -> int:
        flat = " ".join(cue["lines"])
        # +0.002s cushion absorbs millisecond rounding in HH:MM:SS,mmm formatting
        req_s = max(min_dur_s, (len(flat) / max(1.0, cps_limit)) + 0.002)
        return max(min_dur_frames, math.ceil(req_s * fps))

    # Pass 1: resolve overlapping / zero-gap pairs while protecting short cue readability
    for i in range(len(cues) - 1):
        gap_lim = cues[i + 1]["s"] - min_gap_frames
        if cues[i]["e"] > gap_lim:
            need_i = _req_frames(cues[i])
            if gap_lim - cues[i]["s"] >= need_i:
                cues[i]["e"] = gap_lim
            else:
                target_e = min(max_frame, cues[i]["s"] + need_i)
                cues[i]["e"] = target_e
                cues[i + 1]["s"] = min(max_frame - 1, target_e + min_gap_frames)
                if cues[i + 1]["e"] <= cues[i + 1]["s"]:
                    cues[i + 1]["e"] = min(max_frame, cues[i + 1]["s"] + _req_frames(cues[i + 1]))

    # Pass 2: expand short or fast cues safely into non-overlapping trailing/leading gap
    for i in range(len(cues)):
        need = _req_frames(cues[i])
        cur_dur = cues[i]["e"] - cues[i]["s"]
        if cur_dur < need:
            max_e = min(max_frame, cues[i + 1]["s"] - min_gap_frames) if i + 1 < len(cues) else max_frame
            cues[i]["e"] = max(cues[i]["e"], min(max_e, cues[i]["s"] + need))
            cur_dur = cues[i]["e"] - cues[i]["s"]
            if cur_dur < need and i > 0:
                min_s = cues[i - 1]["e"] + min_gap_frames
                if cues[i]["s"] > min_s:
                    cues[i]["s"] = max(min_s, cues[i]["e"] - need)

    blocks_nf: list[str] = []
    for idx, cue in enumerate(cues, start=1):
        sf = max(0, min(cue["s"], max(0, max_frame - 1)))
        ef = max(sf + 1, min(cue["e"], max_frame))
        start_ts = format_srt_from_frames(sf, edl.fps_num, edl.fps_den)
        end_ts = format_srt_from_frames(ef, edl.fps_num, edl.fps_den)
        text_block = "\n".join(cue["lines"])
        blocks_nf.append(f"{idx}\n{start_ts} --> {end_ts}\n{text_block}\n")

    p = Path(out_srt_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("\n".join(blocks_nf), encoding="utf-8")
    return p


def _parse_srt_ts_sec(ts: str) -> float | None:
    m = re.match(r"^\s*(\d+):(\d{2}):(\d{2})[,.](\d{3})\s*$", ts)
    if not m:
        return None
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + int(m.group(3)) + int(m.group(4)) / 1000.0


def validate_subtitles_against_edl(
    srt_path: Path | str,
    edl: EditDecisionList,
    contract: ProductionContract,
    *,
    strict_netflix: bool = False,
    min_cue_duration_sec: float = 1.2,
    max_cps_limit: float = 20.0,
    max_line_chars: int = 42,
    max_lines: int = 2,
    min_gap_frames: int = 2,
) -> dict[str, Any]:
    """Validate SRT ordering, frame bounds within final EDL runtime, dialogue coverage & Netflix metrics."""
    def _empty_fail(err: str) -> dict[str, Any]:
        return {
            "ok": False,
            "errors": [err],
            "cue_count": 0,
            "max_cps": 0.0,
            "cps_violations": 0,
            "short_cue_violations": 0,
            "overlaps": 0,
            "gap_violations": 0,
            "line_length_violations": 0,
            "netflix_compliant": False,
        }

    p = Path(srt_path)
    if not p.is_file():
        return _empty_fail(f"subtitle_file_missing:{p}")

    content = p.read_text(encoding="utf-8", errors="replace").strip()
    if not content:
        return _empty_fail("subtitle_file_empty")

    cues: list[dict[str, Any]] = []
    errors: list[str] = []
    for block in re.split(r"\r?\n\r?\n+", content):
        lines = [ln.strip() for ln in block.splitlines() if ln.strip()]
        if len(lines) < 2:
            continue
        ts_idx = 1 if "-->" in lines[1] else (0 if "-->" in lines[0] else -1)
        if ts_idx < 0:
            errors.append(f"malformed_srt_block:{lines[0][:30]}")
            continue
        s_raw, e_raw = lines[ts_idx].split("-->", 1)
        s_sec = _parse_srt_ts_sec(s_raw)
        e_sec = _parse_srt_ts_sec(e_raw.split()[0] if e_raw.strip() else "")
        raw_lines = lines[ts_idx + 1 :]
        txt = " ".join(raw_lines).strip()
        if s_sec is None or e_sec is None:
            errors.append(f"invalid_timestamp:{lines[ts_idx]}")
            continue
        s_f = seconds_to_frames(s_sec, edl.fps_num, edl.fps_den)
        e_f = seconds_to_frames(e_sec, edl.fps_num, edl.fps_den)
        cues.append(
            {
                "start_frame": s_f,
                "end_frame": e_f,
                "start_sec": s_sec,
                "end_sec": e_sec,
                "raw_lines": raw_lines,
                "text": txt,
            }
        )

    if not cues:
        return _empty_fail("no_valid_cues")

    max_f = edl.total_duration_frames
    prev_start = -1
    max_cps_seen = 0.0
    cps_violations = 0
    short_cue_violations = 0
    overlaps = 0
    gap_violations = 0
    line_length_violations = 0
    broken_honorific_splits = 0

    for i, c in enumerate(cues):
        if c["start_frame"] < 0 or c["end_frame"] <= c["start_frame"]:
            errors.append(f"cue_{i+1}_invalid_span:{c['start_frame']}..{c['end_frame']}")
        if c["start_frame"] < prev_start:
            errors.append(f"cue_{i+1}_non_monotonic:{c['start_frame']}<{prev_start}")
        prev_start = c["start_frame"]
        if max_f > 0 and c["end_frame"] > max_f + 2:
            errors.append(f"cue_{i+1}_exceeds_runtime:{c['end_frame']}>{max_f}")

        dur_s = max(1e-6, float(c["end_sec"]) - float(c["start_sec"]))
        cps = len(c["text"]) / dur_s
        if cps > max_cps_seen:
            max_cps_seen = cps
        if cps > float(max_cps_limit) + 1e-6:
            cps_violations += 1
        if dur_s < float(min_cue_duration_sec) - 1e-6:
            short_cue_violations += 1
        if len(c["raw_lines"]) > int(max_lines) or any(len(ln) > int(max_line_chars) for ln in c["raw_lines"]):
            line_length_violations += 1

        if i + 1 < len(cues):
            nxt = cues[i + 1]
            if nxt["start_frame"] <= c["end_frame"] or nxt["start_sec"] <= c["end_sec"]:
                overlaps += 1
            if nxt["start_frame"] < c["end_frame"] + int(min_gap_frames):
                gap_violations += 1
            last_tok = c["text"].split()[-1] if c["text"].split() else ""
            if _is_honorific_abbrev(last_tok):
                broken_honorific_splits += 1

    joined_lower = " ".join(c["text"].lower() for c in cues)
    missing_lines = [
        ln.line_id
        for ln in contract.approved_dialogue_manifest
        if ln.required and ln.approved_text.strip().lower() not in joined_lower
    ]
    if missing_lines:
        errors.append(f"missing_approved_dialogue_in_subtitles:{missing_lines[:5]}")

    netflix_compliant = (
        len(errors) == 0
        and overlaps == 0
        and gap_violations == 0
        and cps_violations == 0
        and short_cue_violations == 0
        and line_length_violations == 0
        and broken_honorific_splits == 0
    )

    if strict_netflix:
        if overlaps > 0:
            errors.append(f"netflix_overlaps:{overlaps}")
        if gap_violations > 0:
            errors.append(f"netflix_gap_violations:{gap_violations}")
        if cps_violations > 0:
            errors.append(f"netflix_cps_violations:{cps_violations}")
        if short_cue_violations > 0:
            errors.append(f"netflix_short_cue_violations:{short_cue_violations}")
        if line_length_violations > 0:
            errors.append(f"netflix_line_length_violations:{line_length_violations}")
        if broken_honorific_splits > 0:
            errors.append(f"netflix_broken_honorific_splits:{broken_honorific_splits}")

    return {
        "ok": len(errors) == 0,
        "errors": errors,
        "cue_count": len(cues),
        "max_cue_end_frame": max(c["end_frame"] for c in cues),
        "edl_total_frames": max_f,
        "max_cps": round(max_cps_seen, 2),
        "cps_violations": cps_violations,
        "short_cue_violations": short_cue_violations,
        "overlaps": overlaps,
        "gap_violations": gap_violations,
        "line_length_violations": line_length_violations,
        "broken_honorific_splits": broken_honorific_splits,
        "netflix_compliant": netflix_compliant,
    }


def apply_cinematography_plan_to_edl(
    edl: EditDecisionList,
    shot_plan: Any,
    *,
    j_l_cut_offset_frames: int = 12,
    transition_duration_frames: int = 8,
) -> EditDecisionList:
    """Phase 12 — Enrich an EditDecisionList with structured cinematography & transition metadata.

    - Attaches `camera_movement`, `lens`, `camera_continuity`, `shot_size`, and
      `camera_level` to every matching picture timeline item.
    - Routes `prefer_in_editing=True` movements (e.g. whip_pan_transition,
      foreground_wipe_transition, match_cut_camera_motion) to explicit post-edit
      `TransitionSpec` entries instead of raw in-model warps.
    - Applies J-cut (negative audio_offset_frames) and L-cut (positive
      audio_offset_frames) sound bridges and marks music ducking cues on dialogue shots.
    """
    shots = shot_plan.shots if hasattr(shot_plan, "shots") else list(shot_plan or [])
    shot_map = {
        (s.shot_id if hasattr(s, "shot_id") else str(s["shot_id"])): s
        for s in shots
    }

    pic_track = edl.tracks.get("picture")
    if pic_track is not None:
        for item in pic_track.items:
            cspec = shot_map.get(item.shot_id)
            if cspec is None:
                continue
            d = cspec.to_dict() if hasattr(cspec, "to_dict") else dict(cspec)
            cm = dict(d.get("camera_movement") or {})
            lens = dict(d.get("lens") or {})
            cont = dict(d.get("camera_continuity") or {})
            pol = dict(d.get("generation_policy") or {})
            audio = dict(d.get("audio") or {})

            item.metadata["camera_movement"] = cm
            item.metadata["lens"] = lens
            item.metadata["shot_size"] = d.get("shot_size", "")
            item.metadata["camera_level"] = d.get("camera_level", "")
            item.metadata["active_speaker_id"] = d.get("active_speaker_id")
            item.metadata["visible_characters"] = list(d.get("visible_characters") or [])
            item.metadata["silent_characters"] = list(d.get("silent_characters") or [])
            item.metadata["music_duck_db"] = -10.0 if d.get("active_speaker_id") else 0.0
            if d.get("katz_staging"):
                item.metadata["katz_staging"] = dict(d["katz_staging"])
            if cont.get("editorial_transition_meta"):
                item.metadata["editorial_transition_meta"] = dict(cont["editorial_transition_meta"])
            item.visual_continuity_constraints.update(cont)

            t_in = str(d.get("transition_in") or "cut")
            t_out = str(d.get("transition_out") or "cut")
            sb = str(audio.get("sound_bridge") or "none")
            prefer_edit = bool(cm.get("prefer_in_editing") or pol.get("prefer_in_editing"))

            # Map edit-preferred camera transitions cleanly onto TransitionSpec
            mid = str(cm.get("movement_id") or "")
            if prefer_edit:
                if mid in {"whip_pan", "whip_pan_transition"}:
                    t_out = "whip_pan_transition"
                elif mid in {"object_wipe", "foreground_occlusion_transition"}:
                    t_out = "object_wipe"
                elif mid in {"match_movement_transition", "motion_matched_cut"}:
                    t_out = "motion_matched_cut" if mid == "motion_matched_cut" else "match_cut"
                elif mid == "push_in_to_close_up":
                    t_out = "controlled_push_in"
                elif mid == "pull_back_reveal":
                    # P5.5 F-C7: pull_back_reveal MUST NOT map to controlled_push_in!
                    if t_out == "cut" or t_out == "controlled_push_in":
                        t_out = "dissolve"

            in_offset = -int(j_l_cut_offset_frames) if (t_in == "j_cut" or sb == "j_cut_in") else 0
            out_offset = int(j_l_cut_offset_frames) if (t_out == "l_cut" or sb == "l_cut_out") else 0

            item.transition_in = TransitionSpec(
                kind=t_in if t_in in EDIT_TRANSITION_KINDS else "cut",
                duration_frames=(transition_duration_frames if t_in not in {"cut", "j_cut", "l_cut"} else 0),
                audio_offset_frames=in_offset,
                prefer_in_editing=prefer_edit,
            )
            item.transition_out = TransitionSpec(
                kind=t_out if t_out in EDIT_TRANSITION_KINDS else "cut",
                duration_frames=(transition_duration_frames if t_out not in {"cut", "j_cut", "l_cut"} else 0),
                audio_offset_frames=out_offset,
                prefer_in_editing=prefer_edit,
            )

    # Re-sign EDL because cinematography metadata & transitions updated timeline state
    edl.sign()
    return edl


def apply_cinematic_rhythm_and_jl_cuts(
    edl: EditDecisionList,
    contract: ProductionContract | None = None,
    *,
    default_overlap_frames: int = 10,
    enable_j_cuts: bool = True,
    enable_l_cuts: bool = True,
    cross_scene: bool = False,
    require_handle_for_oncamera_jcut: bool = False,
    roll_picture_for_jcut: bool = False,
) -> EditDecisionList:
    """Wave 5 Lever 2 & Wave 6A — Wire J-cut & L-cut audio overlap bridges on a signed EDL.

    - **J-cut** (`transition_in.kind='j_cut'`, `audio_offset_frames < 0`): when a silent/reaction
      shot cuts into a dialogue shot, pre-lap the incoming voice/breath across the cut.
    - **L-cut** (`transition_out.kind='l_cut'`, `audio_offset_frames > 0`): when a dialogue shot
      cuts into a silent/reaction shot, carry the speaker's trailing breath/voice onto the listener's face.
    - **Lip-Sync Handle Guard** (`require_handle_for_oncamera_jcut` / `roll_picture_for_jcut`):
      for on-camera lip-sync dialogue shots, optionally roll/slip the picture cut so `source_in_frame >= ov`
      and/or clamp J-cut pre-lap strictly to real source head handle (`lip_sync_drift_ms = 0.0`).
    - Preserves video timeline frame counts 100% identically (`edl.total_duration_frames` unchanged).
    - Re-signs the EDL after attaching transition metadata.
    """
    pic_track = edl.tracks.get("picture")
    if pic_track is None or len(pic_track.items) < 2:
        return edl

    dlg_track = edl.tracks.get("dialogue")
    dlg_by_shot: dict[str, TimelineItem] = {
        it.shot_id: it for it in (dlg_track.items if dlg_track else [])
    }

    shot_scene_map: dict[str, str] = {}
    vo_line_ids: set[str] = set()
    if contract is not None:
        for sc in getattr(contract, "scenes", []) or []:
            sc_id = str(getattr(sc, "scene_id", "") or "")
            for sh in getattr(sc, "shots", []) or []:
                shot_scene_map[str(getattr(sh, "shot_id", ""))] = sc_id
        for sh in getattr(contract, "shots", []) or []:
            sh_id = str(getattr(sh, "shot_id", ""))
            if sh_id and sh_id not in shot_scene_map:
                shot_scene_map[sh_id] = str(getattr(sh, "scene_id", "") or "")
        for ln in getattr(contract, "approved_dialogue_manifest", []) or []:
            spk = str(getattr(ln, "speaker_id", "") or "").upper()
            if spk.endswith("_VO"):
                vo_line_ids.add(str(getattr(ln, "line_id", "")))

    def _resolve_scene(it: TimelineItem) -> str:
        if it.metadata.get("scene_id"):
            return str(it.metadata["scene_id"])
        if it.shot_id in shot_scene_map and shot_scene_map[it.shot_id]:
            return shot_scene_map[it.shot_id]
        m = re.match(r"^(SC\d+)", str(it.shot_id), flags=re.IGNORECASE)
        return m.group(1).upper() if m else "SC01"

    def _is_oncamera_lipsync(it: TimelineItem) -> bool:
        if it.metadata.get("is_voiceover") is True or it.metadata.get("offscreen") is True:
            return False
        # P5.5 F-C7: Recognize Katz Indirection offscreen dialogue so J-cuts are NOT falsely clamped!
        ks = it.metadata.get("katz_staging")
        if isinstance(ks, dict):
            if str(ks.get("mode") or "").strip().lower() == "indirection":
                return False
            if str(ks.get("indirection_mode") or "").strip().lower() not in {"", "none"}:
                return False
            if str(ks.get("audio_mode") or "").strip().lower() in {"offscreen_dialogue", "voiceover", "silent"}:
                return False
        ind_cont = str(it.visual_continuity_constraints.get("indirection_mode") or "").strip().lower()
        if ind_cont not in {"", "none"}:
            return False
        act_spk = str(it.metadata.get("active_speaker_id") or "").strip().upper()
        vis_meta = [str(c).strip().upper() for c in (it.metadata.get("visible_characters") or []) if str(c).strip()]
        if act_spk and vis_meta and act_spk not in vis_meta:
            return False
        own = it.metadata.get("speaker_ownership")
        if isinstance(own, dict):
            if own.get("speaker_lip_sync_required") is False:
                return False
            st = str(own.get("shot_type") or "").upper()
            if st in {"OFFSCREEN_DIALOGUE", "VOICEOVER", "VO", "SILENT_REACTION", "ESTABLISHING_SILENT"}:
                return False
            if str(own.get("active_speaker_id") or "").upper().endswith("_VO"):
                return False
        if act_spk.endswith("_VO"):
            return False
        if it.dialogue_line_ids and vo_line_ids and all(lid in vo_line_ids for lid in it.dialogue_line_ids):
            return False
        return bool(it.dialogue_line_ids or it.metadata.get("lip_sync_locked"))

    items = pic_track.items
    j_applied = 0
    l_applied = 0
    clamped_count = 0
    rolled_count = 0
    req_ov = max(0, int(default_overlap_frames))
    handle_safe_mode = bool(require_handle_for_oncamera_jcut or roll_picture_for_jcut)

    for i in range(1, len(items)):
        prev_it = items[i - 1]
        cur_it = items[i]
        if not cross_scene and _resolve_scene(prev_it) != _resolve_scene(cur_it):
            continue

        ov = min(req_ov, prev_it.timeline_duration_frames // 3, cur_it.timeline_duration_frames // 3)
        if ov < 2:
            continue

        prev_has_dlg = bool(prev_it.dialogue_line_ids)
        cur_has_dlg = bool(cur_it.dialogue_line_ids)

        if enable_j_cuts and (not prev_has_dlg) and cur_has_dlg and cur_it.transition_in.kind == "cut":
            oncam = _is_oncamera_lipsync(cur_it)
            eff_ov = ov
            rolled_f = 0

            if oncam and roll_picture_for_jcut and int(cur_it.source_in_frame) < ov:
                need_roll = ov - int(cur_it.source_in_frame)
                dlg_cur = dlg_by_shot.get(cur_it.shot_id)
                dlg_prev = dlg_by_shot.get(prev_it.shot_id)
                speech_st = dlg_cur.metadata.get("speech_start_in_source") if dlg_cur else None
                if speech_st is not None:
                    max_safe_adv = max(0, int(speech_st) - int(cur_it.source_in_frame))
                else:
                    max_safe_adv = max(0, int(cur_it.timeline_duration_frames) - 36)

                # 1) True Roll Edit across boundary when outgoing silent shot has tail handle
                prev_raw = int(prev_it.metadata.get("raw_source_frames") or prev_it.source_out_frame)
                prev_tail_avail = max(0, prev_raw - int(prev_it.source_out_frame))
                roll_step = min(
                    need_roll,
                    prev_tail_avail,
                    max_safe_adv,
                    max(0, int(cur_it.timeline_duration_frames) - 24),
                )
                if roll_step > 0:
                    prev_it.source_out_frame = int(prev_it.source_out_frame) + roll_step
                    prev_it.timeline_duration_frames = int(prev_it.timeline_duration_frames) + roll_step
                    cur_it.source_in_frame = int(cur_it.source_in_frame) + roll_step
                    cur_it.timeline_start_frame = int(cur_it.timeline_start_frame) + roll_step
                    cur_it.timeline_duration_frames = int(cur_it.timeline_duration_frames) - roll_step
                    if dlg_prev is not None:
                        if not dlg_prev.metadata.get("external_audio_overlay"):
                            dlg_prev.source_out_frame = int(dlg_prev.source_out_frame) + roll_step
                        dlg_prev.timeline_duration_frames = int(dlg_prev.timeline_duration_frames) + roll_step
                    if dlg_cur is not None:
                        if not dlg_cur.metadata.get("external_audio_overlay"):
                            dlg_cur.source_in_frame = int(dlg_cur.source_in_frame) + roll_step
                        else:
                            dlg_cur.source_out_frame = max(1, int(dlg_cur.source_out_frame) - roll_step)
                        dlg_cur.timeline_start_frame = int(dlg_cur.timeline_start_frame) + roll_step
                        dlg_cur.timeline_duration_frames = int(dlg_cur.timeline_duration_frames) - roll_step
                    rolled_f += roll_step
                    need_roll -= roll_step
                    max_safe_adv = max(0, max_safe_adv - roll_step)

                # 2) Slip incoming source window forward if incoming clip itself has tail handle
                if need_roll > 0 and max_safe_adv > 0:
                    cur_raw = int(cur_it.metadata.get("raw_source_frames") or cur_it.source_out_frame)
                    cur_tail_avail = max(0, cur_raw - int(cur_it.source_out_frame))
                    slip_step = min(need_roll, cur_tail_avail, max_safe_adv)
                    if slip_step > 0:
                        cur_it.source_in_frame = int(cur_it.source_in_frame) + slip_step
                        cur_it.source_out_frame = int(cur_it.source_out_frame) + slip_step
                        if dlg_cur is not None and not dlg_cur.metadata.get("external_audio_overlay"):
                            dlg_cur.source_in_frame = int(dlg_cur.source_in_frame) + slip_step
                            dlg_cur.source_out_frame = int(dlg_cur.source_out_frame) + slip_step
                        rolled_f += slip_step

                if rolled_f > 0:
                    cur_it.metadata["picture_rolled_frames"] = rolled_f
                    rolled_count += 1

            if oncam and handle_safe_mode:
                avail_head = max(0, int(cur_it.source_in_frame))
                if avail_head < ov:
                    eff_ov = avail_head
                    cur_it.metadata["j_cut_clamped_to_handle"] = True
                    cur_it.metadata["j_cut_requested_frames"] = ov
                    clamped_count += 1
                else:
                    cur_it.metadata["j_cut_clamped_to_handle"] = False
                cur_it.metadata["lip_sync_drift_ms"] = 0.0
                cur_it.metadata["strict_lipsync_jcut"] = True

            if eff_ov >= 2:
                cur_it.transition_in = TransitionSpec(
                    kind="j_cut",
                    duration_frames=0,
                    audio_offset_frames=-eff_ov,
                    prefer_in_editing=True,
                )
                cur_it.metadata["sound_bridge_in"] = "j_cut"
                cur_it.metadata["j_cut_overlap_frames"] = eff_ov
                j_applied += 1
            elif oncam and handle_safe_mode:
                cur_it.metadata["j_cut_skipped_no_handle"] = True
                cur_it.metadata["j_cut_overlap_frames"] = 0
        elif enable_l_cuts and prev_has_dlg and (not cur_has_dlg) and prev_it.transition_out.kind == "cut":
            prev_it.transition_out = TransitionSpec(
                kind="l_cut",
                duration_frames=0,
                audio_offset_frames=ov,
                prefer_in_editing=True,
            )
            prev_it.metadata["sound_bridge_out"] = "l_cut"
            prev_it.metadata["l_cut_overlap_frames"] = ov
            l_applied += 1

    # Record aggregate J/L bridge counts on the first picture item metadata for lossless auditability
    total_j = sum(1 for it in items if it.transition_in.kind == "j_cut" and it.transition_in.audio_offset_frames < 0)
    total_l = sum(1 for it in items if it.transition_out.kind == "l_cut" and it.transition_out.audio_offset_frames > 0)
    items[0].metadata["edl_j_cut_count"] = total_j
    items[0].metadata["edl_l_cut_count"] = total_l
    items[0].metadata["edl_jl_auto_added"] = {
        "j_cuts": j_applied,
        "l_cuts": l_applied,
        "clamped_j_cuts": clamped_count,
        "picture_rolled_j_cuts": rolled_count,
        "lip_sync_drift_ms": 0.0 if handle_safe_mode else None,
    }

    edl.sign()
    return edl
