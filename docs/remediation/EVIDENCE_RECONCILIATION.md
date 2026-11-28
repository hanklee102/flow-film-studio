# PHASE 0 — FORENSIC EVIDENCE RECONCILIATION

**Document:** `docs/remediation/EVIDENCE_RECONCILIATION.md`  
**Date:** 2026-11-21  
**Scope:** Independent code-and-media reconciliation of `audit/*` against actual repository source code (`studio/*`, `main.py`, `tests/*`) and historical production artifacts (`output/the_last_wedding_gift/*`, `THE_LAST_WEDDING_GIFT_MASTER.mp4`, `THE_LAST_WEDDING_GIFT_31_CLIPS.zip`).  
**Epistemic Standard:** Every claim is explicitly categorized as **`VERIFIED`**, **`INFERRED`**, or **`UNRESOLVED`**. Historical audit files in `audit/` and original production assets were inspected read-only and remain untouched.

---

## 1. Executive Reconciliation Summary

Re-inspecting the actual source code and binary media revealed **five major discrepancies** between the earlier forensic audit reports (`audit/*`) and ground truth in the codebase and media files:

1. **Bypassed Local Validation Infrastructure Already Exists — With One Critical Threshold Bug:**  
   The earlier audit implied that the local codebase lacked multi-stage QA gates and state machines. In fact, branch `upgrade/v3.0` already contains `studio/state_machine.py`, `studio/master_validator.py`, `studio/multimodal_qc.py`, `studio/speech_qc.py`, `studio/generation_engine.py`, `studio/dependency_graph.py`, `studio/preprod_engine.py`, and 18 V3 SQLite tables in `studio/migrations.py`. However, **none of these ran** during `THE_LAST_WEDDING_GIFT` because execution bypassed `FilmStudioService` via an external browser subagent and cloud FFmpeg prompt. Worse, **`studio/master_validator.py` line 624** uses a default tolerance of `max(2.5, planned_dur * 0.20)` = **48.0 seconds** for a 240s film — meaning even if `validate_final_master()` had been invoked with default settings, a 274s master (+34s) would have **falsely PASSED**!
2. **Muse AI 10-Second Clip Expansion Is Observed, Not Purely Caused by `>25 Words`:**  
   The earlier audit asserted Muse AI expanded 15 clips to 10s *because* they contained >25 words. Empirical correlation across all 31 clips disproves a strict word-count threshold: Shots 06 (17 words), 08 (18 words), 21 (18 words), and 26 (20 words) expanded to 10.0s, whereas Shots 02 (31 words), 23 (31 words), and 25 (**40 words**) stayed at 8.0s (truncating Shot 25 mid-sentence).
3. **Additional Unreported Dialogue Truncation in Shot 18:**  
   Alongside Shots 05 and 25, direct ASR word-span inspection reveals **Shot 18** (`8.0s`) also truncated its final sentence (`"The transactions are under investigation."` cut off at `7.92s` after `"The transaction."`).
4. **Silence vs. Intentional Dramatic Pauses — Audit's "23.5s Disposable Dead Air" Claim Is Editorially Unsafe:**  
   FFmpeg `silencedetect` reported 34 intervals (~23.5s), which the earlier audit proposed trimming blindly to recover runtime. Word-timestamp inspection proves the largest intervals are **intentional screenplay dramatic beats** (Shot 21: `3.66s` for *"The chapel falls silent."*; Shot 26: `2.80s` for removing the wedding ring; Shot 14: `2.70s` confrontation beat) and **opening action beats** (Shot 05: `3.26s` Ethan stepping out with phone; Shot 08: `3.64s` handing over prenup folder). Blind silence stripping would destroy narrative performance and still would not safely fit 760 words + beats into 240s.
5. **Conflicting QA Thresholds Across Audit Documents and Codebase:**  
   Multiple contradictory hardcoded thresholds existed across `audit/QA_GATE_SPECIFICATION.md`, `audit/SYSTEM_IMPROVEMENT_PLAN.md`, and `studio/master_validator.py`. These must be unified into a single versioned, frame-based `QAPolicy` inside `ProductionContract`.

---

## 2. Detailed Point-by-Point Reconciliation

### 2.1 Planning Budget Discrepancy: `240s` vs. `244s` vs. `248s`
- **Status:** `VERIFIED`
- **Evidence:**
  - User specification: 4-minute short film = **`240.000s`** (`5,760 frames` at `24/1 fps`).
  - `output/the_last_wedding_gift/story_bible.json` -> `budget`: `{"minutes": 4.0, "shot_sec": 8, "total_sec": 248, "shot_count": 31}`. Here `31 * 8 = 248s`, violating `minutes * 60 = 240s`.
  - `output/the_last_wedding_gift/story_bible.json` -> `shots`: 29 shots at `8s` + 2 shots (Shots 04, 05) at `6s` = **`244s`**.
  - `output/the_last_wedding_gift/03_thanh_pham/bgm_the_last_wedding_gift.wav`: synthesized for `248.0s` (following `budget.total_sec`).
- **Conclusion:** Three mutually contradictory duration figures (`240s`, `244s`, `248s`) coexisted inside a single pre-production artifact because no mathematical invariant validator existed on the contract.

### 2.2 Expected Dialogue Word Count vs. ASR-Recognized Speech
- **Status:** `VERIFIED` (word counts & truncations); `INFERRED` (ASR tiny-model phonetic inaccuracies)
- **Evidence:**
  - `story_bible.json` expected spoken lines across 31 shots: **760 whitespace-delimited words** (despite user's prose note estimating "500–550 words").
  - `audit/transcription_analysis.json` (`faster-whisper` `tiny`, CPU `int8`): **745 recognized tokens** (~163.1 WPM over 274.0s).
  - Phonetic ASR artifacts (not script defects) exist in the `tiny` transcript: e.g., Shot 01 `"Ethan Owens"` for `"Ethan owns"`, Shot 15 `"Even"` for `"Ethan"`, Shot 23 `"for Nessa"` for `"Vanessa"`.
- **Conclusion:** Aggregate word recall (`98.0%`) hides severe localized line dropouts. Production QA must normalize text, check **individual dialogue line coverage**, and route uncertain ASR scores to `REVIEW_REQUIRED` rather than silently passing or silently failing.

### 2.3 Missing / Truncated Dialogue in Shots 05, 18, and 25
- **Status:** `VERIFIED`
- **Evidence (from `story_bible.json` + `audit/transcription_analysis.json` + `audit/clips_ffprobe.json`):**
  - **Shot 05 (`planned=6s`, `actual=6.0s`):** Expected: `"Sarah, bring the documents to the chapel. All of them. And don't tell anyone."` ASR span: `3.26s -> 5.98s` (`"Sarah bring the documents to the chapel, all of them."`). Opening action consumed `3.26s`, leaving only `2.74s` before the hard 6.0s clip boundary cut off the final 4 words.
  - **Shot 18 (`planned=8s`, `actual=8.0s` — missed in prior audit):** Expected: `"What account? | The account registered under Brooks Consulting. We have the transfer records and your authorization requests. The transactions are under investigation."` ASR span: `0.0s -> 7.92s`, terminating at `"The transaction."` — dropping `"are under investigation."` at the 8.0s clip wall.
  - **Shot 25 (`planned=8s`, `actual=8.0s`):** Expected: 40 words across Vanessa & Ethan (requiring `300 WPM` inside 8s — physically impossible). ASR span: `0.0s -> 8.00s`, cutting off mid-phrase at `"I want..."` — dropping the climactic closing line `"I wanted a marriage because I thought it would make us happy."`
- **Conclusion:** All three truncations resulted from **allocating impossible speech+action loads into fixed 6s/8s clips** without dialogue-first timing validation before generation.

### 2.4 Muse AI Clip Duration Expansion (`6s` / `8s` / `10s`)
- **Status:** `VERIFIED` (observed behavior); `UNRESOLVED` (exact internal Muse AI decision logic)
- **Evidence:**
  - Actual clip durations from `audit/clips_ffprobe.json`: `2 × 6.0s` (12s) + `14 × 8.0s` (112s) + `15 × 10.0s` (150s) = **`274.000s`** (exact frame sum: `6,576 frames @ 24fps`).
  - Word count distribution:
    - 6.0s clips (`n=2`): min=14, max=14, avg=14.0 words.
    - 8.0s clips (`n=14`): min=14, max=40, avg=23.9 words (includes Shot 25 with 40 words and Shots 02, 23 with 31 words!).
    - 10.0s clips (`n=15`): min=17, max=34, avg=26.5 words (includes Shot 06 with 17 words, Shots 08 & 21 with 18 words, Shot 26 with 20 words!).
- **Conclusion:** While Muse AI clearly quantized clips into `{6, 8, 10}s` buckets, word count alone does **not** causally predict whether Muse emits 8s vs 10s. Therefore, the pipeline **must never assume** provider output duration equals prompt duration; every downloaded clip must be locally probed and mapped through an EDL rather than raw `concat`.

### 2.5 Technical Padding vs. Intentional Dramatic Pauses
- **Status:** `VERIFIED`
- **Evidence:**
  - Internal pauses carrying explicit dramatic/screenplay intent:
    - Shot 21: `3.66s` pause (`2.12s -> 5.78s`) = screenplay direction *"The chapel falls silent."*
    - Shot 26: `2.80s` pause (`0.78s -> 3.58s`) = Vanessa removing and handing back the ring.
    - Shot 14: `2.70s` pause (`1.82s -> 4.52s`) = Ethan's beat before `"Everything."`
    - Shot 06: `1.40s` + `1.46s` beats = Vanessa walking up to altar & Ethan's reveal pause.
    - Shot 05: `3.26s` lead = Ethan standing outside ajar door taking out phone.
    - Shot 08: `3.64s` tail = Sarah holding out the prenup folder, Vanessa's reaction beat.
  - Pure technical head/tail padding (non-action, non-speech lead/tail slack) is much smaller than the 34.0s overrun.
- **Conclusion:** Remediation **must NOT** auto-delete pauses or truncate dialogue to force 240s. The EDL engine must distinguish `TECHNICAL_PADDING` (trimmable within strict bounds) from `DRAMATIC_PAUSE`, `ACTION_BEAT`, and `SCENE_TRANSITION` (protected), and emit `REVIEW_REQUIRED` with a feasibility report if protected content exceeds the target frame budget.

### 2.6 Conflicting QA Gate Thresholds
- **Status:** `VERIFIED`
- **Evidence of Conflicts:**
  | Check | `studio/master_validator.py` (Existing Code) | `audit/QA_GATE_SPECIFICATION.md` (Prose/Code) | `audit/QA_GATE_SPECIFICATION.md` (Table) | `audit/SYSTEM_IMPROVEMENT_PLAN.md` | **Remediation Unified Policy Default** |
  | :--- | :--- | :--- | :--- | :--- | :--- |
  | Master Runtime Tolerance | `max(2.5s, 20% * planned)` = **48.0s** for 240s! | `±2.0s` (48 frames) | Strict `±1.0s`, Hard `>2.0s` | `±1.0s` / `±2.0s` | **Frame-based `duration_tolerance_frames = 24`** (1.0s @ 24fps, configurable per contract) |
  | Screenplay Word Rate | None | `<=155 WPM` & `<=2.5 w/s` (600w) | Nominal 520, Strict `<=580`, Hard `>600` | `<=155 WPM` | **Configurable `QAPolicy`** (`max_wpm=160.0`, `target_wpm=145.0`; feasibility `REVIEW_REQUIRED` / `FAIL`) |
  | ASR Dialogue Verification | None (only `speech_qc.py` voiceprint/optional ASR) | `recall >= 0.85` | Strict `>=90%`, Hard `<85%` | `min_recall=0.88` | **Per-line coverage + normalized similarity** (`line_min_similarity=0.80`, `review_threshold=0.90`, `zero_missing_required_lines=True`) |
  | Audio Loudness & True Peak | Target ±2.0 LUFS, peak <= -0.5 dBTP | `-16.0 ±1.0 LUFS`, `<= -1.5 dBTP` | `±0.5 / ±1.0 LUFS` | `-16 LUFS` | **Configurable `AudioDeliverySpec`** (`-16.0 ±1.0 LUFS`, `max_true_peak_dbtp=-1.5`) |

### 2.7 Artifact Provenance Reliability
- **Status:** `VERIFIED` (for local downloaded artifacts); `UNRESOLVED` (for remote Muse AI thread parameters)
- **Evidence:**
  - `generation_manifest.json` recorded thread URLs for 31 shots, **but left `"mp4": ""` blank for all 31 entries**!
  - Mapping between `01_shot.mp4..31_shot.mp4` and remote `/workspace/imagine_media/*.mp4` filenames only survived inside `MANIFEST.txt` inside `THE_LAST_WEDDING_GIFT_31_CLIPS.zip` (and `stage5_assemble_prompt.txt` even lacked filenames for Shots 01–02, relying on "the FIRST/SECOND .mp4 created right before shot 03").
  - Local `bgm_the_last_wedding_gift.wav` and `the_last_wedding_gift.srt` were never linked by SHA-256 hash into the cloud render.
- **Conclusion:** Artifact provenance was fragile and ad-hoc. Remediation introduces a mandatory persistent `ArtifactRegistry` keyed by SHA-256, attempt number, prompt hash, and validation state.

### 2.8 Existing Local Validation Functions That Were Bypassed
- **Status:** `VERIFIED`
- **Inspected Modules:**
  - `studio/state_machine.py` (573 lines): V3 10-stage state machine & transition guards (`can_transition`, `validate_transition`, `evaluate_stage_outcome`).
  - `studio/master_validator.py` (839 lines): 16-check `validate_final_master()` using real FFprobe/FFmpeg (`file_exists`, `ffprobe_streams`, `resolution`, `fps`, `audio_stream`, `subtitle`, `scene_order`, `shot_coverage`, `duration_vs_plan`, `black_and_silence_defects`, `loudness_and_clipping`, `full_decode`). **Bug found:** Line 624 defaulted duration tolerance to `max(2.5, planned_dur * 0.20)` = 48.0s for a 240s film.
  - `studio/multimodal_qc.py` (58 KB): `QCDecisionEngine`, `evaluate_visual_qc_v3`, `evaluate_dialogue_qc_v3`, `filter_clips_for_master`.
  - `studio/speech_qc.py` (23 KB): Acoustic F0 YIN pitch, 24-band voiceprint, optional ASR.
  - `studio/generation_engine.py` (46 KB): `ModelCapability`, `GenerationJobRunner`, `validate_clip_metadata`, `compute_idempotency_key`. Note: `MODEL_CAPABILITIES` registered `veo_3_1`, `omni_1_2_flash`, `imagen_3`, `mock_veo`, **but did NOT register Muse AI**.
  - `studio/dependency_graph.py` (24 KB): `register_artifact`, `compute_file_sha256`, staleness propagation.
  - `studio/postprod.py` (155 KB): `validate_shot_qc_gate`, `validate_scene_order_and_coverage`, `detect_speech_window`, `assemble_film_mp4`, `compose_bgm_wav`, `export_srt`. Note: legacy `_stage_render` in `studio/film_service.py` never called `validate_final_master` and never computed BGM duration from actual assembled clips (`est_dur = sum(s['duration_sec']) + 8.0`).
  - `studio/muse.py` (30 KB): Playwright `MusePage` controller — completely disconnected from `GenerationJobRunner`, `ArtifactRegistry`, and `QAEngine`.

---

## 3. Summary Classification Table

| Finding | Category | Impact on Remediation Design |
| :--- | :--- | :--- |
| 240s / 244s / 248s planning budget contradiction | `VERIFIED` | Enforce frame-exact `ProductionContract` invariants before Stage 3 |
| 760 expected words vs 240s target (~190 WPM required) | `VERIFIED` | Dialogue-first timing feasibility gate; never silently delete dialogue |
| Shots 05, 18, and 25 clipped dialogue at fixed clip boundaries | `VERIFIED` | Line-level ASR verification + pre-gen impossible-shot blocking |
| Muse AI quantized clips to `{6, 8, 10}s` summing to 274.000s | `VERIFIED` | Provider adapter downloads & locally probes every clip; never trust prompt duration |
| Strict `>25 words => 10s` causality in Muse AI | `UNRESOLVED` (Disproved as sole cause) | Treat provider duration as non-deterministic; decouple raw rushes from EDL |
| Large silences in Shots 05, 08, 14, 21, 26 are dramatic/action beats | `VERIFIED` | Pause classification (`TECHNICAL_PADDING` vs `DRAMATIC_PAUSE`); protect editorial intent |
| `master_validator.py` default 20% tolerance would pass 274s for 240s | `VERIFIED` | Replace percentage tolerance with explicit frame-based `QAPolicy` (default 24 frames) |
| Cloud browser subagent bypassed all local V3 validation modules | `VERIFIED` | Independent local `ReleaseManager` & `SubagentReportVerifier` mandatory for release |
| Muse AI internal diffusion seeds, CFG scale, exact backend model tag | `UNRESOLVED` | Record `model_id=None` / `"UNKNOWN"` in `ArtifactRegistry`; never fabricate |
| Vanessa subtle facial drift between Bridal Suite and Chapel | `INFERRED` | Visual continuity gate surfaces `REVIEW_REQUIRED` for subjective human sign-off |
