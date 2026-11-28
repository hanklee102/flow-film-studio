"""Phase 10 & Final Acceptance Challenge — Systemic Remediation Regression Suite.

100% offline, deterministic synthetic FFmpeg fixtures (zero paid AI model calls).
Tests contracts, state machine, artifact registry, dialogue timing, EDL engine,
provider adapters, 11-gate CentralQAEngine, independent ReleaseManager, Server API,
CLI, UI release-state wiring, and read-only historical failure reproduction.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from pathlib import Path
import subprocess
from typing import Any

import pytest
from starlette.testclient import TestClient

import main as cli_main
from studio.artifact_registry import (
    ArtifactRegistry,
    ArtifactRegistryError,
    UnverifiedArtifactPromotionError,
    compute_sha256,
    inspect_media_file,
)
from studio.db import DB
from studio.dialogue_timing import analyze_dialogue_feasibility, normalize_dialogue_text, verify_dialogue_against_asr
from studio.edl_engine import (
    PauseSpan,
    ShotMediaTimingInput,
    build_edl_from_contract,
    generate_subtitles_from_edl,
    validate_subtitles_against_edl,
)
from studio.events import EventHub
from studio.film_service import FilmStudioService
from studio.master_validator import validate_final_master
from studio.orchestrator import (
    IllegalStateTransitionError,
    ProductionOrchestrator,
    ProductionState,
)
from studio.postprod import _popen_kwargs, assemble_from_edl, find_ffmpeg
from studio.production_contract import (
    AudioDeliverySpec,
    CharacterSpec,
    DialogueLineSpec,
    EditorialConstraints,
    ProductionContract,
    PropSpec,
    QAPolicy,
    ResolutionSpec,
    SceneSpec,
    ShotContractSpec,
    compute_screenplay_hash,
    import_legacy_story_bible,
    render_validation_report,
    seconds_to_frames,
    validate_contract,
)
from studio.provider_adapters import (
    ProviderGenerationRequest,
    ProviderSwitchingForbiddenError,
    SyntheticLocalProviderAdapter,
    verify_cloud_subagent_report,
)
from studio.qa_engine import CentralQAEngine
from studio.release_manager import ReleaseBlockedError, ReleaseManager
from studio.server import create_app


# ---------------------------------------------------------------------------
# Deterministic Synthetic Contract & Media Builders (Zero Paid API Calls)
# ---------------------------------------------------------------------------


def _build_contract(
    *,
    production_id: str = "prod_test_240s",
    target_sec: float = 240.0,
    shot_durations_sec: list[float] | None = None,
    declared_budget_sec: float | None = None,
    dialogue_lines_per_shot: dict[int, list[tuple[str, str]]] | None = None,
    fps_num: int = 24,
    fps_den: int = 1,
    width: int = 640,
    height: int = 360,
    tolerance_frames: int = 24,
    require_soundtrack: bool = True,
    extra_speakers: dict[str, CharacterSpec] | None = None,
) -> ProductionContract:
    shot_durs = shot_durations_sec if shot_durations_sec is not None else [8.0] * 30
    target_frames = seconds_to_frames(target_sec, fps_num, fps_den)
    declared_frames = (
        seconds_to_frames(declared_budget_sec, fps_num, fps_den)
        if declared_budget_sec is not None
        else None
    )

    chars: dict[str, CharacterSpec] = {
        "ethan": CharacterSpec("ethan", "Ethan Carter", role="groom"),
        "vanessa": CharacterSpec("vanessa", "Vanessa Reed", role="bride"),
        "sarah": CharacterSpec("sarah", "Sarah Jenkins", role="attorney"),
    }
    if extra_speakers:
        chars.update(extra_speakers)

    props = {
        "necklace": PropSpec("necklace", "Heirloom Necklace", required=False),
    }
    scenes = [
        SceneSpec("scene_01", 1, "The Secret"),
        SceneSpec("scene_02", 2, "The Altar"),
    ]

    shots: list[ShotContractSpec] = []
    manifest: list[DialogueLineSpec] = []
    order = 0

    for idx, dur_s in enumerate(shot_durs, start=1):
        sh_id = f"shot_{idx:02d}"
        sc_id = "scene_01" if idx <= max(1, len(shot_durs) // 2) else "scene_02"
        lines_spec = (dialogue_lines_per_shot or {}).get(
            idx,
            [("ethan" if idx % 2 else "vanessa", f"Line number {idx} spoken clearly on cue.")],
        )
        line_ids: list[str] = []
        used_chars: list[str] = []
        for spk, txt in lines_spec:
            order += 1
            lid = f"L{order:03d}_{sh_id}"
            line_ids.append(lid)
            if spk not in used_chars and spk in chars:
                used_chars.append(spk)
            manifest.append(
                DialogueLineSpec(
                    line_id=lid,
                    scene_id=sc_id,
                    shot_id=sh_id,
                    speaker_id=spk,
                    approved_text=txt,
                    order_index=order,
                )
            )
        shots.append(
            ShotContractSpec(
                shot_id=sh_id,
                shot_num=idx,
                scene_id=sc_id,
                planned_duration_frames=seconds_to_frames(dur_s, fps_num, fps_den),
                character_ids=tuple(used_chars or ["ethan"]),
                dialogue_line_ids=tuple(line_ids),
                action=f"Dramatic beat for shot {idx}",
            )
        )

    return ProductionContract(
        production_id=production_id,
        title="Deterministic Test Film",
        screenplay_version="1.0.0",
        screenplay_hash=compute_screenplay_hash(manifest),
        approved_dialogue_manifest=manifest,
        target_duration_frames=target_frames,
        fps_num=fps_num,
        fps_den=fps_den,
        duration_tolerance_frames=tolerance_frames,
        resolution=ResolutionSpec(width=width, height=height, aspect_ratio="16:9"),
        audio_delivery_spec=AudioDeliverySpec(
            sample_rate=48000,
            channels=2,
            target_lufs=-16.0,
            lufs_tolerance=1.5,
            max_true_peak_dbtp=-1.5,
            require_soundtrack=require_soundtrack,
        ),
        character_registry=chars,
        prop_registry=props,
        scene_registry=scenes,
        shots=shots,
        editorial_constraints=EditorialConstraints(),
        qa_policy=QAPolicy(duration_tolerance_frames=tolerance_frames),
        approval_status="DRAFT",
        declared_budget_frames=declared_frames,
    )


def _make_synthetic_mp4(
    path: Path,
    *,
    duration_sec: float,
    width: int = 640,
    height: int = 360,
    fps: int = 24,
    lufs_amp: float = 0.16,
    audio_offset_sec: float = 0.0,
) -> Path:
    ff = find_ffmpeg()
    path.parent.mkdir(parents=True, exist_ok=True)
    aud_dur = max(0.2, duration_sec + audio_offset_sec)
    cmd = [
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
        f"sine=frequency=330:sample_rate=48000:duration={aud_dur:.6f}",
        "-af",
        f"volume={lufs_amp},aformat=sample_rates=48000:channel_layouts=stereo",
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
        "-b:a",
        "128k",
        str(path),
    ]
    subprocess.run(cmd, check=True, timeout=60, **_popen_kwargs())
    return path


# ---------------------------------------------------------------------------
# 1–3. Contract Budget & Planning Tests (240s valid, 244s invalid, 248s invalid)
# ---------------------------------------------------------------------------


def test_01_valid_240_second_plan_passes_contract_and_feasibility() -> None:
    contract = _build_contract(target_sec=240.0, shot_durations_sec=[8.0] * 30, declared_budget_sec=240.0)
    assert contract.target_duration_frames == 5760
    rep = validate_contract(contract)
    assert rep.valid is True
    assert rep.status == "PASS"
    assert rep.total_planned_shot_frames == 5760
    feas = analyze_dialogue_feasibility(contract)
    assert feas.status == "PASS"
    md = render_validation_report(rep)
    assert "5760 frames" in md


def test_02_invalid_244_second_shot_budget_is_blocked() -> None:
    # Reproduces 29 x 8s + 2 x 6s = 244s against 240s target
    contract = _build_contract(target_sec=240.0, shot_durations_sec=[8.0] * 29 + [6.0, 6.0])
    rep = validate_contract(contract)
    assert rep.valid is False
    assert rep.status == "FAIL"
    assert any(i.code == "SHOT_SUM_MISMATCH" for i in rep.issues)


def test_03_invalid_248_second_story_bible_budget_is_blocked() -> None:
    # Reproduces declared budget.total_sec = 248 vs 240s target
    contract = _build_contract(
        target_sec=240.0,
        shot_durations_sec=[8.0] * 30,
        declared_budget_sec=248.0,
    )
    rep = validate_contract(contract)
    assert rep.valid is False
    assert any(i.code == "DECLARED_BUDGET_MISMATCH" for i in rep.issues)
    assert any(i.code == "BUDGET_VS_SHOT_SUM_MISMATCH" for i in rep.issues)


def test_04_unauthorized_screenplay_modification_detected() -> None:
    contract = _build_contract(target_sec=16.0, shot_durations_sec=[8.0, 8.0])
    assert validate_contract(contract).valid is True
    # Mutate dialogue without re-approving screenplay_hash
    orig = contract.approved_dialogue_manifest[0]
    contract.approved_dialogue_manifest[0] = DialogueLineSpec(
        line_id=orig.line_id,
        scene_id=orig.scene_id,
        shot_id=orig.shot_id,
        speaker_id=orig.speaker_id,
        approved_text="Silently altered unauthorized dialogue!",
        order_index=orig.order_index,
    )
    rep = validate_contract(contract)
    assert rep.valid is False
    assert any(i.code == "UNAUTHORIZED_SCREENPLAY_MODIFICATION" for i in rep.issues)


# ---------------------------------------------------------------------------
# 4. 274-Second Invalid Final Render Rejected (Both ReleaseManager & master_validator)
# ---------------------------------------------------------------------------


def test_05_274_second_invalid_final_render_is_rejected(tmp_path: Path) -> None:
    # Use fast short-scale equivalent AND exact 274s contract check via real FFmpeg 274s low-res ultrafast clip
    # Even better: generate a real 274.0s ultra-low-res 64x64 24fps clip? No, resolution check needs exact res.
    # Generating a 640x360 24fps 274s ultrafast clip is too slow for unit tests (~4s), let's test BOTH:
    # (a) Real 14s master vs 10s contract (exact frame breach), AND
    # (b) Real 274.0s container via stream-copied looped 10s clip (takes <0.3 seconds with FFmpeg -stream_loop!)
    base_10s = _make_synthetic_mp4(tmp_path / "base_10s.mp4", duration_sec=10.0)
    base_4s = _make_synthetic_mp4(tmp_path / "base_4s.mp4", duration_sec=4.0)
    concat_txt = tmp_path / "cat274.txt"
    lines = [f"file '{base_10s.resolve().as_posix()}'" for _ in range(27)] + [
        f"file '{base_4s.resolve().as_posix()}'"
    ]
    concat_txt.write_text("\n".join(lines) + "\n", encoding="utf-8")
    master_274 = tmp_path / "MASTER_274s.mp4"
    subprocess.run(
        [find_ffmpeg(), "-y", "-hide_banner", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(concat_txt), "-c", "copy", str(master_274)],
        check=True,
        timeout=30,
        **_popen_kwargs(),
    )

    probe = inspect_media_file(master_274, fps_num=24, fps_den=1)
    assert probe["ok"] is True
    assert abs(probe["actual_duration_frames"] - 6576) <= 2  # 274s @ 24fps

    contract = _build_contract(target_sec=240.0, shot_durations_sec=[8.0] * 30)
    qa = CentralQAEngine()
    g11 = qa.gate_11_final_release_conformance(contract, master_274)
    assert g11.status == "FAIL"
    assert g11.blocks_release is True
    assert g11.measured_metrics["delta_frames"] >= 800

    # Also verify legacy studio/master_validator.py no longer lets 274s slip through its old 20% (48s) loophole!
    v3_rep = validate_final_master(
        master_274,
        expected_plan={"expected_duration_sec": 240.0},
        check_black_silence=False,
        check_decode=False,
    )
    assert v3_rep["checks"]["duration_vs_plan"]["passed"] is False
    assert v3_rep["passed"] is False


# ---------------------------------------------------------------------------
# 5, 9, 10. 10s Clip vs 8s Plan, Dramatic Pause Protection, Technical Padding Trim
# ---------------------------------------------------------------------------


def test_06_ten_second_clip_trims_only_technical_padding_to_hit_8s_plan(tmp_path: Path) -> None:
    contract = _build_contract(target_sec=8.0, shot_durations_sec=[8.0], tolerance_frames=2)
    reg = ArtifactRegistry(tmp_path / "reg.json")
    clip_10s = _make_synthetic_mp4(tmp_path / "shot_01_10s.mp4", duration_sec=10.0)
    rec = reg.ingest_and_verify_media(
        production_id=contract.production_id,
        artifact_type="video_clip",
        local_path=clip_10s,
        shot_id="shot_01",
        expected_duration_frames=192,
    )
    rec = reg.promote_artifact(rec.artifact_id)

    # Speech sits from frame 24 (1.0s) to frame 192 (8.0s); frames 0..24 and 192..240 are pure technical padding
    timing = {
        "shot_01": ShotMediaTimingInput(
            shot_id="shot_01",
            asset=rec,
            speech_start_frame=24,
            speech_end_frame=192,
            pauses=[
                PauseSpan(0, 20, "TECHNICAL_PADDING", "pre_roll_silence"),
                PauseSpan(196, 240, "TECHNICAL_PADDING", "post_roll_silence"),
            ],
        )
    }
    edl = build_edl_from_contract(contract, timing)
    assert edl.verify_signature() is True
    assert edl.feasibility is not None
    assert edl.feasibility.status == "PASS"
    assert edl.total_duration_frames == 192  # Exact 8.0s = 192 frames!
    pic_item = edl.tracks["picture"].items[0]
    # Speech window [24..192] completely preserved!
    assert pic_item.source_in_frame <= 24
    assert pic_item.source_out_frame >= 192
    assert edl.feasibility.technical_padding_trimmed_frames == 48


def test_07_intentional_two_second_dramatic_pause_is_preserved_and_triggers_review_if_over_target(tmp_path: Path) -> None:
    # Target is 8.0s (192f), clip is 10.0s (240f), speech 0..190 + INTENTIONAL 2.0s dramatic pause 190..238!
    contract = _build_contract(target_sec=8.0, shot_durations_sec=[8.0], tolerance_frames=2)
    reg = ArtifactRegistry(tmp_path / "reg.json")
    clip_10s = _make_synthetic_mp4(tmp_path / "shot_01_pause.mp4", duration_sec=10.0)
    rec = reg.ingest_and_verify_media(
        production_id=contract.production_id,
        artifact_type="video_clip",
        local_path=clip_10s,
        shot_id="shot_01",
        expected_duration_frames=192,
    )
    rec = reg.promote_artifact(rec.artifact_id)

    timing = {
        "shot_01": ShotMediaTimingInput(
            shot_id="shot_01",
            asset=rec,
            speech_start_frame=0,
            speech_end_frame=190,
            pauses=[
                PauseSpan(190, 238, "DRAMATIC_PAUSE", "The chapel falls silent (2.0s intentional pause)"),
            ],
        )
    }
    edl = build_edl_from_contract(contract, timing)
    pic_item = edl.tracks["picture"].items[0]
    # Dramatic pause MUST NOT be deleted to force 8.0s!
    assert pic_item.source_out_frame >= 238
    assert edl.feasibility is not None
    assert edl.feasibility.protected_pause_frames_preserved == 48
    assert edl.feasibility.status == "REVIEW_REQUIRED"


# ---------------------------------------------------------------------------
# 6, 7, 8. Missing Dialogue, Duplicate Dialogue, Incorrect Speaker Reference
# ---------------------------------------------------------------------------


def test_08_missing_required_dialogue_line_fails_qa05() -> None:
    contract = _build_contract(
        target_sec=8.0,
        shot_durations_sec=[8.0],
        dialogue_lines_per_shot={
            1: [
                ("ethan", "Sarah, bring the documents to the chapel. All of them."),
                ("ethan", "And don't tell anyone."),
            ]
        },
    )
    # Reproduce Shot 05 historical failure: second line dropped!
    asr = {
        "shot_01": {
            "spoken_text": "Sarah bring the documents to the chapel, all of them.",
            "confidence": 0.92,
        }
    }
    rep = verify_dialogue_against_asr(contract.approved_dialogue_manifest, asr, policy=contract.qa_policy)
    assert rep.status == "FAIL"
    assert len(rep.missing_line_ids) == 1
    assert rep.missing_line_ids[0].startswith("L002")

    qa = CentralQAEngine()
    g5 = qa.gate_05_dialogue_coverage(contract, asr)
    assert g5.status == "FAIL"
    assert g5.blocks_release is True


def test_09_duplicate_dialogue_line_fails_qa05() -> None:
    contract = _build_contract(
        target_sec=8.0,
        shot_durations_sec=[8.0],
        dialogue_lines_per_shot={1: [("ethan", "Thank you, both of you.")]},
    )
    asr = {
        "shot_01": {
            "spoken_text": "Thank you both of you. Thank you both of you.",
            "confidence": 0.95,
        }
    }
    rep = verify_dialogue_against_asr(contract.approved_dialogue_manifest, asr, policy=contract.qa_policy)
    assert rep.status == "FAIL"
    assert len(rep.duplicate_line_ids) == 1


def test_10_incorrect_speaker_reference_fails_contract_and_qa() -> None:
    contract = _build_contract(
        target_sec=8.0,
        shot_durations_sec=[8.0],
        dialogue_lines_per_shot={1: [("ghost_character", "Who am I?")]},
    )
    rep = validate_contract(contract)
    assert rep.valid is False
    assert any(i.code == "INVALID_SPEAKER_REF" for i in rep.issues)

    qa = CentralQAEngine()
    assert qa.gate_03_registry_integrity(contract).status == "FAIL"
    assert qa.gate_05_dialogue_coverage(contract, {"shot_01": {"spoken_text": "Who am I?"}}).status == "FAIL"


def test_11_uncertain_asr_triggers_review_required() -> None:
    contract = _build_contract(
        target_sec=8.0,
        shot_durations_sec=[8.0],
        dialogue_lines_per_shot={1: [("ethan", "Bring the documents to the chapel.")]},
    )
    asr = {
        "shot_01": {
            "spoken_text": "Bring the documents to the chapel.",
            "confidence": 0.42,  # below min_asr_confidence=0.65
        }
    }
    rep = verify_dialogue_against_asr(contract.approved_dialogue_manifest, asr, policy=contract.qa_policy)
    assert rep.status == "REVIEW_REQUIRED"
    assert len(rep.review_line_ids) == 1


# ---------------------------------------------------------------------------
# 11, 12, 13, 14. Missing Soundtrack, Bad Subtitles, Missing/Corrupt Media
# ---------------------------------------------------------------------------


def test_12_missing_soundtrack_and_bad_subtitles_block_release(tmp_path: Path) -> None:
    contract = _build_contract(target_sec=8.0, shot_durations_sec=[8.0], require_soundtrack=True)
    reg = ArtifactRegistry(tmp_path / "reg.json")
    clip = _make_synthetic_mp4(tmp_path / "shot_01.mp4", duration_sec=8.0)
    rec = reg.promote_artifact(
        reg.ingest_and_verify_media(
            production_id=contract.production_id,
            artifact_type="video_clip",
            local_path=clip,
            shot_id="shot_01",
            expected_duration_frames=192,
        ).artifact_id
    )
    edl = build_edl_from_contract(contract, {"shot_01": ShotMediaTimingInput("shot_01", rec)})

    # Bad SRT: cue extends past 8s master (e.g. 00:00:15,000) & non-monotonic!
    bad_srt = tmp_path / "bad.srt"
    bad_srt.write_text(
        "1\n00:00:05,000 --> 00:00:15,000\nLine number 1 spoken clearly on cue.\n\n"
        "2\n00:00:02,000 --> 00:00:03,000\nOut of order.\n",
        encoding="utf-8",
    )
    sub_val = validate_subtitles_against_edl(bad_srt, edl, contract)
    assert sub_val["ok"] is False

    qa = CentralQAEngine()
    g7 = qa.gate_07_audio_quality(contract, clip, soundtrack_present=False)
    assert g7.status == "FAIL"
    assert any("missing_required_soundtrack_mix" in r for r in g7.recommended_remediation)

    g9 = qa.gate_09_subtitle_alignment(contract, edl, bad_srt)
    assert g9.status == "FAIL"


def test_13_missing_assets_and_corrupted_media_cannot_be_promoted(tmp_path: Path) -> None:
    contract = _build_contract(target_sec=16.0, shot_durations_sec=[8.0, 8.0])
    reg = ArtifactRegistry(tmp_path / "reg.json")

    corrupt_file = tmp_path / "shot_01_corrupt.mp4"
    corrupt_file.write_bytes(b"CORRUPTED_GARBAGE_BYTES_NOT_MP4")

    rec = reg.ingest_and_verify_media(
        production_id=contract.production_id,
        artifact_type="video_clip",
        local_path=corrupt_file,
        shot_id="shot_01",
        expected_duration_frames=192,
    )
    assert rec.validation_status == "REJECTED"

    with pytest.raises(UnverifiedArtifactPromotionError):
        reg.promote_artifact(rec.artifact_id)

    # Also test unverified cloud artifact cannot be promoted
    unver = reg.register(
        production_id=contract.production_id,
        artifact_type="video_clip",
        path_or_uri="https://muse.ai/fake_remote.mp4",
        shot_id="shot_02",
        generator_provider="muse_ai",
    )
    assert unver.validation_status == "UNVERIFIED"
    with pytest.raises(UnverifiedArtifactPromotionError):
        reg.promote_artifact(unver.artifact_id)

    qa = CentralQAEngine()
    g4 = qa.gate_04_source_media_integrity(contract, reg)
    assert g4.status == "FAIL"


# ---------------------------------------------------------------------------
# 15. Cloud Subagent Falsely Reporting Success Cannot Release Film
# ---------------------------------------------------------------------------


def test_14_cloud_subagent_false_success_cannot_bypass_release_manager(tmp_path: Path) -> None:
    contract = _build_contract(target_sec=8.0, shot_durations_sec=[8.0], tolerance_frames=6)
    reg = ArtifactRegistry(tmp_path / "reg.json")
    clip_12s = _make_synthetic_mp4(tmp_path / "bad_master_12s.mp4", duration_sec=12.0)

    # Subagent falsely claims COMPLETED / SUCCESS on a 12s master when target is 8s!
    false_subagent_report = {
        "status": "COMPLETED",
        "local_path": str(clip_12s),
        "sha256": compute_sha256(clip_12s),
        "edl_signature": "forged_signature",
        "message": "Master finished, a touch over 8 seconds!",
    }

    ver = verify_cloud_subagent_report(false_subagent_report, contract, local_master_path=clip_12s, edl_signature="real_sig")
    assert ver.trusted is False
    assert ver.status == "REJECTED"
    assert any("runtime_breach" in d for d in ver.discrepancies)
    assert any("edl_signature_mismatch" in d for d in ver.discrepancies)

    rm = ReleaseManager()
    decision = rm.evaluate_release(
        contract=contract,
        registry=reg,
        edl=None,
        master_path=clip_12s,
        cloud_subagent_report=false_subagent_report,
    )
    assert decision.approved is False
    assert decision.release_status in ("FAILED", "BLOCKED")
    with pytest.raises(ReleaseBlockedError):
        rm.assert_release_approved(decision)


# ---------------------------------------------------------------------------
# 16, 17, 18. Orchestrator State Jumps, Interrupt/Resume, No Duplicate Approved Assets
# ---------------------------------------------------------------------------


def test_15_orchestrator_forbids_illegal_jumps_supports_resume_and_no_duplicate_approved(tmp_path: Path) -> None:
    contract = _build_contract(target_sec=12.0, shot_durations_sec=[4.0, 4.0, 4.0], tolerance_frames=6)
    orch = ProductionOrchestrator(tmp_path / "ws")
    orch.initialize_production(contract)

    # Illegal jump DRAFT -> RELEASE_APPROVED must be rejected!
    with pytest.raises(IllegalStateTransitionError):
        orch.transition(ProductionState.RELEASE_APPROVED, triggering_component="rogue_agent")

    orch.approve_script(contract)
    plan_res = orch.validate_plan(contract)
    assert plan_res["ok"] is True
    assert orch.state == ProductionState.PLAN_VALIDATED

    # Simulate shot_02 failing permanently on run 1 (interrupting job after shot_01 succeeds)
    adapter_fail = SyntheticLocalProviderAdapter(
        fail_attempts_before_success={"shot_02": 5},
    )
    gen_res1 = orch.generate_assets(contract, adapter_fail, max_retries=1)
    assert gen_res1["ok"] is False
    assert orch.state == ProductionState.FAILED
    assert "shot_02" in gen_res1["failed_shots"]

    # Promote shot_01 (which succeeded) to simulate partial approved progress prior to crash/resume
    s1_ver = orch.registry.list_artifacts(production_id=contract.production_id, shot_id="shot_01", validation_status="VERIFIED")
    assert len(s1_ver) == 1
    s1_approved = orch.registry.promote_artifact(s1_ver[0].artifact_id)

    # Resume with a NEW orchestrator instance reading the persistent checkpoint!
    orch_resumed = ProductionOrchestrator(tmp_path / "ws")
    assert orch_resumed.state == ProductionState.FAILED
    adapter_recover = SyntheticLocalProviderAdapter(
        fail_attempts_before_success={"shot_02": 1},  # transient failure once, then succeeds on retry!
    )
    gen_res2 = orch_resumed.generate_assets(contract, adapter_recover, max_retries=2)
    assert gen_res2["ok"] is True

    # Verify shot_01 was NOT regenerated or duplicated!
    shot1_calls = [c for c in adapter_recover.call_log if c["shot_id"] == "shot_01"]
    assert len(shot1_calls) == 0
    assert orch_resumed.registry.get_approved_for_shot(contract.production_id, "shot_01").artifact_id == s1_approved.artifact_id

    # Verify provider switching guard
    with pytest.raises(ProviderSwitchingForbiddenError):
        adapter_recover.enforce_no_silent_switch(
            ProviderGenerationRequest(
                request_id="r1",
                production_id=contract.production_id,
                shot_id="shot_01",
                prompt_text="x",
                expected_duration_frames=96,
                requested_provider="muse_ai",
            )
        )

    # Validate & promote remaining assets; verify NO duplicate APPROVED assets even if retried!
    asr_ok = {
        sh.shot_id: {
            "spoken_text": " ".join(l.approved_text for l in contract.approved_dialogue_manifest if l.shot_id == sh.shot_id),
            "confidence": 0.96,
        }
        for sh in contract.shots
    }
    val_res = orch_resumed.validate_and_promote_assets(contract, asr_by_shot=asr_ok)
    assert val_res["ok"] is True
    assert orch_resumed.state == ProductionState.ASSETS_VALIDATED
    for sh in contract.shots:
        approved_list = orch_resumed.registry.list_artifacts(
            production_id=contract.production_id,
            shot_id=sh.shot_id,
            artifact_type="video_clip",
            validation_status="APPROVED",
        )
        assert len(approved_list) == 1

    # Attempting to promote another artifact for shot_01 without explicit replace must raise ArtifactRegistryError
    extra = orch_resumed.registry.ingest_and_verify_media(
        production_id=contract.production_id,
        artifact_type="video_clip",
        local_path=s1_approved.path_or_uri,
        shot_id="shot_01",
    )
    with pytest.raises(ArtifactRegistryError):
        orch_resumed.registry.promote_artifact(extra.artifact_id)


# ---------------------------------------------------------------------------
# 19 & Full End-to-End Compliant Render -> RELEASE_APPROVED
# ---------------------------------------------------------------------------


def test_16_end_to_end_compliant_edl_render_and_release_approved(tmp_path: Path) -> None:
    """Full pipeline: 10s raw clip with 2s technical padding + 2s dramatic pause -> compliant 12s master RELEASE_APPROVED."""
    contract = _build_contract(
        production_id="prod_e2e_ok",
        target_sec=12.0,  # 288 frames @ 24fps
        shot_durations_sec=[6.0, 6.0],  # 144f + 144f = 288f
        declared_budget_sec=12.0,
        dialogue_lines_per_shot={
            1: [("ethan", "Are you ready for the truth?")],
            2: [("vanessa", "I never meant to hurt you.")],
        },
        tolerance_frames=6,
        require_soundtrack=True,
    )
    orch = ProductionOrchestrator(tmp_path / "e2e_ws")
    orch.initialize_production(contract)
    orch.approve_script(contract)
    assert orch.validate_plan(contract)["ok"] is True

    # Shot 01 generates at 8.0s (192f) instead of planned 6.0s (144f), with 48f pure technical tail padding!
    # Shot 02 generates at exact 6.0s (144f) with an intentional 2.0s (48f) dramatic pause preserved!
    adapter = SyntheticLocalProviderAdapter(
        duration_overrides_frames={"shot_01": 192, "shot_02": 144},
    )
    assert orch.generate_assets(contract, adapter)["ok"] is True

    asr_ok = {
        "shot_01": {"spoken_text": "Are you ready for the truth?", "confidence": 0.95},
        "shot_02": {"spoken_text": "I never meant to hurt you.", "confidence": 0.94},
    }
    assert orch.validate_and_promote_assets(contract, asr_by_shot=asr_ok)["ok"] is True

    s1_rec = orch.registry.get_approved_for_shot(contract.production_id, "shot_01")
    s2_rec = orch.registry.get_approved_for_shot(contract.production_id, "shot_02")
    assert s1_rec is not None and s2_rec is not None

    timing_inputs = {
        "shot_01": ShotMediaTimingInput(
            shot_id="shot_01",
            asset=s1_rec,
            speech_start_frame=4,
            speech_end_frame=138,
            pauses=[PauseSpan(144, 192, "TECHNICAL_PADDING", "trailing_pad")],
        ),
        "shot_02": ShotMediaTimingInput(
            shot_id="shot_02",
            asset=s2_rec,
            speech_start_frame=4,
            speech_end_frame=92,
            pauses=[PauseSpan(92, 140, "DRAMATIC_PAUSE", "2.0s_intentional_beat")],
        ),
    }
    edl, tl_res = orch.build_timeline(contract, timing_inputs=timing_inputs)
    assert tl_res["ok"] is True
    assert edl.total_duration_frames == 288  # Exact 12.0s!
    assert edl.feasibility is not None
    assert edl.feasibility.technical_padding_trimmed_frames == 48
    assert edl.feasibility.protected_pause_frames_preserved == 48

    render_res = orch.render_master(contract, edl)
    assert Path(render_res["master_path"]).is_file()
    assert Path(render_res["srt_path"]).is_file()
    assert render_res["soundtrack_mixed"] is True
    assert render_res["subtitle_validation"]["ok"] is True

    decision = orch.evaluate_and_release(
        contract,
        edl,
        asr_by_shot=asr_ok,
        visual_scores={"shot_01": 0.90, "shot_02": 0.88},
        soundtrack_present=render_res["soundtrack_mixed"],
    )
    assert decision.approved is True, f"Release blocked unexpectedly: {decision.blocking_reasons}"
    assert decision.release_status == "RELEASE_APPROVED"
    assert orch.state == ProductionState.RELEASE_APPROVED
    assert orch.release_manager.assert_release_approved(decision).approved is True


# ---------------------------------------------------------------------------
# 20. Server API, CLI & UI Parity + Legacy Compatibility + Historical Dry-Run
# ---------------------------------------------------------------------------


def test_17_legacy_valid_project_loads_and_validates() -> None:
    legacy_bible = {
        "title": "Legacy Short",
        "slug": "legacy_short",
        "aspect_ratio": "16:9",
        "budget": {"minutes": 0.2, "shot_sec": 6, "total_sec": 12, "shot_count": 2},
        "characters": [{"id": "alice", "name": "Alice"}],
        "scenes": [{"scene_num": 1, "title": "Opening"}],
        "shots": [
            {"shot_num": 1, "scene_num": 1, "duration_sec": 6, "characters": ["alice"], "lines": [{"speaker": "Alice", "text": "Hello world."}]},
            {"shot_num": 2, "scene_num": 1, "duration_sec": 6, "characters": ["alice"], "lines": [{"speaker": "Alice", "text": "Goodbye world."}]},
        ],
    }
    contract = import_legacy_story_bible(legacy_bible)
    rep = validate_contract(contract)
    assert rep.valid is True
    assert contract.target_duration_frames == 288


def test_18_server_api_cli_and_dashboard_report_identical_release_state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FLOW_STUDIO_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("FLOW_STUDIO_OUTPUT_DIR", str(tmp_path / "output"))
    import studio.config as cfg_mod

    monkeypatch.setattr(cfg_mod, "OUTPUT_DIR", tmp_path / "output")

    db = DB(tmp_path / "data" / "test.db")
    hub = EventHub()
    film_svc = FilmStudioService(db=db, flow=None, hub=hub)
    app = create_app(db=db, film_service=film_svc)
    client = TestClient(app)

    # Create a film with 240s target but an invalid 248s story bible budget
    bad_bible = {
        "title": "Parity Test Film",
        "slug": "parity_test",
        "aspect_ratio": "16:9",
        "budget": {"minutes": 4.0, "shot_sec": 8, "total_sec": 248, "shot_count": 31},
        "characters": [{"id": "ethan", "name": "Ethan"}],
        "scenes": [{"scene_num": 1, "title": "S1"}],
        "shots": [
            {"shot_num": i, "scene_num": 1, "duration_sec": 6 if i in (4, 5) else 8, "characters": ["ethan"], "lines": [{"speaker": "Ethan", "text": f"Shot {i}."}]}
            for i in range(1, 32)
        ],
    }
    # 1. API contract validation rejects 244s/248s contradiction (HTTP 422)
    r_val = client.post("/api/v4/contracts/validate", json={"story_bible": bad_bible})
    assert r_val.status_code == 422
    assert r_val.json()["ok"] is False

    # 2. CLI --validate-contract returns exit code 2 on the exact same bible
    bible_file = tmp_path / "bad_bible.json"
    bible_file.write_text(json.dumps(bad_bible), encoding="utf-8")
    assert cli_main.main(["--validate-contract", str(bible_file)]) == 2

    # 3. Create film in DB and evaluate release with missing/non-compliant master -> API returns HTTP 422 & FAILED/BLOCKED
    created = film_svc.create("Parity Test Film", settings={"minutes": 4.0, "target_duration_sec": 240.0})
    fid = int(created["id"])
    db.update_film(fid, bible=bad_bible)

    r_eval = client.post(f"/api/v3/films/{fid}/evaluate-release", json={})
    assert r_eval.status_code == 422
    eval_data = r_eval.json()
    assert eval_data["approved"] is False
    assert eval_data["release_status"] in ("FAILED", "BLOCKED")

    # 4. /release-status endpoint and /api/film/{id} (Dashboard) report the EXACT same release state!
    r_st = client.get(f"/api/v3/films/{fid}/release-status")
    assert r_st.status_code == 200
    assert r_st.json()["release_status"] == eval_data["release_status"]

    r_dash = client.get(f"/api/film/{fid}")
    assert r_dash.status_code == 200
    assert r_dash.json()["release_status"] == eval_data["release_status"]

    # 5. Verify Web UI app.js renders the exact #fmReleaseQaBadge hook wired to release_status
    app_js = Path("studio/web/app.js").read_text(encoding="utf-8")
    assert "fmReleaseQaBadge" in app_js
    assert "/api/v3/films/${FM.cur}/evaluate-release" in app_js


def test_19_historical_last_wedding_gift_dry_run_reproduces_and_blocks_all_defects() -> None:
    """Read-only controlled dry-run against actual historical story_bible.json (never mutates historical files)."""
    bible_path = Path("output/the_last_wedding_gift/story_bible.json")
    if not bible_path.is_file():
        pytest.skip("Historical story_bible.json not present in workspace")

    before_hash = compute_sha256(bible_path)
    contract = import_legacy_story_bible(bible_path)
    rep = validate_contract(contract)

    # 1. Blocks 244s/248s planning contradiction against 240s target
    assert rep.valid is False
    codes = {i.code for i in rep.issues}
    assert "DECLARED_BUDGET_MISMATCH" in codes  # 248s != 240s
    assert "SHOT_SUM_MISMATCH" in codes  # 244s != 240s

    # 2. Flags impossible dialogue density (760 words / 240s = 190 WPM + Shot 25 40w/8s = 300 WPM)
    feas = analyze_dialogue_feasibility(contract)
    assert feas.status == "FAIL"
    assert feas.total_words == 760
    assert any(s.shot_id == "shot_25" for s in feas.impossible_shots)

    # 3. Historical audit & story_bible remain 100% untouched!
    assert compute_sha256(bible_path) == before_hash


def test_20_normalize_dialogue_text_cardinal_digits() -> None:
    assert normalize_dialogue_text("It's in another state for 12 months.") == normalize_dialogue_text(
        "It's in another state for twelve months."
    )
    assert normalize_dialogue_text("11 months") != normalize_dialogue_text("twelve months")


def test_21_verify_dialogue_sibling_substring_not_false_duplicate() -> None:
    lines = [
        DialogueLineSpec(
            line_id="DL119",
            scene_id="scene_10",
            shot_id="SC10_SH049B",
            speaker_id="EMILY",
            approved_text="Yes.",
            order_index=1,
        ),
        DialogueLineSpec(
            line_id="DL120",
            scene_id="scene_10",
            shot_id="SC10_SH049B",
            speaker_id="EMILY",
            approved_text="Yes, Michael. Of course I will.",
            order_index=2,
        ),
    ]
    rep_ok = verify_dialogue_against_asr(
        lines,
        {"SC10_SH049B": {"spoken_text": "Yes. Yes, Michael. Of course I will.", "confidence": 0.96}},
    )
    assert rep_ok.status == "PASS"
    assert rep_ok.verified_lines == 2
    assert rep_ok.duplicate_line_ids == []
    assert rep_ok.missing_line_ids == []
    assert rep_ok.order_valid is True

    rep_dup = verify_dialogue_against_asr(
        lines,
        {"SC10_SH049B": {"spoken_text": "Yes. Yes. Yes, Michael. Of course I will.", "confidence": 0.96}},
    )
    assert rep_dup.status == "FAIL"
    assert rep_dup.duplicate_line_ids == ["DL119"]
