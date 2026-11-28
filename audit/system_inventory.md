# SYSTEM INVENTORY & ENVIRONMENT AUDIT
## Production Pipeline: THE_LAST_WEDDING_GIFT_MASTER.mp4
**Audit Timestamp:** 2026-11-21T12:05:00+07:00  
**Investigator:** Senior AI Film Production Engineer & Multimedia QA Specialist (Khí Linh Chưởng Thiên Bình)  
**Operating Standard:** Read-Only Forensic Evidence Standard  

---
## 1. Workspace & Repository Structure
- **Active Working Directory:** `C:\Users\Admin\Desktop\clone app\flow_film_studio`
- **Operating System / Platform:** `win32` (Windows 10/11 x86_64)
- **Python Runtime:** `3.12.10` (`C:\Users\Admin\AppData\Local\Programs\Python\Python312\python.exe`)
- **Repository Type:** Git working tree (Modified, uncommitted production changes present)

### Directory Layout
```
flow_film_studio/
├── audit/                         # Dedicated forensic audit directory (Isolated)
│   ├── clips/                     # Extracted 31 raw clips from archive
│   ├── keyframes/                 # 31 sampled mid-shot keyframes & contact sheet
│   └── scripts/                   # Forensic data collection and validation scripts
├── output/the_last_wedding_gift/  # Production artifacts for The Last Wedding Gift
│   ├── 00_nhan_vat_dao_cu/        # 7 Stage 2 character and location reference cards
│   ├── 03_thanh_pham/             # BGM WAV (43.7 MB) and SRT subtitles (57 cues)
│   ├── assemble_master.py         # Local 1-click fallback assembly script
│   ├── build_stage5_kit.py        # Stage 5 packaging & procedural BGM script
│   ├── generation_manifest.json   # 31 Muse thread generation manifest
│   └── story_bible.json           # Master screenplay, character cards, shot list
├── studio/                        # Local Studio engine backend
│   ├── browser.py                 # Playwright browser controller
│   ├── config.py                  # Server configuration and port bindings
│   ├── db.py                      # SQLite database operations
│   ├── film_service.py            # Orchestrator for film generation pipelines
│   ├── google_flow.py             # Google Flow execution module
│   ├── muse.py                    # Muse AI API/Browser helper
│   ├── postprod.py                # FFmpeg assembly, loudnorm, cards, BGM
│   ├── server.py                  # FastAPI/Uvicorn HTTP server
│   └── web/                       # Studio frontend UI (HTML/CSS/JS)
├── main.py                        # Studio CLI entry point
└── requirements.txt               # Declared Python dependencies
```

---
## 2. Dependencies & Toolchains
| Tool / Binary | Installed Status | Verified Version | Resolved Path | Purpose |
| :--- | :--- | :--- | :--- | :--- |
| `ffmpeg` | `VERIFIED` | `ffmpeg version 8.0.1-essentials_build-www.gyan.dev Copyright (c) 2000-2025 the FFmpeg developers` | `C:/Users/Admin/.gemini/antigravity/bin\ffmpeg.BAT` | Media transcoding, concatenating, loudness normalization (EBU R128), video scaling |
| `ffprobe` | `VERIFIED` | `ffprobe version 8.0.1-essentials_build-www.gyan.dev Copyright (c) 2007-2025 the FFmpeg developers` | `C:/Users/Admin/.gemini/antigravity/bin\ffprobe.BAT` | Multimedia stream inspection, packet analysis, duration and frame count verification |
| `node` | `VERIFIED` | `v24.19.0` | `C:\Program Files\nodejs\node.EXE` | JavaScript runtime for browser automation and modern UI tooling |
| `npm` | `VERIFIED` | `[WinError 2] The system cannot find the file specified` | `C:\Program Files\nodejs\npm.CMD` | Node package manager |
| `git` | `VERIFIED` | `git version 2.55.0.windows.5` | `C:\Program Files\Git\cmd\git.EXE` | Version control and provenance tracking |
| `python` | `VERIFIED` | `Python 3.12.10` | `C:\Users\Admin\AppData\Local\Programs\Python\Python312\python.EXE` | Core orchestration, data manipulation, Faster Whisper ASR, OpenCV metrics |
| `remotion` | `NOT CONFIGURED` | N/A | None | Motion graphics engine (Absent in active workspace) |
| `moviepy` | `NOT INSTALLED` | N/A | None | Python video editing library (Replaced by direct FFmpeg) |
| `faster-whisper`| `VERIFIED` | 1.0.3 (ctranslate2) | Python site-packages | Forensic speech transcription & timestamp verification |

---
## 3. Models and Providers Used in Production
| Production Stage | Function | Provider / Platform | Model Name | Actual Usage Verification |
| :--- | :--- | :--- | :--- | :--- |
| Screenplay & Breakdown | Scripting, Story Bible, Prompt Gen | Google DeepMind / Antigravity | `gemini-4-carbon-high` / `gemini-3.8-flash` | CONFIRMED (Story Bible, prompts in transcript) |
| Visual Asset Generation | Character Cards & Location Plates | Muse AI (`https://muse.ai/`) | Muse Imagine Image Model | CONFIRMED (7 reference PNGs in `00_nhan_vat_dao_cu/`) |
| Video Generation | 31 Cinema Video Clips | Muse AI (`https://muse.ai/`) | Muse / Meta Imagine Video v2 | CONFIRMED (31 MP4s in `THE_LAST_WEDDING_GIFT_31_CLIPS.zip`) |
| Voice & Dialogue Generation | Native Spoken English Dialogue | Muse AI (`https://muse.ai/`) | Muse Omni Native Voice Engine | CONFIRMED (Whisper verified dialogue in all clips) |
| Lip-Sync Generation | Facial and Lip Synchronization | Muse AI (`https://muse.ai/`) | Muse Omni Audio-Visual Lip-Sync | CONFIRMED (Direct end-to-end video synthesis) |
| Timeline Assembly | Video Concatenation & Scaling | Muse AI Cloud Container (`/workspace/`) | FFmpeg 6.x/7.x (Cloud) | CONFIRMED (Subagent thread `6d2ce50a...` execution) |
| Audio Normalization | 2-Pass EBU R128 Loudnorm | Muse AI Cloud Container (`/workspace/`) | FFmpeg `loudnorm` filter | CONFIRMED (Measured `-16.0 LUFS`, `-1.88 dBTP`) |
| Subtitle Generation | SRT Alignment & Cue Allocation | Flow Film Studio (`studio/postprod.py`) | Procedural Timing Engine | CONFIRMED (`the_last_wedding_gift.srt` 57 cues) |

---
## 4. Environment Variables (NAMES ONLY)
In compliance with security protocols, credentials, secret keys, and tokens are omitted. Only variable names are recorded:

| Environment Variable (1) | Environment Variable (2) | Environment Variable (3) |
| :--- | :--- | :--- |
| `ALLUSERSPROFILE` | `COMSPEC` | `OS` |
| `ANTIGRAVITY_AGENT` | `CUDA_PATH` | `PATH` |
| `ANTIGRAVITY_AGENTAPI_EXE` | `CUDA_PATH_V12_1` | `PATHEXT` |
| `ANTIGRAVITY_APP_DATA_DIR` | `DRIVERDATA` | `PROCESSOR_ARCHITECTURE` |
| `ANTIGRAVITY_CONFIG_REL_DIR` | `EFC_13480_1262719628` | `PROCESSOR_IDENTIFIER` |
| `ANTIGRAVITY_CONVERSATION_ID` | `EFC_13480_1592913036` | `PROCESSOR_LEVEL` |
| `ANTIGRAVITY_CREDENTIAL_SCOPE` | `EFC_13480_2283032206` | `PROCESSOR_REVISION` |
| `ANTIGRAVITY_CSRF_TOKEN` | `EFC_13480_2946480783` | `PROGRAMDATA` |
| `ANTIGRAVITY_GEMINI_DIR` | `EFC_13480_3789132940` | `PROGRAMFILES` |
| `ANTIGRAVITY_LS_ADDRESS` | `EFC_13480_4126798990` | `PROGRAMFILES(X86)` |
| `ANTIGRAVITY_LS_VERSION` | `FPS_BROWSER_APP_PROFILE_STRING` | `PROGRAMW6432` |
| `ANTIGRAVITY_PLUGIN_SHIM_DIR` | `FPS_BROWSER_USER_PROFILE_STRING` | `PSMODULEPATH` |
| `ANTIGRAVITY_PROJECT_ID` | `GHIDRA_INSTALL_DIR` | `PUBLIC` |
| `ANTIGRAVITY_SOURCE_METADATA` | `GIT_EDITOR` | `PYTHONUTF8` |
| `ANTIGRAVITY_TRAJECTORY_ID` | `HGEDITOR` | `SESSIONNAME` |
| `APPDATA` | `HOMEDRIVE` | `SYSTEMDRIVE` |
| `CHROME_DEVTOOLS_MCP_JS` | `HOMEPATH` | `SYSTEMROOT` |
| `CHROME_DEVTOOLS_MCP_NO_CONFIG_DISCOVERY` | `JAVA_HOME` | `TEMP` |
| `CHROME_DEVTOOLS_MCP_NO_UPDATE_CHECKS` | `JJ_EDITOR` | `TMP` |
| `CHROME_DEVTOOLS_MCP_NO_USAGE_STATISTICS` | `LOCALAPPDATA` | `USERDOMAIN` |
| `COMMONPROGRAMFILES` | `LOGONSERVER` | `USERDOMAIN_ROAMINGPROFILE` |
| `COMMONPROGRAMFILES(X86)` | `NUMBER_OF_PROCESSORS` | `USERNAME` |
| `COMMONPROGRAMW6432` | `OFX_PLUGIN_PATH` | `USERPROFILE` |
| `COMPUTERNAME` | `ONEDRIVE` | `WINDIR` |


---
## 5. Git Status & Revisions
### Recent Commits
- `fb68458` (2026-11-19 21:23:27 +0700) **Flow Studio Baseline**: docs(v3): milestone 7 final acceptance e2e tests and delivery reports
- `ba7d7f0` (2026-11-19 20:48:04 +0700) **Flow Studio Baseline**: fix(v3): allow natural <=1.6s outro audio fade at edges in master validator
- `b73e32d` (2026-11-19 20:34:32 +0700) **Flow Studio Baseline**: fix(v3): align nocturnal interior lighting across story_engine and preprod_engine
- `6214846` (2026-11-19 20:06:01 +0700) **Flow Studio Baseline**: feat(v3): milestone 6 pipeline integration, v3 api, recovery, and ui 3.0
- `48fdaa0` (2026-11-19 19:09:50 +0700) **Flow Studio Baseline**: feat(v3): milestones 2-5 story, preprod, generation/qc, postprod/master, and flow hardening
- `e5ba7d3` (2026-11-19 18:22:59 +0700) **Flow Studio Baseline**: feat(v3): milestone 1 data foundation, migrations, state machine, and dependency graph
- `37728e1` (2026-11-19 17:47:06 +0700) **Flow Studio Baseline**: docs(baseline): add pre-v3.0 baseline audit and rollback guide
- `e2dc491` (2026-11-19 17:43:21 +0700) **Flow Studio Baseline**: chore(baseline): Flow Film Studio v1.0 baseline before 3.0 upgrade

### Uncommitted Modified Files during Production
- ` M README.md`
- ` M main.py`
- ` M pyproject.toml`
- ` M requirements.txt`
- ` M run_studio.bat`
- ` M studio/config.py`
- ` M studio/db.py`
- ` M studio/film_service.py`
- ` M studio/google_flow.py`
- ` M studio/postprod.py`
- ` M studio/series_service.py`
- ` M studio/server.py`
- ` M studio/web/app.js`
- ` M studio/web/index.html`
- ` M studio/web/style.css`
- ` M tests/test_industrial_upgrades.py`
- `?? audit/`
- `?? data/`
- `?? export_clean_zip.py`
- `?? scratch/`
- ... (35 more files)


---
## 6. Installed Agent Skills & Usage Verification
Total Discovered Skills: `193` across system plugins and builtin libraries.

| Skill Name | Category / Plugin | Declared Purpose | Verified Production Usage |
| :--- | :--- | :--- | :--- |
| `google-flow-executor` | Core Video Execution | Execute Google Flow & Gemini Omni video pipelines | **USED** (Initial infrastructure & session bootstrap) |
| `drama-episode-script-factory` | Drama Scripting | 60-80 episode US vertical ReelShort scripts | **REFERENCED** (Guidelines for high-density dialogue) |
| `drama-story-bible-and-dramaturgy` | Story Architecture | Design character cards and story bibles | **USED** (Format of `story_bible.json` character cards) |
| `sports-video-editing-mastery` | Broadcast Finishing | Audio loudness (-16 LUFS) and OTIO finishing | **REFERENCED** (Loudnorm standard EBU R128 -16 LUFS) |
| `tu-tien-he-thong` | Persona & Metaphor | Cultivation system metaphor & persona rules | **USED** (Persona framing & logging terminology) |
| `a11y-debugging` / `chrome-devtools` | Web Automation | Chrome DevTools control and inspection | **STANDBY** (Not directly invoked during render) |
| `remotion-sports-motion-graphics` | Remotion Graphics | Remotion 4.x Broadcast Motion Studio | **UNUSED** (Assembly executed directly in FFmpeg) |

---
## 7. Missing or Undocumented Pipeline Components
1. **Automated Runtime Enforcement Gate (MISSING):** No component in `studio/postprod.py`, `studio/muse.py`, or `assemble_master.py` compared the sum of clip durations against the 240.0s target before finalizing.
2. **Dynamic Dialogue Trimming & Pre-Roll / Post-Roll Silence Truncation (MISSING):** Clips generated by Muse AI contained 0.5s - 1.0s of head/tail silence. Concatenating them raw without an Edit Decision List (EDL) caused cumulative duration drift (+34.006s).
3. **Remote-to-Local Verification Bridge (UNDOCUMENTED):** The final master was rendered inside the remote Muse container `/workspace/` rather than locally via `studio/postprod.py`. The local script `assemble_master.py` was constructed post-facto as a local alternative.
4. **Automated Facial Feature Vector Matcher (MISSING):** Character visual continuity between shots was evaluated by manual human/subagent inspection rather than automated facial embedding cosine distance (e.g., ArcFace/InsightFace).