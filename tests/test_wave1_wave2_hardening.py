"""Wave 1 & Wave 2 Hardening Regression Suite (100% offline deterministic fixtures).

Verifies all structural safeguards closing the root causes uncovered in the
`the_365_unsent_messages` post-mortem:
  Wave 1:
    - QA_03 entity-type binding (blocks character bound to PROP_* file or sharing hash with prop)
    - QA_06 hard-fail on face-identity drift (< 0.60) & blocking REVIEW_REQUIRED (< 0.75) without override
    - CentralQAEngine & ReleaseManager never promote unapproved REVIEW_REQUIRED to PASS / RELEASE_APPROVED
    - Mandatory extended gates (QA_06B / QA_06C / QA_06D) when strict production gates are enabled
    - QA_09 Netflix timed-text enforcement + assemble_from_edl / assemble_unified_cinema_master Netflix SRT
    - Hard ban on `dynaudnorm` in master audio filtergraphs
    - Preserved backward-compatible SHA-256 contract_hash on existing signed production contracts
  Wave 2:
    - Cast visual separation preflight (`check_cast_visual_separation`) catching same-face collisions
    - High-resolution pairwise Storyboard Raccord Strip (`build_pairwise_raccord_strip`)
    - Prompt compiler FACS 1-5 restraint, Voice Accent Lock, Reverse-Shot Background Lock,
      cross-section semantic contradiction linter, and automatic `screen_insert` routing.
"""

from __future__ import annotations

from pathlib import Path
import subprocess

import cv2
import numpy as np
import pytest

from studio.artifact_registry import ArtifactRegistry
from studio.cinematography import (
    CinematographyDirector,
    build_pairwise_raccord_strip,
    check_cast_visual_separation,
    compile_cinematic_muse_prompt,
    detect_screen_insert_route,
    lint_prompt_contradictions,
    run_character_reference_preflight,
)
from studio.edl_engine import (
    EditDecisionList,
    ShotMediaTimingInput,
    build_edl_from_contract,
    generate_subtitles_from_edl,
)
from studio.postprod import (
    QCGateError,
    _popen_kwargs,
    assemble_unified_cinema_master,
    assert_clean_master_audio_filtergraph,
    find_ffmpeg,
)
from studio.production_contract import (
    AudioDeliverySpec,
    CharacterSpec,
    DialogueLineSpec,
    ProductionContract,
    PropSpec,
    QAPolicy,
    ResolutionSpec,
    SceneSpec,
    ShotContractSpec,
    compute_screenplay_hash,
    seconds_to_frames,
)
from studio.qa_engine import CentralQAEngine
from studio.release_manager import ReleaseBlockedError, ReleaseManager


def _write_png(path: Path, img: np.ndarray) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    ok, buf = cv2.imencode(".png", img)
    assert ok
    path.write_bytes(buf.tobytes())
    return path


def _make_portrait(
    seed: int,
    *,
    base_bgr: tuple[int, int, int],
    hair_bgr: tuple[int, int, int],
    skin_bgr: tuple[int, int, int] = (175, 195, 220),
    w: int = 384,
    h: int = 384,
) -> np.ndarray:
    rng = np.random.default_rng(seed)
    img = np.full((h, w, 3), base_bgr, dtype=np.uint8)
    # Textured background so Laplacian sharpness easily passes >= 12.0
    noise = rng.integers(-14, 15, size=(h, w, 3), dtype=np.int16)
    img = np.clip(img.astype(np.int16) + noise, 0, 255).astype(np.uint8)
    # Stylized crisp head + eyes + hair silhouette
    cv2.ellipse(img, (w // 2, h // 2 - 20), (88, 108), 0, 0, 360, hair_bgr, -1)
    cv2.ellipse(img, (w // 2, h // 2 + 8), (68, 86), 0, 0, 360, skin_bgr, -1)
    cv2.circle(img, (w // 2 - 24, h // 2 - 6), 9, (35, 45, 55), -1)
    cv2.circle(img, (w // 2 + 24, h // 2 - 6), 9, (35, 45, 55), -1)
    cv2.line(img, (w // 2 - 20, h // 2 + 40), (w // 2 + 20, h // 2 + 40), (90, 95, 140), 4)
    return img


def _make_mp4(path: Path, *, duration_sec: float = 4.0, width: int = 320, height: int = 180, fps: int = 24) -> Path:
    ff = find_ffmpeg()
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            ff,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            f"testsrc2=size={width}x{height}:rate={fps}:duration={duration_sec:.6f}",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=330:sample_rate=48000:duration={duration_sec:.6f}",
            "-af",
            "volume=0.14,aformat=sample_rates=48000:channel_layouts=stereo",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-pix_fmt",
            "yuv420p",
            "-r",
            str(fps),
            "-c:a",
            "aac",
            "-ar",
            "48000",
            "-ac",
            "2",
            str(path),
        ],
        check=True,
        timeout=60,
        **_popen_kwargs(),
    )
    return path


def _make_contract(
    *,
    production_id: str = "wave12_test",
    shot_durs: list[float] = (4.0, 4.0),
    lines_text: tuple[str, str] = ("Are you ready for the truth?", "I never meant to hurt you."),
    require_extended_gates: bool = False,
    enforce_netflix: bool = True,
) -> ProductionContract:
    chars = {
        "CLARA": CharacterSpec("CLARA", "Clara Vance", role="protagonist", voice_profile="General American female alto"),
        "NOAH": CharacterSpec("NOAH", "Noah Mercer", role="tenant", voice_profile="General American male warm tenor"),
    }
    scenes = [SceneSpec("SC01", 1, "Opening", "apt", seconds_to_frames(sum(shot_durs), 24, 1), crowd_state="empty")]
    manifest = [
        DialogueLineSpec("DL01", "SC01", "SC01_SH01", "CLARA", lines_text[0], 1, 60),
        DialogueLineSpec("DL02", "SC01", "SC01_SH02", "NOAH", lines_text[1], 2, 60),
    ]
    shots = [
        ShotContractSpec("SC01_SH01", 1, "SC01", seconds_to_frames(shot_durs[0], 24, 1), ("CLARA",), (), ("DL01",)),
        ShotContractSpec("SC01_SH02", 2, "SC01", seconds_to_frames(shot_durs[1], 24, 1), ("NOAH",), (), ("DL02",)),
    ]
    return ProductionContract(
        production_id=production_id,
        title="Wave 1-2 Test",
        screenplay_hash=compute_screenplay_hash(manifest),
        approved_dialogue_manifest=manifest,
        target_duration_frames=seconds_to_frames(sum(shot_durs), 24, 1),
        fps_num=24,
        fps_den=1,
        duration_tolerance_frames=6,
        resolution=ResolutionSpec(width=320, height=180, aspect_ratio="16:9"),
        audio_delivery_spec=AudioDeliverySpec(require_soundtrack=True),
        character_registry=chars,
        prop_registry={},
        scene_registry=scenes,
        shots=shots,
        qa_policy=QAPolicy(
            duration_tolerance_frames=6,
            enforce_netflix_subtitles=enforce_netflix,
            block_on_face_identity_fail=True,
            require_extended_production_gates=require_extended_gates,
        ),
    )


# ---------------------------------------------------------------------------
# Wave 1 Tests
# ---------------------------------------------------------------------------


def test_qa03_blocks_character_bound_to_prop_file_and_hash_collision(tmp_path: Path) -> None:
    prop_img = _write_png(
        tmp_path / "REF_06_PROP_CRACKED_PHONE.png",
        _make_portrait(1, base_bgr=(40, 40, 45), hair_bgr=(20, 20, 20)),
    )
    clara_img = _write_png(
        tmp_path / "REF_01_CLARA_HOME.png",
        _make_portrait(2, base_bgr=(30, 50, 70), hair_bgr=(50, 35, 25)),
    )
    contract = _make_contract()
    contract.character_registry["CLARA"] = CharacterSpec("CLARA", "Clara", role="lead", reference_asset_path=str(clara_img))
    contract.character_registry["ETHAN_VO"] = CharacterSpec("ETHAN_VO", "Ethan VO", role="vo", reference_asset_path=str(prop_img))
    contract.prop_registry["PROP_CRACKED_PHONE"] = PropSpec("PROP_CRACKED_PHONE", "Phone", reference_asset_path=str(prop_img))

    qa = CentralQAEngine()
    res = qa.gate_03_registry_integrity(contract, require_existing_ref_files=True)
    assert res.status == "FAIL"
    assert res.blocks_release is True
    assert any("entity_type_mismatch" in r for r in res.recommended_remediation)
    assert any("entity_type_hash_collision" in r for r in res.recommended_remediation)

    # Preflight catches the exact same cross-entity binding defect
    pre = run_character_reference_preflight(contract)
    assert pre.status == "FAIL"
    assert any("entity_type_mismatch" in b or "entity_type_hash_collision" in b for b in pre.blocking_reasons)


def test_qa06_blocks_face_identity_fail_and_unapproved_review(tmp_path: Path) -> None:
    contract = _make_contract()
    qa = CentralQAEngine()

    # 1. Face identity score below 0.60 -> hard FAIL & critical=True (blocks release)
    g6_fail = qa.gate_06_visual_continuity(contract, {"SC01_SH01": 0.91, "SC01_SH02": 0.4702})
    assert g6_fail.status == "FAIL"
    assert g6_fail.critical is True
    assert g6_fail.blocks_release is True
    assert "SC01_SH02" in g6_fail.measured_metrics["below_face_identity_threshold"]

    # 2. Visual score in [0.60, 0.75) without override -> REVIEW_REQUIRED & blocks_release=True
    g6_rev = qa.gate_06_visual_continuity(contract, {"SC01_SH01": 0.91, "SC01_SH02": 0.68})
    assert g6_rev.status == "REVIEW_REQUIRED"
    assert g6_rev.blocks_release is True

    # 3. Explicit signed director override unlocks REVIEW_REQUIRED cleanly
    g6_ok = qa.gate_06_visual_continuity(
        contract,
        {"SC01_SH01": 0.91, "SC01_SH02": 0.68},
        override_metadata={"approved_by": "director_han", "reason": "verified on full-res frames"},
    )
    assert g6_ok.status == "PASS"
    assert g6_ok.blocks_release is False


def test_qa09_blocks_non_netflix_srt_and_unified_master_passes(tmp_path: Path) -> None:
    long_line = (
        "He sold me his old phone before moving, and when I connected Wi-Fi, his unsent drafts sent."
    )
    contract = _make_contract(shot_durs=[6.0, 10.0], lines_text=("Wait right here please.", long_line))
    reg = ArtifactRegistry(tmp_path / "reg.json")
    c1 = _make_mp4(tmp_path / "s1.mp4", duration_sec=6.0)
    c2 = _make_mp4(tmp_path / "s2.mp4", duration_sec=10.0)
    r1 = reg.ingest_and_verify_media(
        production_id=contract.production_id,
        artifact_type="video_clip",
        local_path=c1,
        shot_id="SC01_SH01",
        scene_id="SC01",
    )
    r2 = reg.ingest_and_verify_media(
        production_id=contract.production_id,
        artifact_type="video_clip",
        local_path=c2,
        shot_id="SC01_SH02",
        scene_id="SC01",
    )
    r1 = reg.promote_artifact(r1.artifact_id)
    r2 = reg.promote_artifact(r2.artifact_id)

    edl = build_edl_from_contract(
        contract,
        {
            "SC01_SH01": ShotMediaTimingInput("SC01_SH01", r1, speech_start_frame=4, speech_end_frame=120),
            "SC01_SH02": ShotMediaTimingInput("SC01_SH02", r2, speech_start_frame=4, speech_end_frame=220),
        },
    )

    # Legacy SRT (single long line with speaker prefix) MUST FAIL QA_09 under enforce_netflix_subtitles=True
    legacy_srt = generate_subtitles_from_edl(edl, contract, tmp_path / "legacy.srt", netflix_mode=False)
    qa = CentralQAEngine()
    g9_legacy = qa.gate_09_subtitle_alignment(contract, edl, legacy_srt)
    assert g9_legacy.status == "FAIL"
    assert g9_legacy.measured_metrics["netflix_compliant"] is False

    # Unified cinema master renderer outputs Netflix-compliant SRT + pedalboard audio bus (zero dynaudnorm)
    master_mp4 = tmp_path / "master.mp4"
    nf_srt = tmp_path / "master.srt"
    render_res = assemble_unified_cinema_master(edl, contract, master_mp4, srt_path=nf_srt)
    assert Path(render_res["master_path"]).is_file()
    assert render_res["use_cinema_audio_bus"] is True
    assert render_res["subtitle_validation"]["netflix_compliant"] is True
    assert "Clara Vance:" not in nf_srt.read_text(encoding="utf-8")

    # ReleaseManager approves when visual_scores >= 0.75, blocks when any shot < 0.60 or REVIEW_REQUIRED
    asr_ok = {
        "SC01_SH01": {"spoken_text": "Wait right here please.", "confidence": 0.98},
        "SC01_SH02": {"spoken_text": long_line, "confidence": 0.98},
    }
    rm = ReleaseManager(qa)
    dec_fail = rm.evaluate_release(
        contract=contract,
        registry=reg,
        edl=edl,
        master_path=master_mp4,
        srt_path=nf_srt,
        asr_by_shot=asr_ok,
        visual_scores={"SC01_SH01": 0.92, "SC01_SH02": 0.52},
        soundtrack_present=True,
    )
    assert dec_fail.approved is False
    assert dec_fail.release_status == "FAILED"
    assert "QA_06_VISUAL_CONTINUITY" in dec_fail.qa_report.blocking_gate_ids
    with pytest.raises(ReleaseBlockedError):
        rm.assert_release_approved(dec_fail)

    dec_review = rm.evaluate_release(
        contract=contract,
        registry=reg,
        edl=edl,
        master_path=master_mp4,
        srt_path=nf_srt,
        asr_by_shot=asr_ok,
        visual_scores={"SC01_SH01": 0.92, "SC01_SH02": 0.69},
        soundtrack_present=True,
    )
    assert dec_review.approved is False
    assert dec_review.release_status == "REVIEW_REQUIRED", f"Unexpected reasons: {dec_review.blocking_reasons}"

    # Extended gates enforced when require_extended_gates=True (missing reports -> UNKNOWN / BLOCKED)
    dec_ext_missing = rm.evaluate_release(
        contract=contract,
        registry=reg,
        edl=edl,
        master_path=master_mp4,
        srt_path=nf_srt,
        asr_by_shot=asr_ok,
        visual_scores={"SC01_SH01": 0.92, "SC01_SH02": 0.91},
        soundtrack_present=True,
        require_extended_gates=True,
    )
    assert dec_ext_missing.approved is False
    assert dec_ext_missing.release_status == "BLOCKED"
    for gid in ("QA_06B_LIPSYNC_SPEAKER_ISOLATION", "QA_06C_CINEMATOGRAPHY_MOTION", "QA_06D_STRICT_AUDIO_POLICY"):
        assert gid in dec_ext_missing.qa_report.blocking_gate_ids

    dec_pass = rm.evaluate_release(
        contract=contract,
        registry=reg,
        edl=edl,
        master_path=master_mp4,
        srt_path=nf_srt,
        asr_by_shot=asr_ok,
        visual_scores={"SC01_SH01": 0.92, "SC01_SH02": 0.91},
        soundtrack_present=True,
    )
    assert dec_pass.approved is True, dec_pass.blocking_reasons
    assert dec_pass.release_status == "RELEASE_APPROVED"


def test_forbidden_dynaudnorm_filter_is_hard_blocked() -> None:
    with pytest.raises(QCGateError, match="dynaudnorm"):
        assert_clean_master_audio_filtergraph("highpass=f=80,dynaudnorm=f=350:g=31:p=0.90:m=3.2,loudnorm=I=-16")
    # Clean EBU R128 + cut-edge fade filtergraph passes cleanly
    assert_clean_master_audio_filtergraph("afade=t=in:st=0:d=0.03,loudnorm=I=-16.0:TP=-1.5:LRA=11.0")


def test_real_signed_contract_hash_backward_compatibility() -> None:
    real_contract_p = Path("output/the_date_that_changed_everything/production_contract.json")
    real_edl_p = Path("output/the_date_that_changed_everything/05_master/edit_decision_list.json")
    if not (real_contract_p.is_file() and real_edl_p.is_file()):
        pytest.skip("Real signed contract fixture not present")
    c = ProductionContract.load(real_contract_p)
    edl = EditDecisionList.load(real_edl_p)
    assert c.contract_hash() == edl.contract_hash


# ---------------------------------------------------------------------------
# Wave 2 Tests
# ---------------------------------------------------------------------------


def test_cast_visual_separation_catches_lookalikes_and_skips_vo_variants(tmp_path: Path) -> None:
    clara_img = _make_portrait(10, base_bgr=(35, 45, 55), hair_bgr=(45, 35, 30))
    # Maya nearly identical to Clara (same-face syndrome)
    maya_lookalike = np.clip(clara_img.astype(np.int16) + 3, 0, 255).astype(np.uint8)
    # Distinct cast member (different skin tone, lighting, and facial angle/features)
    noah_distinct = _make_portrait(
        99,
        base_bgr=(190, 175, 110),
        hair_bgr=(20, 95, 185),
        skin_bgr=(95, 125, 165),
    )
    cv2.rectangle(noah_distinct, (110, 210), (274, 300), (40, 75, 65), -1)

    p_clara = _write_png(tmp_path / "REF_CLARA.png", clara_img)
    p_clara_vo = _write_png(tmp_path / "REF_CLARA_VO.png", clara_img)
    p_maya = _write_png(tmp_path / "REF_MAYA.png", maya_lookalike)
    p_noah = _write_png(tmp_path / "REF_NOAH.png", noah_distinct)

    # 1. Clara vs Maya lookalike triggers FAIL (while CLARA vs CLARA_VO is auto-skipped as same character)
    rep_bad = check_cast_visual_separation(
        {"CLARA": p_clara, "CLARA_VO": p_clara_vo, "MAYA": p_maya, "NOAH": p_noah},
        backend="opencv",
        strict=True,
    )
    assert rep_bad.status == "FAIL"
    assert any({p.char_a, p.char_b} == {"CLARA", "MAYA"} for p in rep_bad.lookalike_pairs)
    assert all({p.char_a, p.char_b} != {"CLARA", "CLARA_VO"} for p in rep_bad.pairs)

    # 2. Distinct characters pass cleanly
    rep_ok = check_cast_visual_separation(
        {"CLARA": p_clara, "NOAH": p_noah},
        backend="opencv",
        strict=True,
    )
    assert rep_ok.status == "PASS"
    assert rep_ok.lookalike_pairs == []


def test_pairwise_raccord_strip_flags_abrupt_wardrobe_color_flip(tmp_path: Path) -> None:
    # Dark charcoal coat hallway vs bright camel/amber coat hallway
    sh1 = _write_png(tmp_path / "SC03_SH001.png", _make_portrait(11, base_bgr=(35, 45, 50), hair_bgr=(20, 25, 30), w=640, h=360))
    sh2 = _write_png(tmp_path / "SC03_SH002.png", _make_portrait(12, base_bgr=(38, 48, 52), hair_bgr=(22, 26, 32), w=640, h=360))
    sh3 = _write_png(tmp_path / "SC03_SH003.png", _make_portrait(13, base_bgr=(70, 155, 225), hair_bgr=(40, 110, 195), w=640, h=360))

    entries = build_pairwise_raccord_strip(
        [("SC03_SH001", sh1), ("SC03_SH002", sh2), ("SC03_SH003", sh3)],
        tmp_path / "raccord",
        color_shift_threshold=0.40,
    )
    assert len(entries) == 2
    assert Path(entries[0].strip_path).is_file()
    assert Path(entries[1].strip_path).is_file()
    assert entries[0].flagged is False
    assert entries[1].flagged is True
    assert entries[1].color_shift_delta >= 0.40


def test_prompt_compiler_facs_voice_lock_reverse_bg_contradictions_and_screen_insert() -> None:
    director = CinematographyDirector(provider="muse_video_default")

    # 1. Dialogue shot: FACS 2/5 restraint (Noah apologetic, NO crying) + Voice Accent Lock + Reverse-Shot BG Lock
    sh_noah = director.direct_shot(
        shot_id="SC04_SH005",
        scene_id="SC04",
        story_beat="Noah apologizes awkwardly at his doorway for accidental draft send.",
        scene_context="INT. APARTMENT 4B DOORWAY — overcast afternoon interior hallway threshold.",
        acting_direction="Noah looks mildly embarrassed and rubs his neck, apologizing calmly.",
        emotion="regret",
        emotion_intensity=0.35,
        duration_frames=144,
        active_speaker_id="NOAH",
        visible_characters=["NOAH"],
        dialogue_text="Oh no. I'm so sorry. I tried to stop them last night.",
    )
    comp_noah = compile_cinematic_muse_prompt(
        sh_noah,
        character_registry={
            "NOAH": {"appearance": "27yo curly dark hair olive flannel", "voice_profile": "General American male warm tenor"},
            "CLARA": {"appearance": "29yo chestnut hair camel coat"},
        },
        facs_intensity_level=2,
        reverse_shot_background_lock="Warm sunlit wooden apartment entryway interior behind Noah (ZERO exterior metal stairwell)",
    )
    assert comp_noah.facs_intensity_level == 2
    assert "FACS Intensity 2/5" in comp_noah.sections["9_ACTING_AND_EMOTIONAL_DIRECTION"]
    assert "no crying or streaming tears" in comp_noah.negative_prompt
    assert "Voice Accent & Timbre Lock: General American male warm tenor" in comp_noah.sections["11_AUDIO_GENERATION_POLICY"]
    assert "Reverse-Shot Background Lock:" in comp_noah.sections["1_SCENE_CONTEXT"]
    assert comp_noah.execution_route == "ai_video"
    assert comp_noah.contradictions == []

    # 2. SC07_SH005 contradiction: dark screen-off action vs bright autumn street reflected across glass
    sh_screen_off = director.direct_shot(
        shot_id="SC07_SH005",
        scene_id="SC07",
        story_beat="Clara thumb presses power button on phone screen.",
        scene_context="EXT. MAPLE STREET — twilight maple sidewalk reflected darkly across glass screen.",
        acting_direction="Thumb presses power button and screen extinguishes instantly into pure reflective dark glass.",
        emotion="calm",
        emotion_intensity=0.20,
        duration_frames=120,
        active_speaker_id=None,
        visible_characters=[],
        dialogue_text="",
    )
    comp_screen = compile_cinematic_muse_prompt(sh_screen_off, facs_intensity_level=1)
    assert any("SCREEN_DARK_VS_REFLECTION_CONFLICT" in c for c in comp_screen.contradictions)
    assert comp_screen.execution_route == "screen_insert"
    assert any("SCREEN_INSERT_ROUTE_RECOMMENDED" in w for w in comp_screen.warnings)

    # 3. Direct linter checks for low-FACS crying & exterior rain inside interior shot
    c_direct = lint_prompt_contradictions(
        {
            "1_SCENE_CONTEXT": "INT. OLD APARTMENT HALLWAY — dry indoor corridor.",
            "3_COSTUME_AND_PROP_CONTINUITY": "Props: cracked phone held in the pouring rain.",
            "9_ACTING_AND_EMOTIONAL_DIRECTION": "Character breaks down crying uncontrollably, sobbing loudly.",
            "10_EXACT_DIALOGUE": "Exact Dialogue: [NONE — SILENT VISUAL BEAT].",
        },
        facs_intensity_level=2,
        has_dialogue=False,
    )
    assert any("OVERACTING_UNDER_LOW_FACS" in c for c in c_direct)
    assert any("EXTERIOR_RAIN_IN_INTERIOR_SHOT" in c for c in c_direct)

    route, _ = detect_screen_insert_route(
        visible_characters=[],
        story_beat="Close-up scrolling past 365 unread message bubbles on phone screen",
        scene_context="Night bedroom",
    )
    assert route == "screen_insert"
