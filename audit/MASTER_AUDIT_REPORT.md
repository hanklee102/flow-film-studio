# FORENSIC MASTER AUDIT REPORT: AI VIDEO PRODUCTION PIPELINE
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

| Shot | Master TC | Planned | Actual | Delta | Speaker | Words (Exp/Spk) | Recall | Bright | Sharp | Notes / Defects |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| #01 | `00:00.0-00:08.0` | 8.0s | 8.0s | +0.0s | Vanessa | 22/22 | 0.81 | 86.4 | 36.9 | Bridal suite mirror plate |
| #02 | `00:08.0-00:16.0` | 8.0s | 8.0s | +0.0s | Daniel, Vane | 31/32 | 0.93 | 78.3 | 19.1 | Nominal |
| #03 | `00:16.0-00:26.0` | 8.0s | 10.0s | +2.0s | Daniel, Vane | 29/29 | 0.96 | 88.5 | 42.7 | +2s Quantization |
| #04 | `00:26.0-00:32.0` | 8.0s | 6.0s | -2.0s | Daniel, Vane | 14/14 | 1.00 | 76.6 | 47.1 | Nominal |
| #05 | `00:32.0-00:38.0` | 8.0s | 6.0s | -2.0s | Ethan | 14/10 | 0.54 | 82.2 | 19.1 | Dropped 'And don't tell anyone' |
| #06 | `00:38.0-00:48.0` | 8.0s | 10.0s | +2.0s | Vanessa, Eth | 17/17 | 1.00 | 60.1 | 78.9 | +2s Quantization, Altar arrival / Chapel plate |
| #07 | `00:48.0-00:56.0` | 8.0s | 8.0s | +0.0s | Vanessa, Eth | 17/17 | 0.88 | 76.7 | 55.9 | Nominal |
| #08 | `00:56.0-01:06.0` | 8.0s | 10.0s | +2.0s | Sarah | 18/18 | 0.89 | 90.2 | 94.7 | +2s Quantization |
| #09 | `01:06.0-01:14.0` | 8.0s | 8.0s | +0.0s | Vanessa, Eth | 25/26 | 0.96 | 74.4 | 48.9 | Nominal |
| #10 | `01:14.0-01:24.0` | 8.0s | 10.0s | +2.0s | Vanessa, Dan | 30/30 | 0.86 | 66.0 | 42.1 | +2s Quantization |
| #11 | `01:24.0-01:32.0` | 8.0s | 8.0s | +0.0s | Ethan, Danie | 22/22 | 0.95 | 71.5 | 59.3 | Nominal |
| #12 | `01:32.0-01:42.0` | 8.0s | 10.0s | +2.0s | Vanessa, Eth | 33/33 | 0.91 | 60.7 | 20.4 | +2s Quantization |
| #13 | `01:42.0-01:50.0` | 8.0s | 8.0s | +0.0s | Sarah | 23/23 | 0.96 | 86.5 | 59.2 | Nominal |
| #14 | `01:50.0-02:00.0` | 8.0s | 10.0s | +2.0s | Vanessa, Eth | 25/25 | 1.00 | 72.4 | 64.0 | +2s Quantization |
| #15 | `02:00.0-02:08.0` | 8.0s | 8.0s | +0.0s | Vanessa, Eth | 23/23 | 0.91 | 71.8 | 56.1 | Nominal |
| #16 | `02:08.0-02:18.0` | 8.0s | 10.0s | +2.0s | Vanessa, Eth | 27/27 | 1.00 | 53.4 | 18.8 | +2s Quantization |
| #17 | `02:18.0-02:26.0` | 8.0s | 8.0s | +0.0s | Daniel, Etha | 22/22 | 0.79 | 74.0 | 46.9 | Nominal |
| #18 | `02:26.0-02:34.0` | 8.0s | 8.0s | +0.0s | Daniel, Sara | 22/19 | 0.84 | 88.7 | 111.9 | Nominal |
| #19 | `02:34.0-02:42.0` | 8.0s | 8.0s | +0.0s | Daniel, Vane | 14/14 | 0.86 | 81.0 | 55.6 | Nominal |
| #20 | `02:42.0-02:52.0` | 8.0s | 10.0s | +2.0s | Vanessa, Dan | 28/28 | 0.96 | 82.3 | 49.5 | +2s Quantization |
| #21 | `02:52.0-03:02.0` | 8.0s | 10.0s | +2.0s | Vanessa, Eth | 18/18 | 0.94 | 71.2 | 57.2 | +2s Quantization |
| #22 | `03:02.0-03:12.0` | 8.0s | 10.0s | +2.0s | Vanessa | 28/28 | 0.96 | 75.4 | 34.4 | +2s Quantization |
| #23 | `03:12.0-03:20.0` | 8.0s | 8.0s | +0.0s | Ethan | 31/32 | 0.81 | 84.1 | 43.5 | Nominal |
| #24 | `03:20.0-03:28.0` | 8.0s | 8.0s | +0.0s | Vanessa, Eth | 25/25 | 0.86 | 68.9 | 32.8 | Nominal |
| #25 | `03:28.0-03:36.0` | 8.0s | 8.0s | +0.0s | Vanessa, Eth | 40/30 | 0.82 | 75.2 | 23.9 | Speech Truncated (-10w) |
| #26 | `03:36.0-03:46.0` | 8.0s | 10.0s | +2.0s | Ethan, Vanes | 20/21 | 0.89 | 83.2 | 62.7 | +2s Quantization |
| #27 | `03:46.0-03:56.0` | 8.0s | 10.0s | +2.0s | Ethan | 30/30 | 1.00 | 104.5 | 80.0 | +2s Quantization, Grandmother necklace reveal |
| #28 | `03:56.0-04:06.0` | 8.0s | 10.0s | +2.0s | Ethan, Marga | 32/32 | 0.96 | 69.6 | 58.5 | +2s Quantization |
| #29 | `04:06.0-04:16.0` | 8.0s | 10.0s | +2.0s | Ethan, Ethan | 28/28 | 0.92 | 81.1 | 25.0 | +2s Quantization |
| #30 | `04:16.0-04:26.0` | 8.0s | 10.0s | +2.0s | Ethan, Marga | 34/34 | 0.97 | 87.7 | 68.0 | +2s Quantization |
| #31 | `04:26.0-04:34.0` | 8.0s | 8.0s | +0.0s | Ethan | 18/18 | 1.00 | 103.6 | 167.2 | Closing dance / 1.5s fade |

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
