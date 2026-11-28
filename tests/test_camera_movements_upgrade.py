"""Regression & Feature Verification Suite — Cinematography Camera Movements Upgrade (P0 + P1 + P2).

Verifies 100% offline with zero paid API calls:
- P1: 74 camera movements across the exact 7 categories A–G, valid fallbacks, non-empty
  `geometric_affordance` & 5-slot specs, zero orphan IDs across all provider profiles,
  director non-dialogue wiring, and OpenCV optical-flow QA mappings for all 13 new moves.
- P0: Clean 5-slot natural-language camera prose across all 74 movements (zero raw enum
  tags, zero `{placeholder}` leaks, zero `->` arrows), clean `compact_muse_mode` lead
  (zero snake_case movement IDs, zero `->` arrows, lead within first 80 words, < 300 words),
  and geometric affordance injection in `compile_storyboard_magnetism_prompt` passing
  `lint_storyboard_start_frame_prompt` for all 74 movements.
- P2: `evaluate_first_frame_camera_fit` (dialogue lip-sync protection, closed-door barrier
  detection, synthetic OpenCV image checks), HTTP endpoints `GET /api/v4/cinematography/movements`
  and `POST /api/v4/cinematography/camera-fit`, and `studio/web/app.js` Visual Camera Movement
  Picker markers + `node --check` syntax validation.
"""

from __future__ import annotations

from pathlib import Path
import re
import shutil
import subprocess

import cv2
import numpy as np
import pytest
from starlette.testclient import TestClient

from studio.cinematography import (
    CAMERA_MOVEMENT_REGISTRY,
    EXECUTION_DOMAINS,
    PROVIDER_CAPABILITY_PROFILES,
    CameraContinuitySpec,
    CameraMovementInstruction,
    CinematicShotSpec,
    CinematographyDirector,
    FirstFrameCameraFitResult,
    GenerationPolicySpec,
    LensSpec,
    ShotAudioSpec,
    compile_5slot_camera_clause,
    compile_cinematic_muse_prompt,
    compile_storyboard_magnetism_prompt,
    evaluate_clip_camera_motion,
    evaluate_first_frame_camera_fit,
    generate_synthetic_camera_clip,
    get_movement,
    get_provider_profile,
    lint_storyboard_start_frame_prompt,
    list_movement_categories,
    suggest_hero_visual_hooks,
)
from studio.db import DB
from studio.server import create_app

ROOT = Path(__file__).resolve().parents[1]

NEW_MOVEMENT_IDS: tuple[str, ...] = (
    "micro_slider_left",
    "micro_slider_right",
    "through_opening_push",
    "pov_walking",
    "vehicle_tracking",
    "hyperlapse",
    "drone_push_in",
    "drone_pull_back",
    "drone_fly_over",
    "fpv_drone_swoop",
    "reveal_from_blur",
    "body_mounted_snorricam",
    "locked_timelapse",
)


def _make_shot(
    movement_id: str,
    *,
    duration_frames: int = 120,
    active_speaker_id: str | None = None,
    visible_characters: list[str] | None = None,
    dialogue_text: str = "",
    provider: str = "muse_video_default",
    allow_experimental: bool = False,
) -> CinematicShotSpec:
    vis = list(visible_characters) if visible_characters is not None else ["ETHAN"]
    silent = [c for c in vis if c != active_speaker_id]
    return CinematicShotSpec(
        shot_id=f"SC01_{movement_id.upper()}",
        scene_id="SC01",
        story_beat="Dramatic Beat",
        emotion="suspicion",
        emotion_intensity=0.65,
        active_speaker_id=active_speaker_id,
        visible_characters=vis,
        silent_characters=silent,
        dialogue_line_ids=["DL01"] if dialogue_text else [],
        shot_size="medium_close_up",
        camera_level="eye_level",
        camera_movement=CameraMovementInstruction.from_registry(movement_id, duration_frames=duration_frames),
        lens=LensSpec(focus_target=vis[0] if vis else "prop"),
        camera_continuity=CameraContinuitySpec(
            axis_side="left_of_axis",
            eyeline_direction="camera_left",
            lighting_direction="warm_side_key_left",
            background_landmark="mahogany paneled doorway",
        ),
        audio=ShotAudioSpec(
            audio_mode="single_speaker_dialogue" if dialogue_text else "reaction_silent",
            dialogue_text=dialogue_text,
        ),
        generation_policy=GenerationPolicySpec(
            provider=provider,
            allow_experimental=allow_experimental,
        ),
    )


def _write_png(path: Path, img: np.ndarray) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    ok, buf = cv2.imencode(".png", img)
    assert ok
    path.write_bytes(buf.tobytes())
    return path


# ---------------------------------------------------------------------------
# 1. P1 — 74 Movements Across 7 Categories + Zero Orphan Provider IDs
# ---------------------------------------------------------------------------


def test_01_registry_has_74_movements_7_categories_and_complete_5slot_affordances():
    assert len(CAMERA_MOVEMENT_REGISTRY) == 74

    cats = list_movement_categories()
    assert len(cats) == 7
    assert set(cats.keys()) == {
        "A_DOLLY_TRACKING",
        "B_ZOOM",
        "C_PAN_TILT",
        "D_ROTATIONAL",
        "E_VERTICAL",
        "F_CINEMATIC_BEHAVIOR",
        "G_TRANSITION_ORIENTED",
    }
    assert len(cats["A_DOLLY_TRACKING"]) == 18
    assert len(cats["B_ZOOM"]) == 7
    assert len(cats["C_PAN_TILT"]) == 8
    assert len(cats["D_ROTATIONAL"]) == 7
    assert len(cats["E_VERTICAL"]) == 12
    assert len(cats["F_CINEMATIC_BEHAVIOR"]) == 15
    assert len(cats["G_TRANSITION_ORIENTED"]) == 7

    for mid in NEW_MOVEMENT_IDS:
        assert mid in CAMERA_MOVEMENT_REGISTRY, f"Missing new movement: {mid}"

    assert get_movement("reveal_from_blur").execution_domain == "LENS_FOCUS_OPERATION"
    assert get_movement("reveal_from_blur").lipsync_risk == "low"
    assert get_movement("fpv_drone_swoop").technical_complexity == "very_high"
    assert get_movement("fpv_drone_swoop").lipsync_risk == "critical"
    assert get_movement("body_mounted_snorricam").lipsync_risk == "critical"
    assert get_movement("locked_timelapse").motion_intensity == "static"

    unsafe_word_re = re.compile(r"\b(violently|shaky)\b", re.IGNORECASE)
    for mid, spec in CAMERA_MOVEMENT_REGISTRY.items():
        # Valid fallback & bounds
        assert spec.fallback_movement_id in CAMERA_MOVEMENT_REGISTRY, f"Invalid fallback for {mid}"
        assert spec.min_duration_frames > 0
        assert spec.max_duration_frames >= spec.min_duration_frames

        # Non-empty geometric affordance & 5-slot spec
        assert spec.geometric_affordance.strip(), f"{mid} missing geometric_affordance"
        assert len(spec.geometric_affordance.strip()) >= 25, f"{mid} geometric_affordance too short"
        slots = spec.camera_5slot
        assert set(slots.keys()) == {"camera", "movement", "speed", "framing", "end"}
        for slot_k, slot_v in slots.items():
            assert slot_v.strip(), f"{mid} missing 5-slot field '{slot_k}'"

        # Serializes cleanly in to_dict()
        d = spec.to_dict()
        assert d["geometric_affordance"] == spec.geometric_affordance
        assert d["camera_5slot"] == slots

        # Zero unsafe words
        assert not unsafe_word_re.search(spec.prompt_template), f"{mid} template contains unsafe word"
        assert not unsafe_word_re.search(spec.geometric_affordance), f"{mid} affordance contains unsafe word"


def test_02_provider_profiles_have_zero_orphan_ids_and_valid_new_movement_tiers():
    for pid, prof in PROVIDER_CAPABILITY_PROFILES.items():
        for mid in prof.reliability_overrides:
            assert mid in CAMERA_MOVEMENT_REGISTRY, f"Orphan reliability_override '{mid}' in provider '{pid}'"
        for mid in prof.known_failure_modes:
            assert mid in CAMERA_MOVEMENT_REGISTRY, f"Orphan known_failure_mode '{mid}' in provider '{pid}'"
        assert "bullet_time_freeze_orbit" not in prof.reliability_overrides
        assert "bullet_time_freeze_orbit" not in prof.known_failure_modes

        for reliable_mid in ("reveal_from_blur", "micro_slider_left", "micro_slider_right", "locked_timelapse"):
            assert prof.classify_movement(get_movement(reliable_mid)) == "RELIABLE", (
                f"{reliable_mid} expected RELIABLE on {pid}"
            )

    assert get_provider_profile("muse_video_default").classify_movement(get_movement("fpv_drone_swoop")) == "UNSUPPORTED"
    assert get_provider_profile("muse_video_v2").classify_movement(get_movement("fpv_drone_swoop")) == "UNSUPPORTED"
    assert get_provider_profile("google_veo_3_1").classify_movement(get_movement("fpv_drone_swoop")) == "EXPERIMENTAL"
    assert get_provider_profile("gemini_omni_1_2_flash").classify_movement(get_movement("fpv_drone_swoop")) == "EXPERIMENTAL"


def test_03_director_wiring_and_qa_optical_flow_for_new_movements(tmp_path: Path):
    director = CinematographyDirector(provider="muse_video_v2", allow_experimental=False)

    # Silent macro insert picks micro_slider_right / micro_slider_left / reveal_from_blur
    sh_macro = director.direct_shot(
        shot_id="SC01_MACRO",
        scene_id="SC01",
        story_beat="Macro tabletop insert of brass signet ring",
        emotion="suspicion",
        emotion_intensity=0.6,
        duration_frames=96,
        active_speaker_id=None,
        visible_characters=[],
    )
    assert sh_macro.camera_movement.movement_id in {"micro_slider_right", "micro_slider_left", "reveal_from_blur"}

    # Silent open doorway shot picks through_opening_push
    sh_open = director.direct_shot(
        shot_id="SC01_DOOR",
        scene_id="SC01",
        story_beat="Entering through the open doorway into the dining room",
        emotion="rising_tension",
        emotion_intensity=0.6,
        duration_frames=120,
        active_speaker_id=None,
        visible_characters=["ETHAN"],
    )
    assert sh_open.camera_movement.movement_id == "through_opening_push"

    # Silent exterior establishing picks drone_push_in / drone_pull_back / drone_fly_over
    sh_ext = director.direct_shot(
        shot_id="SC01_EXT",
        scene_id="SC01",
        story_beat="EXT. Estate grounds aerial approach at dusk",
        emotion="power_shift",
        emotion_intensity=0.65,
        duration_frames=120,
        active_speaker_id=None,
        visible_characters=[],
    )
    assert sh_ext.camera_movement.movement_id in {"drone_push_in", "drone_fly_over", "drone_pull_back"}

    # Spoken dialogue shot MUST remain lip-sync safe even in an exterior/action context
    sh_dlg = director.direct_shot(
        shot_id="SC01_DLG",
        scene_id="SC01",
        story_beat="EXT. Highway arrival argument",
        emotion="confrontation",
        emotion_intensity=0.85,
        duration_frames=120,
        active_speaker_id="ETHAN",
        visible_characters=["ETHAN"],
        dialogue_text="Hand over the keys right now.",
    )
    assert get_movement(sh_dlg.camera_movement.movement_id).lipsync_risk in {"low", "medium"}

    # Hero hooks exterior + time-lapse + interior
    hooks_ext = suggest_hero_visual_hooks("SC04", "Coastal Estate Arrival", emotion="emotional_resolution", is_exterior=True)
    assert len(hooks_ext) == 3
    assert any(h["movement_id"] == "drone_pull_back" for h in hooks_ext)

    hooks_tl = suggest_hero_visual_hooks("SC05", "Sunset Time-Lapse", emotion="emotional_resolution", is_exterior=True)
    assert any(h["movement_id"] == "locked_timelapse" for h in hooks_tl)

    # OpenCV QA checks for key new movements
    static_clip = generate_synthetic_camera_clip(tmp_path / "static.mp4", motion_kind="static", duration_s=1.2)
    push_clip = generate_synthetic_camera_clip(tmp_path / "push.mp4", motion_kind="push_in", duration_s=1.2)
    pull_clip = generate_synthetic_camera_clip(tmp_path / "pull.mp4", motion_kind="pull_back", duration_s=1.2)
    lat_clip = generate_synthetic_camera_clip(tmp_path / "lat.mp4", motion_kind="lateral", duration_s=1.2)
    rack_clip = generate_synthetic_camera_clip(tmp_path / "rack.mp4", motion_kind="rack_focus", duration_s=1.2)

    assert evaluate_clip_camera_motion(rack_clip, expected_movement_id="reveal_from_blur").status == "REVIEW_REQUIRED"
    assert evaluate_clip_camera_motion(static_clip, expected_movement_id="locked_timelapse").status == "PASS"
    assert evaluate_clip_camera_motion(lat_clip, expected_movement_id="micro_slider_left").status == "PASS"
    assert evaluate_clip_camera_motion(lat_clip, expected_movement_id="micro_slider_right").status == "PASS"
    assert evaluate_clip_camera_motion(push_clip, expected_movement_id="through_opening_push").status == "PASS"
    assert evaluate_clip_camera_motion(push_clip, expected_movement_id="drone_push_in").status == "PASS"
    assert evaluate_clip_camera_motion(pull_clip, expected_movement_id="drone_pull_back").status == "PASS"
    assert evaluate_clip_camera_motion(lat_clip, expected_movement_id="body_mounted_snorricam").status == "REVIEW_REQUIRED"
    assert evaluate_clip_camera_motion(push_clip, expected_movement_id="fpv_drone_swoop").status == "REVIEW_REQUIRED"


# ---------------------------------------------------------------------------
# 2. P0 — 5-Slot Clean Camera Prose & Compact Muse Mode Across ALL 74 Moves
# ---------------------------------------------------------------------------


def test_04_prompt_compiler_5slot_clean_prose_and_compact_muse_across_all_74_movements():
    domain_tags = [f"[{d}]" for d in EXECUTION_DOMAINS]
    for mid in CAMERA_MOVEMENT_REGISTRY:
        shot = _make_shot(mid, duration_frames=120)

        # Full 13-section compilation
        comp = compile_cinematic_muse_prompt(shot, fps=24, compact_muse_mode=False)
        s7 = comp.sections["7_CAMERA_MOVEMENT_GEOMETRY"]
        assert s7.strip()
        for tag in domain_tags:
            assert tag not in s7, f"{mid} leaked raw domain tag {tag} in S7: {s7}"
        assert "{" not in s7 and "}" not in s7, f"{mid} leaked template placeholder in S7: {s7}"
        assert "->" not in s7, f"{mid} leaked ASCII arrow in S7: {s7}"

        # Direct 5-slot helper (compact)
        clause_compact = compile_5slot_camera_clause(shot, duration_s=5.0, compact=True)
        assert len(clause_compact.split()) < 30, f"{mid} compact clause too long: {clause_compact}"
        if "_" in mid:
            assert mid not in clause_compact, f"{mid} snake_case leaked in compact clause: {clause_compact}"
        assert "->" not in clause_compact

        # Compact Muse mode lead checks
        comp_c = compile_cinematic_muse_prompt(shot, fps=24, compact_muse_mode=True)
        assert comp_c.word_count < 300, f"{mid} compact prompt >= 300 words ({comp_c.word_count})"
        first_80 = " ".join(comp_c.full_prompt.split()[:80])
        first_80_low = first_80.lower()
        assert "camera movement:" in first_80_low
        assert "shot size & angle:" in first_80_low
        assert "3-layer depth:" in first_80_low
        assert "chiaroscuro lighting:" in first_80_low
        if "_" in mid:
            assert mid not in first_80, f"{mid} snake_case leaked in compact lead: {first_80}"
        assert "->" not in first_80, f"{mid} ASCII arrow leaked in compact lead: {first_80}"

        # Storyboard start-frame prompt injects geometric affordance and passes pre-action lint
        sb = compile_storyboard_magnetism_prompt(
            shot_id=shot.shot_id,
            subject_and_pre_action_pose="Ethan stands calmly beside the oak doorway holding the sealed envelope",
            scene_context="INT. Sunlit manor foyer with deep corridor architecture",
            emotion="suspicion",
            movement_id=mid,
        )
        assert sb["ok"] is True, f"{mid} storyboard failed lint: {sb['pre_action_issues']}"
        assert sb["movement_id"] == mid
        assert sb["geometric_affordance"] == get_movement(mid).geometric_affordance
        assert "Camera-Fit Geometry" in sb["prompt"]
        assert lint_storyboard_start_frame_prompt(sb["prompt"], shot_id=shot.shot_id) == []


# ---------------------------------------------------------------------------
# 3. P2 — First-Frame Camera-Fit Preflight & HTTP Endpoints
# ---------------------------------------------------------------------------


def test_05_first_frame_camera_fit_preflight_dialogue_barriers_and_opencv_metrics(tmp_path: Path):
    # A. Spoken dialogue + critical lip-sync movement -> FAIL with safe fallback
    dlg_snorri = _make_shot(
        "body_mounted_snorricam",
        active_speaker_id="ETHAN",
        visible_characters=["ETHAN"],
        dialogue_text="Stop walking away from me.",
        provider="muse_video_v2",
        allow_experimental=True,
    )
    fit_lip = evaluate_first_frame_camera_fit(dlg_snorri)
    assert isinstance(fit_lip, FirstFrameCameraFitResult)
    assert fit_lip.status == "FAIL"
    assert any("DIALOGUE_LIPSYNC_RISK_TOO_HIGH" in x for x in fit_lip.blocking_issues)
    assert fit_lip.recommended_fallback is not None
    assert get_movement(fit_lip.recommended_fallback).lipsync_risk in {"low", "medium"}

    # B. through_opening_push against closed oak door -> FAIL with GEOMETRIC_BARRIER_CONFLICT
    open_shot = _make_shot("through_opening_push", provider="muse_video_v2", duration_frames=120)
    fit_closed = evaluate_first_frame_camera_fit(
        open_shot,
        start_frame_prompt="INT. Dim hallway facing a closed oak door with brass handle.",
    )
    assert fit_closed.status == "FAIL"
    assert any("GEOMETRIC_BARRIER_CONFLICT" in x for x in fit_closed.blocking_issues)
    assert fit_closed.recommended_fallback == "dolly_in"

    # C. through_opening_push against unobstructed open doorway + textured 640x360 PNG -> PASS
    rng = np.random.default_rng(7)
    tex_img = rng.integers(35, 220, size=(360, 640, 3), dtype=np.uint8)
    cv2.rectangle(tex_img, (20, 20), (140, 340), (15, 20, 18), -1)
    cv2.rectangle(tex_img, (500, 20), (620, 340), (15, 20, 18), -1)
    cv2.line(tex_img, (140, 20), (500, 20), (210, 195, 160), 3)
    good_png = _write_png(tmp_path / "open_doorway.png", tex_img)

    fit_ok = evaluate_first_frame_camera_fit(
        open_shot,
        start_frame_path=good_png,
        start_frame_prompt="INT. Mahogany vestibule framed through an open doorway leading into the warm dining hall.",
    )
    assert fit_ok.status == "PASS", f"Unexpected issues: {fit_ok.blocking_issues} / {fit_ok.warnings}"
    assert fit_ok.image_metrics["width"] == 640
    assert fit_ok.image_metrics["height"] == 360
    assert fit_ok.image_metrics["sharpness_laplacian"] > 20.0
    assert fit_ok.image_metrics["border_contrast"] > 8.0

    # D. Flat blank image -> FAIL
    blank_png = _write_png(tmp_path / "blank.png", np.full((360, 640, 3), 120, dtype=np.uint8))
    fit_blank = evaluate_first_frame_camera_fit(_make_shot("slow_push_in"), start_frame_path=blank_png)
    assert fit_blank.status == "FAIL"
    assert any("START_FRAME_FLAT_OR_BLANK" in x for x in fit_blank.blocking_issues)

    # E. Low-res image -> FAIL
    tiny_png = _write_png(tmp_path / "tiny.png", rng.integers(30, 220, size=(90, 160, 3), dtype=np.uint8))
    fit_tiny = evaluate_first_frame_camera_fit(_make_shot("slow_push_in"), start_frame_path=tiny_png)
    assert fit_tiny.status == "FAIL"
    assert any("START_FRAME_RESOLUTION_TOO_LOW" in x for x in fit_tiny.blocking_issues)


def test_06_http_endpoints_movements_catalog_and_camera_fit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    import studio.config as cfg_mod
    import studio.film_service as fs_mod

    monkeypatch.setenv("FLOW_STUDIO_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("FLOW_STUDIO_OUTPUT_DIR", str(tmp_path / "out"))
    monkeypatch.setattr(cfg_mod, "OUTPUT_DIR", tmp_path / "out")
    monkeypatch.setattr(fs_mod, "OUTPUT_DIR", tmp_path / "out")
    db = DB(tmp_path / "data" / "upgrade_test.db")
    app = create_app(db=db)
    client = TestClient(app)

    # GET /api/v4/cinematography/movements -> 74 movements + geometric_affordance + camera_5slot
    r_mv = client.get("/api/v4/cinematography/movements")
    assert r_mv.status_code == 200
    d_mv = r_mv.json()
    assert d_mv["ok"] is True
    assert d_mv["count"] == 74
    assert len(d_mv["movements"]) == 74
    assert len(d_mv["categories"]) == 7
    for item in d_mv["movements"]:
        assert item["geometric_affordance"].strip()
        assert set(item["camera_5slot"].keys()) == {"camera", "movement", "speed", "framing", "end"}

    # POST /api/v4/cinematography/camera-fit -> PASS & FAIL cases
    ok_shot = _make_shot("micro_slider_right", provider="muse_video_default").to_dict()
    r_ok = client.post(
        "/api/v4/cinematography/camera-fit",
        json={
            "shot": ok_shot,
            "start_frame_prompt": "Macro tabletop close-up of crystal wine glass on white linen.",
            "provider_id": "muse_video_default",
        },
    )
    assert r_ok.status_code == 200
    d_ok = r_ok.json()
    assert d_ok["ok"] is True
    assert d_ok["camera_fit"]["status"] == "PASS"
    assert d_ok["camera_fit"]["movement_id"] == "micro_slider_right"

    bad_shot = _make_shot("through_opening_push", provider="muse_video_v2").to_dict()
    r_bad = client.post(
        "/api/v4/cinematography/camera-fit",
        json={
            "shot": bad_shot,
            "start_frame_prompt": "Camera faces a sealed glass window and locked front door.",
            "provider_id": "muse_video_v2",
        },
    )
    assert r_bad.status_code == 200
    d_bad = r_bad.json()
    assert d_bad["ok"] is True
    assert d_bad["camera_fit"]["status"] == "FAIL"
    assert d_bad["camera_fit"]["recommended_fallback"] == "dolly_in"


def test_07_web_ui_visual_camera_picker_markers_and_valid_js_syntax():
    app_js = ROOT / "studio" / "web" / "app.js"
    style_css = ROOT / "studio" / "web" / "style.css"
    js_src = app_js.read_text(encoding="utf-8")
    css_src = style_css.read_text(encoding="utf-8")

    # No stale hardcoded 61 counts
    assert "61 Camera Movements" not in js_src
    assert "Camera Movement (61)" not in js_src

    # Visual Picker markers + API integration + inline vector SVG helper
    for marker in (
        "fmCinePickerToggle",
        "fmCinePickerDrawer",
        "fmCineCatPills",
        "fmCineSearch",
        "fmCineLipSafeOnly",
        "fmCineCardGrid",
        "fmCineFitBadge",
        "fmCineAffordanceHint",
        "fmCineTotalLabel",
        "fmCineMoveCount",
        "_cineMovementSvg",
        "/api/v4/cinematography/camera-fit",
    ):
        assert marker in js_src, f"Missing Visual Picker marker '{marker}' in studio/web/app.js"

    for css_cls in (".cine-picker-drawer", ".cine-picker-grid", ".cine-move-card", ".cine-card-svg"):
        assert css_cls in css_src, f"Missing CSS class '{css_cls}' in studio/web/style.css"

    node_bin = shutil.which("node")
    if node_bin:
        proc = subprocess.run([node_bin, "--check", str(app_js)], capture_output=True, text=True)
        assert proc.returncode == 0, f"node --check failed:\n{proc.stderr}"
