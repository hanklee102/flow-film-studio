import os
import sys
import json
import zipfile
import subprocess
import hashlib

master_mp4 = r"C:\Users\Admin\Downloads\THE_LAST_WEDDING_GIFT_MASTER.mp4"
zip_path = r"C:\Users\Admin\Downloads\THE_LAST_WEDDING_GIFT_31_CLIPS.zip"
clips_dir = os.path.join("audit", "clips")
os.makedirs(clips_dir, exist_ok=True)

# 1. Unpack clips if not unpacked
if os.path.exists(zip_path):
    with zipfile.ZipFile(zip_path, "r") as z:
        z.extractall(clips_dir)
    print(f"Extracted {len(os.listdir(clips_dir))} items into {clips_dir}")

# 2. Master analysis
cmd = [
    "ffprobe", "-v", "quiet", "-print_format", "json",
    "-show_format", "-show_streams", master_mp4
]
res = subprocess.run(cmd, capture_output=True, text=True)
master_meta = json.loads(res.stdout) if res.stdout else {}

with open(os.path.join("audit", "master_ffprobe.json"), "w", encoding="utf-8") as f:
    json.dump(master_meta, f, indent=2)

fmt = master_meta.get("format", {})
print("\n=== MASTER MP4 ===")
print("File:", master_mp4)
print(f"Size: {fmt.get('size')} bytes ({int(fmt.get('size', 0))/(1024*1024):.2f} MB)")
print(f"Duration: {fmt.get('duration')} s")
print(f"Bitrate: {fmt.get('bit_rate')} bps")

for s in master_meta.get("streams", []):
    idx = s.get("index")
    codec = s.get("codec_name")
    ctype = s.get("codec_type")
    w = s.get("width")
    h = s.get("height")
    fps = s.get("r_frame_rate")
    dur = s.get("duration")
    br = s.get("bit_rate")
    sr = s.get("sample_rate")
    ch = s.get("channels")
    frames = s.get("nb_frames")
    print(f"  Stream #{idx}: {ctype} {codec} | res={w}x{h} fps={fps} dur={dur} frames={frames} sr={sr} ch={ch} br={br}")

# 3. Analyze all 31 clips
clips_meta = []
total_clip_duration = 0.0

for i in range(1, 32):
    clip_name = f"{i:02d}_shot.mp4"
    clip_path = os.path.join(clips_dir, clip_name)
    if not os.path.exists(clip_path):
        print(f"Clip missing: {clip_name}")
        continue
    
    # Hash
    with open(clip_path, "rb") as cf:
        sha256 = hashlib.sha256(cf.read()).hexdigest()
    
    # ffprobe
    cmd = [
        "ffprobe", "-v", "quiet", "-print_format", "json",
        "-show_format", "-show_streams", clip_path
    ]
    res = subprocess.run(cmd, capture_output=True, text=True)
    c_meta = json.loads(res.stdout) if res.stdout else {}
    c_fmt = c_meta.get("format", {})
    dur = float(c_fmt.get("duration", 0.0))
    total_clip_duration += dur
    
    v_stream = next((s for s in c_meta.get("streams", []) if s.get("codec_type") == "video"), {})
    a_stream = next((s for s in c_meta.get("streams", []) if s.get("codec_type") == "audio"), {})
    
    clips_meta.append({
        "shot_id": i,
        "filename": clip_name,
        "size": os.path.getsize(clip_path),
        "sha256": sha256,
        "duration": dur,
        "width": v_stream.get("width"),
        "height": v_stream.get("height"),
        "fps": v_stream.get("r_frame_rate"),
        "video_codec": v_stream.get("codec_name"),
        "audio_codec": a_stream.get("codec_name"),
        "sample_rate": a_stream.get("sample_rate"),
        "channels": a_stream.get("channels")
    })

with open(os.path.join("audit", "clips_ffprobe.json"), "w", encoding="utf-8") as f:
    json.dump(clips_meta, f, indent=2)

print(f"\nAnalyzed {len(clips_meta)} clips. Sum of individual clip durations = {total_clip_duration:.3f} s")
print(f"Master MP4 duration = {float(fmt.get('duration', 0.0)):.3f} s")
print(f"Difference (Master vs Sum of clips): {float(fmt.get('duration', 0.0)) - total_clip_duration:.3f} s")
print(f"Target duration = 240.000 s")
print(f"Excess over target = {float(fmt.get('duration', 0.0)) - 240.0:.3f} s")
