import subprocess
import json
import os

master_mp4 = r"C:\Users\Admin\Downloads\THE_LAST_WEDDING_GIFT_MASTER.mp4"

# 1. Run ebur128 loudness check on Master
print("--- Running EBU R128 Loudness Filter ---")
cmd = [
    "ffmpeg", "-hide_banner", "-i", master_mp4,
    "-af", "ebur128=framelog=verbose",
    "-f", "null", "-"
]
res = subprocess.run(cmd, capture_output=True, text=True)
lines = res.stderr.splitlines()

summary_lines = []
capture = False
for line in lines:
    if "Summary:" in line:
        capture = True
    if capture:
        summary_lines.append(line)

print("\n".join(summary_lines[:25]))

# 2. Run blackdetect on Master
print("\n--- Running Blackdetect Filter ---")
cmd = [
    "ffmpeg", "-hide_banner", "-i", master_mp4,
    "-vf", "blackdetect=d=0.1:pix_th=0.10",
    "-f", "null", "-"
]
res = subprocess.run(cmd, capture_output=True, text=True)
black_lines = [l for l in res.stderr.splitlines() if "blackdetect" in l]
print(f"Black segments detected: {len(black_lines)}")
for bl in black_lines[:10]:
    print(" ", bl)

# 3. Run silencedetect on Master
print("\n--- Running Silencedetect Filter ---")
cmd = [
    "ffmpeg", "-hide_banner", "-i", master_mp4,
    "-af", "silencedetect=n=-40dB:d=0.5",
    "-f", "null", "-"
]
res = subprocess.run(cmd, capture_output=True, text=True)
silence_lines = [l for l in res.stderr.splitlines() if "silence_" in l]
print(f"Silence segments detected: {len(silence_lines)}")
for sl in silence_lines[:15]:
    print(" ", sl)
