"""Wave 6A — Cinema Pipeline Hardening: Director, Valence FACS, Compact Muse & Continuity Suite.

100% offline deterministic verification (0 paid API calls, 0 writes to output/* or audit/*):
1. 24+ Screenplay Emotion Synonym Mapper (`EMOTION_SYNONYM_MAP`, `resolve_emotion_profile_key`)
   & Shot-Size Optics Auto-Coupler (`SHOT_SIZE_OPTICS_MAP`) in `director.py` + `prompt_compiler.py`.
2. Valence-Aware 2D FACS Matrix (`FACS_VALENCE_PROFILES`, `resolve_facs_directive`) eliminating
   valence-blind tears on icy authority, arrogance, tenderness, shock, and faceless object inserts.
3. Expanded US Regional Dialect Lock (`East Coast`, `Mid-Atlantic`, `West Coast`, `New England`,
   `Southern`, `American English`, `US English`) & Compact Front-Loaded Muse Mode (`< 300` words,
   Camera + Shot Size/Angle + 3-Layer Depth + Chiaroscuro in first 80 words, 13 sections retained).
4. Crowd Continuity Boilerplate Stripper (`_extract_shot_crowd_text`) & Stateful Scripted Costume
   Transitions (`CLEAN -> WINE_STAINED -> COAT_DRAPED`) in `continuity.py`.
"""

from __future__ import annotations

import json
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from studio.cinematography import (
    EMOTION_PROFILES,
    EMOTION_SYNONYM_MAP,
    FACS_INTENSITY_GUIDES,
    FACS_VALENCE_PROFILES,
    PROMPT_SECTION_ORDER,
    SHOT_SIZE_OPTICS_MAP,
    SHOT_SIZES,
    CameraContinuitySpec,
    CameraMovementInstruction,
    CinematicShotPlan,
    CinematicShotSpec,
    CinematographyDirector,
    GenerationPolicySpec,
    LensSpec,
    ShotAudioSpec,
    SpatialContinuityEngine,
    compile_cinematic_muse_prompt,
    compile_storyboard_magnetism_prompt,
    get_emotion_visual_palette,
    resolve_emotion_profile_key,
    resolve_facs_directive,
)
from studio.cinematography.prompt_compiler import _infer_voice_accent_from_meta
from studio.production_contract import SceneSpec


# ---------------------------------------------------------------------------
# 1. 24+ Emotion Synonym Mapper & Non-Empty HEX Palette Guarantee
# ---------------------------------------------------------------------------


def test_01_emotion_synonym_mapper_and_hex_palette_coverage() -> None:
    expected_groups: list[tuple[tuple[str, ...], set[str]]] = [
        (("tenderness", "empathy", "warmth", "affection"), {"emotional_vulnerability"}),
        (("arrogance", "smug", "condescension", "triumph", "cold_authority"), {"authority"}),
        (("suspense", "dread", "unease", "curiosity", "tension"), {"suspicion", "rising_tension"}),
        (("anger", "fury", "hostile", "confrontational"), {"confrontation"}),
        (("desperation", "fear", "terror", "anxious"), {"panic"}),
        (("grief", "remorse", "regret", "shame", "sorrow"), {"defeat"}),
        (("embarrassment", "belittled"), {"humiliation"}),
        (("resolve", "steely", "calm_authority", "control"), {"determination"}),
        (("peace", "relief", "closure", "calm"), {"emotional_resolution"}),
        (("betrayal", "revelation", "disbelief"), {"discovery_betrayal"}),
    ]

    assert len(EMOTION_SYNONYM_MAP) >= 35
    for k, target in EMOTION_SYNONYM_MAP.items():
        assert target in EMOTION_PROFILES, f"Synonym '{k}' maps to unknown profile '{target}'"

    director = CinematographyDirector(provider="muse_video_default")
    checked_count = 0
    for synonyms, allowed_targets in expected_groups:
        for syn in synonyms:
            checked_count += 1
            resolved = resolve_emotion_profile_key(syn)
            assert resolved in allowed_targets, f"Expected '{syn}' -> {allowed_targets}, got '{resolved}'"
            # Hyphen / space / uppercase normalization
            assert resolve_emotion_profile_key(syn.upper().replace("_", "-")) == resolved
            assert resolve_emotion_profile_key(syn.replace("_", " ")) == resolved

            pal = get_emotion_visual_palette(syn)
            assert pal["emotion"] == resolved
            assert len(pal["color_palette_hex"]) == 3

            shot = director.direct_shot(
                shot_id=f"SC01_SH{checked_count:03d}",
                scene_id="SC01",
                story_beat=f"Beat {syn}",
                emotion=syn,
                emotion_intensity=0.68,
                duration_frames=120,
                active_speaker_id="DANIEL",
                visible_characters=["DANIEL"],
                dialogue_text="Check the signature on page four.",
            )
            assert shot.camera_level == EMOTION_PROFILES[resolved]["camera_level"]

            compiled = compile_cinematic_muse_prompt(shot)
            assert len(compiled.color_palette_hex) == 3, f"Empty HEX palette for synonym '{syn}'"
            assert compiled.color_palette_hex == list(EMOTION_PROFILES[resolved]["color_palette_hex"])
            assert "Color Palette Lock (HEX):" in compiled.sections["1_SCENE_CONTEXT"]

            sb = compile_storyboard_magnetism_prompt(
                shot_id=shot.shot_id,
                subject_and_pre_action_pose="Daniel rests his hand on the closed leather folder",
                scene_context="INT. Mahogany dining room",
                emotion=syn,
            )
            assert sb["color_palette_hex"] == list(EMOTION_PROFILES[resolved]["color_palette_hex"])

    assert checked_count >= 38
    assert resolve_emotion_profile_key("unknown_custom_mood_xyz") == "rising_tension"


# ---------------------------------------------------------------------------
# 2. Shot-Size Lens / DoF Auto-Coupler in Manual Override
# ---------------------------------------------------------------------------


def test_02_shot_size_optics_auto_coupler_in_manual_override() -> None:
    expected_optics = {
        "extreme_wide": ("24mm_wide", "deep"),
        "wide": ("24mm_wide", "deep"),
        "medium_wide": ("35mm_story", "medium"),
        "medium": ("50mm_natural", "shallow"),
        "medium_close_up": ("50mm_natural", "shallow"),
        "over_the_shoulder": ("50mm_natural", "shallow"),
        "close_up": ("85mm_portrait", "very_shallow"),
        "extreme_close_up": ("105mm_telephoto", "very_shallow"),
        "insert": ("105mm_telephoto", "very_shallow"),
    }
    assert set(SHOT_SIZES) == set(expected_optics.keys())
    for sz, (exp_lens, exp_dof) in expected_optics.items():
        assert SHOT_SIZE_OPTICS_MAP[sz]["lens_feel"] == exp_lens
        assert SHOT_SIZE_OPTICS_MAP[sz]["dof"] == exp_dof

    director = CinematographyDirector(provider="muse_video_default")

    # Base emotion 'rising_tension' defaults to 50mm_natural / shallow.
    # Overriding shot_size WITHOUT explicit lens_feel/dof MUST auto-couple optics!
    for idx, (sz, (exp_lens, exp_dof)) in enumerate(expected_optics.items(), start=1):
        sh_manual = director.direct_shot(
            shot_id=f"SC01_SH{idx:03d}",
            scene_id="SC01",
            story_beat="Optics test",
            emotion="rising_tension",
            emotion_intensity=0.55,
            duration_frames=120,
            active_speaker_id=None,
            visible_characters=["DANIEL"],
            manual_override={"movement_id": "locked_off_static", "shot_size": sz},
        )
        assert sh_manual.shot_size == sz
        assert sh_manual.lens.focal_length_feel == exp_lens
        assert sh_manual.lens.depth_of_field == exp_dof

        # Also works when manual_override only overrides shot_size without movement_id
        sh_hybrid = director.direct_shot(
            shot_id=f"SC02_SH{idx:03d}",
            scene_id="SC02",
            story_beat="Hybrid size override",
            emotion="rising_tension",
            emotion_intensity=0.55,
            duration_frames=120,
            active_speaker_id=None,
            visible_characters=["DANIEL"],
            manual_override={"shot_size": sz},
        )
        assert sh_hybrid.shot_size == sz
        assert sh_hybrid.lens.focal_length_feel == exp_lens
        assert sh_hybrid.lens.depth_of_field == exp_dof

    # Explicit lens_feel / dof in manual_override MUST still take precedence over auto-derived optics
    sh_explicit_lens = director.direct_shot(
        shot_id="SC03_SH001",
        scene_id="SC03",
        story_beat="Claustrophobic wide close-up",
        emotion="panic",
        emotion_intensity=0.80,
        duration_frames=120,
        active_speaker_id=None,
        visible_characters=["VICTOR"],
        manual_override={
            "movement_id": "subtle_handheld",
            "shot_size": "close_up",
            "lens_feel": "35mm_story",
            "dof": "medium",
        },
    )
    assert sh_explicit_lens.shot_size == "close_up"
    assert sh_explicit_lens.lens.focal_length_feel == "35mm_story"
    assert sh_explicit_lens.lens.depth_of_field == "medium"


# ---------------------------------------------------------------------------
# 3. Valence-Aware 2D FACS Matrix (Fixes FACS Valence-Blindness)
# ---------------------------------------------------------------------------


def test_03_valence_aware_2d_facs_matrix_eliminates_valence_blindness() -> None:
    # Backward compatibility: legacy FACS_INTENSITY_GUIDES intact
    assert set(FACS_INTENSITY_GUIDES.keys()) == {1, 2, 3, 4, 5}
    assert set(FACS_VALENCE_PROFILES.keys()) == {
        "ICY_AUTHORITY",
        "ARROGANCE",
        "TENDERNESS",
        "SHOCK_FEAR",
        "GRIEF_VULNERABILITY",
    }

    director = CinematographyDirector(provider="muse_video_default")

    # A. Object / architecture insert (visible_characters=[]) -> omit human FACS cleanly!
    sh_insert = director.direct_shot(
        shot_id="SC01_SH001",
        scene_id="SC01",
        story_beat="Macro insert of brass signet ring on mahogany table",
        emotion="grief",
        emotion_intensity=0.95,
        duration_frames=96,
        active_speaker_id=None,
        visible_characters=[],
    )
    comp_insert = compile_cinematic_muse_prompt(sh_insert)
    s9_insert = comp_insert.sections["9_ACTING_AND_EMOTIONAL_DIRECTION"]
    assert "No human face in frame — FACS facial directives omitted" in s9_insert
    assert "AU1" not in s9_insert and "AU4" not in s9_insert
    assert "single tear" not in s9_insert.lower() and "moist eyes" not in s9_insert.lower()

    # B. ICY_AUTHORITY at peak intensity (0.92) -> NEVER tears/AU1+AU4; steely stillness + AU23/AU4 + explicit anti-tear negative!
    for icy_emo in ("authority", "power_shift", "determination", "suspicion", "rising_tension", "confrontation"):
        facs_icy = resolve_facs_directive(icy_emo, 0.92, visible_characters=["DANIEL"])
        assert facs_icy["valence"] == "ICY_AUTHORITY"
        assert "AU1+AU4" not in facs_icy["directive"]
        assert "single tear" not in facs_icy["directive"].lower()
        assert "moist eyes" not in facs_icy["directive"].lower()
        assert "AU23" in facs_icy["directive"] or "AU4" in facs_icy["directive"]
        assert "no crying, no moist tears, no melodramatic breakdown" in facs_icy["negatives"]

    sh_daniel = director.direct_shot(
        shot_id="SC06_SH004",
        scene_id="SC06",
        story_beat="Daniel quietly authorizes the acquisition",
        emotion="authority",
        emotion_intensity=0.92,
        duration_frames=120,
        active_speaker_id="DANIEL",
        visible_characters=["DANIEL"],
        dialogue_text="Proceed with the transfer.",
    )
    comp_daniel = compile_cinematic_muse_prompt(sh_daniel)
    assert "AU1+AU4" not in comp_daniel.sections["9_ACTING_AND_EMOTIONAL_DIRECTION"]
    assert "single tear" not in comp_daniel.sections["9_ACTING_AND_EMOTIONAL_DIRECTION"].lower()
    assert "no crying, no moist tears, no melodramatic breakdown" in comp_daniel.negative_prompt
    assert "no crying, no moist tears, no melodramatic breakdown" in comp_daniel.sections["12_NEGATIVE_CONSTRAINTS"]

    # C. ARROGANCE (Victor at 0.90) -> asymmetric smug smirk (AU12+AU14), raised brow, zero tears!
    for arr_emo in ("arrogance", "smug", "condescension"):
        facs_arr = resolve_facs_directive(arr_emo, 0.90, visible_characters=["VICTOR"])
        assert facs_arr["valence"] == "ARROGANCE"
        assert "AU12+AU14" in facs_arr["directive"]
        assert "smug smirk" in facs_arr["directive"].lower()
        assert "raised brow" in facs_arr["directive"].lower()
        assert "zero tears" in facs_arr["directive"].lower()
        assert "moist eyes" not in facs_arr["directive"].lower()
        assert "no crying, no moist tears, no melodramatic breakdown" in facs_arr["negatives"]

    # D. TENDERNESS (Hannah/Daniel at 0.88) -> gentle Duchenne eye softness (AU6+AU12), dry composed gaze!
    for tend_emo in ("emotional_resolution", "warmth", "tenderness"):
        facs_tend = resolve_facs_directive(tend_emo, 0.88, visible_characters=["HANNAH"])
        assert facs_tend["valence"] == "TENDERNESS"
        assert "AU6+AU12" in facs_tend["directive"]
        assert "duchenne" in facs_tend["directive"].lower()
        assert "dry composed gaze" in facs_tend["directive"].lower()
        assert "single tear" not in facs_tend["directive"].lower()

    # E. SHOCK_FEAR at 0.90 -> stunned alert (AU5 / AU1+AU2), zero tears!
    facs_shock = resolve_facs_directive("shock", 0.90, visible_characters=["ARTHUR"])
    assert facs_shock["valence"] == "SHOCK_FEAR"
    assert "AU5" in facs_shock["directive"]
    assert "single tear" not in facs_shock["directive"].lower()

    # F. ONLY GRIEF_VULNERABILITY at intensity >= 4 unlocks moist eyes / quiet single tear (AU1+AU4)!
    facs_grief_low = resolve_facs_directive("grief", 0.35, visible_characters=["HANNAH"])
    assert facs_grief_low["valence"] == "GRIEF_VULNERABILITY"
    assert facs_grief_low["level"] == 2
    assert "single tear" not in facs_grief_low["directive"].lower()
    assert "no crying, no moist tears, no melodramatic breakdown" in facs_grief_low["negatives"]

    for gv_emo in ("emotional_vulnerability", "defeat", "humiliation", "grief", "remorse"):
        facs_gv_high = resolve_facs_directive(gv_emo, 0.84, visible_characters=["HANNAH"])
        assert facs_gv_high["valence"] == "GRIEF_VULNERABILITY"
        assert facs_gv_high["level"] >= 4
        assert "AU1+AU4" in facs_gv_high["directive"]
        assert "moist eyes" in facs_gv_high["directive"].lower()
        assert "single tear" in facs_gv_high["directive"].lower()


# ---------------------------------------------------------------------------
# 4. Dialect Accent Lock Expansion & Compact Front-Loaded Muse Mode (< 300 words)
# ---------------------------------------------------------------------------


def test_04_expanded_us_dialect_lock_and_compact_front_loaded_muse_mode() -> None:
    us_descriptors = (
        "Cultured East Coast executive baritone",
        "Crisp Mid-Atlantic cadence",
        "Relaxed West Coast alto",
        "Poised New England academic tone",
        "Warm Southern gentleman drawl",
        "Contemporary American English speaker",
        "Grounded US English delivery",
    )
    for desc in us_descriptors:
        inferred = _infer_voice_accent_from_meta({"notes": desc})
        assert "en-US" in inferred, f"Failed to infer en-US from '{desc}': got '{inferred}'"

    director = CinematographyDirector(provider="muse_video_default")
    bloated_shot = director.direct_shot(
        shot_id="SC03_SH004",
        scene_id="SC03",
        story_beat="Scene 3: The Private Dining Confrontation Over Vintage Cabernet",
        emotion="arrogance",
        emotion_intensity=0.86,
        duration_frames=144,
        active_speaker_id="VICTOR",
        visible_characters=["VICTOR", "HANNAH"],
        dialogue_line_ids=["DL014"],
        dialogue_text="Check the vintage again before you embarrass this entire dining room.",
        scene_context=(
            "16:9 widescreen 35mm live-action cinema. Exclusive mahogany private dining room with warm crystal "
            "sconces and white linen tables. Color palette: deep navy (#263849) and warm brass (#C9A66B). "
            "Wardrobe: VICTOR wears bespoke midnight-blue peak-lapel dinner suit with silk pocket square. "
            "SOLO FOREGROUND SUBJECT ONLY: Victor stands beside the table."
        ),
        acting_direction=(
            "Victor tilts his chin with cold amusement while swirling the crystal wine glass slowly in one hand, "
            "glancing down toward Hannah. AMBIENT AUDIO: Strictly dry quiet room tone only (< -30 dBFS); "
            "ZERO background music, ZERO synth drone, ZERO secondary chatter."
        ),
        lighting_direction="warm_chandelier_side_key_left",
        background_landmark="paneled mahogany wine library and brass sconces",
        costume_state={
            "VICTOR": "bespoke midnight-blue three-piece dinner suit with white dress shirt",
            "HANNAH": "crisp white tailored button-down server shirt and black half-apron",
        },
        prop_state=["Crystal Cabernet Glass", "Leather Wine List"],
        manual_override={"movement_id": "slow_push_in", "shot_size": "medium_close_up", "camera_level": "slightly_low"},
    )
    char_reg = {
        "VICTOR": {"description": "38-year-old East Coast financier, sharp jawline, slick dark hair"},
        "HANNAH": {"description": "31-year-old Mid-Atlantic sommelier, chestnut hair in low bun"},
        "DANIEL": {"description": "35-year-old New England executive in charcoal overcoat"},
    }

    comp_full = compile_cinematic_muse_prompt(
        bloated_shot,
        character_registry=char_reg,
        all_film_character_ids=["VICTOR", "HANNAH", "DANIEL"],
        crowd_state="full_audience",
        strict_aspect_ratio_lock="16:9",
        strict_voice_accent_lock=True,
        compact_muse_mode=False,
    )
    assert "en-US" in comp_full.voice_accent_lock
    assert "no British or RP accent drift" in comp_full.negative_prompt
    assert not any("MISSING_VOICE_ACCENT_LOCK" in c for c in comp_full.contradictions)

    comp_compact = compile_cinematic_muse_prompt(
        bloated_shot,
        character_registry=char_reg,
        all_film_character_ids=["VICTOR", "HANNAH", "DANIEL"],
        crowd_state="full_audience",
        strict_aspect_ratio_lock="16:9",
        strict_voice_accent_lock=True,
        compact_muse_mode=True,
    )
    # 1. Compact prompt MUST be < 300 words and substantially shorter than verbose mode
    assert comp_compact.word_count < 300, f"Compact prompt exceeded 300 words: {comp_compact.word_count}"
    assert comp_compact.word_count == len(comp_compact.full_prompt.split())
    assert comp_compact.word_count < comp_full.word_count

    # 2. All 13 sections MUST still be populated in `sections` for auditability
    assert list(comp_compact.sections.keys()) == list(PROMPT_SECTION_ORDER)
    assert all(comp_compact.sections[k].strip() for k in PROMPT_SECTION_ORDER)

    # 3. First 80 words MUST front-load Camera Movement + Shot Size/Angle + 3-Layer Depth + Chiaroscuro Lighting
    first_80_words = " ".join(comp_compact.full_prompt.split()[:80]).lower()
    assert "camera movement:" in first_80_words and ("slow push in" in first_80_words or "slow push-in" in first_80_words)
    assert "slow_push_in" not in first_80_words and "->" not in first_80_words
    assert "shot size & angle:" in first_80_words and "medium close up" in first_80_words and "slightly low" in first_80_words
    assert "3-layer depth:" in first_80_words
    assert "chiaroscuro lighting:" in first_80_words

    # 4. Exact dialogue, speaker isolation, off-screen exclusion, and single deduplicated hygiene rule preserved
    assert "Check the vintage again before you embarrass this entire dining room." in comp_compact.full_prompt
    assert "HANNAH" in comp_compact.full_prompt and "MOUTH CLOSED" in comp_compact.full_prompt
    assert "AMBIENT AUDIO:" not in comp_compact.full_prompt
    assert comp_compact.full_prompt.count("Hygiene:") == 1

    # 5. Read-only stress test across ALL 50 real shots of `the_cost_of_respect` if present on disk
    cor_plan_path = ROOT / "output" / "the_cost_of_respect" / "cinematography_plan.json"
    if cor_plan_path.is_file():
        cor_plan = CinematicShotPlan.from_dict(json.loads(cor_plan_path.read_text(encoding="utf-8")))
        for sh in cor_plan.shots:
            cc = compile_cinematic_muse_prompt(sh, compact_muse_mode=True)
            assert cc.word_count < 300, f"{sh.shot_id} compact word_count={cc.word_count} >= 300"
            lead_80 = " ".join(cc.full_prompt.split()[:80]).lower()
            assert "camera movement:" in lead_80
            assert "shot size & angle:" in lead_80
            assert "3-layer depth:" in lead_80
            assert "chiaroscuro lighting:" in lead_80


# ---------------------------------------------------------------------------
# 5. Crowd Continuity Regex Fix & Stateful Scripted Costume Transitions
# ---------------------------------------------------------------------------


def test_05_crowd_continuity_regex_fix_and_scripted_costume_transitions() -> None:
    director = CinematographyDirector(provider="muse_video_default")
    engine = SpatialContinuityEngine()
    sc_empty = SceneSpec(scene_id="SC01", scene_num=1, title="Private Study", location_id="study", crowd_state="empty")

    # A. Empty-room shots compiled into full 13-section AND compact prompts MUST NOT false-positive
    #    on 'Crowd Consistency Lock (empty): ... guests, or audience', 'Raw Clip Hygiene: ... crowd murmurs',
    #    or 'Negative Constraints: ... no crowd, no guests, no audience'!
    sh1 = director.direct_shot(
        shot_id="SC01_SH001",
        scene_id="SC01",
        story_beat="Daniel reviews the acquisition dossier alone at his desk.",
        scene_context="INT. Private Mahogany Study — quiet late evening.",
        acting_direction="Daniel turns a page calmly in silence.",
        emotion="determination",
        emotion_intensity=0.60,
        duration_frames=120,
        active_speaker_id=None,
        visible_characters=["DANIEL"],
    )
    sh2 = director.direct_shot(
        shot_id="SC01_SH002",
        scene_id="SC01",
        story_beat="Arthur steps inside the doorway and closes the oak door.",
        scene_context="INT. Private Mahogany Study — quiet late evening.",
        acting_direction="Arthur pauses respectfully beside the desk.",
        emotion="suspicion",
        emotion_intensity=0.55,
        duration_frames=120,
        active_speaker_id="ARTHUR",
        visible_characters=["ARTHUR"],
        dialogue_text="The transfer has cleared.",
        eyeline_direction="camera_left",
    )
    comp1 = compile_cinematic_muse_prompt(sh1, scene_spec=sc_empty)
    comp2 = compile_cinematic_muse_prompt(sh2, scene_spec=sc_empty, compact_muse_mode=True)

    rep_empty_ok = engine.validate_scene_crowd_continuity(
        [sh1, sh2],
        prompts_by_shot={"SC01_SH001": comp1, "SC01_SH002": comp2},
        scene_specs={"SC01": sc_empty},
    )
    assert rep_empty_ok.status == "PASS", [i.to_dict() for i in rep_empty_ok.issues]
    assert rep_empty_ok.error_count == 0

    # Also verify bracketed [Crowd Consistency Lock ...], [Raw Clip Hygiene ...], Negative Constraints: clauses
    bracketed_shot = {
        "shot_id": "SC01_SH003",
        "scene_id": "SC01",
        "action": "Close-up on brass pen resting on leather blotter.",
        "full_prompt": (
            "Close-up on brass pen. [Crowd Consistency Lock (empty): zero crowd, guests, or audience] "
            "[Raw Clip Hygiene: strictly no crowd murmurs or audience chatter] "
            "Negative Constraints: no crowd, no guests, no spectators."
        ),
        "negative_prompt": "no crowd, no guests, no audience",
    }
    rep_bracket_ok = engine.validate_scene_crowd_continuity(
        [bracketed_shot],
        scene_specs={"SC01": sc_empty},
    )
    assert rep_bracket_ok.status == "PASS", [i.to_dict() for i in rep_bracket_ok.issues]

    # Genuine crowd violation in an empty scene MUST still flag CROWD_CONTINUITY_CONFLICT!
    real_crowd_violation = {
        "shot_id": "SC01_SH004",
        "scene_id": "SC01",
        "action": "Packed room of applauding guests cheering behind the desk.",
    }
    rep_crowd_bad = engine.validate_scene_crowd_continuity(
        [sh1, real_crowd_violation],
        prompts_by_shot={"SC01_SH001": comp1},
        scene_specs={"SC01": sc_empty},
    )
    assert rep_crowd_bad.status == "FAIL"
    assert any(i.code == "CROWD_CONTINUITY_CONFLICT" and i.shot_id == "SC01_SH004" for i in rep_crowd_bad.issues)

    # B. Scripted Costume Lifecycle FSM: CLEAN -> WINE_STAINED -> COAT_DRAPED
    def _mk_costume_shot(sid: str, outfit: str, *, meta: dict | None = None, cont_marker: object = None) -> CinematicShotSpec:
        cont = CameraContinuitySpec(
            axis_side="left_of_axis",
            eyeline_direction="camera_right",
            costume_state={"HANNAH": outfit},
        )
        if cont_marker is not None:
            setattr(cont, "scripted_costume_transition", cont_marker)
        spec = CinematicShotSpec(
            shot_id=sid,
            scene_id="SC03",
            story_beat="Dining confrontation",
            emotion="humiliation",
            emotion_intensity=0.75,
            active_speaker_id=None,
            visible_characters=["HANNAH"],
            silent_characters=["HANNAH"],
            dialogue_line_ids=[],
            shot_size="medium_close_up",
            camera_level="slightly_high",
            camera_movement=CameraMovementInstruction.from_registry("slow_push_in", duration_frames=96),
            lens=LensSpec(focus_target="HANNAH"),
            camera_continuity=cont,
            audio=ShotAudioSpec(audio_mode="reaction_silent"),
            generation_policy=GenerationPolicySpec(),
        )
        if meta is not None:
            setattr(spec, "metadata", meta)
        return spec

    planned_arc = [
        _mk_costume_shot("SC03_SH001", "CLEAN"),
        _mk_costume_shot("SC03_SH002", "WINE_STAINED"),
        _mk_costume_shot("SC03_SH003", "WINE_STAINED"),
        _mk_costume_shot("SC03_SH004", "COAT_DRAPED"),
    ]

    # Without allowed transitions -> flagged as COSTUME_CONTINUITY_DRIFT
    rep_unmarked = engine.validate_plan(planned_arc)
    assert rep_unmarked.status == "FAIL"
    assert any(i.code == "COSTUME_CONTINUITY_DRIFT" for i in rep_unmarked.issues)

    # 1) With set[tuple[str, str]] -> PASS
    allowed_pairs = {("CLEAN", "WINE_STAINED"), ("WINE_STAINED", "COAT_DRAPED")}
    rep_pairs_ok = engine.validate_plan(planned_arc, allowed_costume_transitions=allowed_pairs)
    assert rep_pairs_ok.status == "PASS", [i.to_dict() for i in rep_pairs_ok.issues]

    # 2) With dict[str, set[str]] -> PASS, including rich wardrobe prose strings!
    prose_arc = [
        _mk_costume_shot("SC03_SH001", "clean white tailored server shirt"),
        _mk_costume_shot("SC03_SH002", "wine-stained white tailored server shirt"),
        _mk_costume_shot("SC03_SH003", "wine-stained shirt with charcoal coat draped over shoulders"),
    ]
    allowed_dict = {"CLEAN": {"WINE_STAINED"}, "WINE_STAINED": {"COAT_DRAPED"}}
    rep_dict_ok = engine.validate_plan(prose_arc, allowed_costume_transitions=allowed_dict)
    assert rep_dict_ok.status == "PASS", [i.to_dict() for i in rep_dict_ok.issues]

    # 3) Unscripted jump (COAT_DRAPED -> CLEAN rollback or CLEAN -> BALLGOWN) MUST STILL FAIL!
    illegal_rollback = planned_arc + [_mk_costume_shot("SC03_SH005", "CLEAN")]
    rep_rollback = engine.validate_plan(illegal_rollback, allowed_costume_transitions=allowed_dict)
    assert rep_rollback.status == "FAIL"
    assert [i.shot_id for i in rep_rollback.issues if i.code == "COSTUME_CONTINUITY_DRIFT"] == ["SC03_SH005"]

    unscripted_outfit = [
        _mk_costume_shot("SC03_SH001", "CLEAN"),
        _mk_costume_shot("SC03_SH002", "SEQUIN_BALLGOWN"),
    ]
    rep_unscripted = engine.validate_plan(unscripted_outfit, allowed_costume_transitions=allowed_pairs)
    assert rep_unscripted.status == "FAIL"
    assert any(i.code == "COSTUME_CONTINUITY_DRIFT" for i in rep_unscripted.issues)

    # 4) Shot-level metadata & camera_continuity scripted_costume_transition markers also validate cleanly
    marker_arc = [
        _mk_costume_shot("SC03_SH001", "CLEAN"),
        _mk_costume_shot("SC03_SH002", "WINE_STAINED", meta={"scripted_costume_transition": "CLEAN -> WINE_STAINED"}),
        _mk_costume_shot("SC03_SH003", "COAT_DRAPED", cont_marker=True),
    ]
    assert engine.validate_plan(marker_arc).status == "PASS"
