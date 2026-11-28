import os
import json

with open("output/the_last_wedding_gift/story_bible.json", "r", encoding="utf-8") as f:
    bible = json.load(f)

with open("audit/clips_ffprobe.json", "r", encoding="utf-8") as f:
    clips = json.load(f)

shots = bible.get("shots", [])

print(f"{'Shot':<5} | {'Planned':<7} | {'Actual':<7} | {'Diff':<6} | {'Speaker':<10} | {'Words':<5} | {'Dialogue Preview'}")
print("-" * 80)

total_planned = 0.0
total_actual = 0.0

breakdown = []

for i, c in enumerate(clips):
    shot_data = shots[i] if i < len(shots) else {}
    planned_sec = float(shot_data.get("estimated_duration_sec", 8.0))
    actual_sec = float(c.get("duration", 0.0))
    diff = actual_sec - planned_sec
    total_planned += planned_sec
    total_actual += actual_sec
    
    speaker = shot_data.get("speaker", "UNKNOWN")
    dialogue = shot_data.get("dialogue_en", "")
    words = len(dialogue.split()) if dialogue else 0
    
    breakdown.append({
        "shot_id": i + 1,
        "planned_sec": planned_sec,
        "actual_sec": actual_sec,
        "diff_sec": round(diff, 3),
        "speaker": speaker,
        "word_count": words,
        "dialogue": dialogue
    })
    
    preview = dialogue[:35] + ("..." if len(dialogue) > 35 else "")
    print(f"{i+1:02d}    | {planned_sec:6.2f}s | {actual_sec:6.2f}s | {diff:+5.2f}s | {speaker:<10} | {words:<5} | {preview}")

print("-" * 80)
print(f"TOTAL | {total_planned:6.2f}s | {total_actual:6.2f}s | {total_actual - total_planned:+5.2f}s")

with open("audit/shot_timing_comparison.json", "w", encoding="utf-8") as f:
    json.dump(breakdown, f, indent=2)
