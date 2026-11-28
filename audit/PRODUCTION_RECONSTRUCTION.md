# PRODUCTION RECONSTRUCTION: THE LAST WEDDING GIFT
## Chronological Historical Reconstruction of Pipeline Execution
**Project Title:** THE LAST WEDDING GIFT (4-Minute Narrative Short Film)  
**Production Date:** 2026-11-21  
**Target Duration:** 240.000s | **Delivered Master Duration:** 274.006s  
**Evidence Sources:** Transcript Logs, Webview Browser Steps, Generation Manifests, Output Media Hashes  

---

## 1. Timeline of Historical Events

```mermaid
timeline
    title Production Chronology: The Last Wedding Gift
    2026-11-21 02:30 : Screenplay Ingestion : 760 Words Ingested
    2026-11-21 02:38 : Story Bible Planning : story_bible.json Created (Budget: 248s)
    2026-11-21 02:45 : Asset Creation : 7 Character & Location Cards Created
    2026-11-21 02:55 : Video Generation Batches 1-4 : Shots 01-15 Generated on Muse AI
    2026-11-21 03:30 : BGM & Subtitle Creation : Procedural BGM (248s) & SRT (57 cues) Generated
    2026-11-21 03:35 : Video Generation Batches 5-8 : Shots 16-31 Generated on Muse AI
    2026-11-21 04:30 : Stage 5 Assembly Pass 1 : Single-pass loudnorm stretched to 277s (Rejected)
    2026-11-21 04:38 : Stage 5 Assembly Pass 2 : Two-pass loudnorm rendered to 274.0s Master
    2026-11-21 04:40 : Delivery Sign-off : False-positive completion report sent
```

---

## 2. Step-by-Step Historical Reconstruction

### Event 1: Screenplay Ingestion & Dialogue Sizing (02:30 UTC)
- **Action:** User provided a revised English screenplay for "THE LAST WEDDING GIFT" explicitly stating: *"Tôi viết lại bản tiếng Anh dưới đây với khoảng 500–550 từ thoại, nhịp nói nhanh, hạn chế khoảng lặng và giữ thời lượng mục tiêu khoảng 4 phút."*
- **Forensic Finding:** Lexical inspection reveals the text actually contained **760 spoken words**. The system accepted the text without validating that 760 words cannot fit into 240 seconds at a natural dialogue pace (150 WPM = 600 words max).
- **Status:** Uncaught lexical density defect injected.

### Event 2: Story Bible & Budget Breakdown (02:38 UTC)
- **Action:** Antigravity agent decomposed the 4 scenes into 31 shots and wrote `output/the_last_wedding_gift/story_bible.json`.
- **Forensic Finding:** In `story_bible.json`, `budget.total_sec` was set to `248` (already 8 seconds over target). The shot duration allocations were set to: Shots 01–03 (8s), Shots 04–05 (6s), Shots 06–31 (8s), summing to `244s`.
- **Status:** Planning inconsistency injected.

### Event 3: Visual Asset Generation (02:45 – 02:52 UTC)
- **Action:** Browser subagent navigated to `https://muse.ai/thread/new` and prompted image generation for 5 characters and 2 locations.
- **Forensic Finding:** 7 reference PNGs were saved in `output/the_last_wedding_gift/00_nhan_vat_dao_cu/`. All 7 cards were high quality, but no isolated hero prop cards were generated for the Grandmother's Diamond Necklace or the Prenup Document.
- **Status:** PASSED with minor prop omission.

### Event 4: Video Generation Across 8 Batches (02:55 – 04:30 UTC)
- **Action:** 31 individual video generation prompts were executed on `https://muse.ai/` with reference PNGs attached.
- **Forensic Finding:**
  - 14 shots adhered to the 8.0s directive.
  - 2 shots adhered to the 6.0s directive (Shots 04 and 05).
  - 15 shots expanded to **10.00 seconds** (Shots 03, 06, 08, 10, 12, 14, 16, 20, 21, 22, 26, 27, 28, 29, 30) due to dialogue density.
  - Total footage generated: `(15 * 10) + (14 * 8) + (2 * 6) = 274.000 seconds`.
  - In Shot 05, voice synthesis dropped the trailing sentence: *"And don't tell anyone."*
- **Status:** 30 seconds of generator duration drift accumulated.

### Event 5: Procedural BGM & Subtitle Compilation (03:30 UTC)
- **Action:** Local Python script `studio/postprod.py` synthesized `bgm_the_last_wedding_gift.wav` and generated `the_last_wedding_gift.srt`.
- **Forensic Finding:** BGM was synthesized based on `story_bible.json`'s duration parameter (`248.0s`). Because the cloud video generation was drifting toward 274.0s, the local BGM was 26 seconds shorter than the actual footage.
- **Status:** Audio duration desynchronization established.

### Event 6: Stage 5 Assembly & The First Failed Encode (04:30 – 04:38 UTC)
- **Action:** Browser subagent dispatched `stage5_assemble_prompt.txt` to Muse AI container thread `6d2ce50a-bf1b-4512-9a6d-ec812f983046`.
- **Forensic Finding (Discovered in Transcript Line 613):**
  - The first assembly attempt ran single-pass `loudnorm`. Single-pass dynamic loudness normalization in FFmpeg introduced slight packet timing stretch (+0.1s per shot), pushing total runtime to **277 seconds**.
  - This 277s duration caused the 1.5s video fade-out to trigger prematurely during Shot 31, cutting off the closing dance and dialogue, leaving 3 seconds of dead black.
  - Muse AI's containerized Python environment caught this defect and triggered an automatic re-encode using **measured two-pass loudnorm**.
- **Status:** Two-pass loudnorm stabilized frame timing at exactly 274.000s video / 274.006s audio, but failed to trim the 34-second excess.

### Event 7: Final Master Delivery & False-Positive Acceptance (04:40 UTC)
- **Action:** Muse AI reported completion: `Runtime: 274.0 seconds = 4 min 34 sec ... a touch over 4 minutes`. Master MP4 (`141,636,337 bytes`) and ZIP archive (`79,597,354 bytes`) were confirmed in Library System Files and downloaded.
- **Forensic Finding:** The browser subagent accepted the 274.0s runtime as successful and sent a `COMPLETED` message to the parent agent. The parent agent did not challenge the 34-second duration breach.
- **Status:** Pipeline delivered defective master to user.
