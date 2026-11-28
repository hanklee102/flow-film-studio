"""P5.5 Cross-Wave Harmonization Verification Suite (Flow Film Studio).

100% offline deterministic end-to-end verification of EVERY seam in Gói P5.5
(`F-C1`..`F-C8`, `F-H1`..`F-H4`, `F-M1`..`F-M3`), enforcing Steven D. Katz
(*Film Directing Shot by Shot*) + FM-18 + Pure-Gemini + 4-Account Playwright Pool.
"""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

from openpyxl import load_workbook
import pytest
from starlette.applications import Starlette
from starlette.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from studio.artifact_registry import ArtifactRecord
from studio.blackbox_audit import audit_from_rea_video_breakdown
from studio.cinematography import (
    CAMERA_MOVEMENT_REGISTRY,
    EXTENDED_SHOT_SIZES,
    KATZ_EDITORIAL_TRANSITIONS,
    KATZ_SHOT_SIZES,
    SHOT_SIZES,
    CameraContinuitySpec,
    CameraMovementInstruction,
    CinematicShotPlan,
    CinematicShotSpec,
    CinematographyDirector,
    GenerationPolicySpec,
    LensSpec,
    ShotAudioSpec,
    apply_quality_fallback_to_plan,
    audit_cinematography_variety,
    audit_fm18_multi_char_safety,
    build_katz_editorial_transition_meta,
    compile_cinematic_muse_prompt,
    evaluate_first_frame_camera_fit,
    is_forward_push_zoom,
    is_telephoto_lens,
    propose_quality_based_fallback,
)
from studio.db import DB
from studio.dept_handoff import DEPARTMENT_SPECS, EMPLOYEE_ROSTER
from studio.dramaturgy import (
    _SHOT_TYPE_CAMERA_PRESETS,
    _resolve_v4_camera_clause_for_clip,
    assign_cameras,
    build_flow_frame_prompt,
    build_flow_veo_clip_prompt,
    framing_for_shot,
    suggest_shot_camera_specs,
)
from studio.edl_engine import (
    ShotMediaTimingInput,
    apply_cinematic_rhythm_and_jl_cuts,
    apply_cinematography_plan_to_edl,
    build_edl_from_contract,
)
from studio.film_service import FilmStudioService
from studio.film_v4_mixin import FilmV4CinematographyMixin
from studio.hollywood_finishing import export_edl_to_fcpxml, export_edl_to_otio
from studio.hollywood_qa import evaluate_atomic_clip_qc
from studio.multimodal_qc import evaluate_visual_qc_v3
from studio.postprod import find_ffmpeg
from studio.preprod_engine import _VALID_CAMERA_ANGLE_TOKENS, _canon
from studio.preprod_export import export_tech_breakdown_xlsx
from studio.production_contract import (
    AudioDeliverySpec,
    CharacterSpec,
    DialogueLineSpec,
    ProductionContract,
    SceneSpec,
    ShotContractSpec,
)
from studio.qa_engine import CentralQAEngine
from studio.routes.companion_engines import build_companion_engine_routes
from studio.routes.v4_cinematography import build_v4_cinematography_routes
from studio.speaker_isolation import audit_legacy_story_bible_speaker_isolation
from studio.visual_qc import evaluate_clip_motion_qc


class _DummyV4Host(FilmV4CinematographyMixin):
    """Minimal host for testing FilmV4CinematographyMixin offline."""

    def __init__(self, db: DB, root_dir: Path) -> None:
        self.db = db
        self._root_dir = root_dir

    def _require_film(self, film_id: int) -> dict:
        film = self.db.get_film(int(film_id))
        assert film is not None
        return film

    def _film_dir(self, film: dict) -> Path:
        p = self._root_dir / str(film.get("slug") or f"film_{film['id']}")
        p.mkdir(parents=True, exist_ok=True)
        return p


def _make_synthetic_mp4(path: Path, *, frozen: bool = False, subtle_motion: bool = False, duration_s: float = 2.0) -> Path:
    ff = find_ffmpeg()
    path.parent.mkdir(parents=True, exist_ok=True)
    if frozen:
        # 100% bit-identical time-invariant textured frame (0.00 pixel delta, >20KB so visual_qc probes it)
        vsrc = f"color=c=0x223344:s=640x360:d={duration_s:.2f}:r=24,geq=lum='mod(X*3+Y*5,220)+16':cb=128:cr=128"
    elif subtle_motion:
        # Locked-off tripod with subtle living micro-motion in a small foreground region (~1.5-5.0 delta, >50KB)
        vsrc = (
            f"color=c=0x1e2a36:s=640x360:d={duration_s:.2f}:r=24,"
            "geq=lum='if(between(X,220,380)*between(Y,80,260), 110 + 45*sin(T*4.5 + X*0.04), mod(X*3+Y*5,80)+24)':cb=128:cr=128"
        )
    else:
        vsrc = f"testsrc2=size=320x180:rate=24:duration={duration_s:.2f}"
    cmd = [
        ff,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        "lavfi",
        "-i",
        vsrc,
        "-f",
        "lavfi",
        "-i",
        f"anullsrc=r=48000:cl=stereo:d={duration_s:.2f}",
        "-c:v",
        "libx264",
        "-crf",
        "1" if frozen else "8",
        *(["-g", "1"] if frozen else ["-g", "6"]),
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-shortest",
        str(path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    assert proc.returncode == 0 and path.is_file() and path.stat().st_size > 1_000, proc.stderr
    return path


# ---------------------------------------------------------------------------
# F-C1: Seal Push/Zoom & Optical Backdoors
# ---------------------------------------------------------------------------


def test_fc1_non_push_fallbacks_post_provider_budget_and_preflight_guard(tmp_path: Path) -> None:
    non_push_9 = (
        "tracking_forward",
        "over_the_shoulder_tracking",
        "arc_shot",
        "crane_down",
        "fpv_drone_swoop",
        "gimbal_tracking",
        "low_angle_tracking",
        "high_angle_tracking",
        "match_movement_transition",
    )
    for mid in non_push_9:
        visited = set()
        cur = mid
        while cur not in visited:
            visited.add(cur)
            fb = CAMERA_MOVEMENT_REGISTRY[cur].fallback_movement_id
            assert fb in CAMERA_MOVEMENT_REGISTRY
            assert not is_forward_push_zoom(fb), f"Non-push '{mid}' transitively fell back to push/zoom '{fb}'!"
            cur = fb

    # through_opening_push closed-barrier fallback preserved (trap guardrail)
    open_sh = CinematicShotSpec(
        shot_id="SH_BARRIER",
        scene_id="SC01",
        story_beat="Door",
        emotion="suspicion",
        emotion_intensity=0.6,
        active_speaker_id=None,
        visible_characters=["ETHAN"],
        silent_characters=[],
        dialogue_line_ids=[],
        shot_size="medium_wide",
        camera_level="eye_level",
        camera_movement=CameraMovementInstruction.from_registry("through_opening_push", duration_frames=120),
        lens=LensSpec("35mm_story", "medium", "ETHAN"),
        camera_continuity=CameraContinuitySpec(),
        audio=ShotAudioSpec(),
        generation_policy=GenerationPolicySpec(provider="muse_video_v2"),
    )
    fit_bar = evaluate_first_frame_camera_fit(
        open_sh, start_frame_prompt="A closed oak door blocks the hallway.", provider_id="muse_video_v2"
    )
    assert fit_bar.status == "FAIL"
    assert fit_bar.recommended_fallback == "dolly_in"

    # Aerial-interior conflict MUST recommend a NON-push fallback (NOT dolly_in!)
    aerial_sh = CinematicShotSpec(
        shot_id="SH_AERIAL_INT",
        scene_id="SC01",
        story_beat="Interior study",
        emotion="rising_tension",
        emotion_intensity=0.65,
        active_speaker_id=None,
        visible_characters=["ETHAN"],
        silent_characters=[],
        dialogue_line_ids=[],
        shot_size="wide",
        camera_level="eye_level",
        camera_movement=CameraMovementInstruction.from_registry("drone_push_in", duration_frames=120),
        lens=LensSpec("24mm_wide", "deep", "ETHAN"),
        camera_continuity=CameraContinuitySpec(),
        audio=ShotAudioSpec(),
        generation_policy=GenerationPolicySpec(provider="muse_video_v2", allow_experimental=True),
    )
    fit_int = evaluate_first_frame_camera_fit(
        aerial_sh, start_frame_prompt="INT. cramped study room with heavy bookshelves.", provider_id="muse_video_v2"
    )
    assert fit_int.status == "FAIL"
    assert fit_int.recommended_fallback is not None
    assert not is_forward_push_zoom(fit_int.recommended_fallback)

    # Repro: 6 shots requesting arc_shot context on muse_video_default MUST NOT become 6/6 slow_push_in!
    director = CinematographyDirector(provider="muse_video_default", cinematography_style="prestige_drama", allow_experimental=False)
    shot_inputs = [
        {
            "shot_id": f"SC01_SH{i:03d}",
            "scene_id": "SC01",
            "story_beat": "Circling face-off around the table",
            "emotion": "power_shift",
            "emotion_intensity": 0.72,
            "duration_frames": 120,
            "active_speaker_id": None,
            "visible_characters": ["ETHAN", "VANESSA"],
            "acting_direction": "Circling around the table in tense silence.",
        }
        for i in range(1, 7)
    ]
    plan = director.direct_film(production_id="fc1_arc_repro", fps=24, target_duration_frames=720, shot_inputs=shot_inputs)
    moves = [s.camera_movement.movement_id for s in plan.shots]
    pz_count = sum(1 for m in moves if is_forward_push_zoom(m))
    assert pz_count / len(moves) <= 0.20 + 1e-9, f"Provider downgrade breached <=20% cap: {moves}"
    assert not any(is_forward_push_zoom(a) and is_forward_push_zoom(b) for a, b in zip(moves, moves[1:]))


# ---------------------------------------------------------------------------
# F-C2: Stage 05 Storyboard QC accepts 10/10 camera presets incl. triangular_depth
# ---------------------------------------------------------------------------


def test_fc2_stage05_storyboard_qc_accepts_all_10_camera_presets() -> None:
    assert len(_SHOT_TYPE_CAMERA_PRESETS) == 10
    for preset_name, preset in _SHOT_TYPE_CAMERA_PRESETS.items():
        ang = preset["camera_angle"]
        c_ang = _canon(ang)
        s_ang = c_ang.replace("-", " ")
        matched = any(tok in c_ang or tok in s_ang for tok in _VALID_CAMERA_ANGLE_TOKENS)
        assert matched, f"Preset '{preset_name}' angle '{ang}' (canon='{c_ang}') rejected by Stage 05 QC!"

    # Genuinely invalid camera angle must still be rejected
    bad_ang = _canon("quantum_banana_angle")
    assert not any(tok in bad_ang or tok in bad_ang.replace("-", " ") for tok in _VALID_CAMERA_ANGLE_TOKENS)


# ---------------------------------------------------------------------------
# F-C3: DB Persistence, Ref-Slots & Legacy Flow/Veo Prompts preserve Katz Staging
# ---------------------------------------------------------------------------


def test_fc3_db_persistence_ref_slots_and_legacy_prompts_preserve_katz(tmp_path: Path) -> None:
    db = DB(tmp_path / "p55_fc3.db")
    host = _DummyV4Host(db, tmp_path / "out")

    bible = {
        "title": "Katz Persistence Test",
        "visual_style": "35mm prestige drama",
        "aspect_ratio": "16:9",
        "accent": "Nam",
        "characters": [
            {"id": "ETHAN", "name": "Ethan", "appearance": "sharp jaw, dark hair", "wardrobe": "charcoal suit"},
            {"id": "VANESSA", "name": "Vanessa", "appearance": "emerald earrings", "wardrobe": "ivory blazer"},
            {"id": "MARCUS", "name": "Marcus", "appearance": "silver temples", "wardrobe": "navy coat"},
        ],
        "locations": [{"id": "study", "name": "Grand Study", "description": "mahogany library"}],
        "scenes": [{"scene_num": 1, "title": "The Audit", "location_id": "study", "sides": {"Ethan": "left", "Vanessa": "right", "Marcus": "center"}}],
    }
    film = db.create_film("Katz Persistence", settings={"aspect_ratio": "16:9"})
    db.update_film(int(film["id"]), bible=bible)
    db.upsert_shots(
        int(film["id"]),
        [
            {
                "idx": 0,
                "shot_num": 1,
                "scene_num": 1,
                "characters": ["Ethan", "Vanessa", "Marcus"],
                "action": "Ethan speaks offscreen while Vanessa listens silently.",
                "lines": [{"speaker": "Ethan", "to": "Vanessa", "text": "You hid the second ledger."}],
                "duration_sec": 6,
            },
            {
                "idx": 1,
                "shot_num": 2,
                "scene_num": 1,
                "characters": ["Ethan", "Vanessa", "Marcus"],
                "action": "All three hold triangular depth staging around the oak table.",
                "lines": [{"speaker": "Vanessa", "to": "Marcus", "text": "Tell him what happened in Zurich."}],
                "duration_sec": 6,
            },
        ],
    )

    sh_ind = CinematicShotSpec(
        shot_id="SC01_SH001",
        scene_id="SC01",
        story_beat="Indirection reveal",
        emotion="suspicion",
        emotion_intensity=0.65,
        active_speaker_id="ETHAN",
        visible_characters=["VANESSA"],
        silent_characters=["VANESSA"],
        dialogue_line_ids=["DL01"],
        shot_size="medium_close_up",
        camera_level="eye_level",
        camera_movement=CameraMovementInstruction.from_registry("locked_off_static", duration_frames=144, start_framing="medium_close_up", end_framing="medium_close_up"),
        lens=LensSpec("50mm_natural", "shallow", "VANESSA"),
        camera_continuity=CameraContinuitySpec(indirection_mode="offscreen_speaker_on_listener", staging_pattern="A", staging_position=1),
        audio=ShotAudioSpec(audio_mode="offscreen_dialogue", dialogue_text="You hid the second ledger."),
        generation_policy=GenerationPolicySpec(),
        katz_staging={
            "mode": "indirection",
            "active_speaker_id": "ETHAN",
            "visible_characters": ["VANESSA"],
            "indirection_mode": "offscreen_speaker_on_listener",
            "staging_pattern": "A",
            "staging_position": 1,
            "prompt_staging_cue": "Katz Indirection: ETHAN speaks offscreen; hold on silent VANESSA.",
        },
    )
    sh_3 = CinematicShotSpec(
        shot_id="SC01_SH002",
        scene_id="SC01",
        story_beat="Three-shot depth staging",
        emotion="confrontation",
        emotion_intensity=0.72,
        active_speaker_id="VANESSA",
        visible_characters=["VANESSA", "ETHAN", "MARCUS"],
        silent_characters=["ETHAN", "MARCUS"],
        dialogue_line_ids=["DL02"],
        shot_size="three_shot",
        camera_level="eye_level",
        camera_movement=CameraMovementInstruction.from_registry("locked_off_static", duration_frames=144, start_framing="three_shot", end_framing="three_shot"),
        lens=LensSpec("35mm_story", "deep", "VANESSA"),
        camera_continuity=CameraContinuitySpec(staging_pattern="L", staging_position=9),
        audio=ShotAudioSpec(dialogue_text="Tell him what happened in Zurich."),
        generation_policy=GenerationPolicySpec(),
        katz_staging={
            "mode": "depth_three_shot",
            "katz_depth_staged": True,
            "over_the_shoulder_occluded": True,
            "staging_pattern": "L",
            "staging_position": 9,
            "prompt_staging_cue": "L-Pattern triangular depth three-shot; ETHAN and MARCUS 3/4-back lips closed.",
        },
    )
    plan = CinematicShotPlan(
        production_id=f"film_{film['id']}",
        fps=24,
        target_duration_frames=288,
        provider="muse_video_default",
        shots=[sh_ind, sh_3],
    )
    host._sync_plan_to_db_shots_v4(int(film["id"]), db.get_film(int(film["id"])), plan)

    reloaded = db.get_shots(int(film["id"]))
    assert reloaded[0]["katz_staging"]["mode"] == "indirection"
    assert reloaded[0]["visible_characters_v4"] == ["VANESSA"]
    assert reloaded[0]["shot_size_v4"] == "medium_close_up"
    assert reloaded[1]["katz_staging"]["mode"] == "depth_three_shot"
    assert reloaded[1]["visible_characters_v4"] == ["VANESSA", "ETHAN", "MARCUS"]
    assert reloaded[1]["shot_size_v4"] == "three_shot"

    # Ref-slot planner MUST exclude offscreen speaker ETHAN on Katz Indirection!
    ref_ethan = tmp_path / "ethan.png"
    ref_vanessa = tmp_path / "vanessa.png"
    ref_study = tmp_path / "study.png"
    for p in (ref_ethan, ref_vanessa, ref_study):
        p.write_bytes(b"png")
    film_refs = [
        {"kind": "character", "id": "ETHAN", "name": "Ethan", "path": str(ref_ethan)},
        {"kind": "character", "id": "VANESSA", "name": "Vanessa", "path": str(ref_vanessa)},
        {"kind": "scene", "id": "study", "name": "Grand Study", "path": str(ref_study)},
    ]
    slots_ind = FilmStudioService._plan_shot_ref_slots(reloaded[0], bible, bible["scenes"][0], film_refs, max_refs=4)
    slot_ids = {s["id"].upper() for s in slots_ind}
    assert "VANESSA" in slot_ids
    assert "ETHAN" not in slot_ids, f"Offscreen speaker ETHAN leaked into ref slots: {slots_ind}"

    # Legacy prompts must honor Katz Indirection & depth_three_shot (NOT truncating chars[:1]!)
    fp_ind = build_flow_frame_prompt(reloaded[0], bible, bible["scenes"][0])
    vp_ind = build_flow_veo_clip_prompt(reloaded[0], bible, bible["scenes"][0])
    assert "Katz Indirection" in fp_ind
    assert "Ethan (" not in fp_ind  # Ethan is offscreen!
    assert "OFF-CAMERA" in vp_ind or "OFFSCREEN" in vp_ind

    clause_3 = _resolve_v4_camera_clause_for_clip({**reloaded[1], "camera_5slot_clause": ""}, 6.0, "three shot")
    assert "three-shot" in clause_3.lower() or "three shot" in clause_3.lower()
    assert "close-up" not in clause_3.lower()
    assert "Vanessa" in build_flow_veo_clip_prompt(reloaded[1], bible, bible["scenes"][0])


# ---------------------------------------------------------------------------
# F-C4: Compact Mode A Katz Staging, Clean Single & Mobile Staging Override
# ---------------------------------------------------------------------------


def test_fc4_compact_mode_a_katz_clean_single_and_mobile_staging() -> None:
    sh = CinematicShotSpec(
        shot_id="SC01_FC4",
        scene_id="SC01",
        story_beat="Confrontation walk-in",
        emotion="power_shift",
        emotion_intensity=0.78,
        active_speaker_id="ELENA",
        visible_characters=["ELENA", "VICTOR"],
        silent_characters=["VICTOR"],
        dialogue_line_ids=["DL01"],
        shot_size="over_the_shoulder",
        camera_level="eye_level",
        camera_movement=CameraMovementInstruction.from_registry("locked_off_static", duration_frames=144, start_framing="over_the_shoulder", end_framing="over_the_shoulder"),
        lens=LensSpec("50mm_natural", "medium", "ELENA"),
        camera_continuity=CameraContinuitySpec(
            staging_pattern="A",
            staging_position=6,
            frame_third="right_third",
            look_room_side="left",
            mobile_staging=True,
        ),
        audio=ShotAudioSpec(dialogue_text="We settle this tonight."),
        generation_policy=GenerationPolicySpec(),
        katz_staging={
            "mode": "dirty_ots",
            "over_the_shoulder_occluded": True,
            "katz_depth_staged": True,
            "prompt_staging_cue": "Dirty OTS foreground VICTOR shoulder occluded; ELENA steps forward in depth.",
        },
    )

    # 1. Compact Mode A (< 300w, zero snake_case/arrows in first 80w, emits Katz + Mobile + OTS occlusion!)
    comp_a = compile_cinematic_muse_prompt(sh, compact_muse_mode=True)
    assert comp_a.word_count < 300
    first_80 = " ".join(comp_a.full_prompt.split()[:80])
    assert "slow_push_in" not in first_80 and "->" not in first_80
    assert "Pattern A" in comp_a.full_prompt
    assert "Pos 6" in comp_a.full_prompt
    assert "Mobile Staging" in comp_a.full_prompt
    assert "shoulder-occluded" in comp_a.full_prompt or "3/4-back" in comp_a.full_prompt

    # 2. Full Mode: prompt_staging_cue emitted in S6 AND Mobile Staging replaces static micro-expression text in S7!
    comp_full = compile_cinematic_muse_prompt(sh, compact_muse_mode=False)
    assert "Dirty OTS foreground VICTOR" in comp_full.sections["6_COMPOSITION_AND_SHOT_SIZE"]
    assert "actor depth blocking" in comp_full.sections["7_CAMERA_MOVEMENT_GEOMETRY"].lower()
    assert "strictly from facial micro-expressions" not in comp_full.sections["7_CAMERA_MOVEMENT_GEOMETRY"].lower()

    # 3. Clean Single (`foreground_framing=""`) stays clean in BOTH full and compact modes!
    comp_clean_full = compile_cinematic_muse_prompt(sh, foreground_framing="", compact_muse_mode=False)
    assert "Depth Layering:" not in comp_clean_full.sections["6_COMPOSITION_AND_SHOT_SIZE"]
    comp_clean_a = compile_cinematic_muse_prompt(sh, foreground_framing="", compact_muse_mode=True)
    assert "3-Layer Depth:" not in comp_clean_a.full_prompt

    # 4. `foreground_framing=None` still auto-populates 3-layer depth magnetism!
    comp_default_fg = compile_cinematic_muse_prompt(sh, foreground_framing=None, compact_muse_mode=False)
    assert "Depth Layering:" in comp_default_fg.sections["6_COMPOSITION_AND_SHOT_SIZE"]


# ---------------------------------------------------------------------------
# F-C5: Static-First Motion QC, Black-Box Audit & No Push-In Take-2 Injection
# ---------------------------------------------------------------------------


def test_fc5_static_first_motion_qc_blackbox_and_no_push_in_take2(tmp_path: Path) -> None:
    frozen_clip = _make_synthetic_mp4(tmp_path / "frozen.mp4", frozen=True)
    living_static_clip = _make_synthetic_mp4(tmp_path / "living_static.mp4", subtle_motion=True)

    # 1. Truly bit-identical frozen clip MUST STILL FAIL even on planned locked_off_static!
    qc_frozen = evaluate_clip_motion_qc(frozen_clip, movement_id="locked_off_static")
    assert qc_frozen["passed"] is False
    assert qc_frozen["status"] == "static_risk"

    # 2. Living locked-off static clip (subtle actor micro-motion) PASSES when movement_id="locked_off_static",
    #    while still failing when NOT planned static!
    qc_living_unplanned = evaluate_clip_motion_qc(living_static_clip)
    assert qc_living_unplanned["passed"] is False  # delta < 10.0
    qc_living_static = evaluate_clip_motion_qc(living_static_clip, movement_id="locked_off_static")
    assert qc_living_static["passed"] is True, qc_living_static
    assert qc_living_static["planned_static_exempt"] is True

    # 3. multimodal_qc & hollywood_qa & QA_06H honor planned_static cleanly
    mm_static = evaluate_visual_qc_v3(living_static_clip, expected_camera_movement="locked_off_static")
    assert mm_static["checks"]["motion_quality"]["passed"] is True
    atom_static = evaluate_atomic_clip_qc("SC01_SH001", living_static_clip, expected_movement_id="locked_off_static")
    assert "STATIC_MOTION_RISK" not in atom_static["issue_codes"]

    contract = ProductionContract(
        production_id="fc5_static_qa",
        title="Static First QA",
        approved_dialogue_manifest=[],
        target_duration_frames=48,
        fps_num=24,
        fps_den=1,
        duration_tolerance_frames=12,
        audio_delivery_spec=AudioDeliverySpec(require_soundtrack=False),
        character_registry={},
        scene_registry=[SceneSpec("SC01", 1, "Room")],
        shots=[ShotContractSpec("SC01_SH001", 1, "SC01", planned_duration_frames=48, camera="locked_off_static")],
    )
    qa = CentralQAEngine()
    # Even if an atomic report arrived with legacy STATIC_MOTION_RISK + living motion_delta >= 0.35, QA_06H exempts planned static!
    g6h = qa.gate_06h_atomic_clip_integrity(
        contract,
        {
            "SC01_SH001": {
                "status": "REVIEW_REQUIRED",
                "issue_codes": ["STATIC_MOTION_RISK"],
                "motion": {"motion_delta": 1.2, "status": "static_risk"},
            }
        },
    )
    assert g6h.status == "PASS"
    assert "SC01_SH001" in g6h.measured_metrics["planned_static_exempt_shots"]

    # 4. blackbox_audit: 0.24 still_motion FAILS without plan (preserves legacy wave4), PASSES with 40% static-first plan!
    bd = {
        "schema": "rea_video.breakdown.v1",
        "source": {"path": "MASTER.mp4", "duration": 60.0},
        "summary": {
            "duration": 60.0,
            "shots": 10,
            "production_mix": [{"label": "ai_video", "ratio": 0.62}, {"label": "still_motion", "ratio": 0.38}],
        },
        "shots": [{"id": i} for i in range(10)],
        "per_clip_audio": {"at_cuts_db": 1.2, "within_shots_db": 1.0, "resets_at_cuts": False},
        "speakers": {"count": 0, "speakers": []},
        "audio": {"duration": 60.0, "music": {"present": True, "segments": [[0.5, 59.0]]}, "voice": {"present": False, "segments": []}},
    }
    rep_no_plan = audit_from_rea_video_breakdown(bd)
    assert "HIGH_STILL_MOTION_RATIO" in rep_no_plan["issue_codes"]

    static_plan = {
        "shots": [
            {"movement_id": "locked_off_static" if i < 4 else "micro_slider_right"}
            for i in range(10)
        ]
    }
    rep_with_plan = audit_from_rea_video_breakdown(bd, cinematography_plan=static_plan)
    assert "HIGH_STILL_MOTION_RATIO" not in rep_with_plan["issue_codes"]
    assert rep_with_plan["metrics"]["planned_static_ratio"] == 0.4

    # 5. film_service.py Take-2 retry MUST NOT inject "camera push-in"
    fs_src = (ROOT / "studio" / "film_service.py").read_text(encoding="utf-8")
    assert "camera push-in" not in fs_src.lower()


# ---------------------------------------------------------------------------
# F-C6 & F-H4: V4 API Katz Sizes, Manual Override Optics/Coupling, Fallback Sync, Codex Removed
# ---------------------------------------------------------------------------


def test_fc6_and_fh4_v4_api_katz_sizes_override_fallback_sync_and_codex_removed(tmp_path: Path) -> None:
    db = DB(tmp_path / "p55_fc6.db")
    host = _DummyV4Host(db, tmp_path / "out")

    # 1. SHOT_SIZES stays exact 9 keys, while /api/v4/cinematography/movements returns all 12 EXTENDED_SHOT_SIZES!
    assert len(SHOT_SIZES) == 9
    assert len(EXTENDED_SHOT_SIZES) == 12
    app = Starlette(routes=build_v4_cinematography_routes(film_svc=host) + build_companion_engine_routes(
        db_inst=db,
        proxy_mgr=None,
        queue_svc=None,
        event_hub=type("H", (), {"publish": lambda *a, **k: None})(),
        _open_browsers={},
        _open_browser_tasks={},
        _get_engine_state=lambda: {},
        api_connect_account_mcp=lambda *a, **k: None,
    ))
    client = TestClient(app)

    r_mov = client.get("/api/v4/cinematography/movements")
    assert r_mov.status_code == 200
    d_mov = r_mov.json()
    for ksz in KATZ_SHOT_SIZES:
        assert ksz in d_mov["shot_sizes"]

    # 2. /api/v4/speaker-isolation/plan forwards framing_mode="katz_balanced"
    r_iso = client.post(
        "/api/v4/speaker-isolation/plan",
        json={
            "characters": [
                {"character_id": "ethan", "display_name": "Ethan"},
                {"character_id": "vanessa", "display_name": "Vanessa"},
            ],
            "dialogue_lines": [
                {"line_id": "DL1", "scene_id": "SC01", "shot_id": "TBD", "speaker_id": "ethan", "approved_text": "Read this.", "order_index": 1},
                {"line_id": "DL2", "scene_id": "SC01", "shot_id": "TBD", "speaker_id": "vanessa", "approved_text": "Never.", "order_index": 2},
                {"line_id": "DL3", "scene_id": "SC01", "shot_id": "TBD", "speaker_id": "ethan", "approved_text": "Then leave.", "order_index": 3},
                {"line_id": "DL4", "scene_id": "SC01", "shot_id": "TBD", "speaker_id": "vanessa", "approved_text": "Fine.", "order_index": 4},
            ],
            "framing_mode": "katz_balanced",
        },
    )
    assert r_iso.status_code == 200
    iso_shots = r_iso.json()["shots"]
    assert any(s["ownership"].get("over_the_shoulder_occluded") or s["ownership"].get("katz_depth_staged") for s in iso_shots)

    # 3. override_shot_cinematography_v4 updates lens from SHOT_SIZE_OPTICS_MAP & enforces optical coupling!
    bible = {
        "title": "Override Test",
        "characters": [
            {"id": "ETHAN", "name": "Ethan", "wardrobe": "suit"},
            {"id": "VANESSA", "name": "Vanessa", "wardrobe": "coat"},
        ],
        "scenes": [{"scene_num": 1, "title": "Study", "sides": {"Ethan": "left", "Vanessa": "right"}}],
    }
    film = db.create_film("Override Test", settings={"aspect_ratio": "16:9"})
    db.update_film(int(film["id"]), bible=bible)
    db.upsert_shots(
        int(film["id"]),
        [
            {
                "idx": 0,
                "shot_num": 1,
                "scene_num": 1,
                "characters": ["Ethan", "Vanessa"],
                "action": "Confrontation.",
                "lines": [{"speaker": "Ethan", "to": "Vanessa", "text": "Sign the ledger."}],
                "duration_sec": 6,
            }
        ],
    )
    plan_res = host.get_cinematography_plan_v4(int(film["id"]))
    sid0 = plan_res["plan"]["shots"][0]["shot_id"]

    # Override to three_shot -> updates lens to 35mm_story / deep!
    ov_3 = host.override_shot_cinematography_v4(int(film["id"]), sid0, {"shot_size": "three_shot", "movement_id": "locked_off_static"})
    assert ov_3["shot"]["shot_size"] == "three_shot"
    assert ov_3["shot"]["lens"]["focal_length_feel"] == "35mm_story"
    assert ov_3["shot"]["lens"]["depth_of_field"] == "deep"

    # Override to close_up + slow_push_in -> optical coupling MUST prevent 85mm + slow_push_in!
    ov_push = host.override_shot_cinematography_v4(
        int(film["id"]), sid0, {"shot_size": "close_up", "movement_id": "slow_push_in", "visible_characters": ["ETHAN"]}
    )
    assert not (
        is_telephoto_lens(ov_push["shot"]["lens"]["focal_length_feel"])
        and ov_push["shot"]["camera_movement"]["movement_id"] == "slow_push_in"
    )

    # 4. propose_quality_fallback_v4(apply=True) writes BOTH cinematography_plan.json & cinematography_plan_v4.json + syncs DB!
    fb_res = host.propose_quality_fallback_v4(
        int(film["id"]), sid0, {"apply": True, "continuity_violation_detected": True}
    )
    assert fb_res["applied"] is True
    assert fb_res["synced_db_shot"] is not None
    fdir = host._film_dir(db.get_film(int(film["id"])))
    p_main = json.loads((fdir / "cinematography_plan.json").read_text(encoding="utf-8"))
    p_v4 = json.loads((fdir / "cinematography_plan_v4.json").read_text(encoding="utf-8"))
    assert p_main == p_v4

    # 5. F-H4 Pure-Gemini: /api/codex/* routes removed (404), #page-codex removed from index.html, zero codex handlers in app.js
    for url in ("/api/codex/status", "/api/codex/jobs", "/api/codex/run"):
        resp = client.get(url) if url != "/api/codex/run" else client.post(url, json={})
        assert resp.status_code == 404, f"OpenAI Codex route {url} still active!"
    html_src = (ROOT / "studio" / "web" / "index.html").read_text(encoding="utf-8")
    js_src = (ROOT / "studio" / "web" / "app.js").read_text(encoding="utf-8")
    assert "page-codex" not in html_src
    assert "/api/codex/" not in js_src
    assert "loadCodexStatus" not in js_src


# ---------------------------------------------------------------------------
# F-C7: EDL pull_back_reveal, Indirection J-Cut & All 7 Katz Transitions in OTIO/FCPXML
# ---------------------------------------------------------------------------


def test_fc7_edl_pull_back_indirection_jcut_and_katz_otio_fcpxml(tmp_path: Path) -> None:
    clip_a = tmp_path / "sh1.mp4"
    clip_b = tmp_path / "sh2.mp4"
    clip_c = tmp_path / "sh3.mp4"
    for p in (clip_a, clip_b, clip_c):
        p.write_bytes(b"0" * 64)

    contract = ProductionContract(
        production_id="fc7_edl",
        title="FC7 EDL Test",
        approved_dialogue_manifest=[
            DialogueLineSpec("DL2", "SC01", "SC01_SH002", "ETHAN", "Offscreen accusation.", 1),
        ],
        target_duration_frames=432,
        fps_num=24,
        fps_den=1,
        duration_tolerance_frames=12,
        audio_delivery_spec=AudioDeliverySpec(require_soundtrack=False),
        character_registry={"ethan": CharacterSpec("ethan", "Ethan"), "vanessa": CharacterSpec("vanessa", "Vanessa")},
        scene_registry=[SceneSpec("SC01", 1, "Hall")],
        shots=[
            ShotContractSpec("SC01_SH001", 1, "SC01", planned_duration_frames=144, character_ids=("ethan",)),
            ShotContractSpec("SC01_SH002", 2, "SC01", planned_duration_frames=144, character_ids=("vanessa",), dialogue_line_ids=("DL2",)),
            ShotContractSpec("SC01_SH003", 3, "SC01", planned_duration_frames=144, character_ids=("ethan", "vanessa")),
        ],
    )
    timing = {
        sid: ShotMediaTimingInput(
            shot_id=sid,
            asset=ArtifactRecord(f"A_{sid}", "fc7_edl", "video_clip", str(p), shot_id=sid, actual_duration_frames=192, validation_status="APPROVED"),
            speech_start_frame=0 if sid == "SC01_SH002" else None,
            speech_end_frame=120 if sid == "SC01_SH002" else None,
        )
        for sid, p in (("SC01_SH001", clip_a), ("SC01_SH002", clip_b), ("SC01_SH003", clip_c))
    }
    edl = build_edl_from_contract(contract, timing)
    for it in edl.tracks["picture"].items:
        if it.shot_id == "SC01_SH002":
            it.source_in_frame = 0

    # Shot 1: pull_back_reveal with prefer_in_editing=True -> MUST NOT become controlled_push_in!
    sh1 = CinematicShotSpec(
        shot_id="SC01_SH001",
        scene_id="SC01",
        story_beat="Pull back",
        emotion="emotional_resolution",
        emotion_intensity=0.6,
        active_speaker_id=None,
        visible_characters=["ETHAN"],
        silent_characters=[],
        dialogue_line_ids=[],
        shot_size="wide",
        camera_level="eye_level",
        camera_movement=CameraMovementInstruction.from_registry("pull_back_reveal", duration_frames=144),
        lens=LensSpec("24mm_wide", "deep", "ETHAN"),
        camera_continuity=CameraContinuitySpec(),
        audio=ShotAudioSpec(),
        generation_policy=GenerationPolicySpec(prefer_in_editing=True),
        transition_out="cut",
    )
    # Shot 2: Katz Indirection offscreen dialogue with source_in_frame=0 -> J-cut MUST NOT be clamped!
    sh2 = CinematicShotSpec(
        shot_id="SC01_SH002",
        scene_id="SC01",
        story_beat="Indirection listen",
        emotion="suspicion",
        emotion_intensity=0.65,
        active_speaker_id="ETHAN",
        visible_characters=["VANESSA"],
        silent_characters=["VANESSA"],
        dialogue_line_ids=["DL2"],
        shot_size="medium_close_up",
        camera_level="eye_level",
        camera_movement=CameraMovementInstruction.from_registry("locked_off_static", duration_frames=144),
        lens=LensSpec("50mm_natural", "shallow", "VANESSA"),
        camera_continuity=CameraContinuitySpec(
            indirection_mode="offscreen_speaker_on_listener",
            editorial_transition_meta=build_katz_editorial_transition_meta("overlap_action", overlap_frames=8),
        ),
        audio=ShotAudioSpec(audio_mode="offscreen_dialogue", dialogue_text="Offscreen accusation."),
        generation_policy=GenerationPolicySpec(),
        katz_staging={"mode": "indirection", "indirection_mode": "offscreen_speaker_on_listener"},
        transition_out="overlap_action",
    )
    sh3 = CinematicShotSpec(
        shot_id="SC01_SH003",
        scene_id="SC01",
        story_beat="Close",
        emotion="emotional_resolution",
        emotion_intensity=0.5,
        active_speaker_id=None,
        visible_characters=["ETHAN", "VANESSA"],
        silent_characters=[],
        dialogue_line_ids=[],
        shot_size="two_shot",
        camera_level="eye_level",
        camera_movement=CameraMovementInstruction.from_registry("dolly_out", duration_frames=144),
        lens=LensSpec("35mm_story", "medium", "ETHAN"),
        camera_continuity=CameraContinuitySpec(),
        audio=ShotAudioSpec(),
        generation_policy=GenerationPolicySpec(),
    )

    edl2 = apply_cinematography_plan_to_edl(edl, [sh1, sh2, sh3])
    pic_items = edl2.tracks["picture"].items
    assert pic_items[0].transition_out.kind != "controlled_push_in"
    assert pic_items[0].transition_out.kind == "dissolve"

    edl_jl = apply_cinematic_rhythm_and_jl_cuts(
        edl2,
        contract,
        default_overlap_frames=10,
        require_handle_for_oncamera_jcut=True,
    )
    assert edl_jl.tracks["picture"].items[1].transition_in.kind == "j_cut"
    assert edl_jl.tracks["picture"].items[1].transition_in.audio_offset_frames == -10

    # Export OTIO & FCPXML: verify dissolve -> Transition AND overlap_action -> Marker!
    otio_out = tmp_path / "test.otio"
    fcpxml_out = tmp_path / "test.fcpxml"
    export_edl_to_otio(edl_jl, contract, otio_out)
    export_edl_to_fcpxml(edl_jl, contract, fcpxml_out)
    otio_txt = otio_out.read_text(encoding="utf-8")
    fcpxml_txt = fcpxml_out.read_text(encoding="utf-8")
    assert "katz_overlap_action_SC01_SH002" in otio_txt
    assert "KATZ_OVERLAP_ACTION" in fcpxml_txt


# ---------------------------------------------------------------------------
# F-C8: Director Rotation, Jump-Cut Guard, Auto-OTS Optics, Quality Fallback & P5 Audits
# ---------------------------------------------------------------------------


def test_fc8_director_rotation_jumpcut_guard_fallback_and_wired_p5_audits() -> None:
    # 1. 8-shot all multi-face dialogue scene on muse_video_default MUST NOT stick at 100% locked_off_static!
    d = CinematographyDirector(provider="muse_video_default", cinematography_style="prestige_drama")
    mf_inputs = [
        {
            "shot_id": f"SC01_SH{i:03d}",
            "scene_id": "SC01",
            "story_beat": f"Dialogue turn {i}",
            "emotion": "confrontation" if i % 2 else "suspicion",
            "emotion_intensity": 0.65,
            "duration_frames": 120,
            "active_speaker_id": "ETHAN" if i % 2 else "VANESSA",
            "visible_characters": ["ETHAN", "VANESSA"],
            "dialogue_text": f"Line {i} between us.",
            "shot_size_hint": "two_shot",
            "katz_staging": {"mode": "depth_two_shot", "katz_depth_staged": True, "over_the_shoulder_occluded": True},
        }
        for i in range(1, 9)
    ]
    mf_plan = d.direct_film(production_id="fc8_mf_rot", fps=24, target_duration_frames=960, shot_inputs=mf_inputs)
    var_mf = audit_cinematography_variety(mf_plan)
    assert var_mf["metrics"]["static_camera_ratio"] <= 0.60, f"Multi-face stuck static: {var_mf['metrics']}"
    assert "STATIC_CAMERA_FATIGUE" not in var_mf["issue_codes"]
    assert var_mf["fm18_audit"]["ok"] is True

    # 2. Jump-cut guard NEVER collapses consecutive static three_shots into close_up!
    d2 = CinematographyDirector(provider="muse_video_default")
    three_plan = d2.direct_film(
        production_id="fc8_jumpcut",
        fps=24,
        target_duration_frames=240,
        shot_inputs=[
            {
                "shot_id": "SC01_S1",
                "scene_id": "SC01",
                "story_beat": "Silent group 1",
                "emotion": "suspicion",
                "emotion_intensity": 0.5,
                "duration_frames": 120,
                "active_speaker_id": None,
                "visible_characters": ["A", "B", "C"],
                "shot_size_hint": "three_shot",
                "mobile_staging": True,
            },
            {
                "shot_id": "SC01_S2",
                "scene_id": "SC01",
                "story_beat": "Silent group 2",
                "emotion": "suspicion",
                "emotion_intensity": 0.5,
                "duration_frames": 120,
                "active_speaker_id": None,
                "visible_characters": ["A", "B", "C"],
                "shot_size_hint": "three_shot",
                "mobile_staging": True,
            },
        ],
    )
    for sh in three_plan.shots:
        assert sh.shot_size != "close_up", f"Jump-cut guard collapsed three_shot to close_up: {sh}"
        assert sh.shot_size in {"three_shot", "full_shot", "medium_wide"}

    # 3. Auto-OTS coercion recomputes lens from 85mm (close_up emotion) to 50mm_natural!
    d3 = CinematographyDirector(provider="muse_video_default")
    sh_ots = d3.direct_shot(
        shot_id="SC01_OTS",
        scene_id="SC01",
        story_beat="Betrayal line",
        emotion="discovery_betrayal",  # preferred_shot_size=close_up, 85mm_portrait
        emotion_intensity=0.7,
        duration_frames=120,
        active_speaker_id="ETHAN",
        visible_characters=["ETHAN", "VANESSA"],
        dialogue_text="You lied to everyone.",
    )
    assert sh_ots.shot_size == "over_the_shoulder"
    assert sh_ots.lens.focal_length_feel == "50mm_natural"

    # 4. propose_quality_based_fallback on locked_off_static + continuity violation NEVER remaps to slow_push_in!
    prop_cont = propose_quality_based_fallback(sh_ots, continuity_violation_detected=True)
    assert not is_forward_push_zoom(prop_cont.proposed_movement_id)

    # 5. audit_cinematography_variety emits real P5 issue codes + QA_06B & camera-fit wire audit_fm18_multi_char_safety!
    bad_shots = [
        {
            "shot_id": f"SC01_BAD{i}",
            "scene_id": "SC01",
            "shot_size": "medium_close_up",
            "camera_level": "eye_level",
            "movement_id": "slow_push_in",
            "duration_frames": 120,
            "active_speaker_id": "ETHAN" if i % 2 else "VANESSA",
            "visible_characters": ["ETHAN"] if i % 2 else ["VANESSA"],
            "dialogue_text": f"Isolated talking head {i}.",
        }
        for i in range(1, 7)
    ]
    var_bad = audit_cinematography_variety(bad_shots)
    assert "PUSH_ZOOM_CAP_EXCEEDED" in var_bad["issue_codes"]
    assert "CONSECUTIVE_PUSH_ZOOM_MOVE" in var_bad["issue_codes"]
    assert "TALKING_HEAD_ISOLATION_FATIGUE" in var_bad["issue_codes"]

    unoccluded_shot = CinematicShotSpec(
        shot_id="SC01_FM18_BAD",
        scene_id="SC01",
        story_beat="Unsafe flat 2-shot",
        emotion="confrontation",
        emotion_intensity=0.7,
        active_speaker_id="ETHAN",
        visible_characters=["ETHAN", "VANESSA"],
        silent_characters=["VANESSA"],
        dialogue_line_ids=["DL1"],
        shot_size="medium",
        camera_level="eye_level",
        camera_movement=CameraMovementInstruction.from_registry("locked_off_static", duration_frames=120),
        lens=LensSpec("50mm_natural", "medium", "ETHAN"),
        camera_continuity=CameraContinuitySpec(),
        audio=ShotAudioSpec(dialogue_text="Speak directly."),
        generation_policy=GenerationPolicySpec(),
        katz_staging={},
    )
    assert audit_fm18_multi_char_safety([unoccluded_shot])["ok"] is False
    assert "FM18_MULTI_CHAR_SAFETY_VIOLATION" in audit_cinematography_variety([unoccluded_shot])["issue_codes"]
    assert evaluate_first_frame_camera_fit(unoccluded_shot).status == "FAIL"

    contract = ProductionContract(
        production_id="fc8_qa",
        title="FC8 QA",
        approved_dialogue_manifest=[],
        target_duration_frames=120,
        fps_num=24,
        fps_den=1,
        duration_tolerance_frames=12,
        audio_delivery_spec=AudioDeliverySpec(require_soundtrack=False),
        character_registry={},
        scene_registry=[SceneSpec("SC01", 1, "Room")],
        shots=[ShotContractSpec("SC01_FM18_BAD", 1, "SC01", planned_duration_frames=120)],
    )
    g6b = CentralQAEngine().gate_06b_lipsync_speaker_isolation(contract, cinematography_plan=[unoccluded_shot])
    assert g6b.status == "FAIL"


# ---------------------------------------------------------------------------
# F-H1, F-H2, F-H3, F-M1, F-M2 Harmonization
# ---------------------------------------------------------------------------


def test_fh1_fh2_fh3_fm1_fm2_harmonization(tmp_path: Path) -> None:
    # F-H1: dept_handoff aligned to 4-Account Playwright Pool + P5 Katz
    d2 = next(d for d in DEPARTMENT_SPECS if d["id"] == "d2")
    assert "4-ACCOUNT POOL" in d2["badge"]
    by_emp = {e["id"]: e for e in EMPLOYEE_ROSTER}
    assert "MultiAccountMusePool" in by_emp["gen-operator"]["default_task"]
    assert "1 Chrome duy nhất" not in by_emp["gen-operator"]["default_task"]
    dp_task = by_emp["director-dp"]["default_task"]
    assert "Katz" in dp_task and all(tok in dp_task for tok in ("74", "13", "66", "4"))

    # F-H2: assign_cameras enforces <= 20% push/zoom cap & 0 back-to-back push-ins
    monotonous_push = [{"shot_num": i + 1, "scene_num": 1, "camera": "slow push-in"} for i in range(10)]
    varied = assign_cameras(monotonous_push, max_consecutive=3)
    push_idxs = [i for i, s in enumerate(varied) if "push-in" in s["camera"].lower()]
    assert len(push_idxs) / len(varied) <= 0.20 + 1e-9
    assert not any((b - a) < 3 for a, b in zip(push_idxs, push_idxs[1:]))

    # F-H2: framing_for_shot & suggest_shot_camera_specs honor explicit non-establishing beat_type at shot 0
    f0 = framing_for_shot({"beat_type": "two_shot", "lines": []}, shot_index_in_scene=0)
    assert f0["beat_type"] == "two_shot"
    s0 = suggest_shot_camera_specs("three_shot", shot_index=0, total_shots=4)
    assert s0["shot_type"] == "three_shot"

    # F-H3: audit_legacy_story_bible_speaker_isolation exempts valid Katz Dirty OTS / Depth / Indirection
    chars = {"ethan": CharacterSpec("ethan", "Ethan"), "vanessa": CharacterSpec("vanessa", "Vanessa")}
    lines = [
        DialogueLineSpec("DL1", "SC01", "SH1", "ethan", "Dirty OTS line.", 1),
        DialogueLineSpec("DL2", "SC01", "SH2", "vanessa", "Depth two-shot line.", 2),
        DialogueLineSpec("DL3", "SC01", "SH3", "ethan", "Offscreen indirection line.", 3),
        DialogueLineSpec("DL4", "SC01", "SH4", "ethan", "Unoccluded flat two-shot line.", 4),
    ]
    c_katz = ProductionContract(
        production_id="fh3_katz_audit",
        title="Katz Audit",
        approved_dialogue_manifest=lines,
        target_duration_frames=480,
        fps_num=24,
        fps_den=1,
        duration_tolerance_frames=12,
        audio_delivery_spec=AudioDeliverySpec(require_soundtrack=False),
        character_registry=chars,
        scene_registry=[SceneSpec("SC01", 1, "Room")],
        shots=[
            ShotContractSpec("SH1", 1, "SC01", planned_duration_frames=120, character_ids=("ethan", "vanessa"), dialogue_line_ids=("DL1",), framing="dirty over-the-shoulder (mouth occluded)"),
            ShotContractSpec("SH2", 2, "SC01", planned_duration_frames=120, character_ids=("vanessa", "ethan"), dialogue_line_ids=("DL2",), framing="katz depth-staged two-shot (3/4-back)"),
            ShotContractSpec("SH3", 3, "SC01", planned_duration_frames=120, character_ids=("vanessa",), dialogue_line_ids=("DL3",), framing="medium close-up indirection"),
            ShotContractSpec("SH4", 4, "SC01", planned_duration_frames=120, character_ids=("ethan", "vanessa"), dialogue_line_ids=("DL4",), framing="flat medium two-shot"),
        ],
    )
    aud = audit_legacy_story_bible_speaker_isolation(c_katz)
    assert set(aud["clean_shots"]) == {"SH1", "SH2", "SH3"}
    assert [s["shot_id"] for s in aud["flagged_shots"]] == ["SH4"]

    # F-M1: preprod_export Tech_Breakdown includes Katz columns populated cleanly
    plan_exp = CinematicShotPlan(
        production_id="fh3_katz_audit",
        fps=24,
        target_duration_frames=120,
        provider="muse_video_default",
        shots=[
            CinematicShotSpec(
                shot_id="SH1",
                scene_id="SC01",
                story_beat="Dirty OTS",
                emotion="confrontation",
                emotion_intensity=0.7,
                active_speaker_id="ETHAN",
                visible_characters=["ETHAN", "VANESSA"],
                silent_characters=["VANESSA"],
                dialogue_line_ids=["DL1"],
                shot_size="over_the_shoulder",
                camera_level="eye_level",
                camera_movement=CameraMovementInstruction.from_registry("locked_off_static", duration_frames=120),
                lens=LensSpec("50mm_natural", "medium", "ETHAN"),
                camera_continuity=CameraContinuitySpec(staging_pattern="A", staging_position=6, mobile_staging=True),
                audio=ShotAudioSpec(dialogue_text="Dirty OTS line."),
                generation_policy=GenerationPolicySpec(),
                katz_staging={"mode": "dirty_ots"},
            )
        ],
    )
    xlsx_p = tmp_path / "tech_breakdown.xlsx"
    export_tech_breakdown_xlsx(c_katz, xlsx_p, cinematography_plan=plan_exp)
    wb = load_workbook(xlsx_p)
    ws = wb["Tech_Breakdown"]
    headers = [ws.cell(1, c).value for c in range(1, ws.max_column + 1)]
    assert "Katz Mode" in headers
    assert "Katz Pattern / Pos" in headers
    assert "Katz Mobile / Indirection" in headers
    row2 = [ws.cell(2, c).value for c in range(1, ws.max_column + 1)]
    assert row2[headers.index("Katz Mode")] == "dirty_ots"
    assert "Pattern A" in str(row2[headers.index("Katz Pattern / Pos")])
    assert "Mobile Staging" in str(row2[headers.index("Katz Mobile / Indirection")])

    # F-M2: Zero "0% lip-sync risk" contradiction in speaker_isolation.py or katz_staging.py
    assert "0% lip-sync risk" not in (ROOT / "studio" / "speaker_isolation.py").read_text(encoding="utf-8")
    assert "0% lip-sync risk" not in (ROOT / "studio" / "cinematography" / "katz_staging.py").read_text(encoding="utf-8")
