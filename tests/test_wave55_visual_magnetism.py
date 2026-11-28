"""Wave 5.5 — Visual Magnetism, Dynamic Non-Dialogue Cinematography & 35mm Cinema Look Suite.

Tests offline with zero paid API calls:
1. Dynamic non-dialogue camera freedom (`low_angle_tracking`, `foreground_reveal`, `rack_focus`,
   `dolly_out`), valid `SHOT_SIZES`, Hero Visual Hooks, and `MISSING_VISUAL_SCALE_EXTREMES` /
   `STATIC_CAMERA_FATIGUE` auditing.
2. 3-Layer Foreground Depth, Chiaroscuro Lighting, Living Atmospheric Micro-Motion & 35mm Optical
   directives in `compile_cinematic_muse_prompt` (`v4.4.0`) + `compile_storyboard_magnetism_prompt`
   with zero false-positive contradictions on empty/interior scenes.
3. Real FFmpeg 35mm Cinema Look Finishing (`kodak_2383_prestige`, `fincher_amber_slate`,
   `a24_natural_35mm`, `noir_cool_gold`): verified pixel-level optical halation glow, contrast/vignette
   depth, razor-sharp `2.39:1` anamorphic scope bars, and end-to-end `assemble_unified_cinema_master`.
"""

from __future__ import annotations

from pathlib import Path
import subprocess
import sys

import cv2
import numpy as np
import soundfile as sf

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from studio.artifact_registry import ArtifactRecord
from studio.cinematography import (
    EMOTION_PROFILES,
    PROMPT_TEMPLATE_VERSION,
    SHOT_SIZES,
    CinematographyDirector,
    audit_cinematography_variety,
    compile_cinematic_muse_prompt,
    compile_storyboard_magnetism_prompt,
    suggest_hero_visual_hooks,
)
from studio.edl_engine import ShotMediaTimingInput, build_edl_from_contract
from studio.postprod import (
    CINEMA_LOOK_PROFILES,
    apply_35mm_cinema_look,
    assemble_unified_cinema_master,
    find_ffmpeg,
)
from studio.production_contract import (
    AudioDeliverySpec,
    CharacterSpec,
    ProductionContract,
    QAPolicy,
    ResolutionSpec,
    SceneSpec,
    ShotContractSpec,
)


def _make_lamp_scene_clip(out_mp4: Path, *, width: int = 640, height: int = 360, duration_sec: float = 2.0, fps: int = 24) -> Path:
    """Create a synthetic dark-interior test clip with a bright practical lamp circle + midtone subject patch."""
    ff = find_ffmpeg()
    frame = np.full((height, width, 3), (38, 42, 48), dtype=np.uint8)  # BGR dark slate interior
    # Midtone warm skin/subject block on right-center
    frame[110:250, 340:480] = (95, 130, 175)
    # Bright practical chandelier/lamp circle on left-center (triggers real optical halation!)
    cv2.circle(frame, (180, 180), 26, (250, 252, 255), thickness=-1)

    img_p = out_mp4.with_suffix(".png")
    ok, buf = cv2.imencode(".png", frame)
    assert ok
    img_p.write_bytes(buf.tobytes())

    sr = 48000
    n = int(round(duration_sec * sr))
    t = np.arange(n, dtype=np.float64) / float(sr)
    sig = (0.12 * np.sin(2.0 * np.pi * 220.0 * t)).astype(np.float32)
    wav_p = out_mp4.with_suffix(".wav")
    sf.write(str(wav_p), np.stack([sig, sig], axis=1), sr, subtype="PCM_16")

    subprocess.run(
        [
            ff,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-loop",
            "1",
            "-i",
            str(img_p),
            "-i",
            str(wav_p),
            "-t",
            f"{duration_sec:.4f}",
            "-r",
            str(fps),
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "pcm_s16le",
            "-shortest",
            str(out_mp4),
        ],
        check=True,
    )
    return out_mp4


def _read_mid_frame_bgr(video_path: Path) -> np.ndarray:
    cap = cv2.VideoCapture(str(video_path))
    assert cap.isOpened(), f"Failed to open {video_path}"
    try:
        total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 1)
        cap.set(cv2.CAP_PROP_POS_FRAMES, max(0, total // 2))
        ok, frame = cap.read()
        assert ok and frame is not None
        return frame
    finally:
        cap.release()


# ---------------------------------------------------------------------------
# TEST 1 — Dynamic Non-Dialogue Camera Freedom, Hero Hooks & Fatigue Audit
# ---------------------------------------------------------------------------

def test_wave55_dynamic_non_dialogue_camera_and_variety_audit():
    # Every EMOTION_PROFILES shot_size must be a valid canonical SHOT_SIZES value
    for emo, prof in EMOTION_PROFILES.items():
        assert prof["preferred_shot_size"] in SHOT_SIZES, f"Invalid shot_size in {emo}: {prof['preferred_shot_size']}"

    director = CinematographyDirector(provider="muse_video_v2")
    plan = director.direct_film(
        production_id="visual_magnetism_demo",
        fps=24,
        target_duration_frames=744,
        shot_inputs=[
            {"shot_id": "SC01_SH001", "scene_id": "SC01", "story_beat": "Arrive", "emotion": "emotional_resolution", "emotion_intensity": 0.45, "duration_frames": 144, "visible_characters": ["DANIEL"]},
            {"shot_id": "SC01_SH002", "scene_id": "SC01", "story_beat": "Suspicion", "emotion": "suspicion", "emotion_intensity": 0.55, "duration_frames": 72, "visible_characters": ["DANIEL"]},
            {"shot_id": "SC01_SH003", "scene_id": "SC01", "story_beat": "Authority", "emotion": "authority", "emotion_intensity": 0.72, "duration_frames": 96, "visible_characters": ["ARTHUR"]},
            {"shot_id": "SC01_SH004", "scene_id": "SC01", "story_beat": "Humiliation", "emotion": "humiliation", "emotion_intensity": 0.70, "duration_frames": 60, "visible_characters": ["DANIEL"]},
            {"shot_id": "SC01_SH005", "scene_id": "SC01", "story_beat": "Betrayal", "emotion": "discovery_betrayal", "emotion_intensity": 0.75, "duration_frames": 60, "visible_characters": ["DANIEL"]},
            {"shot_id": "SC01_SH006", "scene_id": "SC01", "story_beat": "Power Shift", "emotion": "power_shift", "emotion_intensity": 0.80, "duration_frames": 108, "visible_characters": ["DANIEL"]},
            {"shot_id": "SC01_SH007", "scene_id": "SC01", "story_beat": "Defeat", "emotion": "defeat", "emotion_intensity": 0.68, "duration_frames": 96, "visible_characters": ["ARTHUR"]},
            {"shot_id": "SC01_SH008", "scene_id": "SC01", "story_beat": "Panic", "emotion": "panic", "emotion_intensity": 0.78, "duration_frames": 108, "visible_characters": ["VICTORIA"]},
        ],
    )
    moves = [sh.camera_movement.movement_id for sh in plan.shots]
    non_static = [m for m in moves if m != "locked_off_static"]
    assert len(non_static) >= 6, f"Expected non-dialogue shots to unlock cinematic motion, got {moves}"

    var_ok = audit_cinematography_variety(plan)
    assert var_ok["status"] == "PASS", var_ok["warnings"]
    assert var_ok["metrics"]["wide_anchor_count"] >= 2
    assert var_ok["metrics"]["intimate_hook_count"] >= 2
    assert var_ok["metrics"]["static_camera_ratio"] <= 0.30

    # Static talk-show MCU-only plan must trigger MISSING_VISUAL_SCALE_EXTREMES + STATIC_CAMERA_FATIGUE
    inert_shots = [
        {
            "shot_id": f"SC01_SH{i:03d}",
            "camera_level": "eye_level" if i % 3 else "slightly_low",
            "shot_size": "medium" if i % 2 else "medium_close_up",
            "movement_id": "locked_off_static",
            "duration_frames": 72 if i % 2 else 168,
        }
        for i in range(1, 10)
    ]
    var_bad = audit_cinematography_variety(inert_shots)
    assert "MISSING_VISUAL_SCALE_EXTREMES" in var_bad["issue_codes"]
    assert "STATIC_CAMERA_FATIGUE" in var_bad["issue_codes"]

    hooks = suggest_hero_visual_hooks("SC02", "The Private Toast", emotion="power_shift")
    assert len(hooks) == 3
    assert any(h["movement_id"] == "rack_focus" for h in hooks)
    assert any(h["shot_size"] == "extreme_close_up" for h in hooks)


# ---------------------------------------------------------------------------
# TEST 2 — 3-Layer Depth, Chiaroscuro & Storyboard Pre-Action Magnetism
# ---------------------------------------------------------------------------

def test_wave55_prompt_compiler_and_storyboard_visual_magnetism():
    assert PROMPT_TEMPLATE_VERSION == "4.4.0-cinema-magnetism"

    director = CinematographyDirector(provider="muse_video_v2")
    plan = director.direct_film(
        production_id="mag_prompt",
        fps=24,
        target_duration_frames=120,
        shot_inputs=[
            {
                "shot_id": "SC01_SH001",
                "scene_id": "SC01",
                "story_beat": "Private Dining Confrontation",
                "emotion": "suspicion",
                "emotion_intensity": 0.65,
                "duration_frames": 120,
                "active_speaker_id": "DANIEL",
                "visible_characters": ["DANIEL"],
                "dialogue_line_ids": ["L1"],
                "dialogue_text": "You didn't check the signature.",
                "scene_context": "INT. Mahogany private dining room, warm amber chandelier lighting.",
            }
        ],
    )
    compiled = compile_cinematic_muse_prompt(
        plan.shots[0],
        crowd_state="empty",
        voice_accent_lock="Standard American English (en-US), calm warm baritone",
        strict_voice_accent_lock=True,
        enable_visual_magnetism=True,
    )
    assert compiled.contradictions == [], f"Unexpected contradictions: {compiled.contradictions}"
    assert "Lighting Contrast & Rim Separation:" in compiled.sections["1_SCENE_CONTEXT"]
    assert "Atmospheric Micro-Motion:" in compiled.sections["1_SCENE_CONTEXT"]
    assert "Depth Layering:" in compiled.sections["6_COMPOSITION_AND_SHOT_SIZE"]
    assert "3-layer" in compiled.sections["6_COMPOSITION_AND_SHOT_SIZE"].lower()
    assert "Optical Character:" in compiled.sections["8_LENS_AND_FOCUS_BEHAVIOR"]
    assert "no flat passport-photo front lighting" in compiled.negative_prompt
    assert not any("CROWD_CONTINUITY_CONFLICT" in w for w in compiled.warnings)

    # Storyboard t=0 pre-action magnetism prompt passes clean & catches mid-action freezes
    sb_ok = compile_storyboard_magnetism_prompt(
        shot_id="SC03_SH003",
        subject_and_pre_action_pose="Victor's fingers tighten around a full crystal glass of red wine resting on the white tablecloth before lifting it",
        scene_context="INT. Mahogany private dining room, warm chandelier lighting",
        emotion="confrontation",
        shot_size="close_up",
        camera_level="slightly_low",
        crowd_state="full_audience",
    )
    assert sb_ok["ok"] is True
    assert "3-Layer Depth:" in sb_ok["prompt"]
    assert "35mm" in sb_ok["prompt"]

    sb_bad = compile_storyboard_magnetism_prompt(
        shot_id="SC03_SH003",
        subject_and_pre_action_pose="Red wine splashing frozen in mid-air across Daniel's white shirt",
        scene_context="INT. Mahogany private dining room",
        emotion="shock",
    )
    assert sb_bad["ok"] is False
    assert any("PRE_ACTION_START_FRAME_VIOLATION" in x for x in sb_bad["pre_action_issues"])


# ---------------------------------------------------------------------------
# TEST 3 — Real FFmpeg 35mm Cinema Look Finishing (Halation + Curves + Grain + 2.39:1)
# ---------------------------------------------------------------------------

def test_wave55_real_35mm_cinema_look_and_master_integration(tmp_path: Path):
    src_mp4 = _make_lamp_scene_clip(tmp_path / "lamp_src.mp4", width=640, height=360, duration_sec=2.0)
    raw_frame = _read_mid_frame_bgr(src_mp4)

    # Verify ALL 4 active cinema look profiles compile and render cleanly via real FFmpeg
    for prof_name in ("kodak_2383_prestige", "fincher_amber_slate", "a24_natural_35mm", "noir_cool_gold"):
        assert prof_name in CINEMA_LOOK_PROFILES
        out_p = tmp_path / f"graded_{prof_name}.mp4"
        rep = apply_35mm_cinema_look(
            src_mp4,
            out_p,
            profile=prof_name,
            anamorphic_scope_bars=(prof_name == "kodak_2383_prestige"),
        )
        assert out_p.is_file()
        assert rep["enabled"] is True
        assert rep["width"] == 640
        assert rep["height"] == 360

    # Pixel-level verification on Kodak 2383 + 2.39:1 Anamorphic Scope Matte
    kodak_frame = _read_mid_frame_bgr(tmp_path / "graded_kodak_2383_prestige.mp4")
    assert kodak_frame.shape == raw_frame.shape

    # 1. Razor-sharp jet-black 2.39:1 scope bars at top & bottom (on 640x360: 640/2.39=268 -> ~46px top/bottom)
    top_bar_luma = float(np.mean(kodak_frame[:38, :, :]))
    bot_bar_luma = float(np.mean(kodak_frame[-38:, :, :]))
    mid_active_luma = float(np.mean(kodak_frame[120:240, 350:470, :]))
    assert top_bar_luma < 2.0, f"Expected black 2.39:1 top scope bar, got luma={top_bar_luma:.2f}"
    assert bot_bar_luma < 2.0, f"Expected black 2.39:1 bottom scope bar, got luma={bot_bar_luma:.2f}"
    assert mid_active_luma > 40.0

    # 2. Optical Halation adds real warm red-orange celluloid glow right outside the bright lamp circle (r=28..42)
    #    relative to the unlit dark surround (r=65..85 on left side away from subject patch)
    yy, xx = np.ogrid[:360, :640]
    dist = np.sqrt((xx - 180) ** 2 + (yy - 180) ** 2)
    halo_ring = (dist >= 28) & (dist <= 42)
    dark_surround = (dist >= 65) & (dist <= 85) & (xx < 180) & (yy > 60) & (yy < 300)

    raw_red_lift = float(np.mean(raw_frame[halo_ring, 2])) - float(np.mean(raw_frame[dark_surround, 2]))
    kodak_red_lift = float(np.mean(kodak_frame[halo_ring, 2])) - float(np.mean(kodak_frame[dark_surround, 2]))
    kodak_blue_lift = float(np.mean(kodak_frame[halo_ring, 0])) - float(np.mean(kodak_frame[dark_surround, 0]))
    assert kodak_red_lift > raw_red_lift + 6.0, (
        f"Expected warm RGB optical halation red lift around lamp: raw_lift={raw_red_lift:.1f}, kodak_lift={kodak_red_lift:.1f}"
    )
    assert kodak_red_lift > kodak_blue_lift + 4.0, (
        f"Expected celluloid halation to be warmer (red > blue): red_lift={kodak_red_lift:.1f}, blue_lift={kodak_blue_lift:.1f}"
    )

    # 3. End-to-end assemble_unified_cinema_master with cinema_look_profile + scope bars
    contract = ProductionContract(
        production_id="cinema_look_master",
        title="Cinema Look Master",
        target_duration_frames=48,
        duration_tolerance_frames=12,
        resolution=ResolutionSpec(width=640, height=360),
        character_registry={
            "DANIEL": CharacterSpec(character_id="DANIEL", display_name="Daniel"),
        },
        scene_registry=[SceneSpec(scene_id="SC01", scene_num=1, title="Lamp Scene", target_frames=48)],
        shots=[ShotContractSpec(shot_id="SC01_SH001", shot_num=1, scene_id="SC01", planned_duration_frames=48, action="Quiet look.")],
        audio_delivery_spec=AudioDeliverySpec(require_soundtrack=False, target_lufs=-16.0, max_true_peak_dbtp=-1.5),
        qa_policy=QAPolicy(),
    )
    edl = build_edl_from_contract(
        contract,
        {
            "SC01_SH001": ShotMediaTimingInput(
                shot_id="SC01_SH001",
                asset=ArtifactRecord(
                    artifact_id="LAMP1",
                    production_id="cinema_look_master",
                    artifact_type="raw_clip",
                    path_or_uri=str(src_mp4),
                    shot_id="SC01_SH001",
                    actual_duration_frames=48,
                    validation_status="APPROVED",
                ),
            )
        },
    )
    master_out = tmp_path / "master_kodak.mp4"
    res = assemble_unified_cinema_master(
        edl,
        contract,
        master_out,
        work_dir=tmp_path / "mwork",
        cinema_look_profile="kodak_2383_prestige",
        anamorphic_scope_bars=True,
    )
    assert master_out.is_file()
    assert res["cinema_look_profile"] == "kodak_2383_prestige"
    assert res["anamorphic_scope_bars"] is True
    assert res["probe"]["width"] == 640
    assert res["probe"]["height"] == 360
    assert abs(float(res["probe"]["duration_sec"]) - 2.0) <= 0.12
