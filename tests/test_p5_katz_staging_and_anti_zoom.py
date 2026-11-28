"""P5 Verification Suite — Steven Katz Staging, Multi-Character Framing, Anti-Zoom Governor & Optical Coupling.

100% offline deterministic verification (zero paid API calls, zero live generation):
1. Symptom 1 cured (Multi-Character Framing + 100% FM-18 Lip-Sync Safety):
   - Multi-character scenes produce >= 35% multi-character framing (Dirty OTS, Depth-Staged
     Two-Shot/Three-Shot, Katz Indirection, Silent/Action Masters) with 0 FM-18 violations.
   - `speaker_isolation.plan_dialogue_shots(..., framing_mode="katz_balanced")` elevates Dirty OTS,
     Depth-Staged 2-3 Shot, and Indirection as first-class planning modes while preserving legacy default.
2. Symptom 2 cured (Anti-Zoom / Anti-Push-In Governor):
   - `static locked-off` / `static` / `locked-off` NEVER remap to `slow push-in`.
   - `speaker_isolation.build_structured_muse_prompt` defaults to `"locked-off static tripod"`.
   - Forward Z-axis push/zoom moves strictly capped at <= 20% overall, 0 consecutive push/zoom,
     cooldown >= 2 non-push shots, and small scenes (2-4 shots) allow max 1 only at peak shot_idx >= 1.
   - Backward pulls (`dolly_out`, `slow_pull_back`, `slow_zoom_out`) are excluded from forward push cap.
3. Katz Optical Coupling Guard (Ch. 12-13):
   - Telephoto (`>= 75mm` / `85mm_portrait`) NEVER pairs with `slow_push_in` / `dolly_in`.
   - Prompt compiler Section 8 has ZERO focal-length contradictions (`24mm_wide` never paired with `85mm`).
4. Full P5-B Steven Katz Engine:
   - `full_shot`, `two_shot`, `three_shot` in `KATZ_SHOT_SIZES` / `EXTENDED_SHOT_SIZES` + optics mapping
     while keeping `SHOT_SIZES` exact 9-key backward-compatible set.
   - `A/I/L` patterns, `Pos 1-10` (withheld eyeline Pos 4-9), Mobile Staging on locked tripod,
     3+ char triangular eyeline & axis continuity fixes, neutral-axis bridge, intentional cross eyeline flip,
     world-space reverse lighting, Katz editorial transition metadata in EDL, and `pan_right` sign QA check.
"""

from __future__ import annotations

from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from studio.artifact_registry import ArtifactRecord
from studio.cinematography import (
    CAMERA_MOVEMENT_REGISTRY,
    CINEMATOGRAPHY_STYLE_PROFILES,
    EXTENDED_SHOT_SIZES,
    FORWARD_PUSH_ZOOM_MOVEMENTS,
    KATZ_EDITORIAL_TRANSITIONS,
    KATZ_MULTI_CHAR_MODES,
    KATZ_SHOT_SIZE_OPTICS_MAP,
    KATZ_SHOT_SIZES,
    KATZ_STAGING_PATTERNS,
    KATZ_TWO_CHAR_POSITIONS,
    SHOT_SIZE_OPTICS_MAP,
    SHOT_SIZES,
    CameraContinuitySpec,
    CameraMovementInstruction,
    CinematicShotSpec,
    CinematographyDirector,
    GenerationPolicySpec,
    LensSpec,
    ShotAudioSpec,
    SpatialContinuityEngine,
    VisualIntensityBudget,
    audit_cinematography_variety,
    audit_fm18_multi_char_safety,
    build_katz_editorial_transition_meta,
    build_last_wedding_gift_cinematic_plan,
    build_visual_magnetism_spec,
    compile_cinematic_muse_prompt,
    detect_mobile_staging_cue,
    enforce_katz_optical_coupling,
    evaluate_clip_camera_motion,
    evaluate_first_frame_camera_fit,
    generate_synthetic_camera_clip,
    is_forward_push_zoom,
    is_telephoto_lens,
    is_withheld_eyeline_position,
    plan_katz_shot_staging,
    resolve_three_char_eyelines,
)
from studio.dramaturgy import (
    _UNSTABLE_CAMERA_REMAPS,
    assign_cameras,
    build_flow_frame_prompt,
    build_flow_veo_clip_prompt,
    framing_for_shot,
    normalize_scene_shots,
    sanitize_shot_for_policy,
)
from studio.edl_engine import (
    EDIT_TRANSITION_KINDS,
    ShotMediaTimingInput,
    apply_cinematography_plan_to_edl,
    build_edl_from_contract,
)
from studio.film_v4_mixin import FilmV4CinematographyMixin
from studio.production_contract import (
    AudioDeliverySpec,
    CharacterSpec,
    DialogueLineSpec,
    ProductionContract,
    SceneSpec,
    ShotContractSpec,
)
from studio.speaker_isolation import (
    SpeakerOwnershipSpec,
    build_structured_muse_prompt,
    compute_multi_face_risk,
    plan_dialogue_shots,
    validate_consecutive_dialogue_uniqueness,
    validate_speaker_ownership,
)


class _DummyV4Host(FilmV4CinematographyMixin):
    """Minimal host for testing FilmV4CinematographyMixin directly offline."""


# ---------------------------------------------------------------------------
# 1. Symptom 2 — Anti-Zoom: Static Never Remapped to Push-In & Static Default
# ---------------------------------------------------------------------------


def test_01_static_locked_off_never_remapped_to_slow_push_in() -> None:
    # _UNSTABLE_CAMERA_REMAPS must NEVER remap static/locked-off to push-in
    for key in ("static locked-off", "static", "locked-off", "tracking", "smooth tracking"):
        assert _UNSTABLE_CAMERA_REMAPS.get(key) != "slow push-in"
        assert key not in _UNSTABLE_CAMERA_REMAPS

    # assign_cameras preserves static locked-off as "locked-off static"
    shots = [
        {"shot_num": 1, "scene_num": 1, "camera": "static locked-off"},
        {"shot_num": 2, "scene_num": 1, "camera": "static"},
        {"shot_num": 3, "scene_num": 1, "camera": "locked-off"},
    ]
    out = assign_cameras(shots, max_consecutive=3)
    for sh in out:
        assert sh["camera"] == "locked-off static"
        assert "push-in" not in sh["camera"].lower()

    bible = {
        "title": "Katz Static Test",
        "visual_style": "35mm prestige drama",
        "accent": "Nam",
        "characters": [
            {"id": "an", "name": "An", "gender": "female", "wardrobe": "linen coat"},
            {"id": "minh", "name": "Minh", "gender": "male", "wardrobe": "dark jacket"},
        ],
        "locations": [{"id": "cafe", "name": "Quán Cà Phê", "description": "quiet sunlit room"}],
        "props": [],
        "address_table": [],
    }
    scene = {
        "scene_num": 1,
        "title": "Cảnh 1",
        "location_id": "cafe",
        "location_name": "Quán Cà Phê",
        "sides": {"An": "left", "Minh": "right"},
    }
    norm = normalize_scene_shots(
        [{"beat_type": "dialogue", "camera": "static locked-off", "action": "An steps forward calmly.", "lines": []}],
        bible,
        scene,
        target_shots=2,
    )
    assert norm[0]["camera"] == "locked-off static"
    assert "push-in" not in norm[0]["veo_prompt"].lower()

    vp_default = build_flow_veo_clip_prompt({"shot_num": 1, "scene_num": 1, "action": "Quiet pause."}, bible, scene)
    assert "locked-off static" in vp_default.lower()
    assert "slow push-in" not in vp_default.lower()

    san = sanitize_shot_for_policy({"shot_num": 1, "scene_num": 1, "camera": "static locked-off", "action": "Quiet gaze."}, bible)
    assert san["camera"] == "locked-off static"

    # speaker_isolation.build_structured_muse_prompt defaults to "locked-off static tripod"
    chars = {
        "ethan": CharacterSpec("ethan", "Ethan Cole", voice_profile="en-US warm baritone"),
        "vanessa": CharacterSpec("vanessa", "Vanessa Brooks", voice_profile="en-US sharp alto"),
    }
    line = DialogueLineSpec("DL01", "SC01", "SC01_SH001", "ethan", "Read the clause again.", 1)
    spec = SpeakerOwnershipSpec(
        shot_id="SC01_SH001",
        shot_type="SINGLE_SPEAKER",
        active_speaker_id="ETHAN",
        visible_character_ids=["ETHAN"],
        silent_character_ids=[],
        dialogue_line_ids=["DL01"],
        camera_target="ETHAN",
        speaker_lip_sync_required=True,
    )
    prompt = build_structured_muse_prompt(
        spec,
        character_registry=chars,
        dialogue_lines_by_id={"DL01": line},
        scene_context={"location": "Law Office", "time_of_day": "DAY"},
    )
    assert "locked-off static tripod" in prompt.section_b_camera.lower()
    assert "push-in" not in prompt.section_b_camera.lower()


# ---------------------------------------------------------------------------
# 2. Symptom 2 — Forward Z-Axis / Push-Zoom Hard Cap (<= 20%, 0 Back-to-Back)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("style", list(CINEMATOGRAPHY_STYLE_PROFILES.keys()))
def test_02_push_zoom_hard_cap_and_zero_consecutive_across_all_styles(style: str) -> None:
    # Build a 12-shot dialogue + dramatic film heavily loaded with emotions that previously spammed slow_push_in
    emotions = [
        "suspicion",
        "discovery_betrayal",
        "rising_tension",
        "confrontation",
        "power_shift",
        "determination",
        "shock",
        "suspicion",
        "confrontation",
        "discovery_betrayal",
        "emotional_vulnerability",
        "emotional_resolution",
    ]
    shot_inputs = []
    for idx, emo in enumerate(emotions, start=1):
        spk = "ETHAN" if idx % 2 == 1 else "VANESSA"
        shot_inputs.append(
            {
                "shot_id": f"SC01_SH{idx:03d}",
                "scene_id": "SC01" if idx <= 6 else "SC02",
                "story_beat": f"Dramatic beat {idx} ({emo})",
                "emotion": emo,
                "emotion_intensity": 0.72 if emo != "shock" else 0.90,
                "duration_frames": 120,
                "active_speaker_id": spk if idx not in {1, 7, 12} else None,
                "visible_characters": [spk, "VANESSA" if spk == "ETHAN" else "ETHAN"] if idx % 2 == 0 else [spk],
                "dialogue_text": f"Dialogue line number {idx}." if idx not in {1, 7, 12} else "",
                "eyeline_direction": "camera_right" if spk == "ETHAN" else "camera_left",
                "katz_staging": {"over_the_shoulder_occluded": True} if idx % 2 == 0 else {},
            }
        )

    director = CinematographyDirector(provider="muse_video_v2", cinematography_style=style, allow_experimental=True)
    plan = director.direct_film(
        production_id=f"anti_zoom_{style}",
        fps=24,
        target_duration_frames=12 * 120,
        shot_inputs=shot_inputs,
    )
    moves = [s.camera_movement.movement_id for s in plan.shots]
    pz_indices = [i for i, m in enumerate(moves) if is_forward_push_zoom(m)]
    pz_ratio = len(pz_indices) / len(moves)

    assert pz_ratio <= 0.20 + 1e-9, f"Style '{style}' exceeded 20% push/zoom cap: {pz_ratio:.2%} ({moves})"
    for a, b in zip(pz_indices, pz_indices[1:]):
        assert (b - a) >= 3, f"Style '{style}' violated cooldown >= 2 non-push shots between {a} and {b}: {moves}"

    var = audit_cinematography_variety(plan)
    assert var["metrics"]["push_zoom_ratio"] <= 0.20 + 1e-9
    assert var["metrics"]["consecutive_push_zoom_count"] == 0

    # Verify backward pulls (dolly_out / slow_pull_back / slow_zoom_out) are NOT classified as forward push/zoom
    for pull_mid in ("dolly_out", "slow_pull_back", "slow_zoom_out", "drone_pull_back", "pull_back_reveal"):
        assert not is_forward_push_zoom(pull_mid)


def test_03_small_scene_push_zoom_cap_and_non_deadlock() -> None:
    # Small 3-shot routine scene (intensity < 0.70): 0 push/zooms, never shot 0, zero deadlock
    routine_inputs = [
        {
            "shot_id": f"SC01_SH{i:03d}",
            "scene_id": "SC01",
            "story_beat": "Routine conversation",
            "emotion": "suspicion",
            "emotion_intensity": 0.55,
            "duration_frames": 120,
            "active_speaker_id": "ETHAN" if i % 2 else "VANESSA",
            "visible_characters": ["ETHAN" if i % 2 else "VANESSA"],
            "dialogue_text": "Tell me where the file is.",
            "eyeline_direction": "camera_right" if i % 2 else "camera_left",
        }
        for i in range(1, 4)
    ]
    d_routine = CinematographyDirector(provider="muse_video_default", cinematography_style="prestige_drama")
    plan_routine = d_routine.direct_film(
        production_id="small_routine",
        fps=24,
        target_duration_frames=360,
        shot_inputs=routine_inputs,
    )
    routine_moves = [s.camera_movement.movement_id for s in plan_routine.shots]
    assert sum(1 for m in routine_moves if is_forward_push_zoom(m)) == 0
    assert not is_forward_push_zoom(routine_moves[0])

    # Direct VisualIntensityBudget cooldown & quota stress test (10 rapid requests for slow_push_in)
    budget = VisualIntensityBudget(planned_total_shots=10, max_push_zoom_ratio=0.20, min_shots_between_push_zoom=2)
    accepted_push = []
    for idx in range(10):
        ok, _why = budget.can_use("slow_push_in", "SC01", emotion_intensity=0.85, is_explicit_context=True)
        chosen = "slow_push_in" if ok else "locked_off_static"
        if chosen == "slow_push_in":
            accepted_push.append(idx)
        budget.record(f"SH{idx+1:02d}", chosen, "SC01")

    assert len(accepted_push) <= 2  # floor(10 * 0.20) == 2
    for a, b in zip(accepted_push, accepted_push[1:]):
        assert (b - a) >= 3  # >= 2 non-push shots between any two push shots
    assert budget.summary()["push_zoom_ratio"] <= 0.20


# ---------------------------------------------------------------------------
# 3. Katz Optical Coupling Guard (Ch. 12-13) — 85mm Never Pairs With Push-In
# ---------------------------------------------------------------------------


def test_04_katz_optical_coupling_forbids_85mm_push_in_and_prompt_lens_contradictions() -> None:
    # A. Direct helper: 85mm + slow_push_in -> switches lens to 35mm_story + parallax cue (when push kept)
    res_z = enforce_katz_optical_coupling("slow_push_in", "85mm_portrait", "very_shallow", "close_up")
    assert res_z.adjusted is True
    assert res_z.lens_feel == "35mm_story"
    assert not is_telephoto_lens(res_z.lens_feel)
    assert "35mm" in res_z.foreground_parallax_cue and "parallax" in res_z.foreground_parallax_cue.lower()

    # B. Direct helper: keep_telephoto_lens=True -> keeps 85mm_portrait and switches movement to static/rack_focus
    res_tele = enforce_katz_optical_coupling(
        "dolly_in",
        "85mm_portrait",
        "very_shallow",
        "close_up",
        keep_telephoto_lens=True,
        preferred_telephoto_fallback="rack_focus",
    )
    assert res_tele.adjusted is True
    assert res_tele.lens_feel == "85mm_portrait"
    assert res_tele.movement_id == "rack_focus"

    # C. Director end-to-end: explicit slow_push_in on close_up emotion (default 85mm) MUST NOT output 85mm + slow_push_in!
    director = CinematographyDirector(provider="muse_video_default")
    sh_push_cu = director.direct_shot(
        shot_id="SC01_OPT01",
        scene_id="SC01",
        story_beat="Betrayal reveal",
        emotion="discovery_betrayal",
        emotion_intensity=0.80,
        duration_frames=120,
        active_speaker_id="ETHAN",
        visible_characters=["ETHAN"],
        dialogue_text="You forged the entire deed.",
        manual_override={"movement_id": "slow_push_in", "shot_size": "close_up"},
    )
    assert sh_push_cu.camera_movement.movement_id == "slow_push_in"
    assert not is_telephoto_lens(sh_push_cu.lens.focal_length_feel), (
        f"Optical coupling failed: 85mm paired with slow_push_in ({sh_push_cu.lens.focal_length_feel})"
    )
    assert sh_push_cu.lens.focal_length_feel == "35mm_story"
    assert "foreground_parallax_cue" in sh_push_cu.katz_staging

    # D. Explicit telephoto lens lock + dolly_in -> keeps 85mm_portrait and converts movement to telephoto-safe move!
    sh_lock_85 = director.direct_shot(
        shot_id="SC01_OPT02",
        scene_id="SC01",
        story_beat="Intimate gaze",
        emotion="discovery_betrayal",
        emotion_intensity=0.75,
        duration_frames=120,
        active_speaker_id="VANESSA",
        visible_characters=["VANESSA"],
        dialogue_text="Look at me when you say that.",
        manual_override={"movement_id": "dolly_in", "shot_size": "close_up", "lens_feel": "85mm_portrait"},
    )
    assert sh_lock_85.lens.focal_length_feel == "85mm_portrait"
    assert not is_forward_push_zoom(sh_lock_85.camera_movement.movement_id)

    # E. Prompt compiler Section 8 zero lens contradiction: wide + discovery_betrayal MUST NOT inject "85mm"!
    sh_wide_betrayal = director.direct_shot(
        shot_id="SC01_OPT03",
        scene_id="SC01",
        story_beat="Wide betrayal room",
        emotion="discovery_betrayal",
        emotion_intensity=0.75,
        duration_frames=120,
        active_speaker_id=None,
        visible_characters=["ETHAN", "VANESSA"],
        manual_override={"movement_id": "locked_off_static", "shot_size": "wide"},
    )
    compiled = compile_cinematic_muse_prompt(sh_wide_betrayal)
    s8 = compiled.sections["8_LENS_AND_FOCUS_BEHAVIOR"]
    assert "24mm_wide" in s8
    assert "85mm" not in s8, f"Lens contradiction leaked into Section 8: {s8}"


# ---------------------------------------------------------------------------
# 4. Symptom 1 — Multi-Character Framing (>= 35%) + 100% FM-18 Lip-Sync Safety
# ---------------------------------------------------------------------------


def test_05_multi_character_framing_end_to_end_via_v4_mixin_and_zero_fm18_violations() -> None:
    host = _DummyV4Host()
    bible = {
        "title": "The Boardroom Verdict",
        "visual_style": "35mm prestige cinema",
        "aspect_ratio": "16:9",
        "characters": [
            {"id": "ETHAN", "name": "Ethan", "wardrobe": "charcoal wool suit"},
            {"id": "VANESSA", "name": "Vanessa", "wardrobe": "ivory silk blazer"},
            {"id": "MARCUS", "name": "Marcus", "wardrobe": "navy overcoat"},
        ],
        "locations": [
            {"id": "boardroom", "name": "Mahogany Boardroom", "description": "long oak table with tall columns"}
        ],
    }
    scenes_map = {
        1: {
            "scene_num": 1,
            "title": "The Audit Confrontation",
            "location_id": "boardroom",
            "location_name": "Mahogany Boardroom",
            "location_description": "long oak table with tall columns",
            "time_of_day": "DUSK",
            "sides": {"ETHAN": "left", "VANESSA": "right", "MARCUS": "center"},
        }
    }
    raw_shots = [
        {
            "shot_num": 1,
            "scene_num": 1,
            "beat_type": "establishing",
            "characters": ["ETHAN", "VANESSA", "MARCUS"],
            "action": "Ethan, Vanessa, and Marcus stand around the mahogany table in tense silence.",
            "lines": [],
            "duration_sec": 6,
        },
        {
            "shot_num": 2,
            "scene_num": 1,
            "beat_type": "dialogue",
            "characters": ["ETHAN", "VANESSA", "MARCUS"],
            "action": "Ethan sets the ledger down and confronts Vanessa.",
            "lines": [{"speaker": "ETHAN", "to": "VANESSA", "text": "You signed the transfer before midnight."}],
            "duration_sec": 6,
        },
        {
            "shot_num": 3,
            "scene_num": 1,
            "beat_type": "dialogue",
            "characters": ["ETHAN", "VANESSA", "MARCUS"],
            "action": "Vanessa holds her ground with cool composure.",
            "lines": [{"speaker": "VANESSA", "to": "ETHAN", "text": "I did what the board refused to do."}],
            "duration_sec": 6,
        },
        {
            "shot_num": 4,
            "scene_num": 1,
            "beat_type": "dialogue",
            "characters": ["ETHAN", "VANESSA", "MARCUS"],
            "action": "Marcus steps forward from the depth corner to address Ethan.",
            "lines": [{"speaker": "MARCUS", "to": "ETHAN", "text": "Both of you missed the second signature."}],
            "duration_sec": 6,
        },
        {
            "shot_num": 5,
            "scene_num": 1,
            "beat_type": "dialogue",
            "characters": ["ETHAN", "VANESSA", "MARCUS"],
            "action": "Ethan lowers his voice while Vanessa and Marcus react silently.",
            "lines": [{"speaker": "ETHAN", "to": "MARCUS", "text": "Then read the final page out loud."}],
            "duration_sec": 6,
        },
        {
            "shot_num": 6,
            "scene_num": 1,
            "beat_type": "reaction",
            "characters": ["ETHAN", "VANESSA", "MARCUS"],
            "action": "All three hold stillness as the truth settles across the room.",
            "lines": [],
            "duration_sec": 5,
        },
        {
            "shot_num": 7,
            "scene_num": 1,
            "beat_type": "dialogue",
            "characters": ["ETHAN", "VANESSA", "MARCUS"],
            "action": "Vanessa glances obliquely toward Marcus.",
            "lines": [{"speaker": "VANESSA", "to": "MARCUS", "text": "You never told him about Geneva."}],
            "duration_sec": 6,
        },
        {
            "shot_num": 8,
            "scene_num": 1,
            "beat_type": "dialogue",
            "characters": ["ETHAN", "VANESSA", "MARCUS"],
            "action": "Marcus turns away toward the window in withheld-eyeline silence.",
            "lines": [{"speaker": "MARCUS", "to": "VANESSA", "text": "It was never his burden to carry."}],
            "duration_sec": 6,
        },
    ]

    enriched, summary = host.apply_cinematography_plan_to_shots_v4(
        raw_shots,
        bible,
        scenes_map,
        provider="muse_video_default",
        cinematography_style="prestige_drama",
        production_id="p5_multi_char_e2e",
    )
    plan_shots = summary["plan"]["shots"]
    assert len(enriched) == 8
    assert summary["camera_fit_counts"]["FAIL"] == 0, f"Unexpected camera-fit FAIL: {enriched}"
    assert summary["continuity_error_count"] == 0, f"Continuity errors on 3-char scene: {summary['plan']['continuity_report']}"

    # Verify FM-18 lip-sync safety (ZERO violations!) & multi-character framing >= 35%!
    fm18 = audit_fm18_multi_char_safety(plan_shots)
    assert fm18["ok"] is True, f"FM-18 violations: {fm18['violations']}"
    assert fm18["violation_count"] == 0
    assert fm18["multi_char_ratio"] >= 0.35, f"Expected >= 35% multi-char framing, got {fm18['multi_char_ratio']:.2%}"

    # Verify Katz modes actually appear (Dirty OTS, Depth-Staged 2-3 Shot, Indirection, Silent Master, Single Punctuation)
    modes_seen = {sh["katz_staging"].get("mode") for sh in plan_shots}
    assert "dirty_ots" in modes_seen
    assert "depth_three_shot" in modes_seen or "depth_two_shot" in modes_seen
    assert "indirection" in modes_seen
    assert "silent_master" in modes_seen
    assert "single_punctuation" in modes_seen

    # Verify Push/Zoom ratio <= 20% and 0 back-to-back push/zoom
    pz_summary = summary["intensity_budget_summary"]
    assert pz_summary["push_zoom_ratio"] <= 0.20 + 1e-9
    moves = [sh["movement_id"] for sh in enriched]
    assert not any(is_forward_push_zoom(a) and is_forward_push_zoom(b) for a, b in zip(moves, moves[1:]))

    # Verify 85mm never paired with push_in/dolly_in on ANY shot
    for sh in plan_shots:
        mid = sh["camera_movement"]["movement_id"]
        lf = sh["lens"]["focal_length_feel"]
        assert not (is_telephoto_lens(lf) and mid in {"slow_push_in", "dolly_in", "through_opening_push"}), (
            f"Shot {sh['shot_id']} paired {lf} with {mid}"
        )


def test_06_speaker_isolation_katz_balanced_mode_and_fm18_risk_boundaries() -> None:
    chars = {
        "ethan": CharacterSpec("ethan", "Ethan Cole", reference_asset_path="refs/ethan.png"),
        "vanessa": CharacterSpec("vanessa", "Vanessa Brooks", reference_asset_path="refs/vanessa.png"),
        "daniel": CharacterSpec("daniel", "Daniel Hart", reference_asset_path="refs/daniel.png"),
    }
    lines = [
        DialogueLineSpec("DL01", "SC01", "TBD", "ethan", "You knew the contract was void.", 1),
        DialogueLineSpec("DL02", "SC01", "TBD", "vanessa", "Only after Daniel called me.", 2),
        DialogueLineSpec("DL03", "SC01", "TBD", "daniel", "I warned both of you yesterday.", 3),
        DialogueLineSpec("DL04", "SC01", "TBD", "ethan", "Then why stay silent until now?", 4),
    ]
    lines_by_id = {l.line_id: l for l in lines}

    planned = plan_dialogue_shots(
        lines,
        character_registry=chars,
        scene_context={"location": "Grand Study", "time_of_day": "NIGHT"},
        insert_listener_reactions=True,
        framing_mode="katz_balanced",
    )
    assert len(planned) >= 4
    dup = validate_consecutive_dialogue_uniqueness([p.ownership for p in planned])
    assert dup["ok"] is True

    has_dirty_ots = False
    has_depth_multi = False
    has_indirection = False
    multi_or_ind_count = 0

    for p in planned:
        val = validate_speaker_ownership(p.ownership, character_registry=chars, dialogue_lines_by_id=lines_by_id)
        assert val.valid is True, f"{p.shot_id} failed validation: {val.errors}"
        assert val.risk is not None and val.risk.risk_level in {"LOW", "MEDIUM"}, (
            f"{p.shot_id} risk too high: {val.risk}"
        )
        assert "locked-off static tripod" in p.muse_prompt.section_b_camera.lower()
        if p.ownership.over_the_shoulder_occluded and not p.ownership.katz_depth_staged:
            has_dirty_ots = True
        if p.ownership.katz_depth_staged and len(p.ownership.visible_character_ids) >= 2:
            has_depth_multi = True
        if p.ownership.shot_type == "OFFSCREEN_DIALOGUE":
            has_indirection = True
        if len(p.ownership.visible_character_ids) >= 2 or p.ownership.shot_type == "OFFSCREEN_DIALOGUE":
            multi_or_ind_count += 1

    assert has_dirty_ots is True
    assert has_depth_multi is True
    assert has_indirection is True
    assert (multi_or_ind_count / len(planned)) >= 0.50

    # FM-18 Negative Guard: unoccluded multi-face SINGLE_SPEAKER MUST still score HIGH/CRITICAL!
    unsafe_spec = SpeakerOwnershipSpec(
        shot_id="SC01_BAD",
        shot_type="SINGLE_SPEAKER",
        active_speaker_id="ETHAN",
        visible_character_ids=["ETHAN", "VANESSA"],
        silent_character_ids=["VANESSA"],
        dialogue_line_ids=["DL01"],
        camera_target="ETHAN",
        speaker_lip_sync_required=True,
        framing="two-shot",
        over_the_shoulder_occluded=False,
        katz_depth_staged=False,
    )
    risk_bad = compute_multi_face_risk(unsafe_spec)
    assert risk_bad.risk_score >= 0.45
    assert risk_bad.risk_level in {"HIGH", "CRITICAL"}

    # Optional Katz multi-char mode on build_last_wedding_gift_cinematic_plan if story_bible exists
    sb_path = ROOT / "output" / "the_last_wedding_gift" / "story_bible.json"
    if sb_path.is_file():
        plan_katz = build_last_wedding_gift_cinematic_plan(sb_path, enable_katz_multi_char=True)
        fm18_lwg = audit_fm18_multi_char_safety(plan_katz.shots)
        assert fm18_lwg["ok"] is True
        assert fm18_lwg["multi_char_shots"] >= 5


# ---------------------------------------------------------------------------
# 5. Full P5-B Steven Katz Engine: FS/Three-Shot, A/I/L, Pos 1-10, 3-Char Continuity, Mobile Staging, EDL & QA
# ---------------------------------------------------------------------------


def test_07_katz_shot_sizes_ail_positions_mobile_staging_and_3char_continuity(tmp_path: Path) -> None:
    # A. Backward-compatible 9-key SHOT_SIZES intact + Katz extensions exposed
    assert len(SHOT_SIZES) == 9
    assert set(KATZ_SHOT_SIZES) == {"full_shot", "two_shot", "three_shot"}
    assert set(EXTENDED_SHOT_SIZES) == set(SHOT_SIZES) | set(KATZ_SHOT_SIZES)
    assert SHOT_SIZE_OPTICS_MAP["full_shot"] == KATZ_SHOT_SIZE_OPTICS_MAP["full_shot"] == {"lens_feel": "35mm_story", "dof": "medium"}
    assert SHOT_SIZE_OPTICS_MAP["three_shot"] == KATZ_SHOT_SIZE_OPTICS_MAP["three_shot"] == {"lens_feel": "35mm_story", "dof": "deep"}

    # B. Katz A/I/L patterns & Pos 1-10 (Pos 4-9 withheld eyeline)
    assert set(KATZ_STAGING_PATTERNS.keys()) == {"A", "I", "L"}
    assert set(KATZ_TWO_CHAR_POSITIONS.keys()) == set(range(1, 11))
    for p in range(1, 11):
        assert is_withheld_eyeline_position(p) is (4 <= p <= 9)
        assert KATZ_TWO_CHAR_POSITIONS[p]["withheld_eyeline"] is (4 <= p <= 9)

    # C. Mobile Staging keeps camera locked_off_static while actor moves in depth
    assert detect_mobile_staging_cue("Elena steps forward into the lamp light toward the table.") is True
    director = CinematographyDirector(provider="muse_video_default")
    sh_mobile = director.direct_shot(
        shot_id="SC01_MOB01",
        scene_id="SC01",
        story_beat="Mobile staging entrance",
        emotion="power_shift",
        emotion_intensity=0.78,
        duration_frames=144,
        active_speaker_id="ELENA",
        visible_characters=["ELENA", "VICTOR"],
        dialogue_text="Now we finish this on my terms.",
        acting_direction="Elena steps forward from background doorway into foreground third.",
        shot_size_hint="full_shot",
        mobile_staging=True,
        staging_pattern="I",
        staging_position=10,
        katz_staging={"katz_depth_staged": True, "over_the_shoulder_occluded": True},
    )
    assert sh_mobile.shot_size == "full_shot"
    assert sh_mobile.camera_movement.movement_id == "locked_off_static"
    assert sh_mobile.camera_continuity.mobile_staging is True
    assert sh_mobile.camera_continuity.staging_pattern == "I"
    assert sh_mobile.camera_continuity.staging_position == 10
    fit_mob = evaluate_first_frame_camera_fit(sh_mobile)
    assert fit_mob.status != "FAIL", f"Mobile staging depth-staged full_shot should not FAIL camera fit: {fit_mob.blocking_issues}"

    comp_mob = compile_cinematic_muse_prompt(sh_mobile)
    assert "Pattern I" in comp_mob.sections["6_COMPOSITION_AND_SHOT_SIZE"]
    assert "Katz Pos 10" in comp_mob.sections["6_COMPOSITION_AND_SHOT_SIZE"]
    assert "Mobile Staging" in comp_mob.sections["6_COMPOSITION_AND_SHOT_SIZE"]

    # D. 3+ char eyeline resolution eliminates "center" -> "camera_left" collapse
    eye_c_to_a = resolve_three_char_eyelines(
        ["MINH", "LINH", "HUNG"],
        {"MINH": "left", "LINH": "right", "HUNG": "center"},
        speaker="HUNG",
        listener="MINH",
        staging_pattern="L",
    )
    eye_c_to_b = resolve_three_char_eyelines(
        ["MINH", "LINH", "HUNG"],
        {"MINH": "left", "LINH": "right", "HUNG": "center"},
        speaker="HUNG",
        listener="LINH",
        staging_pattern="L",
    )
    assert eye_c_to_a["eyeline_direction"] == "camera_left"
    assert eye_c_to_b["eyeline_direction"] == "camera_right"
    assert eye_c_to_a["triangular_group"] is True

    # Also verify dramaturgy.framing_for_shot gives proper left/right look_direction for 3rd char!
    f_c_to_a = framing_for_shot(
        {"lines": [{"speaker": "Hùng", "to": "Minh", "text": "Anh xem lại đi."}]},
        shot_index_in_scene=2,
        sides={"Minh": "left", "Linh": "right", "Hùng": "center"},
    )
    f_c_to_b = framing_for_shot(
        {"lines": [{"speaker": "Hùng", "to": "Linh", "text": "Em cũng thấy mà."}]},
        shot_index_in_scene=3,
        sides={"Minh": "left", "Linh": "right", "Hùng": "center"},
    )
    assert f_c_to_a["look_direction"] == "screen-left"
    assert f_c_to_b["look_direction"] == "screen-right"

    # E. SpatialContinuityEngine:
    #    1) 3-char triangular turns (no false SPEAKER_EYELINE_FLIP / OPPOSING_SPEAKERS_SAME_EYELINE)
    #    2) Katz Pos 4-9 withheld eyeline tension (no false OPPOSING_SPEAKERS_SAME_EYELINE)
    #    3) Neutral bridge `center_axis` legal axis crossing + world-space reverse lighting key_left <-> key_right
    #    4) Intentional axis cross resets/flips eyelines without false post-cross SPEAKER_EYELINE_FLIP
    def _mk(sid, sc, spk, vis, axis, eye, *, lst="", pos=None, pat="", cross=False, just="", light="win_key_left", wlight=""):
        return CinematicShotSpec(
            shot_id=sid,
            scene_id=sc,
            story_beat="Test",
            emotion="confrontation",
            emotion_intensity=0.65,
            active_speaker_id=spk,
            visible_characters=vis,
            silent_characters=[c for c in vis if c != spk],
            dialogue_line_ids=[f"DL_{sid}"] if spk else [],
            shot_size="medium_close_up",
            camera_level="eye_level",
            camera_movement=CameraMovementInstruction.from_registry("locked_off_static", duration_frames=96),
            lens=LensSpec(focus_target=spk or vis[0]),
            camera_continuity=CameraContinuitySpec(
                axis_side=axis,
                eyeline_direction=eye,
                intentional_axis_cross=cross,
                axis_cross_justification=just,
                lighting_direction=light,
                world_lighting_key=wlight,
                staging_pattern=pat,
                staging_position=pos,
                withheld_eyeline=is_withheld_eyeline_position(pos),
                target_listener_id=lst,
            ),
            audio=ShotAudioSpec(dialogue_text="Line." if spk else ""),
            generation_policy=GenerationPolicySpec(),
        )

    eng = SpatialContinuityEngine()

    # 1. 3-char triangle + Pos 6 withheld eyeline + world-space reverse lighting
    sc_tri = [
        _mk("SC1_S1", "SC01", "MINH", ["MINH", "LINH"], "left_of_axis", "camera_right", lst="LINH", pat="L", light="window_key_left", wlight="window_north"),
        _mk("SC1_S2", "SC01", "HUNG", ["HUNG", "MINH"], "left_of_axis", "camera_left", lst="MINH", pat="L", light="window_key_right", wlight="window_north"),
        _mk("SC1_S3", "SC01", "HUNG", ["HUNG", "LINH"], "left_of_axis", "camera_right", lst="LINH", pat="L", light="window_key_left", wlight="window_north"),
        _mk("SC1_S4", "SC01", "LINH", ["LINH", "HUNG"], "left_of_axis", "camera_right", lst="HUNG", pat="L", pos=6, light="window_key_right", wlight="window_north"),
    ]
    rep_tri = eng.validate_plan(sc_tri)
    assert rep_tri.status == "PASS", f"Expected PASS on 3-char + Pos 6 + world lighting, got: {rep_tri.issues}"

    # 2. Neutral bridge `center_axis` allows legal crossing to right_of_axis, AND Shot 1 center_axis doesn't disable check!
    sc_bridge = [
        _mk("SC2_S1", "SC02", "A", ["A"], "center_axis", "camera_center"),
        _mk("SC2_S2", "SC02", "A", ["A"], "left_of_axis", "camera_right"),
        _mk("SC2_S3", "SC02", None, ["A", "B"], "center_axis", "camera_center"),
        _mk("SC2_S4", "SC02", "B", ["B"], "right_of_axis", "camera_right"),
    ]
    rep_bridge = eng.validate_plan(sc_bridge)
    assert rep_bridge.error_count == 0, f"Neutral bridge failed: {rep_bridge.issues}"

    # Verify Shot 1 center_axis does NOT disable 180-deg check for later illegal flip!
    sc_illegal_after_center = [
        _mk("SC3_S1", "SC03", "A", ["A"], "center_axis", "camera_center"),
        _mk("SC3_S2", "SC03", "A", ["A"], "left_of_axis", "camera_right"),
        _mk("SC3_S3", "SC03", "B", ["B"], "right_of_axis", "camera_left"),
    ]
    rep_illegal = eng.validate_plan(sc_illegal_after_center)
    assert any(i.code == "UNINTENDED_180_AXIS_CROSS" for i in rep_illegal.issues)

    # 3. Intentional axis cross flips speaker eyeline so post-cross shots pass cleanly!
    sc_cross = [
        _mk("SC4_S1", "SC04", "A", ["A"], "left_of_axis", "camera_right"),
        _mk("SC4_S2", "SC04", "B", ["B"], "right_of_axis", "camera_right", cross=True, just="Character B crosses room to doorway (pivot shot)"),
        _mk("SC4_S3", "SC04", "A", ["A"], "right_of_axis", "camera_left"),
    ]
    rep_cross = eng.validate_plan(sc_cross)
    assert rep_cross.error_count == 0, f"Post-intentional-cross eyeline broke: {rep_cross.issues}"

    # F. Katz Editorial Transition Metadata propagated into EDL
    for tr in KATZ_EDITORIAL_TRANSITIONS:
        assert tr in EDIT_TRANSITION_KINDS
    ed_meta = build_katz_editorial_transition_meta(
        "overlap_action",
        overlap_frames=10,
        graphic_anchor="doorframe vertical axis",
        spatial_vector="left_to_right_entry",
        indirection_bridge=True,
    )
    assert ed_meta["overlap_action_frames"] == 10
    assert ed_meta["cut_on_action"] is True

    contract = ProductionContract(
        production_id="katz_edl_test",
        title="Katz EDL",
        approved_dialogue_manifest=[],
        target_duration_frames=144,
        fps_num=24,
        fps_den=1,
        duration_tolerance_frames=12,
        audio_delivery_spec=AudioDeliverySpec(require_soundtrack=False),
        character_registry={"elena": CharacterSpec("elena", "Elena")},
        scene_registry=[SceneSpec("SC01", 1, "Foyer")],
        shots=[ShotContractSpec("SC01_MOB01", 1, "SC01", planned_duration_frames=144, character_ids=("elena",))],
    )
    edl = build_edl_from_contract(
        contract,
        {
            "SC01_MOB01": ShotMediaTimingInput(
                shot_id="SC01_MOB01",
                asset=ArtifactRecord("A1", "katz_edl_test", "video_clip", "clip.mp4", shot_id="SC01_MOB01", actual_duration_frames=144, validation_status="APPROVED"),
            )
        },
    )
    sh_mobile.camera_continuity.editorial_transition_meta = ed_meta
    sh_mobile.transition_out = "overlap_action"
    edl_enriched = apply_cinematography_plan_to_edl(edl, [sh_mobile])
    pic_item = edl_enriched.tracks["picture"].items[0]
    assert pic_item.transition_out.kind == "overlap_action"
    assert pic_item.metadata["editorial_transition_meta"]["overlap_action_frames"] == 10
    assert pic_item.metadata["katz_staging"]["staging_pattern"] == "I"
    assert edl_enriched.verify_signature() is True

    # G. QA directional sign check: pan_left clip MUST FAIL when expected movement is truck_right (pan_left_bg)!
    wrong_way_clip = generate_synthetic_camera_clip(tmp_path / "pan_left.mp4", motion_kind="pan_left", duration_s=1.0)
    right_way_clip = generate_synthetic_camera_clip(tmp_path / "pan_right.mp4", motion_kind="pan_right", duration_s=1.0)
    qa_wrong = evaluate_clip_camera_motion(wrong_way_clip, expected_movement_id="truck_right", shot_id="QA_WRONG")
    qa_right = evaluate_clip_camera_motion(right_way_clip, expected_movement_id="truck_right", shot_id="QA_RIGHT")
    assert qa_wrong.status == "FAIL", f"Wrong-way pan should FAIL truck_right QA: {qa_wrong}"
    assert qa_right.status == "PASS", f"Correct-way pan should PASS truck_right QA: {qa_right}"


def test_12_katz_shot_by_shot_storyboard_optics_and_previz_elevation_guards() -> None:
    """Verify Gói 2+ permanent fixes: optical camera-angle horizon cues, Katz A/I/L + Pos injection,
    tightened 65% camera-level monotony guard, and exterior is_interior guard in Blender Previz."""
    from studio.cinematography import compile_storyboard_magnetism_prompt
    from studio.blender_previz import audit_previz_geometry_safety, compile_shot_3d_spec

    # 1. Storyboard magnetism compiler emits concrete horizon/elevation geometry + Katz Pos 10 blocking
    sb_res = compile_storyboard_magnetism_prompt(
        shot_id="SC13_SH126_TEST",
        subject_and_pre_action_pose="Nathan sets the eviction notice down before Marcus.",
        scene_context="INT. HALE BOARDROOM - DAY",
        emotion="authority",
        shot_size="full_shot",
        camera_level="low_angle",
        is_interior=True,
        katz_staging={"staging_pattern": "I", "two_char_position": 10},
    )
    pr_low = sb_res["prompt"].lower()
    assert "horizon line low in bottom third" in pr_low
    assert "katz shot-by-shot blocking" in pr_low
    assert "katz pos 10" in pr_low
    assert "flat side-by-side proscenium lineup" in pr_low

    sb_top = compile_storyboard_magnetism_prompt(
        shot_id="SC10_SH085_TEST",
        subject_and_pre_action_pose="Silver fountain pen signs legal letter on walnut desk.",
        scene_context="INT. HALE BOARDROOM - MORNING",
        emotion="authority",
        shot_size="insert",
        camera_level="overhead",
        is_interior=True,
        has_visible_faces=False,
    )
    assert "80-90 deg straight downward" in sb_top["prompt"].lower()

    # 2. Tightened 65% camera-level variety guard flags 72% flat eye_level plans
    flat_plan = [{"shot_id": f"S{i}", "camera_level": "eye_level" if i < 8 else "slightly_low", "shot_size": "wide" if i == 0 else "close_up", "movement_id": "locked_off_static" if i % 2 == 0 else "slow_pan", "planned_duration_frames": 96 if i % 2 == 0 else 168} for i in range(10)]
    audit_res = audit_cinematography_variety(flat_plan)
    assert "MONOTONOUS_CAMERA_LEVEL" in audit_res["issue_codes"]

    # 3. Blender Previz preserves is_interior=False and widened low/high elevation stays safely bounded
    ext_spec = compile_shot_3d_spec(
        {
            "shot_id": "SC05_SH027_EXT",
            "scene_id": "SC05",
            "shot_size": "wide",
            "camera_level": "low_angle",
            "emotion": "rising_tension",
            "emotion_intensity": 0.85,
            "is_interior": False,
            "camera_movement": {"movement_id": "low_angle_tracking", "duration_frames": 96},
            "visible_characters": ["NATHAN"],
        }
    )
    assert ext_spec.is_interior is False
    assert ext_spec.to_dict()["is_interior"] is False
    assert 0.65 <= ext_spec.camera.start_loc[2] <= 0.90
    geom = audit_previz_geometry_safety(ext_spec)
    assert geom["ok"] is True, f"Widened low_angle should pass previz safety: {geom}"

