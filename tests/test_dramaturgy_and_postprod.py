"""Unit tests for Layer 2: Cinematic Dramaturgy, Vietnamese Pronoun Linter, Procedural BGM, Pillow Cards & FFmpeg Assembly."""

from __future__ import annotations

import re
import subprocess
import wave
from pathlib import Path

import numpy as np
from PIL import Image
import pytest

from studio.dramaturgy import (
    address_for,
    address_lint,
    assign_cameras,
    build_flow_frame_prompt,
    build_flow_veo_clip_prompt,
    cast_voices,
    clean_address_table,
    framing_for_shot,
    pick_cold_open_shot,
    scene_sides,
    story_budget,
    story_lint,
)
from studio.postprod import (
    assemble_film_mp4,
    compose_bgm_wav,
    export_srt,
    extract_recap_clip,
    find_ffmpeg,
    render_next_episode_card_png,
    render_recap_card_png,
    render_scene_lower_third_png,
    render_title_card_png,
    speed_timeline,
)


def _make_test_clip(ffmpeg_bin: str, path: Path, duration_sec: float = 4.0, freq: int = 220) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        ffmpeg_bin,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        "lavfi",
        "-i",
        f"testsrc=size=640x360:rate=24:duration={duration_sec}",
        "-f",
        "lavfi",
        "-i",
        f"sine=frequency={freq}:sample_rate=44100:duration={duration_sec}",
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-ar",
        "44100",
        "-ac",
        "2",
        str(path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
    return path


def _probe_media_info(ffmpeg_bin: str, media_path: Path) -> tuple[float, bool, bool]:
    proc = subprocess.run(
        [ffmpeg_bin, "-hide_banner", "-i", str(media_path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="ignore",
    )
    info = proc.stderr + "\n" + proc.stdout
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", info)
    dur = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3)) if m else 0.0
    has_video = "Video: h264" in info
    has_audio = "Audio: aac" in info
    return dur, has_video, has_audio


# ---------------------------------------------------------------------------
# 1. Dramaturgy: Story Budget, Voice Contrast, Pronoun Lint, 180° Axis & Cameras
# ---------------------------------------------------------------------------


def test_story_budget_scales_realistically() -> None:
    b_short = story_budget(0.5, shot_sec=8)
    assert b_short["shot_count"] == 4
    assert b_short["scene_count"] == 1
    assert b_short["max_characters"] == 2
    assert b_short["max_time_jumps"] == 0

    b_one = story_budget(1.0, shot_sec=8)
    assert b_one["shot_count"] == 8
    assert b_one["scene_count"] == 2
    assert b_one["max_characters"] == 2

    b_five = story_budget(5.0, shot_sec=8)
    assert b_five["shot_count"] >= 35
    assert b_five["scene_count"] >= 8
    assert b_five["max_characters"] == 4
    assert b_five["max_locations"] >= 4


def test_cast_voices_locks_accent_and_separates_same_gender_age_timbres() -> None:
    raw_cast = [
        {"name": "Minh", "gender": "male", "age": 27, "role": "Sư huynh"},
        {"name": "Khải", "gender": "male", "age": 28, "role": "Đệ tử"},
        {"name": "Long", "gender": "male", "age": 26, "role": "Kiếm khách"},
        {"name": "Linh", "gender": "female", "age": 24, "role": "Nữ hiệp"},
    ]
    casted = cast_voices(raw_cast, accent="bac")
    assert all(c["accent"] == "Bắc" for c in casted)
    assert all("Northern Vietnamese" in c["voice_brief"] for c in casted)

    male_timbres = [c["pitch_timbre"] for c in casted if c["gender"] == "male"]
    assert len(male_timbres) == 3
    assert len(set(male_timbres)) == 3, f"Expected 3 distinct timbres for colliding male adults, got {male_timbres}"


def test_vietnamese_address_lint_catches_errors_masks_compounds_and_honors_from_scene() -> None:
    chars = [
        {"id": "minh", "name": "Minh", "gender": "male", "age": 28},
        {"id": "linh", "name": "Linh", "gender": "female", "age": 25},
        {"id": "hung", "name": "Hùng", "gender": "male", "age": 34},
    ]
    table = clean_address_table(
        [
            # Scenes 1-2: formal strangers ("tôi" / "cô" & "tôi" / "anh")
            {"from": "Minh", "to": "Linh", "self": "tôi", "other": "cô", "from_scene": 1},
            {"from": "Linh", "to": "Minh", "self": "tôi", "other": "anh", "from_scene": 1},
            # From Scene 3 onward: emotional shift to "anh" / "em"
            {"from": "Minh", "to": "Linh", "self": "anh", "other": "em", "from_scene": 3},
            {"from": "Linh", "to": "Minh", "self": "em", "other": "anh", "from_scene": 3},
        ],
        chars,
    )

    r_sc1 = address_for(table, "Minh", "Linh", scene_num=1, characters=chars)
    r_sc3 = address_for(table, "Minh", "Linh", scene_num=3, characters=chars)
    assert r_sc1 is not None and (r_sc1["self"], r_sc1["other"]) == ("tôi", "cô")
    assert r_sc3 is not None and (r_sc3["self"], r_sc3["other"]) == ("anh", "em")

    shots = [
        # Valid in Scene 1 (includes safe compounds "con đường", "chúng ta", and 3rd-party "anh Hùng")
        {
            "shot_num": 1,
            "scene_num": 1,
            "characters": ["Minh", "Linh"],
            "lines": [
                {
                    "speaker": "Minh",
                    "to": "Linh",
                    "text": "Cô nhìn con đường kia đi, tôi nghĩ anh Hùng đang đợi chúng ta.",
                }
            ],
        },
        # Invalid in Scene 2: Minh prematurely uses "anh/em" before Scene 3!
        {
            "shot_num": 2,
            "scene_num": 2,
            "characters": ["Minh", "Linh"],
            "lines": [
                {
                    "speaker": "Minh",
                    "to": "Linh",
                    "text": "Em nghe anh nói hết đã!",
                }
            ],
        },
        # Valid in Scene 3 after from_scene=3 shift
        {
            "shot_num": 3,
            "scene_num": 3,
            "characters": ["Minh", "Linh"],
            "lines": [
                {
                    "speaker": "Linh",
                    "to": "Minh",
                    "text": "Em tin anh từ giây phút này.",
                }
            ],
        },
        # Invalid in Scene 3: Linh reverts to "tôi/cậu"
        {
            "shot_num": 4,
            "scene_num": 3,
            "characters": ["Minh", "Linh"],
            "lines": [
                {
                    "speaker": "Linh",
                    "to": "Minh",
                    "text": "Tôi không thể đi cùng cậu nữa.",
                }
            ],
        },
    ]

    violations = address_lint(shots, table, chars)
    bad_shots = {v["shot_num"]: v for v in violations}
    assert 1 not in bad_shots, f"Safe compounds / 3rd-party name falsely flagged: {bad_shots.get(1)}"
    assert 3 not in bad_shots, f"Valid post-shift pronoun flagged: {bad_shots.get(3)}"
    assert 2 in bad_shots
    assert set(bad_shots[2]["wrong_tokens"]) >= {"anh", "em"}
    assert 4 in bad_shots
    assert set(bad_shots[4]["wrong_tokens"]) >= {"tôi", "cậu"}


def test_scene_sides_180_axis_lock_and_camera_variety_cap() -> None:
    scene = {
        "scene_num": 1,
        "characters": ["Minh", "Linh", "Hùng"],
    }
    sides = scene_sides(scene)
    assert sides["Minh"] == "left"
    assert sides["Linh"] == "right"
    assert sides["Hùng"] == "center"

    f_left = framing_for_shot(
        {"lines": [{"speaker": "Minh", "to": "Linh", "text": "Em nhìn kìa."}]},
        shot_index_in_scene=1,
        sides=sides,
    )
    f_right = framing_for_shot(
        {"lines": [{"speaker": "Linh", "to": "Minh", "text": "Em thấy rồi."}]},
        shot_index_in_scene=2,
        sides=sides,
    )
    assert f_left["speaker_side"] == "left" and f_left["look_direction"] == "screen-right"
    assert f_right["speaker_side"] == "right" and f_right["look_direction"] == "screen-left"

    # Feed 9 consecutive identical camera moves -> assign_cameras must break streaks at <= 3
    monotonous = [{"shot_num": i + 1, "scene_num": 1, "camera": "slow push-in"} for i in range(9)]
    varied = assign_cameras(monotonous, max_consecutive=3)
    assert len(varied) == 9

    max_run = 1
    cur_run = 1
    for i in range(1, len(varied)):
        if varied[i]["camera"] == varied[i - 1]["camera"]:
            cur_run += 1
            max_run = max(max_run, cur_run)
        else:
            cur_run = 1
    assert max_run <= 3, f"Found {max_run} identical cameras in a row: {[s['camera'] for s in varied]}"

    # Prompt builders reflect 180° sides & native lip-sync lines
    bible = {
        "visual_style": "3D Tiên Hiệp",
        "aspect_ratio": "16:9",
        "accent": "Nam",
        "characters": cast_voices([{"id": "minh", "name": "Minh", "gender": "male", "age": 28}], accent="nam"),
        "locations": [{"id": "co_dong", "name": "Cổ Động", "description": "Emerald cavern"}],
    }
    shot_sample = {
        "shot_num": 2,
        "scene_num": 1,
        "characters": ["Minh"],
        "sides": {"Minh": "left", "Linh": "right"},
        "camera": "slow push-in",
        "lines": [{"speaker": "Minh", "to": "Linh", "text": "Em cẩn thận dưới chân!"}],
    }
    fp = build_flow_frame_prompt(shot_sample, bible, {"scene_num": 1, "location_id": "co_dong"})
    vp = build_flow_veo_clip_prompt(shot_sample, bible, {"scene_num": 1, "location_id": "co_dong"})
    assert "LEFT" in fp.upper()
    assert "Em cẩn thận dưới chân!" in vp
    assert "Southern Vietnamese" in vp

    # Cold open picks high-tension second-half climax shot
    hook_pick = pick_cold_open_shot(
        [
            {"shot_num": 1, "tension": 5, "beat_type": "establishing"},
            {"shot_num": 2, "tension": 2, "beat_type": "dialogue"},
            {"shot_num": 3, "tension": 5, "beat_type": "climax", "lines": [{"speaker": "Minh", "text": "Bí mật hé lộ!"}]},
            {"shot_num": 4, "tension": 1, "beat_type": "outro"},
        ]
    )
    assert hook_pick is not None and hook_pick["shot_num"] == 3

    lint_ok = story_lint(
        {"address_table": [], "characters": []},
        [
            {"shot_num": 1, "scene_num": 1, "framing": "wide establishing shot", "camera": "gentle pan", "lines": []},
            {"shot_num": 2, "scene_num": 1, "beat_type": "reaction", "framing": "close-up reaction shot", "camera": "static locked-off", "lines": []},
        ],
    )
    assert lint_ok["ok"] is True


# ---------------------------------------------------------------------------
# 2. Post-Production: NumPy BGM, Pillow RGBA Cards & FFmpeg Assembly
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("mood", ["warm", "tense", "melancholy", "uplifting"])
def test_compose_bgm_wav_stereo_44k1_and_ducking(tmp_path: Path, mood: str) -> None:
    wav_path = tmp_path / f"bgm_{mood}.wav"
    compose_bgm_wav(wav_path, duration_sec=6.0, mood=mood, dialogue_windows=[(2.0, 4.0)])
    assert wav_path.is_file() and wav_path.stat().st_size > 100_000

    with wave.open(str(wav_path), "rb") as wf:
        assert wf.getnchannels() == 2
        assert wf.getsampwidth() == 2
        assert wf.getframerate() == 44100
        frames = np.frombuffer(wf.readframes(wf.getnframes()), dtype=np.int16).reshape(-1, 2)

    sr = 44100
    rms_swell = float(np.sqrt(np.mean(frames[int(1.1 * sr) : int(1.6 * sr)].astype(np.float64) ** 2)))
    rms_ducked = float(np.sqrt(np.mean(frames[int(2.4 * sr) : int(3.6 * sr)].astype(np.float64) ** 2)))
    assert rms_ducked > 10.0
    assert rms_ducked < rms_swell, f"Expected ducked RMS ({rms_ducked}) < swell RMS ({rms_swell})"


def test_pillow_rgba_broadcast_cards_single_and_series(tmp_path: Path) -> None:
    t_single = render_title_card_png(tmp_path / "title_single.png", title="Huyết Ngọc Khai Thiên", subtitle="Phim lẻ 3D")
    t_series = render_title_card_png(
        tmp_path / "title_ep.png",
        series_title="Chưởng Thiên Huyền Lục",
        episode_num=2,
        episode_title="Bí Cảnh Tầng Hai",
        aspect_ratio="9:16",
    )
    r_card = render_recap_card_png(tmp_path / "recap.png", "Tập trước…", transparent_overlay=True)
    lt_card = render_scene_lower_third_png(
        tmp_path / "lt.png",
        location_time="Cổ Động Thanh Vân · Đêm sương",
        character_name="Hàn Lập",
        character_role="Đệ tử ngoại môn",
    )
    nx_card = render_next_episode_card_png(
        tmp_path / "next.png",
        next_episode_num=3,
        next_title="Lôi Kiếp Giáng Lâm",
        hook_text="Ai là kẻ đứng sau bóng tối?",
        series_title="Chưởng Thiên Huyền Lục",
    )

    for p, expected_size in [
        (t_single, (1280, 720)),
        (t_series, (720, 1280)),
        (r_card, (1280, 720)),
        (lt_card, (1280, 720)),
        (nx_card, (1280, 720)),
    ]:
        assert p.is_file()
        with Image.open(p) as im:
            assert im.mode == "RGBA"
            assert im.size == expected_size
            arr = np.asarray(im)
            assert int(arr.std()) > 5


def test_ffmpeg_assemble_film_mp4_cold_open_recap_speed_and_srt(tmp_path: Path) -> None:
    ff = find_ffmpeg()
    clip1 = _make_test_clip(ff, tmp_path / "raw_1.mp4", duration_sec=3.0, freq=220)
    clip2 = _make_test_clip(ff, tmp_path / "raw_2.mp4", duration_sec=3.0, freq=330)

    # Verify speed_timeline directly
    cues = [{"start": 10.0, "end": 12.0, "text": "Minh: Em nghe anh nói!"}]
    scaled = speed_timeline(cues, speed=1.20)
    assert abs(scaled[0]["start"] - round(10.0 / 1.20, 3)) < 0.01

    standalone_srt = export_srt(cues, tmp_path / "standalone.srt", speed=1.10)
    assert "Minh: Em nghe anh nói!" in standalone_srt.read_text(encoding="utf-8")

    # Verify extract_recap_clip ("Tập trước…")
    recap_mp4 = extract_recap_clip([clip1, clip2], tmp_path / "recap_tap_01.mp4", max_duration_sec=3.2)
    r_dur, r_v, r_a = _probe_media_info(ff, recap_mp4)
    assert r_v and r_a and r_dur >= 2.0

    # Assemble full film MP4 with Cold Open 3s hook + Recap + Next-Episode card + 1.15x drama_speed + SRT
    shots = [
        {
            "shot_num": 1,
            "scene_num": 1,
            "location_name": "Tiệm Đồng Hồ Cổ",
            "time_of_day": "Đêm mưa",
            "characters": ["Minh", "Linh"],
            "clip_path": clip1,
            "duration_sec": 3.0,
            "lines": [{"speaker": "Minh", "to": "Linh", "text": "Em nhìn mảnh ngọc này đi."}],
        },
        {
            "shot_num": 2,
            "scene_num": 1,
            "characters": ["Minh", "Linh"],
            "clip_path": clip2,
            "duration_sec": 3.0,
            "tension": 5,
            "beat_type": "climax",
            "lines": [{"speaker": "Linh", "to": "Minh", "text": "Không thể tin nổi, anh tìm thấy nó ở đâu?"}],
        },
    ]
    out_mp4 = tmp_path / "master" / "ep02_master.mp4"
    out_srt = tmp_path / "master" / "ep02_master.srt"

    assemble_film_mp4(
        shots,
        out_mp4,
        series_title="Hồi Ức Ngọc Bích",
        episode_num=2,
        episode_title="Manh Mối Cuối",
        make_hook=True,
        hook_shot_num=2,
        recap_clip=recap_mp4,
        next_episode={"episode_num": 3, "title": "Bình Minh", "hook": "Cánh cửa mật thất hé mở!"},
        bgm_mood="tense",
        drama_speed=1.15,
        srt_path=out_srt,
        characters=[{"name": "Minh", "role": "Kiến trúc sư"}, {"name": "Linh", "role": "Phóng viên"}],
    )

    assert out_mp4.is_file() and out_mp4.stat().st_size > 20_000
    assert out_srt.is_file() and out_srt.stat().st_size > 30

    dur, has_video, has_audio = _probe_media_info(ff, out_mp4)
    assert has_video and has_audio
    # Expected pre-speed duration: ~3.2s recap + 3.0s hook + 2.4s title + 6.0s shots + 2.8s next_ep = ~17.4s; / 1.15 ≈ 15.1s
    assert 12.5 <= dur <= 18.5, f"Unexpected assembled film duration {dur}s"

    srt_txt = out_srt.read_text(encoding="utf-8")
    assert "Minh: Em nhìn mảnh ngọc này đi." in srt_txt
    assert "Linh: Không thể tin nổi, anh tìm thấy nó ở đâu?" in srt_txt


def test_fix_address_in_line_preserves_safe_compounds_and_fixes_errors() -> None:
    from studio.dramaturgy import fix_address_in_line

    raw = "Các bạn của chúng tôi nói bạn bè đều tin anh, nhưng tôi vẫn lo cho cậu."
    fixed = fix_address_in_line(raw, expected_self="em", expected_other="anh")

    assert "Các bạn" in fixed
    assert "chúng tôi" in fixed
    assert "bạn bè" in fixed
    assert "nhưng em vẫn lo cho anh." in fixed


def test_build_director_review_prompt_and_trung_hue_accent_casting() -> None:
    from studio.dramaturgy import build_director_review_prompt, cast_voices, normalize_accent

    assert normalize_accent("trung") == "Trung"
    assert normalize_accent("Miền Trung (Huế)") == "Trung"

    chars = [
        {"id": "c1", "name": "Diệu Anh", "gender": "female", "age": "young_adult", "role": "Nữ chính"},
        {"id": "c2", "name": "Thanh Trúc", "gender": "female", "age": "young_adult", "role": "Bạn thân"},
    ]
    casted = cast_voices(chars, accent="trung")
    assert len(casted) == 2
    assert all(c["accent"] == "Trung" for c in casted)
    assert all("Central Vietnamese (Huế)" in c["voice_brief"] for c in casted)
    assert casted[0]["pitch_timbre"] != casted[1]["pitch_timbre"]

    bible = {
        "title": "Đêm Sông Hương",
        "logline": "Bí mật lá thư cổ dưới chân cầu Tràng Tiền.",
        "characters": casted,
        "address_table": [{"from": "Thanh Trúc", "to": "Diệu Anh", "self": "mình", "other": "bạn", "from_scene": 1}],
    }
    shots = [
        {
            "shot_num": 1,
            "scene_num": 1,
            "beat_type": "opening",
            "framing": "wide",
            "camera": "slow dolly in",
            "sides": {"Diệu Anh": "left", "Thanh Trúc": "right"},
            "action": "Diệu Anh cầm chiếc đèn lồng đứng bên lan can cầu.",
            "lines": [{"speaker": "Thanh Trúc", "to": "Diệu Anh", "text": "Cậu giữ chặt lá thư chưa?"}],
        }
    ]
    review_prompt = build_director_review_prompt(bible, shots)
    assert "Diệu Anh cầm chiếc đèn lồng đứng bên lan can cầu." in review_prompt
    assert 'Thanh Trúc->Diệu Anh: "Cậu giữ chặt lá thư chưa?"' in review_prompt
    assert "hook_shot_num" in review_prompt


def test_make_hook_slices_past_silent_lead_in(tmp_path: Path) -> None:
    from studio.postprod import detect_speech_window, make_hook

    ffmpeg_bin = find_ffmpeg()
    src_clip = tmp_path / "silent_lead_clip.mp4"
    hook_out = tmp_path / "hook_active.mp4"

    # 1.8s silence followed by 2.7s audible 440Hz tone (4.5s total)
    cmd = [
        ffmpeg_bin,
        "-y",
        "-f",
        "lavfi",
        "-i",
        "color=c=navy:s=1280x720:r=24:d=4.5",
        "-f",
        "lavfi",
        "-i",
        "anullsrc=r=48000:cl=stereo:d=1.8",
        "-f",
        "lavfi",
        "-i",
        "sine=frequency=440:sample_rate=48000:duration=2.7",
        "-filter_complex",
        "[1:a]aformat=sample_rates=48000:channel_layouts=stereo[sil];"
        "[2:a]aformat=sample_rates=48000:channel_layouts=stereo,volume=4.0[sp];"
        "[sil][sp]concat=n=2:v=0:a=1[a]",
        "-map",
        "0:v",
        "-map",
        "[a]",
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-shortest",
        str(src_clip),
    ]
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=False)
    assert proc.returncode == 0, f"FFmpeg source build failed: {proc.stderr[-500:]}"

    sp_start, sp_end, total_dur = detect_speech_window(src_clip)
    assert total_dur >= 4.0
    assert sp_start >= 1.4, f"Expected speech detection past 1.8s silence, got {sp_start:.2f}s..{sp_end:.2f}s"

    res_path = make_hook(src_clip, hook_out, duration_sec=1.5, aspect_ratio="16:9", resolution="720p")
    assert res_path.is_file()
    dur, has_video, has_audio = _probe_media_info(ffmpeg_bin, res_path)
    assert has_video and has_audio
    assert 1.1 <= dur <= 1.9

    vol_proc = subprocess.run(
        [ffmpeg_bin, "-hide_banner", "-i", str(res_path), "-af", "volumedetect", "-f", "null", "-"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
    )
    assert vol_proc.returncode == 0
    m_max = re.search(r"max_volume:\s*(-?[0-9.]+)\s*dB", vol_proc.stderr)
    m_mean = re.search(r"mean_volume:\s*(-?[0-9.]+)\s*dB", vol_proc.stderr)
    assert m_max and m_mean, f"Missing volumedetect stats in: {vol_proc.stderr[-400:]}"
    assert float(m_max.group(1)) > -15.0, f"Hook failed to capture active speech/audio: max={m_max.group(1)}"
    assert float(m_mean.group(1)) > -20.0, f"Hook captured mostly silence: mean={m_mean.group(1)}"


def test_ken_burns_still_frame_fallback_and_1080p_burned_subtitles(tmp_path: Path) -> None:
    from PIL import Image

    ffmpeg_bin = find_ffmpeg()
    still_png = tmp_path / "shot1_still.png"
    Image.new("RGB", (960, 540), color=(36, 52, 82)).save(still_png, format="PNG")

    clip2 = tmp_path / "shot2.mp4"
    _make_test_clip(ffmpeg_bin, clip2, duration_sec=3.0, freq=520)

    shots = [
        {
            "shot_num": 1,
            "scene_num": 1,
            "clip_path": "",
            "frame_path": str(still_png),
            "duration_sec": 2.5,
            "lines": [{"speaker": "Minh", "text": "Khung hình tĩnh tự chuyển động Ken Burns."}],
        },
        {
            "shot_num": 2,
            "scene_num": 1,
            "clip_path": str(clip2),
            "duration_sec": 3.0,
            "lines": [{"speaker": "Linh", "text": "Phụ đề cứng 1080p rõ nét."}],
        },
    ]

    out_mp4 = tmp_path / "film_1080p_burned.mp4"
    out_srt = tmp_path / "film_1080p_burned.srt"
    # Default strict gate must forbid silent Ken Burns still-frame fallback
    with pytest.raises(FileNotFoundError):
        assemble_film_mp4(
            shots,
            out_mp4,
            aspect_ratio="16:9",
            resolution="1080p",
            burn_subtitles=True,
            bgm_mood="calm",
            drama_speed=1.0,
            srt_path=out_srt,
            work_dir=tmp_path / "work",
        )
    assemble_film_mp4(
        shots,
        out_mp4,
        aspect_ratio="16:9",
        resolution="1080p",
        burn_subtitles=True,
        bgm_mood="calm",
        drama_speed=1.0,
        srt_path=out_srt,
        work_dir=tmp_path / "work",
        allow_ken_burns_fallback=True,
    )

    assert out_mp4.is_file() and out_mp4.stat().st_size > 20_000
    assert out_srt.is_file()
    srt_txt = out_srt.read_text(encoding="utf-8")
    assert "Khung hình tĩnh tự chuyển động Ken Burns." in srt_txt
    assert "Phụ đề cứng 1080p rõ nét." in srt_txt

    dur, has_video, has_audio = _probe_media_info(ffmpeg_bin, out_mp4)
    assert has_video and has_audio
    assert dur >= 4.5

    probe = subprocess.run(
        [ffmpeg_bin, "-hide_banner", "-i", str(out_mp4)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="ignore",
        check=False,
    )
    info = probe.stderr + "\n" + probe.stdout
    assert "Video: h264" in info
    assert "1920x1080" in info
    assert "Audio: aac" in info


def test_three_axis_consistency_turnaround_scene_plate_ordinal_and_speech_budget() -> None:
    from studio.dramaturgy import build_ref_prompt, check_speech_budget
    from studio.film_service import FilmStudioService

    # 1. 3-angle character turnaround sheet on pure #FFFFFF white background
    char_prompt = build_ref_prompt(
        {"name": "Nam", "age": "25", "gender": "nam", "appearance": "gầy, mắt thâm", "wardrobe": "áo thun xám"},
        kind="character",
    )
    assert "3-angle character turnaround" in char_prompt
    assert "0-degree front view" in char_prompt
    assert "90-degree side profile" in char_prompt
    assert "180-degree back view" in char_prompt
    assert "#FFFFFF" in char_prompt
    assert "STRICTLY NO text" in char_prompt

    # 2. Empty architectural scene plate (zero humans)
    scene_prompt = build_ref_prompt(
        {"name": "Phòng trọ Nam", "description": "phòng nhỏ ánh sáng màn hình", "time_of_day": "Đêm khuya"},
        kind="scene",
    )
    assert "empty clean architectural scene plate" in scene_prompt
    assert "STRICTLY NO people" in scene_prompt
    assert "NO human silhouettes" in scene_prompt

    # 3. Ordinal slot planning & 1-to-1 Ordinal Binding in Flow Veo prompt
    bible = {
        "visual_style": "Cinematic realistic 35mm film",
        "accent": "Nam",
        "characters": [
            {"id": "nam", "name": "Nam", "appearance": "tóc rối", "wardrobe": "áo thun xám", "voice_brief": "male warm"},
            {"id": "an", "name": "An", "appearance": "kính cận", "wardrobe": "áo sơ mi đen", "voice_brief": "male crisp"},
        ],
        "locations": [
            {"id": "phong_tro", "name": "Phòng trọ Nam", "description": "phòng trọ tối hẹp"},
        ],
        "props": [
            {"id": "dien_thoai", "name": "Điện thoại", "description": "màn hình sáng xanh"},
        ],
    }
    scene = {"scene_num": 1, "location_id": "phong_tro", "location_description": "phòng trọ tối hẹp"}
    shot = {
        "shot_num": 2,
        "scene_num": 1,
        "beat_type": "dialogue",
        "framing": "medium close-up",
        "duration_sec": 8,
        "characters": ["Nam", "An"],
        "prop_ids": ["dien_thoai"],
        "sides": {"Nam": "left", "An": "right"},
        "lines": [{"speaker": "Nam", "to": "An", "text": "Giá coin vừa nhảy trước sáu mươi giây!"}],
    }
    ref_records = [
        {"id": "nam", "kind": "character", "name": "Nam"},
        {"id": "an", "kind": "character", "name": "An"},
        {"id": "phong_tro", "kind": "scene", "name": "Phòng trọ Nam"},
        {"id": "dien_thoai", "kind": "prop", "name": "Điện thoại"},
    ]
    slots = FilmStudioService._plan_shot_ref_slots(shot, bible, scene, ref_records, max_refs=4)
    assert [s["kind"] for s in slots] == ["character", "scene", "character", "prop"]
    assert slots[0]["id"] == "nam"
    assert slots[1]["id"] == "phong_tro"

    clip_prompt_ing = build_flow_veo_clip_prompt(shot, bible, scene, ordinal_refs=slots, use_first_frame=False)
    assert "Use the first image as the visual identity and wardrobe reference for Nam" in clip_prompt_ing
    assert "use the second image strictly as the empty background environment (Phòng trọ Nam" in clip_prompt_ing
    assert "use the third image as the visual identity and wardrobe reference for An" in clip_prompt_ing
    assert "use the fourth image strictly as the physical prop reference for Điện thoại" in clip_prompt_ing

    clip_prompt_ff = build_flow_veo_clip_prompt(shot, bible, scene, ordinal_refs=slots, use_first_frame=True)
    assert "Use the first image as the exact starting frame" in clip_prompt_ff
    assert "use the second image as the visual identity and wardrobe reference for Nam" in clip_prompt_ff
    assert "use the third image strictly as the empty background environment (Phòng trọ Nam" in clip_prompt_ff

    # 4. Speech Budget Guard: word_count / 2.5 <= duration_sec - 0.8
    ok_budget = check_speech_budget(shot)
    assert ok_budget["ok"] is True
    assert ok_budget["max_words"] == 18

    overlong_shot = {
        "shot_num": 3,
        "scene_num": 1,
        "beat_type": "dialogue",
        "framing": "medium close-up",
        "camera": "slow push-in",
        "duration_sec": 8,
        "lines": [
            {
                "speaker": "Nam",
                "to": "An",
                "text": "Một hai ba bốn năm sáu bảy tám chín mười mười một mười hai mười ba mười bốn mười lăm mười sáu mười bảy mười tám mười chín hai mươi",
            }
        ],
    }
    bad_budget = check_speech_budget(overlong_shot)
    assert bad_budget["ok"] is False
    assert bad_budget["word_count"] > bad_budget["max_words"]

    lint_res = story_lint(
        {"address_table": [], "characters": []},
        [
            {"shot_num": 1, "scene_num": 1, "framing": "wide establishing shot", "camera": "gentle pan", "lines": []},
            {"shot_num": 2, "scene_num": 1, "beat_type": "reaction", "framing": "close-up reaction shot", "camera": "static locked-off", "lines": []},
            overlong_shot,
        ],
    )
    assert lint_res["ok"] is False
    assert any(iss.get("type") == "speech_budget_overflow" and iss.get("shot_num") == 3 for iss in lint_res["issues"])

