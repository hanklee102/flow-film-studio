"""Offline deterministic unit & concurrency tests for the 4-Account Playwright MultiAccountMusePool."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
import time

from PIL import Image
import pytest
from starlette.testclient import TestClient

import main as cli_main
import studio.config as cfg
import studio.film_service as film_svc_mod
from studio.db import DB
from studio.muse import MuseAuthRequiredError, MusePage, MuseQuotaExhaustedError
from studio.muse_pool import (
    MultiAccountMusePool,
    MuseAccountSlot,
    MusePoolJob,
    PoolConsistencyError,
    _inspect_profile_auth,
    load_manifest_jobs,
    provision_pool_accounts,
)
from studio.server import create_app


def _make_dummy_png(path: Path, color: tuple[int, int, int] = (16, 120, 90)) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    im = Image.new("RGB", (640, 360), color=color)
    im.save(path, format="PNG")
    return path


def test_provision_4_isolated_accounts_and_db_sync(tmp_path: Path) -> None:
    db = DB(tmp_path / "studio.db")
    prof_root = tmp_path / "profiles"

    slots = provision_pool_accounts(db=db, count=4, profiles_root=prof_root, tabs_per_account=3)
    assert len(slots) == 4
    assert [s.slot_id for s in slots] == ["muse_1", "muse_2", "muse_3", "muse_4"]
    assert len({s.profile_dir for s in slots}) == 4
    for s in slots:
        assert Path(s.profile_dir).is_dir()
        assert s.db_account_id is not None

    # Idempotent second call must reuse the exact same DB accounts
    slots2 = provision_pool_accounts(db=db, count=4, profiles_root=prof_root, tabs_per_account=3)
    assert [s.db_account_id for s in slots2] == [s.db_account_id for s in slots]


def test_consistency_guards_block_mixed_tiers_duplicate_profiles_and_missing_first_frame(tmp_path: Path) -> None:
    p1 = tmp_path / "p1"
    p2 = tmp_path / "p2"
    ff = _make_dummy_png(tmp_path / "sb" / "SC01_SH001.png")
    job = MusePoolJob(
        shot_id="SC01_SH001",
        media_kind="video",
        prompt="Slow push in.",
        out_path=str(tmp_path / "out" / "SC01_SH001.mp4"),
        first_frame=str(ff),
        duration_sec=2,
    )

    # 1. Mixed model_tier blocked
    mixed_pool = MultiAccountMusePool(
        slots=[
            MuseAccountSlot(slot_id="muse_1", name="M1", profile_dir=str(p1), model_tier="muse_pro"),
            MuseAccountSlot(slot_id="muse_2", name="M2", profile_dir=str(p2), model_tier="muse_free"),
        ],
        mock_mode=True,
        strict_tier_lock=True,
    )
    with pytest.raises(PoolConsistencyError, match="model_tier"):
        mixed_pool.validate_pool_consistency([job], stage="2c_video")

    # 2. Duplicate profile_dir blocked
    dup_pool = MultiAccountMusePool(
        slots=[
            MuseAccountSlot(slot_id="muse_1", name="M1", profile_dir=str(p1)),
            MuseAccountSlot(slot_id="muse_2", name="M2", profile_dir=str(p1)),
        ],
        mock_mode=True,
    )
    with pytest.raises(PoolConsistencyError, match="profile"):
        dup_pool.validate_pool_consistency([job], stage="2c_video")

    # 3. Missing first_frame blocked in Step 2C I2V
    good_pool = MultiAccountMusePool(
        slots=[
            MuseAccountSlot(slot_id="muse_1", name="M1", profile_dir=str(p1)),
            MuseAccountSlot(slot_id="muse_2", name="M2", profile_dir=str(p2)),
        ],
        mock_mode=True,
        require_first_frame_for_i2v=True,
    )
    bad_job = MusePoolJob(
        shot_id="SC01_SH002",
        media_kind="video",
        prompt="No start frame.",
        out_path=str(tmp_path / "out" / "SC01_SH002.mp4"),
        first_frame=None,
    )
    with pytest.raises(PoolConsistencyError, match="first_frame"):
        good_pool.validate_pool_consistency([bad_job], stage="2c_video")

    # 4. Step 2A master refs automatically lock to 1 anchor account
    assert len(good_pool.active_slots(stage="2a_refs")) == 1
    assert len(good_pool.active_slots(stage="2c_video")) == 2


def test_4_account_concurrent_i2v_sharding_idempotent_resume_and_contact_strip(tmp_path: Path) -> None:
    proj = tmp_path / "demo_film"
    sb_dir = proj / "01_storyboard" / "frames"
    clips_dir = proj / "03_raw_clips"
    manifest_items = []
    for i in range(1, 9):
        sid = f"SC01_SH{i:03d}"
        ff = _make_dummy_png(sb_dir / f"{sid}.png", color=(20 + i * 20, 90, 80))
        manifest_items.append(
            {
                "shot_id": sid,
                "scene_id": "SC01",
                "planned_duration_frames": 48,
                "muse_duration_sec": 2,
                "aspect_ratio": "16:9",
                "delivery_mode": "SILENT",
                "local_first_frame": str(ff),
                "prompt": f"Cinematic shot {sid} coastal mansion dusk.",
            }
        )
    manifest_p = tmp_path / "vid_block_test.json"
    manifest_p.write_text(json.dumps({"items": manifest_items}, indent=2), encoding="utf-8")

    slots = provision_pool_accounts(count=4, profiles_root=tmp_path / "profiles", tabs_per_account=1)

    # Inject slight deterministic delay so all 4 workers share the 8-job queue cleanly
    def _slow_mock_factory(slot: MuseAccountSlot) -> MusePage:
        mp = MusePage(mock_mode=True)
        orig = mp.generate_media_on_fresh_thread

        async def _wrapped(**kwargs):
            await asyncio.sleep(0.05)
            return await orig(**kwargs)

        mp.generate_media_on_fresh_thread = _wrapped  # type: ignore[method-assign]
        return mp

    pool = MultiAccountMusePool(slots=slots, mock_mode=True, page_factory=_slow_mock_factory)
    res = asyncio.run(pool.run_manifest(manifest_p, proj, media_kind="video"))

    assert res["ok"] is True
    assert res["total"] == 8
    assert res["succeeded"] == 8
    assert res["failed"] == 0
    assert res["consistency"]["account_count"] == 4
    # Confirm multiple accounts participated concurrently
    used_accounts = [k for k, v in res["per_account_counts"].items() if v > 0]
    assert len(used_accounts) >= 3
    # Verify all 8 MP4s + contact strip + ArtifactRegistry + checkpoint exist
    for i in range(1, 9):
        assert (clips_dir / f"SC01_SH{i:03d}.mp4").is_file()
    assert res["contact_strip_path"] is not None
    assert Path(res["contact_strip_path"]).is_file()
    assert (proj / "06_qa_reports" / "artifact_registry.json").is_file()
    assert (clips_dir / "batch_checkpoint.json").is_file()

    # Re-run exact same manifest: 100% idempotent reuse (0 wasted generations)
    res2 = asyncio.run(pool.run_manifest(manifest_p, proj, media_kind="video"))
    assert res2["ok"] is True
    assert res2["reused"] == 8
    assert res2["succeeded"] == 0


def test_automatic_quarantine_and_failover_on_auth_and_quota_errors(tmp_path: Path) -> None:
    proj = tmp_path / "failover_film"
    jobs = []
    for i in range(1, 7):
        sid = f"SC02_SH{i:03d}"
        ff = _make_dummy_png(proj / "01_storyboard" / "frames" / f"{sid}.png")
        jobs.append(
            MusePoolJob(
                shot_id=sid,
                media_kind="video",
                prompt=f"Shot {sid}",
                out_path=str(proj / "03_raw_clips" / f"{sid}.mp4"),
                first_frame=str(ff),
                duration_sec=2,
            )
        )

    slots = provision_pool_accounts(count=4, profiles_root=tmp_path / "profiles", tabs_per_account=1)

    def _faulty_factory(slot: MuseAccountSlot) -> MusePage:
        mp = MusePage(mock_mode=True)
        orig = mp.generate_media_on_fresh_thread

        async def _maybe_fail(**kwargs):
            if slot.slot_id == "muse_2":
                raise MuseAuthRequiredError("CAPTCHA triggered on muse_2")
            if slot.slot_id == "muse_4":
                raise MuseQuotaExhaustedError("Daily credits exhausted on muse_4")
            await asyncio.sleep(0.03)
            return await orig(**kwargs)

        mp.generate_media_on_fresh_thread = _maybe_fail  # type: ignore[method-assign]
        return mp

    pool = MultiAccountMusePool(slots=slots, mock_mode=True, page_factory=_faulty_factory)
    res = asyncio.run(pool.run_jobs(jobs, project_dir=proj, stage="2c_video", build_contact_strip=False))

    assert res["ok"] is True
    assert res["succeeded"] == 6
    assert res["failed"] == 0
    assert "muse_2" in res["quarantined_accounts"]
    assert "muse_4" in res["quarantined_accounts"]
    assert res["per_account_counts"]["muse_2"] == 0
    assert res["per_account_counts"]["muse_4"] == 0
    assert (res["per_account_counts"]["muse_1"] + res["per_account_counts"]["muse_3"]) == 6


def test_web_api_and_cli_muse_pool_endpoints(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr(cfg, "OUTPUT_DIR", tmp_path / "output")
    monkeypatch.setattr(film_svc_mod, "OUTPUT_DIR", tmp_path / "output")
    monkeypatch.setattr(cfg, "PROFILES_DIR", tmp_path / "profiles")
    monkeypatch.setattr("studio.muse_pool.PROFILES_DIR", tmp_path / "profiles")

    db = DB(tmp_path / "studio.db")
    db.set_settings({"mode": "mock"})
    app = create_app(db=db)
    client = TestClient(app)

    r_prov = client.post("/api/muse-pool/provision", json={"accounts": 4, "mock_mode": True})
    assert r_prov.status_code == 200
    body = r_prov.json()
    assert body["ok"] is True
    assert body["data"]["total_slots"] == 4
    assert body["data"]["ready_slots"] == 4

    r_stat = client.get("/api/muse-pool/status")
    assert r_stat.status_code == 200
    assert r_stat.json()["data"]["total_slots"] == 4

    # CLI --muse-pool-status --mock
    monkeypatch.setattr(cfg, "DB_PATH", tmp_path / "studio.db")
    monkeypatch.setattr("studio.db.DB_PATH", tmp_path / "studio.db")
    rc = cli_main.main(["--muse-pool-status", "--mock", "--accounts", "4"])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["total_slots"] == 4
    assert out["ready_slots"] == 4


def test_inspect_profile_auth_rejects_anonymous_hatch_cookies_requires_hatch_sess(tmp_path: Path) -> None:
    import sqlite3

    # 1. Anonymous pre-login cookies (`hatch_native_auth_device`, `datr`, etc.) MUST NOT pass
    anon_dir = tmp_path / "muse_anon"
    anon_dir.mkdir(parents=True)
    anon_cookies = [
        {"name": "hatch_native_auth_device", "value": "dev123", "domain": "muse.ai", "path": "/"},
        {"name": "hatch_native_auth_csrf", "value": "csrf123", "domain": "muse.ai", "path": "/"},
        {"name": "__Host-hatch_one_tap", "value": "ot123", "domain": "muse.ai", "path": "/"},
        {"name": "datr", "value": "datr123", "domain": ".muse.ai", "path": "/"},
    ]
    (anon_dir / "cookies.json").write_text(json.dumps(anon_cookies), encoding="utf-8")
    assert _inspect_profile_auth(anon_dir) == (0, "missing")

    # 2. Empty hatch_sess MUST NOT pass
    empty_dir = tmp_path / "muse_empty"
    empty_dir.mkdir(parents=True)
    (empty_dir / "cookies.json").write_text(
        json.dumps([{"name": "hatch_sess", "value": "", "domain": ".muse.ai"}]),
        encoding="utf-8",
    )
    assert _inspect_profile_auth(empty_dir) == (0, "missing")

    # 3. Real hatch_sess in cookies.json MUST pass
    ok_dir = tmp_path / "muse_ok"
    ok_dir.mkdir(parents=True)
    (ok_dir / "cookies.json").write_text(
        json.dumps(anon_cookies + [{"name": "hatch_sess", "value": "real_token", "domain": ".muse.ai"}]),
        encoding="utf-8",
    )
    cnt, st = _inspect_profile_auth(ok_dir)
    assert cnt == 5 and st == "ok"

    # 4. Chromium SQLite DB with only anonymous hatch_native_auth_device MUST fail; with hatch_sess MUST pass
    db_anon = tmp_path / "muse_db_anon"
    (db_anon / "Default" / "Network").mkdir(parents=True)
    c1 = sqlite3.connect(db_anon / "Default" / "Network" / "Cookies")
    c1.execute("CREATE TABLE cookies (host_key TEXT, name TEXT, value TEXT, encrypted_value BLOB)")
    c1.execute("INSERT INTO cookies VALUES ('muse.ai', 'hatch_native_auth_device', '', X'0102')")
    c1.execute("INSERT INTO cookies VALUES ('.muse.ai', 'datr', '', X'0102')")
    c1.commit()
    c1.close()
    # Pad SQLite page size (>= 4096 bytes automatically with SQLite)
    assert _inspect_profile_auth(db_anon) == (0, "missing")

    c2 = sqlite3.connect(db_anon / "Default" / "Network" / "Cookies")
    c2.execute("INSERT INTO cookies VALUES ('.muse.ai', 'hatch_sess', '', X'0102')")
    c2.commit()
    c2.close()
    cnt2, st2 = _inspect_profile_auth(db_anon)
    assert cnt2 == 3 and st2 == "chromium_profile_ok"


def test_real_dept1_schemas_ref_storyboard_compiled_prompts_and_auto_dispatch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    proj = tmp_path / "cedar_demo"
    proj.mkdir()

    # 1. Step 2A: reference_specs.json -> anchored to 1 primary account
    ref_specs = {
        "aspect_ratio": "16:9",
        "character_references": [
            {"character_id": "CALEB", "filename": "REF_CHAR_CALEB.png", "relative_path": "00_references/REF_CHAR_CALEB.png", "prompt": "Portrait of Caleb."}
        ],
        "prop_references": [
            {"prop_id": "KEY", "filename": "REF_PROP_KEY.png", "relative_path": "00_references/REF_PROP_KEY.png", "prompt": "Brass key #7."}
        ],
        "location_references": [
            {"location_id": "HARBOR", "filename": "REF_LOC_HARBOR.png", "relative_path": "00_references/REF_LOC_HARBOR.png", "prompt": "Maine cedar harbor."}
        ],
    }
    ref_p = proj / "reference_specs.json"
    ref_p.write_text(json.dumps(ref_specs), encoding="utf-8")

    prof_root = tmp_path / "profiles"
    slots = provision_pool_accounts(count=4, profiles_root=prof_root, tabs_per_account=1)
    for s in slots:
        (Path(s.profile_dir) / "cookies.json").write_text(
            json.dumps([{"name": "hatch_sess", "value": f"sess_{s.slot_id}", "domain": ".muse.ai"}]),
            encoding="utf-8",
        )
    pool = MultiAccountMusePool(slots=slots, mock_mode=True)

    res_2a = asyncio.run(pool.run_manifest(ref_p, proj, media_kind="ref"))
    assert res_2a["ok"] is True
    assert res_2a["stage"] == "2a_refs"
    assert res_2a["succeeded"] == 3
    assert res_2a["consistency"]["account_count"] == 1
    assert (proj / "00_references" / "REF_CHAR_CALEB.png").is_file()

    # 2. Step 2B: storyboard_specs.json with relative visible_reference_paths
    sb_specs = {
        "aspect_ratio": "16:9",
        "shots": [
            {
                "shot_id": "SC01_SH001",
                "scene_id": "SC01",
                "prompt": "Establishing harbor shot.",
                "visible_reference_paths": ["00_references/REF_LOC_HARBOR.png"],
                "execution_route": "ai_video",
            },
            {
                "shot_id": "SC01_SH002",
                "scene_id": "SC01",
                "prompt": "Caleb holding brass key.",
                "visible_reference_paths": ["00_references/REF_CHAR_CALEB.png", "00_references/REF_PROP_KEY.png"],
                "execution_route": "ai_video",
            },
            {
                "shot_id": "SC01_SH003",
                "scene_id": "SC01",
                "prompt": "Title card insert.",
                "execution_route": "programmatic_insert",
            },
        ],
    }
    sb_p = proj / "storyboard_specs.json"
    sb_p.write_text(json.dumps(sb_specs), encoding="utf-8")
    sb_jobs = load_manifest_jobs(sb_p, proj, media_kind="image")
    assert [j.shot_id for j in sb_jobs] == ["SC01_SH001", "SC01_SH002"]
    assert len(sb_jobs[1].ref_images) == 2

    res_2b = asyncio.run(pool.run_manifest(sb_p, proj, media_kind="image"))
    assert res_2b["ok"] is True
    assert res_2b["stage"] == "2b_storyboard"
    assert res_2b["succeeded"] == 2
    assert (proj / "01_storyboard" / "frames" / "SC01_SH001.png").is_file()

    # 3. Step 2C: compiled_prompts.json using `full_prompt` + `recommended_muse_duration_sec`
    comp_specs = {
        "strict_aspect_ratio_lock": "16:9",
        "shots": [
            {
                "shot_id": "SC01_SH001",
                "scene_id": "SC01",
                "full_prompt": "Camera slow push in over Maine harbor.",
                "recommended_muse_duration_sec": 4,
                "planned_duration_frames": 96,
                "execution_route": "ai_video",
            },
            {
                "shot_id": "SC01_SH002",
                "scene_id": "SC01",
                "full_prompt": "Caleb gazes at brass key #7.",
                "recommended_muse_duration_sec": 4,
                "planned_duration_frames": 96,
                "execution_route": "ai_video",
            },
            {
                "shot_id": "SC01_SH003",
                "scene_id": "SC01",
                "full_prompt": "Programmatic insert skipped.",
                "execution_route": "programmatic_insert",
            },
        ],
    }
    cp_p = proj / "compiled_prompts.json"
    cp_p.write_text(json.dumps(comp_specs), encoding="utf-8")
    vid_jobs = load_manifest_jobs(cp_p, proj, media_kind="video")
    assert [j.shot_id for j in vid_jobs] == ["SC01_SH001", "SC01_SH002"]
    assert all(j.prompt and j.first_frame and Path(j.first_frame).is_file() for j in vid_jobs)

    res_2c = asyncio.run(pool.run_manifest(cp_p, proj, media_kind="video"))
    assert res_2c["ok"] is True
    assert res_2c["stage"] == "2c_video"
    assert res_2c["succeeded"] == 2

    # 4. Auto-dispatch automatically selects 4-account Playwright pool when >=2 profiles have hatch_sess
    from studio.auto_dispatch import compute_next_department_dispatch
    from studio.dept_handoff import approve_ep_gate

    monkeypatch.setattr(cfg, "PROFILES_DIR", prof_root)
    proj2 = tmp_path / "cedar_dispatch"
    proj2.mkdir()
    for fn in ("production_contract.json", "cinematography_plan.json", "compiled_prompts.json", "reference_specs.json", "storyboard_specs.json", "sound_blueprint.json"):
        (proj2 / fn).write_text("{}", encoding="utf-8")
    approve_ep_gate(proj2, "concept_approved", approved_by="Producer Minh")
    d2 = compute_next_department_dispatch(proj2)
    assert d2["stage"] == "dept2"
    assert d2["execution_mode"] == "muse_pool_4_playwright"
    assert d2["ready_muse_accounts"] == 4
    assert "--muse-pool-run" in d2["auto_prompt"]
