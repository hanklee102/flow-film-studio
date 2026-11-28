# MUSE AI SPEAKER ISOLATION & LIP-SYNC CONTROL — UPGRADE REPORT

**Document:** `docs/remediation/SPEAKER_ISOLATION_REPORT.md`  
**Branch:** `remediation/systemic-v4`  
**Date:** 2026-11-21  
**Scope:** Phase 1 root-cause investigation, permanent production-system speaker ownership architecture, Before/After Muse prompt examples, and read-only restructuring audit of `THE LAST WEDDING GIFT`.

> **P5 / P5.5 Steven Katz Superseding Update:** While the FM-18 safety boundary established here (*never expose `2+` unoccluded speaking faces in one spoken shot*) remains a **HARD INVARIANT**, the pre-P5 defaults shown in the historical examples below (*100% single-speaker isolation* and *routine `subtle slow push-in`*) have been **superseded by P5 / P5.5 Steven Katz Staging & Anti-Zoom** (`studio/cinematography/katz_staging.py`, `framing_mode="katz_balanced"`): multi-character scenes now preserve `>= 35–50%` multi-character framing via **FM-18-safe modes** (`dirty_ots` occluded FG listener, `depth_two_shot`/`depth_three_shot` patterns `A/I/L` & `Pos 1–10`, `indirection` `OFFSCREEN_DIALOGUE`, and `silent_master` `full_shot`/`two_shot`/`three_shot`), led by **Static-First + Mobile Staging (`35–45%`)** with a hard **Push/Zoom cap `<= 20%`** (cooldown `>= 2`) and **Optical Coupling** (`>= 75mm` forbidden on Z-dolly).

---

## 1. Phase 1 Investigation — Why Both Characters Moved Their Lips

### Confirmed Causes in Existing Codebase & Historical Prompts (`CONFIRMED`)
1. **Scene-Wide Character Dumping (`studio/dramaturgy.py` line 2853):** `normalize_scene_shots()` copied *all* scene participants (`"characters": sc_chars`) into every shot and attached all character reference images simultaneously, turning routine dialogue turns into multi-face shots.
2. **Multi-Speaker Prompt Jamming (`studio/dramaturgy.py` lines 2673–2696 & `shots_12_31.json`):** `build_flow_veo_clip_prompt()` and historical Muse prompts concatenated lines from 2–3 different speakers into one continuous 8-second prompt (e.g., Shot 12: Vanessa + Ethan; Shot 19: Daniel + Vanessa + Ethan). Out of 31 shots in `THE LAST WEDDING GIFT`, **22 shots (71.0%)** contained 2–3 speakers in a single prompt.
3. **Two Frontal Faces During Single-Speaker Audio (`shots_12_31.json` Shots 08, 13, 22, 27, 29, 31):** Another **6 shots (19.4%)** placed 2–3 characters visibly facing camera while only 1 character spoke. Even where prompts included a parenthetical `(lips closed)` (Shots 13, 22, 27), uploading both characters' face reference images and framing both faces frontally invited lip-sync cross-contamination.
4. **No Structured Speaker Ownership Schema (`studio/muse.py` line 529):** `MusePage.generate_video()` sent raw free-text `/video {prompt}` with zero structured speaker ownership metadata, zero multi-face risk scoring, and zero post-generation mouth-motion / lip-sync verification.
5. **No Lip-Sync Gate Before Approval:** Neither `studio/qa_engine.py` nor `studio/release_manager.py` previously evaluated simultaneous multi-face articulation or silent-character speech-like mouth motion.

### Unresolved Provider-Internal Hypotheses (`UNRESOLVED`)
- Muse AI's proprietary multimodal video-audio cross-attention architecture is closed-source; we cannot inspect internal attention weights between audio phonemes and face latents. Therefore, the upgraded system treats prompt instructions as **necessary guidance, NOT a guarantee**, and enforces **single-speaker visual isolation by default + mandatory post-generation lip-sync QA (`QA_06B_LIPSYNC_SPEAKER_ISOLATION`) + bounded single-shot fallback recovery (Options A–D)**.

---

## 2. Before / After Muse Prompt Examples (Real Shots from `THE LAST WEDDING GIFT`)

### Example 1 — Shot 12 (Multi-Speaker 3-Character Altar Exchange -> Isolated Shot/Reverse-Shot + Silent Reactions)

#### BEFORE (Actual Historical Prompt Sent to Muse AI — `risk_score = 1.0`, `CRITICAL`)
- **Uploaded Refs (4):** `['char_vanessa.png', 'char_ethan.png', 'char_sarah.png', 'loc_wedding_chapel.png']` (all 3 faces uploaded simultaneously!)
```text
Create an 8-second 16:9 landscape widescreen photorealistic 35mm cinematic video clip in a single unbroken shot, no cuts. Image 1 = Vanessa Reed (screen-LEFT); Image 2 = Ethan Carter (center-RIGHT); Image 3 = Sarah (screen-RIGHT holding the dark-navy leather folder); Image 4 = sunlit grand wedding chapel altar. Camera: subtle rack focus, medium shot. Vanessa snatches the silver fountain pen, furiously signs the prenuptial page inside the folder, and shoves it back; Ethan turns calmly to Sarah. Native spoken English & accurate lip-sync: Vanessa (female late 20s, sharp angry tone, fast pace): "Fine! If this is what it takes to prove I love you, I'll sign it! There! Are you happy now? Can we finally get married?" Ethan (male early 30s, calm icy baritone): "Almost. Sarah, would you read the final section?" Diegetic sound only, NO music, NO subtitles, NO text.
```
**Why it failed:** 3 character faces uploaded + 2 speakers (female Vanessa + male Ethan) crammed into one unbroken 8s medium shot with no structured speaker isolation.

#### AFTER (Generated Automatically by `plan_dialogue_shots()` — 4 Isolated Shots, `risk_score = 0.0`, `LOW`)
##### `SCENE_02_SH001` — `SINGLE_SPEAKER` | Visible: `['VANESSA']` | Refs Attached: `['output\\the_last_wedding_gift\\00_nhan_vat_dao_cu\\char_vanessa.png', 'output/the_last_wedding_gift/00_nhan_vat_dao_cu/loc_wedding_chapel.png']`
```text
A. SCENE CONTEXT
Location: Sunlit Grand Wedding Chapel Altar (DAY).
Atmosphere: Photorealistic 35mm cinema, high-tension wedding confrontation.
Continuity: Matches signed dark-navy prenuptial folder and white rose altar decor.

B. CAMERA
Shot Type: SINGLE_SPEAKER (medium close-up).
Camera Level & Movement: eye-level, subtle slow push-in, single unbroken continuous shot (no cuts).
Camera Target: VANESSA (Vanessa). Single-speaker isolated framing focused exclusively on VANESSA (Vanessa); listening character kept out of frame.

C. ACTIVE SPEAKER
ACTIVE SPEAKER: VANESSA ONLY (VANESSA (Vanessa)).
Voice & Emotion: natural clear dramatic voice; vocal emotion: neutral.
Acting Direction: expressive natural facial acting aligned with spoken cadence.
VANESSA speaks the following exact line:
"Fine! If this is what it takes to prove I love you, I'll sign it! There! Are you happy now? Can we finally get married?"
VANESSA is the only character permitted to articulate speech.

D. SILENT CHARACTERS
No other characters visible in frame (isolated single-subject composition).

E. TECHNICAL CONSTRAINTS
Target Duration: 12.0s (model=muse_video_default).
Reference Bindings: Image 1 = VANESSA (Vanessa) visual identity & wardrobe; Image 2 = location setting reference.
Audio Expectation: Clean native spoken dialogue for ACTIVE SPEAKER only, diegetic room tone, NO background music.
NO SECOND SPEAKER.
NO DUPLICATE LIP SYNCHRONIZATION.
NO BACKGROUND CHARACTER SPEECH.
NO burned-in subtitles, NO on-screen text, NO watermarks.
```
##### `SCENE_02_SH002` — `SILENT_REACTION` | Visible: `['ETHAN']` | Refs Attached: `['output\\the_last_wedding_gift\\00_nhan_vat_dao_cu\\char_ethan.png', 'output/the_last_wedding_gift/00_nhan_vat_dao_cu/loc_wedding_chapel.png']`
```text
A. SCENE CONTEXT
Location: Sunlit Grand Wedding Chapel Altar (DAY).
Atmosphere: Photorealistic 35mm cinema, high-tension wedding confrontation.
Continuity: Matches signed dark-navy prenuptial folder and white rose altar decor.

B. CAMERA
Shot Type: SILENT_REACTION (close-up reaction).
Camera Level & Movement: eye-level, subtle slow push-in, single unbroken continuous shot (no cuts).
Camera Target: ETHAN (Ethan). Silent listener reaction framing focused on ETHAN (Ethan); NO speaking character face in frame.

C. ACTIVE SPEAKER
ACTIVE SPEAKER: NONE (SILENT SHOT — ZERO SPOKEN DIALOGUE).
NO character speaks. Generate natural room tone and subtle diegetic foley only.

D. SILENT CHARACTERS
ETHAN (ETHAN (Ethan)) listens silently. Lips remain completely closed (silent_character_mouth_motion=NONE). Reacts strictly with eyes, micro-expressions, breathing, and posture — NEVER speaks or articulates words.

E. TECHNICAL CONSTRAINTS
Target Duration: 2.0s (model=muse_video_default).
Reference Bindings: Image 1 = ETHAN (Ethan) visual identity & wardrobe; Image 2 = location setting reference.
Audio Expectation: Silent room tone and diegetic foley ONLY; ZERO generated speech.
NO SECOND SPEAKER.
NO DUPLICATE LIP SYNCHRONIZATION.
NO BACKGROUND CHARACTER SPEECH.
NO burned-in subtitles, NO on-screen text, NO watermarks.
```
##### `SCENE_02_SH003` — `SINGLE_SPEAKER` | Visible: `['ETHAN']` | Refs Attached: `['output\\the_last_wedding_gift\\00_nhan_vat_dao_cu\\char_ethan.png', 'output/the_last_wedding_gift/00_nhan_vat_dao_cu/loc_wedding_chapel.png']`
```text
A. SCENE CONTEXT
Location: Sunlit Grand Wedding Chapel Altar (DAY).
Atmosphere: Photorealistic 35mm cinema, high-tension wedding confrontation.
Continuity: Matches signed dark-navy prenuptial folder and white rose altar decor.

B. CAMERA
Shot Type: SINGLE_SPEAKER (close-up).
Camera Level & Movement: eye-level, subtle slow push-in, single unbroken continuous shot (no cuts).
Camera Target: ETHAN (Ethan). Single-speaker isolated framing focused exclusively on ETHAN (Ethan); listening character kept out of frame.

C. ACTIVE SPEAKER
ACTIVE SPEAKER: ETHAN ONLY (ETHAN (Ethan)).
Voice & Emotion: natural clear dramatic voice; vocal emotion: neutral.
Acting Direction: expressive natural facial acting aligned with spoken cadence.
ETHAN speaks the following exact line:
"Almost. Sarah, would you read the final section?"
ETHAN is the only character permitted to articulate speech.

D. SILENT CHARACTERS
No other characters visible in frame (isolated single-subject composition).

E. TECHNICAL CONSTRAINTS
Target Duration: 4.2s (model=muse_video_default).
Reference Bindings: Image 1 = ETHAN (Ethan) visual identity & wardrobe; Image 2 = location setting reference.
Audio Expectation: Clean native spoken dialogue for ACTIVE SPEAKER only, diegetic room tone, NO background music.
NO SECOND SPEAKER.
NO DUPLICATE LIP SYNCHRONIZATION.
NO BACKGROUND CHARACTER SPEECH.
NO burned-in subtitles, NO on-screen text, NO watermarks.
```

### Example 2 — Shot 22 (Single-Speaker Plea With Male & Female Both Visible -> Isolated Speaker CU + Dedicated Silent Reaction)

#### BEFORE (Actual Historical Prompt Sent to Muse AI — `risk_score = 0.45`, `HIGH`)
- **Uploaded Refs (3):** `['char_vanessa.png', 'char_ethan.png', 'loc_wedding_chapel.png']` (both Vanessa AND Ethan faces uploaded while only Vanessa speaks!)
```text
Create an 8-second 16:9 landscape widescreen photorealistic 35mm cinematic video clip in a single unbroken shot, no cuts. Image 1 = Vanessa Reed (screen-LEFT reaching trembling fingers toward Ethan's tuxedo sleeve, eyes glistening with tears); Image 2 = Ethan Carter (screen-RIGHT standing motionless); Image 3 = sunlit grand wedding chapel altar. Camera: slow push-in, emotional close-up on Vanessa. Ethan keeps lips closed. Native spoken English & accurate lip-sync: Vanessa (female late 20s, trembling tearful pleading): "Ethan, please. Look at me. I know I made a terrible mistake. But the last two years weren't all fake. There were moments when I truly loved you." Diegetic sound only, NO music, NO subtitles, NO text.
```

#### AFTER (Generated Automatically by `plan_dialogue_shots()` — 1 Isolated Shots, `risk_score = 0.0`, `LOW`)
##### `SCENE_04_SH001` — `SINGLE_SPEAKER` | Visible: `['VANESSA']` | Refs Attached: `['output\\the_last_wedding_gift\\00_nhan_vat_dao_cu\\char_vanessa.png', 'output/the_last_wedding_gift/00_nhan_vat_dao_cu/loc_wedding_chapel.png']`
```text
A. SCENE CONTEXT
Location: Sunlit Grand Wedding Chapel Altar (DAY).
Atmosphere: Photorealistic 35mm emotional confrontation, shallow depth of field.
Continuity: Continuous from chapel silence; Vanessa tearful in ivory lace gown.

B. CAMERA
Shot Type: SINGLE_SPEAKER (medium close-up).
Camera Level & Movement: eye-level, subtle slow push-in, single unbroken continuous shot (no cuts).
Camera Target: VANESSA (Vanessa). Single-speaker isolated framing focused exclusively on VANESSA (Vanessa); listening character kept out of frame.

C. ACTIVE SPEAKER
ACTIVE SPEAKER: VANESSA ONLY (VANESSA (Vanessa)).
Voice & Emotion: natural clear dramatic voice; vocal emotion: neutral.
Acting Direction: expressive natural facial acting aligned with spoken cadence.
VANESSA speaks the following exact line:
"Ethan, please. Look at me. I know I made a terrible mistake. But the last two years weren't all fake. There were moments when I truly loved you."
VANESSA is the only character permitted to articulate speech.

D. SILENT CHARACTERS
No other characters visible in frame (isolated single-subject composition).

E. TECHNICAL CONSTRAINTS
Target Duration: 13.2s (model=muse_video_default).
Reference Bindings: Image 1 = VANESSA (Vanessa) visual identity & wardrobe; Image 2 = location setting reference.
Audio Expectation: Clean native spoken dialogue for ACTIVE SPEAKER only, diegetic room tone, NO background music.
NO SECOND SPEAKER.
NO DUPLICATE LIP SYNCHRONIZATION.
NO BACKGROUND CHARACTER SPEECH.
NO burned-in subtitles, NO on-screen text, NO watermarks.
```

---

## 3. Full Audit of `THE LAST WEDDING GIFT` — Scenes & Shots Flagged or Restructured

- **Total Original Shots:** `31`
- **Flagged / Requiring Restructure or Isolation:** **`28` shots (`90.3%`)**
- **Clean Single-Speaker Isolated Shots:** **`3` shots** (`shot_01, shot_05, shot_23`)

### Scene-Level Summary
| Scene ID | Total Flagged Shots | Multi-Speaker Prompts (2–3 Speakers) | Multi-Visible / Single-Speaker Shots |
| :--- | :---: | :---: | :---: |
| `scene_01` | **3** | 3 | 0 |
| `scene_02` | **7** | 6 | 1 |
| `scene_03` | **9** | 8 | 1 |
| `scene_04` | **9** | 5 | 4 |

### Shot-by-Shot Restructuring Register (Read-Only Analysis)
| Shot | Scene | Original Framing | Visible Characters | Speakers | Risk Score | Level | Required Pipeline Action |
| :--- | :--- | :--- | :--- | :--- | :---: | :--- | :--- |
| `shot_02` | `scene_01` | close-up | `vanessa` | `daniel, vanessa` | `0.70` | **HIGH** | RESTRUCTURE: Split 2-speaker exchange into 2 single-speaker shot(s) + silent reactions |
| `shot_03` | `scene_01` | medium shot | `vanessa` | `daniel, vanessa` | `0.70` | **HIGH** | RESTRUCTURE: Split 2-speaker exchange into 2 single-speaker shot(s) + silent reactions |
| `shot_04` | `scene_01` | medium wide shot | `vanessa, ethan` | `daniel, vanessa` | `1.00` | **CRITICAL** | RESTRUCTURE: Split 2-speaker exchange into 2 single-speaker shot(s) + silent reactions |
| `shot_06` | `scene_02` | medium two-shot | `vanessa, ethan` | `vanessa, ethan` | `1.00` | **CRITICAL** | RESTRUCTURE: Split 2-speaker exchange into 2 single-speaker shot(s) + silent reactions |
| `shot_07` | `scene_02` | medium shot | `vanessa, ethan, sarah` | `vanessa, ethan` | `1.00` | **CRITICAL** | RESTRUCTURE: Split 2-speaker exchange into 2 single-speaker shot(s) + silent reactions |
| `shot_08` | `scene_02` | medium close-up | `sarah, vanessa` | `sarah` | `0.45` | **HIGH** | ISOLATE: Remove silent listener(s) ['vanessa'] from frame (CU/MCU on SARAH) + dedicated reaction shot |
| `shot_09` | `scene_02` | over-the-shoulder two-shot | `vanessa, ethan` | `vanessa, ethan` | `1.00` | **CRITICAL** | RESTRUCTURE: Split 2-speaker exchange into 2 single-speaker shot(s) + silent reactions |
| `shot_10` | `scene_02` | medium three-shot | `vanessa, daniel, ethan` | `vanessa, daniel` | `1.00` | **CRITICAL** | RESTRUCTURE: Split 2-speaker exchange into 2 single-speaker shot(s) + silent reactions |
| `shot_11` | `scene_02` | medium close-up | `ethan, daniel` | `ethan, daniel` | `1.00` | **CRITICAL** | RESTRUCTURE: Split 2-speaker exchange into 3 single-speaker shot(s) + silent reactions |
| `shot_12` | `scene_02` | medium shot | `vanessa, ethan, sarah` | `vanessa, ethan` | `1.00` | **CRITICAL** | RESTRUCTURE: Split 2-speaker exchange into 2 single-speaker shot(s) + silent reactions |
| `shot_13` | `scene_03` | medium close-up | `sarah, vanessa` | `sarah` | `0.45` | **HIGH** | ISOLATE: Remove silent listener(s) ['vanessa'] from frame (CU/MCU on SARAH) + dedicated reaction shot |
| `shot_14` | `scene_03` | medium two-shot | `vanessa, ethan` | `vanessa, ethan` | `1.00` | **CRITICAL** | RESTRUCTURE: Split 2-speaker exchange into 2 single-speaker shot(s) + silent reactions |
| `shot_15` | `scene_03` | close-up alternating | `vanessa, ethan` | `vanessa, ethan` | `1.00` | **CRITICAL** | RESTRUCTURE: Split 2-speaker exchange into 2 single-speaker shot(s) + silent reactions |
| `shot_16` | `scene_03` | medium close-up | `vanessa, ethan` | `vanessa, ethan` | `1.00` | **CRITICAL** | RESTRUCTURE: Split 2-speaker exchange into 2 single-speaker shot(s) + silent reactions |
| `shot_17` | `scene_03` | medium two-shot | `daniel, ethan` | `daniel, ethan` | `1.00` | **CRITICAL** | RESTRUCTURE: Split 2-speaker exchange into 2 single-speaker shot(s) + silent reactions |
| `shot_18` | `scene_03` | medium two-shot | `daniel, sarah` | `daniel, sarah` | `1.00` | **CRITICAL** | RESTRUCTURE: Split 2-speaker exchange into 2 single-speaker shot(s) + silent reactions |
| `shot_19` | `scene_03` | medium three-shot | `daniel, vanessa, ethan` | `daniel, vanessa, ethan` | `1.00` | **CRITICAL** | RESTRUCTURE: Split 3-speaker exchange into 3 single-speaker shot(s) + silent reactions |
| `shot_20` | `scene_03` | medium three-shot | `vanessa, daniel, ethan` | `vanessa, daniel` | `1.00` | **CRITICAL** | RESTRUCTURE: Split 2-speaker exchange into 2 single-speaker shot(s) + silent reactions |
| `shot_21` | `scene_03` | medium wide shot | `vanessa, daniel, ethan` | `vanessa, ethan` | `1.00` | **CRITICAL** | RESTRUCTURE: Split 2-speaker exchange into 2 single-speaker shot(s) + silent reactions |
| `shot_22` | `scene_04` | close-up | `vanessa, ethan` | `vanessa` | `0.45` | **HIGH** | ISOLATE: Remove silent listener(s) ['ethan'] from frame (CU/MCU on VANESSA) + dedicated reaction shot |
| `shot_24` | `scene_04` | medium two-shot | `vanessa, ethan` | `vanessa, ethan` | `1.00` | **CRITICAL** | RESTRUCTURE: Split 2-speaker exchange into 2 single-speaker shot(s) + silent reactions |
| `shot_25` | `scene_04` | medium two-shot | `vanessa, ethan` | `vanessa, ethan` | `1.00` | **CRITICAL** | RESTRUCTURE: Split 2-speaker exchange into 2 single-speaker shot(s) + silent reactions |
| `shot_26` | `scene_04` | medium close-up | `ethan, vanessa` | `ethan, vanessa` | `1.00` | **CRITICAL** | RESTRUCTURE: Split 2-speaker exchange into 3 single-speaker shot(s) + silent reactions |
| `shot_27` | `scene_04` | medium shot | `ethan, margaret` | `ethan` | `0.45` | **HIGH** | ISOLATE: Remove silent listener(s) ['margaret'] from frame (CU/MCU on ETHAN) + dedicated reaction shot |
| `shot_28` | `scene_04` | medium close-up | `ethan, margaret` | `ethan, margaret` | `1.00` | **CRITICAL** | RESTRUCTURE: Split 2-speaker exchange into 2 single-speaker shot(s) + silent reactions |
| `shot_29` | `scene_04` | medium shot | `ethan, margaret` | `ethan` | `0.45` | **HIGH** | ISOLATE: Remove silent listener(s) ['margaret'] from frame (CU/MCU on ETHAN) + dedicated reaction shot |
| `shot_30` | `scene_04` | medium two-shot | `ethan, margaret` | `ethan, margaret` | `1.00` | **CRITICAL** | RESTRUCTURE: Split 2-speaker exchange into 2 single-speaker shot(s) + silent reactions |
| `shot_31` | `scene_04` | wide cinematic shot | `ethan, margaret, vanessa` | `ethan` | `0.75` | **CRITICAL** | ISOLATE: Remove silent listener(s) ['margaret', 'vanessa'] from frame (CU/MCU on ETHAN) + dedicated reaction shot |

**Clean Shots Passing Without Restructuring:** `shot_01`, `shot_05`, `shot_23`.

---

## 4. Acceptance Requirements Verification Summary

1. **Every dialogue line has a stable speaker ID:** Enforced by `DialogueLineSpec` + `validate_speaker_ownership()` + `validate_contract()`.
2. **Muse prompts explicitly identify who speaks and who remains silent:** Enforced by 5-section `build_structured_muse_prompt()` wired into `studio/muse.py` and `studio/dramaturgy.py`.
3. **Shot planner defaults to single-speaker framing for dialogue:** Enforced by `plan_dialogue_shots()` (CU/MCU, listener out of frame, only visible speaker reference attached).
4. **Silent reactions generated separately:** Enforced by `SILENT_REACTION` shots with `dialogue_line_ids=[]`, `active_speaker_id=None`, `silent_character_mouth_motion='NONE'`.
5. **Incorrect multi-face lip-sync cannot be silently approved:** Enforced by `evaluate_lipsync_qa()` + `QA_06B_LIPSYNC_SPEAKER_ISOLATION` + `ReleaseManager` blocking (`FAIL` & `REVIEW_REQUIRED` both block approval; uncertain cases emit timecoded inspection clip).
6. **Editing pipeline preserves correct dialogue ownership:** Enforced in `studio/edl_engine.py` & `studio/postprod.py` (`assemble_from_edl()` preserves `speaker_ownership` metadata and overlays external approved dialogue audio for `OFFSCREEN_DIALOGUE` / Option B shots).
7. **Single-shot recovery without regenerating the entire film:** Enforced by `SpeakerIsolationRecoveryManager` (Options A, B, C, D with bounded retries and preserved failed attempts in `ArtifactRegistry`).
