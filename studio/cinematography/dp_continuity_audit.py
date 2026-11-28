"""Master-DP, Camera-Movement & Cross-Scene Continuity Audit Engine (`QA_02C_DP_CONTINUITY`).

Catches structural cinematography and continuity defects BEFORE spending video credits:
1. 180-degree Screen-Order Flip detector (`SCREEN_ORDER_FLIP`): flags consecutive/same-scene
   multi-character shots on the same axis that reverse the left-to-right order of characters.
2. Pure Jump-Cut detector (`CONSECUTIVE_JUMP_CUT`): flags adjacent same-scene shots with
   identical shot_size + axis_side + location_ref + visible_characters.
3. Master-DP Variety & Power-Angle checks (`DP_INSERT_CU_DEFICIT`, `DP_LENS_POVERTY`,
   `DP_FLAT_CAMERA_LEVEL_POVERTY`): prevents flat 100% eye-level / 99% 35+50mm / 0% insert plans.
4. Camera Movement Physics & Choreography checks:
   - Push/Zoom <= 20%, zero consecutive, cooldown >= 2 shots (`PUSH_ZOOM_CAP_EXCEEDED`).
   - Optical Coupling: zero >=75mm + Z-dolly (`OPTICAL_COUPLING_VIOLATION`).
   - Zero `over_the_shoulder_tracking` on non-OTS static `two_shot`s (`MOVEMENT_SHOT_SIZE_CONFLICT`).
   - Zero `foreground_reveal` on tight CU/ECU/insert/MCU lacking foreground occluders (`FAKE_FOREGROUND_REVEAL`).
   - Zero opposite lateral camera whipsaws (`LATERAL_DIRECTION_WHIPSAW`) & balanced left/right bias.
5. Pipeline Synchronization checks:
   - `compiled_prompts.json` synced 100% with `cinematography_plan.json` & `storyboard_specs.json`
     (`COMPILED_PROMPTS_DRIFT`).
   - Zero `EXT` previz shots trapped in `is_interior=True` indoor walls (`EXT_PREVIZ_INDOOR_BOX`).
   - 100% `00_previz/previz_manifest.json` `geometry_safety.ok == True` (`PREVIZ_GEOMETRY_SAFETY_FAIL`).
6. Cross-Scene / Intra-Scene Wardrobe & Prop Timeline checks:
   - Intra-scene wardrobe A -> B -> A flip-flops (`WARDROBE_FLIP_FLOP`).
   - Premature prop/wardrobe appearance before unlock shot (`PREMATURE_PROP_LEAK`, `PREMATURE_WARDROBE_LEAK`).
   - Consecutive copy-pasted action strings across >= 3 shots (`DUPLICATE_ACTION_RUN`).
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Mapping, Sequence

from .katz_staging import extract_focal_length_mm, is_forward_push_zoom

__all__ = [
    "DPContinuityIssue",
    "DPContinuityAuditReport",
    "evaluate_dp_and_continuity_plan",
]

_Z_DOLLY_MOVES: frozenset[str] = frozenset(
    {
        "slow_push_in",
        "push_in",
        "dolly_in",
        "push_in_to_close_up",
        "through_opening_push",
        "dolly_out",
        "slow_pull_back",
        "pull_back_reveal",
        "creep_in",
    }
)
_TIGHT_NO_FG_REVEAL_SIZES: frozenset[str] = frozenset(
    {"close_up", "extreme_close_up", "insert", "medium_close_up"}
)
_CU_INSERT_SIZES: frozenset[str] = frozenset({"close_up", "extreme_close_up", "insert"})


@dataclass(frozen=True)
class DPContinuityIssue:
    code: str
    severity: str  # BLOCKING | WARNING
    shot_id: str
    message: str
    previous_shot_id: str | None = None
    remediation: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class DPContinuityAuditReport:
    status: str  # PASS | FAIL
    total_shots: int
    blocking_count: int
    warning_count: int
    metrics: dict[str, Any] = field(default_factory=dict)
    issues: list[DPContinuityIssue] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.status == "PASS" and self.blocking_count == 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "ok": self.ok,
            "total_shots": self.total_shots,
            "blocking_count": self.blocking_count,
            "warning_count": self.warning_count,
            "metrics": dict(self.metrics),
            "issues": [i.to_dict() for i in self.issues],
        }


def _extract_movement_id(shot: Mapping[str, Any]) -> str:
    cm = shot.get("camera_movement")
    if isinstance(cm, Mapping) and cm.get("movement_id"):
        return str(cm["movement_id"]).strip().lower()
    return str(shot.get("movement_id") or "").strip().lower()


def _extract_focal_str(shot: Mapping[str, Any]) -> str:
    lens = shot.get("lens")
    if isinstance(lens, Mapping) and lens.get("focal_length_feel"):
        return str(lens["focal_length_feel"]).strip()
    return str(shot.get("focal_length_feel") or "50mm_natural").strip()


def _extract_axis_side(shot: Mapping[str, Any]) -> str:
    cc = shot.get("camera_continuity")
    if isinstance(cc, Mapping) and cc.get("axis_side"):
        return str(cc["axis_side"]).strip()
    return str(shot.get("axis_side") or "left_of_axis").strip()


def _extract_loc_ref(sb_shot: Mapping[str, Any]) -> str:
    for r in sb_shot.get("visible_reference_paths") or []:
        name = Path(str(r)).name
        if name.startswith("REF_LOC_"):
            return name
    return ""


def _extract_char_refs(sb_shot: Mapping[str, Any]) -> dict[str, str]:
    out: dict[str, str] = {}
    vis = [str(c).strip() for c in (sb_shot.get("visible_characters") or []) if str(c).strip()]
    char_files = [
        Path(str(r)).name
        for r in (sb_shot.get("visible_reference_paths") or [])
        if Path(str(r)).name.startswith("REF_CHAR_")
    ]
    for cid in vis:
        cu = cid.upper()
        cands = [
            f
            for f in char_files
            if (f.upper().startswith(f"REF_CHAR_{cu}_") or f.upper() == f"REF_CHAR_{cu}.PNG")
            and ("CHILD" in cu or "CHILD" not in f.upper())
        ]
        if cands:
            out[cu] = cands[0]
    return out


def _extract_prop_refs(sb_shot: Mapping[str, Any]) -> list[str]:
    return [
        Path(str(r)).name
        for r in (sb_shot.get("visible_reference_paths") or [])
        if Path(str(r)).name.startswith("REF_PROP_")
    ]


def _extract_screen_order(
    sb_shot: Mapping[str, Any],
    cp_shot: Mapping[str, Any],
    previz_spec_shot: Mapping[str, Any] | None,
) -> list[str]:
    """Resolve left-to-right screen order of visible non-occluded characters."""
    # Priority 1: Explicit screen_order field on storyboard/cp spec
    explicit = sb_shot.get("screen_order") or cp_shot.get("screen_order")
    if isinstance(explicit, list) and len(explicit) >= 2:
        return [str(c).strip().upper() for c in explicit if str(c).strip()]
    # Priority 2: Physical 3D mannequin world X positions in previz spec (for left_of_axis, smaller X = screen-left)
    if previz_spec_shot and isinstance(previz_spec_shot.get("mannequins"), list):
        axis_sign = -1.0 if str(previz_spec_shot.get("axis_side") or "") == "right_of_axis" else 1.0
        vis_mans = [
            m
            for m in previz_spec_shot["mannequins"]
            if isinstance(m, Mapping) and not m.get("mouth_occluded_fm18")
        ]
        if len(vis_mans) >= 2:
            ordered = sorted(vis_mans, key=lambda m: float((m.get("start_pos") or [0.0])[0]) * axis_sign)
            return [str(m.get("char_id") or "").strip().upper() for m in ordered if m.get("char_id")]
    return []


def evaluate_dp_and_continuity_plan(
    cinematography_shots: Sequence[Mapping[str, Any]],
    storyboard_shots: Sequence[Mapping[str, Any]] | None = None,
    *,
    compiled_prompts: Sequence[Mapping[str, Any]] | None = None,
    previz_manifest_shots: Sequence[Mapping[str, Any]] | None = None,
    previz_render_spec_shots: Sequence[Mapping[str, Any]] | None = None,
    prop_unlock_shot_index: Mapping[str, int] | None = None,
    wardrobe_unlock_shot_index: Mapping[str, int] | None = None,
    interior_window_override_shots: Sequence[str] = (),
    enforce_feature_variety: bool | None = None,
) -> DPContinuityAuditReport:
    """Run full programmatic Master-DP, Camera-Movement & Continuity audit (`QA_02C_DP_CONTINUITY`)."""
    cp_list = [dict(s) for s in cinematography_shots]
    total = len(cp_list)
    sb_map = {str(s.get("shot_id")): dict(s) for s in (storyboard_shots or []) if s.get("shot_id")}
    comp_map = {str(s.get("shot_id")): dict(s) for s in (compiled_prompts or []) if s.get("shot_id")}
    pm_map = {str(s.get("shot_id")): dict(s) for s in (previz_manifest_shots or []) if s.get("shot_id")}
    ps_map = {str(s.get("shot_id")): dict(s) for s in (previz_render_spec_shots or []) if s.get("shot_id")}
    int_win_set = {str(x).strip() for x in interior_window_override_shots}

    issues: list[DPContinuityIssue] = []

    push_count = 0
    last_push_idx = -99
    slide_left_cnt = 0
    slide_right_cnt = 0
    cu_insert_cnt = 0
    mobile_staging_cnt = 0
    lens_counter: Counter[str] = Counter()
    level_counter: Counter[str] = Counter()
    size_counter: Counter[str] = Counter()
    move_counter: Counter[str] = Counter()

    # Per-scene state trackers
    scene_pair_order: dict[str, dict[tuple[str, str], tuple[str, str]]] = defaultdict(dict)
    scene_char_wardrobe_history: dict[str, dict[str, list[tuple[str, str]]]] = defaultdict(lambda: defaultdict(list))
    prev_action_by_scene: dict[str, tuple[str, int, str]] = {}

    for idx, c_sh in enumerate(cp_list):
        sid = str(c_sh.get("shot_id") or f"SH_{idx + 1:03d}")
        sc_id = str(c_sh.get("scene_id") or sid.split("_")[0])
        sb_sh = sb_map.get(sid, {})
        cm_sh = comp_map.get(sid, {})
        pm_sh = pm_map.get(sid)
        ps_sh = ps_map.get(sid)

        mv = _extract_movement_id(c_sh) or _extract_movement_id(sb_sh)
        sz = str(sb_sh.get("shot_size") or c_sh.get("shot_size") or "medium").strip().lower()
        lvl = str(sb_sh.get("camera_level") or c_sh.get("camera_level") or "eye_level").strip().lower()
        focal_str = _extract_focal_str(c_sh)
        focal_mm = extract_focal_length_mm(focal_str) or 50
        ax = _extract_axis_side(c_sh)
        cc = c_sh.get("camera_continuity") if isinstance(c_sh.get("camera_continuity"), Mapping) else {}
        vis_chars = [str(c).strip() for c in (sb_sh.get("visible_characters") or c_sh.get("visible_characters") or []) if str(c).strip()]
        loc_ref = _extract_loc_ref(sb_sh)

        lens_counter[focal_str] += 1
        level_counter[lvl] += 1
        size_counter[sz] += 1
        move_counter[mv] += 1
        if sz in _CU_INSERT_SIZES:
            cu_insert_cnt += 1
        if cc.get("mobile_staging"):
            mobile_staging_cnt += 1
        if "left" in mv and ("slider" in mv or "truck" in mv):
            slide_left_cnt += 1
        elif "right" in mv and ("slider" in mv or "truck" in mv):
            slide_right_cnt += 1

        # 1. Push/Zoom budget & cooldown
        if is_forward_push_zoom(mv):
            push_count += 1
            gap = idx - last_push_idx
            if gap == 1:
                issues.append(
                    DPContinuityIssue(
                        code="CONSECUTIVE_PUSH_ZOOM",
                        severity="BLOCKING",
                        shot_id=sid,
                        previous_shot_id=str(cp_list[idx - 1].get("shot_id")),
                        message=f"Consecutive push/zoom movement '{mv}' directly after another push/zoom.",
                        remediation="Maintain >= 2 non-push shots cooldown between forward push/zoom moves.",
                    )
                )
            elif gap == 2:
                issues.append(
                    DPContinuityIssue(
                        code="PUSH_ZOOM_COOLDOWN_VIOLATION",
                        severity="BLOCKING",
                        shot_id=sid,
                        previous_shot_id=str(cp_list[idx - 2].get("shot_id")),
                        message=f"Push/zoom '{mv}' has only 1 shot gap (requires >= 2 shots cooldown).",
                        remediation="Switch this shot to locked_off_static, rack_focus, or micro_slider.",
                    )
                )
            last_push_idx = idx

        # 2. Optical Coupling: >= 75mm + Z-dolly
        if focal_mm >= 75 and mv in _Z_DOLLY_MOVES:
            issues.append(
                DPContinuityIssue(
                    code="OPTICAL_COUPLING_VIOLATION",
                    severity="BLOCKING",
                    shot_id=sid,
                    message=f"Telephoto lens '{focal_str}' ({focal_mm}mm) paired with Z-axis dolly '{mv}'.",
                    remediation="Use <= 50mm for Z-dolly OR keep telephoto lens with static/rack_focus/subtle lateral move.",
                )
            )

        # 3. Movement vs Shot-Size Affordance
        if mv == "over_the_shoulder_tracking" and sz not in ("over_the_shoulder", "dirty_ots"):
            issues.append(
                DPContinuityIssue(
                    code="MOVEMENT_SHOT_SIZE_CONFLICT",
                    severity="BLOCKING",
                    shot_id=sid,
                    message=f"Movement 'over_the_shoulder_tracking' assigned to non-OTS shot_size='{sz}'.",
                    remediation="Use locked_off_static, rack_focus, or micro_slider on static two_shot/three_shot.",
                )
            )
        if mv == "foreground_reveal" and sz in _TIGHT_NO_FG_REVEAL_SIZES:
            issues.append(
                DPContinuityIssue(
                    code="FAKE_FOREGROUND_REVEAL",
                    severity="BLOCKING",
                    shot_id=sid,
                    message=f"Movement 'foreground_reveal' assigned to tight shot_size='{sz}' without wide occluder geometry.",
                    remediation="Replace with locked_off_static, rack_focus, slow_push_in, or micro_slider.",
                )
            )

        # 4. Screen-Order 180-degree Lock within same scene + same axis
        order = _extract_screen_order(sb_sh, c_sh, ps_sh)
        if len(order) >= 2 and sz not in ("over_the_shoulder", "dirty_ots"):
            for i_a in range(len(order)):
                for i_b in range(i_a + 1, len(order)):
                    ca, cb = order[i_a], order[i_b]
                    key = (min(ca, cb), max(ca, cb))
                    rel = f"{ca}<{cb}"  # ca is left of cb
                    prev_rec = scene_pair_order[sc_id].get(key)
                    if prev_rec is not None:
                        prev_rel, prev_sid = prev_rec
                        if prev_rel != rel and not cc.get("intentional_axis_cross"):
                            issues.append(
                                DPContinuityIssue(
                                    code="SCREEN_ORDER_FLIP",
                                    severity="BLOCKING",
                                    shot_id=sid,
                                    previous_shot_id=prev_sid,
                                    message=(
                                        f"180-degree screen-order flip in {sc_id}: {prev_sid} had ({prev_rel}), "
                                        f"but {sid} swapped them to ({rel}) without intentional_axis_cross."
                                    ),
                                    remediation="Lock persistent world_x anchors per scene so characters never teleport left<->right.",
                                )
                            )
                    else:
                        scene_pair_order[sc_id][key] = (rel, sid)

        # 5. Adjacent same-scene checks (Jump-Cut & Lateral Whipsaw)
        if idx > 0 and str(cp_list[idx - 1].get("scene_id") or "") == sc_id:
            prev_c = cp_list[idx - 1]
            prev_sid = str(prev_c.get("shot_id") or "")
            prev_sb = sb_map.get(prev_sid, {})
            prev_sz = str(prev_sb.get("shot_size") or prev_c.get("shot_size") or "medium").strip().lower()
            prev_ax = _extract_axis_side(prev_c)
            prev_mv = _extract_movement_id(prev_c) or _extract_movement_id(prev_sb)
            prev_loc = _extract_loc_ref(prev_sb)
            prev_vis = [str(c).strip() for c in (prev_sb.get("visible_characters") or prev_c.get("visible_characters") or []) if str(c).strip()]

            if prev_sz == sz and prev_ax == ax and prev_loc == loc_ref and prev_vis == vis_chars and vis_chars:
                issues.append(
                    DPContinuityIssue(
                        code="CONSECUTIVE_JUMP_CUT",
                        severity="BLOCKING",
                        shot_id=sid,
                        previous_shot_id=prev_sid,
                        message=f"Jump-cut risk in {sc_id}: {prev_sid} -> {sid} share identical shot_size='{sz}', axis, location, and cast={vis_chars}.",
                        remediation="Step shot size (>= 2 tiers, e.g. two_shot -> close_up/insert) or switch to reverse angle.",
                    )
                )

            if (("left" in prev_mv and "right" in mv) or ("right" in prev_mv and "left" in mv)) and (
                ("slider" in prev_mv or "truck" in prev_mv or "pan" in prev_mv)
                and ("slider" in mv or "truck" in mv or "pan" in mv)
            ):
                issues.append(
                    DPContinuityIssue(
                        code="LATERAL_DIRECTION_WHIPSAW",
                        severity="BLOCKING",
                        shot_id=sid,
                        previous_shot_id=prev_sid,
                        message=f"Jarring lateral camera whipsaw in {sc_id}: {prev_sid} ('{prev_mv}') -> {sid} ('{mv}').",
                        remediation="Insert a locked_off_static/rack_focus buffer or match lateral direction.",
                    )
                )

        # 6. Compiled Prompts Sync check
        if cm_sh:
            cm_mv = _extract_movement_id(cm_sh)
            if cm_mv and cm_mv != mv:
                issues.append(
                    DPContinuityIssue(
                        code="COMPILED_PROMPTS_DRIFT",
                        severity="BLOCKING",
                        shot_id=sid,
                        message=f"compiled_prompts movement_id='{cm_mv}' drifted from cinematography_plan '{mv}'.",
                        remediation="Re-sync compiled_prompts.json from upgraded cinematography_plan.json & storyboard_specs.json.",
                    )
                )
            cm_vis = cm_sh.get("visible_characters")
            if isinstance(cm_vis, list) and [str(x).strip() for x in cm_vis] != vis_chars:
                issues.append(
                    DPContinuityIssue(
                        code="COMPILED_PROMPTS_DRIFT",
                        severity="BLOCKING",
                        shot_id=sid,
                        message=f"compiled_prompts visible_characters={cm_vis} drifted from storyboard_specs={vis_chars}.",
                        remediation="Re-sync compiled_prompts.json visible_characters & prompt text.",
                    )
                )

        # 7. Previz EXT indoor box & geometry_safety checks
        if ps_sh is not None:
            has_ext = "_EXT_" in loc_ref.upper()
            if has_ext and ps_sh.get("is_interior", True) is not False and sid not in int_win_set:
                issues.append(
                    DPContinuityIssue(
                        code="EXT_PREVIZ_INDOOR_BOX",
                        severity="BLOCKING",
                        shot_id=sid,
                        message=f"EXT shot '{sid}' ({loc_ref}) has previz is_interior=True (renders enclosed greybox walls/ceiling).",
                        remediation="Set is_interior=False and re-render Blender PA3 previz stills.",
                    )
                )
            man_set = {str(m.get("char_id") or "").strip() for m in (ps_sh.get("mannequins") or []) if isinstance(m, Mapping)}
            if vis_chars and man_set and man_set != set(vis_chars):
                issues.append(
                    DPContinuityIssue(
                        code="PREVIZ_CAST_MISMATCH",
                        severity="BLOCKING",
                        shot_id=sid,
                        message=f"Previz mannequins={sorted(man_set)} != visible_characters={sorted(vis_chars)}.",
                        remediation="Recompile 3D spec with strict visible_characters lock.",
                    )
                )
        if pm_sh is not None:
            gs = pm_sh.get("geometry_safety")
            if isinstance(gs, Mapping) and gs.get("ok") is False:
                issues.append(
                    DPContinuityIssue(
                        code="PREVIZ_GEOMETRY_SAFETY_FAIL",
                        severity="BLOCKING",
                        shot_id=sid,
                        message=f"Previz geometry_safety failed on {sid}: {gs.get('issues')}.",
                        remediation="Adjust camera trajectory or disable occluding foreground pillar.",
                    )
                )

        # 8. Wardrobe & Prop Timeline checks
        if sb_sh:
            char_refs = _extract_char_refs(sb_sh)
            for ch_u, rname in char_refs.items():
                hist = scene_char_wardrobe_history[sc_id][ch_u]
                if hist and hist[-1][0] != rname:
                    # Check A -> B -> A flip-flop inside the same scene!
                    prev_styles = [h[0] for h in hist]
                    if rname in prev_styles:
                        issues.append(
                            DPContinuityIssue(
                                code="WARDROBE_FLIP_FLOP",
                                severity="BLOCKING",
                                shot_id=sid,
                                previous_shot_id=hist[-1][1],
                                message=f"Intra-scene wardrobe flip-flop in {sc_id} for {ch_u}: reverted back to '{rname}' after switching to '{hist[-1][0]}'.",
                                remediation="Lock chronological wardrobe transition cleanly with zero rollback.",
                            )
                        )
                hist.append((rname, sid))
                if wardrobe_unlock_shot_index and rname in wardrobe_unlock_shot_index:
                    unlock_idx = int(wardrobe_unlock_shot_index[rname])
                    if idx < unlock_idx:
                        issues.append(
                            DPContinuityIssue(
                                code="PREMATURE_WARDROBE_LEAK",
                                severity="BLOCKING",
                                shot_id=sid,
                                message=f"Wardrobe '{rname}' used on {sid} (index {idx}) before unlock index {unlock_idx}.",
                                remediation=f"Use pre-transition wardrobe ref before index {unlock_idx}.",
                            )
                        )

            for pname in _extract_prop_refs(sb_sh):
                if prop_unlock_shot_index and pname in prop_unlock_shot_index:
                    unlock_idx = int(prop_unlock_shot_index[pname])
                    if idx < unlock_idx:
                        issues.append(
                            DPContinuityIssue(
                                code="PREMATURE_PROP_LEAK",
                                severity="BLOCKING",
                                shot_id=sid,
                                message=f"Prop '{pname}' attached on {sid} (index {idx}) before first scripted appearance index {unlock_idx}.",
                                remediation=f"Remove '{pname}' from shots prior to index {unlock_idx}.",
                            )
                        )

        # 9. Copy-paste action run check (>= 3 identical non-empty story_beat strings in a row)
        beat = str(c_sh.get("story_beat") or sb_sh.get("story_beat") or "").strip()
        if beat and len(beat) >= 24:
            prev_b, run_len, first_sid = prev_action_by_scene.get(sc_id, ("", 0, sid))
            if beat == prev_b:
                run_len += 1
                prev_action_by_scene[sc_id] = (beat, run_len, first_sid)
                if run_len == 3:
                    issues.append(
                        DPContinuityIssue(
                            code="DUPLICATE_ACTION_RUN",
                            severity="WARNING",
                            shot_id=sid,
                            previous_shot_id=first_sid,
                            message=f"3+ consecutive shots in {sc_id} starting at {first_sid} share identical copy-pasted story_beat.",
                            remediation="Break multi-shot sequence into distinct visual sub-beats / insert cutaways.",
                        )
                    )
            else:
                prev_action_by_scene[sc_id] = (beat, 1, sid)

    # Global film-level checks
    push_ratio = float(push_count) / float(max(1, total))
    if total >= 5 and push_ratio > 0.20 + 1e-9:
        issues.append(
            DPContinuityIssue(
                code="PUSH_ZOOM_CAP_EXCEEDED",
                severity="BLOCKING",
                shot_id="GLOBAL",
                message=f"Forward push/zoom ratio {push_ratio:.1%} ({push_count}/{total}) exceeds 20% hard cap.",
                remediation="Convert excess push/zoom shots to locked_off_static, rack_focus, or micro_slider.",
            )
        )

    check_variety = enforce_feature_variety if enforce_feature_variety is not None else (total >= 20)
    cu_ratio = float(cu_insert_cnt) / float(max(1, total))
    max_lens_share = (lens_counter.most_common(1)[0][1] / float(max(1, total))) if lens_counter else 0.0
    eye_share = level_counter.get("eye_level", 0) / float(max(1, total))
    lat_total = slide_left_cnt + slide_right_cnt
    lat_right_share = float(slide_right_cnt) / float(lat_total) if lat_total > 0 else 0.5

    if check_variety:
        if cu_ratio < 0.05:
            issues.append(
                DPContinuityIssue(
                    code="DP_INSERT_CU_DEFICIT",
                    severity="BLOCKING",
                    shot_id="GLOBAL",
                    message=f"Close-up / ECU / Insert ratio is only {cu_ratio:.1%} ({cu_insert_cnt}/{total}); requires >= 5% for cinematic emphasis.",
                    remediation="Convert hero prop clues and climax emotional beats to close_up / extreme_close_up / insert.",
                )
            )
        if len(lens_counter) < 3 or max_lens_share > 0.70:
            issues.append(
                DPContinuityIssue(
                    code="DP_LENS_POVERTY",
                    severity="BLOCKING",
                    shot_id="GLOBAL",
                    message=f"Insufficient focal-length diversity: {len(lens_counter)} lenses, max share {max_lens_share:.1%} ({dict(lens_counter)}).",
                    remediation="Use >= 3 distinct cinema primes (e.g. 24mm/35mm/50mm/85mm) with max single lens <= 70%.",
                )
            )
        if eye_share > 0.78 or len(level_counter) < 3:
            issues.append(
                DPContinuityIssue(
                    code="DP_FLAT_CAMERA_LEVEL_POVERTY",
                    severity="BLOCKING",
                    shot_id="GLOBAL",
                    message=f"Camera height lacks power-angle arc: eye_level={eye_share:.1%}, distinct levels={len(level_counter)} ({dict(level_counter)}).",
                    remediation="Incorporate motivated low_angle / slightly_low / slightly_high / high_angle / dutch_slight beats.",
                )
            )
        if lat_total >= 10 and (lat_right_share > 0.80 or lat_right_share < 0.20):
            issues.append(
                DPContinuityIssue(
                    code="LATERAL_SLIDER_DIRECTION_BIAS",
                    severity="BLOCKING",
                    shot_id="GLOBAL",
                    message=f"Extreme one-way lateral drift: right={slide_right_cnt} vs left={slide_left_cnt} ({lat_right_share:.1%} right).",
                    remediation="Balance micro_slider_left / truck_left and micro_slider_right / truck_right cleanly (20%-80%).",
                )
            )

    blocking_cnt = sum(1 for i in issues if i.severity == "BLOCKING")
    warning_cnt = sum(1 for i in issues if i.severity != "BLOCKING")
    status = "PASS" if blocking_cnt == 0 else "FAIL"

    return DPContinuityAuditReport(
        status=status,
        total_shots=total,
        blocking_count=blocking_cnt,
        warning_count=warning_cnt,
        metrics={
            "total_shots": total,
            "push_zoom_count": push_count,
            "push_zoom_ratio": round(push_ratio, 4),
            "cu_insert_count": cu_insert_cnt,
            "cu_insert_ratio": round(cu_ratio, 4),
            "mobile_staging_count": mobile_staging_cnt,
            "mobile_staging_ratio": round(mobile_staging_cnt / float(max(1, total)), 4),
            "slide_left_count": slide_left_cnt,
            "slide_right_count": slide_right_cnt,
            "slide_right_share": round(lat_right_share, 4),
            "distinct_lenses": len(lens_counter),
            "lens_distribution": dict(lens_counter),
            "camera_level_distribution": dict(level_counter),
            "shot_size_distribution": dict(size_counter),
            "movement_distribution": dict(move_counter),
            "issue_code_counts": dict(Counter(i.code for i in issues)),
        },
        issues=issues,
    )
