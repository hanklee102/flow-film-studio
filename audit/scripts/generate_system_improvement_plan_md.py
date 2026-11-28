import os

content = """# SYSTEM IMPROVEMENT PLAN: INDUSTRIAL FILM FACTORY
## Engineering Blueprint for Deterministic, High-Fidelity AI Film Production
**Plan Version:** 2.0.0  
**Target:** Eliminate Duration Drift, Dialogue Clipping, and Split-Brain Assembly  
**Target Architecture:** Flow Film Studio v2.5 Enterprise  

---

## 1. System Improvement Objectives

The forensic audit of `THE_LAST_WEDDING_GIFT_MASTER.mp4` identified five systemic failure points that allowed a 34-second duration breach, dialogue omission, and track desynchronization to occur undetected:
1. **Lack of Upfront Lexical Constraints:** Script writers input 760 words for a 4-minute slot.
2. **Open-Loop Duration Planning:** The planner specified contradictory budgets (240s, 244s, 248s).
3. **Black-Box Generator Passthrough:** Raw AI clips were accepted without automated ASR verification.
4. **Dumb-Concat Post-Production:** Timeline assembly relied on simple FFmpeg concatenation rather than an audio-aware Edit Decision List (EDL).
5. **Absent Delivery Gating:** The pipeline lacked programmatic assertions to block non-compliant renders.

This improvement plan details the architectural, algorithmic, and procedural changes required to make the system fully autonomous, self-correcting, and strictly bound to client specifications.

---

## 2. Priority Phasing & Implementation Roadmap

```mermaid
gantt
    title System Improvement Implementation Roadmap
    dateFormat  YYYY-MM-DD
    section Phase P0 (Immediate Hardening)
    EDL Dynamic Trimming Engine (studio/postprod.py) :p0_1, 2026-11-22, 2d
    Gate 11 Runtime Assertion Check                :p0_2, after p0_1, 1d
    Story Bible Mathematical Schema Validator      :p0_3, 2026-11-22, 2d
    section Phase P1 (Pipeline Integration)
    Script Lexical Density Gate (Gate 1)           :p1_1, after p0_2, 2d
    Faster-Whisper Clip ASR Verification Loop      :p1_2, after p1_1, 3d
    Prop & Hero Asset Registry Enforcement         :p1_3, after p1_2, 2d
    section Phase P2 (Enterprise Factory)
    Full Automated Orchestrator (film_service.py)  :p2_1, after p1_3, 4d
    Continuous Regression Test Suite               :p2_2, after p2_1, 3d
```

---

## 3. Detailed Work Packages

### Work Package 1: Intelligent EDL Assembly Engine (Priority P0)
- **Target File:** `studio/postprod.py`
- **Objective:** Replace naive `ffmpeg concat` with an intelligent Edit Decision List (EDL) engine that automatically trims non-speech dead air and rebalances shot lengths to hit exact target runtimes.
- **Key Enhancements:**
  1. Add `compile_intelligent_edl(clip_paths, shot_specs, target_duration_sec=240.0)`:
     - Uses `detect_speech_window()` to locate first and last spoken phonemes in each clip.
     - Sets in-point at `speech_start - 0.15s` and out-point at `speech_end + 0.25s`.
     - Measures trimmed duration sum.
     - Proportionally scales or trims remaining tail padding so that `sum(cut_durations) == target_duration_sec` ($\pm 0.050s$).
  2. Implement native filter_complex assembly with crossfades and audio volume ducking directly in Python.
  3. Guarantee that raw generator duration bloat (+30s) is completely absorbed and neutralized during assembly.

---

### Work Package 2: Programmatic Budget & Lexical Gatekeeper (Priority P0)
- **Target File:** `studio/series_service.py` / `studio/film_service.py`
- **Objective:** Prevent over-budget screenplays and contradictory story bibles from ever reaching generation.
- **Key Enhancements:**
  1. Add `validate_screenplay_budget(screenplay_text, target_runtime_sec)`:
     - Calculates word count and speaking rate (WPM).
     - If WPM > 155, automatically invokes the LLM script surgeon to trim 15-20% of redundant filler words before proceeding.
  2. Add `assert_story_bible_invariants(story_bible_dict)`:
     - Enforces `bible['budget']['total_sec'] == target_runtime_sec`.
     - Enforces `sum(s['duration_sec'] for s in bible['shots']) == target_runtime_sec`.
     - Enforces `word_count(shot) <= shot['duration_sec'] * 2.5`.

---

### Work Package 3: Automated ASR Ingestion QC Loop (Priority P1)
- **Target File:** `studio/asr.py` / `studio/pipeline_gates.py`
- **Objective:** Catch dialogue omissions (like Shot 05's dropped line) and speech clipping immediately upon clip download.
- **Key Enhancements:**
  1. Implement `verify_clip_speech_fidelity(clip_path, expected_text, min_recall=0.88)`:
     - Runs local `faster-whisper` (`tiny` or `base` int8) on the freshly rendered clip.
     - Computes normalized set overlap between expected script words and transcribed speech words.
     - If recall < 0.88, flags clip as `DEFECT_DIALOGUE_OMISSION`.
     - Automatically triggers targeted re-generation with an elevated prompt weighting directive: `(clearly pronounce every word in quotes: "...")`.

---

### Work Package 4: Master Release Assertion Gate (Priority P0)
- **Target File:** `main.py` / `studio/server.py`
- **Objective:** Prevent defective masters from being reported as completed.
- **Key Enhancements:**
  1. Add hard programmatic gate to `assemble_film_mp4()`:
     ```python
     actual_duration = probe_duration(output_master_path)
     delta = abs(actual_duration - target_duration_sec)
     if delta > allowable_tolerance_sec:
         raise MasterRuntimeViolationError(
             f"Master render failed Gate 11: duration {actual_duration:.2f}s "
             f"violates target {target_duration_sec:.2f}s +/- {allowable_tolerance_sec:.2f}s"
         )
     ```
  2. The server endpoint `/api/films/{id}/render` returns HTTP 422 if Gate 11 fails, preventing false-positive status indicators in the studio web dashboard.

---

### Work Package 5: Prop & Multi-Angle Asset Registry (Priority P1)
- **Target File:** `studio/film_service.py`
- **Objective:** Eliminate visual continuity defects in hero props (such as Grandmother's diamond necklace).
- **Key Enhancements:**
  1. Mandate that every prop in `story_bible.json` generates an isolated reference card (`00_nhan_vat_dao_cu/prop_{id}.png`) alongside characters.
  2. When dispatching video prompts involving hero props, both the character card and prop card must be attached to the generation payload.

---

## 4. File-by-File Refactoring Blueprint

| File Path | Current State | Planned Architectural Upgrades |
| :--- | :--- | :--- |
| `studio/postprod.py` | Contains helper functions and basic assembly | Add `compile_intelligent_edl()`, `detect_speech_window()`, and hard Gate 11 runtime enforcement. |
| `studio/film_service.py` | Basic orchestrator | Integrate synchronous QA gates (Gates 1, 2, 4, 8, 11). Block progression on gate failure. |
| `studio/asr.py` | Stub / experimental file | Integrate `faster-whisper` clip verification (Gate 5) with automated retry loop. |
| `studio/pipeline_gates.py` | New file | Centralized implementation of all 11 QA validation functions and exception classes. |
| `tests/test_pipeline_gates.py` | New test file | Regression test suite covering duration drift, bad EDL, wordy scripts, and audio clipping. |

---

## 5. Verification & Acceptance Criteria

The system improvement plan is considered complete and successfully verified only when:
1. An end-to-end production of a 4-minute film automatically renders a master video within **$240.000\text{s} \pm 1.000\text{s}$**.
2. Intentionally submitting a 750-word script triggers automated Gate 1 dialogue trimming before video generation starts.
3. Intentionally corrupting a raw clip duration to 10.0s is automatically compensated by Gate 8 EDL trimming during assembly.
4. Intentionally forcing a 274.0s master triggers Gate 11 `MasterRuntimeViolationError` and blocks delivery.
"""

with open("audit/SYSTEM_IMPROVEMENT_PLAN.md", "w", encoding="utf-8") as f:
    f.write(content)

print("Created audit/SYSTEM_IMPROVEMENT_PLAN.md successfully!")
