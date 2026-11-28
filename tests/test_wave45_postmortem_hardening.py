"""Wave 4.5 — Post-Mortem Hardening Regression Suite (lessons from `the_cost_of_respect`).

100% offline deterministic fixtures verifying every structural loophole closed:
  1. Netflix SRT never splits honorifics/abbreviations (e.g. "Mr. | Sterling's group")
     and `validate_subtitles_against_edl(..., strict_netflix=True)` catches broken splits.
  2. `prompt_compiler.py`:
     - catches `"rain-lit"` / `"rain-damp"` inside interior scenes (`EXTERIOR_RAIN_IN_INTERIOR_SHOT`)
     - auto-infers `voice_accent_lock` from character metadata & flags `MISSING_VOICE_ACCENT_LOCK`
     - `lint_storyboard_start_frame_prompt()` flags mid-air/post-action start frames
     - `audit_reverse_shot_location_refs()` flags 180-deg reverse shots sharing 1 location ref.
  3. `hollywood_qa.py` + `qa_engine.py`:
     - `resolve_contract_character_ref_map()` resolves verified refs directly from contract
     - `extract_visual_scores_from_atomic_reports()` reads real `visual_multiframe.min_similarity`
     - `QA_06H` blocks on missing shot coverage & missing `visual_multiframe` on character shots
     - `run_all_gates(..., require_extended_gates=True)` enforces `QA_06G` and `QA_06H` as blocking `UNKNOWN`.
  4. `audit_cast_voice_consistency()` catches `CAST_PITCH_BUCKET_COLLAPSE` (>=3 cast members
     forced into <8 Hz F0 band) and `VO_LIVE_ACOUSTIC_MISMATCH` (dry TTS VO vs live room).
  5. `blackbox_audit.py`:
     - blocks `DUPLICATE_INSPECTION_EVIDENCE` (same file SHA-256 listed twice)
     - flags `SPEAKER_DIARIZATION_FRAGMENTATION` (8 total clusters vs 5 cast)
     - distinguishes true silent BGM dropouts vs continuous-but-thin masked synth BGM via `music.wav`.
  6. Read-only regression proof against real `the_cost_of_respect` artifacts (when present).
"""

from __future__ import annotations

import json
from pathlib import Path
import wave

import cv2
import numpy as np
import pytest

from studio.artifact_registry import ArtifactRecord, ArtifactRegistry
from studio.blackbox_audit import (
    audit_from_rea_video_breakdown,
    create_inspection_proof_receipt,
    verify_inspection_proof_receipt,
)
from studio.cinematography import (
    CinematographyDirector,
    audit_reverse_shot_location_refs,
    compile_cinematic_muse_prompt,
    lint_prompt_contradictions,
    lint_storyboard_start_frame_prompt,
)
from studio.edl_engine import (
    ShotMediaTimingInput,
    build_edl_from_contract,
    generate_subtitles_from_edl,
    validate_subtitles_against_edl,
)
from studio.hollywood_qa import (
    audit_cast_voice_consistency,
    extract_visual_scores_from_atomic_reports,
    resolve_contract_character_ref_map,
)
from studio.production_contract import (
    CharacterSpec,
    DialogueLineSpec,
    ProductionContract,
    SceneSpec,
    ShotContractSpec,
    compute_screenplay_hash,
)
from studio.qa_engine import CentralQAEngine


def _write_wav(path: Path, samples: np.ndarray, sr: int = 16000) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    pcm16 = np.clip(samples * 32767.0, -32767, 32767).astype(np.int16)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm16.tobytes())
    return path


def _synth_voice(f0_hz: float, *, dur_sec: float = 2.0, sr: int = 16000, noise_std: float = 0.0, bright: float = 1.0) -> np.ndarray:
    t = np.arange(int(dur_sec * sr), dtype=np.float32) / float(sr)
    sig = np.zeros_like(t)
    # Voiced speech active in [0.4s..1.6s] so percentile(15) measures ambient floor accurately
    mask = (t >= 0.4) & (t <= 1.6)
    tm = t[mask]
    voiced = (
        0.35 * np.sin(2.0 * np.pi * f0_hz * tm)
        + (0.22 * bright) * np.sin(2.0 * np.pi * (2.0 * f0_hz) * tm)
        + (0.14 * bright) * np.sin(2.0 * np.pi * (3.0 * f0_hz) * tm)
        + (0.08 * bright) * np.sin(2.0 * np.pi * (5.0 * f0_hz) * tm)
    )
    sig[mask] = voiced
    if noise_std > 0.0:
        rng = np.random.default_rng(int(f0_hz * 100))
        sig += rng.normal(0.0, noise_std, size=len(sig)).astype(np.float32)
    return np.clip(sig, -0.95, 0.95)


def test_netflix_srt_never_splits_honorific_mr_sterling_and_validator_catches_bad_srt(tmp_path: Path) -> None:
    line_txt = "Chairman, we have prepared the acquisition of Mr. Sterling's group. Ready for your signature."
    lines = [DialogueLineSpec("DL21", "SC06", "SC06_SH003", "ARTHUR", line_txt, 1, 166)]
    contract = ProductionContract(
        production_id="srt_mr_test",
        title="SRT Honorific Test",
        screenplay_hash=compute_screenplay_hash(lines),
        approved_dialogue_manifest=lines,
        target_duration_frames=192,
        fps_num=24,
        fps_den=1,
        character_registry={"ARTHUR": CharacterSpec("ARTHUR", "Arthur Bennett", role="supporting")},
        scene_registry=[SceneSpec("SC06", 6, "Reveal", "aldridge", 192)],
        shots=[ShotContractSpec("SC06_SH003", 1, "SC06", 192, ("ARTHUR",), (), ("DL21",))],
    )
    dummy = tmp_path / "dummy.mp4"
    dummy.write_bytes(b"0")
    art = ArtifactRecord("a1", "video_clip", str(dummy), "h1", 1, validation_status="APPROVED", actual_duration_frames=192)
    edl = build_edl_from_contract(
        contract,
        {"SC06_SH003": ShotMediaTimingInput("SC06_SH003", art, speech_start_frame=12, speech_end_frame=180)},
        music_path="bgm.wav",
    )

    srt_ok = generate_subtitles_from_edl(edl, contract, tmp_path / "clean.srt", netflix_mode=True)
    srt_text = srt_ok.read_text(encoding="utf-8")
    # Must NOT end any line or cue on orphan "Mr."
    for block in srt_text.strip().split("\n\n"):
        cue_lines = [ln.strip() for ln in block.splitlines()[2:] if ln.strip()]
        assert not cue_lines[-1].endswith("Mr."), f"Broken honorific cue split in:\n{srt_text}"
        assert "Mr. Sterling's" in " ".join(cue_lines) or "Mr." not in " ".join(cue_lines)

    val_ok = validate_subtitles_against_edl(srt_ok, edl, contract, strict_netflix=True)
    assert val_ok["ok"] is True
    assert val_ok["broken_honorific_splits"] == 0
    assert val_ok["netflix_compliant"] is True

    # Deliberately broken SRT reproducing the exact `the_cost_of_respect` cue 22/23 bug -> MUST FAIL strict_netflix!
    bad_srt = tmp_path / "bad_mr.srt"
    bad_srt.write_text(
        "1\n00:00:00,500 --> 00:00:04,000\nChairman, we have prepared\nthe acquisition of Mr.\n\n"
        "2\n00:00:04,125 --> 00:00:07,500\nSterling's group. Ready\nfor your signature.\n",
        encoding="utf-8",
    )
    val_bad = validate_subtitles_against_edl(bad_srt, edl, contract, strict_netflix=True)
    assert val_bad["ok"] is False
    assert val_bad["broken_honorific_splits"] == 1
    assert val_bad["netflix_compliant"] is False
    assert any("netflix_broken_honorific_splits:1" in e for e in val_bad["errors"])


def test_prompt_compiler_catches_indoor_rain_lit_auto_accent_lock_mid_action_and_shared_180_loc_ref() -> None:
    # 1. Interior scene with 'rain-lit front glass' (exact SC06_SH005 bug) -> MUST be caught!
    bad_sections = {
        "1_SCENE_CONTEXT": (
            "Scene SC06 (INT. The Aldridge Main Dining Room). "
            "REVERSE-SHOT BACKGROUND LOCK: dark mahogany entrance paneling and rain-lit front glass behind Daniel."
        ),
        "3_COSTUME_AND_PROP_CONTINUITY": "Daniel wears dark charcoal overcoat.",
        "9_ACTING_AND_EMOTIONAL_DIRECTION": "Cold composed executive delivery.",
        "10_EXACT_DIALOGUE": 'Exact Dialogue (DANIEL): "Switch to a hostile buyout."',
        "11_AUDIO_GENERATION_POLICY": "Audio Mode: single_speaker_dialogue.",
    }
    issues = lint_prompt_contradictions(bad_sections, has_dialogue=True, voice_accent_lock="", require_voice_accent_lock=True)
    assert any("EXTERIOR_RAIN_IN_INTERIOR_SHOT" in x for x in issues)
    assert any("MISSING_VOICE_ACCENT_LOCK" in x for x in issues)

    # Exterior Manhattan rainy street outside restaurant -> must NOT false-positive indoor rain!
    ext_sections = {
        "1_SCENE_CONTEXT": "Scene SC01 (EXT. Manhattan Side Street outside The Aldridge restaurant in pouring rain).",
        "3_COSTUME_AND_PROP_CONTINUITY": "Daniel wears rain-damp wool overcoat under umbrella.",
        "9_ACTING_AND_EMOTIONAL_DIRECTION": "Warm grounded delivery.",
        "10_EXACT_DIALOGUE": 'Exact Dialogue (DANIEL): "Just coffee across the street."',
        "11_AUDIO_GENERATION_POLICY": "Voice Accent & Timbre Lock: Standard American English (en-US).",
    }
    ext_issues = lint_prompt_contradictions(ext_sections, has_dialogue=True, voice_accent_lock="en-US", require_voice_accent_lock=True)
    assert ext_issues == []

    # 2. Auto-infer American voice_accent_lock from character appearance when voice_profile omitted
    director = CinematographyDirector(provider="muse_video_default")
    spec = director.direct_shot(
        shot_id="SC01_SH004",
        scene_id="SC01",
        story_beat="Hannah answers quietly outside the restaurant.",
        scene_context="EXT. Manhattan Side Street — night rain.",
        acting_direction="Steady composed expression under umbrella.",
        emotion="restraint",
        emotion_intensity=0.35,
        duration_frames=144,
        active_speaker_id="HANNAH",
        visible_characters=["HANNAH"],
        dialogue_text="Two hours on the floor.",
    )
    compiled = compile_cinematic_muse_prompt(
        spec,
        character_registry={
            "HANNAH": {"visual_description": "31-year-old American woman, chestnut hair", "voice_profile": ""}
        },
    )
    assert "American English (en-US)" in compiled.voice_accent_lock
    assert "Voice Accent & Timbre Lock:" in compiled.sections["11_AUDIO_GENERATION_POLICY"]

    # 3. Pre-action Start-Frame linter catches mid-air splash / already-draped coat
    bad_sb1 = lint_storyboard_start_frame_prompt("Close-up of red wine splashing in mid-air arc across table", shot_id="SC03_SH003")
    bad_sb2 = lint_storyboard_start_frame_prompt("Daniel stands behind Hannah, coat already draped over her shoulders", shot_id="SC06_SH008")
    good_sb = lint_storyboard_start_frame_prompt("Victor's hand grips the stem of a full wine glass resting steadily on the white tablecloth", shot_id="SC03_SH003")
    assert any("PRE_ACTION_START_FRAME_VIOLATION" in x for x in bad_sb1)
    assert any("PRE_ACTION_START_FRAME_VIOLATION" in x for x in bad_sb2)
    assert good_sb == []

    # 4. Reverse-shot 180-deg shared location ref detector (exact SC01_SH004 <-> SC01_SH005 bug)
    bad_pair = [
        {
            "shot_id": "SC01_SH004",
            "scene_id": "SC01",
            "reverse_shot_background_lock": "dark wet Manhattan brownstone facade",
            "visible_reference_paths": ["REF_01_HANNAH_CLEAN.png", "REF_09_LOC_MANHATTAN_RAIN.png"],
        },
        {
            "shot_id": "SC01_SH005",
            "scene_id": "SC01",
            "reverse_shot_background_lock": "glowing amber windows of The Aldridge restaurant",
            "visible_reference_paths": ["REF_04_DANIEL_OVERCOAT.png", "REF_09_LOC_MANHATTAN_RAIN.png"],
        },
    ]
    rev_bad = audit_reverse_shot_location_refs(bad_pair)
    assert rev_bad["status"] == "FAIL"
    assert "SHARED_LOCATION_REF_ON_REVERSE_SHOT" in rev_bad["issue_codes"]

    good_pair = [
        {**bad_pair[0], "visible_reference_paths": ["REF_01_HANNAH_CLEAN.png", "REF_09A_LOC_BROWNSTONE_SIDE.png"]},
        {**bad_pair[1], "visible_reference_paths": ["REF_04_DANIEL_OVERCOAT.png", "REF_09B_LOC_ALDRIDGE_FACADE.png"]},
    ]
    assert audit_reverse_shot_location_refs(good_pair)["status"] == "PASS"


def test_resolve_contract_character_ref_map_and_qa06h_enforces_visual_multiframe_and_coverage(tmp_path: Path) -> None:
    ref_v = tmp_path / "REF_06_VICTOR_BESPOKE.png"
    ok, buf = cv2.imencode(".png", np.full((64, 64, 3), 120, dtype=np.uint8))
    assert ok
    ref_v.write_bytes(buf.tobytes())

    lines = [DialogueLineSpec("DL01", "SC01", "SH01", "VICTOR", "Tell the board.", 1, 48)]
    contract = ProductionContract(
        production_id="qa06h_ref_test",
        title="QA06H Ref Test",
        screenplay_hash=compute_screenplay_hash(lines),
        approved_dialogue_manifest=lines,
        target_duration_frames=240,
        character_registry={
            "VICTOR": CharacterSpec("VICTOR", "Victor Sterling", role="antagonist", reference_asset_path=str(ref_v))
        },
        scene_registry=[SceneSpec("SC01", 1, "Dining", "dining", 240)],
        shots=[
            ShotContractSpec("SH01", 1, "SC01", 120, ("VICTOR",), (), ("DL01",)),
            ShotContractSpec("SH02", 2, "SC01", 120, ("VICTOR",), (), ()),
        ],
    )

    ref_map = resolve_contract_character_ref_map(contract, strict=True)
    assert ref_map["VICTOR"] == [str(ref_v.resolve())]

    # Real visual score extractor reads visual_multiframe.min_similarity and exposes missing shots (NEVER fakes 0.85!)
    atomic_with_gap = {
        "SH01": {"status": "PASS", "issue_codes": [], "visual_multiframe": {"min_similarity": 0.712, "start_similarity": 0.89}},
        "SH02": {"status": "PASS", "issue_codes": [], "visual_multiframe": None},  # skipped due to bad ref map!
    }
    scores, missing = extract_visual_scores_from_atomic_reports(atomic_with_gap, contract=contract)
    assert scores == {"SH01": 0.712}
    assert missing == ["SH02"]

    qa = CentralQAEngine()
    # QA_06H MUST FAIL when character shot has visual_multiframe=None!
    g6h_missing_vm = qa.gate_06h_atomic_clip_integrity(contract, atomic_with_gap)
    assert g6h_missing_vm.status == "FAIL"
    assert "MISSING_CHARACTER_REF_VISUAL_CHECK" in g6h_missing_vm.measured_metrics["issue_codes"]

    # QA_06H MUST FAIL when atomic_clip_reports omits SH02 (incomplete coverage)!
    g6h_incomplete = qa.gate_06h_atomic_clip_integrity(contract, {"SH01": atomic_with_gap["SH01"]})
    assert g6h_incomplete.status == "FAIL"
    assert "INCOMPLETE_ATOMIC_CLIP_COVERAGE" in g6h_incomplete.measured_metrics["issue_codes"]

    # run_all_gates(..., require_extended_gates=True) MUST emit blocking UNKNOWN for missing QA_06G & QA_06H!
    reg = ArtifactRegistry(tmp_path / "reg.json")
    suite = qa.run_all_gates(contract=contract, registry=reg, require_extended_gates=True)
    assert suite.gates["QA_06G_CAST_VOICE_CONSISTENCY"].status == "UNKNOWN"
    assert suite.gates["QA_06H_ATOMIC_CLIP_INTEGRITY"].status == "UNKNOWN"
    assert "QA_06G_CAST_VOICE_CONSISTENCY" in suite.blocking_gate_ids
    assert "QA_06H_ATOMIC_CLIP_INTEGRITY" in suite.blocking_gate_ids


def test_audit_cast_voice_consistency_catches_f0_bucket_collapse_and_vo_live_acoustic_mismatch(tmp_path: Path) -> None:
    # 1. Three distinct male characters artificially pitch-shifted into 100 / 103 / 106 Hz -> CAST_PITCH_BUCKET_COLLAPSE!
    dan_w = _write_wav(tmp_path / "dan.wav", _synth_voice(100.0, noise_std=0.002))
    vic_w = _write_wav(tmp_path / "vic.wav", _synth_voice(103.0, noise_std=0.002))
    der_w = _write_wav(tmp_path / "der.wav", _synth_voice(106.0, noise_std=0.002))

    rep_collapse = audit_cast_voice_consistency(
        {"DANIEL": [dan_w], "VICTOR": [vic_w], "DEREK": [der_w]}
    )
    assert rep_collapse["status"] == "FAIL"
    assert "CAST_PITCH_BUCKET_COLLAPSE" in rep_collapse["issue_codes"]

    # 2. Dry zero-floor TTS VO paired with noisy live room clip of same character -> VO_LIVE_ACOUSTIC_MISMATCH!
    vo_dry = _write_wav(tmp_path / "dan_vo.wav", _synth_voice(104.0, noise_std=0.0, bright=1.5))
    live_noisy = _write_wav(tmp_path / "dan_live.wav", _synth_voice(104.0, noise_std=0.015, bright=0.35))
    rep_vo = audit_cast_voice_consistency({"DANIEL_VO": [vo_dry], "DANIEL": [live_noisy]})
    assert rep_vo["status"] == "FAIL"
    assert "VO_LIVE_ACOUSTIC_MISMATCH" in rep_vo["issue_codes"]


def test_blackbox_duplicate_inspection_evidence_blocked_and_speaker_fragmentation_caught(tmp_path: Path) -> None:
    master = tmp_path / "master.mp4"
    master.write_bytes(b"MASTER_BYTES" * 100)
    wav = tmp_path / "vocals.wav"
    wav.write_bytes(b"RIFFWAVE" * 50)
    end_card = tmp_path / "master_end_card_frame.png"
    ok, buf = cv2.imencode(".png", np.full((64, 64, 3), 20, dtype=np.uint8))
    assert ok
    end_card.write_bytes(buf.tobytes())

    # Recording the SAME end_card PNG twice (exact `the_cost_of_respect` bug) MUST be blocked!
    dup_receipt = create_inspection_proof_receipt(
        production_id="dup_test",
        master_path=master,
        inspected_by="agent_qc",
        audio_inspections=[{"path": str(wav), "notes": "Checked vocals stem."}],
        visual_inspections=[
            {"path": str(end_card), "notes": "Looked at end card first time."},
            {"path": str(end_card), "notes": "Looked at end card second time."},
        ],
        verdict="APPROVED",
    )
    ver = verify_inspection_proof_receipt(dup_receipt, expected_master_sha256=dup_receipt.master_sha256)
    assert ver["ok"] is False
    assert "DUPLICATE_INSPECTION_EVIDENCE" in ver["issue_codes"]
    assert "BLIND_APPROVAL_BLOCKED" in ver["issue_codes"]

    # Breakdown with 5 primary speakers but 8 total clusters vs 5 expected cast -> SPEAKER_DIARIZATION_FRAGMENTATION!
    bd = {
        "schema": "rea_video.breakdown.v1",
        "source": {"path": "M.mp4", "duration": 299.9},
        "summary": {"duration": 299.9, "shots": 51, "production_mix": [{"label": "ai_video", "ratio": 0.95}]},
        "shots": [{"id": i} for i in range(51)],
        "per_clip_audio": {"at_cuts_db": 2.2, "within_shots_db": 1.9, "resets_at_cuts": False},
        "speakers": {
            "count": 8,
            "speakers": [
                {"id": f"S{i}", "seconds": 15.0 if i <= 5 else 4.0, "minor": i > 5}
                for i in range(1, 9)
            ],
        },
        "audio": {
            "duration": 299.9,
            "music": {"present": True, "segments": [[0.5, 299.0]]},
            "voice": {"present": True, "segments": [[10.0, 40.0], [70.0, 120.0], [150.0, 210.0], [240.0, 285.0]]},
        },
    }
    rep = audit_from_rea_video_breakdown(bd, expected_edl_shots=50, expected_cast_speakers=5)
    assert rep["status"] == "REVIEW_REQUIRED"
    assert "SPEAKER_DIARIZATION_FRAGMENTATION" in rep["issue_codes"]


def test_readonly_real_the_cost_of_respect_audit_catches_all_postmortem_findings() -> None:
    bd_path = Path(r"d:\rea video\out\the_cost_of_respect\breakdown.json")
    proj_dir = Path(__file__).resolve().parents[1] / "output" / "the_cost_of_respect"
    contract_path = proj_dir / "production_contract.json"
    old_receipt_path = proj_dir / "06_qa_reports" / "blackbox_audit" / "inspection_proof_receipt.json"
    if not bd_path.is_file() or not contract_path.is_file():
        pytest.skip("Real the_cost_of_respect artifacts not present on this machine.")

    contract = ProductionContract.load(contract_path)
    rep = audit_from_rea_video_breakdown(bd_path, contract=contract)

    # Cut jump 3.4 dB -> FAIL; 8 total vs 5 cast -> SPEAKER_DIARIZATION_FRAGMENTATION;
    # continuous synth BGM (-21..-23 dBFS) -> BGM_MASKED_OR_SYNTH_THIN (0 true silent dropouts!)
    assert rep["status"] == "FAIL"
    assert "AUDIO_CUT_BACKGROUND_JUMP" in rep["issue_codes"]
    assert "SPEAKER_DIARIZATION_FRAGMENTATION" in rep["issue_codes"]
    assert "BGM_MASKED_OR_SYNTH_THIN" in rep["issue_codes"]
    assert rep["metrics"]["bgm_dropouts_count"] == 0
    assert rep["metrics"]["bgm_masked_spans_count"] >= 5

    # Newly remastered v2 receipt passes cleanly with zero duplicate evidence files,
    # while v2 breakdown cuts AUDIO_CUT_BACKGROUND_JUMP <= 3.0 dB and 0 BGM dropouts!
    v2_bd_path = proj_dir / "06_qa_reports" / "blackbox_audit" / "rea_video_breakdown" / "breakdown.json"
    if old_receipt_path.is_file() and v2_bd_path.is_file():
        v2_ver = verify_inspection_proof_receipt(old_receipt_path)
        assert v2_ver["ok"] is True
        assert "DUPLICATE_INSPECTION_EVIDENCE" not in v2_ver["issue_codes"]
        v2_rep = audit_from_rea_video_breakdown(v2_bd_path, contract=contract)
        assert v2_rep["status"] != "FAIL"
        assert "AUDIO_CUT_BACKGROUND_JUMP" not in v2_rep["issue_codes"]
        assert v2_rep["metrics"]["cut_background_jump_db"] <= 3.0
        assert v2_rep["metrics"]["bgm_dropouts_count"] == 0
