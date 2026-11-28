import json

with open("output/the_last_wedding_gift/generation_manifest.json", "r", encoding="utf-8") as f:
    manifest = json.load(f)

shots = manifest.get("shots", [])
print(f"Total shots in generation_manifest: {len(shots)}")
if shots:
    print("Sample shot 0:", json.dumps(shots[0], indent=2))

stage5 = manifest.get("stage5_master", {})
print("Stage 5 master:", json.dumps(stage5, indent=2))
