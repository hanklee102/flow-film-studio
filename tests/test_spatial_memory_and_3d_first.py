"""Offline unit & API tests for Self-Improving 3D Spatial Memory, Asset Bank, PBR Set Rig & QA_02B."""

from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np
import pytest
from starlette.testclient import TestClient

from studio import config as cfg
from studio import film_service as film_service_mod
from studio.blender_previz import (
    PBRMultiAngleSetSpec,
    build_pbr_cycles_set_script,
    build_single_angle_pixel_lock_jobs,
    select_location_3d_route,
)
from studio.db import DB
from studio.production_contract import (
    DialogueLineSpec,
    ProductionContract,
    ShotContractSpec,
)
from studio.qa_engine import CentralQAEngine
from studio.server import create_app
from studio.spatial_memory import (
    SpatialLearningMemory,
    SpatialMemoryError,
    build_spatial_continuity_proof_sheet,
    classify_location_scene_category,
    evaluate_anti_mirror_flip,
    evaluate_spatial_continuity_3d,
)


def _write_png(path: Path, bgr: np.ndarray) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    ok, buf = cv2.imencode(".png", bgr)
    assert ok
    path.write_bytes(buf.tobytes())
    return path


def _make_north_room_plate() -> np.ndarray:
    """Synthetic rectilinear 0-deg room view (window left, painting center, door right)."""
    img = np.full((360, 640, 3), (185, 200, 210), dtype=np.uint8)
    # Floor
    img[240:, :] = (70, 105, 145)
    # Wainscoting
    img[180:240, :] = (50, 75, 110)
    # Bright window left
    cv2.rectangle(img, (10, 40), (110, 220), (245, 245, 250), -1)
    cv2.rectangle(img, (10, 40), (110, 220), (60, 70, 80), 4)
    # Painting center-top
    cv2.rectangle(img, (240, 65), (400, 155), (45, 165, 210), -1)
    cv2.rectangle(img, (252, 77), (388, 143), (120, 110, 95), -1)
    # Double door edge right
    cv2.rectangle(img, (555, 35), (635, 245), (55, 85, 125), -1)
    cv2.rectangle(img, (555, 35), (635, 245), (30, 45, 65), 3)
    return img


def _make_south_room_plate() -> np.ndarray:
    """Synthetic rectilinear 180-deg opposite wall (wardrobe alcove + mannequin + red bench + mirror right)."""
    img = np.full((360, 640, 3), (185, 200, 210), dtype=np.uint8)
    img[240:, :] = (70, 105, 145)
    # Two dark cedar wardrobes left & right of central alcove
    cv2.rectangle(img, (130, 50), (265, 242), (40, 62, 92), -1)
    cv2.rectangle(img, (375, 50), (510, 242), (40, 62, 92), -1)
    cv2.rectangle(img, (130, 35), (510, 58), (35, 52, 78), -1)
    # Central mannequin silhouette + crimson velvet bench
    cv2.circle(img, (320, 145), 22, (160, 175, 190), -1)
    cv2.rectangle(img, (265, 225), (375, 255), (35, 35, 165), -1)
    # Standing mirror far right
    cv2.rectangle(img, (530, 85), (585, 248), (50, 175, 215), 5)
    return img


def _polish_with_texture(bgr: np.ndarray, *, seed: int = 7) -> np.ndarray:
    """Simulate photoreal texture enrichment preserving 3D edges cleanly."""
    rng = np.random.default_rng(seed)
    grain = rng.integers(-8, 9, size=bgr.shape, dtype=np.int16)
    out = np.clip(bgr.astype(np.int16) + grain, 0, 255).astype(np.uint8)
    # Subtle wood plank horizontal lines on floor (high-freq detail like Muse)
    for y in range(245, 360, 9):
        cv2.line(out, (0, y), (639, y), (58, 92, 130), 1)
    return out


def _minimal_contract() -> ProductionContract:
    return ProductionContract(
        production_id="test_spatial_prod",
        title="Test Spatial Film",
        screenplay_hash="abc123",
        target_duration_frames=144,
        shots=[
            ShotContractSpec(
                shot_id="SC01_SH01",
                shot_num=1,
                scene_id="SC01",
                planned_duration_frames=144,
                action="Interior room",
                framing="wide",
                camera="static",
            )
        ],
        approved_dialogue_manifest=[
            DialogueLineSpec(
                line_id="L01",
                scene_id="SC01",
                shot_id="SC01_SH01",
                speaker_id="CHAR_A",
                approved_text="Silence holds the room.",
                order_index=0,
                required=False,
            )
        ],
    )


def test_scene_category_classification() -> None:
    assert classify_location_scene_category("INT. EAST WING DRESSING CHAMBER") == "interior_room"
    assert classify_location_scene_category("EXT. ALPENFELD VILLAGE STREET", "half-timbered shops and cobblestones") == "exterior_architectural"
    assert classify_location_scene_category("EXT. SNOWY ALPINE MOUNTAIN RIDGE", "open valley forest and pine trees") == "exterior_nature_360"


def test_qa02b_pass_mirror_fail_drift_fail_and_cross_ref_block(tmp_path: Path) -> None:
    a_3d = _make_north_room_plate()
    b_3d = _make_south_room_plate()
    a_pol = _polish_with_texture(a_3d, seed=1)
    b_pol = _polish_with_texture(b_3d, seed=2)

    p_a3d = _write_png(tmp_path / "cam_000_axis_a_beauty.png", a_3d)
    p_b3d = _write_png(tmp_path / "cam_180_axis_b_beauty.png", b_3d)
    p_apol = _write_png(tmp_path / "cam_000_axis_a_polished.png", a_pol)
    p_bpol = _write_png(tmp_path / "cam_180_axis_b_polished.png", b_pol)

    # 1. Clean 3D-First PASS
    rep_ok = evaluate_spatial_continuity_3d(
        {"cam_000_axis_a": (p_a3d, p_apol), "cam_180_axis_b": (p_b3d, p_bpol)},
        mode="pbr_to_muse",
        ref_images_by_angle={"cam_000_axis_a": [p_a3d], "cam_180_axis_b": [p_b3d]},
    )
    assert rep_ok["status"] == "PASS", rep_ok
    assert rep_ok["metrics"]["min_struct_corr"] >= 0.95
    assert rep_ok["metrics"]["min_edge_recall_3px"] >= 0.90
    assert rep_ok["anti_mirror"]["mirror_flip_detected"] is False

    # Proof sheet renders cleanly
    proof_png = build_spatial_continuity_proof_sheet(
        [
            {"angle_key": "cam_000_axis_a", "label": "0 deg AXIS_A", "beauty_path": p_a3d, "polished_path": p_apol},
            {"angle_key": "cam_180_axis_b", "label": "180 deg AXIS_B", "beauty_path": p_b3d, "polished_path": p_bpol},
        ],
        rep_ok,
        tmp_path / "proof.png",
    )
    assert proof_png.is_file() and proof_png.stat().st_size > 1000

    # 2. Mirror-flip FAIL (AXIS_B is horizontal mirror of AXIS_A)
    p_mirror = _write_png(tmp_path / "cam_180_mirror.png", cv2.flip(a_pol, 1))
    am_bad = evaluate_anti_mirror_flip(p_apol, p_mirror)
    assert am_bad["mirror_flip_detected"] is True
    assert am_bad["pass"] is False

    rep_mirror = evaluate_spatial_continuity_3d(
        {"cam_000_axis_a": (p_a3d, p_apol), "cam_180_axis_b": (p_b3d, p_mirror)},
        mode="pbr_to_muse",
    )
    assert rep_mirror["status"] == "FAIL"
    assert "MIRROR_FLIP_DETECTED" in rep_mirror["issue_codes"]

    # 3. Cross-angle AXIS_A -> AXIS_B reference contamination FAIL
    rep_cross = evaluate_spatial_continuity_3d(
        {"cam_000_axis_a": (p_a3d, p_apol), "cam_180_axis_b": (p_b3d, p_bpol)},
        mode="pbr_to_muse",
        ref_images_by_angle={"cam_000_axis_a": [p_a3d], "cam_180_axis_b": [p_b3d, p_apol]},
    )
    assert rep_cross["status"] == "FAIL"
    assert "CROSS_ANGLE_AXIS_CONTAMINATION" in rep_cross["issue_codes"]


def test_self_improving_memory_anti_model_collapse_and_lora_export(tmp_path: Path) -> None:
    db_path = tmp_path / "learning.sqlite"
    bank_dir = tmp_path / "asset_bank"
    mem = SpatialLearningMemory(db_path=db_path, asset_bank_root=bank_dir)

    # Default empirical rules seeded automatically
    rec_int = mem.recommend_recipe(scene_category="interior_room")
    assert rec_int["recommended_route"] == "blender_pbr_cycles"
    assert rec_int["forbid_cross_angle_axis_ref"] is True
    assert any("dust motes" in tok.lower() for tok in rec_int["banned_prompt_tokens"])

    # Prompt sanitizer strips learned bad tokens
    cleaned, removed = mem.sanitize_polish_prompt(
        "Rich oak paneling, delicate winter sunlight dust motes, warm 35mm grain.",
        scene_category="interior_room",
    )
    assert "dust motes" not in cleaned.lower()
    assert removed

    # Record a run and test self-learning from Human EP REJECTED review with custom BAN_TOKEN
    pol_a = _write_png(tmp_path / "pol_a.png", _make_north_room_plate())
    pol_b = _write_png(tmp_path / "pol_b.png", _make_south_room_plate())
    run_bad = mem.record_run(
        production_id="film_1",
        location_slug="salon_test",
        scene_category="interior_room",
        pipeline_route="blender_pbr_cycles",
        qa_report={"status": "PASS", "metrics": {"min_struct_corr": 0.91}},
        output_paths={"polished": {"cam_000_axis_a": str(pol_a), "cam_180_axis_b": str(pol_b)}},
    )
    review_rej = mem.record_human_review(
        run_bad["run_id"],
        verdict="REJECTED",
        reviewer="Executive Producer",
        defect_tags=["CROSS_ANGLE_COLOR_DRIFT", "BAN_TOKEN:heavy lens flare"],
        notes="Too much flare and plaster color shifted.",
    )
    assert len(review_rej["distilled_rules"]) == 2
    cleaned2, removed2 = mem.sanitize_polish_prompt("Warm walls, heavy lens flare, quiet room.", scene_category="interior_room")
    assert "heavy lens flare" not in cleaned2.lower()
    assert "heavy lens flare" in [r.lower() for r in removed2]

    # Anti-Model-Collapse: automated actor CANNOT approve a run or promote a 3D asset
    run_good = mem.record_run(
        production_id="film_1",
        location_slug="dressing_golden",
        scene_category="interior_room",
        pipeline_route="blender_pbr_cycles",
        qa_report={"status": "PASS", "metrics": {"min_struct_corr": 0.92}},
        output_paths={"polished": {"cam_000_axis_a": str(pol_a), "cam_180_axis_b": str(pol_b)}},
    )
    with pytest.raises(SpatialMemoryError, match="AUTOMATED_SELF_APPROVAL_BLOCKED"):
        mem.record_human_review(run_good["run_id"], verdict="APPROVED", reviewer="ai_agent_auto")

    # Unapproved runs produce 0 images in LoRA training export!
    pack_empty = mem.export_lora_training_pack("pack_before_approval", style_trigger="crimson35mm")
    assert pack_empty["image_count"] == 0

    # Real Human EP approval unlocks BOTH LoRA export & Asset Bank promotion
    mem.record_human_review(run_good["run_id"], verdict="APPROVED", reviewer="DaoHuu_EP", notes="Approved 35mm quality")
    pack_ready = mem.export_lora_training_pack("pack_after_approval", style_trigger="crimson35mm")
    assert pack_ready["image_count"] == 2
    assert Path(pack_ready["manifest_path"]).is_file()
    for im_rec in pack_ready["images"]:
        assert Path(im_rec["image_path"]).is_file()
        assert "crimson35mm" in Path(im_rec["caption_path"]).read_text(encoding="utf-8")

    # 3D Asset Bank: staging -> human promotion -> recommended on future matching scenes
    dummy_blend = tmp_path / "palace_room.blend"
    dummy_blend.write_bytes(b"BLENDER-v402-DUMMY")
    staged = mem.register_asset_module(
        module_id="palace_room_19c",
        name="Palace Room 19c",
        category="interior_room",
        blend_path=dummy_blend,
        era_style="19th_century_palace",
        tags=["palace", "oak", "mirror"],
        qa_passed=True,
        human_approved=False,
    )
    assert staged["status"] == "STAGED"
    assert mem.find_matching_assets(category="interior_room", verified_only=True) == []

    with pytest.raises(SpatialMemoryError, match="AUTOMATED_SELF_APPROVAL_BLOCKED"):
        mem.promote_asset_module("palace_room_19c", approved_by="copilot-bot")

    promoted = mem.promote_asset_module("palace_room_19c", approved_by="DaoHuu_EP")
    assert promoted["status"] == "VERIFIED"
    assert "verified" in promoted["blend_path"].lower()
    rec_after = mem.recommend_recipe(scene_category="interior_room", location_description="palace mirror room", era_style="19th_century")
    assert len(rec_after["matching_3d_assets"]) == 1
    assert rec_after["matching_3d_assets"][0]["module_id"] == "palace_room_19c"


def test_blender_pbr_helpers_and_central_qa_gate_02b(tmp_path: Path) -> None:
    mem = SpatialLearningMemory(db_path=tmp_path / "mem.sqlite", asset_bank_root=tmp_path / "bank")
    route_int = select_location_3d_route("INT. PALACE DRESSING ROOM", memory=mem)
    assert route_int["recommended_route"] == "blender_pbr_cycles"
    route_nat = select_location_3d_route("EXT. ALPINE FOREST VALLEY", "snowy mountain wilderness", memory=mem)
    assert route_nat["recommended_route"] == "world_360_moge2"

    # Generated Blender Cycles PBR script must be valid Python syntax
    spec = PBRMultiAngleSetSpec(location_slug="test_room", samples=16)
    script_src = build_pbr_cycles_set_script(spec, tmp_path / "pbr_out")
    compile(script_src, "<pbr_cycles_script>", "exec")
    assert "CYCLES" in script_src and "OPTIX" in script_src

    # Single-angle pixel-lock job builder enforces 1 own-angle ref + strips banned tokens
    b_a = _write_png(tmp_path / "test_room_cam_000_axis_a_beauty.png", _make_north_room_plate())
    b_b = _write_png(tmp_path / "test_room_cam_180_axis_b_beauty.png", _make_south_room_plate())
    built = build_single_angle_pixel_lock_jobs(
        {"cam_000_axis_a": b_a, "cam_180_axis_b": b_b},
        common_prompt="Oak palace room with delicate winter sunlight dust motes and crisp 35mm grain.",
        angle_notes={"cam_000_axis_a": "North wall.", "cam_180_axis_b": "South wardrobe wall."},
        out_dir=tmp_path / "polished",
        location_slug="test_room",
        memory=mem,
    )
    assert len(built["jobs"]) == 2
    assert built["removed_banned_tokens"]
    for job in built["jobs"]:
        assert len(job.ref_images) == 1
        assert "dust motes" not in job.prompt.lower()
        assert "STRICT SINGLE-ANGLE GEOMETRY LOCK" in job.prompt
    # AXIS_B job must NOT reference AXIS_A image
    job_b = [j for j in built["jobs"] if "AXIS_B" in j.shot_id][0]
    assert "axis_a" not in job_b.ref_images[0].lower()

    # CentralQAEngine.gate_02b_spatial_continuity integration
    qa_engine = CentralQAEngine()
    contract = _minimal_contract()
    g_pass = qa_engine.gate_02b_spatial_continuity(
        contract,
        {
            "status": "PASS",
            "metrics": {"angles_checked": 4, "angles_passed": 4, "min_struct_corr": 0.90},
            "anti_mirror": {"center_roi_flip_corr": 0.19, "pass": True},
            "thresholds": {"min_struct_corr": 0.85},
            "issue_codes": [],
            "recommended_remediation": [],
        },
    )
    assert g_pass.gate_id == "QA_02B_SPATIAL_CONTINUITY"
    assert g_pass.status == "PASS"
    assert g_pass.blocks_release is False

    g_fail = qa_engine.gate_02b_spatial_continuity(
        contract,
        {
            "status": "FAIL",
            "metrics": {"angles_checked": 2, "angles_passed": 1, "min_struct_corr": 0.62},
            "anti_mirror": {"center_roi_flip_corr": 0.82, "mirror_flip_detected": True},
            "issue_codes": ["MIRROR_FLIP_DETECTED"],
            "recommended_remediation": ["Re-render AXIS_B from Blender 180 deg."],
        },
    )
    assert g_fail.status == "FAIL"
    assert g_fail.blocks_release is True


def test_spatial_memory_api_routes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cfg, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(cfg, "OUTPUT_DIR", tmp_path / "output")
    monkeypatch.setattr(film_service_mod, "OUTPUT_DIR", tmp_path / "output")
    monkeypatch.setenv("FLOW_STUDIO_3D_ASSET_BANK", str(tmp_path / "bank"))
    monkeypatch.delenv("FLOW_STUDIO_LEARNING_DB", raising=False)
    (tmp_path / "data").mkdir(parents=True, exist_ok=True)
    (tmp_path / "output").mkdir(parents=True, exist_ok=True)

    app = create_app(db=DB(tmp_path / "data" / "test.db"))
    with TestClient(app) as client:
        r_sum = client.get("/api/spatial-memory/summary")
        assert r_sum.status_code == 200
        body = r_sum.json()
        assert body["ok"] is True
        assert body["active_learned_rules"] >= 5

        r_rules = client.get("/api/spatial-memory/rules", params={"scene_category": "interior_room"})
        assert r_rules.status_code == 200
        assert len(r_rules.json()["rules"]) >= 3

        r_rec = client.post(
            "/api/spatial-memory/recommend",
            json={"location_name": "INT. ROYAL SALON", "era_style": "19th_century"},
        )
        assert r_rec.status_code == 200
        rec = r_rec.json()["recommendation"]
        assert rec["scene_category"] == "interior_room"
        assert rec["recommended_route"] == "blender_pbr_cycles"

        # Seed a run & verify automated self-approval is rejected with HTTP 400 while real EP succeeds
        mem = SpatialLearningMemory()
        run = mem.record_run(
            production_id="api_test",
            location_slug="royal_salon",
            scene_category="interior_room",
            pipeline_route="blender_pbr_cycles",
            qa_report={"status": "PASS", "metrics": {"min_struct_corr": 0.91}},
        )
        r_bot = client.post(
            "/api/spatial-memory/review",
            json={"run_id": run["run_id"], "verdict": "APPROVED", "reviewer": "ai_agent_auto"},
        )
        assert r_bot.status_code == 400
        assert "AUTOMATED_SELF_APPROVAL_BLOCKED" in r_bot.json()["error"]

        r_ep = client.post(
            "/api/spatial-memory/review",
            json={"run_id": run["run_id"], "verdict": "APPROVED", "reviewer": "DaoHuu_EP", "notes": "Clean 3D lock"},
        )
        assert r_ep.status_code == 200
        assert r_ep.json()["run"]["human_verdict"] == "APPROVED"


def test_muse_pool_skip_existing_valid_does_not_self_unlink(tmp_path: Path) -> None:
    """Regression guard: when out_path.stem != shot_id (e.g. *_polished.png), skip_existing_valid must REUSE, never delete."""
    import asyncio
    from studio.muse_pool import MuseAccountSlot, MusePoolJob, MultiAccountMusePool

    out_png = _write_png(tmp_path / "set01_cam_000_axis_a_polished.png", _make_north_room_plate())
    slot = MuseAccountSlot(slot_id="muse_mock", name="Mock", profile_dir=str(tmp_path / "prof"))
    pool = MultiAccountMusePool(slots=[slot], mock_mode=True)
    job = MusePoolJob(
        shot_id="SET01_CAM_000_AXIS_A",
        media_kind="image",
        prompt="test",
        out_path=str(out_png),
        aspect_ratio="16:9",
        duration_sec=0,
    )
    res = asyncio.run(pool.run_jobs([job], project_dir=tmp_path, stage="2b_storyboard", skip_existing_valid=True))
    assert res["ok"] is True
    assert res["reused"] == 1
    assert res["succeeded"] == 0
    assert out_png.is_file()
