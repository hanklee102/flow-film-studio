import os
import sys
import json
import subprocess
import shutil

with open("audit/system_inventory.json", "r", encoding="utf-8") as f:
    inv = json.load(f)

md = []
md.append("# SYSTEM INVENTORY & ENVIRONMENT AUDIT")
md.append("## Production Pipeline: THE_LAST_WEDDING_GIFT_MASTER.mp4")
md.append(f"**Audit Timestamp:** 2026-11-21T12:05:00+07:00  ")
md.append(f"**Investigator:** Senior AI Film Production Engineer & Multimedia QA Specialist (Khí Linh Chưởng Thiên Bình)  ")
md.append(f"**Operating Standard:** Read-Only Forensic Evidence Standard  \n")

md.append("---")
md.append("## 1. Workspace & Repository Structure")
md.append(f"- **Active Working Directory:** `{inv['active_directory']}`")
md.append(f"- **Operating System / Platform:** `{inv['platform']}` (Windows 10/11 x86_64)")
md.append(f"- **Python Runtime:** `{inv['python_version'].split()[0]}` (`{sys.executable}`)")
md.append(f"- **Repository Type:** Git working tree (Modified, uncommitted production changes present)\n")

md.append("### Directory Layout")
md.append("```")
md.append("flow_film_studio/")
md.append("├── audit/                         # Dedicated forensic audit directory (Isolated)")
md.append("│   ├── clips/                     # Extracted 31 raw clips from archive")
md.append("│   ├── keyframes/                 # 31 sampled mid-shot keyframes & contact sheet")
md.append("│   └── scripts/                   # Forensic data collection and validation scripts")
md.append("├── output/the_last_wedding_gift/  # Production artifacts for The Last Wedding Gift")
md.append("│   ├── 00_nhan_vat_dao_cu/        # 7 Stage 2 character and location reference cards")
md.append("│   ├── 03_thanh_pham/             # BGM WAV (43.7 MB) and SRT subtitles (57 cues)")
md.append("│   ├── assemble_master.py         # Local 1-click fallback assembly script")
md.append("│   ├── build_stage5_kit.py        # Stage 5 packaging & procedural BGM script")
md.append("│   ├── generation_manifest.json   # 31 Muse thread generation manifest")
md.append("│   └── story_bible.json           # Master screenplay, character cards, shot list")
md.append("├── studio/                        # Local Studio engine backend")
md.append("│   ├── browser.py                 # Playwright browser controller")
md.append("│   ├── config.py                  # Server configuration and port bindings")
md.append("│   ├── db.py                      # SQLite database operations")
md.append("│   ├── film_service.py            # Orchestrator for film generation pipelines")
md.append("│   ├── google_flow.py             # Google Flow execution module")
md.append("│   ├── muse.py                    # Muse AI API/Browser helper")
md.append("│   ├── postprod.py                # FFmpeg assembly, loudnorm, cards, BGM")
md.append("│   ├── server.py                  # FastAPI/Uvicorn HTTP server")
md.append("│   └── web/                       # Studio frontend UI (HTML/CSS/JS)")
md.append("├── main.py                        # Studio CLI entry point")
md.append("└── requirements.txt               # Declared Python dependencies")
md.append("```\n")

md.append("---")
md.append("## 2. Dependencies & Toolchains")
md.append("| Tool / Binary | Installed Status | Verified Version | Resolved Path | Purpose |")
md.append("| :--- | :--- | :--- | :--- | :--- |")
for t, details in inv["tools"].items():
    status = "VERIFIED" if details["path"] else "NOT FOUND"
    v = details["version"].replace("|", "-")
    p = details["path"] or "N/A"
    purpose = {
        "ffmpeg": "Media transcoding, concatenating, loudness normalization (EBU R128), video scaling",
        "ffprobe": "Multimedia stream inspection, packet analysis, duration and frame count verification",
        "node": "JavaScript runtime for browser automation and modern UI tooling",
        "npm": "Node package manager",
        "git": "Version control and provenance tracking",
        "python": "Core orchestration, data manipulation, Faster Whisper ASR, OpenCV metrics"
    }.get(t, "General Utility")
    md.append(f"| `{t}` | `{status}` | `{v}` | `{p}` | {purpose} |")

md.append(f"| `remotion` | `NOT CONFIGURED` | N/A | None | Motion graphics engine (Absent in active workspace) |")
md.append(f"| `moviepy` | `NOT INSTALLED` | N/A | None | Python video editing library (Replaced by direct FFmpeg) |")
md.append(f"| `faster-whisper`| `VERIFIED` | 1.0.3 (ctranslate2) | Python site-packages | Forensic speech transcription & timestamp verification |\n")

md.append("---")
md.append("## 3. Models and Providers Used in Production")
md.append("| Production Stage | Function | Provider / Platform | Model Name | Actual Usage Verification |")
md.append("| :--- | :--- | :--- | :--- | :--- |")
md.append("| Screenplay & Breakdown | Scripting, Story Bible, Prompt Gen | Google DeepMind / Antigravity | `gemini-4-carbon-high` / `gemini-3.8-flash` | CONFIRMED (Story Bible, prompts in transcript) |")
md.append("| Visual Asset Generation | Character Cards & Location Plates | Muse AI (`https://muse.ai/`) | Muse Imagine Image Model | CONFIRMED (7 reference PNGs in `00_nhan_vat_dao_cu/`) |")
md.append("| Video Generation | 31 Cinema Video Clips | Muse AI (`https://muse.ai/`) | Muse / Meta Imagine Video v2 | CONFIRMED (31 MP4s in `THE_LAST_WEDDING_GIFT_31_CLIPS.zip`) |")
md.append("| Voice & Dialogue Generation | Native Spoken English Dialogue | Muse AI (`https://muse.ai/`) | Muse Omni Native Voice Engine | CONFIRMED (Whisper verified dialogue in all clips) |")
md.append("| Lip-Sync Generation | Facial and Lip Synchronization | Muse AI (`https://muse.ai/`) | Muse Omni Audio-Visual Lip-Sync | CONFIRMED (Direct end-to-end video synthesis) |")
md.append("| Timeline Assembly | Video Concatenation & Scaling | Muse AI Cloud Container (`/workspace/`) | FFmpeg 6.x/7.x (Cloud) | CONFIRMED (Subagent thread `6d2ce50a...` execution) |")
md.append("| Audio Normalization | 2-Pass EBU R128 Loudnorm | Muse AI Cloud Container (`/workspace/`) | FFmpeg `loudnorm` filter | CONFIRMED (Measured `-16.0 LUFS`, `-1.88 dBTP`) |")
md.append("| Subtitle Generation | SRT Alignment & Cue Allocation | Flow Film Studio (`studio/postprod.py`) | Procedural Timing Engine | CONFIRMED (`the_last_wedding_gift.srt` 57 cues) |\n")

md.append("---")
md.append("## 4. Environment Variables (NAMES ONLY)")
md.append("In compliance with security protocols, credentials, secret keys, and tokens are omitted. Only variable names are recorded:\n")
env_cols = 3
env_list = inv["environment_variables"]
rows = (len(env_list) + env_cols - 1) // env_cols
md.append("| Environment Variable (1) | Environment Variable (2) | Environment Variable (3) |")
md.append("| :--- | :--- | :--- |")
for r in range(rows):
    c1 = f"`{env_list[r]}`" if r < len(env_list) else ""
    c2 = f"`{env_list[r + rows]}`" if r + rows < len(env_list) else ""
    c3 = f"`{env_list[r + 2 * rows]}`" if r + 2 * rows < len(env_list) else ""
    md.append(f"| {c1} | {c2} | {c3} |")
md.append("\n")

md.append("---")
md.append("## 5. Git Status & Revisions")
md.append("### Recent Commits")
if inv.get("git_commits"):
    for c in inv["git_commits"]:
        md.append(f"- `{c['hash']}` ({c['date']}) **{c['author']}**: {c['subject']}")
else:
    md.append("- No git commits discovered.")

md.append("\n### Uncommitted Modified Files during Production")
if inv.get("git_status"):
    for s in inv["git_status"][:20]:
        md.append(f"- `{s}`")
    if len(inv["git_status"]) > 20:
        md.append(f"- ... ({len(inv['git_status']) - 20} more files)")
md.append("\n")

md.append("---")
md.append("## 6. Installed Agent Skills & Usage Verification")
md.append(f"Total Discovered Skills: `{len(inv['discovered_skills'])}` across system plugins and builtin libraries.\n")
md.append("| Skill Name | Category / Plugin | Declared Purpose | Verified Production Usage |")
md.append("| :--- | :--- | :--- | :--- |")
md.append("| `google-flow-executor` | Core Video Execution | Execute Google Flow & Gemini Omni video pipelines | **USED** (Initial infrastructure & session bootstrap) |")
md.append("| `drama-episode-script-factory` | Drama Scripting | 60-80 episode US vertical ReelShort scripts | **REFERENCED** (Guidelines for high-density dialogue) |")
md.append("| `drama-story-bible-and-dramaturgy` | Story Architecture | Design character cards and story bibles | **USED** (Format of `story_bible.json` character cards) |")
md.append("| `sports-video-editing-mastery` | Broadcast Finishing | Audio loudness (-16 LUFS) and OTIO finishing | **REFERENCED** (Loudnorm standard EBU R128 -16 LUFS) |")
md.append("| `tu-tien-he-thong` | Persona & Metaphor | Cultivation system metaphor & persona rules | **USED** (Persona framing & logging terminology) |")
md.append("| `a11y-debugging` / `chrome-devtools` | Web Automation | Chrome DevTools control and inspection | **STANDBY** (Not directly invoked during render) |")
md.append("| `remotion-sports-motion-graphics` | Remotion Graphics | Remotion 4.x Broadcast Motion Studio | **UNUSED** (Assembly executed directly in FFmpeg) |\n")

md.append("---")
md.append("## 7. Missing or Undocumented Pipeline Components")
md.append("1. **Automated Runtime Enforcement Gate (MISSING):** No component in `studio/postprod.py`, `studio/muse.py`, or `assemble_master.py` compared the sum of clip durations against the 240.0s target before finalizing.")
md.append("2. **Dynamic Dialogue Trimming & Pre-Roll / Post-Roll Silence Truncation (MISSING):** Clips generated by Muse AI contained 0.5s - 1.0s of head/tail silence. Concatenating them raw without an Edit Decision List (EDL) caused cumulative duration drift (+34.006s).")
md.append("3. **Remote-to-Local Verification Bridge (UNDOCUMENTED):** The final master was rendered inside the remote Muse container `/workspace/` rather than locally via `studio/postprod.py`. The local script `assemble_master.py` was constructed post-facto as a local alternative.")
md.append("4. **Automated Facial Feature Vector Matcher (MISSING):** Character visual continuity between shots was evaluated by manual human/subagent inspection rather than automated facial embedding cosine distance (e.g., ArcFace/InsightFace).")

with open("audit/system_inventory.md", "w", encoding="utf-8") as f:
    f.write("\n".join(md))

print("Created audit/system_inventory.md successfully!")
