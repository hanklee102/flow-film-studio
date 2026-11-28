"""P5 — Steven D. Katz Cinematography, Staging & Anti-Zoom Optical Coupling Engine.

Implements practical Hollywood spatial staging & visual grammar from Steven D. Katz's
*Film Directing Shot by Shot* tailored cleanly for AI video reliability and 100% FM-18
lip-sync safety:

1. **Multi-Character Framing Grammar (Curing "1 shot = 1 isolated character")**:
   - Four FM-18-safe multi-character modes:
     (1) `dirty_ots`: Dirty Over-the-Shoulder (`over_the_shoulder_occluded=True`, FG listener
         seen from behind shoulder/head, mouth occluded; <= 1 unoccluded BG speaker).
     (2) `depth_two_shot` / `depth_three_shot`: Depth-Staged 2–3 character blocking using Katz
         `A / I / L` patterns and Two-Character Positions `1–10` (silent co-present characters
         positioned 3/4-back or depth-staggered with lips sealed).
     (3) `indirection`: Katz Indirection (`OFFSCREEN_DIALOGUE` — active speaker offscreen while
         camera holds on silent listener or silent 2-shot/3-shot reaction; zero on-camera
         speaking faces with strict mouth-closed lock).
     (4) `silent_master`: Silent / Action / Establishing Master (`full_shot`, `two_shot`,
         `three_shot`, `medium_wide`, `wide`).
   - Alternates naturally with `single_punctuation` (`MCU` / `CU`) so multi-character scenes
     achieve >= 35–50% multi-character framing without sacrificing FM-18 lip-sync lock.

2. **Anti-Zoom / Forward Z-Axis Classification & Katz Optical Coupling (Ch. 12–13)**:
   - Classifies all forward Z-axis push/zoom moves (`FORWARD_PUSH_ZOOM_MOVEMENTS`) while
     explicitly excluding backward pulls (`dolly_out`, `slow_pull_back`, `slow_zoom_out`, etc.).
   - Prevents flat telephoto push-in illusions (`>= 75mm` / `85mm_portrait` paired with
     `slow_push_in` / `dolly_in`), either switching Z-dolly shots to `24–35mm` with a
     foreground parallax cue, or keeping `85mm` on `locked_off_static` / `rack_focus` /
     `micro_slider_*`.

3. **Mobile Staging, 3+ Character Triangular Eyelines & Editorial Transition Metadata**:
   - Mobile Staging (`mobile_staging=True`): actor movement in frame depth on a locked-off
     static tripod replaces synthetic camera push-in spam.
   - 3+ Character `A / I / L` triangular/pair-wise eyelines eliminate the `"center" -> "camera_left"`
     collapse and support Katz Pos 4–9 withheld-eyeline tension cleanly.
   - Overlap Action (6–12f cut-on-action), Graphic Match, and Spatial Match metadata for EDL/postprod.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import re
from typing import Any

__all__ = [
    "KATZ_SHOT_SIZES",
    "KATZ_SHOT_SIZE_OPTICS_MAP",
    "KATZ_STAGING_PATTERNS",
    "KATZ_TWO_CHAR_POSITIONS",
    "KATZ_MULTI_CHAR_MODES",
    "KATZ_EDITORIAL_TRANSITIONS",
    "FORWARD_PUSH_ZOOM_MOVEMENTS",
    "Z_AXIS_DOLLY_PUSH_MOVEMENTS",
    "TELEPHOTO_LENS_FEELS",
    "TELEPHOTO_SAFE_MOVEMENTS",
    "OpticalCouplingResult",
    "KatzShotStagingDecision",
    "is_forward_push_zoom",
    "extract_focal_length_mm",
    "is_telephoto_lens",
    "is_withheld_eyeline_position",
    "enforce_katz_optical_coupling",
    "detect_mobile_staging_cue",
    "resolve_three_char_eyelines",
    "plan_katz_shot_staging",
    "build_katz_editorial_transition_meta",
    "audit_fm18_multi_char_safety",
]

KATZ_SHOT_SIZES: tuple[str, ...] = (
    "full_shot",
    "two_shot",
    "three_shot",
)

KATZ_SHOT_SIZE_OPTICS_MAP: dict[str, dict[str, str]] = {
    "full_shot": {"lens_feel": "35mm_story", "dof": "medium"},
    "two_shot": {"lens_feel": "35mm_story", "dof": "medium"},
    "three_shot": {"lens_feel": "35mm_story", "dof": "deep"},
}

KATZ_STAGING_PATTERNS: dict[str, dict[str, str]] = {
    "A": {
        "name": "A-Pattern (Triangular Convergence)",
        "description": (
            "Three-point or apex-converging geometry: one apex subject angled toward two flanking "
            "subjects (or foreground shoulder anchoring deep midground speaker), giving clean "
            "triangular eyeline hierarchy without flat proscenium lineup."
        ),
        "geometry_cue": (
            "Katz A-pattern triangular depth blocking: foreground anchor at outer frame edge "
            "leading sightlines diagonally toward apex midground subject"
        ),
        "recommended_for": "2-3 character confrontations, negotiations, Dirty OTS & triangular coverage",
    },
    "I": {
        "name": "I-Pattern (Axial Depth Staging)",
        "description": (
            "Characters staggered along the Z-axis depth line rather than side-by-side flat staging, "
            "creating foreground-to-background visual tension and natural Mobile Staging runway."
        ),
        "geometry_cue": (
            "Katz I-pattern in-depth axial blocking: near foreground silhouette staggered along the "
            "lens Z-axis ahead of deeper midground subject"
        ),
        "recommended_for": "2-character withheld-eyeline tension (Pos 4-9), Mobile Staging, 9:16 & 16:9 depth",
    },
    "L": {
        "name": "L-Pattern (Right-Angle Pivot Blocking)",
        "description": (
            "Two characters share one spatial plane while a third anchors a perpendicular corner, "
            "enabling clean 3-character triangular eyelines and motivated pivot-shot axis shifts."
        ),
        "geometry_cue": (
            "Katz L-pattern right-angle blocking: two subjects anchored along primary plane with "
            "third subject positioned on perpendicular depth return"
        ),
        "recommended_for": "3-character scenes, power-shift entrances, legal pivot-shot axis shifts",
    },
}

KATZ_TWO_CHAR_POSITIONS: dict[int, dict[str, Any]] = {
    1: {
        "name": "Position 1 — Face-to-Face Direct",
        "withheld_eyeline": False,
        "depth_axis": "balanced_oblique",
        "fm18_safe_note": "Use Dirty OTS (FG occluded) or alternating off-center singles during speech.",
        "prompt_cue": "Katz Pos 1 direct face-to-face engagement angled slightly off flat profile",
    },
    2: {
        "name": "Position 2 — Shoulder-to-Shoulder Shared Gaze",
        "withheld_eyeline": False,
        "depth_axis": "parallel_plane",
        "fm18_safe_note": "Silent listener faces slightly away/outward with lips sealed; speaker delivers line in profile/3-4.",
        "prompt_cue": "Katz Pos 2 side-by-side shared gaze looking outward toward common focal point",
    },
    3: {
        "name": "Position 3 — 90-Degree Oblique Asymmetry",
        "withheld_eyeline": False,
        "depth_axis": "right_angle",
        "fm18_safe_note": "One subject angled 3/4-back toward camera while active speaker faces obliquely across frame.",
        "prompt_cue": "Katz Pos 3 90-degree oblique staging creating quiet psychological asymmetry",
    },
    4: {
        "name": "Position 4 — Foreground Faces Camera / Background Turned Away",
        "withheld_eyeline": True,
        "depth_axis": "deep_z_staggered",
        "fm18_safe_note": "Ideal FM-18 depth two-shot: FG speaker unoccluded; BG silent listener turned 3/4-back with face hidden/lips sealed.",
        "prompt_cue": "Katz Pos 4 depth two-shot: foreground subject faces 3/4 forward while deeper background figure stands turned 3/4 away withholding eye contact",
    },
    5: {
        "name": "Position 5 — Staggered Same-Direction Depth (Rear Addresses Front's Back)",
        "withheld_eyeline": True,
        "depth_axis": "deep_z_staggered",
        "fm18_safe_note": "Ideal FM-18 depth two-shot: FG listener faces away/profile with lips closed while BG speaker addresses them from behind.",
        "prompt_cue": "Katz Pos 5 staggered depth two-shot: foreground subject looks forward away from rear subject who speaks from deeper midground",
    },
    6: {
        "name": "Position 6 — Foreground 3/4-Back / Background Off-Axis Power Split",
        "withheld_eyeline": True,
        "depth_axis": "deep_z_staggered",
        "fm18_safe_note": "Gold-standard FM-18 Dirty OTS / Depth Two-Shot: FG listener face occluded (3/4-back); BG active speaker clearly readable.",
        "prompt_cue": "Katz Pos 6 dirty depth staging: foreground listener framed 3/4-back (mouth occluded) observing background speaker angled off-axis",
    },
    7: {
        "name": "Position 7 — Back-to-Back Estrangement",
        "withheld_eyeline": True,
        "depth_axis": "divergent_opposite",
        "fm18_safe_note": "Silent character turned fully away from lens (back of head/profile occluded) while active speaker faces opposite third.",
        "prompt_cue": "Katz Pos 7 back-to-back estranged staging: subjects angled in opposing directions withholding direct gaze",
    },
    8: {
        "name": "Position 8 — Foreground Turned Away / Background Confronts Forward",
        "withheld_eyeline": True,
        "depth_axis": "deep_z_staggered",
        "fm18_safe_note": "FG listener turned away in soft foreground silhouette (lips hidden) while BG speaker holds crisp focus.",
        "prompt_cue": "Katz Pos 8 foreground withdrawal: near subject turned away in shadow edge while background figure faces forward in depth",
    },
    9: {
        "name": "Position 9 — Deep-Foreground Profile + Distant Depth Figure",
        "withheld_eyeline": True,
        "depth_axis": "extreme_deep_z",
        "fm18_safe_note": "Strong Welles/Renoir deep staging: near silhouette edge/profile (mouth closed) framing distant active speaker or vice versa.",
        "prompt_cue": "Katz Pos 9 deep-focus architectural separation: close foreground edge figure paired with distant midground figure across deep room space",
    },
    10: {
        "name": "Position 10 — Vertical Height-Differential Staging",
        "withheld_eyeline": False,
        "depth_axis": "vertical_tier",
        "fm18_safe_note": "Standing vs seated/kneeling power contrast; keep non-speaking figure 3/4-back or depth-occluded with lips sealed.",
        "prompt_cue": "Katz Pos 10 vertical height-differential staging (standing figure towering naturally over seated figure without dogmatic lens tilt)",
    },
}

KATZ_MULTI_CHAR_MODES: tuple[str, ...] = (
    "dirty_ots",
    "depth_two_shot",
    "depth_three_shot",
    "indirection",
    "silent_master",
    "single_punctuation",
)

KATZ_EDITORIAL_TRANSITIONS: tuple[str, ...] = (
    "overlap_action",
    "graphic_match",
    "spatial_match",
    "soft_cut",
    "dissolve",
    "match_dissolve",
    "action_wipe",
)

# Forward Z-axis / Push / Zoom movement family governed by the <= 20% cap & >= 2-shot cooldown.
# Explicitly EXCLUDES backward pulls (dolly_out, slow_pull_back, slow_zoom_out, drone_pull_back, pull_back_reveal).
FORWARD_PUSH_ZOOM_MOVEMENTS: frozenset[str] = frozenset(
    {
        "slow_push_in",
        "dolly_in",
        "slow_zoom_in",
        "through_opening_push",
        "drone_push_in",
        "push_in_to_close_up",
        "crash_zoom",
        "snap_zoom",
        "dolly_zoom",
        "reverse_dolly_zoom",
        # Cross-studio / alias tokens
        "push_in_dolly",
        "slow_optical_zoom_in",
        "crash_zoom_in",
        "micro_dolly_in",
        "macro_push_in",
        "dolly_zoom_vertigo",
    }
)

# Physical Z-axis forward dolly/push moves that require wide/normal optics (24-35mm) for real 3D parallax
# and MUST NOT pair with compressed telephoto lenses (>= 75mm, e.g. 85mm_portrait).
Z_AXIS_DOLLY_PUSH_MOVEMENTS: frozenset[str] = frozenset(
    {
        "slow_push_in",
        "dolly_in",
        "through_opening_push",
        "drone_push_in",
        "push_in_to_close_up",
        "tracking_forward",
        "push_in_dolly",
        "micro_dolly_in",
        "macro_push_in",
    }
)

TELEPHOTO_LENS_FEELS: frozenset[str] = frozenset({"85mm_portrait", "105mm_telephoto"})

TELEPHOTO_SAFE_MOVEMENTS: tuple[str, ...] = (
    "locked_off_static",
    "rack_focus",
    "micro_slider_right",
    "micro_slider_left",
    "reveal_from_blur",
    "slow_pan",
    "over_the_shoulder_tracking",
)

_FOCAL_MM_RE = re.compile(r"(\d{2,3})\s*mm", flags=re.IGNORECASE)

_MOBILE_STAGING_RE = re.compile(
    r"\b("
    r"steps?\s+(?:forward|closer|toward|into\s+the\s+light|into\s+foreground|away|back)|"
    r"walks?\s+(?:closer|toward|past|across|into\s+frame|out\s+of\s+frame)|"
    r"crosses?\s+(?:the\s+room|in\s+front\s+of|behind|to\s+the\s+window)|"
    r"turns?\s+(?:away|around|toward|back\s+to)|"
    r"rises?\s+from|stands?\s+up|sits?\s+down|leans?\s+(?:forward|in|closer|back)|"
    r"approaches?\s+(?:the\s+camera|the\s+table|slowly)|"
    r"mobile\s+staging|actor\s+moves?\s+in\s+depth|"
    r"bước\s+(?:tới|lại\s+gần|qua|lùi)|tiến\s+(?:lại\s+gần|sát)|quay\s+(?:lưng|mặt\s+đi)|đứng\s+dậy|ngồi\s+xuống"
    r")\b",
    flags=re.IGNORECASE,
)


def is_forward_push_zoom(movement_id: str | None) -> bool:
    """Return True iff `movement_id` belongs to the forward Z-axis push/zoom family."""
    norm = re.sub(r"[\s\-]+", "_", str(movement_id or "").strip().lower()).strip("_")
    return norm in FORWARD_PUSH_ZOOM_MOVEMENTS


def extract_focal_length_mm(lens_feel: str | None) -> int | None:
    """Extract numeric focal length in millimeters from a lens feel token (e.g. '85mm_portrait' -> 85)."""
    m = _FOCAL_MM_RE.search(str(lens_feel or ""))
    return int(m.group(1)) if m else None


def is_telephoto_lens(lens_feel: str | None) -> bool:
    """Return True when focal length is telephoto (>= 75mm, e.g. 85mm_portrait or 105mm_telephoto)."""
    raw = str(lens_feel or "").strip().lower()
    if raw in TELEPHOTO_LENS_FEELS:
        return True
    mm = extract_focal_length_mm(raw)
    return mm is not None and mm >= 75


def is_withheld_eyeline_position(position: int | None) -> bool:
    """Return True for Katz two-character positions 4-9 where eyeline is deliberately withheld."""
    if position is None:
        return False
    try:
        p = int(position)
    except (TypeError, ValueError):
        return False
    return 4 <= p <= 9


@dataclass(frozen=True)
class OpticalCouplingResult:
    """Outcome of enforcing Katz Ch.12/13 Lens-Movement Optical Coupling."""

    movement_id: str
    lens_feel: str
    dof: str
    adjusted: bool
    adjustment_kind: str  # none | switched_lens_for_z_dolly | switched_movement_for_telephoto
    foreground_parallax_cue: str = ""
    reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def enforce_katz_optical_coupling(
    movement_id: str,
    lens_feel: str,
    dof: str,
    shot_size: str = "medium_close_up",
    *,
    keep_telephoto_lens: bool = False,
    has_dialogue: bool = False,
    preferred_telephoto_fallback: str = "locked_off_static",
) -> OpticalCouplingResult:
    """Katz Optical Coupling Guard (Ch. 12–13): prevent telephoto (>= 75mm) + Z-axis push_in/dolly_in.

    Telephoto compression destroys forward Z-axis parallax, producing a flat digital-zoom look.
    - When `keep_telephoto_lens=True` (e.g. explicit 85mm portrait lock or auto-selected push on CU/ECU):
      keeps the telephoto lens intact and switches movement to a telephoto-compatible move
      (`locked_off_static`, `rack_focus`, `micro_slider_right`, etc.).
    - Otherwise (when Z-axis dolly/push is explicitly intended):
      switches lens to `24mm_wide` (for wide/extreme_wide) or `35mm_story` (with `medium`/`shallow` DoF)
      and attaches an explicit foreground parallax anchor cue for genuine 3D parallax.
    """
    norm_mid = re.sub(r"[\s\-]+", "_", str(movement_id or "").strip().lower()).strip("_")
    sz = str(shot_size or "medium_close_up").strip().lower()

    if norm_mid not in Z_AXIS_DOLLY_PUSH_MOVEMENTS or not is_telephoto_lens(lens_feel):
        return OpticalCouplingResult(
            movement_id=movement_id,
            lens_feel=lens_feel,
            dof=dof,
            adjusted=False,
            adjustment_kind="none",
        )

    if keep_telephoto_lens:
        fb = preferred_telephoto_fallback if preferred_telephoto_fallback in TELEPHOTO_SAFE_MOVEMENTS else "locked_off_static"
        if has_dialogue and fb not in {"locked_off_static", "rack_focus", "micro_slider_right", "micro_slider_left", "over_the_shoulder_tracking"}:
            fb = "locked_off_static"
        return OpticalCouplingResult(
            movement_id=fb,
            lens_feel=lens_feel,
            dof=dof,
            adjusted=True,
            adjustment_kind="switched_movement_for_telephoto",
            reason=(
                f"Katz Optical Coupling Guard: telephoto '{lens_feel}' compresses depth and flattens "
                f"Z-axis '{movement_id}'; switched movement to telephoto-safe '{fb}'."
            ),
        )

    new_lens = "24mm_wide" if sz in {"extreme_wide", "wide"} else "35mm_story"
    new_dof = "deep" if new_lens == "24mm_wide" else ("shallow" if sz in {"close_up", "medium_close_up"} else "medium")
    parallax_cue = (
        "foreground architectural edge, doorframe, or tabletop prop positioned in outer 15% of lens "
        f"for genuine {new_lens.split('_')[0]} 3D Z-axis parallax"
    )
    return OpticalCouplingResult(
        movement_id=movement_id,
        lens_feel=new_lens,
        dof=new_dof,
        adjusted=True,
        adjustment_kind="switched_lens_for_z_dolly",
        foreground_parallax_cue=parallax_cue,
        reason=(
            f"Katz Optical Coupling Guard: replaced telephoto '{lens_feel}' with '{new_lens}' + "
            f"foreground parallax cue so '{movement_id}' renders genuine 3D depth instead of flat zoom."
        ),
    )


def detect_mobile_staging_cue(action: str, story_beat: str = "", scene_context: str = "") -> bool:
    """Detect actor movement in depth (Mobile Staging) where locked-off static camera lets blocking carry motion."""
    blob = f"{story_beat} {action} {scene_context}".strip()
    return bool(_MOBILE_STAGING_RE.search(blob))


def resolve_three_char_eyelines(
    characters: list[str],
    sides: dict[str, str] | None = None,
    *,
    speaker: str | None = None,
    listener: str | None = None,
    staging_pattern: str = "A",
) -> dict[str, Any]:
    """Resolve 180-degree screen sides, frame-third positions, and pair-wise eyelines for 1-4+ characters.

    Eliminates the legacy `"center" -> "camera_left"` collapse by positioning the 3rd character
    at a triangular depth apex (`apex_right` / `apex_left` in Katz `A` or `L` geometry) and
    computing eyeline direction from the actual `(speaker, listener)` spatial pair.
    """
    ordered = [str(c).strip() for c in dict.fromkeys(characters or []) if str(c).strip()]
    preset = {str(k).strip().upper(): str(v).strip().lower() for k, v in (sides or {}).items() if str(k).strip()}

    # Build normalized spatial slots with horizontal coordinate x in (-1.0 left .. +1.0 right)
    slot_map: dict[str, dict[str, Any]] = {}
    used_x: list[float] = []
    for idx, ch in enumerate(ordered):
        ku = ch.upper()
        raw_side = preset.get(ku, "")
        if raw_side == "left":
            x, side_lbl, third = -1.0, "left", "left_third"
        elif raw_side == "right":
            x, side_lbl, third = 1.0, "right", "right_third"
        elif idx == 0 and -1.0 not in used_x:
            x, side_lbl, third = -1.0, "left", "left_third"
        elif idx == 1 and 1.0 not in used_x:
            x, side_lbl, third = 1.0, "right", "right_third"
        else:
            # 3rd+ character occupies Katz triangular/L-pattern depth apex (NOT flat center staring at lens!)
            apex_x = 0.35 if (staging_pattern.upper() == "L" or (idx % 2 == 0)) else -0.35
            side_lbl = "apex_right" if apex_x > 0 else "apex_left"
            third = "right_third" if apex_x > 0 else "left_third"
            x = apex_x
        used_x.append(x)
        slot_map[ku] = {
            "character": ch,
            "side": side_lbl,
            "x": x,
            "frame_third": third,
            "depth_plane": "midground_apex" if abs(x) < 0.8 else "primary_plane",
        }

    spk_u = str(speaker or "").strip().upper()
    lst_u = str(listener or "").strip().upper()
    if spk_u and not lst_u:
        for ku in slot_map:
            if ku != spk_u:
                lst_u = ku
                break

    eyeline = "camera_right"
    frame_third = "left_third"
    look_room_side = "right"
    axis_role = "standard_two_char" if len(slot_map) <= 2 else "triangular_three_char"

    if spk_u and spk_u in slot_map:
        spk_slot = slot_map[spk_u]
        frame_third = spk_slot["frame_third"]
        if lst_u and lst_u in slot_map:
            lst_slot = slot_map[lst_u]
            if lst_slot["x"] >= spk_slot["x"]:
                eyeline = "camera_right"
                look_room_side = "right"
                # Off-center eye rhythm (Katz Ch.6): speaker looking right sits on left third
                if abs(spk_slot["x"]) < 0.8:
                    frame_third = "left_third"
            else:
                eyeline = "camera_left"
                look_room_side = "left"
                if abs(spk_slot["x"]) < 0.8:
                    frame_third = "right_third"
        else:
            eyeline = "camera_right" if spk_slot["x"] <= 0 else "camera_left"
            look_room_side = "right" if eyeline == "camera_right" else "left"
    elif ordered:
        first_slot = slot_map[ordered[0].upper()]
        eyeline = "camera_right" if first_slot["x"] <= 0 else "camera_left"
        frame_third = first_slot["frame_third"]
        look_room_side = "right" if eyeline == "camera_right" else "left"

    return {
        "staging_pattern": staging_pattern.upper() if len(slot_map) >= 3 else ("A" if len(slot_map) == 2 else "I"),
        "axis_role": axis_role,
        "slots": slot_map,
        "speaker": speaker or "",
        "listener": listener or "",
        "eyeline_direction": eyeline,
        "frame_third": frame_third,
        "look_room_side": look_room_side,
        "triangular_group": len(slot_map) >= 3,
    }


@dataclass
class KatzShotStagingDecision:
    """Complete P5 Katz staging & FM-18-safe multi-character framing decision for one shot."""

    mode: str  # dirty_ots | depth_two_shot | depth_three_shot | indirection | silent_master | single_punctuation
    visible_characters: list[str]
    silent_characters: list[str]
    active_speaker_id: str | None
    shot_size: str
    staging_pattern: str  # A | I | L
    staging_position: int  # 1..10
    over_the_shoulder_occluded: bool
    katz_depth_staged: bool
    indirection_mode: str  # none | offscreen_speaker_on_listener | hands_or_prop_reaction | hold_wide_at_climax
    mobile_staging: bool
    withheld_eyeline: bool
    frame_third: str
    look_room_side: str
    eyeline_direction: str
    audio_mode: str
    fm18_unoccluded_speaking_faces: int
    prompt_staging_cue: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def plan_katz_shot_staging(
    *,
    scene_characters: list[str],
    shot_characters: list[str],
    active_speaker_id: str | None,
    has_dialogue: bool,
    dialogue_turn_index: int = 0,
    shot_index_in_scene: int = 0,
    beat_type: str = "",
    emotion: str = "rising_tension",
    action: str = "",
    story_beat: str = "",
    scene_context: str = "",
    sides: dict[str, str] | None = None,
    aspect_ratio: str = "16:9",
) -> KatzShotStagingDecision:
    """Choose FM-18-safe multi-character framing or earned single punctuation using Katz A/I/L & Pos 1–10.

    - Silent / Action / Establishing / Reaction beats with 2–3 chars -> preserves 2–3 visible chars
      (`full_shot`, `two_shot`, `three_shot`, `medium_wide`).
    - Spoken dialogue beats with 2+ chars -> alternates cleanly across:
        turn % 4 == 0: Dirty OTS (`dirty_ots`, FG listener occluded, 2 chars visible)
        turn % 4 == 1: Single Punctuation (`single_punctuation`, 1 char MCU/CU off-center)
        turn % 4 == 2: Depth-Staged Two/Three-Shot (`depth_two_shot` / `depth_three_shot`,
                       Katz A/I/L + Pos 4–10, silent listeners 3/4-back/lips sealed, 2–3 chars visible)
        turn % 4 == 3: Katz Indirection (`indirection`, OFFSCREEN_DIALOGUE over silent listener/2-shot)
    - Guarantees `fm18_unoccluded_speaking_faces <= 1` on EVERY shot!
    """
    pool = [str(c).strip().upper() for c in dict.fromkeys(list(shot_characters or []) + list(scene_characters or [])) if str(c).strip()]
    spk = str(active_speaker_id).strip().upper() if active_speaker_id else None
    if spk and spk not in pool:
        pool.insert(0, spk)

    beat_low = str(beat_type or "").strip().lower()
    emo_low = str(emotion or "").strip().lower()
    is_insert = "insert" in beat_low or "cận đạo cụ" in beat_low
    is_mobile = detect_mobile_staging_cue(action, story_beat, scene_context)
    is_vertical = "9:16" in str(aspect_ratio or "")

    # Determine primary listener(s)
    others = [c for c in pool if c != spk]
    primary_listener = others[0] if others else None
    pattern_default = "I" if is_vertical else ("L" if len(pool) >= 3 else "A")

    eye_info = resolve_three_char_eyelines(
        pool[:3],
        sides,
        speaker=spk or (pool[0] if pool else None),
        listener=primary_listener,
        staging_pattern=pattern_default,
    )

    # 1. Faceless insert
    if is_insert:
        return KatzShotStagingDecision(
            mode="silent_master",
            visible_characters=[],
            silent_characters=[],
            active_speaker_id=None,
            shot_size="insert",
            staging_pattern="I",
            staging_position=1,
            over_the_shoulder_occluded=False,
            katz_depth_staged=False,
            indirection_mode="hands_or_prop_reaction" if has_dialogue else "none",
            mobile_staging=False,
            withheld_eyeline=False,
            frame_third="center",
            look_room_side="balanced",
            eyeline_direction="camera_center",
            audio_mode="offscreen_dialogue" if has_dialogue else "reaction_silent",
            fm18_unoccluded_speaking_faces=0,
            prompt_staging_cue="Tactile insert framing on key prop/hands; zero human speaking faces on camera.",
        )

    # 2. Silent / Establishing / Action / Reaction beats -> preserve 2-3 characters cleanly!
    if not has_dialogue or not spk:
        vis = pool[:3]
        if len(vis) >= 3:
            sz = "three_shot" if ("establish" not in beat_low and shot_index_in_scene > 0) else "full_shot"
            pat = "L" if not is_vertical else "I"
            pos = 9 if emo_low in {"suspicion", "confrontation", "discovery_betrayal"} else 3
        elif len(vis) == 2:
            if "establish" in beat_low or shot_index_in_scene == 0:
                sz = "full_shot"
            elif "reaction" in beat_low:
                sz = "two_shot"
            else:
                sz = "full_shot" if is_mobile else "two_shot"
            pat = "I" if (is_vertical or is_mobile) else "A"
            pos = 10 if emo_low in {"power_shift", "authority"} else (6 if emo_low in {"suspicion", "confrontation"} else 4)
        else:
            sz = "full_shot" if (is_mobile or "establish" in beat_low) else "medium_close_up"
            pat = "I"
            pos = 1

        pos_meta = KATZ_TWO_CHAR_POSITIONS[pos]
        cue = (
            f"{KATZ_STAGING_PATTERNS[pat]['geometry_cue']}; {pos_meta['prompt_cue']}"
            + ("; Mobile Staging: actors move in depth while tripod stays locked off" if is_mobile else "")
            + "; all visible characters silent with lips closed."
        )
        return KatzShotStagingDecision(
            mode="silent_master",
            visible_characters=vis,
            silent_characters=list(vis),
            active_speaker_id=None,
            shot_size=sz,
            staging_pattern=pat,
            staging_position=pos,
            over_the_shoulder_occluded=False,
            katz_depth_staged=len(vis) >= 2,
            indirection_mode="none",
            mobile_staging=is_mobile,
            withheld_eyeline=is_withheld_eyeline_position(pos),
            frame_third=eye_info["frame_third"],
            look_room_side=eye_info["look_room_side"],
            eyeline_direction=eye_info["eyeline_direction"],
            audio_mode="reaction_silent",
            fm18_unoccluded_speaking_faces=0,
            prompt_staging_cue=cue,
        )

    # 3. Single-character scene with spoken dialogue
    if len(pool) <= 1:
        sz = "close_up" if emo_low in {"shock", "discovery_betrayal", "emotional_vulnerability"} else "medium_close_up"
        return KatzShotStagingDecision(
            mode="single_punctuation",
            visible_characters=[spk],
            silent_characters=[],
            active_speaker_id=spk,
            shot_size=sz,
            staging_pattern="I",
            staging_position=1,
            over_the_shoulder_occluded=False,
            katz_depth_staged=False,
            indirection_mode="none",
            mobile_staging=is_mobile,
            withheld_eyeline=False,
            frame_third=eye_info["frame_third"],
            look_room_side=eye_info["look_room_side"],
            eyeline_direction=eye_info["eyeline_direction"],
            audio_mode="single_speaker_dialogue",
            fm18_unoccluded_speaking_faces=1,
            prompt_staging_cue=(
                f"Off-center single-speaker punctuation on {eye_info['frame_third']} with look-room {eye_info['look_room_side']}."
            ),
        )

    # 4. Multi-character spoken dialogue: Katz 4-beat coverage rotation (FM-18 100% safe!)
    slot = int(dialogue_turn_index) % 4

    if slot == 0:
        # Mode 1: Dirty OTS (FG listener occluded shoulder/back-of-head, BG speaker readable)
        vis = [spk, primary_listener] if primary_listener else [spk]
        sil = [primary_listener] if primary_listener else []
        pos = 6
        pat = "A" if not is_vertical else "I"
        return KatzShotStagingDecision(
            mode="dirty_ots",
            visible_characters=vis,
            silent_characters=sil,
            active_speaker_id=spk,
            shot_size="over_the_shoulder",
            staging_pattern=pat,
            staging_position=pos,
            over_the_shoulder_occluded=True,
            katz_depth_staged=True,
            indirection_mode="none",
            mobile_staging=is_mobile,
            withheld_eyeline=False,
            frame_third=eye_info["frame_third"],
            look_room_side=eye_info["look_room_side"],
            eyeline_direction=eye_info["eyeline_direction"],
            audio_mode="single_speaker_dialogue",
            fm18_unoccluded_speaking_faces=1,
            prompt_staging_cue=(
                f"Dirty OTS ({KATZ_STAGING_PATTERNS[pat]['name']}, Pos 6): foreground listener {primary_listener} "
                f"seen strictly from behind shoulder/head (mouth/jaw fully occluded, lips closed); "
                f"active speaker {spk} crisp in midground on {eye_info['frame_third']}."
            ),
        )

    if slot == 2:
        # Mode 2: Depth-Staged Two-Shot or Three-Shot (Katz A/I/L + Pos 4-10, silent listeners 3/4-back / depth-separated)
        if len(pool) >= 3:
            vis = [spk] + others[:2]
            sil = list(others[:2])
            mode_name = "depth_three_shot"
            sz = "three_shot"
            pat = "L" if not is_vertical else "I"
            pos = 9 if emo_low in {"confrontation", "suspicion", "discovery_betrayal"} else 4
        else:
            vis = [spk, primary_listener] if primary_listener else [spk]
            sil = [primary_listener] if primary_listener else []
            mode_name = "depth_two_shot"
            sz = "two_shot"
            pat = "I" if (is_vertical or emo_low in {"suspicion", "rising_tension", "confrontation"}) else "A"
            if emo_low in {"power_shift", "authority"}:
                pos = 10
            elif emo_low in {"confrontation", "discovery_betrayal"}:
                pos = 5
            elif emo_low in {"emotional_vulnerability", "defeat", "humiliation"}:
                pos = 8
            else:
                pos = 4
        pos_meta = KATZ_TWO_CHAR_POSITIONS[pos]
        return KatzShotStagingDecision(
            mode=mode_name,
            visible_characters=vis,
            silent_characters=sil,
            active_speaker_id=spk,
            shot_size=sz,
            staging_pattern=pat,
            staging_position=pos,
            over_the_shoulder_occluded=True,
            katz_depth_staged=True,
            indirection_mode="none",
            mobile_staging=is_mobile,
            withheld_eyeline=is_withheld_eyeline_position(pos),
            frame_third=eye_info["frame_third"],
            look_room_side=eye_info["look_room_side"],
            eyeline_direction=eye_info["eyeline_direction"],
            audio_mode="single_speaker_dialogue",
            fm18_unoccluded_speaking_faces=1,
            prompt_staging_cue=(
                f"{KATZ_STAGING_PATTERNS[pat]['geometry_cue']}; {pos_meta['prompt_cue']}. "
                f"FM-18 lock: ONLY {spk} speaks; silent listener(s) {', '.join(sil)} turned 3/4-back / depth-offset "
                f"with lips completely sealed."
            ),
        )

    if slot == 3:
        # Mode 3: Katz Indirection (OFFSCREEN_DIALOGUE — hold on silent listener or silent 2-shot while speaker speaks offscreen!)
        vis = others[:2] if len(others) >= 2 else ([primary_listener] if primary_listener else [spk])
        # Guarantee speaker is NOT visible in Indirection offscreen mode
        vis = [c for c in vis if c != spk] or ([primary_listener] if primary_listener else [])
        sz = "two_shot" if len(vis) >= 2 else "medium_close_up"
        pat = "I" if is_vertical else "A"
        pos = 6 if len(vis) >= 2 else 1
        lst_eye = resolve_three_char_eyelines(
            pool[:3],
            sides,
            speaker=vis[0] if vis else None,
            listener=spk,
            staging_pattern=pat,
        )
        return KatzShotStagingDecision(
            mode="indirection",
            visible_characters=vis,
            silent_characters=list(vis),
            active_speaker_id=spk,
            shot_size=sz,
            staging_pattern=pat,
            staging_position=pos,
            over_the_shoulder_occluded=False,
            katz_depth_staged=len(vis) >= 2,
            indirection_mode="offscreen_speaker_on_listener",
            mobile_staging=is_mobile,
            withheld_eyeline=False,
            frame_third=lst_eye["frame_third"],
            look_room_side=lst_eye["look_room_side"],
            eyeline_direction=lst_eye["eyeline_direction"],
            audio_mode="offscreen_dialogue",
            fm18_unoccluded_speaking_faces=0,
            prompt_staging_cue=(
                f"Katz Indirection (OFFSCREEN_DIALOGUE): active speaker {spk} speaks offscreen; "
                f"camera holds on silent listener(s) {', '.join(vis)} with lips 100% closed (zero on-camera speaking faces)."
            ),
        )

    # slot == 1: Earned Single-Speaker Punctuation (off-center MCU/CU)
    sz = "close_up" if emo_low in {"shock", "discovery_betrayal", "emotional_vulnerability", "panic"} else "medium_close_up"
    return KatzShotStagingDecision(
        mode="single_punctuation",
        visible_characters=[spk],
        silent_characters=[],
        active_speaker_id=spk,
        shot_size=sz,
        staging_pattern=pattern_default,
        staging_position=1,
        over_the_shoulder_occluded=False,
        katz_depth_staged=False,
        indirection_mode="none",
        mobile_staging=is_mobile,
        withheld_eyeline=False,
        frame_third=eye_info["frame_third"],
        look_room_side=eye_info["look_room_side"],
        eyeline_direction=eye_info["eyeline_direction"],
        audio_mode="single_speaker_dialogue",
        fm18_unoccluded_speaking_faces=1,
        prompt_staging_cue=(
            f"Earned single-speaker punctuation on {spk} placed on {eye_info['frame_third']} "
            f"(look-room {eye_info['look_room_side']}); listener kept offscreen."
        ),
    )


def build_katz_editorial_transition_meta(
    transition_kind: str = "cut",
    *,
    overlap_frames: int = 8,
    graphic_anchor: str = "",
    spatial_vector: str = "",
    indirection_bridge: bool = False,
) -> dict[str, Any]:
    """Build structured Katz editorial continuity & transition metadata (Overlap Action, Graphic/Spatial Match)."""
    kind = re.sub(r"[\s\-]+", "_", str(transition_kind or "cut").strip().lower()).strip("_")
    clamped_overlap = max(6, min(12, int(overlap_frames or 8))) if kind == "overlap_action" else max(0, int(overlap_frames or 0))
    return {
        "transition_kind": kind,
        "overlap_action_frames": clamped_overlap,
        "cut_on_action": kind == "overlap_action",
        "graphic_match_anchor": str(graphic_anchor or "").strip(),
        "spatial_match_vector": str(spatial_vector or "").strip(),
        "indirection_bridge": bool(indirection_bridge),
    }


def audit_fm18_multi_char_safety(shots: list[Any]) -> dict[str, Any]:
    """Audit a sequence of shots (CinematicShotSpec or dict) for FM-18 lip-sync safety & multi-char coverage."""
    violations: list[dict[str, Any]] = []
    multi_char_count = 0
    indirection_count = 0
    spoken_count = 0

    for sh in shots or []:
        if isinstance(sh, dict):
            sid = str(sh.get("shot_id") or "")
            spk = sh.get("active_speaker_id")
            vis = [str(c).upper() for c in (sh.get("visible_characters") or []) if str(c).strip()]
            sil = [str(c).upper() for c in (sh.get("silent_characters") or []) if str(c).strip()]
            sz = str(sh.get("shot_size") or "")
            dlg = str((sh.get("audio") or {}).get("dialogue_text") or sh.get("dialogue_text") or "").strip()
            ks = dict(sh.get("katz_staging") or {})
        else:
            sid = str(getattr(sh, "shot_id", "") or "")
            spk = getattr(sh, "active_speaker_id", None)
            vis = [str(c).upper() for c in (getattr(sh, "visible_characters", None) or []) if str(c).strip()]
            sil = [str(c).upper() for c in (getattr(sh, "silent_characters", None) or []) if str(c).strip()]
            sz = str(getattr(sh, "shot_size", "") or "")
            audio_obj = getattr(sh, "audio", None)
            dlg = str(getattr(audio_obj, "dialogue_text", "") or "").strip() if audio_obj else ""
            ks = dict(getattr(sh, "katz_staging", None) or {})

        spk_u = str(spk).upper() if spk else None
        has_speech = bool(spk_u and dlg)
        if has_speech:
            spoken_count += 1
        if len(vis) >= 2:
            multi_char_count += 1
        if has_speech and spk_u not in vis:
            indirection_count += 1

        if has_speech and spk_u in vis and len(vis) >= 2:
            non_spk = [c for c in vis if c != spk_u]
            undeclared_silent = [c for c in non_spk if c not in sil]
            is_occluded = bool(
                sz == "over_the_shoulder"
                or ks.get("over_the_shoulder_occluded")
                or ks.get("katz_depth_staged")
            )
            if undeclared_silent:
                violations.append(
                    {
                        "shot_id": sid,
                        "code": "FM18_UNDECLARED_SILENT_VISIBLE_FACE",
                        "message": f"Shot {sid} has visible co-present character(s) {undeclared_silent} not listed in silent_characters.",
                    }
                )
            if not is_occluded:
                violations.append(
                    {
                        "shot_id": sid,
                        "code": "FM18_UNOCCLUDED_MULTI_FACE_DIALOGUE",
                        "message": f"Shot {sid} exposes {len(vis)} visible characters during speech without Dirty OTS occlusion or Katz depth staging.",
                    }
                )

    total = len(shots or [])
    return {
        "ok": len(violations) == 0,
        "total_shots": total,
        "spoken_shots": spoken_count,
        "multi_char_shots": multi_char_count,
        "indirection_shots": indirection_count,
        "multi_char_or_indirection_shots": multi_char_count + sum(
            1
            for sh in (shots or [])
            if (
                bool(sh.get("active_speaker_id") if isinstance(sh, dict) else getattr(sh, "active_speaker_id", None))
                and len(sh.get("visible_characters") or [] if isinstance(sh, dict) else getattr(sh, "visible_characters", []) or []) == 1
                and str(sh.get("active_speaker_id") if isinstance(sh, dict) else getattr(sh, "active_speaker_id", "")).upper()
                not in {str(c).upper() for c in (sh.get("visible_characters") or [] if isinstance(sh, dict) else getattr(sh, "visible_characters", []) or [])}
            )
        ),
        "multi_char_ratio": round(multi_char_count / total, 4) if total else 0.0,
        "violation_count": len(violations),
        "violations": violations,
    }
