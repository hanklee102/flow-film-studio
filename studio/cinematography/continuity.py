"""Phase 8 — Camera & Spatial Continuity Engine.

Tracks across every scene:
- Character screen positions & eyeline directions
- 180-degree camera axis side (flagging unintended axis crossings)
- Screen direction of movement
- Background landmark & lighting direction consistency
- Subject distance / shot scale progression
- Prop and costume state continuity
- Movement endpoint handoff between consecutive shots
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import re
from typing import Any, Sequence

from .katz_staging import is_withheld_eyeline_position
from .shot_planner import CinematicShotSpec

__all__ = [
    "ContinuityIssue",
    "ContinuityValidationReport",
    "SpatialContinuityEngine",
]

_EMPTY_CROWD_RE = re.compile(
    r"\b(?:"
    r"empty\s+(?:chairs?|seats?|pews?|aisle|room|hall|restaurant|venue|background|audience)|"
    r"unoccupied\s+(?:chairs?|seats?|pews?)|"
    r"(?:no|zero)\s+(?:guests?|crowd|audience|extras?|spectators?)|"
    r"(?:zero|no)\s+(?:unprompted\s+)?extra\s+(?:person(?:/shoulder)?|people)|"
    r"deserted\s+(?:room|hall|garden|venue)"
    r")\b",
    flags=re.IGNORECASE,
)

_POSITIVE_CROWD_RE = re.compile(
    r"(?<!no\s)(?<!zero\s)\b("
    r"guests?|crowds?|audience|spectators?|applaud(?:ing|s)?|cheering|"
    r"congregation|bystanders?|wedding\s+guests?|packed\s+(?:room|hall|chairs?)|"
    r"soft-focus\s+(?:audience|guests?|patrons?|diners?)"
    r")\b",
    flags=re.IGNORECASE,
)

_CROWD_LOCK_STATE_RE = re.compile(
    r"Crowd\s+(?:Consistency\s+)?Lock\s*\((empty|full_audience|sparse_background)\)",
    flags=re.IGNORECASE,
)

_CROWD_BOILERPLATE_STRIP_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\[\s*Crowd\s+(?:Consistency\s+)?Lock[^\]]*\]", flags=re.IGNORECASE),
    re.compile(r"\[\s*Raw\s+Clip\s+Hygiene[^\]]*\]", flags=re.IGNORECASE),
    re.compile(r"Crowd\s+(?:Consistency\s+)?Lock(?:\s*\([^)]*\))*:\s*[^.\n]*(?:\.|$)", flags=re.IGNORECASE),
    re.compile(r"Raw\s+Clip\s+Hygiene:\s*[^.\n]*(?:\.|$)", flags=re.IGNORECASE),
    re.compile(r"(?:^|\s)Hygiene:\s*Clean\s+raw\s+stem\s+only[^.\n]*(?:\.|$)", flags=re.IGNORECASE),
    re.compile(
        r"(?:\[\s*12_NEGATIVE_CONSTRAINTS\s*\]\s*)?Negative\s+Constraints:\s*[^\n]*?(?:\.(?=\s|$)|(?=\s*\[\s*13_)|\n|$)",
        flags=re.IGNORECASE,
    ),
    re.compile(r"(?:\[\s*10_EXACT_DIALOGUE\s*\]\s*)?Exact\s+Dialogue[^\n]*", flags=re.IGNORECASE),
    re.compile(r"Audio\s*&\s*Dialogue:[^\n]*", flags=re.IGNORECASE),
    re.compile(r"delivers\s+line[^:\n]*:\s*'(?:[^']|(?<=\w)'(?=\w))*'", flags=re.IGNORECASE),
)


def _strip_crowd_boilerplate_clauses(text: str) -> str:
    """Strip Crowd Consistency Lock, Raw Clip Hygiene, and Negative Constraints clauses before positive crowd scan."""
    if not text:
        return ""
    cleaned = text
    for pat in _CROWD_BOILERPLATE_STRIP_PATTERNS:
        cleaned = pat.sub(" ", cleaned)
    return re.sub(r"\s{2,}", " ", cleaned).strip()


def _norm_costume_slug(val: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(val or "").strip().lower()).strip("_")


def _outfit_matches_state(outfit: str, state_label: str) -> bool:
    o_slug = _norm_costume_slug(outfit)
    s_slug = _norm_costume_slug(state_label)
    if not o_slug or not s_slug:
        return False
    if o_slug == s_slug:
        return True
    return bool(re.search(rf"(?:^|_){re.escape(s_slug)}(?:_|$)", o_slug))


def _matches_costume_pair(prev_outfit: str, new_outfit: str, src_label: str, dst_label: str) -> bool:
    if _norm_costume_slug(src_label) == _norm_costume_slug(dst_label):
        return False
    if not (_outfit_matches_state(prev_outfit, src_label) and _outfit_matches_state(new_outfit, dst_label)):
        return False
    # Prevent matching a reverse rollback when dst_label was already active in prev_outfit
    if _norm_costume_slug(prev_outfit) != _norm_costume_slug(src_label) and _outfit_matches_state(prev_outfit, dst_label):
        return False
    return True


_TRANSITION_WRAPPER_KEYS: frozenset[str] = frozenset(
    {
        "costume_transition_pairs",
        "transition_pairs",
        "pairs",
        "transitions",
        "allowed_transitions",
        "allowed_pairs",
        "chain",
        "states",
    }
)


def _check_transition_spec(
    char_id: str,
    prev_outfit: str,
    new_outfit: str,
    spec: Any,
) -> bool:
    if not spec:
        return False
    if spec is True:
        return True
    if isinstance(spec, str):
        s = spec.strip()
        if not s:
            return False
        if "->" in s:
            parts = [p.strip() for p in s.split("->") if p.strip()]
            for a, b in zip(parts, parts[1:]):
                if _matches_costume_pair(prev_outfit, new_outfit, a, b):
                    return True
            return False
        # Non-empty event reason marker on shot (e.g. "wine_splash_event")
        return True

    if isinstance(spec, dict):
        # Support explicit pair dict: {"from": ..., "to": ...} / {"from_state": ..., "to_state": ...}
        src_val = spec.get("from") or spec.get("source") or spec.get("from_state")
        dst_val = spec.get("to") or spec.get("target") or spec.get("to_state")
        if isinstance(src_val, str) and isinstance(dst_val, str):
            owner = str(spec.get("character_id") or spec.get("character") or "*").strip().upper()
            if owner in {"*", char_id.upper()} and _matches_costume_pair(prev_outfit, new_outfit, src_val, dst_val):
                return True

        for k, v in spec.items():
            k_str = str(k).strip()
            k_low = k_str.lower()
            # Wrapper keys inside character or global transition dicts (e.g. reference_specs.json["allowed_costume_transitions"])
            if k_low in _TRANSITION_WRAPPER_KEYS:
                if isinstance(v, (set, frozenset, list, tuple)):
                    if any(isinstance(item, (tuple, list, dict)) for item in v) or any(
                        isinstance(item, str) and "->" in item for item in v
                    ):
                        if _check_transition_spec(char_id, prev_outfit, new_outfit, v):
                            return True
                    elif isinstance(v, (list, tuple)) and len(v) >= 2 and all(isinstance(item, str) for item in v):
                        for a, b in zip(v, v[1:]):
                            if _matches_costume_pair(prev_outfit, new_outfit, str(a), str(b)):
                                return True
                elif isinstance(v, dict) and _check_transition_spec(char_id, prev_outfit, new_outfit, v):
                    return True
                continue
            # Character-scoped sub-spec (e.g. {"HANNAH": {("CLEAN", "WINE_STAINED")}} or {"HANNAH": True})
            if k_str.upper() in {"*", char_id.upper()} and not _outfit_matches_state(prev_outfit, k_str):
                if v is True or (isinstance(v, str) and _check_transition_spec(char_id, prev_outfit, new_outfit, v)):
                    return True
                if isinstance(v, dict) and _check_transition_spec(char_id, prev_outfit, new_outfit, v):
                    return True
                if isinstance(v, (set, frozenset, list, tuple)):
                    # Either pairs {(src, dst)}, dicts [{"from":..,"to":..}], "A->B" strings, ordered chain, or target set
                    if any(isinstance(item, (tuple, list, dict)) for item in v) or any(
                        isinstance(item, str) and "->" in item for item in v
                    ):
                        if _check_transition_spec(char_id, prev_outfit, new_outfit, v):
                            return True
                    elif isinstance(v, (list, tuple)) and len(v) >= 2:
                        for a, b in zip(v, v[1:]):
                            if _matches_costume_pair(prev_outfit, new_outfit, str(a), str(b)):
                                return True
                    else:
                        for dst in v:
                            if _outfit_matches_state(new_outfit, str(dst)) and not _outfit_matches_state(prev_outfit, str(dst)):
                                return True
            # State-graph mapping: from_state -> {to_states}
            if isinstance(v, (set, frozenset, list, tuple)):
                for dst in v:
                    if isinstance(dst, str) and _matches_costume_pair(prev_outfit, new_outfit, k_str, dst):
                        return True
            elif isinstance(v, str) and _matches_costume_pair(prev_outfit, new_outfit, k_str, v):
                return True
        return False

    if isinstance(spec, (set, frozenset, list, tuple)):
        for item in spec:
            if isinstance(item, (tuple, list)):
                if len(item) == 2 and _matches_costume_pair(prev_outfit, new_outfit, str(item[0]), str(item[1])):
                    return True
                if (
                    len(item) == 3
                    and str(item[0]).strip().upper() in {"*", char_id.upper()}
                    and _matches_costume_pair(prev_outfit, new_outfit, str(item[1]), str(item[2]))
                ):
                    return True
            elif isinstance(item, dict):
                if _check_transition_spec(char_id, prev_outfit, new_outfit, item):
                    return True
            elif isinstance(item, str):
                if "->" in item:
                    if _check_transition_spec(char_id, prev_outfit, new_outfit, item):
                        return True
                elif item.strip().upper() in {"*", char_id.upper()}:
                    return True
        return False

    return False


@dataclass(frozen=True)
class ContinuityIssue:
    code: str
    severity: str  # ERROR | WARNING
    shot_id: str
    previous_shot_id: str | None
    message: str
    remediation: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ContinuityValidationReport:
    status: str  # PASS | REVIEW_REQUIRED | FAIL
    total_shots_checked: int
    scenes_checked: int
    error_count: int
    warning_count: int
    issues: list[ContinuityIssue] = field(default_factory=list)
    scene_axis_map: dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "total_shots_checked": self.total_shots_checked,
            "scenes_checked": self.scenes_checked,
            "error_count": self.error_count,
            "warning_count": self.warning_count,
            "scene_axis_map": dict(self.scene_axis_map),
            "issues": [i.to_dict() for i in self.issues],
        }


class SpatialContinuityEngine:
    """Validates spatial, optical, and editorial continuity across shots within each scene."""

    _OPPOSITE_EYELINES: dict[str, str] = {
        "camera_left": "camera_right",
        "camera_right": "camera_left",
        "off_screen_left": "off_screen_right",
        "off_screen_right": "off_screen_left",
    }

    def __init__(
        self,
        *,
        allowed_costume_transitions: set[tuple[str, str]] | dict[str, Any] | Sequence[tuple[str, str]] | None = None,
    ) -> None:
        self.allowed_costume_transitions = allowed_costume_transitions

    def validate_plan(
        self,
        shots: list[CinematicShotSpec],
        *,
        allowed_costume_transitions: set[tuple[str, str]] | dict[str, Any] | Sequence[tuple[str, str]] | None = None,
    ) -> ContinuityValidationReport:
        eff_costume_transitions = (
            allowed_costume_transitions
            if allowed_costume_transitions is not None
            else self.allowed_costume_transitions
        )
        issues: list[ContinuityIssue] = []
        scene_axis_map: dict[str, str] = {}
        scenes_seen: set[str] = set()

        prev_by_scene: dict[str, CinematicShotSpec] = {}
        scene_costumes: dict[str, dict[str, str]] = {}
        scene_lighting: dict[str, str] = {}
        scene_world_lighting: dict[str, str] = {}
        scene_speaker_eyeline: dict[str, dict[str, str]] = {}
        scene_pair_eyeline: dict[str, dict[tuple[str, str], str]] = {}
        scene_neutral_bridge: dict[str, bool] = {}

        # Pre-compute distinct characters per scene for 3+ character triangular axis handling
        scene_char_pool: dict[str, set[str]] = {}
        for sh in shots:
            pool = scene_char_pool.setdefault(sh.scene_id, set())
            if sh.active_speaker_id:
                pool.add(str(sh.active_speaker_id).upper())
            for vc in sh.visible_characters or []:
                pool.add(str(vc).upper())

        _LEGAL_CROSS_METHODS = frozenset({"pivot_shot", "character_cross", "traveling_camera", "neutral_on_line"})

        for shot in shots:
            sc = shot.scene_id
            scenes_seen.add(sc)
            cont = shot.camera_continuity
            prev = prev_by_scene.get(sc)
            speaker_map = scene_speaker_eyeline.setdefault(sc, {})
            pair_map = scene_pair_eyeline.setdefault(sc, {})
            is_three_plus = len(scene_char_pool.get(sc, set())) >= 3 or cont.staging_pattern in {"A", "L"} and len(scene_char_pool.get(sc, set())) >= 3

            # 1. Establish or verify 180-degree camera axis within scene (with Katz neutral-bridge & 4 legal crossing fixes)
            if cont.axis_side == "center_axis" or cont.crossing_method == "neutral_on_line":
                # Neutral on-the-line shot (Katz Fig. 6.20): does NOT disable 180° checking if Shot 1,
                # and serves as a legal bridge allowing a clean axis shift on the following shot.
                if sc in scene_axis_map and scene_axis_map[sc] != "center_axis":
                    scene_neutral_bridge[sc] = True
            elif sc not in scene_axis_map or scene_axis_map[sc] == "center_axis":
                scene_axis_map[sc] = cont.axis_side
                scene_neutral_bridge[sc] = False
            else:
                expected_axis = scene_axis_map[sc]
                if cont.axis_side != expected_axis:
                    if scene_neutral_bridge.get(sc):
                        # Legal Crossing Method #4: post-neutral-bridge establishes new axis cleanly
                        scene_axis_map[sc] = cont.axis_side
                        scene_neutral_bridge[sc] = False
                        speaker_map.clear()
                        pair_map.clear()
                    elif cont.intentional_axis_cross:
                        has_justification = bool(cont.axis_cross_justification.strip()) or (
                            cont.crossing_method in _LEGAL_CROSS_METHODS
                        )
                        if not has_justification:
                            issues.append(
                                ContinuityIssue(
                                    code="AXIS_CROSS_UNJUSTIFIED",
                                    severity="WARNING",
                                    shot_id=shot.shot_id,
                                    previous_shot_id=prev.shot_id if prev else None,
                                    message=(
                                        f"Shot {shot.shot_id} marks intentional_axis_cross=True "
                                        f"({expected_axis} -> {cont.axis_side}) without written justification."
                                    ),
                                    remediation="Provide explicit axis_cross_justification or crossing_method, or restore original axis_side.",
                                )
                            )
                        else:
                            # Valid intentional axis cross updates the new scene axis AND resets/flips speaker eyelines!
                            scene_axis_map[sc] = cont.axis_side
                            flipped = {
                                spk_k: self._OPPOSITE_EYELINES.get(eye_v, eye_v)
                                for spk_k, eye_v in speaker_map.items()
                            }
                            speaker_map.clear()
                            speaker_map.update(flipped)
                            pair_map.clear()
                    else:
                        issues.append(
                            ContinuityIssue(
                                code="UNINTENDED_180_AXIS_CROSS",
                                severity="ERROR",
                                shot_id=shot.shot_id,
                                previous_shot_id=prev.shot_id if prev else None,
                                message=(
                                    f"Unintended 180-degree axis violation in {sc} at {shot.shot_id}: "
                                    f"expected '{expected_axis}', got '{cont.axis_side}'."
                                ),
                                remediation=(
                                    f"Keep axis_side='{expected_axis}' or mark intentional_axis_cross=True "
                                    "with a clear dramatic justification and bridge shot."
                                ),
                            )
                        )
                else:
                    scene_neutral_bridge[sc] = False

            # 2. Verify dialogue shot-reverse-shot eyeline complementarity (3+ char triangular & Katz Pos 4-9 aware)
            cur_withheld = bool(cont.withheld_eyeline or is_withheld_eyeline_position(cont.staging_position))
            prev_withheld = bool(
                prev is not None
                and (
                    prev.camera_continuity.withheld_eyeline
                    or is_withheld_eyeline_position(prev.camera_continuity.staging_position)
                )
            )
            is_indirection_offscreen = bool(
                shot.active_speaker_id and shot.visible_characters and shot.active_speaker_id not in shot.visible_characters
            )
            if (
                shot.active_speaker_id
                and not is_indirection_offscreen
                and cont.eyeline_direction in self._OPPOSITE_EYELINES
            ):
                tgt_lst = str(cont.target_listener_id or "").strip().upper()
                if is_three_plus and tgt_lst:
                    # Pair-wise triangular eyeline lock: same (speaker, listener) pair stays locked,
                    # while turning from Listener A to Listener B in a 3-person triangle is legal!
                    pair_key = (shot.active_speaker_id.upper(), tgt_lst)
                    prev_pair_eye = pair_map.get(pair_key)
                    if (
                        prev_pair_eye
                        and prev_pair_eye != cont.eyeline_direction
                        and not cont.intentional_axis_cross
                        and not cur_withheld
                    ):
                        issues.append(
                            ContinuityIssue(
                                code="SPEAKER_EYELINE_FLIP",
                                severity="ERROR",
                                shot_id=shot.shot_id,
                                previous_shot_id=prev.shot_id if prev else None,
                                message=(
                                    f"Speaker '{shot.active_speaker_id}' flipped eyeline toward '{tgt_lst}' within {sc}: "
                                    f"was '{prev_pair_eye}', now '{cont.eyeline_direction}'."
                                ),
                                remediation=f"Restore {shot.active_speaker_id}->{tgt_lst} eyeline to '{prev_pair_eye}'.",
                            )
                        )
                    else:
                        pair_map[pair_key] = cont.eyeline_direction
                elif not is_three_plus:
                    prev_eye_for_speaker = speaker_map.get(shot.active_speaker_id)
                    if (
                        prev_eye_for_speaker
                        and prev_eye_for_speaker != cont.eyeline_direction
                        and not cont.intentional_axis_cross
                        and not cur_withheld
                    ):
                        issues.append(
                            ContinuityIssue(
                                code="SPEAKER_EYELINE_FLIP",
                                severity="ERROR",
                                shot_id=shot.shot_id,
                                previous_shot_id=prev.shot_id if prev else None,
                                message=(
                                    f"Speaker '{shot.active_speaker_id}' flipped eyeline within {sc}: "
                                    f"was '{prev_eye_for_speaker}', now '{cont.eyeline_direction}'."
                                ),
                                remediation=f"Restore {shot.active_speaker_id} eyeline to '{prev_eye_for_speaker}'.",
                            )
                        )
                    else:
                        speaker_map[shot.active_speaker_id] = cont.eyeline_direction

                # Check consecutive opposing speakers look toward each other (opposite eyelines)
                # Exempt: intentional axis cross, Katz Pos 4-9 withheld eyeline tension, or 3+ char
                # triangular cut where speaker addresses a 3rd party (not prev.active_speaker_id).
                prev_offscreen = bool(
                    prev is not None
                    and prev.active_speaker_id
                    and prev.visible_characters
                    and prev.active_speaker_id not in prev.visible_characters
                )
                same_dyad = True
                if is_three_plus and prev is not None and prev.active_speaker_id:
                    prev_tgt = str(prev.camera_continuity.target_listener_id or "").strip().upper()
                    if (tgt_lst and tgt_lst != prev.active_speaker_id.upper()) or (
                        prev_tgt and prev_tgt != shot.active_speaker_id.upper()
                    ):
                        same_dyad = False

                if (
                    prev is not None
                    and not prev_offscreen
                    and prev.active_speaker_id
                    and prev.active_speaker_id != shot.active_speaker_id
                    and prev.camera_continuity.eyeline_direction in self._OPPOSITE_EYELINES
                    and not cont.intentional_axis_cross
                    and not cur_withheld
                    and not prev_withheld
                    and same_dyad
                ):
                    if prev.camera_continuity.eyeline_direction == cont.eyeline_direction:
                        issues.append(
                            ContinuityIssue(
                                code="OPPOSING_SPEAKERS_SAME_EYELINE",
                                severity="ERROR",
                                shot_id=shot.shot_id,
                                previous_shot_id=prev.shot_id,
                                message=(
                                    f"Conversation mismatch between {prev.shot_id} ({prev.active_speaker_id}) "
                                    f"and {shot.shot_id} ({shot.active_speaker_id}): both look '{cont.eyeline_direction}'."
                                ),
                                remediation=(
                                    f"Set {shot.shot_id} eyeline_direction to "
                                    f"'{self._OPPOSITE_EYELINES[prev.camera_continuity.eyeline_direction]}'."
                                ),
                            )
                        )

            # 3. Lighting direction consistency within scene (supports world-space reverse-angle key_left <-> key_right!)
            if cont.lighting_direction:
                wl_key = str(cont.world_lighting_key or "").strip().lower()
                if sc not in scene_lighting:
                    scene_lighting[sc] = cont.lighting_direction
                    if wl_key:
                        scene_world_lighting[sc] = wl_key
                elif scene_lighting[sc] != cont.lighting_direction:
                    same_world_light = bool(wl_key and scene_world_lighting.get(sc) == wl_key)
                    mirrored_pair = (
                        scene_lighting[sc].replace("key_left", "KEY_SIDE")
                        == cont.lighting_direction.replace("key_right", "KEY_SIDE")
                        or scene_lighting[sc].replace("key_right", "KEY_SIDE")
                        == cont.lighting_direction.replace("key_left", "KEY_SIDE")
                    )
                    if not (same_world_light and mirrored_pair):
                        issues.append(
                            ContinuityIssue(
                                code="LIGHTING_DIRECTION_DRIFT",
                                severity="WARNING",
                                shot_id=shot.shot_id,
                                previous_shot_id=prev.shot_id if prev else None,
                                message=(
                                    f"Lighting direction changed in {sc} at {shot.shot_id}: "
                                    f"'{scene_lighting[sc]}' -> '{cont.lighting_direction}'."
                                ),
                                remediation=f"Keep lighting_direction consistent ('{scene_lighting[sc]}') across {sc} or declare matching world_lighting_key for reverse shots.",
                            )
                        )

            # 4. Costume state consistency within scene (supporting planned physical costume transitions)
            costume_track = scene_costumes.setdefault(sc, {})
            shot_meta = getattr(shot, "metadata", None)
            meta_dict = shot_meta if isinstance(shot_meta, dict) else {}
            cont_marker = (
                getattr(cont, "scripted_costume_transition", None)
                or getattr(cont, "costume_transition", None)
                or getattr(cont, "allowed_costume_transitions", None)
            )
            meta_marker = (
                meta_dict.get("scripted_costume_transition")
                or meta_dict.get("costume_transition")
                or meta_dict.get("allowed_costume_transitions")
            )
            for char_id, outfit in cont.costume_state.items():
                if not outfit:
                    continue
                if char_id in costume_track and costume_track[char_id] != outfit:
                    prev_outfit = costume_track[char_id]
                    is_scripted = (
                        _check_transition_spec(char_id, prev_outfit, outfit, eff_costume_transitions)
                        or _check_transition_spec(char_id, prev_outfit, outfit, cont_marker)
                        or _check_transition_spec(char_id, prev_outfit, outfit, meta_marker)
                    )
                    if is_scripted:
                        costume_track[char_id] = outfit
                    else:
                        issues.append(
                            ContinuityIssue(
                                code="COSTUME_CONTINUITY_DRIFT",
                                severity="ERROR",
                                shot_id=shot.shot_id,
                                previous_shot_id=prev.shot_id if prev else None,
                                message=(
                                    f"Costume drift for '{char_id}' in {sc} at {shot.shot_id}: "
                                    f"'{prev_outfit}' -> '{outfit}'."
                                ),
                                remediation=f"Lock '{char_id}' costume to '{prev_outfit}' throughout {sc}.",
                            )
                        )
                else:
                    costume_track[char_id] = outfit

            # 5. Movement endpoint / screen direction jarring reversals
            if prev is not None:
                prev_dir = prev.camera_continuity.screen_direction
                cur_dir = cont.screen_direction
                if (
                    (prev_dir == "left_to_right" and cur_dir == "right_to_left")
                    or (prev_dir == "right_to_left" and cur_dir == "left_to_right")
                ) and not cont.intentional_axis_cross:
                    issues.append(
                        ContinuityIssue(
                            code="SCREEN_DIRECTION_REVERSAL",
                            severity="WARNING",
                            shot_id=shot.shot_id,
                            previous_shot_id=prev.shot_id,
                            message=(
                                f"Screen direction reversed abruptly from '{prev_dir}' ({prev.shot_id}) "
                                f"to '{cur_dir}' ({shot.shot_id})."
                            ),
                            remediation="Insert a neutral head-on cutaway or preserve screen direction.",
                        )
                    )

                # Flag unmotivated jump cuts (identical shot_size, identical speaker, identical angle/eyeline, both static)
                if (
                    prev.active_speaker_id == shot.active_speaker_id
                    and prev.shot_size == shot.shot_size
                    and prev.camera_continuity.eyeline_direction == cont.eyeline_direction
                    and prev.camera_movement.movement_id == "locked_off_static"
                    and shot.camera_movement.movement_id == "locked_off_static"
                    and shot.transition_in == "cut"
                ):
                    issues.append(
                        ContinuityIssue(
                            code="POTENTIAL_JUMP_CUT",
                            severity="WARNING",
                            shot_id=shot.shot_id,
                            previous_shot_id=prev.shot_id,
                            message=(
                                f"Consecutive static {shot.shot_size} shots on same speaker "
                                f"({prev.shot_id} -> {shot.shot_id}) risk a visual jump cut."
                            ),
                            remediation="Change shot scale by >= 1 step, shift camera angle >= 30 degrees, insert a silent reaction cutaway, or cut to Dirty OTS / Depth Two-Shot.",
                        )
                    )

            prev_by_scene[sc] = shot

        errors = sum(1 for i in issues if i.severity == "ERROR")
        warnings = sum(1 for i in issues if i.severity == "WARNING")
        if errors > 0:
            status = "FAIL"
        elif warnings > 0:
            status = "REVIEW_REQUIRED"
        else:
            status = "PASS"

        return ContinuityValidationReport(
            status=status,
            total_shots_checked=len(shots),
            scenes_checked=len(scenes_seen),
            error_count=errors,
            warning_count=warnings,
            issues=issues,
            scene_axis_map=scene_axis_map,
        )

    @staticmethod
    def _extract_shot_crowd_text(shot: Any, prompt_entry: Any = None) -> tuple[str, str, str, str]:
        """Extract (shot_id, scene_id, sanitized_visual_text, explicit_crowd_state) from shot object or dict."""
        if isinstance(shot, dict):
            sid = str(shot.get("shot_id") or "")
            scid = str(shot.get("scene_id") or "")
            explicit = str(shot.get("crowd_state") or "").strip().lower()
            parts = [
                str(shot.get("action") or ""),
                str(shot.get("prompt") or ""),
                str(shot.get("full_prompt") or ""),
                str(shot.get("scene_context") or ""),
                str(shot.get("acting_direction") or ""),
                str(shot.get("story_beat") or ""),
            ]
        else:
            sid = str(getattr(shot, "shot_id", "") or "")
            scid = str(getattr(shot, "scene_id", "") or "")
            explicit = str(getattr(shot, "crowd_state", "") or "").strip().lower()
            cont = getattr(shot, "camera_continuity", None)
            parts = [
                str(getattr(shot, "action", "") or ""),
                str(getattr(shot, "prompt", "") or ""),
                str(getattr(shot, "scene_context", "") or ""),
                str(getattr(shot, "acting_direction", "") or ""),
                str(getattr(shot, "story_beat", "") or ""),
                str(getattr(cont, "background_landmark", "") or "") if cont is not None else "",
            ]

        if prompt_entry is not None:
            if hasattr(prompt_entry, "full_prompt"):
                parts.append(str(prompt_entry.full_prompt))
            elif isinstance(prompt_entry, dict):
                parts.append(str(prompt_entry.get("full_prompt") or prompt_entry.get("prompt") or ""))
            else:
                parts.append(str(prompt_entry))

        raw_combined = "\n".join(p for p in parts if p).strip()
        if not explicit:
            m_lock = _CROWD_LOCK_STATE_RE.search(raw_combined)
            if m_lock:
                explicit = m_lock.group(1).strip().lower()
        sanitized = _strip_crowd_boilerplate_clauses(raw_combined)
        return sid, scid, sanitized, explicit

    def validate_scene_crowd_continuity(
        self,
        shots: Sequence[Any],
        *,
        prompts_by_shot: dict[str, Any] | None = None,
        scene_specs: dict[str, Any] | Sequence[Any] | None = None,
    ) -> ContinuityValidationReport:
        """Validate background crowd consistency across shots within every scene.

        Emits `CROWD_CONTINUITY_CONFLICT` when shots within the same scene contradict
        each other on crowd presence (e.g. empty chairs vs applauding guests) or violate
        a `SceneSpec.crowd_state` lock.
        """
        prompts = prompts_by_shot or {}
        scene_map: dict[str, str] = {}
        if isinstance(scene_specs, dict):
            for k, v in scene_specs.items():
                cs = v.crowd_state if hasattr(v, "crowd_state") else (v.get("crowd_state") if isinstance(v, dict) else str(v))
                scene_map[str(k)] = str(cs or "unspecified").strip().lower()
        elif scene_specs is not None:
            for v in scene_specs:
                scid = str(getattr(v, "scene_id", "") if not isinstance(v, dict) else v.get("scene_id", ""))
                cs = getattr(v, "crowd_state", "unspecified") if not isinstance(v, dict) else v.get("crowd_state", "unspecified")
                if scid:
                    scene_map[scid] = str(cs or "unspecified").strip().lower()

        by_scene: dict[str, list[tuple[str, bool, bool, str, str]]] = {}
        scenes_seen: set[str] = set()

        for sh in shots:
            sid, scid, text, explicit_cs = self._extract_shot_crowd_text(
                sh, prompts.get(getattr(sh, "shot_id", None) if not isinstance(sh, dict) else sh.get("shot_id"))
            )
            scenes_seen.add(scid)
            has_empty = bool(_EMPTY_CROWD_RE.search(text)) or explicit_cs == "empty"
            has_crowd = bool(_POSITIVE_CROWD_RE.search(text)) or explicit_cs in {"full_audience", "sparse_background"}
            by_scene.setdefault(scid, []).append((sid, has_empty, has_crowd, explicit_cs, text))

        issues: list[ContinuityIssue] = []
        for scid, entries in by_scene.items():
            locked_state = scene_map.get(scid, "unspecified")
            empty_shots = [sid for sid, emp, _crd, _ecs, _txt in entries if emp]
            crowd_shots = [sid for sid, _emp, crd, _ecs, _txt in entries if crd]

            # 1. Check against explicit SceneSpec.crowd_state lock
            if locked_state == "empty":
                for sid, _emp, crd, _ecs, _txt in entries:
                    if crd:
                        issues.append(
                            ContinuityIssue(
                                code="CROWD_CONTINUITY_CONFLICT",
                                severity="ERROR",
                                shot_id=sid,
                                previous_shot_id=empty_shots[0] if empty_shots else None,
                                message=(
                                    f"CROWD_CONTINUITY_CONFLICT in {scid} at {sid}: shot calls for crowd/guests/audience "
                                    "while scene crowd_state='empty'."
                                ),
                                remediation="Remove guests/audience cues from shot or update SceneSpec.crowd_state.",
                            )
                        )
            elif locked_state in {"full_audience", "sparse_background"}:
                for sid, emp, _crd, _ecs, _txt in entries:
                    if emp:
                        issues.append(
                            ContinuityIssue(
                                code="CROWD_CONTINUITY_CONFLICT",
                                severity="ERROR",
                                shot_id=sid,
                                previous_shot_id=crowd_shots[0] if crowd_shots else None,
                                message=(
                                    f"CROWD_CONTINUITY_CONFLICT in {scid} at {sid}: shot calls for empty/zero-extra "
                                    f"background while scene crowd_state='{locked_state}'."
                                ),
                                remediation=f"Remove empty/zero-extra constraints so {sid} preserves scene '{locked_state}'.",
                            )
                        )

            # 2. Check intra-scene contradiction across shots (empty vs crowd)
            if empty_shots and crowd_shots and locked_state == "unspecified":
                for sid in crowd_shots:
                    prev_sid = next((e for e in empty_shots if e != sid), empty_shots[0])
                    issues.append(
                        ContinuityIssue(
                            code="CROWD_CONTINUITY_CONFLICT",
                            severity="ERROR",
                            shot_id=sid,
                            previous_shot_id=prev_sid,
                            message=(
                                f"CROWD_CONTINUITY_CONFLICT in {scid}: shot {sid} depicts crowd/guests "
                                f"contradicting empty-background shot(s) {empty_shots}."
                            ),
                            remediation=(
                                f"Lock SceneSpec.crowd_state for {scid} (either 'full_audience' with soft-focus "
                                "background extras across all shots, or 'empty' across all shots)."
                            ),
                        )
                    )

        errors = sum(1 for i in issues if i.severity == "ERROR")
        warnings = sum(1 for i in issues if i.severity == "WARNING")
        status = "FAIL" if errors > 0 else ("REVIEW_REQUIRED" if warnings > 0 else "PASS")
        return ContinuityValidationReport(
            status=status,
            total_shots_checked=len(shots),
            scenes_checked=len(scenes_seen),
            error_count=errors,
            warning_count=warnings,
            issues=issues,
            scene_axis_map={},
        )
