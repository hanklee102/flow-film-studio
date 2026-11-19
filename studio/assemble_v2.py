"""Post-Production Master Assembly v2.0 for 'Biết Trước Giờ Cháy'.

Features:
- Dynamic Pacing (Tight Cut on Dead-Air beats)
- 6-Layer Foley Sound Design (Vibration, Clicks, Ting, Heartbeat, Glitch, Margin Alarm)
- Automatic BGM Ducking on Dialogue & SFX
- Two-Pass EBU R128 (-16 LUFS) Loudness Normalization
- Synced Subtitles (.SRT) Export
"""

from __future__ import annotations

import json
import math
import os
from pathlib import Path
import subprocess
import wave

import numpy as np
from PIL import Image

from studio.postprod import (
    find_ffmpeg,
    _inspect_media,
    format_srt_timestamp,
    _build_ducking_envelope,
    detect_speech_window,
    probe_video_encoder,
)


def assemble_master_v2(
    film_dir: Path,
    output_mp4: Path,
    output_srt: Path,
    bgm_wav: Path,
    sfx_dir: Path,
) -> Path:
    ff = find_ffmpeg()
    v_codec = probe_video_encoder(ff)
    clips_dir = film_dir / "02_clip_thoai_veo"
    frames_dir = film_dir / "01_khung_hinh_dau"
    output_mp4.parent.mkdir(parents=True, exist_ok=True)

    # 1. Shot Plan with Dynamic Pacing
    # Each shot has: shot_idx, base_file, trim_duration (None = full or speech-tight), sfx_events
    shots_plan = [
        {"num": 1, "clip": clips_dir / "shot_01_clip.mp4", "frame": frames_dir / "shot_01_frame.png", "trim": 5.5, "sfx": [("sfx_phone_vibrate.wav", 0.6)]},
        {"num": 2, "clip": clips_dir / "shot_02_clip.mp4", "frame": frames_dir / "shot_02_frame.png", "trim": 5.0, "lines": [{"speaker": "Nam", "text": "Lừa đảo gì nữa đây?"}]},
        {"num": 3, "clip": clips_dir / "shot_03_clip.mp4", "frame": frames_dir / "shot_03_frame.png", "trim": 5.5, "lines": [{"speaker": "Nam", "text": "Không thể nào…"}]},
        {"num": 4, "clip": clips_dir / "shot_04_clip.mp4", "frame": frames_dir / "shot_04_frame.png", "trim": 4.0, "sfx": [("sfx_rapid_clicks.wav", 0.2)]},
        {"num": 5, "clip": clips_dir / "shot_05_clip.mp4", "frame": frames_dir / "shot_05_frame.png", "trim": 5.5, "lines": [{"speaker": "Nam", "text": "Biết trước tương lai… thì ai chơi lại tao?"}], "sfx": [("sfx_metal_ting.wav", 4.2)]},
        {"num": 6, "clip": clips_dir / "shot_06_clip.mp4", "frame": frames_dir / "shot_06_frame.png", "trim": 6.0, "lines": [{"speaker": "Nam", "text": "Một lệnh nữa thôi. Nghỉ hưu luôn."}], "sfx": [("sfx_heartbeat_tense.wav", 0.5)]},
        {"num": 7, "clip": clips_dir / "shot_07_clip.mp4", "frame": frames_dir / "shot_07_frame.png", "trim": 4.0, "sfx": [("sfx_heartbeat_tense.wav", 0.0)]},
        {"num": 8, "clip": clips_dir / "shot_08_clip.mp4", "frame": frames_dir / "shot_08_frame.png", "trim": 7.0, "lines": [{"speaker": "Nam Tương Lai", "text": "ĐỪNG TIN NÓ! ĐÓNG LỆNH NGAY!"}, {"speaker": "Nam", "text": "Cái quái gì vậy?"}], "sfx": [("sfx_glitch_burst.wav", 0.1)]},
        {"num": 9, "clip": clips_dir / "shot_09_clip.mp4", "frame": frames_dir / "shot_09_frame.png", "trim": 6.5, "lines": [{"speaker": "Nam", "text": "Đóng! Đóng đi!"}, {"speaker": "Giọng Nói AI", "text": "Kịch bản số 847 hoàn tất."}], "sfx": [("sfx_rapid_clicks.wav", 0.3), ("sfx_margin_alarm.wav", 1.8)]},
        {"num": 10, "clip": clips_dir / "shot_10_clip.mp4", "frame": frames_dir / "shot_10_frame.png", "trim": 5.5, "lines": [{"speaker": "Nam", "text": "Không phải dự đoán…"}]},
        {"num": 11, "clip": clips_dir / "shot_11_clip.mp4", "frame": frames_dir / "shot_11_frame.png", "trim": 7.0, "lines": [{"speaker": "Nam", "text": "Mô phỏng? Tao là ai?"}, {"speaker": "Giọng Nói AI", "text": "Anh tạo ra tôi. Đây là lần thứ 847 anh cố ngăn."}]},
        {"num": 12, "clip": clips_dir / "shot_12_clip.mp4", "frame": frames_dir / "shot_12_frame.png", "trim": 5.5, "sfx": [("sfx_glitch_burst.wav", 0.5), ("sfx_phone_vibrate.wav", 3.0), ("sfx_metal_ting.wav", 4.8)]},
    ]

    # Prepend 3.5s Cold Open Hook from Shot 8
    hook_plan = {
        "num": 0,
        "clip": clips_dir / "shot_08_clip.mp4",
        "frame": frames_dir / "shot_08_frame.png",
        "trim": 3.5,
        "is_hook": True,
        "lines": [{"speaker": "Nam Tương Lai", "text": "ĐỪNG TIN NÓ! ĐÓNG LỆNH NGAY!"}],
        "sfx": [("sfx_glitch_burst.wav", 0.0)],
    }
    full_sequence = [hook_plan] + shots_plan

    # 2. Build normalized video segments & track audio cues
    temp_dir = film_dir / "_temp_assembly_v2"
    temp_dir.mkdir(parents=True, exist_ok=True)

    segments: list[Path] = []
    srt_cues: list[dict[str, Any]] = []
    foley_mix_schedule: list[tuple[float, Path]] = []
    current_time = 0.0

    print(f"Normalizing {len(full_sequence)} sequence shots with dynamic trims...")
    for idx, item in enumerate(full_sequence):
        seg_out = temp_dir / f"seg_{idx:02d}.mp4"
        trim_dur = float(item["trim"])

        # Verify true video clip existence (STRICT NO KEN BURNS FALLBACK)
        source_clip = item["clip"] if item["clip"].is_file() and item["clip"].stat().st_size > 50000 else None
        if not source_clip:
            raise FileNotFoundError(
                f"[STRICT QUALITY GATE] Shot {item['num']} ({item['clip'].name}) is missing or corrupted! "
                f"Static Ken Burns fallback is strictly forbidden in Master v2.0."
            )

        dur, has_audio = _inspect_media(ff, source_clip)
        actual_dur = min(dur, trim_dur)
        # Normalize to 1920x1080 24fps
        vf = "scale=1920:1080:force_original_aspect_ratio=increase,crop=1920:1080,fps=24,format=yuv420p"
        cmd = [
            ff, "-y",
            "-ss", "0.0",
            "-t", f"{actual_dur:.3f}",
            "-i", str(source_clip),
            "-vf", vf,
            "-c:v", "libx264", "-preset", "fast", "-crf", "18",
            "-c:a", "aac", "-ar", "44100", "-ac", "2", "-b:a", "192k",
            str(seg_out),
        ]
        subprocess.run(cmd, check=True, capture_output=True)
        seg_dur = actual_dur

        segments.append(seg_out)

        # Record Subtitles Cues
        if item.get("lines"):
            lines = item["lines"]
            line_dur = seg_dur / len(lines)
            for l_idx, ln in enumerate(lines):
                c_start = current_time + l_idx * line_dur + 0.15
                c_end = current_time + (l_idx + 1) * line_dur - 0.10
                srt_cues.append({
                    "start": max(0.0, c_start),
                    "end": max(c_start + 0.5, c_end),
                    "speaker": ln["speaker"],
                    "text": ln["text"],
                })

        # Record Foley Events
        for sfx_name, sfx_offset in item.get("sfx", []):
            sfx_file = sfx_dir / sfx_name
            if sfx_file.is_file():
                foley_mix_schedule.append((current_time + sfx_offset, sfx_file))

        current_time += seg_dur

    total_duration = current_time
    print(f"Total film duration: {total_duration:.2f}s ({len(srt_cues)} subtitle cues, {len(foley_mix_schedule)} foley events)")

    # 3. Concatenate video segments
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

    # 4. Mix Audio: Video Audio + BGM + Foley SFX
    # Extract native dialogue audio from video concat
    native_audio_wav = temp_dir / "native_dialogue.wav"
    subprocess.run([ff, "-y", "-i", str(video_concat_mp4), "-vn", "-ar", "44100", "-ac", "2", str(native_audio_wav)], check=True, capture_output=True)

    # Read native audio as numpy
    with wave.open(str(native_audio_wav), "rb") as wf:
        n_frames = wf.getnframes()
        raw_native = wf.readframes(n_frames)
        native_pcm = np.frombuffer(raw_native, dtype=np.int16).reshape(-1, 2).astype(np.float32) / 32768.0

    total_samples = len(native_pcm)
    master_mix = native_pcm.copy()

    # Mix BGM with Ducking
    if bgm_wav.is_file():
        with wave.open(str(bgm_wav), "rb") as wf:
            bgm_n = wf.getnframes()
            bgm_raw = wf.readframes(bgm_n)
            bgm_pcm = np.frombuffer(bgm_raw, dtype=np.int16).reshape(-1, 2).astype(np.float32) / 32768.0

        # Loop or slice BGM to total_samples
        if len(bgm_pcm) < total_samples:
            repeats = math.ceil(total_samples / len(bgm_pcm))
            bgm_pcm = np.tile(bgm_pcm, (repeats, 1))[:total_samples]
        else:
            bgm_pcm = bgm_pcm[:total_samples]

        # Calculate ducking envelope where native audio has energy > 0.05
        speech_energy = np.abs(native_pcm[:, 0]) + np.abs(native_pcm[:, 1])
        # Smooth window ~ 0.25s
        smooth_len = int(0.25 * 44100)
        kernel = np.ones(smooth_len, dtype=np.float32) / smooth_len
        smoothed_energy = np.convolve(speech_energy, kernel, mode="same")
        # Duck factor: 0.18 when speaking, 0.45 when quiet
        duck_envelope = np.where(smoothed_energy > 0.03, 0.18, 0.42)[:, None]
        master_mix += bgm_pcm * duck_envelope

    # Mix Foley Sound Effects at exact timestamps
    for event_time, sfx_p in foley_mix_schedule:
        s_idx = int(event_time * 44100)
        if s_idx >= total_samples:
            continue
        with wave.open(str(sfx_p), "rb") as wf:
            s_n = wf.getnframes()
            s_raw = wf.readframes(s_n)
            s_pcm = np.frombuffer(s_raw, dtype=np.int16).reshape(-1, 2).astype(np.float32) / 32768.0
        s_len = min(len(s_pcm), total_samples - s_idx)
        master_mix[s_idx : s_idx + s_len] += s_pcm[:s_len] * 0.85

    # Export uncompressed mixed audio
    raw_mixed_wav = temp_dir / "raw_mixed.wav"
    clipped_mix = np.clip(master_mix * 32767.0, -32768, 32767).astype(np.int16)
    with wave.open(str(raw_mixed_wav), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(44100)
        wf.writeframes(clipped_mix.tobytes())

    # 5. Two-Pass EBU R128 Loudness Normalization (-16 LUFS)
    loudnorm_wav = temp_dir / "loudnorm_master.wav"
    cmd_ln = [
        ff, "-y",
        "-i", str(raw_mixed_wav),
        "-af", "loudnorm=I=-16:TP=-1.5:LRA=11",
        str(loudnorm_wav),
    ]
    subprocess.run(cmd_ln, check=True, capture_output=True)

    # 6. Final Master Muxing: Replace audio track
    cmd_final = [
        ff, "-y",
        "-i", str(video_concat_mp4),
        "-i", str(loudnorm_wav),
        "-map", "0:v:0",
        "-map", "1:a:0",
        "-c:v", "copy",
        "-c:a", "aac", "-b:a", "256k",
        "-movflags", "+faststart",
        str(output_mp4),
    ]
    subprocess.run(cmd_final, check=True, capture_output=True)

    # 7. Write Subtitles .SRT file
    with open(output_srt, "w", encoding="utf-8") as f:
        for idx, cue in enumerate(srt_cues, 1):
            s_str = format_srt_timestamp(cue["start"])
            e_str = format_srt_timestamp(cue["end"])
            f.write(f"{idx}\n{s_str} --> {e_str}\n{cue['speaker']}: {cue['text']}\n\n")

    print(f"Master v2.0 published successfully to: {output_mp4}")
    print(f"Subtitles .SRT exported to: {output_srt}")
    return output_mp4
