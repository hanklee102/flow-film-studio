"""Integration tests for the 4 core storytelling & post-production upgrades:
1. Insert <-> Reaction beat schema & 180-deg lock (dramaturgy.py)
2. Vietnamese Phone/Alert Screen Insert Renderer (screen_inserts.py)
3. Transitions (white_flash/glitch_cut/dip_to_black) + Foley SFX integration (postprod.py)
4. Multi-Lighting Scene Plates detection (dramaturgy.py + film_service.py)
"""

from __future__ import annotations

import json
from pathlib import Path

from studio.dramaturgy import (
    build_ref_prompt,
    detect_scene_lighting_variants,
    normalize_scene_shots,
)
from studio.postprod import _inspect_media, assemble_film_mp4, find_ffmpeg
from studio.screen_inserts import render_screen_insert_clip
from studio.visual_qc import evaluate_clip_motion_qc


def test_multi_lighting_scene_plate_detection_and_prompt() -> None:
    bible_path = Path("output/001_biet_truoc_gio_chay/story_bible.json")
    if bible_path.is_file():
        bible = json.loads(bible_path.read_text(encoding="utf-8"))
    else:
        bible = {
            "locations": [{"id": "room", "name": "Phòng 2h sáng", "description": "dim room"}],
            "scenes": [
                {"scene_num": 1, "location_id": "room", "time_of_day": "02:00 AM — Ánh sáng xanh lạnh"},
                {"scene_num": 4, "location_id": "room", "time_of_day": "02:00 AM — Crimson Red ánh sáng đỏ cảnh báo"},
            ],
        }
    variants = detect_scene_lighting_variants(bible)
    assert len(variants) >= 1
    assert any("crimson_alert" in v["id"] for v in variants)
    prompt = build_ref_prompt(variants[0], kind="scene", lighting_variant=variants[0]["lighting_variant"])
    assert "keep 100% IDENTICAL room layout" in prompt
    assert "crimson red alert" in prompt.lower()


def test_normalize_scene_shots_preserves_insert_transition_and_foley() -> None:
    bible = {
        "title": "Test",
        "visual_style": "35mm thriller",
        "accent": "Bắc",
        "characters": [{"id": "nam", "name": "Nam", "gender": "male"}],
        "locations": [{"id": "room", "name": "Phòng tối"}],
        "props": [{"id": "phone", "name": "Điện thoại"}],
        "address_table": [],
    }
    scene = {"scene_num": 1, "title": "Cảnh 1", "location_id": "room", "location_name": "Phòng tối", "sides": {"Nam": "left"}}
    raw_shots = [
        {
            "beat_type": "insert",
            "camera": "static locked-off",
            "action": "Nam giật mình nhìn điện thoại",
            "transition": "white_flash",
            "screen_insert": {"kind": "phone_notification", "title": "XEM TRƯỚC 60 GIÂY", "body": "MIỄN PHÍ", "duration_sec": 2.2},
            "sfx_cues": [{"name": "phone_vibrate", "offset_sec": 0.3}],
            "lines": [],
        }
    ]
    out = normalize_scene_shots(raw_shots, bible, scene, target_shots=1)
    assert len(out) >= 1
    sh = out[0]
    assert sh["camera"].lower() == "locked-off static"
    assert sh["transition"] == "white_flash"
    assert sh["screen_insert"]["title"] == "XEM TRƯỚC 60 GIÂY"
    assert sh["sfx_cues"][0]["name"] == "phone_vibrate"


def test_screen_insert_transitions_and_foley_integrated_assembly(tmp_path: Path) -> None:
    ff = find_ffmpeg()
    ins_mp4 = render_screen_insert_clip(
        tmp_path / "ins_test.mp4",
        {
            "kind": "phone_notification",
            "title": "XEM TRƯỚC 60 GIÂY – MIỄN PHÍ",
            "body": "BTC tăng mạnh trong 60 giây tới.",
            "time_label": "02:00",
            "duration_sec": 2.0,
        },
        width=1280,
        height=720,
        ffmpeg_bin=ff,
    )
    assert ins_mp4.is_file() and ins_mp4.stat().st_size > 10_000
    ins_dur, has_a = _inspect_media(ff, ins_mp4)
    assert 1.8 <= ins_dur <= 2.3 and has_a

    # Assemble a 2-shot mini film exercising: Screen Insert + White Flash Transition + Foley SFX + Burned Subtitles
    clip1 = Path("output/001_biet_truoc_gio_chay/02_clip_thoai_veo/shot_01_clip.mp4")
    clip2 = Path("output/001_biet_truoc_gio_chay/02_clip_thoai_veo/shot_12_clip.mp4")
    if not (clip1.is_file() and clip2.is_file()):
        return

    # Verify visual QC on real dynamic clip
    vqc = evaluate_clip_motion_qc(clip1)
    assert vqc["passed"] is True

    shots = [
        {
            "shot_num": 1,
            "scene_num": 1,
            "clip_path": str(clip1),
            "duration_sec": 5.0,
            "screen_insert": {
                "kind": "phone_notification",
                "title": "XEM TRƯỚC 60 GIÂY",
                "body": "Nhấn để xem tương lai.",
                "time_label": "02:00",
                "duration_sec": 2.0,
            },
            "sfx_cues": [{"name": "metal_ting", "offset_sec": 1.0}],
            "lines": [{"speaker": "Nam", "text": "Lừa đảo gì nữa đây?"}],
        },
        {
            "shot_num": 2,
            "scene_num": 2,
            "clip_path": str(clip2),
            "duration_sec": 5.0,
            "transition": "white_flash",
            "sfx_cues": [{"name": "glitch", "offset_sec": 0.2}],
            "lines": [],
        },
    ]
    out_mp4 = tmp_path / "mini_master.mp4"
    assemble_film_mp4(
        shots,
        out_mp4,
        title="Biết Trước Giờ Cháy",
        resolution="720p",
        make_hook=False,
        burn_subtitles=True,
        work_dir=tmp_path / "work",
    )
    assert out_mp4.is_file() and out_mp4.stat().st_size > 100_000
    dur, has_audio = _inspect_media(ff, out_mp4)
    # 2.4s title + 2.0s insert + 5.0s shot1 + 0.25s white_flash + 5.0s shot2 ~= 14.6s
    assert dur >= 13.0 and has_audio
