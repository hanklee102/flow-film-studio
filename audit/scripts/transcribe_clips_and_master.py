import os
import json
import subprocess
from faster_whisper import WhisperModel

clips_dir = os.path.join("audit", "clips")
out_json = os.path.join("audit", "transcription_analysis.json")

print("Loading Whisper model...")
model = WhisperModel("tiny", device="cpu", compute_type="int8")

# Load screenplay shots
with open("output/the_last_wedding_gift/story_bible.json", "r", encoding="utf-8") as f:
    bible = json.load(f)
shots_bible = {s["shot_num"]: s for s in bible.get("shots", [])}

results = []

for i in range(1, 32):
    clip_file = os.path.join(clips_dir, f"{i:02d}_shot.mp4")
    if not os.path.exists(clip_file):
        continue
    
    # Transcribe clip
    segments, info = model.transcribe(clip_file, beam_size=5, word_timestamps=True, language="en")
    
    clip_text = []
    words_detail = []
    for segment in segments:
        clip_text.append(segment.text.strip())
        if segment.words:
            for w in segment.words:
                words_detail.append({
                    "word": w.word.strip(),
                    "start": round(w.start, 2),
                    "end": round(w.end, 2),
                    "probability": round(w.probability, 2)
                })
    
    spoken_str = " ".join(clip_text)
    
    # Expected lines from bible
    b_shot = shots_bible.get(i, {})
    expected_lines = b_shot.get("lines", [])
    expected_text = " ".join([l.get("text", "") for l in expected_lines])
    speaker = ", ".join([l.get("speaker", "") for l in expected_lines])
    
    results.append({
        "shot_num": i,
        "clip_file": f"{i:02d}_shot.mp4",
        "expected_speaker": speaker,
        "expected_text": expected_text,
        "spoken_text": spoken_str,
        "words_count": len(words_detail),
        "duration_sec": round(info.duration, 2),
        "words": words_detail
    })
    print(f"Shot {i:02d} ({info.duration:.1f}s): {spoken_str[:70]}...")

with open(out_json, "w", encoding="utf-8") as f:
    json.dump(results, f, indent=2)

print(f"\nSaved word-level transcriptions for all {len(results)} clips to {out_json}")
