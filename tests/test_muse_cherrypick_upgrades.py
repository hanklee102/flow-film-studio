"""Tests for the 3 cherry-picked Muse & pre-production upgrades:
1. Anti-subjectification HEX color palette & visual_cause in EMOTION_PROFILES + prompt compiler
2. ASCII basename guard (with Unicode-safe Windows decode) & strict aspect ratio lock in preflight
3. Pre-production Tech Breakdown (.xlsx) & Literary Script (.html) exporter + API + CLI
"""

from __future__ import annotations

import json
from pathlib import Path
import re
import subprocess
import sys

import cv2
import numpy as np
from openpyxl import load_workbook
import pytest
from starlette.testclient import TestClient

from studio.artifact_registry import ArtifactRegistry
from studio.cinematography import (
    EMOTION_PROFILES,
    CinematographyDirector,
    compile_cinematic_muse_prompt,
    evaluate_provider_batch_readiness,
    get_emotion_visual_palette,
    run_character_reference_preflight,
    sanitize_ascii_filename,
)
from studio.db import DB
from studio.preprod_export import export_preprod_package
from studio.production_contract import (
    AudioDeliverySpec,
    CharacterSpec,
    DialogueLineSpec,
    ProductionContract,
    PropSpec,
    ResolutionSpec,
    SceneSpec,
    ShotContractSpec,
)
from studio.server import create_app


def _make_textured_png(path: Path, *, width: int, height: int, seed: int = 1) -> Path:
    """Create a deterministic textured PNG safely even when path contains non-ASCII chars on Windows."""
    path.parent.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(seed)
    img = rng.integers(30, 210, size=(height, width, 3), dtype=np.uint8)
    for x in range(0, width, 24):
        cv2.line(img, (x, 0), (x, height), (220, 230, 225), 2)
    for y in range(0, height, 24):
        cv2.line(img, (0, y), (width, y), (40, 60, 50), 2)
    cv2.circle(img, (width // 2, height // 2), min(width, height) // 4, (180, 195, 215), -1)
    ok, buf = cv2.imencode(".png", img)
    assert ok
    path.write_bytes(buf.tobytes())
    return path


def _build_contract(
    *,
    ethan_ref: Path,
    vanessa_ref: Path,
    ring_ref: Path | None = None,
    aspect_ratio: str = "16:9",
    width: int = 1920,
    height: int = 1080,
    title: str = "Echoes of the Chapel",
    action_text: str = "Ethan sets the envelope on the table.",
) -> ProductionContract:
    props = {}
    if ring_ref is not None:
        props["RING"] = PropSpec(
            prop_id="RING",
            name="Gold Signet Ring",
            description="Engraved heirloom ring",
            reference_asset_path=str(ring_ref),
        )
    return ProductionContract(
        production_id="cp_prod_01",
        title=title,
        fps_num=24,
        fps_den=1,
        target_duration_frames=96,
        resolution=ResolutionSpec(width=width, height=height, aspect_ratio=aspect_ratio),
        audio_delivery_spec=AudioDeliverySpec(),
        character_registry={
            "ETHAN": CharacterSpec(
                character_id="ETHAN",
                display_name="Ethan Carter",
                role="Groom in black tuxedo",
                voice_profile="baritone warm",
                reference_asset_path=str(ethan_ref),
            ),
            "VANESSA": CharacterSpec(
                character_id="VANESSA",
                display_name="Vanessa Reed",
                role="Bride in ivory gown",
                voice_profile="alto clear",
                reference_asset_path=str(vanessa_ref),
            ),
        },
        prop_registry=props,
        scene_registry=[
            SceneSpec(
                scene_id="SC01",
                scene_num=1,
                title="Vestibule Confrontation",
                location_id="chapel_vestibule",
                target_frames=96,
                crowd_state="empty",
            )
        ],
        approved_dialogue_manifest=[
            DialogueLineSpec(
                line_id="DL001",
                scene_id="SC01",
                shot_id="SC01_SH001",
                speaker_id="ETHAN",
                approved_text="Look at the ledger before you answer.",
                order_index=1,
                emotion="confrontation",
            ),
            DialogueLineSpec(
                line_id="DL002",
                scene_id="SC01",
                shot_id="SC01_SH002",
                speaker_id="VANESSA",
                approved_text="I signed nothing under my real name.",
                order_index=2,
                emotion="discovery_betrayal",
            ),
        ],
        shots=[
            ShotContractSpec(
                shot_id="SC01_SH001",
                shot_num=1,
                scene_id="SC01",
                planned_duration_frames=48,
                character_ids=("ETHAN",),
                prop_ids=("RING",) if ring_ref else (),
                dialogue_line_ids=("DL001",),
                action=action_text,
                framing="medium_close_up",
                camera="slow_push_in",
            ),
            ShotContractSpec(
                shot_id="SC01_SH002",
                shot_num=2,
                scene_id="SC01",
                planned_duration_frames=48,
                character_ids=("VANESSA",),
                dialogue_line_ids=("DL002",),
                action="Vanessa freezes beside the carved oak doorway.",
                framing="close_up",
                camera="locked_off_static",
            ),
        ],
    )


# ---------------------------------------------------------------------------
# 1. Anti-Subjectification HEX Palette & visual_cause
# ---------------------------------------------------------------------------


def test_01_emotion_profiles_have_valid_hex_palettes_and_safe_visual_cause():
    hex_re = re.compile(r"^#[0-9A-F]{6}$")
    crowd_re = re.compile(r"\b(guests?|crowds?|audience|spectators?|applaud(?:ing)?|cheering|congregation|bystanders?)\b", re.I)

    assert len(EMOTION_PROFILES) >= 8
    for core_emo in (
        "suspicion",
        "discovery_betrayal",
        "confrontation",
        "shock",
        "rising_tension",
        "emotional_vulnerability",
        "power_shift",
        "emotional_resolution",
    ):
        assert core_emo in EMOTION_PROFILES
    for emo, prof in EMOTION_PROFILES.items():
        palette = prof.get("color_palette_hex")
        assert isinstance(palette, tuple) and len(palette) == 3, f"{emo} palette invalid"
        for hx in palette:
            assert hex_re.match(hx), f"{emo} invalid hex {hx}"
        vc = str(prof.get("visual_cause") or "").strip()
        assert len(vc) >= 25
        assert not crowd_re.search(vc), f"{emo} visual_cause contains crowd word"

    pal = get_emotion_visual_palette("power_shift")
    assert pal["emotion"] == "power_shift"
    assert pal["color_palette_hex"] == ["#2D4F4A", "#121A18", "#D4AF37"]

    fallback = get_emotion_visual_palette("nonexistent_emotion_xyz")
    assert fallback["emotion"] == "rising_tension"
    assert len(fallback["color_palette_hex"]) == 3


def test_02_prompt_compiler_injects_hex_palette_visual_cause_and_aspect_lock():
    director = CinematographyDirector(provider="muse_video_default")
    shot = director.direct_shot(
        shot_id="SC01_SH001",
        scene_id="SC01",
        story_beat="Ledger Reveal",
        emotion="discovery_betrayal",
        emotion_intensity=0.75,
        duration_frames=48,
        active_speaker_id="ETHAN",
        visible_characters=["ETHAN"],
        dialogue_text="Look at the ledger.",
    )
    sc_empty = SceneSpec(scene_id="SC01", scene_num=1, title="Vestibule", crowd_state="empty")

    compiled = compile_cinematic_muse_prompt(
        shot,
        scene_spec=sc_empty,
        strict_aspect_ratio_lock="9:16",
    )
    assert compiled.color_palette_hex == ["#8C2D2D", "#1A1D24", "#D9A441"]
    assert "#8C2D2D" in compiled.sections["1_SCENE_CONTEXT"]
    assert "Visual Cause:" in compiled.sections["1_SCENE_CONTEXT"]
    assert "STRICT ASPECT RATIO LOCK: 9:16" in compiled.sections["6_COMPOSITION_AND_SHOT_SIZE"]
    assert not any("CROWD_CONTINUITY_CONFLICT" in w for w in compiled.warnings)

    compiled_no_color = compile_cinematic_muse_prompt(shot, include_color_palette=False)
    assert compiled_no_color.color_palette_hex == []
    assert compiled_no_color.visual_cause == ""
    assert "Color Palette Lock (HEX):" not in compiled_no_color.sections["1_SCENE_CONTEXT"]


# ---------------------------------------------------------------------------
# 2. ASCII Filename Guard & Strict Aspect Ratio Lock
# ---------------------------------------------------------------------------


def test_03_sanitize_ascii_filename_variants():
    assert sanitize_ascii_filename("Đoàn_Quân_1.PNG") == "Doan_Quan_1.png"
    assert sanitize_ascii_filename("nhân_vật_chính.png") == "nhan_vat_chinh.png"
    assert sanitize_ascii_filename("测试图.png") == "asset.png"
    assert sanitize_ascii_filename("hero (v2)!.JPG") == "hero_v2.jpg"
    assert sanitize_ascii_filename("Phim Mới 2026") == "Phim_Moi_2026"


def test_04_preflight_ascii_guard_and_strict_aspect_ratio_lock(tmp_path: Path):
    # Non-ASCII basename fails with suggested ASCII name and decodes width/height properly on Windows
    bad_name_ref = _make_textured_png(tmp_path / "refs" / "nhân_vật_chính.png", width=640, height=360, seed=1)
    good_ref = _make_textured_png(tmp_path / "thư_mục_việt" / "vanessa_16x9.png", width=640, height=360, seed=2)
    contract_unicode = _build_contract(ethan_ref=bad_name_ref, vanessa_ref=good_ref)

    rep_unicode = run_character_reference_preflight(contract_unicode)
    assert rep_unicode.status == "FAIL"
    ethan_check = next(c for c in rep_unicode.checks if c.asset_key == "ETHAN")
    vanessa_check = next(c for c in rep_unicode.checks if c.asset_key == "VANESSA")
    assert ethan_check.width == 640 and ethan_check.height == 360
    assert ethan_check.ascii_filename_ok is False
    assert any("non_ascii_filename:nhân_vật_chính.png" in i for i in ethan_check.issues)
    assert any("suggested:nhan_vat_chinh.png" in i for i in ethan_check.issues)
    # Parent directory with Unicode does NOT fail when basename is ASCII
    assert vanessa_check.status == "PASS"
    assert vanessa_check.ascii_filename_ok is True

    # Square 384x384 refs against 16:9 contract: warning when unlocked, FAIL/BLOCKED when locked
    sq_e = _make_textured_png(tmp_path / "sq" / "ethan.png", width=384, height=384, seed=3)
    sq_v = _make_textured_png(tmp_path / "sq" / "vanessa.png", width=384, height=384, seed=4)
    contract_sq = _build_contract(ethan_ref=sq_e, vanessa_ref=sq_v)

    rep_soft = run_character_reference_preflight(contract_sq, strict_aspect_ratio_lock=False)
    assert rep_soft.status == "PASS"
    assert rep_soft.checks[0].aspect_ratio_ok is False
    assert len(rep_soft.warnings) == 2

    rep_strict = run_character_reference_preflight(contract_sq, strict_aspect_ratio_lock=True)
    assert rep_strict.status == "FAIL"
    assert any("aspect_ratio_mismatch:384x384" in r for r in rep_strict.blocking_reasons)

    reg = ArtifactRegistry(tmp_path / "reg.json")
    dec_blocked = evaluate_provider_batch_readiness(
        contract_sq,
        work_dir=tmp_path / "br_blocked",
        registry=reg,
        strict_aspect_ratio_lock=True,
    )
    assert dec_blocked.decision == "BLOCKED_FOR_BATCH"
    assert dec_blocked.approved_for_batch is False
    assert dec_blocked.pillars["identity_consistency"]["strict_aspect_ratio_lock"] is True

    # True 16:9 ASCII refs pass strict lock end-to-end
    w_e = _make_textured_png(tmp_path / "wide" / "ethan.png", width=640, height=360, seed=5)
    w_v = _make_textured_png(tmp_path / "wide" / "vanessa.png", width=640, height=360, seed=6)
    contract_wide = _build_contract(ethan_ref=w_e, vanessa_ref=w_v)
    dec_ok = evaluate_provider_batch_readiness(
        contract_wide,
        work_dir=tmp_path / "br_ok",
        registry=reg,
        strict_aspect_ratio_lock=True,
    )
    assert dec_ok.decision == "APPROVED_FOR_BATCH"
    assert dec_ok.approved_for_batch is True


# ---------------------------------------------------------------------------
# 3. Pre-Production .xlsx & .html Export + API + CLI
# ---------------------------------------------------------------------------


def test_05_preprod_export_xlsx_and_html(tmp_path: Path):
    w_e = _make_textured_png(tmp_path / "refs" / "ethan.png", width=640, height=360, seed=11)
    w_v = _make_textured_png(tmp_path / "refs" / "vanessa.png", width=640, height=360, seed=12)
    bad_prop = _make_textured_png(tmp_path / "refs" / "nhẫn_cưới.png", width=640, height=360, seed=13)
    contract = _build_contract(
        ethan_ref=w_e,
        vanessa_ref=w_v,
        ring_ref=bad_prop,
        title='Chapel & <script>alert(1)</script> "Drama"',
        action_text="Ethan opens the <ledger> carefully.",
    )

    director = CinematographyDirector(provider="muse_video_default")
    plan = director.direct_film(
        production_id=contract.production_id,
        fps=24,
        target_duration_frames=96,
        shot_inputs=[
            {
                "shot_id": "SC01_SH001",
                "scene_id": "SC01",
                "story_beat": "Ledger Confrontation",
                "emotion": "confrontation",
                "emotion_intensity": 0.75,
                "duration_frames": 48,
                "active_speaker_id": "ETHAN",
                "visible_characters": ["ETHAN"],
                "dialogue_text": "Look at the ledger before you answer.",
                "prop_state": ["RING"],
            },
            {
                "shot_id": "SC01_SH002",
                "scene_id": "SC01",
                "story_beat": "Doorway Freeze",
                "emotion": "discovery_betrayal",
                "emotion_intensity": 0.8,
                "duration_frames": 48,
                "active_speaker_id": "VANESSA",
                "visible_characters": ["VANESSA"],
                "dialogue_text": "I signed nothing under my real name.",
                "transition_out": "dissolve",
            },
        ],
    )

    pkg = export_preprod_package(contract, tmp_path / "exports", cinematography_plan=plan)
    assert pkg["ok"] is True
    xlsx_path = Path(pkg["exports"]["xlsx"]["path"])
    html_path = Path(pkg["exports"]["html"]["path"])
    assert xlsx_path.is_file() and html_path.is_file()
    assert len(pkg["exports"]["xlsx"]["sha256"]) == 64
    assert len(pkg["exports"]["html"]["sha256"]) == 64

    wb = load_workbook(xlsx_path)
    assert wb.sheetnames == ["Overview", "Tech_Breakdown", "Characters_Props", "Scene_Schedule"]

    ws_tb = wb["Tech_Breakdown"]
    assert ws_tb.cell(2, 2).value == "SC01_SH001"
    assert ws_tb.cell(2, 6).value == "00:00:00:00"
    assert ws_tb.cell(3, 6).value == "00:00:02:00"
    assert "#B85C38" in str(ws_tb.cell(2, 16).value)
    swatch_fill = ws_tb.cell(2, 15).fill
    assert swatch_fill.fill_type == "solid"
    assert str(swatch_fill.fgColor.rgb or "").endswith("B85C38")
    assert ws_tb.cell(4, 1).value == "TOTAL"
    assert ws_tb.cell(4, 8).value == 96

    ws_cp = wb["Characters_Props"]
    cp_rows = list(ws_cp.iter_rows(values_only=True))
    prop_rows = [r for r in cp_rows if r and r[0] == "PROP"]
    assert len(prop_rows) == 1
    assert prop_rows[0][6] == "NO"
    assert prop_rows[0][7] == "nhan_cuoi.png"

    html_txt = html_path.read_text(encoding="utf-8")
    assert "<script>" not in html_txt
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html_txt
    assert "&lt;ledger&gt;" in html_txt
    assert "#050E0B" in html_txt and "#10B981" in html_txt
    assert "@media print" in html_txt
    assert "SCENE 01" in html_txt
    assert "Look at the ledger before you answer." in html_txt
    assert "DISSOLVE TO:" in html_txt


def test_06_server_endpoints_and_cli_export_preprod(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    import studio.config as cfg_mod
    import studio.film_service as fs_mod

    monkeypatch.setenv("FLOW_STUDIO_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("FLOW_STUDIO_OUTPUT_DIR", str(tmp_path / "out"))
    monkeypatch.setattr(cfg_mod, "OUTPUT_DIR", tmp_path / "out")
    monkeypatch.setattr(fs_mod, "OUTPUT_DIR", tmp_path / "out")

    db = DB(tmp_path / "data" / "cherrypick.db")
    app = create_app(db=db)
    client = TestClient(app)

    mv_res = client.get("/api/v4/cinematography/movements")
    assert mv_res.status_code == 200
    mv_data = mv_res.json()
    assert "emotion_profile_details" in mv_data
    assert mv_data["emotion_profile_details"]["shock"]["color_palette_hex"] == ["#C83E37", "#0F131A", "#F2E9E4"]

    sq_e = _make_textured_png(tmp_path / "refs" / "ethan.png", width=384, height=384, seed=21)
    sq_v = _make_textured_png(tmp_path / "refs" / "vanessa.png", width=384, height=384, seed=22)

    cr = client.post("/api/film", json={"name": "Preprod API Film", "idea": "Vestibule drama"})
    assert cr.status_code == 200
    fid = int(cr.json()["id"])

    db.update_film(
        fid,
        bible={
            "visual_style": "35mm prestige drama",
            "budget": {"minutes": 0.1, "total_sec": 12, "shot_sec": 6, "shot_count": 2},
            "characters": [
                {"id": "ETHAN", "name": "Ethan", "role": "Groom", "wardrobe": "Black tuxedo", "image_path": str(sq_e)},
                {"id": "VANESSA", "name": "Vanessa", "role": "Bride", "wardrobe": "White gown", "image_path": str(sq_v)},
            ],
            "scenes": [{"scene_num": 1, "title": "Chapel", "location_id": "chapel", "sides": {"ETHAN": "right", "VANESSA": "left"}}],
            "shots": [
                {"shot_num": 1, "scene_num": 1, "duration_sec": 6, "speaker": "ETHAN", "dialogue": "Stop the ceremony."},
                {"shot_num": 2, "scene_num": 1, "duration_sec": 6, "speaker": "VANESSA", "dialogue": "What are you doing?"},
            ],
        },
        refs=[
            {"id": "ETHAN", "kind": "character", "name": "Ethan", "image_path": str(sq_e)},
            {"id": "VANESSA", "kind": "character", "name": "Vanessa", "image_path": str(sq_v)},
        ],
    )

    # Strict aspect ratio lock over HTTP detects square refs against 16:9 contract
    pf_strict = client.post(
        f"/api/v4/films/{fid}/cinematography/preflight",
        json={"strict_aspect_ratio_lock": True},
    )
    assert pf_strict.status_code == 200
    assert pf_strict.json()["decision"] == "BLOCKED_FOR_BATCH"

    # Prompt preview endpoint supports strict_aspect_ratio_lock
    cplan = client.get(f"/api/v4/films/{fid}/cinematography").json()["plan"]
    pv_res = client.post(
        "/api/v4/cinematography/prompt-preview",
        json={"shot": cplan["shots"][0], "strict_aspect_ratio_lock": "16:9"},
    )
    assert pv_res.status_code == 200
    assert "STRICT ASPECT RATIO LOCK: 16:9" in pv_res.json()["prompt_preview"]["full_prompt"]

    # Export pre-production package over HTTP
    exp_res = client.post(f"/api/v4/films/{fid}/preprod/export", json={})
    assert exp_res.status_code == 200
    exp_data = exp_res.json()
    assert exp_data["ok"] is True
    assert Path(exp_data["exports"]["xlsx"]["path"]).is_file()
    assert Path(exp_data["exports"]["html"]["path"]).is_file()

    # CLI --export-preprod
    contract = _build_contract(ethan_ref=sq_e, vanessa_ref=sq_v)
    c_json = tmp_path / "contract.json"
    contract.save(c_json)
    cli_out = tmp_path / "cli_exports"
    proc = subprocess.run(
        [sys.executable, "main.py", "--export-preprod", str(c_json), "--out-dir", str(cli_out)],
        cwd=str(Path(__file__).resolve().parents[1]),
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    parsed = json.loads(proc.stdout)
    assert parsed["ok"] is True
    assert Path(parsed["exports"]["xlsx"]["path"]).is_file()
    assert Path(parsed["exports"]["html"]["path"]).is_file()
