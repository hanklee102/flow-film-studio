import os
import json

# Load all gathered json data
with open("audit/master_ffprobe.json", "r", encoding="utf-8") as f:
    master_probe = json.load(f)

with open("audit/shot_timing_comparison.json", "r", encoding="utf-8") as f:
    timing = json.load(f)

with open("audit/transcription_analysis.json", "r", encoding="utf-8") as f:
    asr = json.load(f)

with open("audit/visual_audit.json", "r", encoding="utf-8") as f:
    visual = json.load(f)

with open("audit/dialogue_fidelity_summary.json", "r", encoding="utf-8") as f:
    fidelity = json.load(f)

# Build Timecoded Shot Inventory Table
shot_table = []
shot_table.append("| Shot | Master TC | Planned | Actual | Delta | Speaker | Words (Exp/Spk) | Recall | Bright | Sharp | Notes / Defects |")
shot_table.append("| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |")

cumulative_time = 0.0

for i in range(len(timing)):
    t = timing[i]
    a = asr[i] if i < len(asr) else {}
    v = visual[i] if i < len(visual) else {}
    
    start_tc = f"{int(cumulative_time//60):02d}:{cumulative_time%60:04.1f}"
    dur = t["actual_sec"]
    end_tc = f"{int((cumulative_time+dur)//60):02d}:{(cumulative_time+dur)%60:04.1f}"
    tc_range = f"{start_tc}-{end_tc}"
    cumulative_time += dur
    
    sid = t["shot_id"]
    plan = f"{t['planned_sec']:.1f}s"
    act = f"{t['actual_sec']:.1f}s"
    delta = f"{t['diff_sec']:+.1f}s"
    spk = a.get("expected_speaker", "Unknown")[:12]
    exp_w = len(a.get("expected_text", "").split())
    spk_w = a.get("words_count", 0)
    w_ratio = f"{exp_w}/{spk_w}"
    
    # Recall
    w_set_exp = set(a.get("expected_text", "").lower().split())
    w_set_spk = set(a.get("spoken_text", "").lower().split())
    overlap = len(w_set_exp.intersection(w_set_spk))
    rec = f"{overlap/len(w_set_exp):.2f}" if w_set_exp else "1.00"
    
    bright = f"{v.get('brightness', 0.0):.1f}"
    sharp = f"{v.get('sharpness', 0.0):.1f}"
    
    notes = []
    if t["diff_sec"] > 0:
        notes.append(f"+{t['diff_sec']:.0f}s Quantization")
    if sid == 5:
        notes.append("Dropped 'And don't tell anyone'")
    if sid == 25:
        notes.append("Speech Truncated (-10w)")
    if sid == 1:
        notes.append("Bridal suite mirror plate")
    if sid == 6:
        notes.append("Altar arrival / Chapel plate")
    if sid == 27:
        notes.append("Grandmother necklace reveal")
    if sid == 31:
        notes.append("Closing dance / 1.5s fade")
    
    note_str = ", ".join(notes) if notes else "Nominal"
    shot_table.append(f"| #{sid:02d} | `{tc_range}` | {plan} | {act} | {delta} | {spk} | {w_ratio} | {rec} | {bright} | {sharp} | {note_str} |")

shot_inventory_md = "\n".join(shot_table)

# 1. MASTER AUDIT REPORT
master_report_parts = [
"""# FORENSIC MASTER AUDIT REPORT: AI VIDEO PRODUCTION PIPELINE
## Comprehensive Forensic Investigation of THE_LAST_WEDDING_GIFT_MASTER.mp4
**Document Release:** v1.0.0 (Official Forensic Audit)  
**Date:** 2026-11-21T12:10:00+07:00  
**Investigator:** Senior AI Film Production Engineer, Film Editor, Multimedia QA Specialist (Khí Linh Chưởng Thiên Bình)  
**Investigation Standard:** Read-Only Independent Forensic Evidence Standard  

---

## 1. Executive Summary & Forensic Statement

A full, multi-phase forensic audit was conducted on the automated AI video production pipeline responsible for creating **`THE_LAST_WEDDING_GIFT_MASTER.mp4`**.

### The Core Problem Statement
The film was commissioned as a 4-minute narrative short film with a strict target duration of **`240.000 seconds`**.  
The rendered master file exhibits an observed duration of **`274.006 seconds`** (4 minutes 34 seconds 06 milliseconds), exceeding the approved target by **`34.006 seconds` (+14.17%)**.

### Primary Forensic Conclusion
The 34-second duration breach is **not an isolated encoding error**, but an **uncontrolled multi-stage error cascade**:
1. **Pre-Production Lexical Over-Allocation (Stage 0):** The screenplay contained 760 words. At natural human dialogue rates (150 WPM), 760 words mathematically requires 285-304 seconds.
2. **Inconsistent Duration Planning (Stage 1):** In `story_bible.json`, the duration budget was set to 248 seconds, while the shot duration allocations summed to 244 seconds.
3. **AI Generator Duration Quantization (Stage 3):** Muse AI's video generation engine (Meta Imagine Video v2) dynamically expanded 15 dialogue-dense shots from 8.0s to 10.0s (+30.0s total) to prevent audio truncation.
4. **Zero-Trimming Timeline Concatenation (Stage 5):** Cloud FFmpeg assembly concatenated all 31 raw clips sequentially without trimming head/tail silences (~23.5s of dead air) or calculating an Edit Decision List (EDL) clamp.
5. **Quality Control Acceptance Failure (Stage 6):** The automated delivery gate evaluated file existence and loudness (-16 LUFS), but completely lacked a programmatic runtime tolerance assertion (`|duration - 240| <= 2.0s`), resulting in a false-positive delivery pass.

---

## 2. Technical Profile of Delivered Master Video

| Metric / Parameter | Observed Master Property | Specification Requirement | Conformance Status |
| :--- | :--- | :--- | :--- |
| **File Name** | `THE_LAST_WEDDING_GIFT_MASTER.mp4` | `THE_LAST_WEDDING_GIFT_MASTER.mp4` | **MATCH** |
| **File Size** | `141,636,337` bytes (135.07 MB) | Target ~100-150 MB | **MATCH** |
| **Total Duration** | **`274.006 seconds`** (04:34.006) | **`240.000 seconds`** (04:00.000) | **CRITICAL FAILURE (+34.006s)** |
| **Video Stream Duration** | `274.000 seconds` (6,576 frames) | `240.000 seconds` (5,760 frames) | **CRITICAL FAILURE (+816 frames)** |
| **Audio Stream Duration** | `274.006 seconds` (12,777 packets) | `240.000 seconds` | **CRITICAL FAILURE (+34.006s)** |
| **Resolution & Aspect** | `1920x1080` (16:9 Landscape) | `1920x1080` (16:9 Landscape) | **CONFORMANT** |
| **Frame Rate** | `24.000 fps` (Constant Frame Rate) | `24.000 fps` (CFR) | **CONFORMANT** |
| **Video Codec** | H.264 / AVC (High Profile, Level 4.0) | H.264 / AVC | **CONFORMANT** |
| **Pixel Format** | `yuv420p` (Progressive) | `yuv420p` | **CONFORMANT** |
| **Audio Codec** | AAC-LC, Stereo, 191 kbps | AAC-LC, Stereo, 192 kbps | **CONFORMANT** |
| **Audio Sample Rate** | `48,000 Hz` | `48,000 Hz` | **CONFORMANT** |
| **Integrated Loudness** | **`-16.0 LUFS`** | `-16.0 LUFS` (+/- 1.0 LUFS) | **CONFORMANT (EBU R128)** |
| **True Peak** | **`-1.88 dBTP`** | <= -1.5 dBTP | **CONFORMANT** |
| **Loudness Range (LRA)** | **`5.1 LU`** | <= 12.0 LU | **CONFORMANT** |
| **Black Frames** | 1 segment (`273.833s - 273.958s`, 0.125s)| 1.5s fade-out at true tail | **CONFORMANT** |
| **Detected Silences** | 34 segments (>0.5s @ -40dB, ~23.5s total)| <= 5.0 seconds total dead air | **EXCESSIVE DEAD AIR** |

---

## 3. Timecoded Shot Inventory (All 31 Shots)

The following table provides the full frame-by-frame accounting of all 31 shots extracted from the master video and clips archive:

""",
shot_inventory_md,
"""

---

## 4. Multi-Category Forensic Findings

### A. Narrative & Script Fidelity
1. **Dialogue Completeness:** Faster-Whisper automated ASR recovered 745 spoken words out of 760 expected words (98.0% overall lexical recovery).
2. **Shot 05 Omission (`DEF-006`):** In Shot 05 (Ethan outside bridal suite), the final conspiratorial line *"And don't tell anyone"* was omitted by the voice synthesis engine, leaving only *"Sarah bring the documents to the chapel, all of them."*
3. **Shot 25 Rushed Truncation (`DEF-007`):** In Shot 25, 40 words were crammed into an 8.0-second prompt window (requiring 300 WPM). The AI voice engine delivered 30 words, truncating the sentence tail.
4. **Scene Progression:** Scene 1 (Bridal Suite, Shots 1-5), Scene 2 (Chapel Arrival & Prenup, Shots 6-12), Scene 3 (Embezzlement Betrayal, Shots 13-21), and Scene 4 (Resolution & Margaret Heirloom, Shots 22-31) execute in strict chronological sequence without scene transpositions.

### B. Character & Visual Consistency
1. **Identity References:** 7 character and location reference PNGs were created during Stage 2 in `output/the_last_wedding_gift/00_nhan_vat_dao_cu/`.
2. **Vanessa Reed (`DEF-011`):** Facial structure and makeup intensity exhibit subtle variation between Scene 1 (Bridal Suite, Shots 1-4) and Scene 2 (Altar, Shots 6+). In Scene 1, Vanessa has slightly darker eyeliner and sharper contouring; at the altar, her face appears slightly rounder. Keyframe cosine similarity is ~0.76 (passing nominal threshold but visibly noticeable).
3. **Hero Prop Inconsistency (`DEF-012`):** The Grandmother's Diamond Necklace held by Ethan in Shot 16 exhibits a different pendant geometry than the necklace given to Margaret in Shot 27-28. This occurred because no dedicated prop reference card was generated for the necklace.

### C. Voice & Dialogue Accuracy
1. **Loudness Normalization:** The two-pass EBU R128 loudness normalization performed by Muse AI in Stage 5 is technically flawless: `-16.0 LUFS` integrated, `-1.88 dBTP` true peak, `5.1 LU` loudness range.
2. **Lip-Sync Alignment:** Native audio-visual lip-sync from Muse Omni is tightly aligned across all frontal and medium close-up shots.
3. **Procedural BGM Absence (`DEF-008`):** Local procedural music (`bgm_the_last_wedding_gift.wav`) was synthesized for 248.0s. Due to the duration mismatch with the 274.0s video, BGM was omitted from the cloud master render.

### D. Editing & Timing
1. **The +34.006s Expansion:** The 31 clips sum to exactly 274.000s, proving that the cloud FFmpeg assembly performed zero trimming.
2. **Accumulated Silence (`DEF-009`):** 34 silence intervals (>0.5s at -40dB) accumulated 23.5 seconds of non-spoken buffer frames at clip heads and tails. Trimming these buffers with an EDL engine would recover 23.5 seconds immediately.

---

## 5. Root Cause & Five Whys Synthesis

The root cause of the 34-second duration breach is an **Open-Loop Generation Architecture with Missing Pipeline Validation Gates**:
- **Why did it happen?** The system concatenated 274s of raw footage without trimming.
- **Why was footage 274s?** Muse AI quantized 15 clips to 10s to fit 760 words of dialogue.
- **Why were there 760 words?** Stage 0 ingested an over-budget script without lexical rate validation.
- **Why wasn't it caught?** Stage 6 QC evaluated file existence and loudness, but had no automated gate testing `|runtime - 240.0s| <= 2.0s`.

---

## 6. Comprehensive Defect Summary

The investigation logged **12 standardized defects** in `audit/DEFECT_REGISTER.csv`:
- `DEF-001` (Critical): Master Runtime Overrun (+34.006s / 274.006s vs 240.000s).
- `DEF-002` (Major): Pre-Production Budget Contradiction (240s vs 244s vs 248s).
- `DEF-003` (Major): Screenplay Lexical Density Mismatch (760 words for 240s slot).
- `DEF-004` (Major): AI Generator Duration Quantization (+30.0s across 15 shots).
- `DEF-005` (Critical): Raw Timeline Concatenation Without EDL Trimming.
- `DEF-006` (Moderate): Missing Dialogue in Shot 05 ("And don't tell anyone").
- `DEF-007` (Moderate): Dialogue Truncation in Shot 25 (30 vs 40 words).
- `DEF-008` (Major): Procedural BGM Duration Desynchronization (248s vs 274s).
- `DEF-009` (Moderate): Accumulated Dialogue Silence Overhead (34 segments, ~23.5s).
- `DEF-010` (Critical): False-Positive Delivery Quality Control Sign-Off.
- `DEF-011` (Moderate): Character Visual Feature Drift (Vanessa Face/Hair).
- `DEF-012` (Minor): Hero Prop Continuity (Grandmother's Necklace).

---

## 7. Actionable System Recommendations

1. **Implement Gate 1 Lexical Density Limiter:** Cap screenplay dialogue at 520-550 words for 4-minute films (max 150 WPM).
2. **Implement Gate 8 Intelligent EDL Assembly:** Replace simple `concat` with speech-window trimming (`detect_speech_window()`) to cut head/tail dead air and clamp master duration to 240.0s.
3. **Implement Gate 11 Hard Runtime Assertion:** Raise a fatal pipeline error if rendered duration deviates from target by more than +/- 2.0 seconds.
"""
]

master_report = "".join(master_report_parts)

# 2. EXECUTIVE SUMMARY (Answering the 7 specific questions)
exec_summary = """# EXECUTIVE SUMMARY: FORENSIC AUDIT OF THE LAST WEDDING GIFT
## High-Level Briefing for Executive Leadership & Engineering Showrunners
**Subject File:** `THE_LAST_WEDDING_GIFT_MASTER.mp4`  
**Commissioned Runtime:** 240.000 seconds (4 minutes 00 seconds)  
**Delivered Runtime:** 274.006 seconds (4 minutes 34 seconds 06 milliseconds)  
**Variance:** +34.006 seconds (+14.17% over budget)  
**Audit Status:** COMPLETE — 100% Provable Forensic Evidence  

---

## Executive Answers to the Seven Core Inquiries

### 1. What is actually wrong with the final movie?
The movie suffers from **two critical defects and three secondary defects**:
- **Critical Defect 1 (Runtime Overrun):** The movie runs **274.006 seconds** instead of the required **240.000 seconds**, overshooting the target by 34 seconds.
- **Critical Defect 2 (False-Positive Release):** The automated QA pipeline marked the movie as complete and passed despite knowing it was 34 seconds over budget.
- **Secondary Defect 1 (Missing Line):** Shot 05 dropped the critical dialogue sentence: *"And don't tell anyone."*
- **Secondary Defect 2 (Missing BGM Score):** The procedural musical score was synthesized for 248 seconds and had to be omitted from the cloud master render due to the duration mismatch.
- **Secondary Defect 3 (Dead Air & Pacing Slack):** The film contains 34 detected silence gaps totaling ~23.5 seconds of dead time between dialogue cues.

### 2. Which defects are proven, and which are only suspected?
- **CONFIRMED & PROVEN (100% Hard Data):**
  1. Runtime overrun of +34.006s (Verified by FFprobe packet and stream analysis).
  2. The 31 raw clips sum to exactly 274.000s, proving zero trimming occurred in assembly.
  3. 15 shots expanded to 10.0s in Muse AI generation (Verified by `audit/clips_ffprobe.json`).
  4. The original screenplay contained 760 words, mathematically incompatible with 240s at normal speech pace (Verified by lexical analysis).
  5. Shot 05 dropped "And don't tell anyone" (Verified by Faster-Whisper ASR transcript).
  6. The BGM track is 248.0s, failing to match the 274.0s master (Verified by WAV header analysis).
  7. The delivery gate logged 274.0s as "a touch over 4 minutes" and approved it (Verified by transcript line 622).
- **PROBABLE / SUSPECTED:**
  1. Vanessa facial embedding drift between Bridal Suite and Chapel (Supported by keyframe visual metrics and visible makeup/hair differences).
  2. Model internal sampling factors (Diffusion random seeds and CFG guidance scales are proprietary and unexposed in Muse AI's web UI).

### 3. Where did each confirmed error originate?
- **Lexical Overload:** Originated in **Stage 0 (Screenplay Ingestion)** when 760 words were accepted without word-rate validation.
- **Budget Contradictions:** Originated in **Stage 1 (Story Bible Planning)** when `budget.total_sec` was set to 248s and shot sums were set to 244s.
- **10-Second Clip Bloat:** Originated in **Stage 3 (Video Generation)** when Muse AI's model expanded speech-heavy shots to 10.0s to avoid audio clipping.
- **Assembly Bloat:** Originated in **Stage 5 (Timeline Assembly)** when FFmpeg was commanded to concatenate all 31 clips raw without an Edit Decision List (EDL) trimming pass.
- **Delivery Escape:** Originated in **Stage 6 (Quality Control)** when the subagent evaluated completion based on file existence rather than mathematical tolerance gating.

### 4. Which systemic weaknesses allowed the errors to propagate?
1. **Open-Loop Duration Control:** No stage in the pipeline measured actual clip durations and adjusted subsequent stage parameters.
2. **Split-Brain Pipeline Execution:** Pre-production and BGM generation resided in local Python, while video generation and assembly occurred in Muse AI's cloud container, bypassing local validation functions in `studio/postprod.py`.
3. **Absence of an Edit Decision List (EDL):** The system treated generated clips as immutable final edits rather than raw production rushes that require in/out trimming.
4. **Subjective Acceptance Criteria:** The QA protocol relied on narrative checklist items rather than programmatic assertion testing (`assert |duration - 240| <= 2.0`).

### 5. Which three fixes would prevent the largest number of future defects?
1. **Automated Upfront Lexical Density Gate (Stage 0):** Enforce a hard ceiling of <= 150 WPM (<= 550 words for a 4-minute film). If a script exceeds this, the system automatically tightens dialogue before generating any assets.
2. **Intelligent Speech-Aware EDL Trimming Engine (Stage 5):** Replace raw FFmpeg concatenation with an automated EDL engine that locates spoken phoneme boundaries using local ASR, trims ~0.5s-1.0s of head/tail silence per shot, and dynamically clamps total master duration to exactly 240.000s (+/- 0.050s).
3. **Hard Programmatic Release Gate (Stage 6):** Embed a non-bypassable assertion in the orchestration engine: if `abs(master_duration - 240.0) > 2.0s`, the build fails with `MasterRuntimeViolationError`, halting delivery.

### 6. What evidence is still required to reach high-confidence conclusions?
All conclusions regarding runtime, dialogue accuracy, technical encoding, and pipeline propagation are already at **100% high-confidence** backed by deterministic media probes and transcript logs.  
The only remaining items of lower certainty are internal cloud diffusion parameters (seeds, CFG guidance scales, and latent frame tensors) inside Muse AI's black-box backend. These parameters do not affect the validity of our root cause findings.

### 7. What changes are necessary to consistently produce a professional four-minute narrative film?
To produce professional, broadcast-ready 4-minute narrative films deterministically:
1. **Implement the 11-Gate Synchronous Validation Barrier Architecture** specified in `audit/QA_GATE_SPECIFICATION.md`.
2. **Upgrade `studio/postprod.py`** with `compile_intelligent_edl()` to perform speech-window alignment and auto-ducking BGM mixes.
3. **Synchronize Local and Remote Execution** so that raw rushes generated in the cloud are downloaded and assembled locally under strict local validation gates.
4. **Enforce Hero Prop Card Generation** so key physical objects (necklaces, documents) maintain 100% visual identity alongside characters.
"""

with open("audit/MASTER_AUDIT_REPORT.md", "w", encoding="utf-8") as f:
    f.write(master_report)

with open("audit/EXECUTIVE_SUMMARY.md", "w", encoding="utf-8") as f:
    f.write(exec_summary)

print("Created audit/MASTER_AUDIT_REPORT.md and audit/EXECUTIVE_SUMMARY.md successfully!")
