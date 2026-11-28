"""P4 Verification Suite — 0-Overlap Segment-Aware Single-Writer (14 Staff), Sequential Dept 3,
Hub-and-Spoke 14 Playbooks, Scoped Worker Briefs & Live API Route.

100% offline with zero paid API calls / zero video credits spent.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import time

import pytest
from starlette.testclient import TestClient

from studio import config as cfg
from studio import film_service as film_service_mod
from studio.auto_dispatch import compute_next_department_dispatch
from studio.db import DB
from studio.dept_handoff import (
    EMPLOYEE_ROSTER,
    SingleWriterViolationError,
    approve_ep_gate,
    build_sound_blueprint,
    build_worker_brief,
    check_single_writer_permission,
    save_sound_blueprint,
    save_storyboard_qa_report,
    sign_department_handoff,
)
from studio.production_contract import (
    CharacterSpec,
    DialogueLineSpec,
    ProductionContract,
    SceneSpec,
    ShotContractSpec,
    compute_screenplay_hash,
)
from studio.server import create_app
from studio.studio_floor import build_studio_floor_snapshot, set_employee_model_override


STUDIO_ROOT = Path(__file__).resolve().parent.parent


def _make_contract() -> ProductionContract:
    dls = [
        DialogueLineSpec(
            line_id="L001",
            scene_id="SC01",
            shot_id="SH01",
            speaker_id="CHAR_A",
            approved_text="We start at dawn.",
            order_index=1,
            planned_speaking_frames=72,
        ),
        DialogueLineSpec(
            line_id="L002",
            scene_id="SC01",
            shot_id="SH02",
            speaker_id="CHAR_A",
            approved_text="Leave nothing behind.",
            order_index=2,
            planned_speaking_frames=60,
        ),
    ]
    return ProductionContract(
        production_id="p4_demo",
        title="P4 Demo Film",
        screenplay_hash=compute_screenplay_hash(dls),
        approved_dialogue_manifest=dls,
        fps_num=24,
        fps_den=1,
        target_duration_frames=240,
        character_registry={
            "CHAR_A": CharacterSpec(
                character_id="CHAR_A",
                display_name="Elena",
                role="lead",
                voice_profile="en-US poised alto",
            )
        },
        scene_registry=[
            SceneSpec(scene_id="SC01", scene_num=1, title="Opening Hall", location_id="HALL", target_frames=240),
        ],
        shots=[
            ShotContractSpec(
                shot_id="SH01",
                shot_num=1,
                scene_id="SC01",
                planned_duration_frames=120,
                character_ids=("CHAR_A",),
                dialogue_line_ids=("L001",),
                action="Medium wide opening in hall.",
            ),
            ShotContractSpec(
                shot_id="SH02",
                shot_num=2,
                scene_id="SC01",
                planned_duration_frames=120,
                character_ids=("CHAR_A",),
                dialogue_line_ids=("L002",),
                action="Close-up resolve.",
            ),
        ],
    )


# ---------------------------------------------------------------------------
# 1. Segment-Aware Single-Writer Matching & Pairwise 0-Overlap Invariant
# ---------------------------------------------------------------------------


def test_01_segment_aware_single_writer_and_zero_overlap_across_all_14_employees() -> None:
    # Critical segment-aware boundary: `*` MUST NOT cross `/`
    assert check_single_writer_permission("set-producer", "01_storyboard/contact_sheets/sheet_01.png")[0] is True
    assert check_single_writer_permission("gen-operator", "01_storyboard/contact_sheets/sheet_01.png")[0] is False
    assert check_single_writer_permission("set-producer", "01_storyboard/raccord_strips/pair_01_02.png")[0] is True
    assert check_single_writer_permission("gen-operator", "01_storyboard/raccord_strips/pair_01_02.png")[0] is False
    assert check_single_writer_permission("set-producer", "00_references/_contact_sheets/cast_sheet.png")[0] is True
    assert check_single_writer_permission("gen-operator", "00_references/_contact_sheets/cast_sheet.png")[0] is False
    assert check_single_writer_permission("set-producer", "03_raw_clips/_backup/SH01_v1.mp4")[0] is True
    assert check_single_writer_permission("gen-operator", "03_raw_clips/_backup/SH01_v1.mp4")[0] is False
    assert check_single_writer_permission("set-producer", "03_raw_clips/_downloads/batch1.mp4")[0] is True
    assert check_single_writer_permission("gen-operator", "03_raw_clips/_downloads/batch1.mp4")[0] is False

    # Exclusive generated media owned ONLY by gen-operator
    for gen_path in (
        "00_references/REF_ELENA.png",
        "00_references/REF_HALL.jpg",
        "01_storyboard/SH01.png",
        "01_storyboard/frames/SH01.png",
        "01_storyboard/frames/SH02.jpeg",
        "03_raw_clips/SH01.mp4",
        "03_raw_clips/scene_01/SC01_SH001.mp4",
    ):
        assert check_single_writer_permission("gen-operator", gen_path)[0] is True, gen_path
        assert check_single_writer_permission("set-producer", gen_path)[0] is False, gen_path

    # Canonical path matrix covering EVERY single employee's real on-disk artifacts
    expected_single_owner: dict[str, str] = {
        # 1.1 screenwriter
        "production_contract.json": "screenwriter",
        "story_bible_main.md": "screenwriter",
        "screenplay_v1.md": "screenwriter",
        "concept_pitch.md": "screenwriter",
        "concept_locked.json": "screenwriter",
        # 1.2 director-dp
        "cinematography_plan.json": "director-dp",
        "cinematography_plan_v4.json": "director-dp",
        "compiled_prompts.json": "director-dp",
        "speaker_isolation_plan.json": "director-dp",
        # 1.3 art-designer
        "reference_specs.json": "art-designer",
        "storyboard_specs.json": "art-designer",
        "06_preprod_exports/tech_breakdown.xlsx": "art-designer",
        "06_preprod_exports/literary_script.html": "art-designer",
        # 1.4 sound-architect
        "sound_blueprint.json": "sound-architect",
        # 1.5 previz-artist
        "00_previz/previz_manifest.json": "previz-artist",
        "00_previz/previz_contact_sheet.png": "previz-artist",
        "00_previz/stills/SH01_t0.png": "previz-artist",
        "00_previz/clean/SH01_clean.mp4": "previz-artist",
        # 2.1 set-producer
        "browser_sandbox/references/batch_01.json": "set-producer",
        "00_references/ref_manifest.json": "set-producer",
        "00_references/_contact_sheets/sheet_01.png": "set-producer",
        "01_storyboard/index.html": "set-producer",
        "01_storyboard/raccord_manifest.json": "set-producer",
        "01_storyboard/contact_sheets/sheet_01.png": "set-producer",
        "01_storyboard/raccord_strips/strip_01.png": "set-producer",
        "03_raw_clips/batch_checkpoint.json": "set-producer",
        "03_raw_clips/contact_strips/batch_01.png": "set-producer",
        "03_raw_clips/_downloads/clip_raw.mp4": "set-producer",
        "03_raw_clips/_backup/SH01_old.mp4": "set-producer",
        "department_handoff.json": "set-producer",
        "muse_generation_manifest.json": "set-producer",
        "artifact_registry.json": "set-producer",
        # 2.2 gen-operator
        "00_references/REF_CHAR_A.png": "gen-operator",
        "01_storyboard/SH01.png": "gen-operator",
        "01_storyboard/frames/SH01.png": "gen-operator",
        "03_raw_clips/SH01.mp4": "gen-operator",
        "03_raw_clips/scene_01/SC01_SH001.mp4": "gen-operator",
        # 3.1 audio-engineer
        "04_audio/dialogue_master.wav": "audio-engineer",
        "04_audio/stems/vocals_48k.wav": "audio-engineer",
        # 3.2 film-editor
        "05_master/edl.json": "film-editor",
        "05_master/edit_decision_list.json": "film-editor",
        "05_master/end_card_timings.json": "film-editor",
        "05_master/film.srt": "film-editor",
        "05_master/timeline.otio": "film-editor",
        "05_master/timeline.fcpxml": "film-editor",
        "05_master/opening_title_card.png": "film-editor",
        # 3.3 vfx-repair-artist
        "03_repaired_clips/vfx_triage_receipt.json": "vfx-repair-artist",
        "03_repaired_clips/SH02_repaired.mp4": "vfx-repair-artist",
        "07_hollywood_audit/stage_0_receipt.json": "vfx-repair-artist",
        "07_hollywood_audit/stage_3_receipt.json": "vfx-repair-artist",
        "07_hollywood_audit/colab_offload_jobs/seedvr2_job.json": "vfx-repair-artist",
        "colab_offload/job_manifest.json": "vfx-repair-artist",
        # 3.4 di-colorist
        "05_master/DEMO_MASTER.mp4": "di-colorist",
        "05_master/master_assembly_manifest.json": "di-colorist",
        "05_master/render_manifest.json": "di-colorist",
        "05_master/resolve_35mm_grade_plan.json": "di-colorist",
        "07_hollywood_audit/stage_1_receipt.json": "di-colorist",
        # 4.1 visual-qa
        "06_qa_reports/gate2_storyboard_qa.json": "visual-qa",
        "06_qa_reports/gate4_atomic_qc.json": "visual-qa",
        "06_qa_reports/visual_qa_summary.json": "visual-qa",
        "06_qa_reports/previz_qa_summary.json": "visual-qa",
        "07_hollywood_audit/stage_2_receipt.json": "visual-qa",
        # 4.2 audio-blackbox-qa
        "06_qa_reports/blackbox_audit_report.json": "audio-blackbox-qa",
        "06_qa_reports/blackbox_inspection_receipt.json": "audio-blackbox-qa",
        "06_qa_reports/inspection_pack/index.html": "audio-blackbox-qa",
        "06_qa_reports/release_decision.json": "audio-blackbox-qa",
        "06_qa_reports/batch_readiness_decision.json": "audio-blackbox-qa",
        "06_qa_reports/audio_qa_asr.json": "audio-blackbox-qa",
        "07_hollywood_audit/stage_4_receipt.json": "audio-blackbox-qa",
        "07_hollywood_audit/hollywood_audit_summary.json": "audio-blackbox-qa",
    }

    all_ids = [e["id"] for e in EMPLOYEE_ROSTER]
    assert len(all_ids) == 14
    for rel_path, want_owner in expected_single_owner.items():
        actual_owners = [eid for eid in all_ids if check_single_writer_permission(eid, rel_path)[0]]
        assert actual_owners == [want_owner], (
            f"Single-Writer overlap or mismatch for '{rel_path}': expected [{want_owner}], got {actual_owners}"
        )

    # studio-monitor must ALWAYS have 0 write permissions
    with pytest.raises(SingleWriterViolationError):
        check_single_writer_permission("studio-monitor", "department_handoff.json", raise_on_violation=True)


# ---------------------------------------------------------------------------
# 2. Roster Hygiene, 14 Playbooks On Disk & Offline Studio Floor HTML Guard
# ---------------------------------------------------------------------------


def test_02_roster_skills_tools_playbooks_and_offline_studio_floor_html(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert len(EMPLOYEE_ROSTER) == 14
    mcp_tool_names = {"colab-mcp", "davinci-resolve", "davinci-resolve-advanced", "chrome-devtools"}

    by_id = {e["id"]: e for e in EMPLOYEE_ROSTER}
    # 1.2 director-dp updated to P0-P3 metrics (74 moves, 13 profiles / 66 nuances, 4 styles)
    dp_task = by_id["director-dp"]["default_task"]
    assert "74" in dp_task and "13" in dp_task and "66" in dp_task and "4" in dp_task
    assert "56 cảm xúc" not in dp_task

    for emp in EMPLOYEE_ROSTER:
        skills = emp.get("skills") or []
        tools = emp.get("tools_and_mcp") or []
        refs = emp.get("role_references") or []
        assert len(skills) >= 1, f"{emp['id']} must have non-empty skills"
        assert not (set(skills) & mcp_tool_names), f"{emp['id']} has MCP tools leaked into skills: {skills}"
        assert isinstance(tools, list)
        assert len(refs) >= 1, f"{emp['id']} missing role_references"
        for ref_rel in refs:
            ref_file = STUDIO_ROOT / ref_rel
            assert ref_file.is_file(), f"Missing playbook file for {emp['id']}: {ref_file}"
            assert ref_file.stat().st_size > 100, f"Empty playbook file for {emp['id']}: {ref_file}"

    # Verify specific MCP tool & skill allocations across the 14-staff roster
    assert "chrome-devtools" in by_id["gen-operator"]["tools_and_mcp"]
    assert "colab-mcp" in by_id["vfx-repair-artist"]["tools_and_mcp"]
    assert "davinci-resolve" in by_id["di-colorist"]["tools_and_mcp"]
    assert "rea-video" in by_id["audio-blackbox-qa"]["skills"]
    assert "swarm_monitor" in by_id["studio-monitor"]["skills"]
    assert by_id["studio-monitor"]["code"] == "4.3"
    assert by_id["previz-artist"]["code"] == "1.5"
    assert by_id["visual-qa"]["code"] == "4.1"
    assert by_id["audio-blackbox-qa"]["code"] == "4.2"

    # Studio-level LESSONS_LEARNED.md exists and has ## [STUDIO]
    lessons_md = STUDIO_ROOT / "LESSONS_LEARNED.md"
    assert lessons_md.is_file()
    assert "## [STUDIO]" in lessons_md.read_text(encoding="utf-8")

    # CRITICAL LANDMINE: studio_floor.html MUST have ZERO http:// or https:// anywhere!
    floor_html = (STUDIO_ROOT / "studio" / "web" / "studio_floor.html").read_text(encoding="utf-8")
    assert "http://" not in floor_html and "https://" not in floor_html

    # Snapshot exports tools_and_mcp and role_references for all 14 employees
    out_dir = tmp_path / "output"
    data_dir = tmp_path / "data"
    out_dir.mkdir()
    data_dir.mkdir()
    monkeypatch.setattr(cfg, "OUTPUT_DIR", out_dir)
    monkeypatch.setattr(cfg, "DATA_DIR", data_dir)
    snap = build_studio_floor_snapshot()
    assert len(snap["employees"]) == 14
    for emp_snap in snap["employees"]:
        assert "tools_and_mcp" in emp_snap
        assert "role_references" in emp_snap
        assert len(emp_snap["role_references"]) >= 1


# ---------------------------------------------------------------------------
# 3. Sequential Dept 3 (3.1 -> 3.2 -> 3.3 -> 3.4), Legacy Compat & Stale Master
# ---------------------------------------------------------------------------


def test_03_sequential_dept3_progression_legacy_edl_and_stale_master(tmp_path: Path) -> None:
    proj = tmp_path / "seq_movie"
    proj.mkdir()
    contract = _make_contract()
    (proj / "production_contract.json").write_text(json.dumps(contract.to_dict()), encoding="utf-8")
    # Also verify cinematography_plan_v4.json satisfies has_cine
    (proj / "cinematography_plan_v4.json").write_text("{}", encoding="utf-8")
    (proj / "compiled_prompts.json").write_text("{}", encoding="utf-8")
    (proj / "reference_specs.json").write_text("{}", encoding="utf-8")
    (proj / "storyboard_specs.json").write_text("{}", encoding="utf-8")
    save_sound_blueprint(proj, build_sound_blueprint(contract))
    approve_ep_gate(proj, "concept_approved", approved_by="Producer Minh")

    (proj / "00_references").mkdir()
    (proj / "00_references" / "REF_A.png").write_bytes(b"ref")
    sb_dir = proj / "01_storyboard" / "frames"
    sb_dir.mkdir(parents=True)
    (sb_dir / "SH01.png").write_bytes(b"f1")
    (sb_dir / "SH02.png").write_bytes(b"f2")
    save_storyboard_qa_report(
        proj,
        status="PASS",
        inspected_shot_ids=["SH01", "SH02"],
        reviewer_model="gemini-4-hydrogen-xhigh",
        authored_by="qa-inspector",
    )
    approve_ep_gate(proj, "storyboard_approved", approved_by="Producer Minh")

    # Raw clip in per-scene directory (03_raw_clips/scene_01/*.mp4) unlocks Dept 3
    sc_dir = proj / "03_raw_clips" / "scene_01"
    sc_dir.mkdir(parents=True)
    (sc_dir / "SC01_SH001.mp4").write_bytes(b"raw-clip")

    # Step 3.1: Audio Engineer
    d31 = compute_next_department_dispatch(proj)
    assert d31["stage"] == "dept3_audio"
    assert d31["substage"] == "3.1"
    assert d31["dept_id"] == "d3"
    assert d31["wake_employees"] == ["audio-engineer"]

    # Step 3.2: Film Editor (after 04_audio/*.wav written)
    (proj / "04_audio").mkdir()
    (proj / "04_audio" / "dialogue_clean.wav").write_bytes(b"RIFF....")
    d32 = compute_next_department_dispatch(proj)
    assert d32["stage"] == "dept3_editorial"
    assert d32["substage"] == "3.2"
    assert d32["wake_employees"] == ["film-editor"]

    # Step 3.3: VFX Repair Artist — verify edit_decision_list.json satisfies has_edl!
    (proj / "05_master").mkdir()
    (proj / "05_master" / "edit_decision_list.json").write_text("{}", encoding="utf-8")
    d33 = compute_next_department_dispatch(proj)
    assert d33["stage"] == "dept3_vfx"
    assert d33["substage"] == "3.3"
    assert d33["wake_employees"] == ["vfx-repair-artist"]

    # Step 3.4: DI Colorist — 0-repair receipt breaks any VFX loop!
    (proj / "03_repaired_clips").mkdir()
    (proj / "03_repaired_clips" / "vfx_triage_receipt.json").write_text(
        json.dumps({"repairs_required": 0, "status": "CLEAN"}),
        encoding="utf-8",
    )
    d34 = compute_next_department_dispatch(proj)
    assert d34["stage"] == "dept3_di"
    assert d34["substage"] == "3.4"
    assert d34["wake_employees"] == ["di-colorist"]

    # Master written -> advances cleanly to parallel Dept 4 QA (zero regression to 3.2 or 3.3!)
    master_file = proj / "05_master" / "SEQ_MOVIE_MASTER.mp4"
    master_file.write_bytes(b"master-v1")
    now = time.time()
    os.utime(master_file, (now - 30, now - 30))
    d4 = compute_next_department_dispatch(proj)
    assert d4["stage"] == "dept4"
    assert d4["dept_id"] == "d4"
    assert d4["use_swarm"] is True
    assert d4["wake_employees"] == ["visual-qa", "audio-blackbox-qa", "studio-monitor"]

    # Stale-master detection: newer repaired clip wakes 3.4 di-colorist to re-export Master!
    rep_clip = proj / "03_repaired_clips" / "SH02_fixed.mp4"
    rep_clip.write_bytes(b"repaired-v2")
    os.utime(rep_clip, (now - 10, now - 10))
    d_stale = compute_next_department_dispatch(proj)
    assert d_stale["stage"] == "dept3_di"
    assert d_stale["substage"] == "3.4"
    assert d_stale["wake_employees"] == ["di-colorist"]

    # Re-export newer master -> back to Dept 4
    master_file.write_bytes(b"master-v2")
    os.utime(master_file, (now, now))
    assert compute_next_department_dispatch(proj)["stage"] == "dept4"

    # Already-mastered legacy project (no 03_repaired_clips/ at all, edit_decision_list.json) NEVER regresses to 3.3!
    legacy = tmp_path / "legacy_mastered"
    legacy.mkdir()
    (legacy / "production_contract.json").write_text(json.dumps(contract.to_dict()), encoding="utf-8")
    (legacy / "04_audio").mkdir()
    (legacy / "04_audio" / "mix.wav").write_bytes(b"wav")
    (legacy / "05_master").mkdir()
    (legacy / "05_master" / "edit_decision_list.json").write_text("{}", encoding="utf-8")
    (legacy / "05_master" / "LEGACY_MASTER.mp4").write_bytes(b"mp4")
    d_legacy = compute_next_department_dispatch(legacy)
    assert d_legacy["stage"] == "dept4"
    assert "vfx-repair-artist" not in d_legacy["wake_employees"]


# ---------------------------------------------------------------------------
# 4. build_worker_brief() + LESSONS_LEARNED Scoping + Worker-Brief HTTP API
# ---------------------------------------------------------------------------


def test_04_build_worker_brief_readonly_lessons_scoping_and_api(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    out_root = tmp_path / "output"
    data_root = tmp_path / "data"
    out_root.mkdir(parents=True)
    data_root.mkdir(parents=True)
    monkeypatch.setattr(cfg, "OUTPUT_DIR", out_root)
    monkeypatch.setattr(cfg, "DATA_DIR", data_root)
    monkeypatch.setattr(film_service_mod, "OUTPUT_DIR", out_root)

    # 1. 100% READ-ONLY on nonexistent project dir (must NEVER mkdir!)
    ghost_proj = out_root / "ghost_uncreated_project"
    assert not ghost_proj.exists()
    b_ghost = build_worker_brief("director-dp", ghost_proj)
    assert not ghost_proj.exists()
    assert b_ghost["project_exists"] is False
    assert b_ghost["predecessor_handoff"]["predecessor_dept"] is None
    assert b_ghost["predecessor_handoff"]["verified"] is True
    assert all(r["exists"] is True for r in b_ghost["role_references"])

    # Unsigned d2/d3 predecessor handoff must be non-fatal
    b_d3_ghost = build_worker_brief("di-colorist", ghost_proj)
    assert not ghost_proj.exists()
    assert b_d3_ghost["predecessor_handoff"]["predecessor_dept"] == "d2"
    assert b_d3_ghost["predecessor_handoff"]["verified"] is False
    assert "davinci-resolve" in b_d3_ghost["tools_and_mcp"]

    # 2. LESSONS_LEARNED scoping: project-first -> studio fallback, ZERO foreign leak, <=10 bullets & <=1200 chars
    proj_a = out_root / "alpha_film"
    proj_a.mkdir()
    (proj_a / "LESSONS_LEARNED.md").write_text(
        "# Local Alpha Lessons\n"
        "- ALPHA_LOCAL_RULE_1: Lock warm tungsten rim light on hallway mirror.\n"
        "## [PROJECT: other_film]\n"
        "- FOREIGN_LOCAL_SECRET_MUST_NOT_LEAK\n",
        encoding="utf-8",
    )

    studio_lessons = tmp_path / "STUDIO_LESSONS_TEST.md"
    studio_bullets = "\n".join(
        f"- STUDIO_RULE_{i:02d}: " + ("X" * 130) for i in range(1, 20)
    )
    studio_lessons.write_text(
        "## [PROJECT: beta_secret_film]\n"
        "- BETA_SECRET_SHOULD_NEVER_LEAK_INTO_ALPHA\n\n"
        "## [PROJECT: alpha_film]\n"
        "- ALPHA_GLOBAL_RULE_2: Keep Clara voice seed anchored to take_03.\n\n"
        "## [STUDIO]\n"
        f"{studio_bullets}\n",
        encoding="utf-8",
    )

    b_alpha = build_worker_brief("audio-engineer", proj_a, lessons_path=studio_lessons)
    lessons = b_alpha["lessons_learned"]
    lessons_text = b_alpha["lessons_learned_text"]
    assert 1 <= len(lessons) <= 10
    assert len(lessons_text) <= 1200
    assert lessons[0].startswith("ALPHA_LOCAL_RULE_1")
    assert lessons[1].startswith("ALPHA_GLOBAL_RULE_2")
    assert "BETA_SECRET_SHOULD_NEVER_LEAK_INTO_ALPHA" not in lessons_text
    assert "FOREIGN_LOCAL_SECRET_MUST_NOT_LEAK" not in lessons_text
    assert "BETA_SECRET_SHOULD_NEVER_LEAK_INTO_ALPHA" not in b_alpha["brief_markdown"]
    assert b_alpha["predecessor_handoff"]["predecessor_dept"] == "d2"
    assert b_alpha["predecessor_handoff"]["verified"] is False

    # 3. Model override from studio_floor_state.json is honored cleanly
    set_employee_model_override("art-designer", "gemini-4-neon-xhigh")
    b_art = build_worker_brief("art-designer", proj_a, lessons_path=studio_lessons)
    assert b_art["model"] == "gemini-4-neon-xhigh"

    # 4. Signed d1 handoff -> d2 worker brief exposes exact predecessor handoff_sha256, contract_hash, signed_by/at
    (proj_a / "production_contract.json").write_text(json.dumps(_make_contract().to_dict()), encoding="utf-8")
    h1 = sign_department_handoff(proj_a, "d1", ["production_contract.json"], signed_by="director-dp")
    approve_ep_gate(proj_a, "concept_approved", approved_by="Producer Minh")
    b_d2_signed = build_worker_brief("set-producer", proj_a, lessons_path=studio_lessons)
    ph = b_d2_signed["predecessor_handoff"]
    assert ph["predecessor_dept"] == "d1"
    assert ph["verified"] is True
    assert ph["handoff_sha256"] == h1["handoff_sha256"]
    assert ph["contract_hash"] == h1["contract_hash"]
    assert ph["signed_by"] == "director-dp"
    assert ph["signed_at"] == h1["signed_at"]
    assert h1["handoff_sha256"] in b_d2_signed["brief_markdown"]

    # 5. Starlette TestClient: GET /api/v4/studio-floor/worker-brief
    app = create_app(db=DB(data_root / "p4_test.db"))
    with TestClient(app) as client:
        # Valid explicit project
        r_ok = client.get("/api/v4/studio-floor/worker-brief?employee=director-dp&project=alpha_film")
        assert r_ok.status_code == 200
        body = r_ok.json()
        assert body["ok"] is True
        assert body["brief"]["employee_id"] == "director-dp"
        assert body["brief"]["project_id"] == "alpha_film"
        assert body["brief"]["project_exists"] is True
        assert "brief_markdown" in body["brief"]

        # Omitted project falls back to default active project; legacy alias `qa-inspector` resolves cleanly to `visual-qa`
        r_def = client.get("/api/v4/studio-floor/worker-brief?employee=qa-inspector")
        assert r_def.status_code == 200
        assert r_def.json()["brief"]["employee_id"] == "visual-qa"
        assert r_def.json()["brief"]["project_id"] == "alpha_film"
        assert "05_master/*" in r_def.json()["brief"]["forbidden_paths"]
        assert "00_previz/*" in r_def.json()["brief"]["forbidden_paths"]

        # New 1.5 previz-artist & 4.2 audio-blackbox-qa worker briefs resolve cleanly via HTTP API
        r_previz = client.get("/api/v4/studio-floor/worker-brief?employee=previz-artist&project=alpha_film")
        assert r_previz.status_code == 200
        assert r_previz.json()["brief"]["code"] == "1.5"
        assert r_previz.json()["brief"]["write_patterns"] == ["00_previz/*"]

        r_bbqa = client.get("/api/v4/studio-floor/worker-brief?employee=audio-blackbox-qa&project=alpha_film")
        assert r_bbqa.status_code == 200
        assert r_bbqa.json()["brief"]["code"] == "4.2"
        assert "00_previz/*" in r_bbqa.json()["brief"]["forbidden_paths"]
        assert "06_qa_reports/gate2_storyboard_qa.json" in r_bbqa.json()["brief"]["forbidden_paths"]

        # Error cases: missing employee, unknown employee, path traversal project -> 400
        assert client.get("/api/v4/studio-floor/worker-brief").status_code == 400
        assert client.get("/api/v4/studio-floor/worker-brief?employee=unknown_bot").status_code == 400
        assert client.get("/api/v4/studio-floor/worker-brief?employee=director-dp&project=../../etc").status_code == 400
