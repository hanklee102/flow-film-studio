import json

transcript_path = r"C:\Users\Admin\.gemini\antigravity\brain\4dc15ba4-f2db-4d50-88ec-48019cb9b5c1\.system_generated\logs\transcript_full.jsonl"
with open(transcript_path, "r", encoding="utf-8") as f:
    lines = f.readlines()

for idx in [613, 614, 615, 618, 620, 622, 624, 625, 627]:
    if idx < len(lines):
        obj = json.loads(lines[idx])
        print(f"=== LINE {idx} ===")
        print(f"Type: {obj.get('type')}, Source: {obj.get('source')}")
        content = str(obj.get("content", ""))
        tool_calls = obj.get("tool_calls", [])
        if tool_calls:
            print("Tool calls:", json.dumps(tool_calls, indent=2))
        if content:
            print("Content:", content[:1500])
