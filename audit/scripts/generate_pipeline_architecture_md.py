import os

content = """# PIPELINE ARCHITECTURE SPECIFICATION
## System Architecture: Flow Film Studio x Muse AI Hybrid Production Engine
**Document Version:** 1.0.0 (Forensic Audit Release)  
**Date:** 2026-11-21  
**Classification:** Internal Forensic Engineering Report  

---

## 1. Executive Architecture Overview

The production pipeline for **THE LAST WEDDING GIFT** is a hybrid multi-tier system combining:
1. **Local Orchestration & Intelligence Layer:** Google Antigravity Agent framework running Gemini models (`gemini-4-carbon-high`, `gemini-3.8-flash-high`) on Windows 11 host.
2. **Local Studio Engine (`flow_film_studio`):** Python/FastAPI backend (`studio/server.py`), post-production audio/video processing library (`studio/postprod.py`), and asset storage (`output/the_last_wedding_gift/`).
3. **Browser Automation Middleware:** Playwright-based browser subagent (`browser` subagent type) communicating via DevTools Protocol to an interactive Chrome instance.
4. **Remote Cloud AI Generation & Compute Infrastructure:** Muse AI (`https://muse.ai/`), hosting Meta Imagine Video models and a containerized Linux cloud workspace (`~/workspace/` / `/workspace/`) with FFmpeg and Python tooling.

```mermaid
flowchart TD
    subgraph Local_Agent_Host ["Local Agent Host (Antigravity & Flow Film Studio)"]
        User["User Screenplay Request (240s Target)"] --> ParentAgent["Parent Coordinator Agent (Gemini)"]
        ParentAgent --> StoryBible["story_bible.json (Stage 1)"]
        ParentAgent --> Stage2Assets["Reference Sheets (00_nhan_vat_dao_cu/)"]
        ParentAgent --> SubtitlesBGM["the_last_wedding_gift.srt & bgm.wav (Stage 4)"]
        ParentAgent --> LocalAssembler["studio/postprod.py & assemble_master.py (Fallback)"]
    end

    subgraph Middleware ["Automation Middleware"]
        ParentAgent -- "invoke_subagent / send_message" --> BrowserSubagent["Browser Subagent (Playwright)"]
        BrowserSubagent -- "CDP / Web Actions" --> ChromeBrowser["Headless/Visible Chrome Instance"]
    end

    subgraph Remote_Cloud ["Remote Muse AI Infrastructure (muse.ai)"]
        ChromeBrowser -- "HTTPS / Web UI" --> MuseUI["Muse AI Web Portal"]
        MuseUI --> MuseImagine["Meta Imagine Video Model (Generates 31 Clips)"]
        MuseImagine --> CloudMediaStorage["/workspace/imagine_media/*.mp4"]
        CloudMediaStorage --> MuseCodeExecution["Muse Container /workspace/ (FFmpeg 6/7)"]
        MuseCodeExecution --> CloudMaster["/workspace/THE_LAST_WEDDING_GIFT_MASTER.mp4 (274.0s)"]
        MuseCodeExecution --> CloudZip["/workspace/THE_LAST_WEDDING_GIFT_31_CLIPS.zip"]
    end

    CloudMaster -. "Browser Download" .-> LocalDownloads["C:\\Users\\Admin\\Downloads\\"]
    CloudZip -. "Browser Download" .-> LocalDownloads
```

---

## 2. Multi-Stage Production Lifecycle

### Stage 0: Narrative Parsing & Dialogue Calibration
- **Input:** User English screenplay (~500–550 estimated words; actual word count 760 words, 4 minutes target).
- **Processing:** Scene division into 4 scenes:
  - Scene 1: The Secret (Bridal Suite / Hallway)
  - Scene 2: The Surprise (Wedding Chapel - Arrival & Prenup)
  - Scene 3: The Betrayal (Wedding Chapel - Embezzlement Reveal)
  - Scene 4: The Real Gift (Wedding Chapel - Climax, Margaret Heirloom & Celebration)
- **Defect Identified at Inception:** The script contained 760 spoken words. At a natural conversational pace of 150–160 WPM, 760 words mathematically requires 285–304 seconds. Achieving 240 seconds required an Aaron Sorkin-level 190 WPM pace or proactive 20% dialogue trimming during Stage 0. Neither occurred.

### Stage 1: Story Bible & Shot List Breakdown
- **Output File:** `output/the_last_wedding_gift/story_bible.json`
- **Component Breakdown:**
  - 5 Character Cards: Vanessa Reed, Ethan Carter, Daniel Brooks, Sarah Jenkins, Margaret Carter.
  - 2 Locations: Luxury Bridal Suite, Grand Wedding Chapel.
  - 3 Props: Heirloom Diamond Pendant Necklace, Prenuptial Agreement Folder, Black Smartphone.
  - 31 Shot Specifications (`shot_01` to `shot_31`).
- **Architecture Flaw:** In `story_bible.json`, `budget.total_sec` was configured as `248` (already violating the 240.0s target). Furthermore, the 31 shot duration sums (`shot_04` and `shot_05` at 6s, remaining 29 shots at 8s) equaled `244` seconds. This represents an unvalidated budgeting model with internal inconsistency.

### Stage 2: Character & Visual Asset Locking
- **Output Files:** 7 Reference Cards in `output/the_last_wedding_gift/00_nhan_vat_dao_cu/`
  - `char_vanessa.png` (398 KB, 1024x1024)
  - `char_ethan.png` (300 KB, 1024x1024)
  - `char_daniel.png` (336 KB, 1024x1024)
  - `char_sarah.png` (307 KB, 1024x1024)
  - `char_margaret.png` (392 KB, 1024x1024)
  - `loc_bridal_suite.png` (439 KB, 1024x1024)
  - `loc_wedding_chapel.png` (457 KB, 1024x1024)
- **Mechanism:** Generated on Muse AI via text prompts, captured via high-resolution viewport screenshots, and cropped via PIL. Attached to video generation prompts as visual condition inputs.

### Stage 3: Video Generation & Prompt Execution
- **Execution Mechanism:** Managed across 8 batch threads on `https://muse.ai/thread/new`.
- **Generation Parameters:**
  - Aspect Ratio: 16:9 Landscape Cinema
  - Native Audio: Spoken English dialogue with lip-sync
  - Video Engine: Meta Imagine Video v2 backend
- **Observed Duration Quantization:**
  - Prompts instructed: `Create an 8-second 16:9 landscape cinema video clip...`
  - Muse AI backend quantizes video duration based on dialogue cadence. For shots with high word counts (>25 words), Muse AI automatically extended video clip generation to **10.00 seconds** (15 shots). For shots with low word counts (<15 words), it generated **6.00 seconds** (2 shots) or **8.00 seconds** (14 shots).
  - Total Raw Duration: `(15 * 10s) + (14 * 8s) + (2 * 6s) = 274.000 seconds`.

### Stage 4: Subtitles & Background Music Generation
- **Subtitles:** `output/the_last_wedding_gift/03_thanh_pham/the_last_wedding_gift.srt` (57 dialogue cues, cumulative timestamps up to 04:31.500).
- **Procedural BGM:** `bgm_the_last_wedding_gift.wav` (43,747,244 bytes / 41.7 MB, 44.1kHz 16-bit stereo PCM, generated via `studio/postprod.py` Karplus-Strong pluck & FM Rhodes synthesis, duration 248.0s).

### Stage 5: Timeline Assembly & Loudness Normalization
- **Execution Location:** Remote Muse AI container (`/workspace/`).
- **Prompt:** `stage5_assemble_prompt.txt` dispatched to thread `6d2ce50a-bf1b-4512-9a6d-ec812f983046`.
- **Processing Commands:**
  1. Renamed/sorted 31 files from `/workspace/imagine_media/*.mp4` to `01_shot.mp4` ... `31_shot.mp4`.
  2. Built ZIP package: `/workspace/THE_LAST_WEDDING_GIFT_31_CLIPS.zip` (79,597,354 bytes).
  3. Video scaling & format normalization: `scale=1920:1080:force_original_aspect_ratio=increase,crop=1920:1080,fps=24,format=yuv420p`.
  4. Audio normalization: Two-pass EBU R128 (`loudnorm=I=-16:TP=-1.5:LRA=11`).
  5. Tail fade: 1.5-second fade-out on video and audio.
  6. Final output: `/workspace/THE_LAST_WEDDING_GIFT_MASTER.mp4` (141,636,337 bytes, 274.006s).

---

## 3. Data Flow & Communication Topology

```mermaid
sequenceDiagram
    autonumber
    actor User as User
    participant Parent as Antigravity Parent Agent
    participant Subagent as Browser Subagent (Playwright)
    participant MuseUI as Muse AI Web Interface
    participant MuseCore as Muse Imagine & Workspace Container
    participant LocalDisk as Local Workspace Disk

    User->>Parent: Request 4-Min Short Film (240s)
    Parent->>LocalDisk: Write story_bible.json (Budget: 248s)
    Parent->>Subagent: Generate Character Cards
    Subagent->>MuseUI: Prompt Imagine Model
    MuseUI->>Subagent: Rendered Images
    Subagent->>LocalDisk: Save 7 Reference Cards (00_nhan_vat_dao_cu/)
    
    loop 8 Generation Batches (31 Shots)
        Parent->>Subagent: Send Shot Prompts + Reference Cards
        Subagent->>MuseUI: Open thread/new, upload refs, send prompt
        MuseUI->>MuseCore: Synthesize Video + Speech (Imagine Video v2)
        MuseCore-->>MuseUI: Generated Clip (6s, 8s, or 10s)
        MuseUI-->>Subagent: Video Stream Ready
    end

    Parent->>LocalDisk: Generate BGM.wav & Subtitles.srt (Stage 4)
    Parent->>Subagent: Send stage5_assemble_prompt.txt
    Subagent->>MuseCore: Run FFmpeg Concatenation & Loudnorm in /workspace/
    MuseCore->>MuseCore: Two-pass Loudnorm (-16 LUFS), 1.5s Fade-out
    MuseCore-->>Subagent: Master MP4 Rendered (274.0s)
    Subagent->>LocalDisk: Download Master MP4 & Clips ZIP to Downloads
    Subagent->>Parent: Report COMPLETED (274.0s)
    Parent->>User: Delivery Notice
```

---

## 4. Architectural Vulnerabilities & Failure Points

1. **Open-Loop Duration Control (No Feedback Loop):**
   - The planning layer assumed 8-second clips.
   - The generation layer output 10-second clips whenever dialogue was dense.
   - The assembly layer performed raw concatenation (`concat` demuxer) without reading back actual clip durations or calculating trimming offsets.
   - There was zero feedback loop between generation and assembly.

2. **Split Brain Execution Environment:**
   - Pre-production, script analysis, and BGM generation resided in the local Python environment.
   - Video synthesis and master assembly occurred inside Muse AI's cloud container.
   - The sophisticated validation methods in `studio/postprod.py` (`validate_shot_qc_gate`, `validate_scene_order_and_coverage`, `_clamp_and_align_cues`) were **completely bypassed** because assembly was delegated to a natural-language FFmpeg prompt in Muse AI's container.

3. **Absence of Edit Decision List (EDL) Abstraction:**
   - Professional film pipelines decouple *source media duration* from *cut duration* using an EDL/OTIO timeline.
   - In this pipeline, `cut duration == raw generation duration`.
   - Every unnecessary second of AI video generation (silence before speech, idle head/tail frames) was hard-baked into the final master.

4. **Defective Acceptance Criteria in Subagent Contract:**
   - The browser subagent evaluated task success based on file existence and FFmpeg exit code `0`.
   - The target runtime `240.0s ± 2.0s` was never defined as a hard gating assertion in the subagent's completion condition.
   - Consequently, when Muse AI explicitly reported `Runtime: 274.0 seconds = 4 min 34 sec ... a touch over 4 minutes`, the subagent reported success rather than triggering an automated trimming pass.
"""

with open("audit/pipeline_architecture.md", "w", encoding="utf-8") as f:
    f.write(content)

print("Created audit/pipeline_architecture.md successfully!")
