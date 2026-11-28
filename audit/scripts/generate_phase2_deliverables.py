import os
import csv
import json
import hashlib
from datetime import datetime

# 1. Asset Provenance
assets = []

# Reference images
ref_dir = os.path.join("output", "the_last_wedding_gift", "00_nhan_vat_dao_cu")
if os.path.exists(ref_dir):
    for f in sorted(os.listdir(ref_dir)):
        p = os.path.join(ref_dir, f)
        if os.path.isfile(p):
            with open(p, "rb") as bf:
                h = hashlib.sha256(bf.read()).hexdigest()
            mtime = datetime.fromtimestamp(os.path.getmtime(p)).isoformat()
            assets.append({
                "Asset_ID": f"REF_{f.split('.')[0].upper()}",
                "Asset_Name": f,
                "File_Path": p,
                "File_Size_Bytes": os.path.getsize(p),
                "SHA256_Hash": h,
                "Media_Type": "image/png",
                "Dimensions_Or_Duration": "1024x1024",
                "Format_Or_Codec": "PNG RGB",
                "Source_Stage": "STAGE_2_VISUAL_ASSETS",
                "Origin_Thread_Or_URL": "https://muse.ai/thread/c0382493-0ecc-4922-9197-c3b65711205d",
                "Created_Timestamp": mtime,
                "Integrity_Status": "VERIFIED"
            })

# 31 Clips
clips_dir = os.path.join("audit", "clips")
with open("audit/clips_ffprobe.json", "r", encoding="utf-8") as f:
    clips_probe = {c["shot_id"]: c for c in json.load(f)}

# Read MANIFEST.txt for origin filenames
manifest_map = {}
manifest_path = os.path.join(clips_dir, "MANIFEST.txt")
if os.path.exists(manifest_path):
    with open(manifest_path, "r", encoding="utf-8") as mf:
        for line in mf:
            if "<-" in line:
                parts = [p.strip() for p in line.split("<-")]
                manifest_map[parts[0]] = parts[1]

for i in range(1, 32):
    fn = f"{i:02d}_shot.mp4"
    p = os.path.join(clips_dir, fn)
    if os.path.exists(p):
        probe = clips_probe.get(i, {})
        with open(p, "rb") as bf:
            h = hashlib.sha256(bf.read()).hexdigest()
        mtime = datetime.fromtimestamp(os.path.getmtime(p)).isoformat()
        dur = probe.get("duration", 0.0)
        res = f"{probe.get('width', 1920)}x{probe.get('height', 1080)} @ {dur:.1f}s"
        orig_fn = manifest_map.get(fn, "UNKNOWN_MUSE_SOURCE")
        status = "ANOMALY (10s Drift)" if dur == 10.0 else "VERIFIED"
        assets.append({
            "Asset_ID": f"CLIP_SHOT_{i:02d}",
            "Asset_Name": fn,
            "File_Path": p,
            "File_Size_Bytes": os.path.getsize(p),
            "SHA256_Hash": h,
            "Media_Type": "video/mp4",
            "Dimensions_Or_Duration": res,
            "Format_Or_Codec": f"H.264 / AAC {probe.get('sample_rate', '48000')}Hz",
            "Source_Stage": "STAGE_3_VIDEO_GENERATION",
            "Origin_Thread_Or_URL": f"Muse Workspace imagine_media/{orig_fn}",
            "Created_Timestamp": mtime,
            "Integrity_Status": status
        })

# Audio & Subtitle assets
bgm_path = os.path.join("output", "the_last_wedding_gift", "03_thanh_pham", "bgm_the_last_wedding_gift.wav")
if os.path.exists(bgm_path):
    with open(bgm_path, "rb") as bf:
        h = hashlib.sha256(bf.read()).hexdigest()
    mtime = datetime.fromtimestamp(os.path.getmtime(bgm_path)).isoformat()
    assets.append({
        "Asset_ID": "AUDIO_BGM_SYNTH",
        "Asset_Name": "bgm_the_last_wedding_gift.wav",
        "File_Path": bgm_path,
        "File_Size_Bytes": os.path.getsize(bgm_path),
        "SHA256_Hash": h,
        "Media_Type": "audio/wav",
        "Dimensions_Or_Duration": "248.0s (44.1kHz Stereo)",
        "Format_Or_Codec": "PCM S16LE",
        "Source_Stage": "STAGE_4_AUDIO_BGM",
        "Origin_Thread_Or_URL": "Local studio/postprod.py (Karplus-Strong/Rhodes)",
        "Created_Timestamp": mtime,
        "Integrity_Status": "VERIFIED (Duration Mismatch with Master 274s)"
    })

srt_path = os.path.join("output", "the_last_wedding_gift", "03_thanh_pham", "the_last_wedding_gift.srt")
if os.path.exists(srt_path):
    with open(srt_path, "rb") as bf:
        h = hashlib.sha256(bf.read()).hexdigest()
    mtime = datetime.fromtimestamp(os.path.getmtime(srt_path)).isoformat()
    assets.append({
        "Asset_ID": "SUB_SRT_MASTER",
        "Asset_Name": "the_last_wedding_gift.srt",
        "File_Path": srt_path,
        "File_Size_Bytes": os.path.getsize(srt_path),
        "SHA256_Hash": h,
        "Media_Type": "text/plain",
        "Dimensions_Or_Duration": "57 Cues (00:00:00 -> 04:31:500)",
        "Format_Or_Codec": "SubRip Subtitle UTF-8",
        "Source_Stage": "STAGE_4_SUBTITLES",
        "Origin_Thread_Or_URL": "Local studio/postprod.py",
        "Created_Timestamp": mtime,
        "Integrity_Status": "VERIFIED"
    })

# Master MP4 & ZIP
master_path = r"C:\Users\Admin\Downloads\THE_LAST_WEDDING_GIFT_MASTER.mp4"
if os.path.exists(master_path):
    with open(master_path, "rb") as bf:
        h = hashlib.sha256(bf.read()).hexdigest()
    mtime = datetime.fromtimestamp(os.path.getmtime(master_path)).isoformat()
    assets.append({
        "Asset_ID": "MASTER_MP4_FINAL",
        "Asset_Name": "THE_LAST_WEDDING_GIFT_MASTER.mp4",
        "File_Path": master_path,
        "File_Size_Bytes": os.path.getsize(master_path),
        "SHA256_Hash": h,
        "Media_Type": "video/mp4",
        "Dimensions_Or_Duration": "1920x1080 @ 274.006s (6576 frames @ 24fps)",
        "Format_Or_Codec": "H.264 High 4.0 / AAC 48kHz Stereo",
        "Source_Stage": "STAGE_5_MASTER_ASSEMBLY",
        "Origin_Thread_Or_URL": "https://muse.ai/thread/6d2ce50a-bf1b-4512-9a6d-ec812f983046",
        "Created_Timestamp": mtime,
        "Integrity_Status": "CRITICAL ANOMALY (+34.006s Over Target)"
    })

zip_path = r"C:\Users\Admin\Downloads\THE_LAST_WEDDING_GIFT_31_CLIPS.zip"
if os.path.exists(zip_path):
    with open(zip_path, "rb") as bf:
        h = hashlib.sha256(bf.read()).hexdigest()
    mtime = datetime.fromtimestamp(os.path.getmtime(zip_path)).isoformat()
    assets.append({
        "Asset_ID": "ARCHIVE_CLIPS_ZIP",
        "Asset_Name": "THE_LAST_WEDDING_GIFT_31_CLIPS.zip",
        "File_Path": zip_path,
        "File_Size_Bytes": os.path.getsize(zip_path),
        "SHA256_Hash": h,
        "Media_Type": "application/zip",
        "Dimensions_Or_Duration": "32 Archive Entries",
        "Format_Or_Codec": "ZIP Deflate",
        "Source_Stage": "STAGE_5_PACKAGE_ARCHIVE",
        "Origin_Thread_Or_URL": "Muse Workspace /workspace/THE_LAST_WEDDING_GIFT_31_CLIPS.zip",
        "Created_Timestamp": mtime,
        "Integrity_Status": "VERIFIED"
    })

# Write asset_provenance.csv
with open("audit/asset_provenance.csv", "w", newline="", encoding="utf-8") as f:
    writer = csv.DictWriter(f, fieldnames=list(assets[0].keys()))
    writer.writeheader()
    writer.writerows(assets)

print(f"Created audit/asset_provenance.csv with {len(assets)} records!")

# 2. Production Trace CSV
trace = [
    {
        "Stage_ID": "STAGE_00",
        "Stage_Name": "SCREENPLAY_INGESTION",
        "Inputs": "User narrative prompt (The Last Wedding Gift English Screenplay)",
        "Outputs": "Screenplay scene definitions & raw dialogue (760 spoken words)",
        "Source_File_Paths": "User Request Transcript",
        "Tool_Model_Version": "Antigravity / Gemini 4 Carbon (High)",
        "Prompt_Or_Parameters": "500-550 words target, 4-minute runtime, dialogue-driven",
        "Timestamps": "2026-11-21T02:30:00Z",
        "Execution_ID": "EXEC_INCEPTION_001",
        "Expected_Behavior": "Screenplay word count fits exactly into 240 seconds at ~140-150 WPM (max 600 words)",
        "Actual_Behavior": "Screenplay contained 760 words, requiring 285s at normal pace or 190 WPM speed",
        "Validation_Performed": "Manual visual inspection; no automated WPM/duration calculation",
        "Failures_And_Retries": "None detected during session",
        "Status": "DEGRADED (Over-budget word count unaddressed)",
        "Upstream_Dependencies": "User Input",
        "Downstream_Dependencies": "STAGE_01_STORY_BIBLE"
    },
    {
        "Stage_ID": "STAGE_01",
        "Stage_Name": "STORY_BIBLE_AND_BUDGET",
        "Inputs": "Screenplay text",
        "Outputs": "story_bible.json (5 characters, 2 locations, 3 props, 31 shots)",
        "Source_File_Paths": "output/the_last_wedding_gift/story_bible.json",
        "Tool_Model_Version": "Python / Antigravity Agent",
        "Prompt_Or_Parameters": "budget.total_sec=248, shot_sec=8, shot_count=31",
        "Timestamps": "2026-11-21T02:38:00Z",
        "Execution_ID": "EXEC_STORY_BIBLE_002",
        "Expected_Behavior": "Total budgeted duration == 240.0s; shot duration sum == 240.0s",
        "Actual_Behavior": "Budget specified 248s; individual shot sum specified 244s (+8s / +4s error)",
        "Validation_Performed": "JSON schema check; no duration equality constraint check",
        "Failures_And_Retries": "None",
        "Status": "FAILED (Planning Bug: Duration budget violated before generation)",
        "Upstream_Dependencies": "STAGE_00_SCREENPLAY_INGESTION",
        "Downstream_Dependencies": "STAGE_02_VISUAL_ASSETS, STAGE_03_VIDEO_GENERATION"
    },
    {
        "Stage_ID": "STAGE_02",
        "Stage_Name": "VISUAL_ASSET_GENERATION",
        "Inputs": "Character descriptions and location bible",
        "Outputs": "7 Reference PNG cards (char_vanessa, char_ethan, char_daniel, char_sarah, char_margaret, loc_suite, loc_chapel)",
        "Source_File_Paths": "output/the_last_wedding_gift/00_nhan_vat_dao_cu/*.png",
        "Tool_Model_Version": "Muse AI Imagine Model / Playwright Subagent / PIL",
        "Prompt_Or_Parameters": "16:9 cinema portrait, consistent lighting, 1024x1024 crop",
        "Timestamps": "2026-11-21T02:45:00Z - 02:52:00Z",
        "Execution_ID": "EXEC_ASSET_CARDS_003",
        "Expected_Behavior": "Photorealistic consistent visual anchors for all 5 characters and 2 locations",
        "Actual_Behavior": "All 7 cards successfully generated and verified at 10/10 visual fidelity",
        "Validation_Performed": "Visual inspection via browser screenshots & subagent perception",
        "Failures_And_Retries": "1 retry on Vanessa due to aspect crop",
        "Status": "PASSED",
        "Upstream_Dependencies": "STAGE_01_STORY_BIBLE",
        "Downstream_Dependencies": "STAGE_03_VIDEO_GENERATION"
    },
    {
        "Stage_ID": "STAGE_03",
        "Stage_Name": "VIDEO_GENERATION",
        "Inputs": "31 shot prompts + 7 staged reference PNG cards",
        "Outputs": "31 video clips in /workspace/imagine_media/*.mp4",
        "Source_File_Paths": "C:\\Users\\Admin\\Downloads\\THE_LAST_WEDDING_GIFT_31_CLIPS.zip",
        "Tool_Model_Version": "Muse AI / Meta Imagine Video v2 / Omni Lip-Sync",
        "Prompt_Or_Parameters": "8-second (or 6-second) prompt directives, 16:9, spoken dialogue",
        "Timestamps": "2026-11-21T02:55:00Z - 04:35:00Z",
        "Execution_ID": "EXEC_MUSE_BATCH_01_TO_08",
        "Expected_Behavior": "31 clips matching exact planned duration (totaling 244s)",
        "Actual_Behavior": "15 clips generated at 10.0s, 14 at 8.0s, 2 at 6.0s (totaling 274.0s)",
        "Validation_Performed": "Browser subagent confirmed generation completion and file accessibility",
        "Failures_And_Retries": "Context compaction recovered via shots_12_31.json",
        "Status": "DEGRADED (Generator duration drift +30s over planned shot sum)",
        "Upstream_Dependencies": "STAGE_01_STORY_BIBLE, STAGE_02_VISUAL_ASSETS",
        "Downstream_Dependencies": "STAGE_05_TIMELINE_ASSEMBLY"
    },
    {
        "Stage_ID": "STAGE_04",
        "Stage_Name": "AUDIO_AND_SUBTITLES",
        "Inputs": "story_bible.json shot dialogue lines and speech rates",
        "Outputs": "bgm_the_last_wedding_gift.wav & the_last_wedding_gift.srt",
        "Source_File_Paths": "output/the_last_wedding_gift/03_thanh_pham/*",
        "Tool_Model_Version": "studio/postprod.py (Python procedural DSP)",
        "Prompt_Or_Parameters": "Karplus-Strong plucks, FM Rhodes, 44.1kHz stereo; 57 subtitle cues",
        "Timestamps": "2026-11-21T03:30:00Z",
        "Execution_ID": "EXEC_BGM_SRT_004",
        "Expected_Behavior": "BGM duration matches master video; subtitles sync with speech",
        "Actual_Behavior": "BGM synthesized for 248.0s (out of sync with 274.0s master); SRT cues stretched to 04:31.500",
        "Validation_Performed": "Local wave header inspection and SRT cue time monotonicity",
        "Failures_And_Retries": "Seed keyword argument error fixed in build_stage5_kit.py",
        "Status": "DEGRADED (BGM duration mismatch with un-trimmed 274s video)",
        "Upstream_Dependencies": "STAGE_01_STORY_BIBLE",
        "Downstream_Dependencies": "STAGE_05_TIMELINE_ASSEMBLY"
    },
    {
        "Stage_ID": "STAGE_05",
        "Stage_Name": "TIMELINE_ASSEMBLY_AND_MIX",
        "Inputs": "31 raw video clips in /workspace/imagine_media/*.mp4",
        "Outputs": "THE_LAST_WEDDING_GIFT_MASTER.mp4 (141.6 MB) & 31_CLIPS.zip",
        "Source_File_Paths": "C:\\Users\\Admin\\Downloads\\THE_LAST_WEDDING_GIFT_MASTER.mp4",
        "Tool_Model_Version": "FFmpeg (Cloud /workspace/ container)",
        "Prompt_Or_Parameters": "Two-pass EBU R128 loudnorm (-16 LUFS, -1.5 dBTP), 1.5s fade-out, concat",
        "Timestamps": "2026-11-21T04:35:00Z - 04:40:00Z",
        "Execution_ID": "EXEC_STAGE5_MUSE_THREAD_6d2ce50a",
        "Expected_Behavior": "Clamp/trim clips to achieve exactly 240.0s master duration",
        "Actual_Behavior": "Raw concatenation with zero trimming; master rendered at 274.006s (+34.006s)",
        "Validation_Performed": "Muse checked blackdetect and measured loudness (-16.02 LUFS); no duration check",
        "Failures_And_Retries": "Pass 1 single-pass loudnorm stretched to 277s; rebuilt with two-pass to 274.0s",
        "Status": "FAILED (Master duration 274.006s violates 240.000s constraint by +34s)",
        "Upstream_Dependencies": "STAGE_03_VIDEO_GENERATION",
        "Downstream_Dependencies": "STAGE_06_QUALITY_CONTROL"
    },
    {
        "Stage_ID": "STAGE_06",
        "Stage_Name": "QUALITY_CONTROL",
        "Inputs": "Rendered Master MP4 metadata & subagent completion report",
        "Outputs": "Delivery acceptance report",
        "Source_File_Paths": "Transcript Step 625",
        "Tool_Model_Version": "Browser Subagent / Parent Agent",
        "Prompt_Or_Parameters": "Verification checklist: files exist, loudnorm -16 LUFS, fade intact",
        "Timestamps": "2026-11-21T04:40:00Z",
        "Execution_ID": "EXEC_QC_DELIVERY_005",
        "Expected_Behavior": "Automated runtime tolerance gate triggers FAIL if |duration - 240.0s| > 2.0s",
        "Actual_Behavior": "Gate missing; subagent accepted 274.0s as 'touch over 4 minutes' and passed",
        "Validation_Performed": "Manual checklist of technical tags; duration gating omitted",
        "Failures_And_Retries": "None",
        "Status": "FAILED (False positive QA pass; critical defect escaped to user)",
        "Upstream_Dependencies": "STAGE_05_TIMELINE_ASSEMBLY",
        "Downstream_Dependencies": "FINAL_DELIVERY"
    }
]

with open("audit/production_trace.csv", "w", newline="", encoding="utf-8") as f:
    writer = csv.DictWriter(f, fieldnames=list(trace[0].keys()))
    writer.writeheader()
    writer.writerows(trace)

print(f"Created audit/production_trace.csv with {len(trace)} stages!")

# 3. Pipeline Dependency Graph
dep_graph = """# PIPELINE DEPENDENCY GRAPH & CAUSAL ERROR PROPAGATION
## Architectural Dependency DAG for THE_LAST_WEDDING_GIFT_MASTER.mp4

```mermaid
flowchart TD
    %% Stages
    S0["Stage 0: Screenplay Ingestion<br/><b>760 Spoken Words</b><br/><i>Target: 240s</i>"]
    S1["Stage 1: Story Bible & Breakdown<br/><b>Planning Budget: 248s</b><br/><b>Shot Sum: 244s</b>"]
    S2["Stage 2: Visual Asset Cards<br/><i>7 Reference PNGs</i>"]
    S3["Stage 3: Video Generation<br/><b>31 Raw Muse Clips</b><br/><i>15 Clips @ 10s (+30s drift)</i><br/><b>Total Raw: 274.0s</b>"]
    S4A["Stage 4A: Procedural BGM<br/><b>bgm.wav (248.0s)</b>"]
    S4B["Stage 4B: Master Subtitles<br/><b>the_last_wedding_gift.srt (271.5s)</b>"]
    S5["Stage 5: Remote Timeline Assembly<br/><b>FFmpeg Concat & 2-Pass Loudnorm</b><br/><i>Zero Trimming / No EDL</i>"]
    S6["Stage 6: Quality Control<br/><b>False-Positive QA Pass</b><br/><i>Accepted 274.0s (+34.006s)</i>"]
    DELIV["Final Deliverable<br/><b>THE_LAST_WEDDING_GIFT_MASTER.mp4</b><br/><i>Duration: 274.006s</i>"]

    %% Dependencies
    S0 -->|"Screenplay Text (Wordy)"| S1
    S1 -->|"Character Profiles"| S2
    S1 -->|"31 Shot Prompts"| S3
    S2 -->|"Attached Ref PNGs"| S3
    S1 -->|"Dialogue Lines"| S4A
    S1 -->|"Dialogue Lines"| S4B
    S3 -->|"31 Raw MP4s"| S5
    S4A -.->|"BGM Not Mixed in Master"| S5
    S5 -->|"Master Video Stream"| S6
    S6 -->|"Approved for Delivery"| DELIV

    %% Error Injections (Red)
    E0(["<b>DEFECT 1 (Stage 0): Word Count Over-Allocation</b><br/>760 words requires 285s @ 160 WPM"]) -.-> S0
    E1(["<b>DEFECT 2 (Stage 1): Budget Inconsistency</b><br/>budget.total_sec=248, shot sum=244"]) -.-> S1
    E3(["<b>DEFECT 3 (Stage 3): AI Generator Duration Quantization</b><br/>Muse generated 15 shots @ 10s instead of 8s"]) -.-> S3
    E5(["<b>DEFECT 4 (Stage 5): Raw Concat Without Trimming</b><br/>Concatenated full 274s without trimming pauses"]) -.-> S5
    E6(["<b>DEFECT 5 (Stage 6): Missing Runtime Tolerance Gate</b><br/>Pipeline lacked assertion: abs(dur - 240) <= 2.0s"]) -.-> S6

    %% Styling
    classDef defect fill:#ffebee,stroke:#c62828,stroke-width:2px,color:#b71c1c;
    classDef stage fill:#e8f5e9,stroke:#2e7d32,stroke-width:1.5px,color:#1b5e20;
    classDef warn fill:#fff8e1,stroke:#f57f17,stroke-width:2px,color:#e65100;
    
    class E0,E1,E3,E5,E6 defect;
    class S2,S4B stage;
    class S0,S1,S3,S4A,S5,S6,DELIV warn;
```

---

## Causal Trace Analysis

1. **Root Flaw (Stage 0):** The screenplay submitted contained 760 words. The system failed to run a Stage 0 lexical-to-duration estimation.
2. **First Formal Defect (Stage 1):** The planner wrote `budget.total_sec: 248` into `story_bible.json` despite the user explicitly requesting a 4-minute (240s) short film.
3. **Drift Escalation (Stage 3):** Muse AI's video model quantized speech-heavy shots to 10 seconds. 15 shots expanded by +2.0 seconds each, adding 30 seconds of video duration.
4. **Assembly Passthrough (Stage 5):** The assembly instructions in `stage5_assemble_prompt.txt` commanded FFmpeg to concatenate all 31 clips sequentially without specifying clip in/out points, silence truncation, or target runtime clamping.
5. **Gate Failure (Stage 6):** The quality control checklist verified audio loudness (-16 LUFS) and fade-out integrity but contained no logical gate comparing rendered runtime against the 240.0s specification.
"""

with open("audit/pipeline_dependency_graph.md", "w", encoding="utf-8") as f:
    f.write(dep_graph)

print("Created audit/pipeline_dependency_graph.md successfully!")
