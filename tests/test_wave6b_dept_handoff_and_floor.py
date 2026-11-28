"""Wave 6B Tests — 4-Department / 14-Employee Handoff, SoundBlueprint, BatchCheckpoint, ReworkRouter & Live Studio Floor API."""

from __future__ import annotations

import json
import os
from pathlib import Path
import time

import pytest
from starlette.testclient import TestClient

from studio import config as cfg
from studio import film_service as film_service_mod
from studio.db import DB
from studio.dept_handoff import (
    DEPARTMENT_SPECS,
    EMPLOYEE_ROSTER,
    LEGACY_EMPLOYEE_ALIASES,
    CreditBudgetExceededError,
    HandoffIntegrityError,
    SingleWriterViolationError,
    approve_ep_gate,
    build_sound_blueprint,
    check_single_writer_permission,
    create_rework_ticket,
    get_employee_spec,
    get_pending_shots_for_resume,
    load_sound_blueprint,
    record_batch_shot_progress,
    resolve_employee_id,
    resolve_rework_ticket,
    route_defect_to_owner,
    save_batch_checkpoint,
    save_sound_blueprint,
    sign_department_handoff,
    sound_blueprint_to_mix_kwargs,
    sound_blueprint_to_postprod_kwargs,
    verify_department_handoff,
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


def _make_mini_contract() -> ProductionContract:
    dls = [
        DialogueLineSpec(
            line_id="L001",
            scene_id="SC01",
            shot_id="SH01",
            speaker_id="CHAR_A",
            approved_text="I brought the papers.",
            order_index=1,
            planned_speaking_frames=72,
        ),
        DialogueLineSpec(
            line_id="L002",
            scene_id="SC02",
            shot_id="SH02",
            speaker_id="CHAR_A",
            approved_text="Sign them now.",
            order_index=2,
            planned_speaking_frames=60,
        ),
    ]
    return ProductionContract(
        production_id="wave6b_demo",
        title="Wave 6B Demo Film",
        screenplay_hash=compute_screenplay_hash(dls),
        approved_dialogue_manifest=dls,
        fps_num=24,
        fps_den=1,
        target_duration_frames=240,
        character_registry={
            "CHAR_A": CharacterSpec(
                character_id="CHAR_A",
                display_name="Clara",
                role="lead",
                voice_profile="en-US warm alto",
            )
        },
        scene_registry=[
            SceneSpec(scene_id="SC01", scene_num=1, title="Opening Confrontation", location_id="HALL", target_frames=120),
            SceneSpec(scene_id="SC02", scene_num=2, title="Climax Reveal", location_id="HALL", target_frames=120),
        ],
        shots=[
            ShotContractSpec(
                shot_id="SH01",
                shot_num=1,
                scene_id="SC01",
                planned_duration_frames=120,
                character_ids=("CHAR_A",),
                dialogue_line_ids=("L001",),
                action="Medium shot at dinner table.",
            ),
            ShotContractSpec(
                shot_id="SH02",
                shot_num=2,
                scene_id="SC02",
                planned_duration_frames=120,
                character_ids=("CHAR_A",),
                dialogue_line_ids=("L002",),
                action="Low angle reveal.",
            ),
        ],
    )


def test_roster_pure_gemini_and_single_writer_guard() -> None:
    assert len(DEPARTMENT_SPECS) == 4
    assert len(EMPLOYEE_ROSTER) == 14

    # Verify 5 + 2 + 4 + 3 room distribution & updated Dept 1 badge
    d1_spec = next(d for d in DEPARTMENT_SPECS if d["id"] == "d1")
    assert d1_spec["badge"] == "1A → 1B → 1C • 0 CREDIT"
    room_counts = {
        r: sum(1 for e in EMPLOYEE_ROSTER if e["room"] == r)
        for r in ("d1", "d2", "d3", "d4")
    }
    assert room_counts == {"d1": 5, "d2": 2, "d3": 4, "d4": 3}

    # Enforce Pure-Gemini policy: zero Claude / zero GPT / zero Codex models anywhere in roster
    for emp in EMPLOYEE_ROSTER:
        low_model = emp["model"].lower()
        assert "claude" not in low_model
        assert "gpt" not in low_model
        assert "codex" not in low_model

    # Verify XHigh / High / Flash / Browser allocations (5 Neon XHigh + 2 Hydrogen XHigh cross-variant QA)
    by_id = {e["id"]: e for e in EMPLOYEE_ROSTER}
    for lead_id in ("screenwriter", "director-dp", "sound-architect", "film-editor", "di-colorist"):
        assert by_id[lead_id]["model"] == "gemini-4-neon-xhigh"
    assert by_id["previz-artist"]["code"] == "1.5"
    assert by_id["previz-artist"]["wave"] == "1C"
    assert by_id["previz-artist"]["model"] == "gemini-4-neon-high"
    assert by_id["previz-artist"]["desk_type"] == "previz"
    assert by_id["visual-qa"]["code"] == "4.1"
    assert by_id["visual-qa"]["model"] == "gemini-4-hydrogen-xhigh"
    assert by_id["audio-blackbox-qa"]["code"] == "4.2"
    assert by_id["audio-blackbox-qa"]["model"] == "gemini-4-hydrogen-xhigh"
    assert by_id["studio-monitor"]["code"] == "4.3"
    assert by_id["studio-monitor"]["model"] == "gemini-3.8-flash-high"
    assert by_id["gen-operator"]["model"] == "browser"

    # Legacy alias resolution (`qa-inspector` -> `visual-qa`)
    assert LEGACY_EMPLOYEE_ALIASES["qa-inspector"] == "visual-qa"
    assert resolve_employee_id("qa-inspector") == "visual-qa"
    assert get_employee_spec("qa-inspector")["id"] == "visual-qa"

    # Single-Writer permissions: 1.5 previz-artist owns 00_previz/* exclusively
    ok, _ = check_single_writer_permission("screenwriter", "production_contract.json")
    assert ok is True
    ok, _ = check_single_writer_permission("director-dp", "production_contract.json")
    assert ok is False
    assert check_single_writer_permission("previz-artist", "00_previz/previz_manifest.json")[0] is True
    assert check_single_writer_permission("director-dp", "00_previz/previz_manifest.json")[0] is False

    # Dept 4 QA (visual-qa, audio-blackbox-qa, and legacy qa-inspector alias) are strictly READ-ONLY on 00_previz & 00..05
    for qa_id in ("visual-qa", "audio-blackbox-qa", "qa-inspector"):
        with pytest.raises(SingleWriterViolationError, match="QA_READONLY_VIOLATION"):
            check_single_writer_permission(qa_id, "05_master/edl.json", raise_on_violation=True)
        with pytest.raises(SingleWriterViolationError, match="QA_READONLY_VIOLATION"):
            check_single_writer_permission(qa_id, "00_previz/previz_manifest.json", raise_on_violation=True)

    # Split Dept 4 QA write scopes have 0 overlap
    assert check_single_writer_permission("visual-qa", "06_qa_reports/gate2_storyboard_qa.json")[0] is True
    assert check_single_writer_permission("visual-qa", "06_qa_reports/blackbox_audit_report.json")[0] is False
    assert check_single_writer_permission("audio-blackbox-qa", "06_qa_reports/blackbox_audit_report.json")[0] is True
    assert check_single_writer_permission("audio-blackbox-qa", "06_qa_reports/gate2_storyboard_qa.json")[0] is False
    assert check_single_writer_permission("qa-inspector", "06_qa_reports/gate2_storyboard_qa.json")[0] is True
    assert check_single_writer_permission("qa-inspector", "06_qa_reports/blackbox_audit_report.json")[0] is False

    # Monitor has zero write rights
    with pytest.raises(SingleWriterViolationError):
        check_single_writer_permission("studio-monitor", "production_contract.json", raise_on_violation=True)


def test_sound_blueprint_roundtrip_and_tamper_detection(tmp_path: Path) -> None:
    contract = _make_mini_contract()
    bp = build_sound_blueprint(
        contract,
        room_preset="int_dining",
        silence_pockets=[(4.0, 6.2)],
        foley_cues=[{"shot_id": "SH01", "cue": "glass_clink", "time_sec": 1.2}],
    )
    out_file = save_sound_blueprint(tmp_path, bp)
    assert out_file.is_file()

    loaded = load_sound_blueprint(tmp_path, expected_contract_hash=contract.contract_hash())
    kwargs = sound_blueprint_to_postprod_kwargs(loaded)
    assert kwargs["room_preset"] == "int_dining"
    assert kwargs["room_tone_target_dbfs"] == -48.0
    assert kwargs["spectral_ducking"] is True
    assert kwargs["max_true_peak_dbtp"] == -1.5
    assert len(kwargs["silence_pockets"]) == 1
    assert kwargs["foley_cues"][0]["cue"] == "glass_clink"

    # Verify every key from sound_blueprint_to_mix_kwargs is accepted by mix_cinema_audio_pedalboard
    import inspect
    from studio.hollywood_audio import mix_cinema_audio_pedalboard

    mix_params = set(inspect.signature(mix_cinema_audio_pedalboard).parameters.keys())
    mix_kwargs = sound_blueprint_to_mix_kwargs(loaded)
    assert set(mix_kwargs.keys()).issubset(mix_params)

    # Stale contract hash detection
    with pytest.raises(HandoffIntegrityError, match="SOUND_BLUEPRINT_STALE_CONTRACT"):
        load_sound_blueprint(tmp_path, expected_contract_hash="deadbeef0000")

    # Tampered JSON file detection
    raw = json.loads(out_file.read_text(encoding="utf-8"))
    raw["room_tone_target_dbfs"] = -12.0
    out_file.write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises(HandoffIntegrityError, match="SOUND_BLUEPRINT_TAMPERED"):
        load_sound_blueprint(tmp_path)


def test_department_handoff_chain_sha256_and_human_ep_gate(tmp_path: Path) -> None:
    contract = _make_mini_contract()
    c_path = tmp_path / "production_contract.json"
    c_path.write_text(json.dumps(contract.to_dict()), encoding="utf-8")
    p_path = tmp_path / "compiled_prompts.json"
    p_path.write_text(json.dumps({"shots": ["SH01", "SH02"]}), encoding="utf-8")

    # Sign Dept 1 handoff
    d1_rec = sign_department_handoff(
        tmp_path,
        "d1",
        ["production_contract.json", "compiled_prompts.json"],
        signed_by="director-dp",
    )
    assert d1_rec["handoff_sha256"]

    # Attempting to enter Dept 2 without human EP concept approval must fail
    with pytest.raises(HandoffIntegrityError, match="EP_GATE_REQUIRED"):
        verify_department_handoff(tmp_path, target_dept="d2")

    # Automated AI actors, all 14 employee IDs, legacy qa-inspector & dept IDs are blocked from human EP gates
    for blocked_actor in ("qa-inspector", "visual-qa", "audio-blackbox-qa", "previz-artist", "d1", "d4"):
        with pytest.raises(HandoffIntegrityError, match="AUTOMATED_EP_APPROVAL_BLOCKED"):
            approve_ep_gate(tmp_path, "concept_approved", approved_by=blocked_actor)

    # Human EP signs concept gate -> Dept 2 verification passes
    approve_ep_gate(tmp_path, "concept_approved", approved_by="Producer Minh", note="Locked")
    res = verify_department_handoff(tmp_path, target_dept="d2")
    assert res["ok"] is True
    assert res["verified_predecessors"] == ["d1"]

    # Silent post-handoff edit to compiled_prompts.json is caught immediately by SHA-256
    p_path.write_text(json.dumps({"shots": ["SH01", "SH02", "SH99_SNEAKY"]}), encoding="utf-8")
    with pytest.raises(HandoffIntegrityError, match="HANDOFF_FILE_MODIFIED"):
        verify_department_handoff(tmp_path, target_dept="d2")


def test_batch_checkpoint_resume_and_credit_circuit_breaker(tmp_path: Path) -> None:
    save_batch_checkpoint(
        tmp_path,
        ["SH01", "SH02", "SH03", "SH04", "SH05"],
        provider="muse",
        batch_size=3,
        max_credits_budget=25,
    )
    record_batch_shot_progress(tmp_path, "SH01", status="verified_md5", credits_delta=10, md5="abc111")
    record_batch_shot_progress(tmp_path, "SH02", status="generated", credits_delta=10)

    batches = get_pending_shots_for_resume(tmp_path)
    # SH01 is verified_md5 -> skipped; remaining 4 shots grouped in batches of 3 + 1
    assert batches == [["SH02", "SH03", "SH04"], ["SH05"]]

    # Exceeding credit cap raises CreditBudgetExceededError
    with pytest.raises(CreditBudgetExceededError, match="CREDIT_BUDGET_EXCEEDED"):
        record_batch_shot_progress(tmp_path, "SH03", status="generated", credits_delta=10)


def test_rework_ticket_routing_and_max_2_rounds_escalation(tmp_path: Path) -> None:
    assert route_defect_to_owner("COSTUME_CONTINUITY_FAIL")[:2] == ("d2", "set-producer")
    assert route_defect_to_owner("FROZEN_SHOT_DETECTED")[:2] == ("d3", "vfx-repair-artist")
    assert route_defect_to_owner("LIPSYNC_DRIFT_DETECTED")[:2] == ("d3", "vfx-repair-artist")
    assert route_defect_to_owner("BGM_REPETITIVE_LOOP_FATIGUE")[:2] == ("d3", "audio-engineer")
    assert route_defect_to_owner("EARLY_TWIST_EXPOSITION_LEAK")[:2] == ("d1", "screenwriter")

    # Geometry Rescue routing -> 1.5 previz-artist (00_previz/ Blender base-image lock)
    for geo_code in (
        "PERSPECTIVE_WARP",
        "GEOMETRY_DISTORTION",
        "BUILDING_BEND",
        "SPATIAL_DRIFT",
        "CAMERA_TRAJECTORY_MISMATCH",
        "GREYBOX_BLEED_DETECTED",
        "PREVIZ_MISMATCH",
    ):
        dept, emp, action = route_defect_to_owner(geo_code)
        assert (dept, emp) == ("d1", "previz-artist"), geo_code
        assert "00_previz/" in action

    t_geo = create_rework_ticket(
        tmp_path,
        shot_id="SH09",
        defect_code="PERSPECTIVE_WARP",
        evidence="Curved street pillars on Muse take 1",
        raised_by="visual-qa",
    )
    assert t_geo.target_dept == "d1"
    assert t_geo.target_employee == "previz-artist"
    assert t_geo.raised_by == "visual-qa"
    assert t_geo.status == "OPEN"
    resolve_rework_ticket(tmp_path, t_geo.ticket_id, resolution_note="Locked clean_t0.png via Blender")

    t1 = create_rework_ticket(tmp_path, shot_id="SH04", defect_code="COSTUME_CONTINUITY_FAIL", evidence="Wrong jacket")
    assert t1.status == "OPEN"
    assert t1.round_number == 1
    assert t1.target_dept == "d2"
    assert t1.requires_human_decision is False

    t2 = create_rework_ticket(tmp_path, shot_id="SH04", defect_code="COSTUME_CONTINUITY_FAIL", evidence="Still wrong")
    assert t2.status == "OPEN"
    assert t2.round_number == 2

    # Round 3 exceeds max_rounds=2 -> automatically escalates to Executive Producer!
    t3 = create_rework_ticket(tmp_path, shot_id="SH04", defect_code="COSTUME_CONTINUITY_FAIL", evidence="Failed 3rd time")
    assert t3.status == "ESCALATED_TO_EP"
    assert t3.round_number == 3
    assert t3.requires_human_decision is True
    assert t3.target_employee == "executive-producer"

    resolved = resolve_rework_ticket(tmp_path, t1.ticket_id, resolution_note="Fixed in Variant B")
    assert resolved["status"] == "RESOLVED"


def test_live_studio_floor_page_and_api_endpoints(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    out_root = tmp_path / "output"
    data_root = tmp_path / "data"
    out_root.mkdir(parents=True, exist_ok=True)
    data_root.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(cfg, "OUTPUT_DIR", out_root)
    monkeypatch.setattr(cfg, "DATA_DIR", data_root)
    monkeypatch.setattr(film_service_mod, "OUTPUT_DIR", out_root)

    # Create a realistic synthetic project inside tmp_path/output/demo_movie
    proj = out_root / "demo_movie"
    proj.mkdir(parents=True, exist_ok=True)
    contract = _make_mini_contract()
    c_file = proj / "production_contract.json"
    c_file.write_text(json.dumps(contract.to_dict()), encoding="utf-8")
    # Age contract by 600s so screenwriter shows 'idle' + done_flag=True
    old_ts = time.time() - 600.0
    os.utime(c_file, (old_ts, old_ts))

    # Recent cinematography plan -> director-dp automatically detected as 'working'!
    (proj / "cinematography_plan.json").write_text(json.dumps({"shots": []}), encoding="utf-8")

    # Open rework ticket targeting vfx-repair-artist -> detected as 'blocked'!
    create_rework_ticket(proj, shot_id="SH02", defect_code="FROZEN_SHOT_DETECTED", evidence="Still frame")

    app = create_app(db=DB(data_root / "test_floor.db"))
    with TestClient(app) as client:
        # 1. HTML Page loads offline with 0 external CDN links
        page = client.get("/studio-floor")
        assert page.status_code == 200
        html = page.text
        assert "FLOW FILM STUDIO" in html
        assert "https://" not in html and "http://" not in html

        # 2. Live status reflects real artifacts + mtime + rework ticket
        st = client.get("/api/v4/studio-floor/status?project=demo_movie")
        assert st.status_code == 200
        body = st.json()
        assert body["ok"] is True
        assert body["project_id"] == "demo_movie"
        emps = {e["id"]: e for e in body["employees"]}
        assert len(emps) == 14
        assert emps["screenwriter"]["state"] == "idle"
        assert emps["screenwriter"]["done_flag"] is True
        assert emps["director-dp"]["state"] == "working"
        assert emps["director-dp"]["signal_source"] == "artifact_mtime"
        assert emps["previz-artist"]["state"] == "sleeping"
        assert emps["vfx-repair-artist"]["state"] == "blocked"
        assert emps["di-colorist"]["state"] == "sleeping"
        assert "visual-qa" in emps and "audio-blackbox-qa" in emps

        # 3. Live heartbeat overrides employee state immediately (including legacy `qa-inspector` -> `visual-qa` alias!)
        hb = client.post(
            "/api/v4/studio-floor/heartbeat",
            json={
                "employee_id": "di-colorist",
                "state": "working",
                "task": "Grading Kodak 2383",
                "project_id": "demo_movie",
            },
        )
        assert hb.status_code == 200
        hb_emps = {e["id"]: e for e in hb.json()["snapshot"]["employees"]}
        assert hb_emps["di-colorist"]["state"] == "working"
        assert hb_emps["di-colorist"]["task"] == "Grading Kodak 2383"

        hb_legacy = client.post(
            "/api/v4/studio-floor/heartbeat",
            json={
                "employee_id": "qa-inspector",
                "state": "working",
                "task": "Legacy QA heartbeat alias check",
                "project_id": "demo_movie",
            },
        )
        assert hb_legacy.status_code == 200
        assert hb_legacy.json()["heartbeat"]["employee_id"] == "visual-qa"
        hb_leg_emps = {e["id"]: e for e in hb_legacy.json()["snapshot"]["employees"]}
        assert hb_leg_emps["visual-qa"]["state"] == "working"
        assert hb_leg_emps["visual-qa"]["task"] == "Legacy QA heartbeat alias check"

        # 3b. Pre-existing legacy `qa-inspector` entry on disk in studio_floor_state.json resolves cleanly to `visual-qa`
        st_file = data_root / "studio_floor_state.json"
        raw_state = json.loads(st_file.read_text(encoding="utf-8"))
        raw_state["heartbeats"].pop("visual-qa", None)
        raw_state["heartbeats"]["qa-inspector"] = {
            "employee_id": "qa-inspector",
            "state": "working",
            "task": "Disk legacy heartbeat",
            "project_id": "demo_movie",
            "source": "legacy_disk",
            "expires_ts": time.time() + 120.0,
        }
        raw_state.setdefault("model_overrides", {})["qa-inspector"] = {
            "employee_id": "qa-inspector",
            "model": "gemini-4-argon-high",
            "model_short": "Argon High",
        }
        st_file.write_text(json.dumps(raw_state), encoding="utf-8")
        st_leg = client.get("/api/v4/studio-floor/status?project=demo_movie")
        assert st_leg.status_code == 200
        leg_emps = {e["id"]: e for e in st_leg.json()["employees"]}
        assert leg_emps["visual-qa"]["state"] == "working"
        assert leg_emps["visual-qa"]["task"] == "Disk legacy heartbeat"
        assert leg_emps["visual-qa"]["model"] == "gemini-4-argon-high"

        # 4. Reset clears manual heartbeat back to disk reality
        rst = client.post("/api/v4/studio-floor/reset", json={"project_id": "demo_movie"})
        assert rst.status_code == 200
        rst_emps = {e["id"]: e for e in rst.json()["snapshot"]["employees"]}
        assert rst_emps["di-colorist"]["state"] == "sleeping"

        # 5. Handoff inspection endpoint works
        ho = client.get("/api/v4/studio-floor/handoff?project=demo_movie")
        assert ho.status_code == 200
        assert len(ho.json()["rework_tickets"]) == 1

        # 6. Path traversal blocked strictly
        bad = client.get("/api/v4/studio-floor/status?project=../../etc")
        assert bad.status_code == 400

        # 7. Auto-Dispatch next-action & auto-wake immediately targets the open rework ticket owner
        na = client.get("/api/v4/studio-floor/next-action?project=demo_movie")
        assert na.status_code == 200
        assert na.json()["dispatch"]["stage"] == "rework_fix"
        assert "vfx-repair-artist" in na.json()["dispatch"]["wake_employees"]

        aw = client.post("/api/v4/studio-floor/auto-wake", json={"project_id": "demo_movie"})
        assert aw.status_code == 200
        assert aw.json()["dispatch"]["stage"] == "rework_fix"

        # 8. Pure-Gemini model switching via API works & strictly blocks Claude/GPT
        ok_mod = client.post(
            "/api/v4/studio-floor/model",
            json={"employee_id": "art-designer", "model": "gemini-4-neon-xhigh", "project_id": "demo_movie"},
        )
        assert ok_mod.status_code == 200
        m_emps = {e["id"]: e for e in ok_mod.json()["snapshot"]["employees"]}
        assert m_emps["art-designer"]["model"] == "gemini-4-neon-xhigh"
        assert m_emps["art-designer"]["model_short"] == "Neon XHigh"

        bad_mod = client.post(
            "/api/v4/studio-floor/model",
            json={"employee_id": "art-designer", "model": "claude-opus-4-6-thinking", "project_id": "demo_movie"},
        )
        assert bad_mod.status_code == 400
        assert "PURE_GEMINI_POLICY_BLOCKED" in bad_mod.json()["error"]

        # 9. Human EP 1-click approve endpoint blocks AI actors and accepts human signer
        bad_ep = client.post(
            "/api/v4/studio-floor/ep-approve",
            json={"project_id": "demo_movie", "gate_name": "concept_approved", "approved_by": "qa-inspector"},
        )
        assert bad_ep.status_code == 400
        ok_ep = client.post(
            "/api/v4/studio-floor/ep-approve",
            json={"project_id": "demo_movie", "gate_name": "concept_approved", "approved_by": "Producer Minh"},
        )
        assert ok_ep.status_code == 200
        assert ok_ep.json()["gate"]["approved"] is True


def test_auto_dispatch_full_lifecycle_progression(tmp_path: Path) -> None:
    from studio.auto_dispatch import compute_next_department_dispatch

    proj = tmp_path / "new_movie"
    proj.mkdir()

    # Stage 1A: empty project wakes 1.1 screenwriter
    p1a = compute_next_department_dispatch(proj)
    assert p1a["stage"] == "wave1a"
    assert "screenwriter" in p1a["wake_employees"]

    # Stage 1B: contract exists -> wakes 1.2 + 1.3 + 1.4 + 4.1 visual-qa + 4.3 studio-monitor in parallel (/swarm)
    contract = _make_mini_contract()
    (proj / "production_contract.json").write_text(json.dumps(contract.to_dict()), encoding="utf-8")
    p1b = compute_next_department_dispatch(proj)
    assert p1b["stage"] == "wave1b"
    assert p1b["use_swarm"] is True
    assert {"director-dp", "art-designer", "sound-architect", "visual-qa", "studio-monitor"}.issubset(
        set(p1b["wake_employees"])
    )

    # Selective Wave 1C Skip: static portrait close-up plan skips Blender cleanly -> EP Gate 1 (previz-artist sleeps 0 tokens)
    (proj / "cinematography_plan.json").write_text(
        json.dumps(
            {
                "shots": [
                    {"shot_id": "SH01", "scene_id": "SC01", "shot_size": "close_up", "camera_movement": {"movement_id": "locked_off_static"}},
                    {"shot_id": "SH02", "scene_id": "SC02", "shot_size": "medium_close_up", "camera_movement": {"movement_id": "static"}},
                ]
            }
        ),
        encoding="utf-8",
    )
    for fn in ("compiled_prompts.json", "reference_specs.json", "storyboard_specs.json"):
        (proj / fn).write_text("{}", encoding="utf-8")
    save_sound_blueprint(proj, build_sound_blueprint(contract))
    ep1_skip = compute_next_department_dispatch(proj)
    assert ep1_skip["stage"] == "ep_gate_concept"
    assert ep1_skip["requires_ep_action"] is True
    assert ep1_skip["ep_gate"] == "concept_approved"
    assert ep1_skip["wake_employees"] == ["visual-qa"]

    # Selective Wave 1C Wake: architectural wide / dolly shot requires Blender -> wakes 1.5 previz-artist BEFORE EP Gate 1!
    (proj / "cinematography_plan.json").write_text(
        json.dumps(
            {
                "shots": [
                    {"shot_id": "SH01", "scene_id": "SC01", "shot_size": "wide", "camera_movement": {"movement_id": "dolly_in"}},
                    {"shot_id": "SH02", "scene_id": "SC02", "shot_size": "close_up", "camera_movement": {"movement_id": "locked_off_static"}},
                ]
            }
        ),
        encoding="utf-8",
    )
    p1c = compute_next_department_dispatch(proj)
    assert p1c["stage"] == "wave1c_previz"
    assert p1c["dept_id"] == "d1"
    assert p1c["requires_ep_action"] is False
    assert p1c["wake_employees"] == ["previz-artist", "studio-monitor"]
    assert p1c["blender_required_shots"] == ["SH01"]

    # Once 1.5 previz-artist writes 00_previz/previz_manifest.json -> advances to Concept EP Gate!
    (proj / "00_previz").mkdir()
    (proj / "00_previz" / "previz_manifest.json").write_text(
        json.dumps({"shots": [{"shot_id": "SH01"}]}), encoding="utf-8"
    )
    ep1 = compute_next_department_dispatch(proj)
    assert ep1["stage"] == "ep_gate_concept"
    assert ep1["requires_ep_action"] is True
    assert ep1["ep_gate"] == "concept_approved"
    assert ep1["wake_employees"] == ["visual-qa"]

    # After human EP approves concept -> automatically wakes Dept 2 (set-producer + gen-operator)!
    approve_ep_gate(proj, "concept_approved", approved_by="Producer Minh")
    p2 = compute_next_department_dispatch(proj)
    assert p2["stage"] == "dept2"
    assert p2["use_swarm"] is False
    assert set(p2["wake_employees"]) == {"set-producer", "gen-operator"}

    # Once refs + all storyboard frames exist -> MUST wake Dept 4 visual-qa FIRST (never skip to EP Gate 2!)
    (proj / "00_references").mkdir()
    (proj / "00_references" / "REF_CHAR_A.png").write_bytes(b"ref-bytes")
    sb_dir = proj / "01_storyboard" / "frames"
    sb_dir.mkdir(parents=True)
    (sb_dir / "SH01.png").write_bytes(b"frame-sh01-v1")
    (sb_dir / "SH02.png").write_bytes(b"frame-sh02-v1")

    d4_gate2 = compute_next_department_dispatch(proj)
    assert d4_gate2["stage"] == "dept4_storyboard_qa"
    assert d4_gate2["dept_id"] == "d4"
    assert d4_gate2["requires_ep_action"] is False
    assert d4_gate2["wake_employees"] == ["visual-qa", "studio-monitor"]

    from studio.dept_handoff import (
        save_storyboard_qa_report,
        verify_storyboard_qa_report,
    )

    # Storyboard defects route directly to Dept 2 set-producer; Geometry defects route to 1.5 previz-artist!
    assert route_defect_to_owner("STORYBOARD_RACCORD_FAIL")[:2] == ("d2", "set-producer")
    assert route_defect_to_owner("STORYBOARD_PROP_TEXT_DEFECT")[:2] == ("d2", "set-producer")
    assert route_defect_to_owner("BUILDING_BEND")[:2] == ("d1", "previz-artist")

    # Block Neon author self-confirmation & block Dept 2 / audio-blackbox-qa writing Gate-2 Visual QA receipt
    with pytest.raises(SingleWriterViolationError):
        save_storyboard_qa_report(
            proj, status="PASS", inspected_shot_ids=["SH01", "SH02"],
            reviewer_model="gemini-4-hydrogen-xhigh", authored_by="set-producer",
        )
    with pytest.raises(SingleWriterViolationError):
        save_storyboard_qa_report(
            proj, status="PASS", inspected_shot_ids=["SH01", "SH02"],
            reviewer_model="gemini-4-hydrogen-xhigh", authored_by="audio-blackbox-qa",
        )
    with pytest.raises(HandoffIntegrityError, match="SELF_CONFIRMATION_QA_BLOCKED"):
        save_storyboard_qa_report(
            proj, status="PASS", inspected_shot_ids=["SH01", "SH02"],
            reviewer_model="gemini-4-neon-xhigh", authored_by="visual-qa",
        )

    # Geometry Rescue ReworkTicket immediately wakes 1.5 previz-artist (d1)!
    t_geo = create_rework_ticket(proj, shot_id="SH01", defect_code="GEOMETRY_DISTORTION", evidence="Warped corridor")
    assert t_geo.target_dept == "d1" and t_geo.target_employee == "previz-artist"
    geo_disp = compute_next_department_dispatch(proj)
    assert geo_disp["stage"] == "rework_fix"
    assert geo_disp["dept_id"] == "d1"
    assert geo_disp["wake_employees"] == ["previz-artist"]
    resolve_rework_ticket(proj, t_geo.ticket_id, resolution_note="Re-locked 3D corridor base image")

    # QA raises Storyboard ReworkTicket -> auto-dispatch wakes Dept 2 set-producer immediately
    t_sb = create_rework_ticket(proj, shot_id="SH02", defect_code="STORYBOARD_PROP_TEXT_DEFECT", evidence="Wrong stamp")
    assert t_sb.target_dept == "d2"
    rwk_disp = compute_next_department_dispatch(proj)
    assert rwk_disp["stage"] == "rework_fix"
    assert rwk_disp["wake_employees"] == ["set-producer"]

    # Patch frame, resolve ticket, and issue independent Hydrogen XHigh QA PASS -> unlocks EP Gate 2!
    (sb_dir / "SH02.png").write_bytes(b"frame-sh02-v2-fixed")
    resolve_rework_ticket(proj, t_sb.ticket_id, resolution_note="Patched SH02 stamp")
    save_storyboard_qa_report(
        proj, status="PASS", inspected_shot_ids=["SH01", "SH02"],
        reviewer_model="gemini-4-hydrogen-xhigh", authored_by="visual-qa",
        raccord_strips_checked=1, summary="2/2 full-res verified PASS",
    )
    ok_qa, reason_qa, _ = verify_storyboard_qa_report(proj, expected_shot_count=2)
    assert ok_qa is True and reason_qa == "PASS"

    ep2 = compute_next_department_dispatch(proj)
    assert ep2["stage"] == "ep_gate_storyboard"
    assert ep2["requires_ep_action"] is True
    assert ep2["ep_gate"] == "storyboard_approved"
    assert ep2["wake_employees"] == ["visual-qa"]

    # Any silent frame mutation after QA automatically invalidates digest and forces Dept 4 re-audit!
    (sb_dir / "SH01.png").write_bytes(b"frame-sh01-sneaky-edit")
    stale_disp = compute_next_department_dispatch(proj)
    assert stale_disp["stage"] == "dept4_storyboard_qa"
    assert stale_disp["qa_block_reason"] == "GATE2_STORYBOARD_QA_STALE_FRAMES"

    # Parallel Dept 4 Master QA & EP Gate 3 Release checks
    (proj / "04_audio").mkdir()
    (proj / "04_audio" / "mix.wav").write_bytes(b"wav")
    (proj / "05_master").mkdir()
    (proj / "05_master" / "edl.json").write_text("{}", encoding="utf-8")
    (proj / "05_master" / "NEW_MOVIE_MASTER.mp4").write_bytes(b"mp4")
    d4_master = compute_next_department_dispatch(proj)
    assert d4_master["stage"] == "dept4"
    assert d4_master["dept_id"] == "d4"
    assert d4_master["use_swarm"] is True
    assert d4_master["wake_employees"] == ["visual-qa", "audio-blackbox-qa", "studio-monitor"]

    (proj / "06_qa_reports").mkdir(exist_ok=True)
    (proj / "06_qa_reports" / "blackbox_audit_report.json").write_text("{}", encoding="utf-8")
    (proj / "06_qa_reports" / "release_decision.json").write_text("{}", encoding="utf-8")
    ep3 = compute_next_department_dispatch(proj)
    assert ep3["stage"] == "ep_gate_release"
    assert ep3["requires_ep_action"] is True
    assert ep3["ep_gate"] == "release_approved"
    assert ep3["wake_employees"] == ["audio-blackbox-qa"]

