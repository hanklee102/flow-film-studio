import os

content = """# ROOT CAUSE ANALYSIS REPORT (RCA)
## Forensic Investigation into Runtime Drift & Pipeline Defect Propagation
**Target Film:** `THE_LAST_WEDDING_GIFT_MASTER.mp4`  
**Expected Runtime:** `240.000 seconds` (4 minutes 00 seconds)  
**Observed Runtime:** `274.006 seconds` (4 minutes 34 seconds 06 milliseconds)  
**Discrepancy:** `+34.006 seconds` (+14.17% over specification)  
**Investigator:** Senior AI Film Production Engineer & Root Cause Analysis Investigator  

---

## 1. Executive Root Cause Summary

The master video runtime of **274.006 seconds** is not the result of a single isolated bug, but rather an **uncontrolled multi-stage error cascade** spanning from pre-production planning to post-production quality control.

The mathematical decomposition of the +34.006s discrepancy reveals four distinct additive components:
1. **Planning Budget Inconsistency (+4.000s to +8.000s):** In `story_bible.json`, `budget.total_sec` was hardcoded to `248s` (instead of 240s), and the shot durations were budgeted to sum to `244s`.
2. **AI Generator Duration Quantization (+30.000s):** Muse AI's video generation engine (Meta Imagine Video v2) dynamically expanded 15 dialogue-dense shots from 8.0s to 10.0s (+2.0s per shot = +30.0s) because the prompt text contained more dialogue than could be spoken within an 8-second window.
3. **Clip Generation Rounding Offsets (-4.000s):** Shots 04 and 05 were budgeted at 6.0s (saving -4.0s against an 8s baseline). Net raw clip duration = `244 + 30 = 274.000s`.
4. **Zero-Trimming Concat Passthrough (+0.000s reduction):** Stage 5 assembly used raw FFmpeg stream concatenation (`concat`) rather than an Edit Decision List (EDL) trimming head/tail silence.
5. **AAC Audio Packet Priming (+0.006s):** Standard AAC frame quantization (1024 samples per frame at 48kHz = 21.33ms per packet; 12,777 packets = 274.00533s).

```
   Target: 240.000s
+  Planning Error (Shot Sum 244s):             + 4.000s
+  AI Model Duration Quantization (15 x +2s):  +30.000s
+  Audio Packet Priming / Container Overhead:  + 0.006s
-------------------------------------------------------
=  Final Observed Master Runtime:              274.006s
```

---

## 2. Five Whys Deep-Dive Investigations

### Investigation A: Why is the final video 34 seconds too long? (DEF-001)

1. **Why is the master runtime 274.006s instead of 240.0s?**
   *Because FFmpeg in Stage 5 concatenated all 31 clips end-to-end without trimming, and the sum of raw clip durations was exactly 274.000s.*
2. **Why was the sum of raw clip durations 274.000s when the shot plan called for 244s?**
   *Because Muse AI generated 15 of the 31 clips as 10.0-second files instead of the requested 8.0-second files (+30 seconds).*
3. **Why did Muse AI generate 10.0-second clips instead of adhering to the 8.0-second directive?**
   *Because those 15 shots contained dialogue lines with 25–34 words. At natural human speech rates (150 WPM), 25–34 words requires 10.0 to 13.6 seconds. Muse AI's multimodal generation engine prioritized voice and speech completeness over prompt duration constraints, expanding video duration to 10.0s.*
4. **Why did those 15 shots contain 25–34 words when 8-second shots can only accommodate ~18–20 words?**
   *Because the original screenplay submitted by the user contained 760 words, and the Stage 1 scene breakdown partitioned the text into 31 shots without calculating a strict word-to-duration quota (words per second).*
5. **Why did Stage 1 partition the screenplay without enforcing a word-to-duration quota, and why did Stage 5 concatenate without trimming?**
   *ROOT CAUSE:* **The pipeline lacks automated duration budgeting and Edit Decision List (EDL) trimming gates. Pre-production planning operated on static assumptions rather than programmatic constraints, and post-production assembly lacked an automated audio-aligned trimming pass to enforce the 240.0s master contract.**

---

### Investigation B: Why did the delivery QC gate fail to catch the 34-second overrun? (DEF-010)

1. **Why did the delivery QC approve the film when runtime was 274.0s?**
   *Because the subagent reported `COMPLETED` to the parent agent after verifying that the file existed, was 1080p, and had -16 LUFS loudness.*
2. **Why didn't the subagent flag 274.0s as a failure?**
   *Because the subagent prompt instructed it to "confirm exact output file paths, sizes, and total runtime", but did NOT define a programmatically enforced completion assertion: `assert abs(runtime - 240.0) <= 2.0`.*
3. **Why wasn't an automated programmatic gate embedded into the subagent contract?**
   *Because the system relied on human-style conversational tasking ("make my 4-minute short film") rather than machine-enforced acceptance schemas.*
4. **Why did the parent agent accept the subagent's report without independent verification?**
   *Because the parent agent treated the subagent's narrative report as trusted without running a local post-assembly ffprobe validation check on the downloaded master.*
5. **Why was there no independent post-assembly validation check?**
   *ROOT CAUSE:* **Missing Systemic QA Gate Architecture. The pipeline lacked a formalized pre-delivery gating layer that blocks master sign-off unless all technical specifications pass automated mathematical verification.**

---

### Investigation C: Why is Shot 05 missing dialogue? (DEF-006)

1. **Why is the phrase "And don't tell anyone." missing from Shot 05 audio?**
   *Because the AI voice synthesis engine in Muse AI stopped generating speech after "all of them."*
2. **Why did the AI voice synthesis engine truncate the sentence?**
   *Because Shot 05 was constrained to 6.0 seconds, and the visual prompt described complex physical action ("He quietly takes out his phone... looks around the corridor") alongside two sentences of dialogue.*
3. **Why was Shot 05 constrained to 6.0 seconds with two sentences of dialogue?**
   *Because the Stage 1 planner arbitrarily shaved 2 seconds off Shot 05 (budgeting 6s instead of 8s) to compensate for overages elsewhere in the budget, without checking whether the dialogue fit.*
4. **Why wasn't this truncation caught before Stage 5 assembly?**
   *Because no automated speech-to-text (ASR) transcription check was run on individual raw clips upon generation.*
5. **Why was there no automated ASR transcription check?**
   *ROOT CAUSE:* **Absence of Intermediate Asset Gating. Raw generated clips were promoted directly to timeline assembly without automated speech-transcript validation (e.g. Faster-Whisper word recall verification).**

---

## 3. Root Cause Classification Matrix

| Defect ID | Defect Summary | Primary Root Cause Category | Secondary Root Cause Category | Earliest Stage of Failure |
| :--- | :--- | :--- | :--- | :--- |
| `DEF-001` | Master Runtime 274.006s (+34.006s) | **Timing calculation defect** | Missing validation gate | `STAGE_00` / `STAGE_01` |
| `DEF-002` | Planning Budget Contradiction (240 vs 244 vs 248) | **Inaccurate scene breakdown** | Missing validation gate | `STAGE_01` |
| `DEF-003` | Lexical Density Over-Allocation (760 words) | **Screenplay planning failure** | Prompt engineering defect | `STAGE_00` |
| `DEF-004` | Generator Duration Quantization (+30s) | **AI generation instability** | Prompt engineering defect | `STAGE_03` |
| `DEF-005` | Raw Timeline Concat Without Trimming | **Timeline assembly defect** | Missing validation gate | `STAGE_05` |
| `DEF-006` | Shot 05 Missing Dialogue ("And don't tell anyone") | **Prompt engineering defect** | AI generation instability | `STAGE_03` |
| `DEF-007` | Shot 25 Dialogue Truncation (30 vs 40 words) | **Inaccurate scene breakdown** | Missing shot requirements | `STAGE_01` |
| `DEF-008` | BGM Duration Mismatch (248s vs 274s Master) | **Audio mixing failure** | Split-brain execution | `STAGE_04` |
| `DEF-009` | Accumulated Silence Overhead (34 segments, ~23.5s) | **Timeline assembly defect** | Inaccurate scene breakdown | `STAGE_05` |
| `DEF-010` | False-Positive Delivery QC Pass | **Missing validation gate** | Human approval/process failure | `STAGE_06` |
| `DEF-011` | Character Facial Feature Drift (Vanessa) | **Character identity management failure**| AI generation instability | `STAGE_03` |
| `DEF-012` | Prop Variation: Heirloom Necklace Geometry | **Missing shot requirements** | Incorrect asset selection | `STAGE_02` |

---

## 4. Why Downstream Validation Failed to Catch Defects

1. **Stage 1 Validation Failure:** The system checked JSON syntax validity but executed no semantic assertions verifying that `budget.total_sec == 240.0` and `sum(shot.duration_sec) == 240.0`.
2. **Stage 3 Validation Failure:** The browser subagent monitored web execution state (`video ready`, `file download`) but had no tool to inspect audio duration or transcribe spoken words from raw video blobs.
3. **Stage 4 Validation Failure:** BGM generation ran locally in Python while video generation ran remotely in Muse AI. The two pipelines never exchanged runtime state tokens.
4. **Stage 5 Validation Failure:** Assembly occurred via a natural-language FFmpeg prompt in Muse AI's container. The FFmpeg script implemented two-pass loudnorm and fade-out checks, but did not implement an EDL duration clamp.
5. **Stage 6 Delivery Gate Failure:** Acceptance was based on qualitative satisfaction rather than quantitative assertion testing. The subagent noted "274.0s ... a touch over 4 minutes" and concluded that 34 extra seconds was acceptable.

---

## 5. Corrective & Preventative Architecture

To ensure that no short film produced by this system ever exceeds target runtime again, the following three architectural changes must be permanently instituted:
1. **Upfront Lexical Quota Gate (Stage 0):** Enforce `Screenplay Words <= Target_Seconds * 2.2`. (For 240s, max 528 words).
2. **EDL Trimming Engine (Stage 5):** Mandatory automated silence truncation and speech-window alignment using `detect_speech_window()` in `studio/postprod.py`, trimming non-dialogue head/tail padding to fit exactly 240.000s.
3. **Programmatic Assertion Gate (Stage 6):** Hard blocker in CLI/API: `if abs(probe_duration(master) - target) > 2.0: raise MasterGatingError()`.
"""

with open("audit/ROOT_CAUSE_ANALYSIS.md", "w", encoding="utf-8") as f:
    f.write(content)

print("Created audit/ROOT_CAUSE_ANALYSIS.md successfully!")
