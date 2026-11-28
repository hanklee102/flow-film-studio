import json
import re

with open("audit/transcription_analysis.json", "r", encoding="utf-8") as f:
    data = json.load(f)

def clean(s):
    s = re.sub(r"[^\w\s]", "", s.lower())
    return s.split()

report = []
total_expected_words = 0
total_spoken_words = 0

for item in data:
    s_num = item["shot_num"]
    exp = item["expected_text"]
    spk = item["spoken_text"]
    speaker = item["expected_speaker"]
    dur = item["duration_sec"]
    
    exp_w = clean(exp)
    spk_w = clean(spk)
    
    total_expected_words += len(exp_w)
    total_spoken_words += len(spk_w)
    
    # Calculate word overlap
    set_exp = set(exp_w)
    set_spk = set(spk_w)
    overlap = set_exp.intersection(set_spk)
    recall = len(overlap) / len(set_exp) if set_exp else 1.0
    
    wpm = (len(spk_w) / dur) * 60.0 if dur > 0 else 0
    
    report.append({
        "shot": s_num,
        "speaker": speaker,
        "duration_sec": dur,
        "expected_words": len(exp_w),
        "spoken_words": len(spk_w),
        "recall_score": round(recall, 3),
        "wpm": round(wpm, 1),
        "expected_snippet": exp[:40],
        "spoken_snippet": spk[:40]
    })

print(f"{'Shot':<5} | {'Speaker':<15} | {'Dur':<6} | {'Exp W':<6} | {'Spk W':<6} | {'Recall':<6} | {'WPM':<6}")
print("-" * 65)
for r in report:
    print(f"{r['shot']:02d}    | {r['speaker']:<15} | {r['duration_sec']:4.1f}s | {r['expected_words']:<6} | {r['spoken_words']:<6} | {r['recall_score']:<6.2f} | {r['wpm']:<6.1f}")

print("-" * 65)
print(f"Total Expected Words: {total_expected_words}")
print(f"Total Spoken Words: {total_spoken_words}")
print(f"Average Words Per Minute: {(total_spoken_words / 274.0) * 60:.1f} WPM")

with open("audit/dialogue_fidelity_summary.json", "w", encoding="utf-8") as f:
    json.dump({
        "total_expected_words": total_expected_words,
        "total_spoken_words": total_spoken_words,
        "avg_wpm": round((total_spoken_words / 274.0) * 60, 1),
        "shots": report
    }, f, indent=2)
