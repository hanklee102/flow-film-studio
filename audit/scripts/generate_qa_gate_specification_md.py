import os

content = """# QA GATE SPECIFICATION: AUTOMATED MULTI-STAGE VALIDATION
## Industrial Quality Control Standards for AI Narrative Film Production
**Specification Version:** 2.0.0 (Forensic Engineering Release)  
**Standard Authority:** Flow Film Studio Core Architecture Group  
**Target:** 100% Deterministic Delivery of Narrative Film Specifications  

---

## 1. Quality Control Architecture Overview

To eliminate human error, duration drift, dialogue truncation, and visual discontinuity, all future productions must execute under a **11-Gate Synchronous Validation Barrier Architecture**.

Under this architecture:
- No downstream stage may begin until all upstream QA gates have evaluated to `PASSED`.
- Any gate failure automatically halts the pipeline, records a signed failure ledger, and triggers a localized corrective handler (e.g. re-prompting a shot or recalculating an EDL cut).
- Manual overrides require an explicit cryptographic token or authorized administrator flag (`--allow-gate-override=<GATE_ID>`), which is recorded in the final production ledger.

```mermaid
flowchart TD
    G1["GATE 1: Screenplay Lexical & Duration Feasibility"] --> G2["GATE 2: Story Bible Mathematical Budget Consistency"]
    G2 --> G3["GATE 3: Visual & Audio Reference Card Integrity"]
    G3 --> G4["GATE 4: Raw Generated Clip Ingestion & Duration Conformance"]
    G4 --> G5["GATE 5: ASR Speech Transcription & Dialogue Recall"]
    G5 --> G6["GATE 6: Facial Embedding & Visual Continuity Review"]
    G6 --> G7["GATE 7: Audio Loudness & Frequency Spectrum Conformance"]
    G7 --> G8["GATE 8: Edit Decision List (EDL) Precision Budget Clamping"]
    G8 --> G9["GATE 9: Subtitle Monotonicity & Word Alignment Sync"]
    G9 --> G10["GATE 10: Final Master Container & Video Technical Integrity"]
    G10 --> G11["GATE 11: Master Runtime & Tolerance Conformance Gate"]
    G11 --> RELEASE["OFFICIAL MASTER RELEASE (100% SPEC COMPLIANT)"]
```

---

## 2. Comprehensive 11-Gate Technical Specifications

### GATE 01 — Screenplay Lexical & Duration Feasibility Gate
- **Execution Boundary:** Post-Screenplay Ingestion (Stage 0 -> Stage 1).
- **Inputs Evaluated:** Raw screenplay text, target runtime specification (`target_duration_sec`).
- **Validation Engine:** Python NLP lexical analyzer (`studio/pipeline_gates.py`).
- **Automated Test Logic:**
  ```python
  total_words = len(re.findall(r'\\b\\w+\\b', screenplay_dialogue))
  max_allowable_words = int(target_duration_sec * 2.5)  # 150 WPM = 2.5 words/sec
  assert total_words <= max_allowable_words, f"Screenplay exceeds dialogue capacity ({total_words} > {max_allowable_words})"
  ```
- **Pass/Fail Threshold:** Words Per Minute (WPM) $\le 155.0$ WPM across entire script.
- **Action on Failure:** **BLOCK & REFUSE.** Prompt script editor agent to perform a 20% dialogue reduction pass.
- **Configurable Parameters:** `MAX_WPM = 155.0`, `TARGET_DURATION_SEC = 240.0`.

---

### GATE 02 — Story Bible Mathematical Budget Consistency Gate
- **Execution Boundary:** Post-Story Bible Generation (Stage 1 -> Stage 2).
- **Inputs Evaluated:** `story_bible.json`.
- **Validation Engine:** JSON schema validator with relational integrity rules.
- **Automated Test Logic:**
  ```python
  budget = bible["budget"]
  shots = bible["shots"]
  sum_shot_durations = sum(s["duration_sec"] for s in shots)
  assert budget["total_sec"] == target_duration_sec, "Budget total_sec mismatch"
  assert sum_shot_durations == target_duration_sec, f"Shot duration sum {sum_shot_durations} != {target_duration_sec}"
  for shot in shots:
      word_count = sum(len(l["text"].split()) for l in shot.get("lines", []))
      assert word_count <= shot["duration_sec"] * 2.8, f"Shot {shot['shot_num']} over-allocated words"
  ```
- **Pass/Fail Threshold:** `sum(shot.duration_sec) == target_duration_sec` ($\pm 0.000s$). Zero tolerance.
- **Action on Failure:** **BLOCK & RECALCULATE.** Recalibrate shot allocations automatically before initiating asset creation.

---

### GATE 03 — Visual & Audio Reference Card Integrity Gate
- **Execution Boundary:** Post-Asset Creation (Stage 2 -> Stage 3).
- **Inputs Evaluated:** Reference image cards in `00_nhan_vat_dao_cu/*.png`, Character Cards in `story_bible.json`.
- **Validation Engine:** PIL, OpenCV, and SHA-256 integrity inspector.
- **Automated Test Logic:**
  ```python
  for char_id in bible["characters"]:
      ref_path = f"00_nhan_vat_dao_cu/char_{char_id}.png"
      assert os.path.exists(ref_path), f"Missing character reference: {char_id}"
      img = cv2.imread(ref_path)
      assert img.shape[0] >= 1024 and img.shape[1] >= 1024, "Sub-standard reference resolution"
      # Verify face presence
      assert detect_face(img) == 1, f"Character card {char_id} must have exactly one clear primary face"
  for prop in bible.get("props", []):
      assert os.path.exists(f"00_nhan_vat_dao_cu/prop_{prop['id']}.png"), f"Missing prop card: {prop['id']}"
  ```
- **Pass/Fail Threshold:** 100% coverage of all character IDs and hero prop IDs at $\ge 1024\times 1024$ resolution with verified face/object segmentation.
- **Action on Failure:** **BLOCK.** Trigger targeted generation for missing reference cards.

---

### GATE 04 — Raw Generated Clip Ingestion & Duration Conformance Gate
- **Execution Boundary:** Ingestion of Raw Video Clips from AI Generator (Stage 3 -> Stage 4).
- **Inputs Evaluated:** Raw `.mp4` video clips (`01_shot.mp4` ... `31_shot.mp4`).
- **Validation Engine:** FFprobe stream parser.
- **Automated Test Logic:**
  ```python
  for shot in shots:
      clip_probe = probe_clip(f"{shot['shot_num']:02d}_shot.mp4")
      actual_dur = clip_probe["duration"]
      planned_dur = shot["duration_sec"]
      # Muse generator may produce 6s, 8s, or 10s
      assert actual_dur >= planned_dur, f"Clip shorter than dialogue requirement ({actual_dur} < {planned_dur})"
      assert clip_probe["has_audio"], "Missing native audio stream"
      assert clip_probe["video_codec"] in ["h264", "hevc"], "Unsupported raw video codec"
  ```
- **Pass/Fail Threshold:** Every clip must possess a valid video stream, audio stream, and duration $\ge$ planned duration.
- **Action on Failure:** **RE-PROMPT.** Re-trigger AI generator for corrupted or prematurely aborted clips.

---

### GATE 05 — ASR Speech Transcription & Dialogue Recall Gate
- **Execution Boundary:** Intermediate Clip Validation (Stage 3 -> Stage 5).
- **Inputs Evaluated:** Audio streams of all 31 clips, expected dialogue lines in `story_bible.json`.
- **Validation Engine:** `faster-whisper` (int8/float32, beam size 5, word-level timestamps).
- **Automated Test Logic:**
  ```python
  for shot in shots:
      spoken_words = transcribe(f"{shot['shot_num']:02d}_shot.mp4")
      expected_words = clean_text(shot["lines"])
      overlap = set(spoken_words).intersection(set(expected_words))
      recall = len(overlap) / len(set(expected_words))
      assert recall >= 0.85, f"Dialogue omission in Shot {shot['shot_num']}: recall={recall:.2f}"
  ```
- **Pass/Fail Threshold:** Dialogue word recall $\ge 0.85$ per shot; zero critical plot phrase dropouts.
- **Action on Failure:** **FLAG & REGENERATE.** Re-trigger clip generation with emphasized speech quotation prompt.

---

### GATE 06 — Facial Embedding & Visual Continuity Review Gate
- **Execution Boundary:** Visual Consistency Validation (Stage 3 -> Stage 5).
- **Inputs Evaluated:** Sampled keyframes at 25%, 50%, 75% of each clip, Character Reference Cards.
- **Validation Engine:** OpenCV feature matcher / ArcFace facial feature embeddings.
- **Automated Test Logic:**
  ```python
  for shot in shots:
      char_id = shot["characters"][0]
      ref_card = load_ref_card(char_id)
      keyframe = extract_keyframe(shot["shot_num"])
      sim = cosine_similarity(get_face_vector(keyframe), get_face_vector(ref_card))
      assert sim >= 0.75, f"Character drift in Shot {shot['shot_num']} for {char_id}: similarity={sim:.2f}"
  ```
- **Pass/Fail Threshold:** Face cosine similarity $\ge 0.75$ against master character card.
- **Action on Failure:** **FLAG FOR REVIEW.** Trigger inpainting or prompt re-roll with stronger image-to-video latent seed.

---

### GATE 07 — Audio Loudness & Frequency Spectrum Conformance Gate
- **Execution Boundary:** Audio Processing (Stage 4 / Stage 5).
- **Inputs Evaluated:** Individual audio tracks and pre-mix audio bus.
- **Validation Engine:** FFmpeg `ebur128` filter.
- **Automated Test Logic:**
  ```bash
  ffmpeg -i audio_stream.wav -af ebur128=framelog=verbose -f null -
  ```
- **Pass/Fail Threshold:**
  - Integrated Loudness: $-16.0 \text{ LUFS} \pm 1.0 \text{ LUFS}$
  - Maximum True Peak: $\le -1.5 \text{ dBTP}$
  - Maximum Loudness Range (LRA): $\le 12.0 \text{ LU}$
- **Action on Failure:** **AUTO-NORMALIZE.** Re-run FFmpeg two-pass `loudnorm` filter with measured parameters.

---

### GATE 08 — Edit Decision List (EDL) Precision Budget Clamping Gate
- **Execution Boundary:** Pre-Assembly Timeline Compilation (Stage 5 Inception).
- **Inputs Evaluated:** Measured clip speech windows (from Whisper word timestamps), planned shot durations.
- **Validation Engine:** `studio/postprod.py` (`detect_speech_window`, EDL builder).
- **Automated Test Logic:**
  ```python
  edl = []
  for i, shot in enumerate(shots):
      clip_dur = get_duration(clip_paths[i])
      first_word_start, last_word_end = get_speech_boundaries(clip_paths[i])
      # Allocate tight padding around dialogue (0.15s pre-roll, 0.25s post-roll)
      in_point = max(0.0, first_word_start - 0.15)
      out_point = min(clip_dur, last_word_end + 0.25)
      cut_dur = out_point - in_point
      edl.append({"shot": i+1, "in": in_point, "out": out_point, "duration": cut_dur})
  
  # Proportionally clamp remaining non-speech tails to sum to exactly 240.000s
  edl = rebalance_edl_to_target(edl, target_duration=240.000)
  assert abs(sum(e["duration"] for e in edl) - 240.000) < 0.001
  ```
- **Pass/Fail Threshold:** Sum of trimmed EDL durations equals target duration ($240.000\text{s} \pm 0.001\text{s}$).
- **Action on Failure:** **BLOCK ASSEMBLY.** Automatically adjust cut points before rendering video.

---

### GATE 09 — Subtitle Monotonicity & Word Alignment Sync Gate
- **Execution Boundary:** Post-Subtitle Generation (Stage 4 -> Stage 5).
- **Inputs Evaluated:** `the_last_wedding_gift.srt`, EDL timeline cut points.
- **Validation Engine:** Subtitle timing parser.
- **Automated Test Logic:**
  ```python
  cues = parse_srt(srt_path)
  for idx, cue in enumerate(cues):
      assert cue.end > cue.start, f"Negative duration in cue {idx}"
      assert cue.end <= target_duration_sec, f"Cue {idx} exceeds master runtime"
      if idx > 0:
          assert cue.start >= cues[idx-1].start, f"Non-monotonic timestamps between {idx-1} and {idx}"
  ```
- **Pass/Fail Threshold:** 100% time monotonicity, zero negative durations, final cue end $\le$ master video end.
- **Action on Failure:** **AUTO-REALIGN.** Clamp and shift subtitle cues to match EDL shot timestamps.

---

### GATE 10 — Final Master Container & Video Technical Integrity Gate
- **Execution Boundary:** Post-Master Video Render (Stage 5 -> Stage 6).
- **Inputs Evaluated:** `THE_LAST_WEDDING_GIFT_MASTER.mp4`.
- **Validation Engine:** FFprobe stream inspector & FFmpeg `blackdetect`.
- **Automated Test Logic:**
  ```python
  meta = probe(master_path)
  v = meta["video_stream"]
  a = meta["audio_stream"]
  assert v["width"] == 1920 and v["height"] == 1080, "Resolution violation"
  assert v["r_frame_rate"] == "24/1", "Frame rate must be constant 24fps"
  assert v["pix_fmt"] == "yuv420p", "Pixel format must be yuv420p"
  assert a["sample_rate"] == 48000 and a["channels"] == 2, "Audio must be 48kHz stereo"
  # Black frame check (excluding final fade-out)
  black_segments = run_blackdetect(master_path)
  unexpected_blacks = [b for b in black_segments if b["end"] < (meta["duration"] - 2.0)]
  assert len(unexpected_blacks) == 0, f"Unexpected black frames found: {unexpected_blacks}"
  ```
- **Pass/Fail Threshold:** Full conformance to broadcast packaging standards; zero unexpected black frames.
- **Action on Failure:** **RE-RENDER MASTER.** Trigger automated FFmpeg re-encode with verified container flags.

---

### GATE 11 — Master Runtime & Tolerance Conformance Gate (FINAL RELEASE GATE)
- **Execution Boundary:** Final Master Sign-Off & Delivery Approval (Stage 6).
- **Inputs Evaluated:** `THE_LAST_WEDDING_GIFT_MASTER.mp4` format duration.
- **Validation Engine:** High-precision FFprobe container duration analyzer.
- **Automated Test Logic:**
  ```python
  master_dur = float(probe(master_path)["format"]["duration"])
  target_dur = 240.000
  tolerance = 2.000  # +/- 2.0 seconds allowable
  delta = abs(master_dur - target_dur)
  if delta > tolerance:
      raise MasterRuntimeViolationError(
          f"CRITICAL GATE 11 FAILURE: Master duration {master_dur:.3f}s deviates "
          f"by {delta:.3f}s from target {target_dur:.3f}s (Tolerance: +/-{tolerance}s). "
          f"Delivery BLOCKED."
      )
  ```
- **Pass/Fail Threshold:** $| \text{Master Duration} - 240.000\text{s} | \le 2.000\text{s}$.
- **Action on Failure:** **HARD STOP & RE-ASSEMBLY.** The delivery pipeline refuses to output a delivery completion message and automatically triggers Gate 8 (EDL Rebalancing) and Gate 10 (Re-Render).

---

## 3. Tolerance Matrix & Override Protocols

| Gate ID | Parameter | Nominal Standard | Strict Pass Tolerance | Hard Failure Threshold | Authorized Override Path |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **GATE 01** | Dialogue Word Count | 520 Words | $\le 580$ Words | $> 600$ Words | Showrunner Screenplay Waiver |
| **GATE 02** | Story Bible Duration Sum | 240.000s | $\pm 0.000$s | $\ne 240.000$s | None (Mathematical constraint) |
| **GATE 03** | Reference Card Resolution | $1024\times 1024$ | $\ge 1024\times 1024$ | $< 720\text{p}$ | Lead Art Director Override |
| **GATE 04** | Clip Duration vs Plan | $8.0$s | $\ge \text{Plan}$ | $< \text{Plan}$ | None (Incomplete audio) |
| **GATE 05** | Dialogue Recall (ASR) | 100% | $\ge 90.0\%$ | $< 85.0\%$ | Dialogue Improvisation Clearance |
| **GATE 06** | Facial Cosine Similarity | 0.88 | $\ge 0.75$ | $< 0.70$ | Makeup/Disguise Scene Tag |
| **GATE 07** | Audio Loudness | $-16.0$ LUFS | $\pm 0.5$ LUFS | $|\Delta| > 1.0$ LUFS | Broadcast Delivery Special Spec |
| **GATE 08** | EDL Timeline Sum | 240.000s | $\pm 0.050$s | $|\Delta| > 0.500$s | None |
| **GATE 09** | Subtitle Time Monotonicity| 100% | 100% | $< 100\%$ | None (Corrupt SRT) |
| **GATE 10** | Video Pixel Format | `yuv420p` | `yuv420p` | Non-yuv420p | None |
| **GATE 11** | **Final Master Runtime** | **240.000s** | **$\pm 1.000$s** | **$|\Delta| > 2.000$s** | **Executive Producer Written Sign-Off** |
"""

with open("audit/QA_GATE_SPECIFICATION.md", "w", encoding="utf-8") as f:
    f.write(content)

print("Created audit/QA_GATE_SPECIFICATION.md successfully!")
