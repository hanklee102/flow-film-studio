# TEST RESULTS & VERIFICATION LOG

**Document:** `docs/remediation/TEST_RESULTS.md`  
**Branch:** `remediation/systemic-v4`  
**Date:** 2026-11-21  
**Environment:** Windows (win32), Python 3.12.10, pytest 9.1.1, FFmpeg 8.0.1

---

## 1. Pre-Remediation Baseline Results

Command executed prior to any remediation edits:
```powershell
python -m pytest tests/test_v3_foundation.py tests/test_v3_postprod_master.py tests/test_v3_gen_qc.py tests/test_v3_api_recovery.py tests/test_core_upgrades.py -q --tb=short
```
- **Observed Baseline:** `33 passed, 2 failed` in `177.77s`.
- **Pre-Existing Failures (unrelated to remediation, introduced by earlier uncommitted MuseStudio changes on `upgrade/v3.0`):**
  1. `tests/test_v3_foundation.py::test_config_preserves_legacy_defaults_and_adds_v3_settings` (`DEFAULT_SETTINGS['mode'] == 'rotate'` vs legacy `'mcp'`).
  2. `tests/test_v3_foundation.py::test_baseline_db_migration_preserves_all_legacy_data_and_creates_backup` (additional columns added to `flow_accounts` on init).

---

## 2. Systemic Remediation Regression Suite Results (Phase 10)

Command to rerun:
```powershell
python -m pytest tests/test_systemic_remediation.py -v --tb=short
```
- **Result:** **`19 passed, 0 failed`** in **`7.68s`** (100% offline, deterministic synthetic FFmpeg fixtures, zero paid AI calls).

| Test Case | Verified Requirement | Status |
| :--- | :--- | :--- |
| `test_01_valid_240_second_plan_passes_contract_and_feasibility` | Correct 240s (`5,760f @ 24fps`) plan passes contract & dialogue feasibility | **PASSED** |
| `test_02_invalid_244_second_shot_budget_is_blocked` | 244s invalid shot budget rejected (`SHOT_SUM_MISMATCH`) | **PASSED** |
| `test_03_invalid_248_second_story_bible_budget_is_blocked` | 248s invalid story bible budget rejected (`DECLARED_BUDGET_MISMATCH`) | **PASSED** |
| `test_04_unauthorized_screenplay_modification_detected` | Screenplay mutation detected via `screenplay_hash` | **PASSED** |
| `test_05_274_second_invalid_final_render_is_rejected` | Real 274s (`6,576f`) MP4 rejected by BOTH `QA_11` and fixed `master_validator.py` | **PASSED** |
| `test_06_ten_second_clip_trims_only_technical_padding_to_hit_8s_plan` | 10s clip with 2s technical padding trimmed to exact 8s (`192f`) preserving speech | **PASSED** |
| `test_07_intentional_two_second_dramatic_pause_is_preserved_and_triggers_review_if_over_target` | 2.0s (`48f`) `DRAMATIC_PAUSE` preserved; EDL emits `REVIEW_REQUIRED` instead of deleting pause | **PASSED** |
| `test_08_missing_required_dialogue_line_fails_qa05` | Missing line (reproducing Shot 05) fails `QA_05` and blocks release | **PASSED** |
| `test_09_duplicate_dialogue_line_fails_qa05` | Duplicate dialogue line fails `QA_05` | **PASSED** |
| `test_10_incorrect_speaker_reference_fails_contract_and_qa` | Unregistered speaker fails contract, `QA_03`, and `QA_05` | **PASSED** |
| `test_11_uncertain_asr_triggers_review_required` | Low-confidence ASR (`0.42 < 0.65`) routes to `REVIEW_REQUIRED` | **PASSED** |
| `test_12_missing_soundtrack_and_bad_subtitles_block_release` | Missing soundtrack fails `QA_07`; bad/out-of-bounds SRT fails `QA_09` | **PASSED** |
| `test_13_missing_assets_and_corrupted_media_cannot_be_promoted` | Corrupt media & unverified cloud assets blocked from promotion (`UnverifiedArtifactPromotionError`) | **PASSED** |
| `test_14_cloud_subagent_false_success_cannot_bypass_release_manager` | Cloud subagent claiming `COMPLETED` on bad master rejected; `ReleaseBlockedError` raised | **PASSED** |
| `test_15_orchestrator_forbids_illegal_jumps_supports_resume_and_no_duplicate_approved` | Illegal FSM jumps blocked; crash/resume skips approved shots; retries never duplicate approved assets | **PASSED** |
| `test_16_end_to_end_compliant_edl_render_and_release_approved` | Full real FFmpeg EDL assembly (trim + dramatic pause + ducked BGM + 2-pass loudnorm + SRT) -> `RELEASE_APPROVED` | **PASSED** |
| `test_17_legacy_valid_project_loads_and_validates` | Valid legacy `story_bible.json` imports and validates cleanly | **PASSED** |
| `test_18_server_api_cli_and_dashboard_report_identical_release_state` | Starlette API, CLI `main.py`, and Dashboard UI (`#fmReleaseQaBadge`) report identical release state | **PASSED** |
| `test_19_historical_last_wedding_gift_dry_run_reproduces_and_blocks_all_defects` | Read-only dry-run on `output/the_last_wedding_gift/story_bible.json` blocks 244s/248s & Shot 25; hash intact | **PASSED** |

---

## 3. Existing Post-Production & UI Compatibility Verification

Command to rerun:
```powershell
python -m pytest tests/test_v3_postprod_master.py tests/test_core_upgrades.py tests/test_all_ui_endpoints.py -v --tb=short
```
- **Result:** **`11 passed, 0 failed`** in **`21.58s`**. Zero regressions introduced to existing post-production, master validation, or UI routes.

---

## 4. Controlled Read-Only Dry-Run on Historical Production (`THE_LAST_WEDDING_GIFT`)

Executed against the real historical `output/the_last_wedding_gift/story_bible.json`, `audit/clips/01_shot.mp4..31_shot.mp4`, `audit/transcription_analysis.json`, `the_last_wedding_gift.srt`, and `C:\Users\Admin\Downloads\THE_LAST_WEDDING_GIFT_MASTER.mp4` (read-only; SHA-256 verified unchanged):

- **Release Decision:** `FAILED` (`approved = False`)
- **Cloud Subagent Claim (`COMPLETED`, 274.0s):** `REJECTED` (`runtime_breach: measured=6576f vs target=5760f, delta=816f > tolerance=24f`)
- **Gate Results:**
  - `QA_01_SCREENPLAY_FEASIBILITY`: `FAIL` (`760 words, 190.0 WPM, 23 impossible shot(s)`)
  - `QA_02_PLAN_MATH_CONSISTENCY`: `FAIL` (`target=5760f, shots_sum=5856f, declared=5952f`)
  - `QA_03_REGISTRY_INTEGRITY`: `REVIEW_REQUIRED` (`3 warnings` — missing prop reference cards)
  - `QA_04_SOURCE_MEDIA_INTEGRITY`: `PASS` (`0 missing, 0 corrupt, 15 raw duration drifts logged`)
  - `QA_05_DIALOGUE_COVERAGE_ORDER`: `FAIL` (`54/57 verified, 3 missing` — Shots 05, 18, 25 caught!)
  - `QA_06_VISUAL_CONTINUITY`: `REVIEW_REQUIRED` (subjective human sign-off required)
  - `QA_07_AUDIO_QUALITY`: `FAIL` (`missing_required_soundtrack_mix`)
  - `QA_08_TIMELINE_FEASIBILITY`: `FAIL` (`Missing validated EDL`)
  - `QA_09_SUBTITLE_ALIGNMENT`: `UNKNOWN` (blocks release)
  - `QA_10_RENDER_STREAM_INTEGRITY`: `PASS` (`1920x1080`, `24/1 fps`, `yuv420p`, `48000Hz stereo`)
  - `QA_11_FINAL_RELEASE_CONFORMANCE`: `FAIL` (`6576f vs 5760f`, `delta=+816f`, `max_error=24f`)
