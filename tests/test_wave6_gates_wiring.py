"""Wave 6A — Cinema Pipeline Hardening, Governance Gates & End-to-End Wiring Regression Suite.

100% offline deterministic fixtures (zero paid API calls, zero writes to `output/*` or `audit/*`), covering:
1. Bilingual Dramaturgy Audit (`vi` + `en`) & `validate_contract()` integration (`require_extended_production_gates`
   warning mode vs `strict_dramaturgy=True` error mode) while preserving `ProductionContract.contract_hash()`.
2. Governance Hardening & Anti-Self-Approval Guard:
   - `is_automated_actor()` detection across system/bot/agent/antigravity/llm tokens
   - `verify_inspection_proof_receipt()` blocking `DUPLICATE_INSPECTION_NOTES` & `AUTOMATED_SELF_APPROVAL_BLOCKED`
   - `CentralQAEngine.gate_06_visual_continuity()` & `gate_12_blackbox_postmaster_audit()` blocking automated self-overrides
3. `extract_visual_scores_from_atomic_reports()` defaulting to `use_min_similarity=True` so mid/late-clip face drift
   can never be masked by `mean_score`.
4. `hollywood_pipeline._exec_stage_4()` returning `"AUDIT_FINDINGS"` (`ok=False`) when Stage 3 contains unexecuted
   repair actions, and `"PASS"` only when repairs are executed on disk or zero findings exist.
5. `probe_hollywood_arsenal()` including `"LatentSync"` in `offload_recommended_for` on 8GB VRAM GPUs.
6. End-to-end `run_wave5_cinema_preflight_and_master_plan()` and `ProductionOrchestrator` Wave 5 & 5.5 wiring.
"""

from __future__ import annotations

import json
from pathlib import Path
import wave

import cv2
import numpy as np
import pytest
import soundfile as sf

from studio.artifact_registry import ArtifactRecord, ArtifactRegistry
from studio.blackbox_audit import (
    create_inspection_proof_receipt,
    is_automated_actor,
    verify_inspection_proof_receipt,
)
from studio.cinematography import CinematographyDirector
from studio.dialogue_timing import audit_dramaturgy_and_subtext
from studio.edl_engine import EditDecisionList, ShotMediaTimingInput, build_edl_from_contract
from studio.hollywood_arsenal import probe_hollywood_arsenal
from studio.hollywood_pipeline import run_hollywood_audit, run_stage, verify_hollywood_stage_chain
from studio.hollywood_qa import extract_visual_scores_from_atomic_reports
from studio.orchestrator import ProductionOrchestrator, run_wave5_cinema_preflight_and_master_plan
from studio.production_contract import (
    AudioDeliverySpec,
    CharacterSpec,
    DialogueLineSpec,
    ProductionContract,
    QAPolicy,
    ResolutionSpec,
    SceneSpec,
    ShotContractSpec,
    compute_screenplay_hash,
    validate_contract,
)
from studio.qa_engine import CentralQAEngine
from studio.release_manager import ReleaseManager


def _build_bilingual_soap_contract(*, require_extended_gates: bool = False) -> ProductionContract:
    raw_lines = [
        ("MINH_VO", "Ba tháng trước, tôi đã âm thầm mua lại cả tập đoàn để kiểm tra nhân cách của họ."),
        ("VICTOR", "Mày có biết tao là ai không? Ở đây thì hãy biết thân biết phận!"),
        ("MINH", "Tôi chính là chủ tịch thật sự của chuỗi nhà hàng này."),
        ("VICTORIA", "Do you even know who I am? Remember your place!"),
        ("MINH", "I secretly bought this hotel last quarter."),
        ("HANNAH", "Xin hãy bình tĩnh."),
        ("VICTOR", "Bảo vệ đâu, đuổi hắn ra ngoài."),
        ("MINH", "Hãy kiểm tra điện thoại của ông đi."),
        ("MINH_VO", "Giá trị của một con người không nằm ở bộ đồ họ mặc, và sự tôn trọng không thể mua được bằng tiền."),
        ("MINH_VO", "In the end, real respect cannot be bought."),
    ]
    dls: list[DialogueLineSpec] = []
    shots: list[ShotContractSpec] = []
    for idx, (spk, txt) in enumerate(raw_lines, start=1):
        sc_id = f"SC{((idx - 1) // 2) + 1:02d}"
        sh_id = f"{sc_id}_SH{idx:03d}"
        lid = f"L{idx:03d}"
        dls.append(
            DialogueLineSpec(
                line_id=lid,
                scene_id=sc_id,
                shot_id=sh_id,
                speaker_id=spk,
                approved_text=txt,
                order_index=idx,
                planned_speaking_frames=96,
            )
        )
        shots.append(
            ShotContractSpec(
                shot_id=sh_id,
                shot_num=idx,
                scene_id=sc_id,
                planned_duration_frames=144,  # 6.0s metronomic
                character_ids=("MINH", "VICTOR") if "VICTOR" in spk else ("MINH",),
                dialogue_line_ids=(lid,),
                action="Victoria throws red wine splash across his shirt." if idx == 4 else "Daniel drapes his coat over her shoulders.",
            )
        )

    scenes = [
        SceneSpec(scene_id=f"SC{i:02d}", scene_num=i, title=f"Scene {i}", location_id="HALL", target_frames=288)
        for i in range(1, 6)
    ]
    chars = {
        "MINH": CharacterSpec("MINH", "Minh", role="lead", voice_profile="en-US warm baritone"),
        "MINH_VO": CharacterSpec("MINH_VO", "Minh VO", role="vo", voice_profile="en-US warm baritone"),
        "VICTOR": CharacterSpec("VICTOR", "Victor", role="antagonist", voice_profile="en-US bass"),
        "VICTORIA": CharacterSpec("VICTORIA", "Victoria", role="antagonist", voice_profile="en-US alto"),
        "HANNAH": CharacterSpec("HANNAH", "Hannah", role="lead", voice_profile="en-US soprano"),
    }
    return ProductionContract(
        production_id="wave6_bilingual_test",
        title="Wave 6 Bilingual Test",
        screenplay_hash=compute_screenplay_hash(dls),
        approved_dialogue_manifest=dls,
        target_duration_frames=144 * len(shots),
        fps_num=24,
        fps_den=1,
        character_registry=chars,
        scene_registry=scenes,
        shots=shots,
        qa_policy=QAPolicy(require_extended_production_gates=require_extended_gates),
    )


def test_bilingual_dramaturgy_audit_and_validate_contract_hook() -> None:
    # 1. Verify Vietnamese + English regex detection in audit_dramaturgy_and_subtext
    c_default = _build_bilingual_soap_contract(require_extended_gates=False)
    dram = audit_dramaturgy_and_subtext(c_default, strict=False)
    assert dram.status == "REVIEW_REQUIRED"
    assert "EARLY_TWIST_EXPOSITION_LEAK" in dram.issue_codes
    assert "MORALIZING_VO_OVEREXPLANATION" in dram.issue_codes
    assert "ON_THE_NOSE_VILLAIN_CLICHE" in dram.issue_codes
    assert "METRONOMIC_SHOT_DURATION" in dram.issue_codes

    # Verify specific Vietnamese matches were captured
    leak_texts = " | ".join(x["matched"].lower() for x in dram.early_twist_leaks)
    assert "tôi đã âm thầm mua lại" in leak_texts
    assert "chủ tịch thật sự" in leak_texts
    vo_texts = " | ".join(x["matched"].lower() for x in dram.moralizing_vo_lines)
    assert "giá trị của một con người" in vo_texts
    cliche_texts = " | ".join(x["matched"].lower() for x in dram.villain_cliches)
    assert "mày có biết tao là ai không" in cliche_texts

    # 2. When require_extended_production_gates=False and strict_dramaturgy=False, validate_contract stays PASS
    rep_legacy = validate_contract(c_default)
    assert rep_legacy.valid is True
    assert rep_legacy.status == "PASS"

    # 3. When require_extended_production_gates=True, validate_contract emits structured WARNING ContractIssues
    c_ext = _build_bilingual_soap_contract(require_extended_gates=True)
    rep_warn = validate_contract(c_ext)
    assert rep_warn.valid is True
    assert rep_warn.status == "REVIEW_REQUIRED"
    warn_codes = {i.code for i in rep_warn.issues if i.severity == "WARNING"}
    assert "EARLY_TWIST_EXPOSITION_LEAK" in warn_codes
    assert "MORALIZING_VO_OVEREXPLANATION" in warn_codes
    assert "ON_THE_NOSE_VILLAIN_CLICHE" in warn_codes
    assert rep_warn.metrics["dramaturgy_status"] == "REVIEW_REQUIRED"

    # 4. When strict_dramaturgy=True is passed, validate_contract emits ERROR ContractIssues and valid=False
    rep_strict = validate_contract(c_default, strict_dramaturgy=True)
    assert rep_strict.valid is False
    assert rep_strict.status == "FAIL"
    err_codes = {i.code for i in rep_strict.issues if i.severity == "ERROR"}
    assert "EARLY_TWIST_EXPOSITION_LEAK" in err_codes
    assert "MORALIZING_VO_OVEREXPLANATION" in err_codes
    assert "ON_THE_NOSE_VILLAIN_CLICHE" in err_codes


def test_is_automated_actor_and_anti_self_approval_guards(tmp_path: Path) -> None:
    # 1. Automated actor detector
    for banned in (
        "system",
        "pipeline",
        "auto",
        "bot",
        "ai_agent",
        "antigravity",
        "llm",
        "agent",
        "qa_bot",
        "review_agent",
        "agent:antigravity",
        "Antigravity_KhiLinh_Director_QC",
    ):
        assert is_automated_actor(banned) is True, f"Expected automated actor True for {banned!r}"

    for human in ("director_han", "editor_linh", "human_reviewer", "producer_nguyen"):
        assert is_automated_actor(human) is False, f"Expected automated actor False for {human!r}"

    # 2. Duplicate inspection notes & automated self-approval blocked in verify_inspection_proof_receipt
    master = tmp_path / "master.mp4"
    master.write_bytes(b"MASTER_VIDEO_DATA" * 100)
    wav1 = tmp_path / "stem_act1.wav"
    wav2 = tmp_path / "stem_act2.wav"
    wav1.write_bytes(b"RIFF_ACT1_AUDIO" * 40)
    wav2.write_bytes(b"RIFF_ACT2_AUDIO" * 40)
    img1 = tmp_path / "frame1.png"
    ok, buf = cv2.imencode(".png", np.full((32, 32, 3), 90, dtype=np.uint8))
    assert ok
    img1.write_bytes(buf.tobytes())

    copy_pasted_note = "Listened to audio stem: clean vocals, zero background jump."
    dup_notes_receipt = create_inspection_proof_receipt(
        production_id="wave6_dup_notes",
        master_path=master,
        inspected_by="director_han",
        audio_inspections=[
            {"path": str(wav1), "notes": copy_pasted_note},
            {"path": str(wav2), "notes": copy_pasted_note},
        ],
        visual_inspections=[
            {"path": str(img1), "notes": "Inspected frame1 keyframe: lighting and costume match reference."},
        ],
        verdict="APPROVED",
    )
    ver_dup = verify_inspection_proof_receipt(dup_notes_receipt, expected_master_sha256=dup_notes_receipt.master_sha256)
    assert ver_dup["ok"] is False
    assert "DUPLICATE_INSPECTION_NOTES" in ver_dup["issue_codes"]
    assert "BLIND_APPROVAL_BLOCKED" in ver_dup["issue_codes"]

    # Automated actor receipt rejected when reject_automated_actor=True
    bot_receipt = create_inspection_proof_receipt(
        production_id="wave6_bot_self_approve",
        master_path=master,
        inspected_by="ai_agent",
        audio_inspections=[{"path": str(wav1), "notes": "Act 1 dialogue stem verified clean."}],
        visual_inspections=[{"path": str(img1), "notes": "Act 1 keyframe strip verified clean."}],
        verdict="APPROVED",
    )
    ver_bot = verify_inspection_proof_receipt(
        bot_receipt,
        expected_master_sha256=bot_receipt.master_sha256,
        reject_automated_actor=True,
    )
    assert ver_bot["ok"] is False
    assert "AUTOMATED_SELF_APPROVAL_BLOCKED" in ver_bot["issue_codes"]

    # 3. CentralQAEngine QA_06 and QA_12 block automated self-approval by default
    c = _build_bilingual_soap_contract()
    qa = CentralQAEngine()
    low_scores = {sh.shot_id: 0.68 for sh in c.shots}

    g6_bot = qa.gate_06_visual_continuity(
        c,
        low_scores,
        override_metadata={"approved_by": "antigravity_agent", "reason": "self-approved"},
    )
    assert g6_bot.status == "FAIL"
    assert g6_bot.blocks_release is True
    assert "AUTOMATED_SELF_APPROVAL_BLOCKED" in g6_bot.measured_metrics.get("issue_codes", [])

    g6_human = qa.gate_06_visual_continuity(
        c,
        low_scores,
        override_metadata={"approved_by": "director_han", "reason": "human director reviewed contact sheet"},
    )
    assert g6_human.status == "PASS"
    assert g6_human.blocks_release is False

    bb_rep = {
        "ok": True,
        "status": "REVIEW_REQUIRED",
        "mode": "rea_video_breakdown",
        "master_sha256": bot_receipt.master_sha256,
        "issue_codes": ["SPEAKER_DIARIZATION_FRAGMENTATION"],
        "issues": ["minor speaker cluster fragmentation"],
        "metrics": {},
        "thresholds": {},
    }
    g12_bot = qa.gate_12_blackbox_postmaster_audit(
        c,
        bb_rep,
        inspection_receipt=bot_receipt,
        master_sha256=bot_receipt.master_sha256,
    )
    assert g12_bot.status == "FAIL"
    assert "AUTOMATED_SELF_APPROVAL_BLOCKED" in g12_bot.measured_metrics["issue_codes"]


def test_use_min_similarity_catches_mid_clip_face_drift() -> None:
    atomic_reports = {
        "SC01_SH001": {
            "status": "FAIL",
            "visual_multiframe": {
                "start_score": 0.91,
                "mid_score": 0.49,
                "end_score": 0.87,
                "mean_score": 0.78,
                "frame_scores": [0.91, 0.84, 0.49, 0.82, 0.87],
            },
        },
        "SC01_SH002": {
            "status": "PASS",
            "visual_multiframe": {
                "start_score": 0.88,
                "mid_score": 0.85,
                "end_score": 0.86,
                "min_score": 0.84,
                "mean_score": 0.86,
            },
        },
    }
    # Default use_min_similarity=True MUST return 0.49 (catching mid-clip drift < 0.60), NOT mean_score 0.78!
    scores_min, missing = extract_visual_scores_from_atomic_reports(atomic_reports)
    assert missing == []
    assert scores_min["SC01_SH001"] == pytest.approx(0.49, abs=1e-4)
    assert scores_min["SC01_SH002"] == pytest.approx(0.84, abs=1e-4)


def test_stage4_returns_audit_findings_when_stage3_repairs_unexecuted(tmp_path: Path) -> None:
    proj = tmp_path / "proj_unexecuted"
    proj.mkdir()
    audit_dir = tmp_path / "audit_unexecuted"

    # Include a 1080p contract with include_4k_upscale_check=True so Stage 2 & Stage 3 produce a pending repair action
    c = _build_bilingual_soap_contract()
    c.save(proj / "production_contract.json")

    res = run_hollywood_audit(proj, out_dir=audit_dir, include_4k_upscale_check=True)
    # Chain is cryptographically valid, but Stage 4 status is AUDIT_FINDINGS (ok=False) because Stage 3 plan was not executed!
    assert res["chain_verified"] is True
    assert res["status"] == "AUDIT_FINDINGS"
    assert res["ok"] is False
    st4 = res["receipts"]["STAGE_4_FINAL_AUDIT_APPROVAL"]
    assert st4["status"] == "AUDIT_FINDINGS"
    assert st4["checks"]["stage_3_pending_repairs_count"] >= 1
    assert st4["checks"]["stage_3_repairs_executed"] is False

    # Mark Stage 3 repairs executed and re-run Stage 4 -> status transitions to PASS
    p3_path = audit_dir / "stage_3_repair_plan.json"
    p3 = json.loads(p3_path.read_text(encoding="utf-8"))
    for act in p3.get("actions") or []:
        act["executed"] = True
    p3_path.write_text(json.dumps(p3, indent=2), encoding="utf-8")

    st4_after = run_stage(4, proj, out_dir=audit_dir)
    assert st4_after["status"] == "PASS"
    assert st4_after["checks"]["stage_3_pending_repairs_count"] == 0
    assert st4_after["checks"]["stage_3_repairs_executed"] is True
    assert verify_hollywood_stage_chain(audit_dir, up_to_stage=4)["ok"] is True


def test_latentsync_in_8gb_vram_offload_list() -> None:
    probe = probe_hollywood_arsenal()
    if probe["execution_profile"] == "LOCAL_RTX3050_8GB":
        assert "LatentSync" in probe["offload_recommended_for"]
        assert probe["model_routing"]["LatentSync"] == "COLAB_OFFLOAD_16GB_PLUS"


def test_orchestrator_run_wave5_cinema_preflight_and_master_plan_end_to_end(tmp_path: Path) -> None:
    c = _build_bilingual_soap_contract()

    # Build a cinematography plan with varied angles, shot sizes, and movements
    director = CinematographyDirector(provider="muse_video_v2")
    c_plan = [
        director.direct_shot(
            shot_id=sh.shot_id,
            scene_id=sh.scene_id,
            story_beat=sh.action,
            emotion="authority" if i % 3 == 0 else ("humiliation" if i % 3 == 1 else "suspicion"),
            emotion_intensity=0.72,
            duration_frames=sh.planned_duration_frames,
            visible_characters=list(sh.character_ids),
            active_speaker_id=sh.character_ids[0] if sh.dialogue_line_ids else None,
            dialogue_line_ids=list(sh.dialogue_line_ids),
        )
        for i, sh in enumerate(c.shots)
    ]

    # Make a mix of silent and dialogue shots in EDL so J/L cuts wire automatically
    c.shots[0] = ShotContractSpec(
        shot_id=c.shots[0].shot_id,
        shot_num=1,
        scene_id=c.shots[0].scene_id,
        planned_duration_frames=144,
        character_ids=c.shots[0].character_ids,
        dialogue_line_ids=(),  # silent opening shot before dialogue shot 2 -> triggers J-cut!
        action="Victor raises a full wine glass and throws a red wine splash across the table.",
    )
    dummy_mp4 = tmp_path / "clip.mp4"
    dummy_mp4.write_bytes(b"0000")
    timing_inputs = {
        sh.shot_id: ShotMediaTimingInput(
            shot_id=sh.shot_id,
            asset=ArtifactRecord(
                artifact_id=f"art_{sh.shot_id}",
                production_id=c.production_id,
                artifact_type="video_clip",
                path_or_uri=str(dummy_mp4),
                shot_id=sh.shot_id,
                validation_status="APPROVED",
                actual_duration_frames=sh.planned_duration_frames,
            ),
        )
        for sh in c.shots
    }
    edl = build_edl_from_contract(c, timing_inputs)

    # Create a 12s test BGM WAV
    sr = 16000
    t = np.arange(12 * sr, dtype=np.float64) / float(sr)
    bgm_sig = ((0.05 + 0.25 * (t / 12.0)) * np.sin(2.0 * np.pi * 220.0 * t)).astype(np.float32)
    bgm_wav = tmp_path / "score.wav"
    sf.write(str(bgm_wav), np.stack([bgm_sig, bgm_sig], axis=1), sr, subtype="PCM_16")

    foley_dir = tmp_path / "foley_out"
    orch = ProductionOrchestrator(tmp_path / "ws")
    orch.initialize_production(c)
    res = orch.run_wave5_cinema_preflight_and_master_plan(
        c,
        cinematography_plan=c_plan,
        edl=edl,
        bgm_wav=bgm_wav,
        foley_out_dir=foley_dir,
        strict=False,
    )

    assert "dramaturgy_report" in res
    assert "EARLY_TWIST_EXPOSITION_LEAK" in res["dramaturgy_report"]["issue_codes"]
    assert res["cinematography_variety_report"] is not None
    assert res["jl_cuts_summary"] is not None
    assert res["jl_cuts_summary"]["j_cut_count"] >= 1
    assert res["edl"].verify_signature() is True
    assert len(res["thematic_score_blueprint"]["act_cues"]) == len(c.scene_registry)
    assert res["bgm_fatigue_report"] is not None
    assert res["foley_count"] >= 1
    assert any(Path(tr["path"]).is_file() for tr in res["living_foley_tracks"])
    assert "wave5_cinema_pipeline" in orch.checkpoint.latest_qa_report
