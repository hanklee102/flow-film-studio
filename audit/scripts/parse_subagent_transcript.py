import json

transcript_path = r"C:\Users\Admin\.gemini\antigravity\brain\4dc15ba4-f2db-4d50-88ec-48019cb9b5c1\.system_generated\logs\transcript.jsonl"
with open(transcript_path, "r", encoding="utf-8") as f:
    lines = f.readlines()

print(f"Subagent transcript total lines: {len(lines)}")

assembly_lines = []
for idx, line in enumerate(lines):
    if any(k in line for k in ["6d2ce50a", "THE_LAST_WEDDING_GIFT_MASTER", "stage5", "loudnorm", "274", "ffmpeg"]):
        obj = json.loads(line)
        t = obj.get("type")
        s = obj.get("source")
        c = str(obj.get("content", ""))
        assembly_lines.append((idx, t, s, c[:200]))

print(f"Found {len(assembly_lines)} matching lines in transcript:")
for idx, t, s, preview in assembly_lines[-10:]:
    print(f"[{idx}] {t} ({s}): {preview}")
