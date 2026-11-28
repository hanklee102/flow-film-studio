"""P3 Verification Suite — Director Brain 4-Style Differentiation, 7-Category Context Routing & A–Z Pipeline Wiring.

100% offline with zero paid API calls / zero video credits spent.
"""

from __future__ import annotations

import json
from pathlib import Path
import re

import pytest
from starlette.testclient import TestClient

from studio import config as cfg
from studio import film_service as film_svc_mod
from studio import series_service as series_svc_mod
from studio.cinematography import (
    CAMERA_MOVEMENT_REGISTRY,
    CINEMATOGRAPHY_STYLE_PROFILES,
    EXECUTION_DOMAINS,
    CinematographyDirector,
    get_movement,
)
from studio.db import DB
from studio.dramaturgy import (
    build_flow_frame_prompt,
    build_flow_veo_clip_prompt,
    suggest_shot_camera_specs,
)
from studio.events import EventHub
from studio.film_service import FilmStudioService
from studio.google_flow import GoogleFlowController
from studio.series_service import SeriesStudioService
from studio.server import create_app


def _build_isolated_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[TestClient, Path]:
    out_dir = tmp_path / "output"
    data_dir = tmp_path / "data"
    out_dir.mkdir(parents=True, exist_ok=True)
    data_dir.mkdir(parents=True, exist_ok=True)

    monkeypatch.setattr(cfg, "OUTPUT_DIR", out_dir)
    monkeypatch.setattr(cfg, "DATA_DIR", data_dir)
    monkeypatch.setattr(film_svc_mod, "OUTPUT_DIR", out_dir)
    monkeypatch.setattr(series_svc_mod, "OUTPUT_DIR", out_dir)

    db = DB(data_dir / "p3_e2e.db")
    db.set_settings({"mode": "mock", "default_accent": "nam", "drama_speed": 1.05})
    hub = EventHub()
    flow = GoogleFlowController(db=db, hub=hub)
    film_svc = FilmStudioService(db=db, flow=flow, hub=hub)
    series_svc = SeriesStudioService(db=db, flow=flow, film_service=film_svc, hub=hub)
    app = create_app(db=db, flow=flow, film_service=film_svc, series_service=series_svc)
    return TestClient(app), out_dir


# ---------------------------------------------------------------------------
# 1. All 4 Cinematography Style Profiles: Distinct Budgets & Movement Selection
# ---------------------------------------------------------------------------


def test_01_four_cinematography_style_profiles_distinct_identities_and_budgets() -> None:
    expected_styles = ("prestige_drama", "thriller_tension", "intimate_indie", "epic_cinematic")
    assert set(CINEMATOGRAPHY_STYLE_PROFILES.keys()) == set(expected_styles)

    # Verify exact distinct restraint budgets per style
    assert CINEMATOGRAPHY_STYLE_PROFILES["prestige_drama"]["budget"]["max_aggressive_per_scene"] == 1
    assert CINEMATOGRAPHY_STYLE_PROFILES["prestige_drama"]["budget"]["max_aggressive_per_film"] == 2
    assert CINEMATOGRAPHY_STYLE_PROFILES["prestige_drama"]["budget"]["max_moderate_ratio"] == 0.52

    assert CINEMATOGRAPHY_STYLE_PROFILES["thriller_tension"]["budget"]["max_aggressive_per_scene"] == 2
    assert CINEMATOGRAPHY_STYLE_PROFILES["thriller_tension"]["budget"]["max_aggressive_per_film"] == 3
    assert CINEMATOGRAPHY_STYLE_PROFILES["thriller_tension"]["budget"]["min_shots_between_aggressive"] == 3
    assert CINEMATOGRAPHY_STYLE_PROFILES["thriller_tension"]["budget"]["max_moderate_ratio"] == 0.65

    assert CINEMATOGRAPHY_STYLE_PROFILES["intimate_indie"]["budget"]["max_aggressive_per_scene"] == 1
    assert CINEMATOGRAPHY_STYLE_PROFILES["intimate_indie"]["budget"]["max_aggressive_per_film"] == 1
    assert CINEMATOGRAPHY_STYLE_PROFILES["intimate_indie"]["budget"]["max_moderate_ratio"] == 0.45

    assert CINEMATOGRAPHY_STYLE_PROFILES["epic_cinematic"]["budget"]["max_aggressive_per_scene"] == 2
    assert CINEMATOGRAPHY_STYLE_PROFILES["epic_cinematic"]["budget"]["max_aggressive_per_film"] == 4
    assert CINEMATOGRAPHY_STYLE_PROFILES["epic_cinematic"]["budget"]["min_shots_between_aggressive"] == 3
    assert CINEMATOGRAPHY_STYLE_PROFILES["epic_cinematic"]["budget"]["max_moderate_ratio"] == 0.72

    # Every favored movement in every style profile must be a valid canonical registry ID
    for style_key, prof in CINEMATOGRAPHY_STYLE_PROFILES.items():
        for mid in prof["favored_movements"]:
            assert mid in CAMERA_MOVEMENT_REGISTRY, f"{style_key} favored invalid movement '{mid}'"

    # Shared multi-scene screenplay (silent dramatic + dialogue + power + vulnerable + resolution)
    shared_screenplay = [
        {
            "shot_id": "SC01_SH001",
            "scene_id": "SC01",
            "story_beat": "Arrival in Grand Hall",
            "emotion": "suspicion",
            "emotion_intensity": 0.62,
            "duration_frames": 120,
            "active_speaker_id": None,
            "visible_characters": ["ETHAN"],
            "scene_context": "INT. Dim stone hall with tall columns.",
            "acting_direction": "Ethan pauses and studies the empty chamber.",
        },
        {
            "shot_id": "SC01_SH002",
            "scene_id": "SC01",
            "story_beat": "Quiet Exchange",
            "emotion": "confrontation",
            "emotion_intensity": 0.68,
            "duration_frames": 120,
            "active_speaker_id": "ETHAN",
            "visible_characters": ["ETHAN"],
            "dialogue_text": "You hid the ledger before anyone arrived.",
            "scene_context": "INT. Dim stone hall.",
            "acting_direction": "Ethan holds steady gaze.",
        },
        {
            "shot_id": "SC02_SH003",
            "scene_id": "SC02",
            "story_beat": "Power Shift",
            "emotion": "power_shift",
            "emotion_intensity": 0.76,
            "duration_frames": 120,
            "active_speaker_id": None,
            "visible_characters": ["VICTORIA"],
            "scene_context": "INT. Private study with mahogany paneling.",
            "acting_direction": "Victoria steps forward with quiet command.",
        },
        {
            "shot_id": "SC02_SH004",
            "scene_id": "SC02",
            "story_beat": "Silent Vulnerability",
            "emotion": "emotional_vulnerability",
            "emotion_intensity": 0.65,
            "duration_frames": 120,
            "active_speaker_id": None,
            "visible_characters": ["HANNAH"],
            "scene_context": "INT. Softly lit conservatory.",
            "acting_direction": "Hannah exhales softly in silence.",
        },
        {
            "shot_id": "SC02_SH005",
            "scene_id": "SC02",
            "story_beat": "Rising Dread",
            "emotion": "panic",
            "emotion_intensity": 0.85,
            "duration_frames": 120,
            "active_speaker_id": None,
            "visible_characters": ["VICTOR"],
            "scene_context": "INT. Narrow shadowed foyer.",
            "acting_direction": "Victor realizes the trap has sprung.",
        },
        {
            "shot_id": "SC03_SH006",
            "scene_id": "SC03",
            "story_beat": "Final Words",
            "emotion": "emotional_resolution",
            "emotion_intensity": 0.58,
            "duration_frames": 120,
            "active_speaker_id": "HANNAH",
            "visible_characters": ["HANNAH"],
            "dialogue_text": "It is finally over.",
            "scene_context": "INT. Sunlit foyer.",
            "acting_direction": "Hannah offers a composed goodbye.",
        },
    ]

    plans_v2: dict[str, list[str]] = {}
    plans_def: dict[str, list[str]] = {}

    for style in expected_styles:
        dir_v2 = CinematographyDirector(provider="muse_video_v2", cinematography_style=style, allow_experimental=True)
        assert dir_v2.budget.max_aggressive_per_film == CINEMATOGRAPHY_STYLE_PROFILES[style]["budget"]["max_aggressive_per_film"]
        assert dir_v2.budget.max_moderate_ratio == CINEMATOGRAPHY_STYLE_PROFILES[style]["budget"]["max_moderate_ratio"]
        plan_v2 = dir_v2.direct_film(
            production_id=f"style_v2_{style}",
            fps=24,
            target_duration_frames=720,
            shot_inputs=shared_screenplay,
        )
        plans_v2[style] = [s.camera_movement.movement_id for s in plan_v2.shots]

        dir_def = CinematographyDirector(provider="muse_video_default", cinematography_style=style, allow_experimental=False)
        plan_def = dir_def.direct_film(
            production_id=f"style_def_{style}",
            fps=24,
            target_duration_frames=720,
            shot_inputs=shared_screenplay,
        )
        plans_def[style] = [s.camera_movement.movement_id for s in plan_def.shots]

        # Dialogue shots MUST always stay lip-sync-safe across all 4 styles
        for sh in list(plan_v2.shots) + list(plan_def.shots):
            if sh.active_speaker_id and sh.audio.dialogue_text.strip():
                assert get_movement(sh.camera_movement.movement_id).lipsync_risk in {"low", "medium"}

    # All 4 styles produce 4 genuinely distinct movement sequences on BOTH providers!
    assert len({tuple(seq) for seq in plans_v2.values()}) == 4, f"Expected 4 distinct sequences (v2): {plans_v2}"
    assert len({tuple(seq) for seq in plans_def.values()}) == 4, f"Expected 4 distinct sequences (default): {plans_def}"

    # Verify signature style DNA shows up on v2
    assert any(m in {"dutch_roll", "parallax_movement", "body_mounted_snorricam", "subtle_handheld"} for m in plans_v2["thriller_tension"])
    assert any(m in {"slow_floating_camera", "subtle_handheld", "micro_slider_left", "reveal_from_blur"} for m in plans_v2["intimate_indie"])
    assert any(m in {"crane_up", "jib_reveal", "low_angle_tracking", "arc_shot", "dolly_in", "drone_push_in"} for m in plans_v2["epic_cinematic"])


# ---------------------------------------------------------------------------
# 2. Expanded Auto-Director Scene-Context Routing (All 7 Categories A–G + Lip-Sync Lock)
# ---------------------------------------------------------------------------


def test_02_expanded_scene_context_routing_across_all_7_categories_and_lipsync_lock() -> None:
    scenarios: list[tuple[str, dict, set[str], str, bool]] = [
        # Vertical cues (Cat C & E)
        (
            "under_desk",
            {"story_beat": "Hidden hand beneath desk under the table", "emotion": "suspicion", "visible_characters": ["ETHAN"]},
            {"pedestal_down"},
            "muse_video_v2",
            False,
        ),
        (
            "towering_prestige",
            {"story_beat": "Looking up at towering skyscraper ceiling", "emotion": "authority", "visible_characters": ["ETHAN"]},
            {"tilt_up", "crane_up", "pedestal_up"},
            "muse_video_v2",
            False,
        ),
        (
            "towering_epic",
            {"story_beat": "Soaring cathedral high ceiling", "emotion": "authority", "visible_characters": ["ETHAN"], "_style": "epic_cinematic"},
            {"crane_up", "boom_up", "jib_reveal"},
            "muse_video_v2",
            False,
        ),
        (
            "overhead_topdown",
            {"story_beat": "Top-down bird's-eye overhead reveal of evidence table", "emotion": "discovery_betrayal", "visible_characters": []},
            {"overhead_descending"},
            "muse_video_v2",
            True,
        ),
        (
            "look_down_balcony",
            {"story_beat": "Looking down from balcony toward floor below", "emotion": "defeat", "visible_characters": ["ETHAN"]},
            {"tilt_down", "crane_down", "pedestal_down"},
            "muse_video_v2",
            False,
        ),
        (
            "rise_from_desk",
            {"story_beat": "Arthur rises from the desk in silence", "emotion": "power_shift", "visible_characters": ["ARTHUR"]},
            {"pedestal_up"},
            "muse_video_v2",
            False,
        ),
        # Lateral corridor / wall / table sweep (Cat A & F)
        (
            "lateral_left",
            {"story_beat": "Parallel lateral sweep left along the wall lineup", "emotion": "suspicion", "visible_characters": ["ETHAN"]},
            {"truck_left"},
            "muse_video_v2",
            False,
        ),
        (
            "lateral_right",
            {"story_beat": "Parallel lateral sweep right along the banquet table", "emotion": "suspicion", "visible_characters": ["ETHAN"]},
            {"truck_right"},
            "muse_video_v2",
            False,
        ),
        (
            "lateral_sideways",
            {"story_beat": "Parallel sweep along gallery shelves", "emotion": "suspicion", "visible_characters": ["ETHAN"]},
            {"tracking_sideways"},
            "muse_video_v2",
            False,
        ),
        (
            "corridor_follow",
            {"story_beat": "Walking down dim corridor hallway", "emotion": "rising_tension", "visible_characters": ["ETHAN"]},
            {"steadicam_follow", "tracking_follow"},
            "muse_video_v2",
            False,
        ),
        # Psychological unhinging / vertigo / panic (Cat B, D, F)
        (
            "psych_tilt",
            {"story_beat": "Disorientation as the tilted world spins", "emotion": "suspicion", "visible_characters": ["ETHAN"], "_style": "thriller_tension"},
            {"dutch_roll"},
            "muse_video_v2",
            True,
        ),
        (
            "psych_snorricam",
            {"story_beat": "Claustrophobic trapped paranoia running", "emotion": "panic", "emotion_intensity": 0.90, "visible_characters": ["ETHAN"], "_style": "thriller_tension"},
            {"body_mounted_snorricam"},
            "muse_video_v2",
            True,
        ),
        (
            "psych_vertigo",
            {"story_beat": "Sudden vertigo realization dread", "emotion": "shock", "emotion_intensity": 0.90, "visible_characters": ["ETHAN"], "_style": "thriller_tension"},
            {"dolly_zoom"},
            "muse_video_v2",
            True,
        ),
        # Exterior / fast city / travel / aerial (Cat A, E, F)
        (
            "hyperlapse_city",
            {"story_beat": "EXT. Fast city rushing traffic montage travel", "emotion": "rising_tension", "emotion_intensity": 0.88, "visible_characters": []},
            {"hyperlapse"},
            "muse_video_v2",
            True,
        ),
        (
            "vehicle_ext",
            {"story_beat": "EXT. Highway night sedan driving fast", "emotion": "rising_tension", "visible_characters": ["ETHAN"]},
            {"vehicle_tracking"},
            "google_veo_3_1",
            False,
        ),
        (
            "drone_flyover",
            {"story_beat": "EXT. Coastline estate fly-over at dawn", "emotion": "power_shift", "visible_characters": []},
            {"drone_fly_over"},
            "muse_video_v2",
            False,
        ),
        (
            "drone_pullback",
            {"story_beat": "EXT. Estate grounds farewell departure", "emotion": "emotional_resolution", "visible_characters": []},
            {"drone_pull_back"},
            "muse_video_v2",
            False,
        ),
        (
            "timelapse",
            {"story_beat": "EXT. Skyline sunset hours pass time-lapse", "emotion": "emotional_resolution", "visible_characters": []},
            {"locked_timelapse"},
            "muse_video_v2",
            False,
        ),
        # Macro / optical / threshold / POV / orbit / pan (Cat A, C, D, F)
        (
            "macro_right",
            {"story_beat": "Macro tabletop insert of brass signet ring", "emotion": "suspicion", "visible_characters": []},
            {"micro_slider_right"},
            "muse_video_v2",
            False,
        ),
        (
            "macro_left",
            {"story_beat": "Macro tabletop insert gliding left across folded letter", "emotion": "suspicion", "visible_characters": []},
            {"micro_slider_left"},
            "muse_video_v2",
            False,
        ),
        (
            "blur_reveal",
            {"story_beat": "Waking up from blur out of focus bokeh reveal", "emotion": "emotional_vulnerability", "visible_characters": ["HANNAH"]},
            {"reveal_from_blur"},
            "muse_video_v2",
            False,
        ),
        (
            "threshold_open",
            {"story_beat": "Gliding through the open doorway archway", "emotion": "suspicion", "visible_characters": ["ETHAN"]},
            {"through_opening_push"},
            "muse_video_v2",
            False,
        ),
        (
            "pov_walk",
            {"story_beat": "First-person POV through her eyes walking", "emotion": "suspicion", "visible_characters": []},
            {"pov_walking"},
            "google_veo_3_1",
            False,
        ),
        (
            "orbit_circle",
            {"story_beat": "Circling around the table face-off", "emotion": "confrontation", "visible_characters": ["ETHAN"]},
            {"arc_shot", "partial_orbit"},
            "muse_video_v2",
            False,
        ),
        (
            "pan_survey",
            {"story_beat": "Scans the room across silent guests", "emotion": "suspicion", "visible_characters": ["ETHAN"]},
            {"pan_reveal", "slow_pan"},
            "muse_video_v2",
            False,
        ),
        # Category G Transitions (ALL 6+ core scene-exit/entry transitions)
        (
            "trans_whip",
            {"story_beat": "Scene exit whip pan transition", "emotion": "confrontation", "emotion_intensity": 0.72, "transition_out": "whip_pan_transition", "visible_characters": ["ETHAN"]},
            {"whip_pan_transition"},
            "muse_video_default",
            False,
        ),
        (
            "trans_wipe",
            {"story_beat": "Pillar object wipe transition", "emotion": "suspicion", "transition_out": "object_wipe", "visible_characters": ["ETHAN"]},
            {"object_wipe"},
            "muse_video_default",
            False,
        ),
        (
            "trans_occlusion",
            {"story_beat": "Foreground occlusion transition", "emotion": "suspicion", "transition_out": "foreground_occlusion_transition", "visible_characters": ["ETHAN"]},
            {"foreground_occlusion_transition"},
            "muse_video_default",
            False,
        ),
        (
            "trans_match",
            {"story_beat": "Match movement transition", "emotion": "rising_tension", "transition_out": "match_movement_transition", "visible_characters": ["ETHAN"]},
            {"match_movement_transition"},
            "muse_video_default",
            False,
        ),
        (
            "trans_push",
            {"story_beat": "Push in to close up bridge", "emotion": "discovery_betrayal", "transition_out": "push_in_to_close_up", "visible_characters": ["ETHAN"]},
            {"push_in_to_close_up"},
            "muse_video_default",
            False,
        ),
        (
            "trans_pullback",
            {"story_beat": "Scene exit pull back reveal", "emotion": "emotional_resolution", "transition_out": "pull_back_reveal", "visible_characters": ["ETHAN"]},
            {"pull_back_reveal"},
            "muse_video_default",
            False,
        ),
    ]

    selected_moves: set[str] = set()
    selected_categories: set[str] = set()

    for idx, (label, kw, expected_set, prov, allow_exp) in enumerate(scenarios, start=1):
        params = dict(kw)
        style = str(params.pop("_style", "prestige_drama"))
        director = CinematographyDirector(provider=prov, cinematography_style=style, allow_experimental=allow_exp)
        sh = director.direct_shot(
            shot_id=f"SC01_CTX_{idx:02d}",
            scene_id="SC01",
            story_beat=params.get("story_beat", ""),
            emotion=params.get("emotion", "suspicion"),
            emotion_intensity=float(params.get("emotion_intensity", 0.65)),
            duration_frames=120,
            active_speaker_id=None,
            visible_characters=list(params.get("visible_characters", [])),
            transition_out=str(params.get("transition_out", "cut")),
        )
        mid = sh.camera_movement.movement_id
        assert mid in expected_set, f"Scenario '{label}' selected '{mid}', expected one of {expected_set}"
        selected_moves.add(mid)
        selected_categories.add(get_movement(mid).category)

    # All 7 canonical categories A–G actively routed by Auto-Director!
    assert len(selected_categories) == 7, f"Expected all 7 categories A–G, got {sorted(selected_categories)}"
    assert len(selected_moves) >= 28

    # Spoken dialogue safety lock: even with extreme context cues + whip transition, dialogue NEVER selects high/critical lip-sync risk!
    for style in CINEMATOGRAPHY_STYLE_PROFILES:
        d_safe = CinematographyDirector(provider="muse_video_v2", cinematography_style=style, allow_experimental=True)
        sh_danger_dlg = d_safe.direct_shot(
            shot_id="SC02_DLG_LOCK",
            scene_id="SC02",
            story_beat="EXT. Fast city vertigo hyperlapse whip pan transition",
            emotion="shock",
            emotion_intensity=0.95,
            duration_frames=120,
            active_speaker_id="ETHAN",
            visible_characters=["ETHAN"],
            dialogue_text="Stay back and listen to me right now.",
            transition_out="whip_pan_transition",
        )
        mv = get_movement(sh_danger_dlg.camera_movement.movement_id)
        assert mv.lipsync_risk in {"low", "medium"}, f"Style {style} picked unsafe dialogue move {mv.movement_id}"

    # Spoken dialogue opening/revelation beat unlocks reveal_from_blur & prop dialogue unlocks micro_slider_right cleanly!
    d_prestige = CinematographyDirector(provider="muse_video_default", cinematography_style="prestige_drama")
    sh_rev_dlg = d_prestige.direct_shot(
        shot_id="SC03_REV_DLG",
        scene_id="SC03",
        story_beat="Opening confession revelation",
        emotion="discovery_betrayal",
        emotion_intensity=0.70,
        duration_frames=120,
        active_speaker_id="HANNAH",
        visible_characters=["HANNAH"],
        dialogue_text="I knew about the contract from the beginning.",
    )
    assert sh_rev_dlg.camera_movement.movement_id == "reveal_from_blur"
    assert get_movement(sh_rev_dlg.camera_movement.movement_id).lipsync_risk == "low"

    sh_prop_dlg = d_prestige.direct_shot(
        shot_id="SC03_PROP_DLG",
        scene_id="SC03",
        story_beat="Dialogue over crystal wine glass",
        emotion="suspicion",
        emotion_intensity=0.62,
        duration_frames=120,
        active_speaker_id="VICTOR",
        visible_characters=["VICTOR"],
        dialogue_text="Take another look at that glass.",
        previous_end_framing="medium_close_up",
    )
    assert sh_prop_dlg.camera_movement.movement_id == "micro_slider_right"
    assert get_movement(sh_prop_dlg.camera_movement.movement_id).lipsync_risk == "low"


# ---------------------------------------------------------------------------
# 3. Dramaturgy Helpers: V4 Specs, Frame Affordance & 5-Slot Veo Clip Prompt
# ---------------------------------------------------------------------------


def test_03_dramaturgy_v4_camera_specs_frame_affordance_and_5slot_veo_prompt() -> None:
    # Backward-compatible positional call + new V4 fields
    legacy_spec = suggest_shot_camera_specs("insert", shot_index=1, total_shots=4)
    assert legacy_spec["shot_type"] == "extreme_close_up_insert"
    assert legacy_spec["lens"] == "100mm_macro"
    assert legacy_spec["movement_id"] in CAMERA_MOVEMENT_REGISTRY
    assert legacy_spec["geometric_affordance"].strip()

    # Context- & style-aware call
    epic_ext = suggest_shot_camera_specs(
        "establishing",
        shot_index=0,
        total_shots=4,
        emotion="power_shift",
        scene_context="EXT. Mountain estate skyline",
        has_dialogue=False,
        cinematography_style="epic_cinematic",
    )
    assert epic_ext["movement_id"] == "drone_push_in"
    assert epic_ext["camera_movement"] == "Drone Push-In"

    bible = {
        "visual_style": "Cinematic realistic 35mm film",
        "aspect_ratio": "16:9",
        "accent": "Nam",
        "characters": [
            {"id": "minh", "name": "Minh", "appearance": "28yo man", "wardrobe": "dark jacket", "voice_brief": "Southern Vietnamese, low warm"},
            {"id": "linh", "name": "Linh", "appearance": "25yo woman", "wardrobe": "ivory coat", "voice_brief": "Southern Vietnamese, bright crisp"},
        ],
        "locations": [{"id": "sanh", "name": "Sảnh Đá", "description": "grand sunlit stone hall with open archway"}],
    }
    scene = {"scene_num": 1, "location_id": "sanh", "location_description": "grand sunlit stone hall with open archway"}
    shot = {
        "shot_num": 1,
        "scene_num": 1,
        "beat_type": "dialogue",
        "framing": "medium close-up",
        "duration_sec": 6,
        "characters": ["Minh"],
        "sides": {"Minh": "left", "Linh": "right"},
        "movement_id": "micro_slider_right",
        "camera": "Micro-Slider Right",
        "action": "Minh sets the envelope calmly on the linen table.",
        "lines": [{"speaker": "Minh", "to": "Linh", "text": "Em nhìn kỹ dấu mộc này đi."}],
    }

    fp = build_flow_frame_prompt(shot, bible, scene)
    assert "Start-frame camera-fit geometry:" in fp
    assert get_movement("micro_slider_right").geometric_affordance.rstrip(".") in fp

    vp = build_flow_veo_clip_prompt(shot, bible, scene)
    assert "Micro-Slider Right" in vp
    assert "micro_slider_right" not in vp
    assert "->" not in vp
    for dom in EXECUTION_DOMAINS:
        assert f"[{dom}]" not in vp
    assert "Em nhìn kỹ dấu mộc này đi." in vp
    assert "Southern Vietnamese" in vp


# ---------------------------------------------------------------------------
# 4. Full A–Z Mock Film Pipeline Wires V4 Director, Plan Persistence & Prompts
# ---------------------------------------------------------------------------


def test_04_e2e_a_to_z_film_creation_wires_v4_director_plan_and_prompts(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, _out_dir = _build_isolated_client(tmp_path, monkeypatch)

    with client:
        r_create = client.post(
            "/api/films",
            json={
                "name": "Bí Mật Đêm Mưa",
                "idea": "Thám tử Minh đối chất với Linh trong phòng trưng bày cổ lúc nửa đêm để truy tìm chiếc đồng hồ.",
                "minutes": 0.5,
                "aspect_ratio": "16:9",
                "accent": "nam",
                "bgm_mood": "tense",
                "drama_speed": 1.05,
                "cold_open": True,
                "cinematography_style": "thriller_tension",
            },
        )
        assert r_create.status_code == 200
        fid = int(r_create.json()["id"])

        r_run = client.post(f"/api/films/{fid}/run", json={"step": "all", "wait": True})
        assert r_run.status_code == 200, r_run.text

        detail = client.get(f"/api/films/{fid}").json()
        assert detail["status"] == "completed"
        assert detail["has_video"] is True
        assert detail["has_srt"] is True

        fdir = Path(detail["output_dir"])
        plan_v4_path = fdir / "cinematography_plan_v4.json"
        plan_std_path = fdir / "cinematography_plan.json"
        assert plan_v4_path.is_file(), f"Missing persisted {plan_v4_path}"
        assert plan_std_path.is_file(), f"Missing persisted {plan_std_path}"

        plan_json = json.loads(plan_v4_path.read_text(encoding="utf-8"))
        assert plan_json["cinematography_style"] == "thriller_tension"
        assert len(plan_json["shots"]) == len(detail["shots"])

        # Summary attached to story_bible
        cine_sum = (detail.get("bible") or {}).get("cinematography_summary") or {}
        assert cine_sum.get("cinematography_style") == "thriller_tension"
        assert cine_sum.get("total_shots") == len(detail["shots"])
        assert len(cine_sum.get("distinct_movements") or []) >= 1
        assert (cine_sum.get("camera_fit_counts") or {}).get("FAIL", 0) == 0

        domain_tags = [f"[{d}]" for d in EXECUTION_DOMAINS]
        for sh in detail["shots"]:
            mid = sh.get("movement_id")
            assert mid in CAMERA_MOVEMENT_REGISTRY, f"Shot missing valid V4 movement_id: {sh}"
            assert sh.get("camera_5slot_clause", "").strip()
            assert sh.get("geometric_affordance", "").strip()
            assert sh.get("shot_size_v4", "").strip()
            assert sh.get("camera_level_v4", "").strip()
            assert sh.get("lipsync_risk") in {"low", "medium", "high", "critical"}
            assert sh.get("camera_fit_status") in {"PASS", "REVIEW_REQUIRED"}
            assert sh.get("emotional_rationale", "").strip()

            # Geometric affordance injected into opening frame prompt
            assert "Start-frame camera-fit geometry:" in sh["frame_prompt"]
            assert sh["geometric_affordance"].rstrip(".") in sh["frame_prompt"]

            # Clean 5-slot natural-language camera clause compiled into veo_prompt & clip_prompt
            for p_field in ("veo_prompt", "clip_prompt"):
                p_txt = sh[p_field]
                assert get_movement(mid).display_name in p_txt, f"Missing display name for {mid} in {p_field}: {p_txt}"
                if "_" in mid:
                    assert mid not in p_txt, f"Raw snake_case '{mid}' leaked into {p_field}"
                assert "->" not in p_txt
                for tag in domain_tags:
                    assert tag not in p_txt


# ---------------------------------------------------------------------------
# 5. auto_direct_cinematography_v4 & override_shot_cinematography_v4 Sync Back to DB Shots
# ---------------------------------------------------------------------------


def test_05_auto_direct_and_override_sync_back_to_db_shot_list_prompts(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, _out_dir = _build_isolated_client(tmp_path, monkeypatch)

    with client:
        r_create = client.post(
            "/api/films",
            json={
                "name": "Đồng Bộ Đạo Diễn V4",
                "idea": "Hai người bạn cũ gặp nhau trong thư viện gỗ để giải mã bức thư cổ.",
                "minutes": 0.5,
                "aspect_ratio": "16:9",
                "accent": "bac",
                "cinematography_style": "prestige_drama",
            },
        )
        assert r_create.status_code == 200
        fid = int(r_create.json()["id"])

        r_script = client.post(f"/api/films/{fid}/run", json={"step": "script", "wait": True})
        assert r_script.status_code == 200, r_script.text

        detail_before = client.get(f"/api/films/{fid}").json()
        shots_before = detail_before["shots"]
        assert len(shots_before) >= 3
        sh1_id = shots_before[0]["shot_id"]
        sh2_mid_before = shots_before[1]["movement_id"]

        # 1. Manual override on shot 1 -> locks camera to micro_slider_left & syncs DB shot_list prompts
        r_ov = client.put(
            f"/api/v4/films/{fid}/cinematography/shots/{sh1_id}",
            json={
                "movement_id": "micro_slider_left",
                "shot_size": "close_up",
                "camera_locked": True,
                "emotional_rationale": "Manual tactile slider reveal on locked opening shot.",
            },
        )
        assert r_ov.status_code == 200, r_ov.text
        ov_data = r_ov.json()
        assert ov_data["ok"] is True
        assert ov_data["synced_db_shot"] is not None
        assert ov_data["synced_db_shot"]["movement_id"] == "micro_slider_left"

        detail_after_ov = client.get(f"/api/films/{fid}").json()
        db_sh1 = detail_after_ov["shots"][0]
        db_sh2 = detail_after_ov["shots"][1]
        assert db_sh1["movement_id"] == "micro_slider_left"
        assert db_sh1["camera"] == "Micro-Slider Left"
        assert "Micro-Slider Left" in db_sh1["camera_5slot_clause"]
        assert get_movement("micro_slider_left").geometric_affordance.rstrip(".") in db_sh1["frame_prompt"]
        assert "Micro-Slider Left" in db_sh1["veo_prompt"]
        assert "Micro-Slider Left" in db_sh1["clip_prompt"]
        assert db_sh2["movement_id"] == sh2_mid_before

        # 2. Auto-direct with epic_cinematic + respect_locked=True -> preserves locked shot 1 & updates DB unlocked shots
        r_auto = client.post(
            f"/api/v4/films/{fid}/cinematography/auto-direct",
            json={
                "cinematography_style": "epic_cinematic",
                "provider": "muse_video_v2",
                "respect_locked": True,
            },
        )
        assert r_auto.status_code == 200, r_auto.text
        auto_data = r_auto.json()
        assert auto_data["ok"] is True
        assert auto_data["synced_shot_count"] == len(shots_before)
        assert auto_data["plan"]["cinematography_style"] == "epic_cinematic"

        detail_after_auto = client.get(f"/api/films/{fid}").json()
        assert detail_after_auto["shots"][0]["movement_id"] == "micro_slider_left"
        for sh, plan_sh in zip(detail_after_auto["shots"], auto_data["plan"]["shots"]):
            expected_mid = plan_sh["camera_movement"]["movement_id"]
            assert sh["movement_id"] == expected_mid
            assert get_movement(expected_mid).display_name in sh["veo_prompt"]
            assert get_movement(expected_mid).geometric_affordance.rstrip(".") in sh["frame_prompt"]
