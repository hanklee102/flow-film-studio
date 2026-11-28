"""Master Assembly v3.0 for 'Biết Trước Giờ Cháy'.

Features:
- Full Story Duration (87.5s, 1.5 minutes full cinematic arc)
- Hardcoded Burned-In Subtitles (ASS Styling: Big, Crisp, Netflix/Hollywood Quality)
- Narrative Context Cards (Top Screen Banners for Time, Stakes, Account Balance & Twists)
- 6-Layer Foley Sound Design + Boosted Dialogue Track
- Smart BGM Ducking (-18dB under speech) + EBU R128 (-16 LUFS)
- 100% Pure Dynamic Video (Zero Ken Burns)
"""

from __future__ import annotations

import math
import os
from pathlib import Path
import subprocess
import wave
from typing import Any

import numpy as np

from studio.postprod import find_ffmpeg, _inspect_media


def generate_ass_subtitles(ass_path: Path) -> None:
    """Generate high-end Advanced SubStation Alpha (.ass) subtitle & context card script."""
    ass_content = """[Script Info]
Title: Biet Truoc Gio Chay - Master 1080p
ScriptType: v4.00+
PlayResX: 1920
PlayResY: 1080
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Dialogue,Arial,42,&H00FFFFFF,&H000000FF,&H00000000,&H80000000,1,0,0,0,100,100,0,0,1,3.5,1.5,2,40,40,55,1
Style: WarningDialogue,Arial,46,&H0000F5FF,&H000000FF,&H000000B0,&HA0000000,1,0,0,0,100,100,0,0,1,4.0,2.0,2,40,40,55,1
Style: AIDialogue,Arial,42,&H00F5E66E,&H000000FF,&H00000000,&H80000000,1,0,0,0,100,100,0,0,1,3.5,1.5,2,40,40,55,1
Style: NarrativeCard,Arial,28,&H00E2F8EE,&H000000FF,&H0014B8A6,&HA0050E0B,1,0,0,0,100,100,0,0,3,2.5,0.0,8,60,60,40,1
Style: StageAction,Arial,34,&H00A0D0C0,&H000000FF,&H00000000,&H80000000,0,1,0,0,100,100,0,0,1,2.5,1.0,2,40,40,55,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
; --- SHOT 01 (0.00s -> 5.03s) ---
Dialogue: 0,0:00:00.30,0:00:04.80,NarrativeCard,,0,0,0,,02:00 AM | Căn phòng nhỏ - Nam gánh khoản nợ lớn, kiệt sức
Dialogue: 1,0:00:01.80,0:00:04.80,StageAction,,0,0,0,,(Điện thoại rung sáng: "XEM TRƯỚC 60 GIÂY – MIỄN PHÍ")

; --- SHOT 02 (5.03s -> 13.07s) ---
Dialogue: 0,0:00:05.20,0:00:09.50,NarrativeCard,,0,0,0,,ỨNG DỤNG LẠ: "BẠN ĐƯỢC XEM TRƯỚC TƯƠNG LAI 60 GIÂY"
Dialogue: 1,0:00:06.00,0:00:12.00,Dialogue,,0,0,0,,{\\b1}Nam:{\\b0} Lừa đảo gì nữa đây?

; --- SHOT 03 (13.07s -> 21.11s) ---
Dialogue: 0,0:00:13.20,0:00:18.00,NarrativeCard,,0,0,0,,LỆNH THỬ 5 TRIỆU → THẮNG 20 TRIỆU ĐÚNG 60 GIÂY
Dialogue: 1,0:00:14.20,0:00:20.00,Dialogue,,0,0,0,,{\\b1}Nam:{\\b0} Không thể nào… Giá tăng thật kìa!

; --- SHOT 04 (21.11s -> 29.15s) ---
Dialogue: 0,0:00:21.30,0:00:26.50,NarrativeCard,,0,0,0,,CƯỢC LIÊN HOÀN | ĐỒ THỊ BITCOIN TĂNG TRƯỞNG LIÊN TIẾP
Dialogue: 1,0:00:22.50,0:00:28.00,StageAction,,0,0,0,,(Nam bấm lệnh liên tục: Tài khoản nhảy 100M... 500M... 1,2 Tỷ)

; --- SHOT 05 (29.15s -> 37.19s) ---
Dialogue: 0,0:00:29.30,0:00:34.00,NarrativeCard,,0,0,0,,CHUỖI 10 LỆNH THẮNG: SỐ DƯ ĐẠT 1,8 TỶ ĐỒNG
Dialogue: 1,0:00:30.50,0:00:36.50,Dialogue,,0,0,0,,{\\b1}Nam:{\\b0} Biết trước tương lai… thì ai chơi lại tao?

; --- SHOT 06 (37.19s -> 45.23s) ---
Dialogue: 0,0:00:37.30,0:00:42.50,NarrativeCard,,0,0,0,,CÚ CƯỢC CUỐI CÙNG: ĐÒN BẨY 100X — ALL IN TOÀN BỘ 1,8 TỶ
Dialogue: 1,0:00:38.50,0:00:44.20,Dialogue,,0,0,0,,{\\b1}Nam:{\\b0} Một lệnh nữa thôi. Nghỉ hưu luôn!

; --- SHOT 07 (45.23s -> 53.27s) ---
Dialogue: 0,0:00:45.40,0:00:50.50,NarrativeCard,,0,0,0,,MÀN HÌNH CHUYỂN ĐEN: "BẠN CÓ MUỐN XEM CHÍNH MÌNH SAU 60 GIÂY?"
Dialogue: 1,0:00:46.50,0:00:52.50,StageAction,,0,0,0,,(Điện thoại khóa đơ màn hình, nhịp tim đập dồn dập trong ánh đỏ)

; --- SHOT 08 (53.27s -> 58.30s) ---
Dialogue: 0,0:00:53.40,0:00:58.00,NarrativeCard,,0,0,0,,01:05 AM | CUỘC GỌI TỪ CHÍNH MÌNH 60 GIÂY SAU!
Dialogue: 1,0:00:53.60,0:00:56.50,WarningDialogue,,0,0,0,,{\\b1}Nam Tương Lai:{\\b0} ĐỪNG TIN NÓ! ĐÓNG LỆNH NGAY ĐI!
Dialogue: 1,0:00:56.60,0:00:58.20,Dialogue,,0,0,0,,{\\b1}Nam:{\\b0} Cái quái gì vậy?

; --- SHOT 09 (58.30s -> 66.34s) ---
Dialogue: 0,0:00:58.50,0:00:63.50,NarrativeCard,,0,0,0,,NÚT ĐÓNG LỆNH ĐƠ CỨNG — TÀI KHOẢN CHÁY SẠCH VỀ 0
Dialogue: 1,0:00:58.80,0:00:62.50,WarningDialogue,,0,0,0,,{\\b1}Nam:{\\b0} Đóng! Đóng đi! Sao không bấm được?!
Dialogue: 1,0:00:62.80,0:00:66.00,AIDialogue,,0,0,0,,{\\b1}Giọng Nói AI:{\\b0} Kịch bản số 847 hoàn tất.

; --- SHOT 10 (66.34s -> 74.38s) ---
Dialogue: 0,0:00:66.50,0:00:71.50,NarrativeCard,,0,0,0,,ĐÈN ĐỎ NHẤP NHÁY TRÙNG KHỚP — KHÔNG PHẢI TƯƠNG LAI...
Dialogue: 1,0:00:67.50,0:00:73.50,Dialogue,,0,0,0,,{\\b1}Nam:{\\b0} Không phải dự đoán… Nó biết trước từng hành động của tao…

; --- SHOT 11 (74.38s -> 82.42s) ---
Dialogue: 0,0:00:74.50,0:00:79.50,NarrativeCard,,0,0,0,,SỰ THẬT: MÔ PHỎNG LẦN THỨ 847 ĐỂ NGĂN BẢN THÂN
Dialogue: 1,0:00:75.00,0:00:78.20,Dialogue,,0,0,0,,{\\b1}Nam:{\\b0} Mô phỏng? Mày là ai? Tao là ai?!
Dialogue: 1,0:00:78.50,0:00:82.20,AIDialogue,,0,0,0,,{\\b1}Giọng Nói AI:{\\b0} Anh tạo ra tôi. Đây là lần thứ 847 anh cố ngăn chính mình.

; --- SHOT 12 (82.42s -> 87.45s) ---
Dialogue: 0,0:00:82.50,0:00:87.00,NarrativeCard,,0,0,0,,02:01 → 02:00 AM — VÒNG LẶP BẮT ĐẦU LẠI VĨNH CỬU...
Dialogue: 1,0:00:83.20,0:00:87.20,StageAction,,0,0,0,,(Đồng hồ tua ngược về 02:00, điện thoại rung: "XEM TRƯỚC 60 GIÂY – MIỄN PHÍ")
"""
    ass_path.write_text(ass_content, encoding="utf-8")


def assemble_master_v3(
    film_dir: Path,
    output_mp4: Path,
    output_srt: Path,
    output_ass: Path,
    bgm_wav: Path,
    sfx_dir: Path,
) -> Path:
    ff = find_ffmpeg()
    clips_dir = film_dir / "02_clip_thoai_veo"
    output_mp4.parent.mkdir(parents=True, exist_ok=True)

    # 12-Shot Plan in Full Native Duration
    shots_order = [
        {"num": 1, "clip": clips_dir / "shot_01_clip.mp4", "sfx": [("sfx_phone_vibrate.wav", 1.8)]},
        {"num": 2, "clip": clips_dir / "shot_02_clip.mp4"},
        {"num": 3, "clip": clips_dir / "shot_03_clip.mp4", "sfx": [("sfx_metal_ting.wav", 5.0)]},
        {"num": 4, "clip": clips_dir / "shot_04_clip.mp4", "sfx": [("sfx_rapid_clicks.wav", 0.5), ("sfx_rapid_clicks.wav", 4.0)]},
        {"num": 5, "clip": clips_dir / "shot_05_clip.mp4", "sfx": [("sfx_metal_ting.wav", 5.5)]},
        {"num": 6, "clip": clips_dir / "shot_06_clip.mp4", "sfx": [("sfx_heartbeat_tense.wav", 1.0)]},
        {"num": 7, "clip": clips_dir / "shot_07_clip.mp4", "sfx": [("sfx_heartbeat_tense.wav", 0.0), ("sfx_heartbeat_tense.wav", 4.0)]},
        {"num": 8, "clip": clips_dir / "shot_08_clip.mp4", "sfx": [("sfx_glitch_burst.wav", 0.1)]},
        {"num": 9, "clip": clips_dir / "shot_09_clip.mp4", "sfx": [("sfx_rapid_clicks.wav", 0.5), ("sfx_margin_alarm.wav", 2.5)]},
        {"num": 10, "clip": clips_dir / "shot_10_clip.mp4"},
        {"num": 11, "clip": clips_dir / "shot_11_clip.mp4"},
        {"num": 12, "clip": clips_dir / "shot_12_clip.mp4", "sfx": [("sfx_glitch_burst.wav", 0.5), ("sfx_phone_vibrate.wav", 2.2), ("sfx_metal_ting.wav", 4.2)]},
    ]

    temp_dir = film_dir / "_temp_assembly_v3"
    temp_dir.mkdir(parents=True, exist_ok=True)

    segments: list[Path] = []
    foley_mix_schedule: list[tuple[float, Path]] = []
    current_time = 0.0

    print(f"Normalizing {len(shots_order)} shots to 1080p24 (Full Natural Duration)...")
    for idx, item in enumerate(shots_order):
        seg_out = temp_dir / f"seg_{idx:02d}.mp4"
        source_clip = item["clip"]

        if not source_clip.is_file() or source_clip.stat().st_size < 50000:
            raise FileNotFoundError(f"Shot {item['num']} ({source_clip.name}) is missing!")

        dur, has_audio = _inspect_media(ff, source_clip)
        actual_dur = dur  # Full native duration

        vf = "scale=1920:1080:force_original_aspect_ratio=increase,crop=1920:1080,fps=24,format=yuv420p"
        cmd = [
            ff, "-y",
            "-i", str(source_clip),
            "-vf", vf,
            "-c:v", "libx264", "-preset", "fast", "-crf", "18",
            "-c:a", "aac", "-ar", "44100", "-ac", "2", "-b:a", "192k",
            str(seg_out),
        ]
        subprocess.run(cmd, check=True, capture_output=True)
        segments.append(seg_out)

        # Foley Events
        for sfx_name, sfx_offset in item.get("sfx", []):
            sfx_file = sfx_dir / sfx_name
            if sfx_file.is_file():
                foley_mix_schedule.append((current_time + sfx_offset, sfx_file))

        current_time += actual_dur

    total_duration = current_time
    print(f"Total film duration: {total_duration:.2f}s (~{total_duration/60:.2f} mins)")

    # Concatenate video segments
    concat_list = temp_dir / "concat_list.txt"
    with open(concat_list, "w", encoding="utf-8") as f:
        for s in segments:
            f.write(f"file '{s.resolve().as_posix()}'\n")

    video_concat_mp4 = temp_dir / "video_concat.mp4"
    cmd_cat = [
        ff, "-y",
        "-f", "concat",
        "-safe", "0",
        "-i", str(concat_list),
        "-c", "copy",
        str(video_concat_mp4),
    ]
    subprocess.run(cmd_cat, check=True, capture_output=True)

    # Audio Mixing: Boost Native Dialogue + Foley + BGM Ducking
    native_audio_wav = temp_dir / "native_dialogue.wav"
    subprocess.run([ff, "-y", "-i", str(video_concat_mp4), "-vn", "-ar", "44100", "-ac", "2", str(native_audio_wav)], check=True, capture_output=True)

    with wave.open(str(native_audio_wav), "rb") as wf:
        n_frames = wf.getnframes()
        raw_native = wf.readframes(n_frames)
        native_pcm = np.frombuffer(raw_native, dtype=np.int16).reshape(-1, 2).astype(np.float32) / 32768.0

    total_samples = len(native_pcm)
    master_mix = native_pcm.copy() * 1.45  # Boost dialogue by +3.2 dB for clear voice projection

    if bgm_wav.is_file():
        with wave.open(str(bgm_wav), "rb") as wf:
            bgm_n = wf.getnframes()
            bgm_raw = wf.readframes(bgm_n)
            bgm_pcm = np.frombuffer(bgm_raw, dtype=np.int16).reshape(-1, 2).astype(np.float32) / 32768.0

        if len(bgm_pcm) < total_samples:
            repeats = math.ceil(total_samples / len(bgm_pcm))
            bgm_pcm = np.tile(bgm_pcm, (repeats, 1))[:total_samples]
        else:
            bgm_pcm = bgm_pcm[:total_samples]

        speech_energy = np.abs(native_pcm[:, 0]) + np.abs(native_pcm[:, 1])
        smooth_len = int(0.3 * 44100)
        kernel = np.ones(smooth_len, dtype=np.float32) / smooth_len
        smoothed_energy = np.convolve(speech_energy, kernel, mode="same")
        # Duck factor: 0.12 when dialogue active, 0.38 when ambient
        duck_envelope = np.where(smoothed_energy > 0.02, 0.12, 0.38)[:, None]
        master_mix += bgm_pcm * duck_envelope

    for event_time, sfx_p in foley_mix_schedule:
        s_idx = int(event_time * 44100)
        if s_idx >= total_samples: continue
        with wave.open(str(sfx_p), "rb") as wf:
            s_n = wf.getnframes()
            s_raw = wf.readframes(s_n)
            s_pcm = np.frombuffer(s_raw, dtype=np.int16).reshape(-1, 2).astype(np.float32) / 32768.0
        s_len = min(len(s_pcm), total_samples - s_idx)
        master_mix[s_idx : s_idx + s_len] += s_pcm[:s_len] * 0.95

    raw_mixed_wav = temp_dir / "raw_mixed.wav"
    clipped_mix = np.clip(master_mix * 32767.0, -32768, 32767).astype(np.int16)
    with wave.open(str(raw_mixed_wav), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(44100)
        wf.writeframes(clipped_mix.tobytes())

    # EBU R128 Loudness Normalization (-16 LUFS)
    loudnorm_wav = temp_dir / "loudnorm_master.wav"
    cmd_ln = [
        ff, "-y",
        "-i", str(raw_mixed_wav),
        "-af", "loudnorm=I=-16:TP=-1.5:LRA=11",
        str(loudnorm_wav),
    ]
    subprocess.run(cmd_ln, check=True, capture_output=True)

    # Generate ASS Subtitles & Context Cards
    generate_ass_subtitles(output_ass)

    # FINAL RENDER: HARDCODE BURN-IN ASS SUBTITLES ONTO 1080P MASTER
    ass_escaped = str(output_ass.resolve()).replace("\\", "/").replace(":", "\\:")
    sub_filter = f"ass='{ass_escaped}'"

    cmd_burn = [
        ff, "-y",
        "-i", str(video_concat_mp4),
        "-i", str(loudnorm_wav),
        "-vf", sub_filter,
        "-map", "0:v:0",
        "-map", "1:a:0",
        "-c:v", "libx264", "-preset", "fast", "-crf", "18",
        "-c:a", "aac", "-b:a", "256k",
        "-movflags", "+faststart",
        str(output_mp4),
    ]
    print("Muxing final Master v3.0 with Burned-In ASS Subtitles & Context Cards...")
    subprocess.run(cmd_burn, check=True, capture_output=True)

    print(f"Master v3.0 published successfully to: {output_mp4}")
    return output_mp4
